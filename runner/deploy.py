from runner import presentation as ui
from runner.presentation import output as print

import ast
from collections.abc import Mapping
import copy
import fnmatch
import json
import os
from pathlib import Path
import re
import sys

from runner.context import GCLOUD_CLI, NPM_CLI
from config import (
    SETTINGS,
    Directory,
    File,
    _atomic_write_text,
    verify_generation_manifest,
)
from runner.datastore_indexes import wait_for_indexes
from runner.frontend_bundle import sync as install_frontend_bundle
from runner.frontend_build import (
    FilesystemFrontendBuildReader,
    inspect_frontend_build,
    verify_frontend_build,
)
from runner.process import run_command

PACKAGE_IMPORTS = {
    "bs4": "beautifulsoup4",
    "dateutil": "python-dateutil",
    "flask_login": "flask-login",
    "flask_wtf": "flask-wtf",
    "google.api_core": "google-api-core",
    "google.auth": "google-auth",
    "google.cloud.datastore": "google-cloud-datastore",
    "google.cloud.documentai": "google-cloud-documentai",
    "google.cloud.firestore_admin_v1": "google-cloud-firestore",
    "google.cloud.storage": "google-cloud-storage",
    "google.cloud.tasks_v2": "google-cloud-tasks",
    "google.genai": "google-genai",
    "google.oauth2": "google-auth",
    "google.protobuf": "protobuf",
    "PIL": "pillow",
    "sentry_sdk": "sentry-sdk",
    "yaml": "PyYAML",
}


def _canonical_package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirements_packages(app_dir):
    requirements_path = app_dir / "requirements.txt"
    if not requirements_path.exists():
        return set()

    packages = set()
    for line in requirements_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        package = re.split(r"\s*(?:===|==|~=|!=|<=|>=|<|>|\[)", line, maxsplit=1)[0]
        if package:
            packages.add(_canonical_package_name(package))

    return packages


def _gcloudignore_patterns(app_dir):
    ignore_path = app_dir / ".gcloudignore"
    if not ignore_path.exists():
        return []

    patterns = []
    for raw_line in ignore_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if (
            not line
            or line.startswith("#")
            or line.startswith("!")
            or line.startswith("#!")
        ):
            continue
        patterns.append(line)

    return patterns


def _local_import_roots(app_dir):
    roots = {
        path.stem
        for path in app_dir.glob("*.py")
        if path.is_file() and path.name != "__init__.py"
    }
    roots.update(
        path.name
        for path in app_dir.iterdir()
        if path.is_dir() and (path / "__init__.py").exists()
    )
    return roots


def _matches_ignore_pattern(relative_path, pattern):
    path = relative_path.as_posix()
    anchored = pattern.startswith("/")
    directory_only = pattern.endswith("/")
    normalized = pattern.rstrip("/").lstrip("/")
    if not normalized:
        return False

    if anchored:
        if directory_only:
            return path == normalized or path.startswith(f"{normalized}/")
        return fnmatch.fnmatch(path, normalized)

    if "/" not in normalized:
        return any(fnmatch.fnmatch(part, normalized) for part in relative_path.parts)

    if directory_only:
        return path == normalized or path.startswith(f"{normalized}/")

    return fnmatch.fnmatch(path, normalized)


def _is_ignored_runtime_path(relative_path, ignored_patterns):
    return any(
        _matches_ignore_pattern(relative_path, pattern) for pattern in ignored_patterns
    )


def _is_virtual_environment_dir(path: Path) -> bool:
    return (path / "pyvenv.cfg").is_file()


def _scan_runtime_python_files(app_dir, ignored_patterns):
    python_files = []
    stray_virtualenvs = []

    for root, dirnames, filenames in os.walk(app_dir):
        current_dir = Path(root)
        kept_dirnames = []
        for dirname in sorted(dirnames):
            if dirname == "__pycache__":
                continue
            candidate_dir = current_dir / dirname
            relative_dir = candidate_dir.relative_to(app_dir)
            if _is_ignored_runtime_path(relative_dir, ignored_patterns):
                continue
            if _is_virtual_environment_dir(candidate_dir):
                stray_virtualenvs.append(relative_dir)
                continue
            kept_dirnames.append(dirname)
        dirnames[:] = kept_dirnames

        for filename in sorted(filenames):
            if not filename.endswith(".py"):
                continue
            path = current_dir / filename
            relative_path = path.relative_to(app_dir)
            if _is_ignored_runtime_path(relative_path, ignored_patterns):
                continue
            python_files.append(path)

    return python_files, stray_virtualenvs


