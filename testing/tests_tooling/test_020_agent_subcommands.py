"""Comprehensive non-interactive tests for all ``./setup.sh --agent <subcommand>`` flows."""

from __future__ import annotations

import base64
import importlib
import json
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import google_crc32c
import pytest

from installer import agent_mode
from installer.__main__ import _parser
from installer.agent_subcommands import (
    dispatch_agent_command,
    run_agent_ai,
    run_agent_ai_email,
    run_agent_archive,
    run_agent_auth,
    run_agent_backup,
    run_agent_development,
    run_agent_doctor,
    run_agent_email,
    run_agent_handoff,
    run_agent_jobs,
    run_agent_mcp,
    run_agent_monitoring,
    run_agent_oauth,
    run_agent_restore,
    run_agent_secrets_migrate,
    run_agent_security,
    run_agent_update,
    run_agent_upgrade,
    run_agent_url,
)
from installer.errors import ProviderInvalidInput, ProviderTimeout

pytestmark = pytest.mark.tooling


class _FakeSecretSession:
    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.versions: dict[str, bytes] = {}
        self.aliases: dict[str, str] = {}
        self.etag = "etag-1"
        self.next_version = 1

    def request(self, method, url, *, json=None, params=None, timeout=None, allow_redirects=True):
        if method == "GET" and url.endswith(":access"):
            version = url.rsplit("/versions/", 1)[1].removesuffix(":access")
            resolved = self.aliases.get(version, version)
            if resolved not in self.versions:
                return SimpleNamespace(ok=False, status_code=404, json=lambda: {})
            raw = self.versions[resolved]
            return SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {
                    "name": f"projects/pilot-project-1/secrets/lagniappe-runtime-secrets/versions/{resolved}",
                    "payload": {
                        "data": base64.b64encode(raw).decode("ascii"),
                        "dataCrc32c": str(google_crc32c.value(raw)),
                    },
                },
            )
        if method == "GET":
            return SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {"etag": self.etag, "versionAliases": dict(self.aliases)},
            )
        if method == "POST" and url.endswith(":addVersion"):
            raw = base64.b64decode(json["payload"]["data"], validate=True)
            version = str(self.next_version)
            self.next_version += 1
            self.versions[version] = raw
            return SimpleNamespace(
                ok=True,
                status_code=200,
                json=lambda: {
                    "name": f"projects/pilot-project-1/secrets/lagniappe-runtime-secrets/versions/{version}"
                },
            )
        if method == "PATCH":
            self.aliases = dict(json["versionAliases"])
            self.etag = f"etag-{self.next_version}"
            return SimpleNamespace(ok=True, status_code=200, json=lambda: {"etag": self.etag})
        return SimpleNamespace(ok=False, status_code=500, json=lambda: {})


@pytest.fixture(autouse=True)
def forbid_interactive_stdin(monkeypatch):
    """Fail immediately if any agent subcommand tries to prompt stdin."""
    from runner import presentation

    def _forbidden_input(*_args, **_kwargs):
        raise AssertionError("Agent subcommand unexpectedly called interactive input()!")

    monkeypatch.setattr("builtins.input", _forbidden_input)
    monkeypatch.setattr(presentation, "read_input", _forbidden_input)


