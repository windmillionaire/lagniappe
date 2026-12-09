"""Read-only local and provider diagnostics for an existing installation."""

from collections.abc import Callable, Mapping
from subprocess import CalledProcessError, CompletedProcess
from typing import Protocol


from runner import presentation as ui
from runner.presentation import output as print

import hashlib
import json
import os
from pathlib import Path
import re

import yaml

from config import decode_app_settings
from runner.context import REPOSITORY_ROOT, setup_command
from installer.summary import expected_resource_lines


class _GcloudRunner(Protocol):
    def __call__(
        self, command: list[str], *, check: bool
    ) -> CompletedProcess[str] | CalledProcessError: ...


GENERATED_FILES = (
    "lagniappe.yaml",
    "config/files/lagniappe_settings.yaml",
    "config/files/lagniappe_dev.yaml",
    "package.json",
    "index.yaml",
    "lagniappe/web/static/manifest.json",
)
GENERATION_MANIFEST = "config/files/lagniappe_generation.json"
GENERATION_SOURCE = "config/constants.py"
SECRET_FILES = (
    "config/files/lagniappe_settings.yaml",
    "config/files/lagniappe_dev.yaml",
    GENERATION_MANIFEST,
)


def _load_document(path):
    with path.open("r", encoding="utf-8", newline="") as document:
        if path.suffix == ".json":
            return json.load(document)
        data = yaml.safe_load(document) or {}
        if path.name == "lagniappe_settings.yaml":
            return decode_app_settings(data)
        return data


def _local_state(root):
    issues = []
    documents = {}
    for relative in GENERATED_FILES:
        path = root / relative
        if not path.is_file() or path.stat().st_size == 0:
            issues.append(f"{relative}: missing or empty")
            continue
        try:
            documents[relative] = _load_document(path)
        except (OSError, ValueError, json.JSONDecodeError, yaml.YAMLError):
            issues.append(f"{relative}: unreadable")
            continue
    manifest_path = root / GENERATION_MANIFEST
    manifest = {}
    if not manifest_path.is_file() or manifest_path.stat().st_size == 0:
        issues.append(f"{GENERATION_MANIFEST}: missing or empty")
    else:
        try:
            manifest = _load_document(manifest_path)
        except (OSError, ValueError, json.JSONDecodeError):
            issues.append(f"{GENERATION_MANIFEST}: unreadable")

    source_path = root / GENERATION_SOURCE
    source_checksum = None
    if not source_path.is_file() or source_path.stat().st_size == 0:
        issues.append(f"{GENERATION_SOURCE}: missing or empty")
    else:
        source_content = re.sub(
            rb"(?m)^BUILD_ID\s*=.*(?:\r?\n|$)",
            b"",
            source_path.read_bytes(),
        )
        source_checksum = hashlib.sha256(source_content).hexdigest()

    if (
        source_checksum
        and manifest
        and (
            manifest.get("schema") != 2
            or manifest.get("source")
            != {
                "path": GENERATION_SOURCE,
                "sha256": source_checksum,
            }
            or manifest.get("generation") != source_checksum
        )
    ):
        issues.append(
            "generated files do not match the current constants generation"
        )

    if os.name != "nt":
        for relative in SECRET_FILES:
            path = root / relative
            if path.is_file() and path.stat().st_mode & 0o077:
                issues.append(f"{relative}: permissions are broader than owner-only")

    app_settings = documents.get("config/files/lagniappe_settings.yaml")
    if isinstance(app_settings, Mapping):
        from config.secrets import (
            SecretsBackendError,
            find_leaked_secret_keys,
            normalize_secrets_config,
            uses_secret_manager,
        )

        try:
            normalize_secrets_config(app_settings)
        except SecretsBackendError as error:
            issues.append(f"config/files/lagniappe_settings.yaml: {error}")
        else:
            if uses_secret_manager(app_settings):
                leaked = find_leaked_secret_keys(app_settings)
                if leaked:
                    issues.append(
                        "config/files/lagniappe_settings.yaml: secret keys present "
                        "on disk while SECRETS_BACKEND=secret_manager ("
                        + ", ".join(leaked)
                        + ")"
                    )

    return documents, issues