def _module_name_for_path(app_dir, path):
    relative_path = path.relative_to(app_dir)
    parts = list(relative_path.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_import_from_module(path, app_dir, node):
    if node.level == 0:
        return node.module

    current_module = _module_name_for_path(app_dir, path)
    current_parts = current_module.split(".") if current_module else []
    if path.name != "__init__.py":
        current_parts = current_parts[:-1]

    base_parts = current_parts[: max(0, len(current_parts) - node.level + 1)]
    if node.module:
        base_parts.extend(node.module.split("."))

    return ".".join(base_parts)


def _imported_modules(path, app_dir):
    try:
        tree = ast.parse(
            path.read_text(encoding="utf-8"),
            filename=str(path),
        )
    except SyntaxError as e:
        return [("", e.lineno or 0, f"could not parse Python file: {e}")]

    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append((alias.name, node.lineno, None))
        elif isinstance(node, ast.ImportFrom):
            base_module = _resolve_import_from_module(path, app_dir, node)
            if not base_module:
                continue
            for alias in node.names:
                if alias.name == "*":
                    modules.append((base_module, node.lineno, None))
                else:
                    modules.append((f"{base_module}.{alias.name}", node.lineno, None))

    return modules


def _local_module_path(app_dir, module_name):
    parts = module_name.split(".")
    for length in range(len(parts), 0, -1):
        candidate = app_dir.joinpath(*parts[:length])
        if candidate.is_dir() and (candidate / "__init__.py").exists():
            return candidate
        if candidate.with_suffix(".py").exists():
            return candidate.with_suffix(".py")
    return None


def _required_package_for_import(module_name):
    for import_prefix in sorted(PACKAGE_IMPORTS, key=len, reverse=True):
        if module_name == import_prefix or module_name.startswith(f"{import_prefix}."):
            return PACKAGE_IMPORTS[import_prefix]
    return module_name.split(".", 1)[0]


def _is_stdlib_module(root):
    return root in sys.builtin_module_names or root in getattr(
        sys, "stdlib_module_names", set()
    )


def runtime_deploy_surface_issues(app_dir: Path | None = None) -> list[str]:
    """Return import issues that would break after App Engine upload/install."""
    app_dir = Path(app_dir or Directory.APP.value)
    ignored_patterns = _gcloudignore_patterns(app_dir)
    local_roots = _local_import_roots(app_dir)
    requirements = _requirements_packages(app_dir)
    issues = []

    python_files, stray_virtualenvs = _scan_runtime_python_files(
        app_dir, ignored_patterns
    )
    for venv_dir in stray_virtualenvs:
        issues.append(
            f"{venv_dir.as_posix()}/: looks like a Python virtual environment "
            "(contains pyvenv.cfg) and is not excluded by .gcloudignore; "
            "delete it or move it outside the checkout before deploying"
        )

    for path in python_files:
        relative_path = path.relative_to(app_dir)
        for module_name, line_number, parse_error in _imported_modules(path, app_dir):
            if parse_error:
                issues.append(f"{relative_path}:{line_number}: {parse_error}")
                continue

            local_module_path = _local_module_path(app_dir, module_name)
            if local_module_path:
                local_relative_path = local_module_path.relative_to(app_dir)
                if _is_ignored_runtime_path(local_relative_path, ignored_patterns):
                    ignored_label = local_relative_path.as_posix()
                    if local_module_path.is_dir():
                        ignored_label = f"{ignored_label}/"
                    issues.append(
                        f"{relative_path}:{line_number}: imports '{module_name}', "
                        f"but '{ignored_label}' is excluded by .gcloudignore"
                    )
                continue

            root = module_name.split(".", 1)[0]
            if root in local_roots:
                issues.append(
                    f"{relative_path}:{line_number}: imports '{module_name}', "
                    f"but local module '{root}' could not be resolved"
                )
                continue

            if _is_stdlib_module(root):
                continue

            package_name = _required_package_for_import(module_name)
            if _canonical_package_name(package_name) not in requirements:
                issues.append(
                    f"{relative_path}:{line_number}: imports '{module_name}', "
                    f"but '{package_name}' is not in requirements.txt"
                )

    return issues


def verify_runtime_deploy_surface(app_dir: Path | None = None) -> bool:
    issues = runtime_deploy_surface_issues(app_dir)
    if not issues:
        return True

    message = "Runtime deploy surface check failed:\n" + "\n".join(
        f"- {issue}" for issue in issues
    )
    raise RuntimeError(message)


def update_package_lock_version(version: str, lock_path: Path | None = None) -> bool:
    """Keep package-lock root metadata aligned with package.json."""
    path = lock_path or File.PACKAGE_JSON.value.with_name("package-lock.json")
    if not path.exists():
        return False

    with open(path, encoding="utf-8", newline="") as f:
        package_lock = json.load(f)

    package_lock["version"] = version
    root_package = package_lock.get("packages", {}).get("")
    if root_package is not None:
        root_package["version"] = version

    _atomic_write_text(
        path,
        f"{json.dumps(package_lock, indent=2, ensure_ascii=False)}\n",
    )

    return True


def _normalize_manifest_icons(icons: list[object]) -> list[object]:
    normalized: list[object] = []
    for icon in icons:
        if not isinstance(icon, dict):
            normalized.append(icon)
            continue
        purpose = str(icon.get("purpose") or "").strip()
        purposes = purpose.split()
        if len(purposes) > 1 and "any" in purposes and "maskable" in purposes:
            for single_purpose in purposes:
                entry = dict(icon)
                entry["purpose"] = single_purpose
                normalized.append(entry)
        else:
            normalized.append(icon)
    return normalized


def update_manifest(
    *,
    app_settings: Mapping[str, object] | None = None,
    manifest: dict[str, object] | None = None,
) -> None:
    """Update the supplied manifest, or the current settings for deployment."""
    from config import constants

    if app_settings is None:
        app_settings = SETTINGS.APP
    if manifest is None:
        manifest = SETTINGS.MANIFEST
    if not isinstance(app_settings, Mapping) or not isinstance(manifest, dict):
        raise RuntimeError("Deployment requires app settings and a web manifest.")
    app_name = app_settings["APP_NAME"]

    manifest["name"] = app_name
    manifest["short_name"] = app_name
    manifest["theme_color"] = constants.THEME_COLOR
    manifest["share_target"] = copy.deepcopy(constants.MANIFEST["share_target"])

    icons = manifest.get("icons")
    if isinstance(icons, list):
        icons = _normalize_manifest_icons(icons)
        manifest["icons"] = icons

    image_version = app_settings.get("SITE_IMAGE_VERSION", 0)
    if image_version:
        if not isinstance(icons, list):
            raise ValueError("The web manifest must contain an icon list.")
        for icon in icons:
            if not isinstance(icon, dict):
                continue
            base_src = str(icon["src"]).split("?", 1)[0]
            icon["src"] = f"{base_src}?v={image_version}"


APP_DEPLOY_TIMEOUT_SECONDS = 1800
_IN_PROGRESS_OPERATION_RE = re.compile(
    r"operation is already in progress by\s+(operation-[A-Za-z0-9-]+)"
)


def _deploy_project_args() -> list[str]:
    project = str(
        SETTINGS.APP.get("GOOGLE_CLOUD_PROJECT")
        or (getattr(SETTINGS, "GCLOUD_CONFIG", {}) or {}).get("PROJECT")
        or ""
    ).strip()
    return ["--project", project] if project else []


def _wait_for_app_operation(
    operation_id: str,
    project_args: list[str],
    *,
    capture_output: bool,
    timeout: float,
) -> bool:
    command = [
        GCLOUD_CLI or "gcloud",
        "app",
        "operations",
        "wait",
        operation_id,
        "--quiet",
        *project_args,
    ]
    result = run_command(
        command,
        check=False,
        capture_output=capture_output,
        timeout=timeout,
    )
    return result.returncode == 0


def _deploy_app_yaml(
    file_ref,
    quiet=False,
    *,
    capture_output=False,
    timeout: float | None = None,
):
    project_args = _deploy_project_args()
    command = [GCLOUD_CLI or "gcloud", "app", "deploy", str(file_ref.value)]
    if quiet:
        command.append("--quiet")
    command.extend(project_args)
    def _run_deploy():
        if timeout is not None:
            return run_command(
                command,
                check=False,
                capture_output=capture_output,
                timeout=timeout,
            )
        return run_command(
            command,
            check=False,
            capture_output=capture_output,
        )

    result = _run_deploy()
    if result.returncode != 0 and capture_output:
        details = str(result.stderr or result.stdout or "").strip()
        in_progress = _IN_PROGRESS_OPERATION_RE.search(details)
        if in_progress and _wait_for_app_operation(
            in_progress.group(1),
            project_args,
            capture_output=capture_output,
            timeout=timeout if timeout is not None else APP_DEPLOY_TIMEOUT_SECONDS,
        ):
            result = _run_deploy()
    if result.returncode != 0:
        message = f"gcloud app deploy failed with exit code {result.returncode}."
        if capture_output:
            details = str(result.stderr or result.stdout or "").strip()
            if details:
                message = f"{message}\n{details}"
        raise RuntimeError(message)


def ensure_production_frontend_bundle(*, announce_progress: bool = True) -> bool:
    """Build production assets only when their sources or outputs are stale."""
    validation, issues = inspect_frontend_build(
        FilesystemFrontendBuildReader(Directory.APP.value),
        expected_mode="production",
        expected_version=str(SETTINGS.APP["VERSION"]),
    )
    if validation is not None:
        if announce_progress:
            print(ui.status("Current production frontend bundle detected; preserving it."))
        return False

    if announce_progress:
        if issues:
            print(
                f"Production frontend bundle is stale ({issues[0]}); "
                "running npm run build."
            )
        else:
            print("Production frontend bundle is stale; running npm run build.")
    run_command([NPM_CLI or "npm", "run", "build"], check=True, capture_output=False)
    return True


def deploy(
    *,
    build_assets: bool = True,
    deploy_indexes: bool = False,
    quiet: bool = False,
    capture_output: bool = False,
    announce_progress: bool = True,
    announce_completion: bool = True,
) -> bool:
    """Prepare current frontend assets, refresh metadata, and deploy the app."""
    operator_project = os.environ.get("LAGNIAPPE_CLOUD_CHECKPOINT_PROJECT")
    if operator_project:
        from runner.cloud_settings import verify_operator_target
        verify_operator_target(Directory.APP.value, operator_project, SETTINGS)
    verify_runtime_deploy_surface()
    from config.deployment import apply_instance_profile

    # Direct deploys may reuse a descriptor from an earlier release.
    apply_instance_profile(SETTINGS.DEPLOY, SETTINGS.APP)

    if build_assets:
        update_manifest()
        SETTINGS.save()

    if build_assets:
        ensure_production_frontend_bundle(announce_progress=announce_progress)
    else:
        install_frontend_bundle(Directory.APP.value)

    verify_frontend_build(
        app_dir=Directory.APP.value,
        expected_mode="production",
        expected_version=str(SETTINGS.APP["VERSION"]),
    )
    verify_generation_manifest()
    from installer.mcp import prepare_deployment, finish_deployment

    mcp_deployment = prepare_deployment(SETTINGS.APP, announce_progress=announce_progress)
    if SETTINGS.APP.get("EXPERIMENTS_ENABLED"):
        from config.experiments import normalize_experiments_config
        from runner.experiments import source_identity
        normalize_experiments_config(SETTINGS.APP)
        SETTINGS.APP["EXPERIMENTS_SOURCE_ID"] = source_identity(Directory.APP.value)
    SETTINGS.save()
    if announce_progress:
        print(
            "Deployment includes config/files/lagniappe_settings.yaml and, when "
            "configured, config/files/redis_ca.pem. Keep both files secure."
        )

    if deploy_indexes:
        if announce_progress:
            print("Deploying indexes...")
        _deploy_app_yaml(
            File.INDEX_YAML,
            quiet=quiet,
            capture_output=capture_output,
        )
        wait_for_indexes(File.INDEX_YAML.load(), _deploy_project_args())

    if announce_progress:
        print("Deploying app...")
    _deploy_app_yaml(
        File.APP_YAML,
        quiet=quiet,
        capture_output=capture_output,
        timeout=APP_DEPLOY_TIMEOUT_SECONDS,
    )

    finish_deployment(mcp_deployment, SETTINGS.APP, announce_progress=announce_progress)
    if announce_completion:
        print(ui.success("Deployment complete"))
    return True