@pytest.fixture
def isolated_install(monkeypatch, tmp_path):
    original_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    for name in original_modules:
        sys.modules.pop(name)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(tmp_path))
    monkeypatch.setenv("LAGNIAPPE_SETUP_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "package.json").write_text('{"version": "2.6.0"}\n', encoding="utf-8")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "constants.py").write_text('BUILD_ID = "test"\n', encoding="utf-8")

    cfg = importlib.import_module("config")
    secrets_mod = importlib.import_module("config.secrets")
    real_store_cls = secrets_mod.SecretManagerRuntimeStore
    session = _FakeSecretSession()
    monkeypatch.setattr(
        secrets_mod,
        "SecretManagerRuntimeStore",
        lambda project_id, secret_name: real_store_cls(
            project_id,
            secret_name,
            access_token="fake-token",
            session=session,
        ),
    )
    monkeypatch.setattr(agent_mode, "File", cfg.File)

    draft = cfg.SettingsDraft()
    draft.GCLOUD_CONFIG.update(
        {
            "NAME": "pilot",
            "PROJECT": "pilot-project-1",
            "ACCOUNT": "owner@example.com",
        }
    )
    draft.APP.update(
        {
            "APP_NAME": "Pilot Workspace",
            "VERSION": "2.6.0",
            "GOOGLE_CLOUD_PROJECT": "pilot-project-1",
            "APP_URL": "https://pilot-project-1.appspot.com",
            "GOOGLE_LOGIN_URI": "https://pilot-project-1.appspot.com/users/google-signin",
            "ADMIN_NAME": "Owner",
            "ADMIN_EMAIL": "owner@example.com",
            "INSTALLER_EMAIL": "owner@example.com",
            "DEPLOYER_EMAIL": "owner@example.com",
            "RUNTIME_SERVICE_ACCOUNT_EMAIL": "pilot@pilot-project-1.iam.gserviceaccount.com",
            "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": "pilot@pilot-project-1.iam.gserviceaccount.com",
            "RESOURCE_REGION": "us-central1",
            "APP_ENGINE_LOCATION": "us-central",
            "GOOGLE_SIGNIN_ENABLED": True,
            "GOOGLE_CLIENT_ID": "123456-abc.apps.googleusercontent.com",
            "AI_ENABLED": True,
            "EXTERNAL_AI_ENABLED": True,
            "MCP_NAME": "pilot-mcp",
            "AI_MODEL": "gemini-3.7-flash",
            "SECRET_KEY": "a" * 64,
            "GIBBERISH": "b" * 32,
            "AGENT_ACCESS_CODE": "c" * 32,
            "REDIS_HOST": "redis.cloud.example",
            "REDIS_PORT": 12345,
            "REDIS_PASSWORD": "redis-super-secret",
            "SECRETS_BACKEND": "secret_manager",
            "SECRETS_SECRET_NAME": "lagniappe-runtime-secrets",
            "SECRETS_VERSION": "current",
            "AUTH_EMAIL_CONFIG": {
                "provider": "smtp",
                "service": "Gmail",
                "host": "smtp.gmail.com",
                "port": 587,
                "security": "starttls",
                "username": "owner@example.com",
                "password": "abcdefghijklmnop",
                "senderEmail": "owner@example.com",
                "senderName": "Pilot Workspace",
            },
        }
    )
    draft.save(cfg.File.DEV_YAML)
    draft.save(cfg.File.APP_SETTINGS_YAML)

    try:
        yield tmp_path, cfg, secrets_mod, session, draft
    finally:
        for name in list(sys.modules):
            if name == "config" or name.startswith("config."):
                sys.modules.pop(name)
        sys.modules.update(original_modules)


def _write_json(path: Path, data: dict[str, Any]) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_agent_url_rejects_secret_and_handles_ownership_cloudflare_oauth_and_tls_timeout(
    isolated_install, tmp_path
):
    _, cfg, secrets_mod, _session, draft = isolated_install

    # 1. Secret key in answers.json is hard-rejected (exit code 2).
    bad = _write_json(
        tmp_path / "bad_url.json",
        {"custom_domain": "app.example.com", "cloudflare_api_token": "cf-secret"},
    )
    with pytest.raises(agent_mode.AgentAnswersError) as exc_info:
        run_agent_url(answers_path=bad, draft=draft, prepare_fn=lambda: True)
    assert exc_info.value.exit_code == 2

    # 2. Missing inputs -> needs_input.
    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_missing:
        run_agent_url(answers_path=None, draft=draft, prepare_fn=lambda: True)
    assert {f.key for f in exc_missing.value.missing_fields} == {
        "custom_domain",
        "dns_provider",
    }

    # 3. Unverified domain -> needs_action with Search Console guidance.
    url_file = _write_json(
        tmp_path / "url.json",
        {"custom_domain": "app.example.com", "dns_provider": "cloudflare"},
    )
    with pytest.raises(agent_mode.AgentNeedsActionError) as exc_own:
        run_agent_url(
            answers_path=url_file,
            draft=draft,
            prepare_fn=lambda: True,
            get_mapping_fn=lambda *_a: None,
            list_verified_domains_fn=lambda _acct: [],
        )
    assert exc_own.value.action == "verify_domain_ownership"

    # 4. Verified domain + Cloudflare vault + OAuth mismatch -> needs_action for OAuth URIs.
    cf_tokens_seen: list[str] = []

    def _cf_vault(sections, on_submit):
        assert [s.section_id for s in sections] == ["cloudflare_dns"]
        return on_submit({"cloudflare_api_token": "transient-cf-token-999"})

    def _fake_cf_reconcile(domain, token, records):
        cf_tokens_seen.append(token)
        return {"id": "zone-1", "name": "example.com", "account": {"id": "acct-1"}}, [
            "rec-1"
        ]

    with pytest.raises(agent_mode.AgentNeedsActionError) as exc_oauth:
        run_agent_url(
            answers_path=url_file,
            draft=draft,
            prepare_fn=lambda: True,
            get_mapping_fn=lambda *_a: None,
            list_verified_domains_fn=lambda _acct: ["example.com"],
            create_mapping_fn=lambda _d: {
                "resourceRecords": [{"type": "CNAME", "name": "app", "rrdata": "ghs.googlehosted.com"}]
            },
            cloudflare_reconcile_fn=_fake_cf_reconcile,
            vault_runner=_cf_vault,
            setup_identity_fn=lambda _origin: None,
            verify_oauth_fn=lambda _cid, _uri: (_ for _ in ()).throw(
                ProviderInvalidInput("redirect_uri_mismatch")
            ),
        )
    assert exc_oauth.value.action == "update_google_oauth_uris"
    assert cf_tokens_seen == ["transient-cf-token-999"]
    # Cloudflare token must NEVER be saved to disk or Secret Manager!
    disk_raw = (tmp_path / "config" / "files" / "lagniappe_settings.yaml").read_text(
        encoding="utf-8"
    )
    assert "transient-cf-token-999" not in disk_raw
    assert secrets_mod.find_leaked_secret_keys(cfg.File.APP_SETTINGS_YAML.load()) == []

    # 5. Resume after OAuth URIs updated -> skips Cloudflare vault (zone already recorded),
    #    handles TLS timeout gracefully as tls_status="pending".
    code, payload = run_agent_url(
        answers_path=url_file,
        draft=draft,
        prepare_fn=lambda: True,
        get_mapping_fn=lambda *_a: {"id": "app.example.com"},
        list_verified_domains_fn=lambda _acct: ["example.com"],
        create_mapping_fn=lambda _d: {
            "resourceRecords": [{"type": "CNAME", "name": "app", "rrdata": "ghs.googlehosted.com"}]
        },
        vault_runner=lambda *_a: pytest.fail("Should not reopen Cloudflare vault on resume"),
        setup_identity_fn=lambda _origin: None,
        verify_oauth_fn=lambda _cid, _uri: True,
        deploy_fn=lambda: (_ for _ in ()).throw(ProviderTimeout("TLS still pending")),
    )
    assert code == 0
    assert payload["status"] == "ok"
    assert payload["custom_domain"] == "app.example.com"
    assert payload["tls_status"] == "pending"
    assert payload["deployed"] is True


def test_agent_url_manual_dns_checkpoint_and_resume(isolated_install, tmp_path):
    _, _, _, _, draft = isolated_install
    manual_file = _write_json(
        tmp_path / "url_manual.json",
        {"custom_domain": "app.example.com", "dns_provider": "manual"},
    )
    with pytest.raises(agent_mode.AgentNeedsActionError) as exc_dns:
        run_agent_url(
            answers_path=manual_file,
            draft=draft,
            prepare_fn=lambda: True,
            list_verified_domains_fn=lambda _acct: ["example.com"],
            get_mapping_fn=lambda *_a: None,
            create_mapping_fn=lambda _d: {
                "resourceRecords": [{"type": "A", "name": "", "rrdata": "216.239.32.21"}]
            },
        )
    assert exc_dns.value.action == "configure_manual_dns"
    assert exc_dns.value.details["dns_records"] == [
        {"type": "A", "name": "app.example.com", "value": "216.239.32.21"}
    ]

    manual_done = _write_json(
        tmp_path / "url_manual_done.json",
        {
            "custom_domain": "app.example.com",
            "dns_provider": "manual",
            "manual_dns_configured": True,
            "deploy_now": False,
        },
    )
    code, payload = run_agent_url(
        answers_path=manual_done,
        draft=draft,
        prepare_fn=lambda: True,
        list_verified_domains_fn=lambda _acct: ["example.com"],
        get_mapping_fn=lambda *_a: {"id": "app.example.com"},
        create_mapping_fn=lambda _d: {
            "resourceRecords": [{"type": "A", "name": "", "rrdata": "216.239.32.21"}]
        },
        setup_identity_fn=lambda _origin: None,
        verify_oauth_fn=lambda _cid, _uri: True,
    )
    assert code == 0
    assert payload["deployed"] is False
    assert draft.APP["CUSTOM_DOMAIN"] == "app.example.com"


def test_agent_email_resend_with_cloudflare_dmarc_keeps_secrets_off_disk(
    isolated_install, tmp_path
):
    _, cfg, secrets_mod, _session, draft = isolated_install
    draft.APP["CUSTOM_DOMAIN"] = "app.example.com"
    draft.APP["CLOUDFLARE_ZONE_ID"] = "zone-1"

    email_answers = _write_json(
        tmp_path / "email.json",
        {
            "auth_email_provider": "resend",
            "auth_email_sender_email": "noreply@mail.example.com",
            "deploy_now": True,
        },
    )
    deployed: list[bool] = []
    smtp_checked: list[tuple[str, str]] = []

    def _vault(sections, on_submit):
        assert [s.section_id for s in sections] == ["auth_email", "cloudflare_dmarc"]
        return on_submit(
            {
                "auth_email_password": "re_sending_secret_12345",
                "cloudflare_api_token": "cf_dmarc_token_xyz_123456",
            }
        )

    code, payload = run_agent_email(
        answers_path=email_answers,
        draft=draft,
        prepare_fn=lambda: True,
        vault_runner=_vault,
        validate_smtp_fn=lambda cfg_map, recip: smtp_checked.append(
            (str(cfg_map["host"]), recip)
        ),
        cloudflare_dmarc_fn=lambda domain, _tok: {
            "action": "created",
            "name": f"_dmarc.{domain}",
            "content": "v=DMARC1; p=none;",
        },
        deploy_fn=lambda: deployed.append(True),
    )
    assert code == 0
    assert payload["service"] == "Resend"
    assert payload["dmarc_mode"] == "cloudflare"
    assert deployed == [True]
    assert smtp_checked == [("smtp.resend.com", "owner@example.com")]

    disk_text = (tmp_path / "config" / "files" / "lagniappe_settings.yaml").read_text(
        encoding="utf-8"
    )
    assert "re_sending_secret_12345" not in disk_text
    assert "cf_dmarc_token_xyz_123456" not in disk_text
    assert secrets_mod.find_leaked_secret_keys(cfg.File.APP_SETTINGS_YAML.load()) == []


def test_agent_ai_email_vault_dns_resume_and_disable(isolated_install, tmp_path):
    _, cfg, secrets_mod, _session, draft = isolated_install

    # Missing prerequisites returns structured error with repair_action.
    code_err, err_payload = run_agent_ai_email(
        answers_path=None, draft=draft, prepare_fn=lambda: True
    )
    assert code_err == 1
    assert err_payload["code"] == "prerequisites_missing"

    # Set prerequisites: custom domain + Resend auth email.
    draft.APP["CUSTOM_DOMAIN"] = "app.example.com"
    draft.APP["AUTH_EMAIL_CONFIG"] = {
        "provider": "smtp",
        "service": "Resend",
        "host": "smtp.resend.com",
        "port": 465,
        "security": "ssl",
        "username": "resend",
        "password": "re_sending_key_only",
        "senderEmail": "noreply@mail.example.com",
        "senderName": "Pilot Workspace",
    }

    ai_answers = _write_json(
        tmp_path / "ai_email.json",
        {
            "ai_email_domain": "inbound.app.example.com",
            "ai_email_domain_dedicated": True,
        },
    )

    class _FakeResendClient:
        domain_status = "pending"
        webhook_status = "disabled"

        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

        def list_domains(self):
            return []

        def create_receiving_domain(self, domain: str):
            return {"id": "dom-1", "name": domain}

        def get_domain(self, domain_id: str):
            return {
                "id": domain_id,
                "name": "inbound.app.example.com",
                "status": self.domain_status,
                "capabilities": {"receiving": "enabled"},
                "records": [
                    {"type": "MX", "name": "inbound", "value": "inbound-smtp.resend.com", "priority": 10}
                ],
            }

        def verify_domain(self, _domain_id: str):
            return {"id": "dom-1"}

        def list_webhooks(self):
            return []

        def create_webhook(self, _endpoint: str):
            return {"id": "wh-1"}

        def update_webhook(self, _wid: str, *, endpoint: str, status: str):
            self.__class__.webhook_status = status
            return {"id": "wh-1", "status": status}

        def get_webhook(self, _wid: str):
            return {
                "id": "wh-1",
                "status": self.__class__.webhook_status,
                "signing_secret": "whsec_super_secret",
            }

    # First pass: vault rejects identical sending key, accepts distinct key, then pauses for DNS.
    def _resend_vault(sections, on_submit):
        assert [s.section_id for s in sections] == ["resend_ai_email"]
        same_key_result = on_submit({"resend_inbound_api_key": "re_sending_key_only"})
        assert same_key_result.ok is False
        return on_submit({"resend_inbound_api_key": "re_full_access_secret_999"})

    with pytest.raises(agent_mode.AgentNeedsActionError) as exc_dns:
        run_agent_ai_email(
            answers_path=ai_answers,
            draft=draft,
            prepare_fn=lambda: True,
            vault_runner=_resend_vault,
            resend_client_factory=_FakeResendClient,
        )
    assert exc_dns.value.action == "configure_resend_receiving_dns"
    assert exc_dns.value.details["dns_records"][0]["type"] == "MX"
    assert secrets_mod.find_leaked_secret_keys(cfg.File.APP_SETTINGS_YAML.load()) == []

    # Second pass (DNS now verified): does NOT reopen vault, deploys, activates webhook!
    _FakeResendClient.domain_status = "verified"
    deployed: list[bool] = []
    code, payload = run_agent_ai_email(
        answers_path=ai_answers,
        draft=draft,
        prepare_fn=lambda: True,
        vault_runner=lambda *_a: pytest.fail("Should reuse saved inbound key without vault"),
        resend_client_factory=_FakeResendClient,
        deploy_fn=lambda: deployed.append(True),
    )
    assert code == 0
    assert payload["webhook_active"] is True
    assert payload["addresses"] == {"ai": "ai@inbound.app.example.com"}
    assert deployed == [True]
    assert _FakeResendClient.webhook_status == "enabled"

    # Disable pass: completely non-interactive.
    disable_answers = _write_json(
        tmp_path / "ai_email_disable.json", {"action": "disable", "deploy_now": False}
    )
    code_dis, dis_payload = run_agent_ai_email(
        answers_path=disable_answers,
        draft=draft,
        prepare_fn=lambda: True,
        resend_client_factory=_FakeResendClient,
    )
    assert code_dis == 0
    assert dis_payload["enabled"] is False
    assert _FakeResendClient.webhook_status == "disabled"


def test_agent_oauth_and_security_flows(isolated_install, tmp_path, monkeypatch):
    _, cfg, secrets_mod, _session, draft = isolated_install

    # OAuth rotation via browser vault.
    seen_oauth: list[tuple[str, str, str]] = []

    def _oauth_vault(sections, on_submit):
        assert [s.section_id for s in sections] == ["google_oauth"]
        return on_submit(
            {
                "oauth_credentials_json": json.dumps(
                    {
                        "web": {
                            "client_id": "987654-new.apps.googleusercontent.com",
                            "client_secret": "GOCSPX-transient-secret",
                            "project_id": "pilot-project-1",
                            "javascript_origins": ["https://pilot-project-1.appspot.com"],
                            "redirect_uris": [
                                "https://pilot-project-1.appspot.com/users/google-signin"
                            ],
                        }
                    }
                )
            }
        )

    code, oauth_payload = run_agent_oauth(
        answers_path=_write_json(tmp_path / "oauth.json", {"deploy_now": False}),
        draft=draft,
        prepare_fn=lambda: True,
        vault_runner=_oauth_vault,
        validate_oauth_fn=lambda cid, sec, uri: seen_oauth.append((cid, sec, uri)),
    )
    assert code == 0
    assert oauth_payload["google_client_id"] == "987654-new.apps.googleusercontent.com"
    assert seen_oauth[0][1] == "GOCSPX-transient-secret"
    assert "GOCSPX-transient-secret" not in (
        tmp_path / "config" / "files" / "lagniappe_settings.yaml"
    ).read_text(encoding="utf-8")

    # Security (Redis TLS): enable via ZIP path + disable needs_action & pass.
    from installer.agent_subcommands import providers as providers_mod

    monkeypatch.setattr(providers_mod, "validate_redis_ca_cert", lambda path: path)
    cert_zip = tmp_path / "redis_certs.zip"
    with zipfile.ZipFile(cert_zip, "w") as zf:
        zf.writestr(
            "redis_ca.pem",
            "-----BEGIN CERTIFICATE-----\nFAKECERT\n-----END CERTIFICATE-----\n",
        )
    managed_ca = tmp_path / "config" / "files" / "redis_ca.pem"

    code_en, en_payload = run_agent_security(
        answers_path=_write_json(
            tmp_path / "sec_en.json",
            {
                "redis_tls": "enable",
                "paid_plan_confirmed": True,
                "redis_ca_cert_path": str(cert_zip),
                "deploy_now": False,
            },
        ),
        draft=draft,
        prepare_fn=lambda: True,
        managed_ca_path=managed_ca,
        test_redis_fn=lambda c: bool(c.get("REDIS_TLS")),
    )
    assert code_en == 0
    assert en_payload["redis_tls"] is True
    assert managed_ca.is_file()

    # Disable when Redis Cloud still enforces TLS -> needs_action.
    sec_dis = _write_json(
        tmp_path / "sec_dis.json", {"redis_tls": "disable", "deploy_now": False}
    )
    with pytest.raises(agent_mode.AgentNeedsActionError) as exc_dis:
        run_agent_security(
            answers_path=sec_dis,
            draft=draft,
            prepare_fn=lambda: True,
            managed_ca_path=managed_ca,
            test_redis_fn=lambda _c: False,
        )
    assert exc_dis.value.action == "disable_redis_tls_in_cloud"

    # Disable once plaintext succeeds.
    code_dis, dis_payload = run_agent_security(
        answers_path=sec_dis,
        draft=draft,
        prepare_fn=lambda: True,
        managed_ca_path=managed_ca,
        test_redis_fn=lambda c: not bool(c.get("REDIS_TLS")),
    )
    assert code_dis == 0
    assert dis_payload["redis_tls"] is False
    assert secrets_mod.find_leaked_secret_keys(cfg.File.APP_SETTINGS_YAML.load()) == []


def test_agent_platform_commands_doctor_ai_mcp_secrets_jobs_monitoring_dev_auth_update_upgrade(
    isolated_install, tmp_path
):
    _, _cfg, _, _session, draft = isolated_install

    # doctor
    code_doc, doc_payload = run_agent_doctor(
        inspect_fn=lambda: {
            "ok": True,
            "project_id": "pilot-project-1",
            "issues": [],
            "features": {"redis_tls": False},
        }
    )
    assert code_doc == 0
    assert doc_payload["status"] == "ok"
    assert doc_payload["project_id"] == "pilot-project-1"

    # ai (with disable_ai_cache)
    cache_called: list[bool] = []
    code_ai, ai_payload = run_agent_ai(
        answers_path=_write_json(
            tmp_path / "ai.json",
            {
                "ai_enabled": True,
                "external_ai_enabled": True,
                "mcp_name": "custom-mcp",
                "ai_observability": True,
                "disable_ai_cache": True,
                "deploy_now": False,
            },
        ),
        draft=draft,
        prepare_fn=lambda: True,
        disable_cache_fn=lambda: (cache_called.append(True) or True),
    )
    assert code_ai == 0
    assert ai_payload["mcp_name"] == "custom-mcp"
    assert ai_payload["ai_cache_disabled"] is True
    assert cache_called == [True]

    # ai: built-in AI disabled while keeping external API/MCP enabled independently
    code_ext_only, ext_payload = run_agent_ai(
        answers_path=_write_json(
            tmp_path / "ai_ext_only.json",
            {
                "ai_enabled": False,
                "external_ai_enabled": True,
                "mcp_name": "connectors-only-mcp",
                "deploy_now": False,
            },
        ),
        draft=draft,
        prepare_fn=lambda: True,
    )
    assert code_ext_only == 0
    assert ext_payload["ai_enabled"] is False
    assert ext_payload["external_ai_enabled"] is True
    assert ext_payload["mcp_name"] == "connectors-only-mcp"
    assert ext_payload["ai_observability"] is False

    # Restore enabled state before subsequent mcp step
    draft.APP["AI_ENABLED"] = True
    draft.APP["EXTERNAL_AI_ENABLED"] = True

    # mcp
    mcp_deployed: list[bool] = []
    code_mcp, mcp_payload = run_agent_mcp(
        draft=draft,
        prepare_fn=lambda: True,
        deploy_fn=lambda: mcp_deployed.append(True),
    )
    assert code_mcp == 0
    assert mcp_payload["deployed"] is True
    assert mcp_deployed == [True]

    # secrets migrate
    code_mig, mig_payload = run_agent_secrets_migrate(
        answers_path=_write_json(tmp_path / "mig.json", {"deploy_now": False}),
        draft=draft,
        prepare_fn=lambda: True,
        migrate_fn=lambda **_kw: {
            "backend": "secret_manager",
            "secret_name": "lagniappe-runtime-secrets",
            "project_id": "pilot-project-1",
        },
    )
    assert code_mig == 0
    assert mig_payload["secrets_backend"] == "secret_manager"

    # jobs, monitoring, development, auth
    assert run_agent_jobs(draft=draft, prepare_fn=lambda: True, reconcile_fn=lambda: True)[0] == 0
    assert run_agent_monitoring(draft=draft, prepare_fn=lambda: True, reconcile_fn=lambda: None)[0] == 0
    assert run_agent_development(setup_dev_fn=lambda: 0)[0] == 0
    assert run_agent_auth(draft=draft, authenticate_fn=lambda: 0)[0] == 0

    # update: major-version gate before deploy
    draft.APP["VERSION"] = "1.9.0"
    draft.NODE["version"] = "2.0.0"
    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_major:
        run_agent_update(
            draft=draft,
            activate_fn=lambda **_kw: True,
            apply_update_fn=lambda **_kw: 0,
        )
    assert [f.key for f in exc_major.value.missing_fields] == ["confirm_major_upgrade"]

    code_upd, upd_payload = run_agent_update(
        answers_path=_write_json(
            tmp_path / "upd.json", {"confirm_major_upgrade": True, "deploy_now": True}
        ),
        draft=draft,
        activate_fn=lambda **_kw: True,
        apply_update_fn=lambda **_kw: 0,
    )
    assert code_upd == 0
    assert upd_payload["maintenance_required"] is True
    assert upd_payload["deployed"] is True

    # upgrade: preflight gate BEFORE git reset
    draft.APP["VERSION"] = "2.6.0"
    draft.NODE["version"] = "2.6.0"
    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_upg:
        run_agent_upgrade(
            branch="main",
            draft=draft,
            activate_fn=lambda **_kw: True,
            fetch_target_fn=lambda **_kw: {
                "branch": "main",
                "commit": "abcdef1234567890",
                "version": "2.7.0",
            },
            replace_repo_fn=lambda **_kw: pytest.fail("Must not reset before confirm_upgrade"),
        )
    assert [f.key for f in exc_upg.value.missing_fields] == ["confirm_upgrade"]

    replaced_commits: list[str] = []
    code_upg, upg_payload = run_agent_upgrade(
        branch="main",
        answers_path=_write_json(
            tmp_path / "upg.json", {"confirm_upgrade": True, "deploy_now": True}
        ),
        draft=draft,
        activate_fn=lambda **_kw: True,
        fetch_target_fn=lambda **_kw: {
            "branch": "main",
            "commit": "abcdef1234567890",
            "version": "2.7.0",
        },
        replace_repo_fn=lambda **kw: (replaced_commits.append(kw["target_commit"]) or True),
        refresh_deps_fn=lambda: None,
        apply_update_fn=lambda **_kw: 0,
    )
    assert code_upg == 0
    assert upg_payload["target_version"] == "2.7.0"
    assert replaced_commits == ["abcdef1234567890"]


def test_agent_lifecycle_commands_backup_archive_restore_and_handoff(
    isolated_install, tmp_path
):
    _, _cfg, _, _session, draft = isolated_install

    fake_manifest = SimpleNamespace(
        backup_id="20261130-abc123",
        export_completed_at="2026-11-30T12:00:00Z",
        source_database_id="(default)",
        consistency="consistent",
        application_version="2.6.0",
    )

    code_list, list_payload = run_agent_backup(
        action="list",
        validate_fn=lambda: True,
        list_backups_fn=lambda **_kw: [fake_manifest],
    )
    assert code_list == 0
    assert list_payload["count"] == 1

    code_create, create_payload = run_agent_backup(
        action="create",
        prepare_fn=lambda: True,
        create_backup_fn=lambda: fake_manifest,
    )
    assert code_create == 0
    assert create_payload["backup"]["backup_id"] == "20261130-abc123"

    code_prep, _ = run_agent_backup(
        action="prepare",
        backup_id="auto-1",
        prepare_fn=lambda: True,
        prepare_backup_fn=lambda _bid: fake_manifest,
    )
    assert code_prep == 0

    # backup delete confirmation gate
    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_del:
        run_agent_backup(
            action="delete",
            backup_id="20261130-abc123",
            prepare_fn=lambda: True,
            delete_backup_fn=lambda *_a, **_kw: pytest.fail("Must not delete unconfirmed"),
        )
    assert {f.key for f in exc_del.value.missing_fields} == {
        "confirm_delete",
        "confirm_backup_id",
    }

    deleted: list[str] = []
    code_del, del_payload = run_agent_backup(
        action="delete",
        backup_id="20261130-abc123",
        answers_path=_write_json(
            tmp_path / "del.json",
            {"confirm_delete": "DELETE", "confirm_backup_id": "20261130-abc123"},
        ),
        prepare_fn=lambda: True,
        delete_backup_fn=lambda bid, *, confirm: (
            assert_eq(confirm("prompt"), "DELETE") or deleted.append(bid) or True
        ),
    )
    assert code_del == 0
    assert del_payload["deleted"] is True
    assert deleted == ["20261130-abc123"]

    # archive validate & build
    code_av, av_payload = run_agent_archive(
        archive_target="validate",
        validation_path="/tmp/arch.zip",
        validate_archive_fn=lambda _p: {"archive_id": "a1", "entities": 10, "files": 2},
    )
    assert code_av == 0
    assert av_payload["valid"] is True

    code_ab, ab_payload = run_agent_archive(
        archive_target="20261130-abc123",
        zip_output=True,
        prepare_fn=lambda: True,
        build_archive_fn=lambda *_a, **_kw: Path("/tmp/20261130-abc123.zip"),
    )
    assert code_ab == 0
    assert ab_payload["output_path"] == "/tmp/20261130-abc123.zip"

    # restore --dry-run and live confirmation gate
    sample_plan = {
        "restore_id": "20261130-r1",
        "backup_id": "20261130-abc123",
        "project_id": "pilot-project-1",
        "application_version": "2.6.0",
        "safety_database": "lag-safety-1",
        "maintenance_version": "restore-maint",
        "merge": {"snapshot_entities": 5, "overwritten": 3, "restored_missing": 2},
    }
    code_dry, dry_payload = run_agent_restore(
        backup_id="20261130-abc123",
        dry_run=True,
        validate_fn=lambda: True,
        restore_plan_fn=lambda _bid: sample_plan,
    )
    assert code_dry == 0
    assert dry_payload["dry_run"] is True
    assert dry_payload["plan"]["restore_id"] == "20261130-r1"

    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_res:
        run_agent_restore(
            backup_id="20261130-abc123",
            dry_run=False,
            prepare_fn=lambda: True,
            restore_plan_fn=lambda _bid: sample_plan,
            restore_backup_fn=lambda *_a, **_kw: pytest.fail("Must not restore unconfirmed"),
        )
    assert exc_res.value.context["plan"]["restore_id"] == "20261130-r1"

    code_res, res_payload = run_agent_restore(
        backup_id="20261130-abc123",
        dry_run=False,
        answers_path=_write_json(
            tmp_path / "res.json",
            {"confirm_restore": "RESTORE", "confirm_backup_id": "20261130-abc123"},
        ),
        prepare_fn=lambda: True,
        restore_plan_fn=lambda _bid: sample_plan,
        restore_backup_fn=lambda _bid, *, dry_run, confirmation: (
            assert_eq(confirmation("prompt"), "RESTORE") or sample_plan
        ),
    )
    assert code_res == 0
    assert res_payload["dry_run"] is False

    # handoff: delegated confirmation gate
    draft.APP["INSTALLER_EMAIL"] = "contractor@agency.example"
    draft.APP["ADMIN_EMAIL"] = "owner@example.com"

    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_ho:
        run_agent_handoff(
            draft=draft,
            handoff_fn=lambda **_kw: pytest.fail("Must not handoff unconfirmed"),
        )
    assert {f.key for f in exc_ho.value.missing_fields} == {
        "confirm_handoff",
        "confirm_owner_email",
    }

    code_ho, ho_payload = run_agent_handoff(
        answers_path=_write_json(
            tmp_path / "ho.json",
            {"confirm_handoff": True, "confirm_owner_email": "owner@example.com"},
        ),
        draft=draft,
        handoff_fn=lambda *, confirm: (assert_eq(confirm("prompt"), "y") or 0),
    )
    assert code_ho == 0
    assert ho_payload["owner_email"] == "owner@example.com"


def test_dispatch_agent_command_emits_needs_input_json_end_to_end(
    isolated_install, monkeypatch, capsys
):
    from installer.agent_subcommands import providers as providers_mod

    monkeypatch.setattr(providers_mod, "_resolve_draft", lambda _d: isolated_install[4])
    from installer import verify

    monkeypatch.setattr(verify, "prepare_existing_installation", lambda: True)

    args = _parser().parse_args(["--agent", "url", "--json"])
    code = dispatch_agent_command(args)
    assert code == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "needs_input"
    assert payload["command"] == "url"
    assert {f["key"] for f in payload["missing_fields"]} == {
        "custom_domain",
        "dns_provider",
    }


def test_agent_url_defaults_dns_provider_to_manual_without_cloudflare_config(
    isolated_install,
):
    _, _cfg, _secrets_mod, _session, draft = isolated_install
    draft.APP.pop("CLOUDFLARE_ZONE_ID", None)
    draft.APP.pop("CLOUDFLARE_ACCOUNT_ID", None)

    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_manual:
        run_agent_url(answers_path=None, draft=draft, prepare_fn=lambda: True)
    dns_fields = {f.key: f for f in exc_manual.value.missing_fields}
    assert dns_fields["dns_provider"].default == "manual"

    draft.APP["CLOUDFLARE_ZONE_ID"] = "zone-123"
    with pytest.raises(agent_mode.AgentNeedsInputError) as exc_cf:
        run_agent_url(answers_path=None, draft=draft, prepare_fn=lambda: True)
    dns_fields_cf = {f.key: f for f in exc_cf.value.missing_fields}
    assert dns_fields_cf["dns_provider"].default == "cloudflare"


def assert_eq(actual: object, expected: object) -> None:
    assert actual == expected