def _gcloud_value(runner, command):
    try:
        result = runner(command, check=False)
    except Exception:
        return None
    if result.returncode != 0:
        return None
    return str(result.stdout or "").strip() or None


def _active_cli_identity(runner):
    return {
        "configuration": _gcloud_value(
            runner,
            [
                "config",
                "configurations",
                "list",
                "--filter=is_active:true",
                "--format=value(name)",
            ],
        ),
        "account": _gcloud_value(
            runner,
            ["config", "get-value", "account"],
        ),
        "project": _gcloud_value(
            runner,
            ["config", "get-value", "project"],
        ),
    }


def _read_adc_identity(
    *,
    auth_default=None,
    request_factory=None,
    token_lookup=None,
):
    """Return a secret-free view of ADC without login, install, or file writes."""
    if auth_default is None:
        import google.auth

        auth_default = google.auth.default
    try:
        credentials, project = auth_default(
            scopes=[
                "https://www.googleapis.com/auth/cloud-platform",
                "https://www.googleapis.com/auth/userinfo.email",
                "openid",
            ]
        )
        principal = getattr(credentials, "service_account_email", None) or getattr(
            credentials, "signer_email", None
        )
        if not principal:
            if request_factory is None:
                from google.auth.transport.requests import Request

                request_factory = Request
            credentials.refresh(request_factory())
            if credentials.token:
                if token_lookup is None:
                    import requests

                    token_lookup = requests.get
                response = token_lookup(
                    "https://oauth2.googleapis.com/tokeninfo",
                    params={"access_token": credentials.token},
                    timeout=5,
                )
                if response.status_code == 200:
                    principal = response.json().get("email")
        return {
            "state": "success",
            "principal": principal,
            "project": project,
            "quota_project": getattr(credentials, "quota_project_id", None),
        }
    except Exception:
        return {
            "state": "unavailable",
            "principal": None,
            "project": None,
            "quota_project": None,
        }


def _default_provider_checker(settings, project):
    from config import constants
    from config.secrets import (
        load_runtime_secrets,
        merge_secret_settings,
        uses_secret_manager,
    )
    from installer.iam import inspect_operator_permissions
    from installer.recovery import verify_recovery_resources
    from installer.commands import run_gcloud_command, run_gcloud_with_billing_project

    result = run_gcloud_with_billing_project(
        ["projects", "describe", project, "--format=json"],
        project,
        check=False,
        runner=run_gcloud_command,
    )
    if result.returncode != 0:
        raise RuntimeError("target project is unavailable")
    try:
        project_details = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as error:
        raise RuntimeError("target project returned invalid data") from error

    effective_settings = (
        merge_secret_settings(settings, load_runtime_secrets(settings))
        if uses_secret_manager(settings)
        else settings
    )
    report = verify_recovery_resources(
        effective_settings,
        project,
        project_details=project_details,
    )
    missing_permissions = inspect_operator_permissions(project)
    report["operator-permissions"] = {
        "state": ("UNAVAILABLE" if any(missing_permissions.values()) else "AVAILABLE"),
        "details": missing_permissions,
        "error": None,
    }
    services = run_gcloud_command(
        [
            "services",
            "list",
            "--enabled",
            f"--project={project}",
            "--format=value(config.name)",
        ],
        check=False,
    )
    if services.returncode != 0:
        raise RuntimeError("required Google Cloud APIs are unavailable")
    enabled_apis = {
        value.strip()
        for value in str(services.stdout or "").splitlines()
        if value.strip()
    }
    from installer.secrets import SECRET_MANAGER_API, probe_runtime_secrets_resource

    required_apis = set(constants.REQUIRED_GOOGLE_CLOUD_APIS)
    if uses_secret_manager(settings):
        required_apis.add(SECRET_MANAGER_API)
    missing_apis = sorted(required_apis - enabled_apis)
    report["required-apis"] = {
        "state": "ABSENT" if missing_apis else "AVAILABLE",
        "details": {"missing": missing_apis},
        "error": None,
    }
    if uses_secret_manager(settings):
        report["runtime-secrets"] = probe_runtime_secrets_resource(settings, project)
    from installer.monitoring import inspect_memory_alert

    report["app-engine-memory-alert"] = inspect_memory_alert(settings, project)
    from installer.mcp import inspect_deployment
    try:
        report["mcp-service"] = inspect_deployment(settings)
    except Exception:
        report["mcp-service"] = {"state": "UNAVAILABLE", "details": {}, "error": "MCP provider inspection failed."}
    return report


