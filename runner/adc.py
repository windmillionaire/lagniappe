"""Application Default Credentials alignment for repository-local commands."""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import TYPE_CHECKING

from runner import presentation as ui
from runner.console import wrap_text
from runner.context import GCLOUD_CLI, format_command, python_command, setup_command
from runner.presentation import output as print
from runner.process import run_command

if TYPE_CHECKING:
    from google.auth.credentials import Credentials
    from google.auth.transport.requests import Request
    from requests import Response


ADC_SCOPES = (
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "openid",
)
ADC_TOKEN_INFO_URL = "https://oauth2.googleapis.com/tokeninfo"
_SKIPPED_GCLOUD_CONFIG_DIRS = frozenset({"logs", "cache", "virtenv"})
_ADC_FILENAME = "application_default_credentials.json"
_MAX_GCLOUD_COPY_DEPTH = 10


def default_gcloud_config_dir() -> Path:
    """Return the active gcloud CLI configuration directory."""
    override = str(os.environ.get("CLOUDSDK_CONFIG") or "").strip()
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        app_data = str(os.environ.get("APPDATA") or "").strip()
        if app_data:
            return Path(app_data) / "gcloud"
    return Path.home() / ".config" / "gcloud"


def default_adc_credentials_path() -> Path:
    """Return the default gcloud Application Default Credentials file path."""
    return default_gcloud_config_dir() / _ADC_FILENAME


def _same_path(candidate: str | Path, target: Path) -> bool:
    try:
        return Path(candidate).expanduser().resolve() == target.expanduser().resolve()
    except OSError:
        return False


def _copy_gcloud_config_tree(
    source: Path,
    destination: Path,
    *,
    depth: int = 0,
    visited: set[Path] | None = None,
) -> None:
    if depth > _MAX_GCLOUD_COPY_DEPTH:
        return
    try:
        resolved = source.resolve()
    except OSError:
        return
    seen = visited if visited is not None else set()
    if resolved in seen:
        return
    seen.add(resolved)
    try:
        entries = list(source.iterdir())
    except OSError:
        seen.discard(resolved)
        return
    try:
        for child in entries:
            if child.name in _SKIPPED_GCLOUD_CONFIG_DIRS:
                continue
            if depth == 0 and child.name == _ADC_FILENAME:
                continue
            try:
                child_stat = child.stat()
            except OSError:
                continue
            output = destination / child.name
            if stat.S_ISDIR(child_stat.st_mode):
                output.mkdir(exist_ok=True)
                if os.name != "nt":
                    os.chmod(output, 0o700)
                _copy_gcloud_config_tree(
                    child,
                    output,
                    depth=depth + 1,
                    visited=seen,
                )
            elif stat.S_ISREG(child_stat.st_mode):
                try:
                    raw = child.read_bytes()
                except OSError:
                    continue
                output.write_bytes(raw)
                if os.name != "nt":
                    os.chmod(output, 0o600)
    finally:
        seen.discard(resolved)


@contextmanager
def isolated_gcloud_adc_config(
    *,
    seed_adc_path: Path | None = None,
) -> Generator[Path]:
    """Run ADC login/quota commands in a private CLOUDSDK_CONFIG copy.

    The active gcloud CLI credentials and configurations are copied so
    ``set-quota-project`` can authenticate without touching the global
    ``application_default_credentials.json``.
    """
    source_dir = default_gcloud_config_dir()
    previous_cloudsdk_config = os.environ.get("CLOUDSDK_CONFIG")
    previous_gac = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    with tempfile.TemporaryDirectory(prefix="lagniappe-adc-") as temp_name:
        temp_dir = Path(temp_name)
        if os.name != "nt":
            os.chmod(temp_dir, 0o700)
        if source_dir.is_dir():
            _copy_gcloud_config_tree(source_dir, temp_dir)
        temp_adc = temp_dir / _ADC_FILENAME
        if seed_adc_path is not None and seed_adc_path.is_file():
            temp_adc.write_bytes(seed_adc_path.read_bytes())
            if os.name != "nt":
                os.chmod(temp_adc, 0o600)
        os.environ["CLOUDSDK_CONFIG"] = str(temp_dir)
        os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
        try:
            yield temp_adc
        finally:
            if previous_cloudsdk_config is None:
                os.environ.pop("CLOUDSDK_CONFIG", None)
            else:
                os.environ["CLOUDSDK_CONFIG"] = previous_cloudsdk_config
            if previous_gac is None:
                os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
            else:
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = previous_gac


