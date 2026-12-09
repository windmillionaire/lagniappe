"""Installer gcloud command execution and prerequisite checks."""

from collections.abc import Callable, Sequence
import subprocess
import time
from typing import Literal, Never, overload

from runner import presentation as ui
from runner.presentation import output as print
from runner.console import wrap_text

from . import GCLOUD_CLI
from .errors import (
    GCLOUD_TIMEOUT,
    ProviderTransientError,
    SetupError,
    classify_provider_error,
    retry_provider_call,
)


def check_gcloud_cli() -> None:
    if not GCLOUD_CLI:
        print(
            ui.error(wrap_text(
                "gcloud CLI not found. Please install and configure the Google Cloud SDK."
            ))
        )
        raise SetupError(
            "gcloud CLI not found. Install the Google Cloud CLI and retry."
        )


@overload
def run_gcloud_command(command: list[str], check: Literal[True] = True, timeout: float = GCLOUD_TIMEOUT) -> subprocess.CompletedProcess[str]: ...


@overload
def run_gcloud_command(command: list[str], check: bool, timeout: float = GCLOUD_TIMEOUT) -> subprocess.CompletedProcess[str] | subprocess.CalledProcessError: ...


def run_gcloud_command(
    command: list[str],
    check: bool = True,
    timeout: float = GCLOUD_TIMEOUT,
) -> subprocess.CompletedProcess[str] | subprocess.CalledProcessError:
    """Run a shell command and return the result."""
    if GCLOUD_CLI is None:
        raise SetupError("gcloud CLI not found. Install the Google Cloud CLI and retry.")
    try:
        result = subprocess.run(
            [GCLOUD_CLI] + command,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            check=check,
            timeout=timeout,
        )
        return result
    except subprocess.CalledProcessError as e:
        if check:
            raise classify_provider_error(
                e,
                message=(
                    f"gcloud {' '.join(command)} failed: "
                    f"{(e.stderr or '').strip() or e}"
                ),
            ) from e
        return e
    except subprocess.TimeoutExpired as error:
        raise classify_provider_error(
            error,
            message=f"gcloud {' '.join(command)} timed out after {timeout} seconds.",
        ) from error


_BILLING_PROJECT_FALLBACK_MARKERS = (
    "user_project_denied",
    "user_project_invalid",
    "serviceusage.services.use",
    "serviceusage.serviceusageconsumer",
    "service_disabled",
    "api_disabled",
    "has not been used in project",
)


def _is_billing_project_fallback_error(detail: object) -> bool:
    """Return True when gcloud rejected --billing-project for quota/API reasons."""
    stderr = getattr(detail, "stderr", None) or ""
    output = getattr(detail, "output", None) or ""
    normalized = f"{detail or ''} {stderr} {output}".casefold()
    return any(marker in normalized for marker in _BILLING_PROJECT_FALLBACK_MARKERS)


def _invoke_gcloud_runner(
    execute: Callable[
        ..., subprocess.CompletedProcess[str] | subprocess.CalledProcessError
    ],
    command: list[str],
    *,
    check: bool,
    timeout: float | None,
) -> subprocess.CompletedProcess[str] | subprocess.CalledProcessError:
    if timeout is None:
        return execute(command, check=check)
    return execute(command, check=check, timeout=timeout)