def _identity_issues(saved, active):
    expected = {
        "configuration": saved.get("NAME"),
        "account": saved.get("ACCOUNT"),
        "project": saved.get("PROJECT"),
    }
    issues = []
    for name, expected_value in expected.items():
        active_value = active.get(name)
        if not active_value:
            issues.append(f"active gcloud {name} is unavailable")
        elif expected_value and active_value != expected_value:
            issues.append(f"active gcloud {name} differs from saved setup state")
    return issues


def _keyless_identity_issues(settings, deploy):
    """Return local keyless identity and deployment attachment drift."""
    runtime_email = (
        str(settings.get("RUNTIME_SERVICE_ACCOUNT_EMAIL") or "").strip().casefold()
    )
    internal_caller_email = (
        str(settings.get("INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL") or "")
        .strip()
        .casefold()
    )
    issues = []
    if settings.get("CONFIG_KIND") != "lagniappe-settings":
        issues.append("CONFIG_KIND is missing or unsupported")
    if str(settings.get("CONFIG_SCHEMA_VERSION") or "").strip() != "3":
        issues.append("CONFIG_SCHEMA_VERSION is missing or unsupported")
    if not runtime_email:
        issues.append("RUNTIME_SERVICE_ACCOUNT_EMAIL is not configured")
    if not internal_caller_email:
        issues.append("INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL is not configured")
    if (
        runtime_email
        and internal_caller_email
        and runtime_email != internal_caller_email
    ):
        issues.append("internal caller differs from the runtime service account")
    project_id = str(settings.get("GOOGLE_CLOUD_PROJECT") or "").strip()
    if runtime_email and not runtime_email.endswith(
        f"@{project_id}.iam.gserviceaccount.com"
    ):
        issues.append("runtime service account belongs to a different project")
    attached_email = str(deploy.get("service_account") or "").strip().casefold()
    if runtime_email and attached_email != runtime_email:
        issues.append(
            "App Engine deployment service account differs from the runtime identity"
        )
    return issues


def _sanitized_provider_report(
    provider_report: Mapping[str, Mapping[str, object]],
) -> dict[str, dict[str, object]]:
    """Return a JSON-serializable, secret-free summary of provider checks."""
    sanitized: dict[str, dict[str, object]] = {}
    for name in sorted(provider_report):
        obs = provider_report[name]
        state = str(obs.get("state") or "UNAVAILABLE")
        entry: dict[str, object] = {"state": state}
        if obs.get("error"):
            entry["error"] = str(obs["error"])
        details = obs.get("details")
        if isinstance(details, Mapping):
            clean_details: dict[str, object] = {}
            for key, value in details.items():
                if isinstance(value, (str, int, float, bool)) or value is None:
                    clean_details[str(key)] = value
                elif isinstance(value, list):
                    clean_details[str(key)] = [
                        item
                        for item in value
                        if isinstance(item, (str, int, float, bool)) or item is None
                    ]
                elif isinstance(value, Mapping):
                    clean_details[str(key)] = {
                        str(k): v
                        for k, v in value.items()
                        if isinstance(v, (str, int, float, bool, list)) or v is None
                    }
            if clean_details:
                entry["details"] = clean_details
        sanitized[str(name)] = entry
    return sanitized