def save_adc_credentials_file(source: Path, destination: Path) -> None:
    """Atomically copy an ADC JSON file with owner-only permissions."""
    from config import _atomic_write_text

    _atomic_write_text(
        destination,
        source.read_text(encoding="utf-8"),
        owner_only=True,
    )


def read_adc_identity(
    *,
    auth_default: Callable[..., tuple[Credentials, str | None]] | None = None,
    request_factory: Callable[[], Request] | None = None,
    token_lookup: Callable[..., Response] | None = None,
) -> dict[str, str]:
    """Return a secret-free view of the current Application Default Credentials."""
    if auth_default is None:
        import google.auth

        auth_default = google.auth.default

    try:
        credentials, project = auth_default(scopes=list(ADC_SCOPES))
        principal = (
            getattr(credentials, "service_account_email", None)
            or getattr(credentials, "signer_email", None)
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
                    ADC_TOKEN_INFO_URL,
                    params={"access_token": credentials.token},
                    timeout=5,
                )
                if response.status_code == 200:
                    principal = response.json().get("email")

        return {
            "state": "success",
            "principal": str(principal or "").strip(),
            "project": str(project or "").strip(),
            "quota_project": str(
                getattr(credentials, "quota_project_id", None) or ""
            ).strip(),
        }
    except Exception as error:
        return {
            "state": "error",
            "principal": "",
            "project": "",
            "quota_project": "",
            "error": type(error).__name__,
        }


def _identity_mismatches(identity, *, principals, project):
    if identity.get("state") != "success":
        return ["ADC identity is unavailable"]

    mismatches = []
    principal = str(identity.get("principal") or "").casefold()
    if principal not in principals:
        mismatches.append(
            f"principal={identity.get('principal') or '(unknown)'}"
        )
    if identity.get("project") != project:
        mismatches.append(f"project={identity.get('project') or '(unset)'}")
    if identity.get("quota_project") != project:
        mismatches.append(
            f"quota_project={identity.get('quota_project') or '(unset)'}"
        )
    return mismatches


