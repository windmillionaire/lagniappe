"""Transactional installer ADC with explicit account, project and transaction.

The orchestrator decides when operator permissions justify committing credentials.
"""

from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import subprocess
import time

from runner import presentation as ui
from runner.adc import (
    default_adc_credentials_path,
    isolated_gcloud_adc_config,
    save_adc_credentials_file,
)
from runner.presentation import output as print
from runner.context import GCLOUD_CLI, format_command
from installer import wrap_text
from installer.setup_target import SetupTarget
from installer.commands import run_gcloud_command, _fail, _google_cloud_terms_repair_action
from installer.errors import GCLOUD_TIMEOUT

ADC_QUOTA_TIMEOUT = 60

ADC_PROJECT_PROPAGATION_DELAYS = (2, 4, 8, 15, 20)

ADC_LOGIN_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/cloud-platform",
)

GOOGLE_AUTH_PERMISSION_GUIDANCE = (
    "On Google's permission screen, choose Select all if it appears, then "
    "Continue or Allow. This authorizes setup on this computer; it does not "
    "give the Lagniappe maintainer access."
)


def _adc_credentials_path():
    override = str(os.environ.get("CLOUDSDK_CONFIG") or "").strip()
    if override:
        return Path(override).expanduser() / "application_default_credentials.json"
    from config import repository_adc_path

    return repository_adc_path()


def _uses_isolated_adc_path(path: Path) -> bool:
    override = str(os.environ.get("CLOUDSDK_CONFIG") or "").strip()
    if override:
        direct_path = Path(override).expanduser() / "application_default_credentials.json"
        try:
            if path.expanduser().resolve() == direct_path.resolve():
                return False
        except OSError:
            pass
    return True


class _AdcCredentialTransaction:
    """Restore or remove ADC when setup cannot confirm the selected operator."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path or _adc_credentials_path())
        self.captured = False
        self.previous = None
        self.committed = False
        self.refresh_required = False
        self._previous_gac: str | None = None
        self._touched_gac = False

    def capture(self) -> None:
        if self.captured:
            return
        self.captured = True
        self.previous = self.path.read_bytes() if self.path.is_file() else None
        self._previous_gac = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")

    def activate_env(self) -> None:
        if not _uses_isolated_adc_path(self.path) or not self.path.is_file():
            return
        current = str(os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
        if current:
            try:
                if Path(current).expanduser().resolve() != self.path.expanduser().resolve():
                    return
            except OSError:
                return
        if not self._touched_gac and not self.captured:
            self._previous_gac = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(self.path)
        self._touched_gac = True

    def _restore_env(self) -> None:
        if not self._touched_gac:
            return
        if self._previous_gac is None:
            os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
        else:
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = self._previous_gac
        self._touched_gac = False

    def reject_current(self) -> None:
        if not self.captured:
            self.captured = True
            self.previous = None
            self._previous_gac = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")

    def commit(self) -> None:
        self.committed = True
        self.previous = None

    def rollback(self) -> None:
        if self.committed or not self.captured:
            return
        self._restore_env()
        if self.previous is None:
            self.path.unlink(missing_ok=True)
            print(
                ui.warning(wrap_text(
                    "ADC validation failed; removed the unconfirmed Application "
                    "Default Credentials so the next setup run will reopen "
                    "authentication."
                ))
            )
            return

        from config import _atomic_write_text

        _atomic_write_text(
            self.path,
            self.previous.decode("utf-8"),
            owner_only=True,
        )
        print(
            ui.warning(wrap_text(
                "ADC validation failed; restored the Application Default "
                "Credentials that were present before setup authentication."
            ))
        )


@contextmanager
def _adc_auth_transaction(path=None):
    transaction = _AdcCredentialTransaction(path)
    try:
        yield transaction
    finally:
        transaction.rollback()


def _adc_login_command(account, project_id, *, force=False):
    command = [GCLOUD_CLI, "auth", "application-default", "login"]
    if account and not force:
        command.append(account)
    if project_id:
        command.append(f"--project={project_id}")
    command.append(f"--scopes={','.join(ADC_LOGIN_SCOPES)}")
    return format_command(command)


def _run_adc_login(account, project_id=None, *, transaction, force=False):
    from installer import GCLOUD_CLI

    transaction.capture()
    command = [
        GCLOUD_CLI or "gcloud",
        "auth",
        "application-default",
        "login",
    ]
    if account and not force:
        command.append(account)
    if project_id:
        command.append(f"--project={project_id}")
    command.append(f"--scopes={','.join(ADC_LOGIN_SCOPES)}")
    if _uses_isolated_adc_path(transaction.path):
        with isolated_gcloud_adc_config() as temp_adc:
            with ui.pause_progress():
                result = subprocess.run(command, check=False, timeout=GCLOUD_TIMEOUT)
            if result.returncode == 0 and temp_adc.is_file():
                save_adc_credentials_file(temp_adc, transaction.path)
        if result.returncode == 0:
            transaction.activate_env()
        return result
    with ui.pause_progress():
        return subprocess.run(command, check=False, timeout=GCLOUD_TIMEOUT)


def _run_adc_quota_project(quota_project_command, *, transaction):
    if _uses_isolated_adc_path(transaction.path):
        seed_path = (
            transaction.path
            if transaction.path.is_file()
            else default_adc_credentials_path()
        )
        if not seed_path.is_file():
            seed_path = None
        with isolated_gcloud_adc_config(seed_adc_path=seed_path) as temp_adc:
            result = run_gcloud_command(
                quota_project_command,
                check=False,
                timeout=ADC_QUOTA_TIMEOUT,
            )
            if result.returncode == 0 and temp_adc.is_file():
                transaction.capture()
                save_adc_credentials_file(temp_adc, transaction.path)
        if result.returncode == 0:
            transaction.activate_env()
        return result
    return run_gcloud_command(
        quota_project_command,
        check=False,
        timeout=ADC_QUOTA_TIMEOUT,
    )


def _get_current_account_email(credentials=None):
    """Resolve the ADC principal email from the credential's access token."""
    import google.auth
    from google.auth.transport.requests import Request
    from google.auth.exceptions import RefreshError
    from installer.utils import install_if_missing

    scopes = ["https://googleapis.com/auth/userinfo.email", "openid"]
    if credentials is None:
        credentials, _ = google.auth.default(scopes=scopes)

    if hasattr(credentials, "service_account_email"):
        return credentials.service_account_email
    if hasattr(credentials, "signer_email"):
        return credentials.signer_email

    install_if_missing("requests", "HTTP library for Python")
    import requests

    auth_request = Request()
    try:
        credentials.refresh(auth_request)
    except RefreshError:
        return None

    if credentials.token:
        response = requests.get(
            "https://oauth2.googleapis.com/tokeninfo",
            params={"access_token": credentials.token},
            timeout=5,
        )
        if response.status_code == 200:
            return response.json().get("email")

    return None