def _collect_local_and_identity(
    *,
    root: str | Path = REPOSITORY_ROOT,
    gcloud_runner: _GcloudRunner | None = None,
    adc_checker: Callable[[], Mapping[str, str | None]] | None = None,
) -> dict[str, object]:
    """Collect read-only local generated state and active CLI/ADC identity."""
    root_path = Path(root)
    documents, local_issues = _local_state(root_path)
    settings = documents.get("config/files/lagniappe_settings.yaml") or {}
    deploy = documents.get("lagniappe.yaml") or {}
    dev = documents.get("config/files/lagniappe_dev.yaml") or {}
    saved_gcloud = dev.get("gcloud_config") or {}
    local_issues.extend(_keyless_identity_issues(settings, deploy))
    issues = list(local_issues)

    active: dict[str, str | None] = {}
    adc: Mapping[str, str | None] = {}
    identity_issues: list[str] = []
    has_identity = bool(settings and saved_gcloud)
    if has_identity:
        if gcloud_runner is None:
            from installer.commands import run_gcloud_command

            gcloud_runner = run_gcloud_command
        active = _active_cli_identity(gcloud_runner)
        identity_issues.extend(_identity_issues(saved_gcloud, active))
        adc = (adc_checker or _read_adc_identity)()
        if adc.get("state") != "success":
            identity_issues.append("Application Default Credentials are unavailable")
        else:
            if not adc.get("principal"):
                identity_issues.append("ADC principal is unavailable")
            elif (
                saved_gcloud.get("ACCOUNT")
                and str(adc["principal"]).casefold() != saved_gcloud["ACCOUNT"].casefold()
            ):
                identity_issues.append("ADC principal differs from the saved deployer")
            if saved_gcloud.get("PROJECT") and (
                adc.get("project") != saved_gcloud["PROJECT"]
            ):
                identity_issues.append(
                    "ADC project differs from the saved target project"
                )
            if saved_gcloud.get("PROJECT") and (
                adc.get("quota_project") != saved_gcloud["PROJECT"]
            ):
                identity_issues.append(
                    "ADC quota project differs from the saved target project"
                )
        issues.extend(identity_issues)
    else:
        identity_issues.append("saved setup identity is unavailable")
        issues.extend(identity_issues)

    project = settings.get("GOOGLE_CLOUD_PROJECT") or saved_gcloud.get("PROJECT")
    return {
        "documents": documents,
        "settings": settings,
        "deploy": deploy,
        "saved_gcloud": saved_gcloud,
        "local_issues": local_issues,
        "has_identity": has_identity,
        "active": active,
        "adc": adc,
        "identity_issues": identity_issues,
        "project": project,
        "issues": issues,
    }


def _collect_provider_state(
    settings: Mapping[str, object],
    project: object,
    *,
    provider_checker: Callable[
        [Mapping[str, object], str], Mapping[str, Mapping[str, object]]
    ]
    | None = None,
) -> tuple[Mapping[str, Mapping[str, object]], list[str]]:
    provider_report: Mapping[str, Mapping[str, object]] = {}
    provider_issues: list[str] = []
    if settings and project:
        try:
            checker = provider_checker or _default_provider_checker
            provider_report = checker(settings, str(project))
        except Exception as error:
            provider_issues.append(
                f"provider drift or unavailable state ({type(error).__name__})"
            )
        else:
            unavailable = [
                name
                for name, observation in provider_report.items()
                if observation.get("state") != "AVAILABLE"
            ]
            if unavailable:
                provider_issues.append(
                    "provider resources not available: "
                    + ", ".join(sorted(unavailable))
                )
    elif not project:
        provider_issues.append("target project is unavailable")
    return provider_report, provider_issues