def ensure_gcloud_source_login(account: str, *, allow_login: bool = False) -> None:
    """Verify that the saved gcloud account can mint a fresh access token."""
    token_check = run_command(
        [GCLOUD_CLI or "gcloud", "auth", "print-access-token", account],
        check=False,
        timeout=60,
    )
    if token_check.returncode == 0:
        return

    login_command = [GCLOUD_CLI or "gcloud", "auth", "login", account, "--force"]
    if not allow_login:
        raise RuntimeError(
            f"The saved gcloud login for '{account}' needs to be refreshed. "
            "Setup stopped before making changes. Run "
            f"{setup_command('auth')}, then retry this setup command."
        )

    print(
        wrap_text(
            f"The saved gcloud login for '{account}' needs to be refreshed; "
            "opening account authentication:"
        )
    )
    print(f"  {ui.literal(format_command(login_command))}")
    result = run_command(
        login_command,
        check=False,
        capture_output=False,
        timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError("The saved gcloud account login did not complete.")
    token_check = run_command(
        [GCLOUD_CLI or "gcloud", "auth", "print-access-token", account],
        check=False,
        timeout=60,
    )
    if token_check.returncode != 0:
        raise RuntimeError(
            "The saved gcloud account still cannot refresh an access token."
        )


def _select_gcloud_auth_target(account, project):
    print(wrap_text(f"Selecting gcloud account '{account}'..."))
    run_command(
        [GCLOUD_CLI or "gcloud", "config", "set", "account", account],
        timeout=60,
    )
    ensure_gcloud_source_login(account, allow_login=True)

    print(wrap_text(f"Selecting gcloud project '{project}'..."))
    run_command(
        [GCLOUD_CLI or "gcloud", "config", "set", "project", project],
        timeout=60,
    )


def ensure_adc_target(
    account: str,
    project: str,
    *,
    allowed_principals: Sequence[str | None] = (),
    allow_login: bool | None = None,
    select_gcloud_target: bool = False,
    announce: bool = True,
    credentials_path: Path | None = None,
) -> dict[str, str]:
    """Align local ADC with the requested repository identity and project."""
    account = str(account or "").strip()
    project = str(project or "").strip()
    if not account or not project:
        raise RuntimeError("ADC alignment requires an account and project.")
    if not GCLOUD_CLI:
        raise RuntimeError("ADC alignment requires the gcloud CLI.")

    principals = {
        normalized.casefold()
        for value in (account, *allowed_principals)
        if (normalized := str(value or "").strip())
    }
    target_adc_path = (
        Path(credentials_path).expanduser().resolve()
        if credentials_path is not None
        else None
    )
    env_override = str(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    has_external_override = bool(env_override) and not (
        target_adc_path is not None and _same_path(env_override, target_adc_path)
    )
    managed_adc_path = None if has_external_override else target_adc_path
    if managed_adc_path is not None and managed_adc_path.is_file():
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(managed_adc_path)

    identity = read_adc_identity()
    principal = str(identity.get("principal") or "").casefold()
    needs_login = (
        identity.get("state") != "success"
        or principal not in principals
        or identity.get("project") != project
    )

    mismatches = _identity_mismatches(
        identity,
        principals=principals,
        project=project,
    )
    if not mismatches:
        if (
            managed_adc_path is not None
            and not managed_adc_path.is_file()
            and allow_login is True
        ):
            ambient_path = default_adc_credentials_path()
            if ambient_path.is_file():
                save_adc_credentials_file(ambient_path, managed_adc_path)
                os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(managed_adc_path)
        if announce:
            print(ui.success("Application Default Credentials verified"))
            print(ui.value("Account", identity["principal"], column=10, verbatim=True))
            print(ui.value("Project", project, column=10, verbatim=True))
        return identity

    if allowed_principals and allow_login is False:
        raise RuntimeError(
            "Application Default Credentials do not match this "
            f"checkout ({', '.join(mismatches)}). Run "
            f"{python_command('run.py', 'auth')} and retry."
        )

    login_command = [
        GCLOUD_CLI,
        "auth",
        "application-default",
        "login",
        account,
    ]
    login_command.append(f"--project={project}")
    if needs_login:
        if has_external_override:
            raise RuntimeError(
                "GOOGLE_APPLICATION_CREDENTIALS overrides the saved repository "
                "account. Remove the override or point it at an allowed "
                f"identity for project '{project}'."
            )
        allow_login = sys.stdin.isatty() if allow_login is None else allow_login
        if not allow_login:
            hint = (
                python_command("run.py", "auth")
                if allowed_principals
                else format_command(login_command)
            )
            raise RuntimeError(
                "Application Default Credentials do not match this checkout. "
                f"Run {hint} and retry."
            )

        if select_gcloud_target:
            _select_gcloud_auth_target(account, project)

    quota_command = [
        GCLOUD_CLI,
        "auth",
        "application-default",
        "set-quota-project",
        project,
        "--quiet",
    ]
    needs_quota_update = needs_login or identity.get("quota_project") != project

    def _apply_adc_commands() -> None:
        if needs_login:
            print(
                wrap_text(
                    "Application Default Credentials do not match this checkout; "
                    "opening the saved account login:"
                )
            )
            print(f"  {ui.literal(format_command(login_command))}")
            result = run_command(
                login_command,
                check=False,
                capture_output=False,
                timeout=600,
            )
            if result.returncode != 0:
                raise RuntimeError(
                    "Application Default Credentials login did not complete."
                )

        if needs_quota_update:
            result = run_command(quota_command, check=False, timeout=60)
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()
                raise RuntimeError(
                    "Could not set the Application Default Credentials quota "
                    f"project to '{project}'"
                    f"{f': {detail.splitlines()[0]}' if detail else ''}."
                )

    if managed_adc_path is not None:
        seed_path: Path | None = None
        if not needs_login:
            if managed_adc_path.is_file():
                seed_path = managed_adc_path
            else:
                ambient_path = default_adc_credentials_path()
                if ambient_path.is_file():
                    seed_path = ambient_path
        with isolated_gcloud_adc_config(seed_adc_path=seed_path) as temp_adc:
            _apply_adc_commands()
            if temp_adc.is_file():
                save_adc_credentials_file(temp_adc, managed_adc_path)
        if managed_adc_path.is_file():
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(managed_adc_path)
    else:
        _apply_adc_commands()

    identity = read_adc_identity()
    mismatches = _identity_mismatches(
        identity,
        principals=principals,
        project=project,
    )
    if mismatches:
        raise RuntimeError(
            "Application Default Credentials still do not match this checkout: "
            + ", ".join(mismatches)
            + "."
        )

    if announce:
        print(ui.success("Application Default Credentials verified"))
        print(ui.value("Account", identity["principal"], column=10, verbatim=True))
        print(ui.value("Project", project, column=10, verbatim=True))
    return identity
