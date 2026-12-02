"""Agent-mode handlers for provider and credential setup subcommands.

Covers ``url``, ``email``, ``ai-email``, ``oauth``, and ``security`` using
strictly non-secret answers files, the one-shot localhost browser secret vault,
and resumable ``needs_input`` / ``needs_action`` checkpoints.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from config import SettingsDraft, constants
from config.ai_email import (
    ai_email_public_config,
    normalize_ai_email_config,
    normalize_email_address,
    normalize_email_domain,
)
from config.redis import RedisTLSConfigurationError, redis_tls_enabled, validate_redis_ca_cert
from config.secrets import uses_secret_manager
from installer.agent_mode import (
    EXIT_ERROR,
    EXIT_OK,
    AgentNeedsActionError,
    AgentNeedsInputError,
    MissingField,
    agent_stream_guard,
    as_bool,
    build_agent_vault_ready_callback,
    load_agent_answers,
    verify_no_leaked_secrets_on_disk,
)
from installer.errors import ProviderError, ProviderInvalidInput, ProviderTimeout, SetupError
from installer.secret_vault import (
    VaultSection,
    VaultSubmitResult,
    build_cloudflare_vault_section,
    build_email_vault_sections,
    build_install_vault_sections,
    build_redis_tls_vault_section,
    build_resend_ai_email_vault_section,
    parse_oauth_vault_inputs,
    run_secret_vault,
)
from installer.state import record_step

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

URL_ALLOWED_KEYS = frozenset(
    {
        "custom_domain",
        "dns_provider",
        "domain_ownership_verified",
        "manual_dns_configured",
        "skip_dns",
        "oauth_uris_updated",
        "deploy_now",
        "open_browser",
    }
)

EMAIL_ALLOWED_KEYS = frozenset(
    {
        "auth_email_provider",
        "auth_email_service",
        "auth_email_host",
        "auth_email_port",
        "auth_email_security",
        "auth_email_username",
        "auth_email_sender_email",
        "auth_email_sender_name",
        "auth_email_test_recipient",
        "configure_dmarc",
        "deploy_now",
        "open_browser",
    }
)

AI_EMAIL_ALLOWED_KEYS = frozenset(
    {
        "action",
        "ai_email_domain",
        "ai_email_domain_dedicated",
        "replace_inbound_key",
        "deploy_now",
        "open_browser",
    }
)

OAUTH_ALLOWED_KEYS = frozenset(
    {
        "deploy_now",
        "open_browser",
    }
)

SECURITY_ALLOWED_KEYS = frozenset(
    {
        "redis_tls",
        "paid_plan_confirmed",
        "redis_ca_cert_path",
        "redis_tls_disabled_in_cloud",
        "deploy_now",
        "open_browser",
    }
)

VaultRunner = Callable[
    [tuple[VaultSection, ...], Callable[[dict[str, str]], VaultSubmitResult]],
    VaultSubmitResult,
]


def _resolve_draft(draft: SettingsDraft | None) -> SettingsDraft:
    if draft is not None:
        return draft
    from config import SETTINGS

    return SETTINGS


def _save_app_settings(draft: SettingsDraft) -> None:
    from config import File

    draft.save(File.APP_SETTINGS_YAML)


def _effective_app_url(settings: Mapping[str, object]) -> str:
    custom_domain = str(settings.get("CUSTOM_DOMAIN") or "").strip()
    if custom_domain:
        return f"https://{custom_domain}"
    return str(settings.get("APP_URL") or "").strip()


def _local_yaml_hint(settings: Mapping[str, object]) -> list[str]:
    if uses_secret_manager(settings):
        return []
    return [
        "This installation still uses local_yaml secrets. Consider migrating to GCP Secret Manager: ./setup.sh --agent secrets migrate --json"
    ]


def _launch_vault(
    sections: tuple[VaultSection, ...],
    on_submit: Callable[[dict[str, str]], VaultSubmitResult],
    *,
    answers: Mapping[str, Any],
    json_output: bool,
    vault_runner: VaultRunner | None,
    title: str,
    subtitle: str,
) -> VaultSubmitResult:
    if vault_runner is not None:
        return vault_runner(sections, on_submit)
    open_browser = as_bool(answers.get("open_browser"), True)
    return run_secret_vault(
        sections,
        on_submit,
        open_browser=open_browser,
        on_ready=build_agent_vault_ready_callback(json_output=json_output),
        title=title,
        subtitle=subtitle,
    )


def _check_secret_leaks(settings: Mapping[str, object]) -> None:
    leaked = verify_no_leaked_secrets_on_disk(settings)
    if leaked:
        raise SetupError(
            "Aborted: secret keys were detected on disk (" + ", ".join(leaked) + ")."
        )


def _default_deploy_app() -> None:
    from installer.deploy import deploy_to_app_engine

    deploy_to_app_engine(print_final_summary=False)


def _format_app_engine_dns_records(
    domain: str, resource_records: list[dict[str, object]]
) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    for record in resource_records:
        records.append(
            {
                "type": str(record.get("type") or "").upper(),
                "name": str(record.get("name") or "").strip() or domain,
                "value": str(record.get("rrdata") or "").strip(),
            }
        )
    return records


def _ownership_error_detected(error: Exception) -> bool:
    text = str(error).casefold()
    markers = (
        "verified owner",
        "not verified",
        "verify domain",
        "ownership",
        "caller is not authorized to administer the domain",
        "search console",
    )
    return any(marker in text for marker in markers)


def run_agent_url(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    vault_runner: VaultRunner | None = None,
    list_verified_domains_fn: Callable[[str | None], list[str]] | None = None,
    get_mapping_fn: Callable[[str, str, str | None], dict[str, object] | None] | None = None,
    create_mapping_fn: Callable[[str], dict[str, Any]] | None = None,
    cloudflare_reconcile_fn: Callable[
        [str, str, list[dict[str, object]]], tuple[dict[str, object], list[str]]
    ]
    | None = None,
    setup_identity_fn: Callable[[str], object] | None = None,
    verify_oauth_fn: Callable[[str, str], object] | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Configure a custom domain non-interactively with browser vault Cloudflare DNS."""
    answers = load_agent_answers(answers_path, allowed_keys=URL_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    from installer.domain.gcp import domain_matches_verified_list
    from installer.domain.validation import validate_cloudflare_api_token, validate_domain

    existing_domain = str(active_draft.APP.get("CUSTOM_DOMAIN") or "").strip().lower()
    raw_domain = str(answers.get("custom_domain") or existing_domain).strip().lower().rstrip(".")
    raw_dns = str(answers.get("dns_provider") or "").strip().casefold()

    missing: list[MissingField] = []
    if not raw_domain or not validate_domain(raw_domain):
        missing.append(
            MissingField(
                key="custom_domain",
                label="Custom domain",
                help_text="Hostname for your Lagniappe site (for example, app.example.com).",
            )
        )
    if raw_dns not in {"cloudflare", "manual"}:
        default_dns = (
            "cloudflare"
            if active_draft.APP.get("CLOUDFLARE_ZONE_ID")
            or active_draft.APP.get("CLOUDFLARE_ACCOUNT_ID")
            else "cloudflare"
        )
        missing.append(
            MissingField(
                key="dns_provider",
                label="DNS provider mode",
                choices=("cloudflare", "manual"),
                default=default_dns,
                help_text=(
                    "Choose 'cloudflare' to automate DNS-only records via the one-shot "
                    "browser vault, or 'manual' to receive exact records to add yourself."
                ),
            )
        )
    if missing:
        raise AgentNeedsInputError(
            "Provide custom_domain and dns_provider in your answers file to configure a custom URL.",
            missing,
            context={"current_custom_domain": existing_domain or None},
        )

    project_id = str(
        active_draft.APP.get("GOOGLE_CLOUD_PROJECT")
        or active_draft.GCLOUD_CONFIG.get("PROJECT")
        or ""
    ).strip()
    account = str(active_draft.GCLOUD_CONFIG.get("ACCOUNT") or "").strip()

    with agent_stream_guard(json_output):
        if get_mapping_fn is None:
            from installer.domain.gcp import _get_domain_mapping as _gcp_get_mapping

            existing_mapping = (
                _gcp_get_mapping(project_id, raw_domain, account) if project_id else None
            )
        else:
            existing_mapping = get_mapping_fn(project_id, raw_domain, account)

        if list_verified_domains_fn is None:
            from installer.domain.gcp import list_verified_domains

            verified_domains = list_verified_domains(account or None)
        else:
            verified_domains = list_verified_domains_fn(account or None)

    ownership_confirmed = (
        existing_mapping is not None
        or domain_matches_verified_list(raw_domain, verified_domains)
        or as_bool(answers.get("domain_ownership_verified"), False)
    )
    if not ownership_confirmed:
        raise AgentNeedsActionError(
            f"Verify ownership of {raw_domain} in Google Search Console before creating the App Engine domain mapping.",
            action="verify_domain_ownership",
            instructions=(
                f"Sign in to Google Search Console as {account or 'your gcloud account'}.",
                "Add the registrable domain as a Domain property and publish the TXT verification record.",
                f"Confirm {account or 'your gcloud account'} is listed as an Owner under Settings > Users and permissions.",
                "Rerun this command once Search Console confirms ownership.",
            ),
            links=(
                {
                    "label": "Open Google Search Console",
                    "url": "https://search.google.com/search-console",
                },
            ),
            details={"domain": raw_domain, "required_account": account},
            resume_command="./setup.sh --agent url --answers <file> --json",
            resume_answers_hint={"domain_ownership_verified": True},
        )

    record_step("reconcile App Engine custom domain mapping")
    try:
        with agent_stream_guard(json_output):
            if create_mapping_fn is not None:
                mapping = create_mapping_fn(raw_domain)
            else:
                from installer import FORMATTER
                from installer.domain.gcp import create_gcp_domain_mapping

                f = FORMATTER.initialize()
                with f.progress(
                    text="Creating or discovering App Engine domain mapping",
                    success_text="App Engine domain mapping ready",
                ) as spinner:
                    mapping = create_gcp_domain_mapping(raw_domain, spinner)
                    spinner.ok()
    except ProviderError as error:
        if _ownership_error_detected(error):
            raise AgentNeedsActionError(
                f"Google Cloud reports {raw_domain} is not yet verified for {account or 'the active account'}.",
                action="verify_domain_ownership",
                instructions=(
                    f"Sign in to Google Search Console as {account or 'your gcloud account'} and verify the registrable domain as a Domain property.",
                    f"If the domain was verified under a different Google account, open its Domain property → Settings → Users and permissions and add {account or 'your gcloud account'} as an Owner.",
                    "Rerun this command once Search Console lists that account as an Owner.",
                ),
                links=(
                    {
                        "label": "Open Google Search Console",
                        "url": "https://search.google.com/search-console",
                    },
                ),
                details={"domain": raw_domain, "required_account": account},
                resume_command="./setup.sh --agent url --answers <file> --json",
                resume_answers_hint={"domain_ownership_verified": True},
            ) from error
        raise

    raw_records = mapping.get("resourceRecords")
    resource_records: list[dict[str, object]] = (
        [item for item in raw_records if isinstance(item, dict)]
        if isinstance(raw_records, list)
        else []
    )
    formatted_records = _format_app_engine_dns_records(raw_domain, resource_records)

    skip_dns = as_bool(answers.get("skip_dns"), False) or (
        raw_dns == "cloudflare"
        and existing_domain == raw_domain
        and bool(active_draft.APP.get("CLOUDFLARE_ZONE_ID"))
    )
    dns_reconciled_count = 0

    if not skip_dns:
        if raw_dns == "cloudflare":
            sections = (build_cloudflare_vault_section(raw_domain, purpose="dns"),)
            reconciled_holder: dict[str, Any] = {}

            def _on_cf_submit(values: dict[str, str]) -> VaultSubmitResult:
                token = values.get("cloudflare_api_token", "").strip()
                if not validate_cloudflare_api_token(token):
                    return VaultSubmitResult(
                        ok=False,
                        error="Enter a valid scoped Cloudflare API token.",
                        field_errors={
                            "cloudflare_api_token": "Cloudflare API token cannot be empty."
                        },
                    )
                try:
                    if cloudflare_reconcile_fn is not None:
                        zone, record_ids = cloudflare_reconcile_fn(
                            raw_domain, token, resource_records
                        )
                    else:
                        from installer.domain.cloudflare import (
                            get_cloudflare_zone,
                            reconcile_cloudflare_dns_records,
                        )

                        zone = get_cloudflare_zone(raw_domain, token)
                        record_ids = reconcile_cloudflare_dns_records(
                            raw_domain, zone, token, resource_records
                        )
                except Exception as error:
                    return VaultSubmitResult(
                        ok=False,
                        error=f"Cloudflare DNS reconciliation failed: {error}",
                        field_errors={
                            "cloudflare_api_token": "Confirm the token has Zone:DNS:Edit and Zone:Zone:Read for this domain."
                        },
                    )
                reconciled_holder["zone"] = zone
                reconciled_holder["count"] = len(record_ids)
                return VaultSubmitResult(
                    ok=True,
                    summary=(
                        f"Reconciled {len(record_ids)} DNS-only Cloudflare record(s) in zone {zone.get('name') or raw_domain}.",
                    ),
                )

            record_step("reconcile Cloudflare DNS via localhost browser vault")
            with agent_stream_guard(json_output):
                outcome = _launch_vault(
                    sections,
                    _on_cf_submit,
                    answers=answers,
                    json_output=json_output,
                    vault_runner=vault_runner,
                    title="Lagniappe Custom Domain — Cloudflare DNS Vault",
                    subtitle=(
                        f"Paste a scoped Cloudflare API token to reconcile DNS-only App Engine records for {raw_domain}."
                    ),
                )
            if not outcome.ok:
                return EXIT_ERROR, {
                    "status": "error",
                    "command": "url",
                    "code": "vault_failed",
                    "message": outcome.error or "Cloudflare credential vault did not complete.",
                }
            zone_obj = reconciled_holder.get("zone") or {}
            if isinstance(zone_obj, Mapping):
                if zone_obj.get("id"):
                    active_draft.APP["CLOUDFLARE_ZONE_ID"] = str(zone_obj["id"])
                cf_account = zone_obj.get("account")
                if isinstance(cf_account, Mapping) and cf_account.get("id"):
                    active_draft.APP["CLOUDFLARE_ACCOUNT_ID"] = str(cf_account["id"])
            dns_reconciled_count = int(reconciled_holder.get("count") or 0)
        else:
            if not as_bool(answers.get("manual_dns_configured"), False):
                raise AgentNeedsActionError(
                    f"Add the App Engine DNS records for {raw_domain} at your DNS provider (with proxying disabled), then rerun with manual_dns_configured: true.",
                    action="configure_manual_dns",
                    instructions=(
                        f"Add every DNS record listed in details.dns_records for {raw_domain} with proxying disabled and default TTL.",
                        "Set manual_dns_configured: true in your answers file and rerun this command.",
                    ),
                    details={"domain": raw_domain, "dns_records": formatted_records},
                    resume_command="./setup.sh --agent url --answers <file> --json",
                    resume_answers_hint={"manual_dns_configured": True},
                )
            active_draft.APP.pop("CLOUDFLARE_ZONE_ID", None)
            active_draft.APP.pop("CLOUDFLARE_ACCOUNT_ID", None)

    new_origin = f"https://{raw_domain}"
    new_redirect_uri = f"{new_origin}/users/google-signin"
    active_draft.APP["CUSTOM_DOMAIN"] = raw_domain
    active_draft.APP["GOOGLE_LOGIN_URI"] = new_redirect_uri
    _save_app_settings(active_draft)
    _check_secret_leaks(active_draft.APP)

    record_step("update Identity Platform authorized domain")
    with agent_stream_guard(json_output):
        if setup_identity_fn is not None:
            setup_identity_fn(new_origin)
        else:
            from installer.identity import setup_identity_platform

            setup_identity_platform(app_url=new_origin)

    google_signin_enabled = active_draft.APP.get("GOOGLE_SIGNIN_ENABLED", True) is True
    client_id = str(active_draft.APP.get("GOOGLE_CLIENT_ID") or "").strip()
    if google_signin_enabled and client_id and not as_bool(answers.get("oauth_uris_updated"), False):
        oauth_ok = True
        try:
            with agent_stream_guard(json_output):
                if verify_oauth_fn is not None:
                    verify_oauth_fn(client_id, new_redirect_uri)
                else:
                    from installer.admin import verify_oauth_web_client

                    verify_oauth_web_client(client_id, new_redirect_uri)
        except ProviderInvalidInput:
            oauth_ok = False
        if not oauth_ok:
            clients_url = (
                f"https://console.cloud.google.com/auth/clients?project={project_id}"
                if project_id
                else "https://console.cloud.google.com/auth/clients"
            )
            raise AgentNeedsActionError(
                f"Add https://{raw_domain} and {new_redirect_uri} to your Google OAuth Web client before deploying.",
                action="update_google_oauth_uris",
                instructions=(
                    "Open Google Auth Platform Clients and select your Web application OAuth client.",
                    f"Add Authorized JavaScript origin: {new_origin}",
                    f"Add Authorized redirect URI: {new_redirect_uri}",
                    "Save in Google Cloud Console, then rerun this command.",
                ),
                links=({"label": "Open Google Auth Platform Clients", "url": clients_url},),
                details={
                    "domain": raw_domain,
                    "client_id": client_id,
                    "oauth_uris": {
                        "javascript_origin": new_origin,
                        "redirect_uri": new_redirect_uri,
                    },
                },
                resume_command="./setup.sh --agent url --answers <file> --json",
                resume_answers_hint={"oauth_uris_updated": True, "skip_dns": True},
            )

    deploy_now = as_bool(answers.get("deploy_now"), True)
    deployed = False
    tls_status = "not_deployed"
    next_steps = _local_yaml_hint(active_draft.APP)
    if deploy_now:
        record_step("deploy custom domain configuration")
        try:
            with agent_stream_guard(json_output):
                (deploy_fn or _default_deploy_app)()
            deployed = True
            tls_status = "active"
        except ProviderTimeout as error:
            deployed = True
            tls_status = "pending"
            next_steps.append(
                f"Deployment succeeded, but managed TLS certificate activation is still pending ({error}). "
                "The default App Engine URL stays available while DNS and TLS settle."
            )
    else:
        next_steps.append("Run ./setup.sh --agent update --json to deploy the custom domain settings.")

    return EXIT_OK, {
        "status": "ok",
        "command": "url",
        "project_id": project_id,
        "custom_domain": raw_domain,
        "app_url": new_origin,
        "dns_provider": raw_dns,
        "dns_records_reconciled": dns_reconciled_count,
        "deployed": deployed,
        "tls_status": tls_status,
        "next_steps": next_steps,
        "message": (
            f"Custom domain https://{raw_domain} configured and deployed."
            if deployed
            else f"Custom domain https://{raw_domain} saved locally (deployment deferred)."
        ),
    }


def _build_candidate_non_secret_email(
    answers: Mapping[str, Any],
    settings: Mapping[str, object],
    provider: str,
) -> dict[str, Any]:
    app_name = str(settings.get("APP_NAME") or "Lagniappe").strip()
    admin_email = str(settings.get("ADMIN_EMAIL") or "").strip()
    existing = settings.get("AUTH_EMAIL_CONFIG")
    existing_map = existing if isinstance(existing, Mapping) else {}
    sender_name = str(
        answers.get("auth_email_sender_name")
        or existing_map.get("senderName")
        or app_name
    ).strip()

    if provider == "resend":
        return {
            "provider": "smtp",
            "service": "Resend",
            "host": "smtp.resend.com",
            "port": 465,
            "security": "ssl",
            "username": "resend",
            "senderEmail": str(answers.get("auth_email_sender_email") or "").strip(),
            "senderName": sender_name,
        }
    if provider == "custom_smtp":
        return {
            "provider": "smtp",
            "service": str(answers.get("auth_email_service") or "SMTP").strip(),
            "host": str(answers.get("auth_email_host") or "").strip(),
            "port": int(answers.get("auth_email_port") or 587),
            "security": str(answers.get("auth_email_security") or "starttls")
            .strip()
            .casefold(),
            "username": str(answers.get("auth_email_username") or "").strip(),
            "senderEmail": str(answers.get("auth_email_sender_email") or "").strip(),
            "senderName": sender_name,
        }
    sender_email = str(
        answers.get("auth_email_sender_email") or admin_email
    ).strip()
    username = str(answers.get("auth_email_username") or sender_email).strip()
    return {
        "provider": "smtp",
        "service": "Gmail",
        "host": "smtp.gmail.com",
        "port": 587,
        "security": "starttls",
        "username": username,
        "senderEmail": sender_email,
        "senderName": sender_name,
    }


def run_agent_email(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    vault_runner: VaultRunner | None = None,
    validate_smtp_fn: Callable[[Mapping[str, object], str], object] | None = None,
    cloudflare_dmarc_fn: Callable[[str, str], dict[str, object]] | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Configure or replace authentication-email delivery via the one-shot browser vault."""
    answers = load_agent_answers(answers_path, allowed_keys=EMAIL_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    custom_domain = str(active_draft.APP.get("CUSTOM_DOMAIN") or "").strip()
    provider = str(answers.get("auth_email_provider") or "").strip().casefold()

    missing: list[MissingField] = []
    if provider not in {"gmail", "resend", "custom_smtp"}:
        missing.append(
            MissingField(
                key="auth_email_provider",
                label="Authentication email provider",
                choices=("resend", "custom_smtp", "gmail"),
                default="resend" if custom_domain else "gmail",
                help_text="Provider for sign-in links and password resets.",
            )
        )
    elif provider == "resend":
        sender = str(answers.get("auth_email_sender_email") or "").strip()
        if not sender or not _EMAIL_PATTERN.fullmatch(sender):
            missing.append(
                MissingField(
                    key="auth_email_sender_email",
                    label="Verified Resend sender email",
                help_text=(
                    f"Sender address on your verified Resend sending domain "
                    f"(for example, noreply@mail.{custom_domain} — using a dedicated "
                    f"sending subdomain like mail.{custom_domain} avoids colliding with "
                    f"root-domain email, or use noreply@{custom_domain})."
                    if custom_domain
                    else "Sender address on your verified Resend sending domain "
                    "(for example, noreply@mail.example.com)."
                ),
                )
            )
    elif provider == "custom_smtp":
        for key, label, ftype in (
            ("auth_email_host", "SMTP server host", "string"),
            ("auth_email_port", "SMTP port", "integer"),
            ("auth_email_security", "SMTP security mode", "string"),
            ("auth_email_username", "SMTP login username", "string"),
            ("auth_email_sender_email", "Sender email address", "string"),
        ):
            val = answers.get(key)
            if val in (None, ""):
                missing.append(
                    MissingField(
                        key=key,
                        label=label,
                        field_type=ftype,
                        choices=("starttls", "ssl")
                        if key == "auth_email_security"
                        else (),
                    )
                )

    if missing:
        raise AgentNeedsInputError(
            "Provide the non-secret authentication email choices in your answers file.",
            missing,
            context={"custom_domain": custom_domain or None},
        )

    non_secret_email = _build_candidate_non_secret_email(
        answers, active_draft.APP, provider
    )
    sender_email = str(non_secret_email["senderEmail"])
    sender_domain = sender_email.rsplit("@", 1)[-1].strip().lower()
    test_recipient = str(
        answers.get("auth_email_test_recipient")
        or active_draft.APP.get("ADMIN_EMAIL")
        or sender_email
    ).strip()

    cloudflare_configured = bool(
        active_draft.APP.get("CLOUDFLARE_ZONE_ID")
        or active_draft.APP.get("CLOUDFLARE_ACCOUNT_ID")
    )
    raw_dmarc = str(answers.get("configure_dmarc") or "").strip().casefold()
    if provider == "gmail":
        dmarc_mode = "skip"
    elif raw_dmarc in {"cloudflare", "manual", "skip"}:
        dmarc_mode = raw_dmarc
    else:
        dmarc_mode = "cloudflare" if cloudflare_configured else "manual"

    from installer.auth_email import (
        normalize_app_password,
        normalize_auth_email_config,
        test_smtp_delivery,
    )
    from installer.domain.cloudflare import DMARC_DEFAULT_POLICY
    from installer.domain.validation import validate_cloudflare_api_token

    sections = build_email_vault_sections(
        active_draft.APP,
        auth_email_provider=provider,
        include_cloudflare_dmarc=(dmarc_mode == "cloudflare"),
        sender_domain=sender_domain,
    )
    dmarc_holder: dict[str, object] = {}

    def _on_email_submit(values: dict[str, str]) -> VaultSubmitResult:
        raw_password = values.get("auth_email_password", "")
        password = (
            normalize_app_password(raw_password)
            if provider == "gmail"
            else raw_password.strip()
        )
        if not password:
            return VaultSubmitResult(
                ok=False,
                error="Authentication email credential is invalid.",
                field_errors={
                    "auth_email_password": (
                        "Enter the 16-character Gmail App Password."
                        if provider == "gmail"
                        else "Authentication email password or API key is required."
                    )
                },
            )
        candidate = {**non_secret_email, "password": password}
        normalized = normalize_auth_email_config(candidate)
        if not normalized:
            return VaultSubmitResult(
                ok=False,
                error="Authentication email configuration is incomplete.",
                field_errors={
                    "auth_email_password": "Check SMTP host, port, sender, and credential."
                },
            )
        try:
            if validate_smtp_fn is not None:
                validate_smtp_fn(normalized, test_recipient)
            else:
                test_smtp_delivery(normalized, recipient=test_recipient)
        except Exception as error:
            return VaultSubmitResult(
                ok=False,
                error=f"SMTP verification failed: {error}",
                field_errors={
                    "auth_email_password": "SMTP sign-in or test message failed."
                },
            )

        summary_lines = [
            f"Authentication email ({normalized['service']}) verified for {normalized['senderEmail']}."
        ]

        if dmarc_mode == "cloudflare":
            cf_token = values.get("cloudflare_api_token", "").strip()
            if not validate_cloudflare_api_token(cf_token):
                return VaultSubmitResult(
                    ok=False,
                    error="Cloudflare API token is required for automated DMARC setup.",
                    field_errors={
                        "cloudflare_api_token": "Enter a valid scoped Cloudflare API token."
                    },
                )
            try:
                if cloudflare_dmarc_fn is not None:
                    dmarc_result = cloudflare_dmarc_fn(sender_domain, cf_token)
                else:
                    from installer.domain.cloudflare import (
                        ensure_cloudflare_dmarc_record,
                        get_cloudflare_zone,
                    )

                    zone = get_cloudflare_zone(sender_domain, cf_token)
                    dmarc_result = ensure_cloudflare_dmarc_record(
                        sender_domain, zone, cf_token
                    )
            except Exception as error:
                return VaultSubmitResult(
                    ok=False,
                    error=f"Cloudflare DMARC reconciliation failed: {error}",
                    field_errors={
                        "cloudflare_api_token": "Confirm the token covers the sender domain's Cloudflare zone."
                    },
                )
            dmarc_holder.update(dmarc_result)
            summary_lines.append(
                f"DMARC TXT record ({dmarc_result.get('name') or f'_dmarc.{sender_domain}'}) {dmarc_result.get('action') or 'verified'}."
            )

        active_draft.APP["AUTH_EMAIL_CONFIG"] = normalized
        _save_app_settings(active_draft)
        return VaultSubmitResult(ok=True, summary=tuple(summary_lines))

    record_step("collect authentication email credential via localhost browser vault")
    with agent_stream_guard(json_output):
        outcome = _launch_vault(
            sections,
            _on_email_submit,
            answers=answers,
            json_output=json_output,
            vault_runner=vault_runner,
            title="Lagniappe Setup — Authentication Email Vault",
            subtitle=f"Verify and save {non_secret_email['service']} credentials directly to Google Cloud.",
        )
    if not outcome.ok:
        return EXIT_ERROR, {
            "status": "error",
            "command": "email",
            "code": "vault_failed",
            "message": outcome.error or "Email credential vault did not complete.",
        }

    _check_secret_leaks(active_draft.APP)

    deploy_now = as_bool(answers.get("deploy_now"), True)
    deployed = False
    if deploy_now:
        record_step("deploy updated authentication email settings")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy_app)()
        deployed = True

    next_steps = _local_yaml_hint(active_draft.APP)
    dmarc_record: dict[str, str] | None = None
    if dmarc_mode == "manual":
        dmarc_record = {
            "type": "TXT",
            "name": f"_dmarc.{sender_domain}",
            "value": DMARC_DEFAULT_POLICY,
        }
        next_steps.append(
            f"Recommended: add TXT record _dmarc.{sender_domain} = '{DMARC_DEFAULT_POLICY}' at your DNS provider."
        )
    if not deployed:
        next_steps.append("Run ./setup.sh --agent update --json to deploy the updated email settings.")

    return EXIT_OK, {
        "status": "ok",
        "command": "email",
        "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
        "app_url": _effective_app_url(active_draft.APP),
        "provider": provider,
        "service": str(non_secret_email["service"]),
        "sender_email": sender_email,
        "dmarc_mode": dmarc_mode,
        "dmarc_result": dmarc_holder or None,
        "dmarc_record": dmarc_record,
        "deployed": deployed,
        "next_steps": next_steps,
        "message": (
            f"Authentication email configured through {non_secret_email['service']} as {sender_email} and deployed."
            if deployed
            else f"Authentication email configured through {non_secret_email['service']} as {sender_email} (deployment deferred)."
        ),
    }


def _format_resend_dns_records(domain_state: Mapping[str, object]) -> list[dict[str, object]]:
    raw = domain_state.get("records")
    if not isinstance(raw, list):
        return []
    formatted: list[dict[str, object]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        entry: dict[str, object] = {
            "type": str(item.get("type") or "").upper(),
            "name": str(item.get("name") or "").strip(),
            "value": str(item.get("value") or "").strip(),
        }
        if item.get("priority") is not None:
            entry["priority"] = item["priority"]
        formatted.append(entry)
    return formatted


def run_agent_ai_email(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    vault_runner: VaultRunner | None = None,
    resend_client_factory: Callable[[str], Any] | None = None,
    deploy_fn: Callable[[], None] | None = None,
    wait_for_domain_fn: Callable[[Any, str], dict[str, object]] | None = None,
) -> tuple[int, dict[str, object]]:
    """Configure, resume, or disable Resend AI email submissions non-interactively."""
    answers = load_agent_answers(answers_path, allowed_keys=AI_EMAIL_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    from installer import ai_email as ai_email_mod

    try:
        custom_domain = ai_email_mod._prerequisites(active_draft.APP)
    except ProviderInvalidInput as error:
        return EXIT_ERROR, {
            "status": "error",
            "command": "ai-email",
            "code": "prerequisites_missing",
            "message": str(error),
            "repair_action": (
                "Configure a custom domain (./setup.sh --agent url --answers ... --json) "
                "and Resend authentication email (./setup.sh --agent email --answers ... --json) first."
            ),
        }

    existing = normalize_ai_email_config(active_draft.APP.get("AI_EMAIL_CONFIG"))
    action = str(answers.get("action") or "enable").strip().casefold()
    if action not in {"enable", "reconcile", "disable"}:
        raise AgentNeedsInputError(
            "Choose action 'enable', 'reconcile', or 'disable' for ai-email.",
            [
                MissingField(
                    key="action",
                    label="AI email action",
                    choices=("enable", "reconcile", "disable"),
                    default="enable",
                )
            ],
        )

    client_factory = resend_client_factory or ai_email_mod.ResendSetupClient
    endpoint = f"https://{custom_domain}{ai_email_mod.WEBHOOK_PATH}"
    deploy_now = as_bool(answers.get("deploy_now"), True)

    if action == "disable":
        if not existing:
            return EXIT_OK, {
                "status": "ok",
                "command": "ai-email",
                "action": "disable",
                "enabled": False,
                "deployed": False,
                "message": "AI email is not configured; nothing to disable.",
            }
        client = client_factory(existing["resend"]["inboundApiKey"])
        client.update_webhook(
            existing["resend"]["webhookId"], endpoint=endpoint, status="disabled"
        )
        current = client.get_webhook(existing["resend"]["webhookId"])
        if str(current.get("status") or "").casefold() != "disabled":
            raise ProviderError("Resend webhook did not enter the disabled state.")
        disabled_cfg = dict(existing)
        disabled_cfg["enabled"] = False
        active_draft.APP["AI_EMAIL_CONFIG"] = normalize_ai_email_config(disabled_cfg)
        _save_app_settings(active_draft)
        _check_secret_leaks(active_draft.APP)
        deployed = False
        if deploy_now:
            with agent_stream_guard(json_output):
                (deploy_fn or _default_deploy_app)()
            deployed = True
        return EXIT_OK, {
            "status": "ok",
            "command": "ai-email",
            "action": "disable",
            "enabled": False,
            "domain": existing["domain"],
            "deployed": deployed,
            "message": "AI email receiving disabled; provider resources and secrets were retained.",
        }

    default_domain = (existing or {}).get("domain") or f"inbound.{custom_domain}"
    raw_domain = str(answers.get("ai_email_domain") or default_domain).strip()
    domain = normalize_email_domain(raw_domain)
    if domain == custom_domain or not domain.endswith(f".{custom_domain}"):
        raise ProviderInvalidInput(
            f"Use a dedicated subdomain beneath {custom_domain}, not the application/root domain."
        )

    dedicated_confirmed = as_bool(answers.get("ai_email_domain_dedicated"), False) or (
        existing is not None and existing.get("domain") == domain
    )
    if not dedicated_confirmed:
        raise AgentNeedsInputError(
            f"Confirm that {domain} is a dedicated inbound subdomain with no unrelated MX records.",
            [
                MissingField(
                    key="ai_email_domain",
                    label="Dedicated inbound subdomain",
                    default=domain,
                    help_text=f"Must be a dedicated subdomain beneath {custom_domain}.",
                ),
                MissingField(
                    key="ai_email_domain_dedicated",
                    label="Confirm dedicated inbound subdomain",
                    field_type="boolean",
                    default=True,
                    help_text=f"Confirm {domain} has no unrelated MX records.",
                ),
            ],
            context={"custom_domain": custom_domain, "suggested_domain": domain},
        )

    auth_email = active_draft.APP.get("AUTH_EMAIL_CONFIG")
    if not isinstance(auth_email, Mapping):
        raise ProviderInvalidInput("Resend authentication email configuration is missing.")
    sender_email = normalize_email_address(
        auth_email.get("senderEmail"), "AUTH_EMAIL_CONFIG.senderEmail"
    )
    sender_name = str(
        auth_email.get("senderName")
        or active_draft.APP.get("APP_NAME")
        or "Lagniappe"
    ).strip()
    sending_key = str(auth_email.get("password") or "")
    existing_resend = (existing or {}).get("resend") or {}
    saved_inbound_key = str(existing_resend.get("inboundApiKey") or "")
    replace_key = as_bool(answers.get("replace_inbound_key"), False)

    state_holder: dict[str, Any] = {}

    if not saved_inbound_key or replace_key:
        sections = (build_resend_ai_email_vault_section(domain),)

        def _on_resend_submit(values: dict[str, str]) -> VaultSubmitResult:
            inbound_key = values.get("resend_inbound_api_key", "").strip()
            if not inbound_key:
                return VaultSubmitResult(
                    ok=False,
                    error="Resend Full-access API key is required.",
                    field_errors={"resend_inbound_api_key": "Enter a valid Resend Full-access API key."},
                )
            if inbound_key == sending_key:
                return VaultSubmitResult(
                    ok=False,
                    error="Receiving key must differ from the authentication-email Sending key.",
                    field_errors={
                        "resend_inbound_api_key": "Create a separate Full-access API key in Resend instead of reusing the Sending key."
                    },
                )
            try:
                client = client_factory(inbound_key)
                domain_state = ai_email_mod.reconcile_receiving_domain(client, domain)
                domain_id = ai_email_mod._domain_id(domain_state)
                webhook = ai_email_mod.reconcile_webhook(client, endpoint)
            except Exception as error:
                return VaultSubmitResult(
                    ok=False,
                    error=f"Resend verification failed: {error}",
                    field_errors={
                        "resend_inbound_api_key": "Confirm this key has 'Full access' permission in Resend."
                    },
                )
            # Persist disabled config immediately so secrets live safely in Secret Manager
            # across DNS verification retries without reopening the browser vault.
            persisted_candidate = normalize_ai_email_config(
                {
                    "provider": "resend",
                    "enabled": False,
                    "domain": domain,
                    "resend": {
                        "domainId": domain_id,
                        "webhookId": str(webhook["id"]),
                        "webhookSecret": str(webhook["signing_secret"]),
                        "inboundApiKey": inbound_key,
                        "sendingApiKey": sending_key,
                        "senderEmail": sender_email,
                        "senderName": sender_name,
                    },
                }
            )
            active_draft.APP["AI_EMAIL_CONFIG"] = persisted_candidate
            _save_app_settings(active_draft)
            state_holder["client"] = client
            state_holder["domain_state"] = domain_state
            state_holder["domain_id"] = domain_id
            state_holder["webhook"] = webhook
            state_holder["inbound_key"] = inbound_key
            return VaultSubmitResult(
                ok=True,
                summary=(
                    f"Resend Full-access key verified and saved to Secret Manager for {domain}.",
                    "Resend webhook reconciled in disabled state.",
                ),
            )

        record_step("collect Resend Full-access API key via localhost browser vault")
        with agent_stream_guard(json_output):
            outcome = _launch_vault(
                sections,
                _on_resend_submit,
                answers=answers,
                json_output=json_output,
                vault_runner=vault_runner,
                title="Lagniappe AI Email — Resend API Key Vault",
                subtitle=f"Enter your Resend Full-access API key to configure receiving on {domain}.",
            )
        if not outcome.ok:
            return EXIT_ERROR, {
                "status": "error",
                "command": "ai-email",
                "code": "vault_failed",
                "message": outcome.error or "Resend credential vault did not complete.",
            }
        client = state_holder["client"]
        domain_state = state_holder["domain_state"]
        domain_id = str(state_holder["domain_id"])
        webhook = state_holder["webhook"]
        inbound_key = str(state_holder["inbound_key"])
        resumed_without_vault = False
    else:
        if saved_inbound_key == sending_key:
            raise ProviderInvalidInput(
                "The saved authentication-email Resend Sending key matches the Full-access receiving key. "
                "Rotate one of them before continuing."
            )
        inbound_key = saved_inbound_key
        client = client_factory(inbound_key)
        with agent_stream_guard(json_output):
            domain_state = ai_email_mod.reconcile_receiving_domain(client, domain)
            domain_id = ai_email_mod._domain_id(domain_state)
            webhook = ai_email_mod.reconcile_webhook(client, endpoint)
        resumed_without_vault = True

    _check_secret_leaks(active_draft.APP)

    status = str(domain_state.get("status") or "").casefold()
    if status != "verified":
        if resumed_without_vault:
            with agent_stream_guard(json_output):
                client.verify_domain(domain_id)
                if wait_for_domain_fn is not None:
                    domain_state = wait_for_domain_fn(client, domain_id)
                else:
                    try:
                        domain_state = ai_email_mod._wait_for_domain(
                            client, domain_id, attempts=4
                        )
                    except ProviderError:
                        domain_state = client.get_domain(domain_id)
            status = str(domain_state.get("status") or "").casefold()
        if status != "verified":
            cloudflare_hint = bool(
                active_draft.APP.get("CLOUDFLARE_ZONE_ID")
                or active_draft.APP.get("CLOUDFLARE_ACCOUNT_ID")
            )
            dns_records = _format_resend_dns_records(domain_state)
            instructions: list[str] = [
                f"Open Resend Domains and select {domain} (already created with receiving enabled).",
            ]
            if cloudflare_hint:
                instructions.append(
                    "In Resend, click Configure (if needed to show DNS setup options) and use 'Sign in to Cloudflare' if offered, or add the records in details.dns_records manually."
                )
            else:
                instructions.append(
                    "Add all DNS records in details.dns_records (including MX priority) at your DNS provider."
                )
            instructions.append(
                "Rerun the exact same ai-email command once DNS records are in place; your Resend key is already saved and will not be asked for again."
            )
            raise AgentNeedsActionError(
                f"Resend receiving domain {domain} is awaiting DNS verification (status: {status or 'pending'}).",
                action="configure_resend_receiving_dns",
                instructions=tuple(instructions),
                links=(
                    {"label": "Open Resend Domains", "url": ai_email_mod.RESEND_DOMAINS_URL},
                ),
                details={
                    "domain": domain,
                    "domain_id": domain_id,
                    "domain_status": status or "pending",
                    "cloudflare_configured": cloudflare_hint,
                    "dns_records": dns_records,
                },
                resume_command="./setup.sh --agent ai-email --answers <file> --json",
            )

    candidate = ai_email_mod._setup_config(
        domain=domain,
        domain_id=domain_id,
        webhook=webhook,
        inbound_key=inbound_key,
        sending_key=sending_key,
        sender_email=sender_email,
        sender_name=sender_name,
    )
    if candidate is None:
        raise ProviderError("AI email configuration could not be normalized.")
    active_draft.APP["AI_EMAIL_CONFIG"] = candidate
    _save_app_settings(active_draft)
    _check_secret_leaks(active_draft.APP)

    deployed = False
    webhook_active = False
    next_steps = _local_yaml_hint(active_draft.APP)
    if deploy_now:
        record_step("deploy and activate AI email submissions")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy_app)()
            # Enable and verify webhook via the active client.
            client.update_webhook(
                candidate["resend"]["webhookId"],
                endpoint=endpoint,
                status="enabled",
            )
            verified_hook = client.get_webhook(candidate["resend"]["webhookId"])
            if str(verified_hook.get("status") or "").casefold() != "enabled":
                raise ProviderError(
                    "Resend did not enable the AI email webhook. Rerun setup to reconcile it."
                )
        deployed = True
        webhook_active = True
    else:
        next_steps.append(
            "Deployment was deferred and the Resend webhook remains disabled. "
            "Rerun ./setup.sh --agent ai-email --answers <file> --json with deploy_now: true to deploy and activate."
        )

    addresses = ai_email_public_config(candidate)["addresses"]
    return EXIT_OK, {
        "status": "ok",
        "command": "ai-email",
        "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
        "app_url": _effective_app_url(active_draft.APP),
        "action": action,
        "enabled": True,
        "domain": domain,
        "addresses": addresses,
        "deployed": deployed,
        "webhook_active": webhook_active,
        "next_steps": next_steps,
        "message": (
            f"AI email active at {addresses.get('ai', f'ai@{domain}')}."
            if webhook_active
            else f"AI email configuration saved for {domain} (webhook remains disabled until deployed)."
        ),
    }


def run_agent_oauth(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    vault_runner: VaultRunner | None = None,
    validate_oauth_fn: Callable[[str, str, str], object] | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Replace and verify Google Sign-In OAuth credentials via the browser vault."""
    answers = load_agent_answers(answers_path, allowed_keys=OAUTH_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    project_id = str(
        active_draft.APP.get("GOOGLE_CLOUD_PROJECT")
        or active_draft.GCLOUD_CONFIG.get("PROJECT")
        or ""
    ).strip()
    javascript_origin = _effective_app_url(active_draft.APP)
    redirect_uri = str(
        active_draft.APP.get("GOOGLE_LOGIN_URI")
        or (f"{javascript_origin}/users/google-signin" if javascript_origin else "")
    ).strip()

    sections = build_install_vault_sections(active_draft.APP, include_oauth=True)
    updated_client_id: dict[str, str] = {}

    def _on_oauth_submit(values: dict[str, str]) -> VaultSubmitResult:
        try:
            client_id, client_secret = parse_oauth_vault_inputs(
                values,
                project_id=project_id,
                javascript_origin=javascript_origin,
                redirect_uri=redirect_uri,
            )
            if validate_oauth_fn is not None:
                validate_oauth_fn(client_id, client_secret, redirect_uri)
            else:
                from installer import admin, identity

                if not admin.validate_oauth_client_id(client_id):
                    raise ValueError("Invalid Google OAuth Client ID format.")
                if redirect_uri:
                    admin.verify_oauth_web_client(client_id, redirect_uri)
                identity.setup_google_provider(client_id, client_secret)
        except Exception as error:
            return VaultSubmitResult(
                ok=False,
                error="Google OAuth validation failed.",
                field_errors={"oauth_credentials_json": str(error)},
            )
        updated_client_id["client_id"] = client_id
        active_draft.APP["GOOGLE_CLIENT_ID"] = client_id
        active_draft.APP["GOOGLE_SIGNIN_ENABLED"] = True
        _save_app_settings(active_draft)
        return VaultSubmitResult(
            ok=True,
            summary=(
                "Google Sign-In OAuth Web client verified and configured in Identity Platform.",
            ),
        )

    record_step("collect Google OAuth Web client via localhost browser vault")
    with agent_stream_guard(json_output):
        outcome = _launch_vault(
            sections,
            _on_oauth_submit,
            answers=answers,
            json_output=json_output,
            vault_runner=vault_runner,
            title="Lagniappe Setup — Google OAuth Vault",
            subtitle="Paste your downloaded Google OAuth Web client JSON to update Identity Platform.",
        )
    if not outcome.ok:
        return EXIT_ERROR, {
            "status": "error",
            "command": "oauth",
            "code": "vault_failed",
            "message": outcome.error or "Google OAuth vault did not complete.",
        }

    _check_secret_leaks(active_draft.APP)

    deploy_now = as_bool(answers.get("deploy_now"), True)
    deployed = False
    if deploy_now:
        record_step("deploy updated OAuth settings")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy_app)()
        deployed = True

    next_steps = _local_yaml_hint(active_draft.APP)
    if not deployed:
        next_steps.append("Run ./setup.sh --agent update --json to deploy the updated OAuth settings.")

    return EXIT_OK, {
        "status": "ok",
        "command": "oauth",
        "project_id": project_id,
        "app_url": javascript_origin,
        "google_client_id": updated_client_id.get("client_id")
        or str(active_draft.APP.get("GOOGLE_CLIENT_ID") or ""),
        "deployed": deployed,
        "next_steps": next_steps,
        "message": (
            "Google OAuth settings verified, saved, and deployed."
            if deployed
            else "Google OAuth settings verified and saved (deployment deferred)."
        ),
    }


def _read_redis_ca_from_path(source: Path) -> str:
    if not source.is_file():
        raise SetupError(f"Redis CA certificate file not found: {source}")
    if source.suffix.casefold() == ".zip":
        with zipfile.ZipFile(source, "r") as archive:
            pem_members = [
                name
                for name in archive.namelist()
                if not name.endswith("/") and name.casefold().endswith(".pem")
            ]
            if not pem_members:
                raise SetupError(f"No .pem certificate file found inside {source}.")
            chosen = next(
                (name for name in pem_members if Path(name).name.casefold() == "redis_ca.pem"),
                pem_members[0],
            )
            return archive.read(chosen).decode("utf-8")
    return source.read_text(encoding="utf-8")


def run_agent_security(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    prepare_fn: Callable[[], object] | None = None,
    vault_runner: VaultRunner | None = None,
    test_redis_fn: Callable[[Mapping[str, object]], bool] | None = None,
    managed_ca_path: Path | None = None,
    deploy_fn: Callable[[], None] | None = None,
) -> tuple[int, dict[str, object]]:
    """Enable, refresh, or disable verified Redis TLS non-interactively."""
    answers = load_agent_answers(answers_path, allowed_keys=SECURITY_ALLOWED_KEYS)
    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()

    active_draft = _resolve_draft(draft)
    currently_enabled = redis_tls_enabled(active_draft.APP)
    mode = str(answers.get("redis_tls") or "").strip().casefold()
    if mode not in {"enable", "disable"}:
        raise AgentNeedsInputError(
            "Specify redis_tls ('enable' or 'disable') in your answers file.",
            [
                MissingField(
                    key="redis_tls",
                    label="Redis TLS action",
                    choices=("enable", "disable"),
                    default="disable" if currently_enabled else "enable",
                    help_text=(
                        f"Redis TLS is currently {'enabled' if currently_enabled else 'disabled'}."
                    ),
                )
            ],
            context={"redis_tls_enabled": currently_enabled},
        )

    from installer import redis as redis_setup

    ca_target = managed_ca_path or redis_setup._managed_redis_ca_path()

    def _probe_redis(candidate: Mapping[str, object]) -> bool:
        if test_redis_fn is not None:
            return bool(test_redis_fn(candidate))
        return bool(redis_setup.test_redis_connection(candidate, exit_on_failure=False))

    deploy_now = as_bool(answers.get("deploy_now"), True)

    if mode == "disable":
        if not currently_enabled:
            return EXIT_OK, {
                "status": "ok",
                "command": "security",
                "redis_tls": False,
                "changed": False,
                "deployed": False,
                "message": "Redis TLS is already disabled.",
            }
        candidate = dict(active_draft.APP)
        candidate["REDIS_TLS"] = False
        candidate.pop("REDIS_CA_CERT", None)
        with agent_stream_guard(json_output):
            plaintext_ok = _probe_redis(candidate)
        if not plaintext_ok:
            if not as_bool(answers.get("redis_tls_disabled_in_cloud"), False):
                raise AgentNeedsActionError(
                    "Disable TLS in Redis Cloud before Lagniappe can verify a plaintext Redis connection.",
                    action="disable_redis_tls_in_cloud",
                    instructions=(
                        "Open Redis Cloud → Databases → Configuration → Edit → Security.",
                        "Disable Transport layer security (TLS) and save the database configuration.",
                        "Rerun this command so Lagniappe can verify the plaintext connection.",
                    ),
                    links=(
                        {
                            "label": "Open Redis Cloud Console",
                            "url": redis_setup.REDIS_CLOUD_CONSOLE_URL,
                        },
                    ),
                    resume_command="./setup.sh --agent security --answers <file> --json",
                    resume_answers_hint={"redis_tls_disabled_in_cloud": True},
                )
            raise ProviderError(
                "Plaintext Redis connection failed even though redis_tls_disabled_in_cloud was set."
            )
        active_draft.APP["REDIS_TLS"] = False
        active_draft.APP.pop("REDIS_CA_CERT", None)
        _save_app_settings(active_draft)
        _check_secret_leaks(active_draft.APP)
        deployed = False
        if deploy_now:
            with agent_stream_guard(json_output):
                (deploy_fn or _default_deploy_app)()
            deployed = True
        return EXIT_OK, {
            "status": "ok",
            "command": "security",
            "redis_tls": False,
            "changed": True,
            "deployed": deployed,
            "message": (
                "Redis TLS disabled and deployed."
                if deployed
                else "Redis TLS disabled locally (deploy promptly so App Engine matches Redis Cloud)."
            ),
        }

    # Enable / refresh Redis TLS
    if not as_bool(answers.get("paid_plan_confirmed"), False):
        raise AgentNeedsInputError(
            "Confirm your Redis Cloud database is on a paid Essentials/Flex/Pro plan (TLS is unavailable on the free 30 MB tier).",
            [
                MissingField(
                    key="paid_plan_confirmed",
                    label="Confirm paid Redis Cloud plan",
                    field_type="boolean",
                    default=True,
                    help_text="Redis database TLS requires a paid Redis Cloud plan.",
                )
            ],
            context={"redis_tls_enabled": currently_enabled},
        )

    ca_cert_source = str(answers.get("redis_ca_cert_path") or "").strip()
    verified_tls = False

    if ca_cert_source:
        pem_text = _read_redis_ca_from_path(Path(ca_cert_source).expanduser())
        ca_target.parent.mkdir(parents=True, exist_ok=True)
        ca_target.write_text(pem_text.strip() + "\n", encoding="utf-8")
        try:
            validated_path = validate_redis_ca_cert(ca_target)
        except RedisTLSConfigurationError as error:
            raise SetupError(f"Invalid Redis CA certificate: {error}") from error
        candidate = dict(active_draft.APP)
        candidate["REDIS_TLS"] = True
        candidate["REDIS_CA_CERT"] = str(validated_path)
        with agent_stream_guard(json_output):
            if not _probe_redis(candidate):
                raise ProviderError(
                    "Redis TLS connection test failed. Confirm TLS is enabled (and Mutual TLS unchecked) in Redis Cloud."
                )
        verified_tls = True
    elif ca_target.is_file():
        try:
            validated_path = validate_redis_ca_cert(ca_target)
        except RedisTLSConfigurationError:
            validated_path = None
        if validated_path is not None:
            candidate = dict(active_draft.APP)
            candidate["REDIS_TLS"] = True
            candidate["REDIS_CA_CERT"] = str(validated_path)
            with agent_stream_guard(json_output):
                verified_tls = _probe_redis(candidate)

    if not verified_tls:
        sections = (build_redis_tls_vault_section(),)

        def _on_tls_submit(values: dict[str, str]) -> VaultSubmitResult:
            pem_text = values.get("redis_ca_pem", "").strip()
            if not pem_text:
                return VaultSubmitResult(
                    ok=False,
                    error="Paste the full contents of redis_ca.pem.",
                    field_errors={"redis_ca_pem": "Certificate PEM is required."},
                )
            previous_bytes = ca_target.read_bytes() if ca_target.is_file() else None
            ca_target.parent.mkdir(parents=True, exist_ok=True)
            ca_target.write_text(pem_text + "\n", encoding="utf-8")
            try:
                validated_path = validate_redis_ca_cert(ca_target)
            except RedisTLSConfigurationError as error:
                if previous_bytes is not None:
                    ca_target.write_bytes(previous_bytes)
                else:
                    ca_target.unlink(missing_ok=True)
                return VaultSubmitResult(
                    ok=False,
                    error=f"Invalid CA certificate: {error}",
                    field_errors={"redis_ca_pem": str(error)},
                )
            candidate = dict(active_draft.APP)
            candidate["REDIS_TLS"] = True
            candidate["REDIS_CA_CERT"] = str(validated_path)
            if not _probe_redis(candidate):
                if previous_bytes is not None:
                    ca_target.write_bytes(previous_bytes)
                else:
                    ca_target.unlink(missing_ok=True)
                return VaultSubmitResult(
                    ok=False,
                    error="Redis TLS connection failed. Confirm TLS is saved in Redis Cloud (Mutual TLS unchecked) and try again.",
                    field_errors={"redis_ca_pem": "Live TLS handshake to Redis failed."},
                )
            return VaultSubmitResult(
                ok=True,
                summary=("Redis Cloud CA certificate verified and TLS handshake succeeded.",),
            )

        record_step("collect Redis CA certificate via localhost browser vault")
        with agent_stream_guard(json_output):
            outcome = _launch_vault(
                sections,
                _on_tls_submit,
                answers=answers,
                json_output=json_output,
                vault_runner=vault_runner,
                title="Lagniappe Setup — Redis Cloud TLS Certificate",
                subtitle="Enable TLS in Redis Cloud and paste your redis_ca.pem certificate below.",
            )
        if not outcome.ok:
            return EXIT_ERROR, {
                "status": "error",
                "command": "security",
                "code": "vault_failed",
                "message": outcome.error or "Redis TLS browser form did not complete.",
            }

    active_draft.APP["REDIS_TLS"] = True
    active_draft.APP["REDIS_CA_CERT"] = constants.REDIS_CA_CERT_RELATIVE_PATH
    _save_app_settings(active_draft)
    _check_secret_leaks(active_draft.APP)

    deployed = False
    if deploy_now:
        record_step("deploy Redis TLS configuration")
        with agent_stream_guard(json_output):
            (deploy_fn or _default_deploy_app)()
        deployed = True

    next_steps = _local_yaml_hint(active_draft.APP)
    if not deployed:
        next_steps.append(
            "Deploy promptly (./setup.sh --agent update --json) so new App Engine connections use Redis TLS."
        )

    return EXIT_OK, {
        "status": "ok",
        "command": "security",
        "project_id": str(active_draft.APP.get("GOOGLE_CLOUD_PROJECT") or ""),
        "redis_tls": True,
        "redis_ca_cert": constants.REDIS_CA_CERT_RELATIVE_PATH,
        "changed": True,
        "deployed": deployed,
        "next_steps": next_steps,
        "message": (
            "Redis TLS verified, saved, and deployed."
            if deployed
            else "Redis TLS verified and saved locally (deploy promptly)."
        ),
    }
