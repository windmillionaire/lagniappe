"""AI configuration for Lagniappe.

This module provides the entry point for configuring AI settings,
including zero data retention mode.
"""

from runner import presentation as ui
from runner.presentation import output as print, read_input as input

from runner.console import format_prompt
from runner.context import setup_command
from installer import FORMATTER, wrap_text
from .errors import ProviderError
from .google_provider import (
    _api_request,
    _get_access_token,
    _google_request_headers,
)
from .package_install import install_if_missing
from .verify import prepare_existing_installation

VERTEX_AI_REGION = "us-central1"


def print_ai_cache_instructions(project_id: object) -> None:
    """Print a portable Python retry command for AI caching."""
    FORMATTER.initialize()
    print(
        wrap_text(
            f"\n{ui.info('Fix Application Default Credentials for project ')}"
            f"{project_id}, then retry the Python setup mode:"
        )
    )
    print(ui.literal(setup_command("ai")))


def _configure_ai_cache(sp):
    """Disable AI data caching in Vertex AI."""
    from config import SETTINGS

    f = FORMATTER.initialize()
    install_if_missing("requests", "HTTP library for Python")
    import requests

    project_id = SETTINGS.GCLOUD_CONFIG.get("PROJECT")
    if not project_id:
        sp.write(f.error(wrap_text("Google Cloud Project ID not found")))
        sp.fail()
        return False

    try:
        access_token = _get_access_token()
    except Exception as e:
        print(f.error("Failed to obtain access token", e), raw=True)
        print_ai_cache_instructions(project_id)
        sp.fail()
        return False

    if not access_token:
        print_ai_cache_instructions(project_id)
        sp.fail()
        return False

    headers = _google_request_headers(access_token, project_id, json_content=True)
    session = requests.Session()
    cache_url = (
        f"https://{VERTEX_AI_REGION}-aiplatform.googleapis.com/v1/"
        f"projects/{project_id}/cacheConfig"
    )
    payload = {
        "name": f"projects/{project_id}/cacheConfig",
        "disableCache": True,
    }

    try:
        _api_request(
            session,
            "PATCH",
            cache_url,
            headers,
            payload,
            retry_label="Vertex AI cache configuration",
        )
    except ProviderError as error:
        print(f.error(wrap_text(f"API request failed: PATCH {cache_url}")))
        print(f.error(str(error)))
        print_ai_cache_instructions(project_id)
        sp.fail()
        return False

    sp.ok("AI data caching disabled")
    print(
        wrap_text(
            "Review Google Cloud's zero data retention guidance for the remaining "
            "provider settings."
        )
    )
    return True


def configure_ai() -> int:
    """Entry point for AI configuration.

    Verify the installation, configure caching, and expose observability.
    """
    prepare_existing_installation()

    from config import SETTINGS
    from installer.optional import configure_ai_features
    from installer.deploy import deploy_to_app_engine
    from runner.context import setup_command

    f = FORMATTER.initialize()

    print(wrap_text(f"\n{ui.heading('AI configuration')}"))
    enabled = configure_ai_features()
    if not enabled:
        if (
            input(
                format_prompt("Deploy the AI access policy now? [Y/n]: ")
            ).casefold()
            != "n"
        ):
            deploy_to_app_engine(print_final_summary=False)
            print(ui.success("AI access policy deployed"))
        else:
            print(

                    "Saved locally. Apply the policy with "
                    f"{ui.literal(setup_command('update'))}."

            )
        return 0
    print(wrap_text("\nThis will configure Vertex AI data retention settings."))
    print(
        wrap_text(
            "Disabling data caching is one step toward zero data retention for "
            "Vertex AI prompts."
        )
    )

    print(
        wrap_text(
            f"\n{f.warning('Disabling caching may result in slightly slower responses.')}"
        )
    )

    consent = input(
        format_prompt(
            f"\n{'Disable AI data caching as a zero-retention control? [y/N]: '}"
        )
    )
    if consent.lower() == "y":
        feedback_text = ui.info("Disabling AI data caching")
        with f.progress(text=feedback_text) as sp:
            if not _configure_ai_cache(sp):
                return 1
    else:
        print(ui.status(wrap_text("Vertex AI cache configuration unchanged.")))

    SETTINGS.save()
    if (
        input(
            format_prompt("Deploy the AI access policy now? [Y/n]: ")
        ).casefold()
        != "n"
    ):
        deploy_to_app_engine(print_final_summary=False)
        print(ui.success("AI access policy deployed"))
    else:
        print(
            f"Saved locally. Apply the policy with {ui.literal(setup_command('update'))}."
        )
    return 0