@overload
def run_gcloud_with_billing_project(
    command: Sequence[str],
    billing_project: str,
    *,
    check: Literal[True] = True,
    timeout: float | None = None,
    runner: Callable[
        ..., subprocess.CompletedProcess[str] | subprocess.CalledProcessError
    ]
    | None = None,
    retry_transient: bool = True,
    attempts: int = 4,
    delays: Sequence[float] = (1, 2, 4),
    sleep: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[str]: ...


@overload
def run_gcloud_with_billing_project(
    command: Sequence[str],
    billing_project: str,
    *,
    check: bool,
    timeout: float | None = None,
    runner: Callable[
        ..., subprocess.CompletedProcess[str] | subprocess.CalledProcessError
    ]
    | None = None,
    retry_transient: bool = True,
    attempts: int = 4,
    delays: Sequence[float] = (1, 2, 4),
    sleep: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[str] | subprocess.CalledProcessError: ...


def run_gcloud_with_billing_project(
    command: Sequence[str],
    billing_project: str,
    *,
    check: bool = True,
    timeout: float | None = None,
    runner: Callable[
        ..., subprocess.CompletedProcess[str] | subprocess.CalledProcessError
    ]
    | None = None,
    retry_transient: bool = True,
    attempts: int = 4,
    delays: Sequence[float] = (1, 2, 4),
    sleep: Callable[[float], None] | None = None,
) -> subprocess.CompletedProcess[str] | subprocess.CalledProcessError:
    """Run a gcloud command billed to ``billing_project`` with clean fallback.

    ``gcloud projects *`` disables user-project quota by default so project
    creation works before a project exists, which routes read quota onto the
    shared Google Cloud SDK OAuth project. Post-bootstrap lookups pass
    ``--billing-project`` so they use the installation's own quota, falling
    back once if the caller lacks ``serviceusage.services.use`` or the API is
    disabled on that project, and retrying transient provider failures.
    """
    execute = runner or run_gcloud_command
    base_command = list(command)
    project = str(billing_project or "").strip()
    use_billing_project = bool(project) and not any(
        arg.startswith("--billing-project") for arg in base_command
    )

    def run_once() -> subprocess.CompletedProcess[str] | subprocess.CalledProcessError:
        nonlocal use_billing_project
        active_command = (
            [*base_command, f"--billing-project={project}"]
            if use_billing_project
            else list(base_command)
        )
        if check:
            try:
                return _invoke_gcloud_runner(
                    execute, active_command, check=True, timeout=timeout
                )
            except Exception as error:
                if use_billing_project and _is_billing_project_fallback_error(error):
                    use_billing_project = False
                    return _invoke_gcloud_runner(
                        execute, list(base_command), check=True, timeout=timeout
                    )
                raise

        result = _invoke_gcloud_runner(
            execute, active_command, check=False, timeout=timeout
        )
        if use_billing_project and getattr(result, "returncode", 0) != 0:
            detail = (
                getattr(result, "stderr", "")
                or getattr(result, "stdout", "")
                or ""
            )
            if _is_billing_project_fallback_error(detail):
                use_billing_project = False
                return _invoke_gcloud_runner(
                    execute, list(base_command), check=False, timeout=timeout
                )
        return result

    if not retry_transient:
        return run_once()

    sleep_fn = sleep or time.sleep
    if check:
        return retry_provider_call(
            run_once,
            description=f"Run gcloud {' '.join(base_command[:2])}",
            attempts=attempts,
            delays=delays,
            sleep=sleep_fn,
        )

    last_result: subprocess.CompletedProcess[str] | subprocess.CalledProcessError | None = None
    for attempt in range(max(1, attempts)):
        last_result = run_once()
        if getattr(last_result, "returncode", 0) == 0:
            return last_result
        detail = (
            getattr(last_result, "stderr", "")
            or getattr(last_result, "stdout", "")
            or ""
        )
        classified = classify_provider_error(RuntimeError(detail), message=detail)
        if (
            not isinstance(classified, ProviderTransientError)
            or attempt == max(1, attempts) - 1
        ):
            return last_result
        sleep_fn(delays[min(attempt, len(delays) - 1)])
    assert last_result is not None
    return last_result


GOOGLE_CLOUD_TERMS_URL = "https://console.developers.google.com/terms/cloud"


def _fail(
    message: str = "Setup configuration failed.", *, repair_action: str | None = None
) -> Never:
    raise SetupError(message, repair_action=repair_action)


def _is_google_cloud_terms_error(detail: object) -> bool:
    """Recognize Google's account-level Cloud service-terms rejection."""
    normalized = str(detail or "").casefold()
    return any(
        marker in normalized
        for marker in (
            "ureq_tos_not_accepted",
            "tos_id=cloud",
            "terms of service 'cloud' must be accepted",
        )
    )


def _google_cloud_terms_repair_action(account: str) -> str:
    """Return safe first-use guidance for the exact selected Cloud identity."""
    from runner.context import setup_command

    return (
        f"Sign in as '{account}' at {GOOGLE_CLOUD_TERMS_URL}, accept the "
        f"Google Cloud service terms, then rerun {setup_command()}."
    )