def _adc_identity():
    """Return a secret-free structured view of Application Default Credentials."""
    from installer.utils import install_if_missing

    install_if_missing(
        "google.auth", "Google authentication library", package_name="google-auth"
    )
    import google.auth

    try:
        from config import local_adc_environment

        adc_context = (
            local_adc_environment()
            if not str(os.environ.get("CLOUDSDK_CONFIG") or "").strip()
            else nullcontext()
        )
        with adc_context:
            credentials, project_id = google.auth.default(
                scopes=[
                    "https://www.googleapis.com/auth/cloud-platform",
                    "https://www.googleapis.com/auth/userinfo.email",
                    "openid",
                ]
            )
        principal = _get_current_account_email(credentials)
        return {
            "state": "success",
            "principal": principal,
            "project": project_id,
            "quota_project": getattr(credentials, "quota_project_id", None),
            "error": None,
        }
    except Exception as error:
        return {
            "state": "error",
            "principal": None,
            "project": None,
            "quota_project": None,
            "error": str(error),
        }


def _set_adc_quota_project(target: SetupTarget, sp, *, transaction):
    from installer import FORMATTER

    f = FORMATTER.initialize()
    account, project_id = target.account, target.project_id
    adc_refreshed = False

    def refresh_adc(reason, *, force=False):
        nonlocal adc_refreshed
        sp.write(f.warning(reason))
        sp.write(f.warning(GOOGLE_AUTH_PERMISSION_GUIDANCE))
        sp.write(
            wrap_text(
                "Opening browser to authenticate ADC with the selected CLI account:"
            )
        )
        sp.write(
            f"  {_adc_login_command(account, project_id, force=force)}"
        )

        stop_spinner = getattr(sp, "stop", None)
        if callable(stop_spinner):
            stop_spinner()
        try:
            if force:
                adc_login_result = _run_adc_login(
                    account,
                    project_id,
                    force=True,
                    transaction=transaction,
                )
            else:
                adc_login_result = _run_adc_login(account, project_id, transaction=transaction)
        finally:
            start_spinner = getattr(sp, "start", None)
            if callable(start_spinner):
                start_spinner()

        if adc_login_result.returncode != 0:
            sp.write(f.error(wrap_text("ADC login did not complete.")))
            sp.write(
                wrap_text(
                    "Setup could not refresh Application Default Credentials automatically."
                )
            )
            sp.fail()
            _fail(
                "ADC authentication did not complete.",
                repair_action=_google_cloud_terms_repair_action(account),
            )
        adc_refreshed = True

    new_project_refresh = False
    if transaction.refresh_required:
        transaction.refresh_required = False
        new_project_refresh = True
        refresh_adc(
            "A new project was selected. Refreshing Application Default "
            "Credentials for this installation.",
            force=True,
        )

    quota_project_command = [
        "auth",
        "application-default",
        "set-quota-project",
        project_id,
        "--quiet",
    ]
    sp.write(f.info(wrap_text(f"Setting ADC quota project to '{project_id}'...")))
    quota_project_result = _run_adc_quota_project(
        quota_project_command,
        transaction=transaction,
    )
    if quota_project_result.returncode != 0 and new_project_refresh:
        for delay in ADC_PROJECT_PROPAGATION_DELAYS:
            sp.write(
                f.info(
                    "The new project is still becoming available to ADC; "
                    f"retrying in {delay} seconds..."
                )
            )
            time.sleep(delay)
            quota_project_result = _run_adc_quota_project(
                quota_project_command,
                transaction=transaction,
            )
            if quota_project_result.returncode == 0:
                break

    if quota_project_result.returncode != 0:
        detail = (
            quota_project_result.stderr or quota_project_result.stdout or ""
        ).strip()
        if adc_refreshed:
            sp.write(
                f.error(
                    wrap_text(
                        "The selected project did not become available to ADC in "
                        "time. Run setup again to resume."
                    )
                )
            )
            if detail:
                sp.write(f.warning(detail.splitlines()[0]))
            sp.fail()
            _fail()

        refresh_adc(
            "ADC is separate from the active gcloud CLI login and could not "
            "use the selected quota project."
        )

        sp.write(
            f.info(wrap_text("Retrying the ADC quota project after authentication..."))
        )
        quota_project_result = _run_adc_quota_project(
            quota_project_command,
            transaction=transaction,
        )
        if quota_project_result.returncode != 0:
            detail = (
                quota_project_result.stderr
                or quota_project_result.stdout
                or ""
            ).strip()
            sp.write(
                f.error(
                    wrap_text(
                        "ADC login completed, but setup still could not set the ADC quota project."
                    )
                )
            )
            if detail:
                sp.write(
                    f.warning(
                        wrap_text(f"Google Cloud returned: {detail.splitlines()[0]}")
                    )
                )
            sp.write(
                wrap_text(
                    "Verify the selected account can access the project, then run setup again."
                )
            )
            sp.fail()
            _fail()

    sp.write(f.info(wrap_text("Reading the local ADC identity...")))
    identity = _adc_identity()
    mismatches = []
    if identity["state"] != "success":
        mismatches.append(identity["error"] or "ADC unavailable")
    else:
        if (identity["principal"] or "").casefold() != account.casefold():
            mismatches.append(
                f"principal={identity['principal'] or '(unknown)'}"
            )
        if identity["project"] != project_id:
            mismatches.append(
                f"project={identity['project'] or '(unset)'}"
            )
        if identity["quota_project"] != project_id:
            mismatches.append(
                f"quota_project={identity['quota_project'] or '(unset)'}"
            )

    if mismatches:
        refresh_adc(
            "ADC identity does not match the selected CLI account and target: "
            + ", ".join(mismatches)
        )
        sp.write(f.info(wrap_text("Rechecking the ADC quota project and identity...")))
        quota_project_result = _run_adc_quota_project(
            quota_project_command,
            transaction=transaction,
        )
        identity = _adc_identity()

    if (
        quota_project_result.returncode != 0
        or identity["state"] != "success"
        or (identity["principal"] or "").casefold() != account.casefold()
        or identity["project"] != project_id
        or identity["quota_project"] != project_id
    ):
        sp.write(
            f.error(
                wrap_text(
                    "ADC still does not match the selected CLI account and target project."
                )
            )
        )
        sp.fail()
        _fail()

    return identity