def inspect_installation(
    *,
    root: str | Path = REPOSITORY_ROOT,
    gcloud_runner: _GcloudRunner | None = None,
    adc_checker: Callable[[], Mapping[str, str | None]] | None = None,
    provider_checker: Callable[
        [Mapping[str, object], str], Mapping[str, Mapping[str, object]]
    ]
    | None = None,
) -> dict[str, object]:
    """Return a structured, secret-free diagnostic report for an installation."""
    state = _collect_local_and_identity(
        root=root,
        gcloud_runner=gcloud_runner,
        adc_checker=adc_checker,
    )
    settings = state["settings"]
    saved_gcloud = state["saved_gcloud"]
    active = state["active"]
    adc = state["adc"]
    identity_issues = state["identity_issues"]
    issues = state["issues"]
    project = state["project"]
    assert isinstance(settings, Mapping)
    assert isinstance(saved_gcloud, Mapping)
    assert isinstance(active, Mapping)
    assert isinstance(adc, Mapping)
    assert isinstance(identity_issues, list)
    assert isinstance(issues, list)

    provider_report: Mapping[str, Mapping[str, object]] = {}
    if not identity_issues:
        provider_report, provider_issues = _collect_provider_state(
            settings, project, provider_checker=provider_checker
        )
        issues.extend(provider_issues)

    recommended_command: str | None = None
    if identity_issues:
        recommended_command = "auth" if settings and saved_gcloud else "repair"
    elif issues:
        recommended_command = "repair"

    auth_email = settings.get("AUTH_EMAIL_CONFIG")
    auth_email_map = auth_email if isinstance(auth_email, Mapping) else {}
    ai_email = settings.get("AI_EMAIL_CONFIG")
    ai_email_map = ai_email if isinstance(ai_email, Mapping) else {}
    custom_domain = str(settings.get("CUSTOM_DOMAIN") or "").strip()
    app_url = (
        f"https://{custom_domain}"
        if custom_domain
        else str(settings.get("APP_URL") or "").strip()
    )

    return {
        "ok": len(issues) == 0,
        "project_id": str(project or ""),
        "app_name": str(settings.get("APP_NAME") or ""),
        "app_url": app_url,
        "custom_domain": custom_domain or None,
        "version": str(settings.get("VERSION") or ""),
        "secrets_backend": str(settings.get("SECRETS_BACKEND") or "local_yaml"),
        "features": {
            "google_signin_enabled": bool(settings.get("GOOGLE_SIGNIN_ENABLED", False)),
            "auth_email_service": str(auth_email_map.get("service") or "") or None,
            "auth_email_sender": str(auth_email_map.get("senderEmail") or "") or None,
            "ai_enabled": bool(settings.get("AI_ENABLED", False)),
            "external_ai_enabled": bool(settings.get("EXTERNAL_AI_ENABLED", False)),
            "mcp_name": str(settings.get("MCP_NAME") or "") or None,
            "mcp_resource": str(settings.get("MCP_RESOURCE") or "") or None,
            "ai_email_enabled": bool(ai_email_map.get("enabled", False)),
            "ai_email_domain": str(ai_email_map.get("domain") or "") or None,
            "redis_tls": bool(settings.get("REDIS_TLS", False)),
            "capture_errors": bool(settings.get("CAPTURE_ERRORS", False)),
            "experiments_enabled": bool(settings.get("EXPERIMENTS_ENABLED", False)),
            "cloudflare_configured": bool(
                settings.get("CLOUDFLARE_ZONE_ID")
                or settings.get("CLOUDFLARE_ACCOUNT_ID")
            ),
        },
        "local_issues": list(state["local_issues"]) if isinstance(state["local_issues"], list) else [],
        "identity": {
            "cli_configuration": active.get("configuration"),
            "cli_account": active.get("account"),
            "cli_project": active.get("project"),
            "adc_principal": adc.get("principal"),
            "adc_project": adc.get("project"),
            "adc_quota_project": adc.get("quota_project"),
            "saved_installer": settings.get("INSTALLER_EMAIL") or None,
            "saved_deployer": settings.get("DEPLOYER_EMAIL") or None,
            "saved_owner": settings.get("ADMIN_EMAIL") or None,
            "issues": list(identity_issues),
        },
        "providers": _sanitized_provider_report(provider_report),
        "issues": list(issues),
        "recommended_command": recommended_command,
    }