def _ensure_adc_principal(target: SetupTarget, *, transaction):
    """Authenticate ADC explicitly when it is not the selected CLI principal."""
    account, project_id = target.account, target.project_id
    from installer import FORMATTER

    f = FORMATTER.initialize()
    identity = _adc_identity()
    if (
        identity["state"] == "success"
        and (identity["principal"] or "").casefold() == account.casefold()
    ):
        return identity

    actual = (
        identity["principal"]
        if identity["state"] == "success"
        else f"(error: {identity['error']})"
    )
    print(
        f.warning(
            wrap_text(
                "Application Default Credentials use a different principal. "
                f"CLI={account}; ADC={actual or '(unknown)'}."
            )
        )
    )
    print(
        f.info(
            "Opening explicit ADC authentication for the selected CLI account:\n"
            f"  {_adc_login_command(account, project_id)}"
        )
    )
    print(f.warning(GOOGLE_AUTH_PERMISSION_GUIDANCE))
    result = _run_adc_login(account, project_id, transaction=transaction)
    if result.returncode != 0:
        print(f.error(wrap_text("ADC authentication did not complete.")))
        _fail(
            "ADC authentication did not complete.",
            repair_action=_google_cloud_terms_repair_action(account),
        )

    identity = _adc_identity()
    if (
        identity["state"] != "success"
        or (identity["principal"] or "").casefold() != account.casefold()
    ):
        print(
            f.error(
                wrap_text(
                    "ADC principal still does not match the selected gcloud CLI account."
                )
            )
        )
        _fail()
    return identity