def run_doctor(
    *,
    root: str | Path = REPOSITORY_ROOT,
    gcloud_runner: _GcloudRunner | None = None,
    adc_checker: Callable[[], Mapping[str, str | None]] | None = None,
    provider_checker: Callable[
        [Mapping[str, object], str], Mapping[str, Mapping[str, object]]
    ]
    | None = None,
) -> int:
    """Inspect setup state and expected providers without repairing anything."""
    state = _collect_local_and_identity(
        root=root,
        gcloud_runner=gcloud_runner,
        adc_checker=adc_checker,
    )
    settings = state["settings"]
    deploy = state["deploy"]
    saved_gcloud = state["saved_gcloud"]
    local_issues = state["local_issues"]
    has_identity = bool(state["has_identity"])
    active = state["active"]
    adc = state["adc"]
    identity_issues = state["identity_issues"]
    project = state["project"]
    issues = state["issues"]
    assert isinstance(settings, Mapping)
    assert isinstance(deploy, Mapping)
    assert isinstance(saved_gcloud, Mapping)
    assert isinstance(local_issues, list)
    assert isinstance(active, Mapping)
    assert isinstance(adc, Mapping)
    assert isinstance(identity_issues, list)
    assert isinstance(issues, list)

    print(ui.heading("Lagniappe setup doctor") + " " + ui.secondary("(read-only)"))
    if local_issues:
        print(ui.warning("Local generated state: drift detected"))
        for issue in local_issues:
            print(ui.info(f"  - {issue}"))
    else:
        print(ui.success("Local generated state: verified"))

    if has_identity:
        print(
            ui.value(
                "Active gcloud configuration",
                f"{active.get('configuration') or '(unavailable)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "Active gcloud account",
                f"{active.get('account') or '(unavailable)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "Active gcloud project",
                f"{active.get('project') or '(unavailable)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "ADC principal",
                f"{adc.get('principal') or '(unavailable)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "ADC project", f"{adc.get('project') or '(unavailable)'}", verbatim=True
            )
        )
        print(
            ui.value(
                "ADC quota project",
                f"{adc.get('quota_project') or '(unavailable)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "Saved installer",
                f"{settings.get('INSTALLER_EMAIL') or '(not configured)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "Saved deployer",
                f"{settings.get('DEPLOYER_EMAIL') or '(not configured)'}",
                verbatim=True,
            )
        )
        print(
            ui.value(
                "Saved owner",
                f"{settings.get('ADMIN_EMAIL') or '(not configured)'}",
                verbatim=True,
            )
        )
        if identity_issues:
            print(ui.error("Identity state: drift detected"))
            for issue in identity_issues:
                print(ui.info(f"  - {issue}"))
        else:
            print(ui.success("Identity state: verified"))
    else:
        print(ui.error("Identity state: unavailable"))

    if identity_issues:
        command = "auth" if settings and saved_gcloud else "repair"
        print(ui.value(
            "Authentication command" if command == "auth" else "Repair command",
            setup_command(command),
            action=True,
            verbatim=True,
            standalone=True,
        ))
        return 1

    print(ui.heading("Expected target and provider resources:"))
    for line in expected_resource_lines(
        settings,
        deploy=deploy,
        gcloud_config=saved_gcloud,
    ):
        label, _, value = line.partition(": ")
        print(ui.value(label, value, verbatim=True))

    provider_report, provider_issues = _collect_provider_state(
        settings, project, provider_checker=provider_checker
    )
    issues.extend(provider_issues)

    if provider_report:
        print(
            ui.warning("Provider state: drift detected or unavailable")
            if provider_issues
            else ui.success("Provider state: verified")
        )
        for name in sorted(provider_report):
            state_val = provider_report[name].get("state")
            outcome = ui.styled(
                str(state_val).lower().replace("_", " "),
                "green" if state_val == "AVAILABLE" else "yellow",
            )
            print(ui.info(f"  {name}: {outcome}"))
    elif project:
        print(ui.warning("Provider state: drift detected or unavailable"))
    else:
        print(ui.warning("Provider state: unavailable"))

    if issues:
        print(
            ui.value(
                "Repair command",
                setup_command("repair"),
                action=True,
                verbatim=True,
                standalone=True,
            )
        )
        return 1
    print(ui.success("Doctor result: verified"))
    return 0
