"""Unit contracts for production AI email ingestion and report handoff."""

import base64
from datetime import datetime, timedelta, UTC
import hashlib
import hmac
from io import BytesIO
from types import SimpleNamespace

import pytest

from config.ai_email import AI_EMAIL_LIMITS, normalize_ai_email_config
from lagniappe.core.definitions import Action
from lagniappe.core.tools.email import ai as ai_email
from lagniappe.core.tools.email.ai import (
    AIEmailRejection,
    AIEmailWebhookError,
    InboundAttachment,
    REPLY_MARKER,
    ResendAIEmailClient,
    normalize_resend_message,
    parse_mailbox,
    parse_resend_event,
    verify_svix_signature,
)
from testing.utility.test_entities import TestEntities


pytestmark = pytest.mark.unit


def _config():
    return normalize_ai_email_config(
        {
            "provider": "resend",
            "enabled": True,
            "domain": "inbound.example.com",
            "resend": {
                "domainId": "domain-1",
                "webhookId": "webhook-1",
                "webhookSecret": "whsec_dGVzdC1zZWNyZXQ=",
                "inboundApiKey": "re_full",
                "sendingApiKey": "re_send",
                "senderEmail": "noreply@example.com",
                "senderName": "Lagniappe",
            },
        }
    )


def _signed_headers(raw_body, *, event_id="event-1", timestamp=None):
    timestamp = (
        int(datetime.now(UTC).timestamp())
        if timestamp is None
        else timestamp
    )
    signed = f"{event_id}.{timestamp}.".encode() + raw_body
    signature = base64.b64encode(
        hmac.new(b"test-secret", signed, hashlib.sha256).digest()
    ).decode()
    return {
        "svix-id": event_id,
        "svix-timestamp": str(timestamp),
        "svix-signature": f"v0,ignored v1,{signature}",
    }


def test_svix_signature_verification_accepts_raw_body_case_insensitive_headers_and_any_v1_signature():
    raw_body = b'{"type":"email.received","data":{"email_id":"one"}}'
    headers = {
        key.title(): value for key, value in _signed_headers(raw_body).items()
    }
    headers["Svix-Signature"] = (
        f"v1,{base64.b64encode(b'wrong').decode()} "
        f"{headers['Svix-Signature']} v2,ignored"
    )

    assert (
        verify_svix_signature(
            raw_body,
            headers,
            "whsec_dGVzdC1zZWNyZXQ=",
        )
        == "event-1"
    )


def test_svix_signature_verification_rejects_changed_or_non_bytes_body():
    raw_body = b"{}"
    headers = _signed_headers(raw_body)
    with pytest.raises(AIEmailWebhookError) as changed:
        verify_svix_signature(b"{ }", headers, "whsec_dGVzdC1zZWNyZXQ=")
    assert str(changed.value) == ""

    for not_raw_bytes in ("{}", bytearray(b"{}")):
        with pytest.raises(
            AIEmailWebhookError,
            match=r"^Webhook body must be raw bytes\.$",
        ):
            verify_svix_signature(
                not_raw_bytes,
                headers,
                "whsec_dGVzdC1zZWNyZXQ=",
            )


def test_svix_signature_verification_rejects_missing_or_malformed_authentication_inputs():
    raw_body = b"{}"
    signed_headers = _signed_headers(raw_body)
    invalid_inputs = []
    for missing_header in signed_headers:
        invalid_inputs.append(
            (
                {
                    key: value
                    for key, value in signed_headers.items()
                    if key != missing_header
                },
                "whsec_dGVzdC1zZWNyZXQ=",
            )
        )
    invalid_inputs.extend(

            (
                {**signed_headers, "svix-signature": malformed},
                "whsec_dGVzdC1zZWNyZXQ=",
            )
            for malformed in ("malformed", "v1,not-base64!", "v1,too,many")

    )
    invalid_inputs.append((signed_headers, "whsec_a"))

    for headers, secret in invalid_inputs:
        with pytest.raises(AIEmailWebhookError) as invalid:
            verify_svix_signature(raw_body, headers, secret)
        assert str(invalid.value) == ""


def test_svix_signature_verification_rejects_replayed_or_future_events():
    raw_body = b"{}"
    now = int(datetime.now(UTC).timestamp())

    for timestamp in (now - 301, now + 301):
        with pytest.raises(AIEmailWebhookError) as invalid:
            verify_svix_signature(
                raw_body,
                _signed_headers(raw_body, timestamp=timestamp),
                "whsec_dGVzdC1zZWNyZXQ=",
            )
        assert str(invalid.value) == ""


def test_parse_resend_event_rejects_malformed_shapes():
    assert parse_resend_event(b'{"type":"email.received","data":{}}') == {
        "type": "email.received",
        "data": {},
    }
    for raw_body in (b"not-json", b"[]", b'{"type": 2, "data": {}}'):
        with pytest.raises(AIEmailWebhookError):
            parse_resend_event(raw_body)


class _HTTPResponse:
    ok = True
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def test_resend_runtime_client_retrieves_with_full_key_and_sends_with_scoped_key():
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/attachments"):
            return _HTTPResponse({"data": []})
        return _HTTPResponse({"id": "provider-object"})

    client = ResendAIEmailClient("re_full", "re_send", request=request)
    client.retrieve_received_email("email-1")
    client.list_received_attachments("email-1")
    client.retrieve_received_attachment("email-1", "attachment-1")
    client.send_email({"subject": "test"}, idempotency_key="feedback/one")

    assert calls[0][1].endswith("/emails/receiving/email-1")
    assert calls[1][1].endswith("/emails/receiving/email-1/attachments")
    assert calls[2][1].endswith("/emails/receiving/email-1/attachments/attachment-1")
    assert all(
        call[2]["headers"]["Authorization"] == "Bearer re_full" for call in calls[:3]
    )
    assert calls[3][1].endswith("/emails")
    assert calls[3][2]["headers"]["Authorization"] == "Bearer re_send"
    assert calls[3][2]["headers"]["Idempotency-Key"] == "feedback/one"


def test_resend_attachment_download_is_bounded_and_does_not_return_signed_url():
    closed = []

    class Download:
        ok = True
        status_code = 200

        def iter_content(self, *, chunk_size):
            assert chunk_size > 0
            yield b"hello"
            yield b" world"

        def close(self):
            closed.append(True)

    for hostname in ("cdn.resend.app", "inbound-cdn.resend.com"):
        client = ResendAIEmailClient(
            "re_full",
            "re_send",
            request=lambda *_args, host=hostname, **_kwargs: _HTTPResponse(
                {"download_url": f"https://{host}/signed-secret"}
            ),
            download_request=lambda *_args, **_kwargs: Download(),
        )
        upload, size = client.download_received_attachment(
            "email-1",
            {
                "id": "attachment-1",
                "filename": "notes.txt",
                "content_type": "text/plain",
            },
            max_file_bytes=20,
            max_total_bytes=20,
        )
        try:
            assert size == 11
            assert upload.read() == b"hello world"
            assert "signed-secret" not in repr(upload)
        finally:
            upload.close()

    for max_file_bytes, max_total_bytes, total_bytes in (
        (10, 20, 0),
        (20, 20, 10),
    ):
        client = ResendAIEmailClient(
            "re_full",
            "re_send",
            request=lambda *_args, **_kwargs: _HTTPResponse(
                {"download_url": "https://cdn.resend.app/signed-secret"}
            ),
            download_request=lambda *_args, **_kwargs: Download(),
        )
        with pytest.raises(AIEmailRejection, match="size limit"):
            client.download_received_attachment(
                "email-1",
                {
                    "id": "attachment-1",
                    "filename": "notes.txt",
                    "content_type": "text/plain",
                },
                max_file_bytes=max_file_bytes,
                max_total_bytes=max_total_bytes,
                total_bytes=total_bytes,
            )

    assert closed == [True, True, True, True]


def test_inbound_message_normalization_routes_alias_and_strips_reply_marker():
    message = normalize_resend_message(
        {
            "id": "email-1",
            "from": "Owner <Owner@EXAMPLE.COM>",
            "to": ["AI@inbound.example.com"],
            "subject": "  Review\r\nthis  ",
            "text": f"Keep this\n\n{REPLY_MARKER}\nOld thread",
            "headers": {},
            "created_at": "2026-08-14T12:00:00Z",
        },
        [
            {
                "id": "attachment-1",
                "filename": "notes.txt",
                "content_type": "text/plain",
                "size": 12,
            }
        ],
        _config(),
    )
    assert message.sender == "Owner@example.com"
    assert message.subject == "Review this"
    assert message.text_body == "Keep this"
    assert message.attachments[0].filename == "notes.txt"

    html_message = normalize_resend_message(
        {
            "id": "email-2",
            "from": "Owner@example.com",
            "to": ["ai@inbound.example.com"],
            "subject": "HTML",
            "text": "",
            "html": "<p>Hello <strong>there</strong></p><script>bad()</script>",
            "headers": {},
        },
        [],
        _config(),
    )
    assert "Hello" in html_message.text_body
    assert "bad()" not in html_message.text_body
    for malformed in (
        "one@example.com, two@example.com",
        "Friends: owner@example.com;",
    ):
        with pytest.raises(AIEmailRejection, match="Sender"):
            parse_mailbox(malformed)


def test_email_policy_ignores_saved_alias_and_limit_overrides(monkeypatch):
    config = _config()
    config.update(
        aliases={"ai": "assistant", "ask": "ask"},
        limits={"maxFileBytes": 10**12, "hourlyPerUser": 10**12},
    )
    raw_message = {
        "id": "email-policy",
        "from": "owner@example.com",
        "to": ["ai@inbound.example.com"],
        "subject": "Review insurance",
        "text": "Read the attached note.",
        "headers": {},
    }
    message = normalize_resend_message(raw_message, [], config)
    assert ai_email.receiving_address(config) == "ai@inbound.example.com"
    for alias in ("assistant", "ask", "create", "organize"):
        with pytest.raises(AIEmailRejection) as error:
            normalize_resend_message(
                {**raw_message, "to": [f"{alias}@inbound.example.com"]}, [], config
            )
        assert error.value.code == "route_invalid"

    checked_limits = []

    def check_limit(scope, actor, limit, window):
        checked_limits.append((scope, limit, window))
        return {"allowed": True, "retry_after": 0}

    monkeypatch.setattr("lagniappe.core.tools.cache.rate_limit.check_limit", check_limit)
    user = SimpleNamespace(access=lambda _required: True, urlsafe_key="user-policy")
    ai_email._preflight_submission(message, user, config)
    assert checked_limits == [("ai-email-hour", 30, 3600), ("ai-email-day", 200, 86400)]

    oversized = normalize_resend_message(raw_message, [{
        "id": "attachment-policy",
        "filename": "oversized.txt",
        "content_type": "text/plain",
        "size": AI_EMAIL_LIMITS["maxFileBytes"] + 1,
    }], config)
    with pytest.raises(AIEmailRejection) as error:
        ai_email._preflight_submission(oversized, user, config)
    assert error.value.code == "attachment_contract"


def test_inbound_attachment_disposition_overrides_content_id():
    attachment = InboundAttachment(
        "attachment-1",
        "photo.jpg",
        "image/jpeg",
        77_546,
        content_disposition="attachment",
        content_id="provider-content-id",
    )
    assert not attachment.inline
    assert InboundAttachment(
        "attachment-2",
        "inline.jpg",
        "image/jpeg",
        100,
        content_disposition="inline",
        content_id="provider-content-id",
    ).inline
    assert InboundAttachment(
        "attachment-3",
        "legacy-inline.jpg",
        "image/jpeg",
        100,
        content_id="provider-content-id",
    ).inline


def test_inline_attachment_selection_keeps_user_content_and_filters_signature_art(
    monkeypatch,
):
    monkeypatch.setattr(
        "lagniappe.core.tools.cache.rate_limit.check_limit",
        lambda *_args: {"allowed": True, "retry_after": 0},
    )
    message = normalize_resend_message(
        {
            "id": "email-inline",
            "from": "Owner@example.com",
            "to": ["ai@inbound.example.com"],
            "subject": "",
            "text": "[image: 2020_UCV_school_portrait.jpg]",
            "html": (
                '<img src="cid:photo-content" '
                'alt="2020_UCV_school_portrait.jpg">'
                '<div class="gmail_signature">'
                '<img src="cid:signature-content" alt="logo.png">'
                "</div>"
                '<blockquote><img src="cid:quoted-content" '
                'alt="quoted.png"></blockquote>'
            ),
            "headers": {},
        },
        [
            {
                "id": "photo",
                "filename": "2020_UCV_school_portrait.jpg",
                "content_type": "image/jpeg",
                "content_disposition": "inline",
                "content_id": "photo-content",
                "size": 77_546,
            },
            {
                "id": "signature",
                "filename": "logo.png",
                "content_type": "image/png",
                "content_disposition": "inline",
                "content_id": "signature-content",
                "size": 2_048,
            },
            {
                "id": "quoted",
                "filename": "quoted.png",
                "content_type": "image/png",
                "content_disposition": "inline",
                "content_id": "quoted-content",
                "size": 3_048,
            },
        ],
        _config(),
    )

    user = SimpleNamespace(access=lambda _required: True, urlsafe_key="user-one")
    _instructions, attachments = ai_email._preflight_submission(
        message, user, _config()
    )

    assert [attachment.id for attachment in attachments] == ["photo"]

    image_only = normalize_resend_message(
        {
            "id": "email-image-only",
            "from": "Owner@example.com",
            "to": ["ai@inbound.example.com"],
            "subject": "",
            "text": "",
            "html": "",
            "headers": {},
        },
        [
            {
                "id": "photo-only",
                "filename": "camera-photo.jpg",
                "content_type": "image/jpeg",
                "content_disposition": "inline",
                "content_id": "photo-only-content",
                "size": 77_546,
            }
        ],
        _config(),
    )
    _instructions, attachments = ai_email._preflight_submission(
        image_only, user, _config()
    )

    assert [attachment.id for attachment in attachments] == ["photo-only"]


def test_email_report_shape_preserves_safe_inbound_display_fields():
    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    report = TestEntities.get(
        "REPORT",
        {
            "parent": user,
            "user": user,
        },
    )
    report.origin = "email"
    report.inbound_manifest = {
        "subject": "Quarterly notes",
        "body": "Summarize this",
        "tool": "ask",
        "alias": "ai@inbound.example.com",
        "received_at": "2026-08-14T12:00:00Z",
        "attachments": [{"filename": "notes.txt", "size": 12}],
    }
    assert report.origin == "email"
    assert report.inbound_manifest["subject"] == "Quarterly notes"
    assert "headers" not in report.inbound_manifest
    assert "provider_message_id" not in report.inbound_manifest
    legacy = TestEntities.get(
        "REPORT", {"name": "Legacy", "parent": user, "user": user}
    )
    assert legacy.origin == "web"


def test_email_report_file_is_viewable_only_by_submitter_or_owner():
    submitter = TestEntities.get(
        "USER", {"name": "Submitter", "email": "submitter@example.com", "owner": False}
    )
    stranger = TestEntities.get(
        "USER", {"name": "Stranger", "email": "stranger@example.com", "owner": False}
    )
    file = TestEntities.get("FILE", {"filename": "private.txt"})
    file.report_user = submitter
    assert file.allowed(Action.VIEW, user=submitter)
    assert not file.allowed(Action.VIEW, user=stranger)


def test_report_feedback_links_to_report_and_remains_available_after_disable(
    monkeypatch,
):
    from lagniappe import CONFIG

    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    user.email = "Owner@example.com"
    report = TestEntities.get(
        "REPORT",
        {
            "hash": "email-report-one",
            "parent": user,
            "user": user,
            "tool": "ask",
        },
    )
    report.origin = "email"
    report.inbound_manifest = {
        "alias": "ai@inbound.example.com",
        "requested_tool": "ai",
        "resolved_tool": "ask",
    }
    config = _config()
    config["enabled"] = False
    monkeypatch.setattr(CONFIG, "AI_EMAIL_CONFIG", config)
    monkeypatch.setattr(CONFIG, "CUSTOM_DOMAIN", "app.example.com")
    monkeypatch.setattr(CONFIG, "SECRET_KEY", "feedback-secret")
    sent = []
    client = SimpleNamespace(
        send_email=lambda payload, *, idempotency_key: sent.append(
            (payload, idempotency_key)
        )
    )

    ai_email.send_report_feedback(report, "success", client=client)

    payload, idempotency_key = sent[0]
    assert payload["to"] == ["Owner@example.com"]
    assert payload["reply_to"] == "ai@inbound.example.com"
    assert "https://app.example.com/tools/reports/email-report-one" in payload["text"]
    assert REPLY_MARKER in payload["text"]
    assert payload["headers"]["Auto-Submitted"] == "auto-generated"
    assert idempotency_key.startswith("ai-email/success/")


def test_report_terminal_feedback_uses_generic_notification_delivery():
    from lagniappe.core.tools.deferred_jobs.adapters.reports import ReportAdapter

    adapter = ReportAdapter()
    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    email_report = TestEntities.get(
        "REPORT", {"parent": user, "user": user, "tool": "ask"}
    )
    email_report.origin = "email"
    browser_report = TestEntities.get(
        "REPORT", {"parent": user, "user": user, "tool": "ask"}
    )

    def context(report, parameters):
        return SimpleNamespace(
            input=lambda name: report if name == "report" else None,
            parameters=parameters,
        )

    assert not adapter.external_delivery_required(context(email_report, {}))
    assert not adapter.external_delivery_required(
        context(email_report, {"mode": "revise"})
    )
    assert not adapter.external_delivery_required(context(browser_report, {}))


@pytest.fixture
def email_event_store(monkeypatch):
    from lagniappe.core.tools.database import ai_email as email_database

    class Record(dict):
        def __init__(self, key=None, **_kwargs):
            super().__init__()
            self.key = key

    class Store:
        def __init__(self):
            self.rows = {}

        def key(self, kind, identifier, parent=None):
            return kind, identifier, parent

        def transaction(self):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, key, transaction=None):
            return self.rows.get(key)

        def put(self, record):
            self.rows[record.key] = record

    store = Store()
    monkeypatch.setattr(email_database, "Entity", Record)
    monkeypatch.setattr(email_database.DATA, "_datastore_client", store)
    return store


def test_ai_email_event_claim_is_durable_and_replay_safe(email_event_store):
    from lagniappe.core.tools.database import ai_email as email_database

    digest = "a" * 64
    now = datetime.now(UTC)

    assert email_database.claim_ai_email_event(digest, "lease-one", now)["claimed"]
    active = email_database.claim_ai_email_event(
        digest, "lease-two", now + timedelta(seconds=1)
    )
    assert active == {"claimed": False, "reason": "active", "state": "processing"}
    assert not email_database.release_ai_email_event(digest, "wrong-lease", now)
    assert email_database.release_ai_email_event(digest, "lease-one", now)
    resumed = email_database.claim_ai_email_event(digest, "lease-two", now)
    assert resumed["claimed"]
    assert email_database.finish_ai_email_event(digest, "lease-two", "accepted", now)
    terminal = email_database.claim_ai_email_event(digest, "lease-three", now)
    assert terminal == {"claimed": False, "reason": "terminal", "state": "accepted"}
    only_row = next(iter(email_event_store.rows.values()))
    assert "lease_token" not in only_row
    assert "event-1" not in repr(only_row)


class _InboundClient:
    def retrieve_received_email(self, email_id):
        return {
            "id": email_id,
            "from": "Owner@example.com",
            "to": ["ai@inbound.example.com"],
            "subject": "Question",
            "text": "What changed?",
            "headers": {},
        }

    def list_received_attachments(self, _email_id):
        return []


def test_process_resend_email_hands_off_to_existing_report_pipeline(
    monkeypatch, email_event_store
):
    from unittest.mock import Mock

    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import ai_email as email_database
    from lagniappe.core.tools.database import get as database_get

    user = TestEntities.get(
        "USER",
        {"name": "Owner", "owner": False},
    )
    user.email = "Owner@example.com"
    user.is_public = False
    report = SimpleNamespace(urlsafe_key="report-one")
    user_lookups = []
    monkeypatch.setattr(
        database_get,
        "user",
        lambda email: user_lookups.append(email) or "raw-user",
    )
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda value, *, request: user if value == "raw-user" else None,
    )
    monkeypatch.setattr(
        ai_email,
        "_preflight_submission",
        lambda message, actor, config: ("Subject: Question\n\nWhat changed?", ()),
    )
    handoff = Mock(return_value=report)
    monkeypatch.setattr(ai_email, "_create_email_report", handoff)

    def redeliver():
        return ai_email.process_resend_email(
            {"type": "email.received", "data": {"email_id": "email-1"}},
            "event-1",
            _config(),
            "secret",
            client=_InboundClient(),
        )

    # The first worker stopped after claiming the event, before handoff.
    now = datetime.now(UTC)
    monkeypatch.setattr(ai_email, "datetime", SimpleNamespace(now=lambda _tz: now))
    digest = hmac.digest(b"secret", b"resend:event-1", "sha256").hex()
    assert email_database.claim_ai_email_event(digest, "first-worker", now)["claimed"]
    active = redeliver()
    assert (active.state, active.code) == ("duplicate", "active")
    handoff.assert_not_called()

    now += timedelta(minutes=5)
    result = redeliver()
    assert result.state == "accepted"
    assert result.report is report
    duplicate = redeliver()
    assert (duplicate.state, duplicate.code) == ("duplicate", "terminal")
    handoff.assert_called_once()
    assert user_lookups == ["Owner@example.com"]

    user.email = "different@example.com"
    mismatched = ai_email.process_resend_email(
        {"type": "email.received", "data": {"email_id": "email-2"}},
        "event-2",
        _config(),
        "secret",
        client=_InboundClient(),
    )
    assert mismatched.state == "ignored"
    assert mismatched.code == "sender_unknown"

    def _row_state(digest_value: str) -> str:
        key = email_database.create_named_key("site", f"ai-email-event:{digest_value}")
        return email_event_store.rows[key]["state"]

    event_one_digest = hmac.digest(b"secret", b"resend:event-1", "sha256").hex()
    email_one_digest = hmac.digest(b"secret", b"resend-email:email-1", "sha256").hex()
    event_two_digest = hmac.digest(b"secret", b"resend:event-2", "sha256").hex()
    email_two_digest = hmac.digest(b"secret", b"resend-email:email-2", "sha256").hex()
    assert _row_state(event_one_digest) == "accepted"
    assert _row_state(email_one_digest) == "accepted"
    assert _row_state(event_two_digest) == "ignored"
    assert _row_state(email_two_digest) == "ignored"
    assert handoff.call_args.args[4] == email_one_digest


def test_process_resend_email_deduplicates_by_email_id_and_rfc_message_id(
    monkeypatch, email_event_store
):
    from unittest.mock import Mock

    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import ai_email as email_database
    from lagniappe.core.tools.database import get as database_get

    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    user.email = "Owner@example.com"
    user.is_public = False
    report = SimpleNamespace(urlsafe_key="report-one")
    monkeypatch.setattr(database_get, "user", lambda _email: "raw-user")
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda value, *, request: user if value == "raw-user" else None,
    )
    monkeypatch.setattr(
        ai_email,
        "_preflight_submission",
        lambda message, actor, config: ("Subject: Invoice\n\nPlease organize.", ()),
    )
    handoff = Mock(return_value=report)
    monkeypatch.setattr(ai_email, "_create_email_report", handoff)

    class MessageClient:
        def __init__(self, *, recipient="ai@inbound.example.com", message_id="<dup-1@mail.example>"):
            self.recipient = recipient
            self.message_id = message_id
            self.retrieve_calls = 0

        def retrieve_received_email(self, email_id):
            self.retrieve_calls += 1
            return {
                "id": email_id,
                "from": "Owner@example.com",
                "to": [self.recipient],
                "subject": "Invoice",
                "text": "Please organize.",
                "message_id": self.message_id,
                "headers": {"Message-ID": self.message_id},
            }

        def list_received_attachments(self, _email_id):
            return []

    now = datetime.now(UTC)
    monkeypatch.setattr(ai_email, "datetime", SimpleNamespace(now=lambda _tz: now))

    def _row_state(digest_value: str) -> str:
        key = email_database.create_named_key("site", f"ai-email-event:{digest_value}")
        return email_event_store.rows[key]["state"]

    # Active email_id claim blocks a second svix-id with retryable duplicate and releases its event lease.
    email_one_digest = hmac.digest(b"secret", b"resend-email:email-1", "sha256").hex()
    assert email_database.claim_ai_email_event(email_one_digest, "other-worker", now)["claimed"]
    active_dup = ai_email.process_resend_email(
        {"type": "email.received", "data": {"email_id": "email-1"}},
        "event-second-active",
        _config(),
        "secret",
        client=MessageClient(),
    )
    assert (active_dup.state, active_dup.code) == ("duplicate", "active")
    second_active_digest = hmac.digest(b"secret", b"resend:event-second-active", "sha256").hex()
    assert _row_state(second_active_digest) == "retry"
    handoff.assert_not_called()

    # After expiry, the first delivery succeeds.
    now += timedelta(minutes=5)
    first_client = MessageClient()
    first = ai_email.process_resend_email(
        {"type": "email.received", "data": {"email_id": "email-1"}},
        "event-1",
        _config(),
        "secret",
        client=first_client,
    )
    assert first.state == "accepted"
    assert handoff.call_count == 1

    # A second webhook with a new svix-id for the SAME email_id is deduplicated before calling Resend.
    same_email_client = MessageClient()
    dup_email = ai_email.process_resend_email(
        {"type": "email.received", "data": {"email_id": "email-1"}},
        "event-2",
        _config(),
        "secret",
        client=same_email_client,
    )
    assert (dup_email.state, dup_email.code) == ("duplicate", "terminal")
    assert same_email_client.retrieve_calls == 0
    event_two_digest = hmac.digest(b"secret", b"resend:event-2", "sha256").hex()
    assert _row_state(event_two_digest) == "ignored"
    assert handoff.call_count == 1

    # A second SMTP delivery with a new svix-id AND new email_id but the SAME RFC Message-ID is deduplicated.
    dup_rfc = ai_email.process_resend_email(
        {"type": "email.received", "data": {"email_id": "email-2"}},
        "event-3",
        _config(),
        "secret",
        client=MessageClient(),
    )
    assert (dup_rfc.state, dup_rfc.code) == ("duplicate", "terminal")
    assert handoff.call_count == 1

    # A different +tag (e.g. ai+note@) with the same RFC Message-ID is not blocked.
    note_created = Mock()
    monkeypatch.setattr(ai_email, "_create_email_note", note_created)
    other_tag = ai_email.process_resend_email(
        {"type": "email.received", "data": {"email_id": "email-3"}},
        "event-4",
        _config(),
        "secret",
        client=MessageClient(recipient="ai+note@inbound.example.com"),
    )
    assert (other_tag.state, other_tag.code) == ("accepted", "note_created")
    note_created.assert_called_once()


def test_process_resend_email_retries_when_expected_attachments_are_not_ready(
    monkeypatch, email_event_store
):
    from unittest.mock import Mock

    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import get as database_get

    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    user.email = "Owner@example.com"
    user.is_public = False
    monkeypatch.setattr(database_get, "user", lambda _email: "raw-user")
    monkeypatch.setattr(
        Entities,
        "fetch_one",
        lambda value, *, request: user if value == "raw-user" else None,
    )
    handoff = Mock(return_value=SimpleNamespace(urlsafe_key="report-one"))
    monkeypatch.setattr(ai_email, "_create_email_report", handoff)

    class DelayedAttachmentClient:
        def __init__(self):
            self.attachments = []

        def retrieve_received_email(self, email_id):
            return {
                "id": email_id,
                "from": "Owner@example.com",
                "to": ["ai@inbound.example.com"],
                "subject": "Receipt",
                "text": "Please file this.",
                "headers": {},
            }

        def list_received_attachments(self, _email_id):
            return list(self.attachments)

    client = DelayedAttachmentClient()
    event = {
        "type": "email.received",
        "data": {
            "email_id": "email-delayed",
            "attachments": [{"id": "att-1", "filename": "receipt.pdf"}],
        },
    }

    with pytest.raises(ai_email.AIEmailProviderError, match="not ready"):
        ai_email.process_resend_email(
            event, "event-delayed", _config(), "secret", client=client
        )
    handoff.assert_not_called()
    # Both event and email_id leases were released so retry can reclaim immediately.
    assert {row["state"] for row in email_event_store.rows.values()} == {"retry"}

    client.attachments = [
        {
            "id": "att-1",
            "filename": "receipt.pdf",
            "content_type": "application/pdf",
            "size": 1024,
        }
    ]
    monkeypatch.setattr(
        ai_email,
        "_preflight_submission",
        lambda message, actor, config: (
            "Subject: Receipt\n\nPlease file this.",
            message.attachments,
        ),
    )
    retried = ai_email.process_resend_email(
        event, "event-delayed", _config(), "secret", client=client
    )
    assert retried.state == "accepted"
    handoff.assert_called_once()
    assert len(handoff.call_args.args[3]) == 1


def test_create_shared_address_email_report_preserves_routing_input(monkeypatch):
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

    user = SimpleNamespace(urlsafe_key="user-one")
    message = SimpleNamespace(
        provider_message_id="provider-message-one",
        subject="Paid invoice",
        text_body="Fill its task and save the confirmation number.",
        received_at="2026-08-15T12:00:00Z",
    )
    attachment = InboundAttachment(
        "attachment-one",
        "invoice.pdf",
        "application/pdf",
        1200,
    )
    saved = []
    starts = []

    monkeypatch.setattr(
        database_utility, "create_named_key", lambda *_args: "report-key"
    )
    monkeypatch.setattr(Entities, "fetch_one", lambda *_args, **_kwargs: None)

    def create_report(data, *, key):
        return SimpleNamespace(
            **data,
            key=key,
            urlsafe_key="email-report-one",
        )

    monkeypatch.setattr(Entities.REPORT, "create", create_report)
    monkeypatch.setattr(Entities, "save", lambda *entities: saved.append(entities))
    monkeypatch.setattr(
        DeferredJobs,
        "start",
        lambda spec: starts.append(spec) or (SimpleNamespace(), None),
    )

    report = ai_email._create_email_report(
        message,
        user,
        "Subject: Paid invoice\n\nFill its task.",
        (attachment,),
        "a" * 64,
        _config(),
    )

    assert not hasattr(report, "tool")
    assert report.name == "AI: Paid invoice"
    assert report.inbound_manifest["alias"] == "ai@inbound.example.com"
    assert report.inbound_manifest["attachments"] == [attachment.display_record()]
    assert saved == [(report,)]
    assert starts[0].actor is user
    assert "requested_tool" not in starts[0].parameters
    assert starts[0].parameters["attachments"] == [attachment.job_record()]


def test_email_ingest_adapter_starts_existing_report_job_idempotently(monkeypatch):
    from lagniappe import CONFIG
    from lagniappe.core.tools.deferred_jobs.adapters import email as email_adapters

    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    user.email = "Owner@example.com"
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Ask: Question",
            "tool": "ask",
            "input_files": [],
            "user": user,
            "parent": user,
        },
    )
    report.origin = "email"
    starts = []
    feedback = []
    monkeypatch.setattr(CONFIG, "AI_EMAIL_CONFIG", _config())
    monkeypatch.setattr(email_adapters.Entities, "save", lambda *_args: None)
    monkeypatch.setattr(
        "lagniappe.core.tools.deferred_jobs.service.DeferredJobs.start",
        lambda spec: (
            starts.append(spec) or SimpleNamespace(urlsafe_key="child-job"),
            None,
        ),
    )
    monkeypatch.setattr(
        ai_email,
        "send_report_feedback",
        lambda submitted, kind, client=None: feedback.append((submitted, kind)),
    )
    checkpoint_state = {}

    def checkpoint_stage(stage, values=None, phase=None):
        checkpoint_state.update(
            {
                "schema_version": 1,
                "stage": stage,
                **(values or {}),
            }
        )

    context = SimpleNamespace(
        actor=user,
        parameters={"attachments": [], "event_digest": "a" * 64},
        checkpoint=checkpoint_state,
        input=lambda name: report if name == "report" else None,
        ensure_active=lambda: None,
        checkpoint_stage=checkpoint_stage,
    )
    checkpoint = email_adapters.EmailIngestAdapter().prepare(context)
    assert checkpoint == {
        "schema_version": 1,
        "stage": "acceptance_sent",
        "report_job": "child-job",
    }
    assert starts[0].job_type.value == "report-ai"
    assert starts[0].idempotency_key == f"ai-email/report/{'a' * 64}"
    assert feedback == [(report, "acceptance")]


def test_email_attachment_and_report_handoff_preserve_concurrent_opt_out(monkeypatch):
    from lagniappe import CONFIG
    from lagniappe.core.entities import Entities
    from lagniappe.core.mutations import executor
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.tools.deferred_jobs.adapters.email import EmailIngestAdapter
    from lagniappe.core.tools.deferred_jobs.adapters.reports import AIReportAdapter
    from lagniappe.core.tools.deferred_jobs.context import DeferredJobContext
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

    user = TestEntities.get("USER", {"hash": "email-owner"})
    user.notification_email_mode = "DAILY"
    report = TestEntities.get(
        "REPORT", {"hash": "email-report", "parent": user, "user": user, "origin": "email"}
    )
    file = TestEntities.get("FILE", {"hash": "attachment"})
    attachment = InboundAttachment("attachment-1", "notes.txt", "text/plain", 5)
    rows = {user.key: dict(user.db)}
    owner_masks = []

    def download(*_args, **_kwargs):
        # A separate request opts out after the worker has loaded its actor.
        rows[user.key].update(
            notification_email_mode="NONE", notification_email_opt_out_epoch=1
        )
        return BytesIO(b"notes"), 5

    def save_mutations(writes):
        for entity, mask in writes:
            if entity.key == user.key:
                owner_masks.append(mask)
            if mask is None:
                rows[entity.key] = dict(entity.db)
            else:
                rows[entity.key].update({field: entity.db[field] for field in mask})

    def start_report(spec):
        job = SimpleNamespace(urlsafe_key="child-job", idempotency_key=spec.idempotency_key)
        child = DeferredJobContext(
            job=job, actor=spec.actor, notification=None,
            inputs=spec.inputs, parameters={}, checkpoint={},
        )
        AIReportAdapter().started(child)
        return job, None

    monkeypatch.setattr(CONFIG, "AI_EMAIL_CONFIG", _config())
    monkeypatch.setattr(database_utility, "create_named_key", lambda *_args: file.key)
    monkeypatch.setattr(database_utility, "save_mutations", save_mutations)
    monkeypatch.setattr(executor, "execute_post_commit", lambda _plan: ([], []))
    monkeypatch.setattr(
        Entities, "fetch_one", lambda key, **_kw: report if key == report.urlsafe_key else None
    )
    monkeypatch.setattr(Entities.FILE, "create", lambda **_kw: file)
    monkeypatch.setattr(ResendAIEmailClient, "download_received_attachment", download)
    monkeypatch.setattr(DeferredJobs, "start", start_report)
    monkeypatch.setattr(ai_email, "send_report_feedback", lambda *_args, **_kw: None)
    context = DeferredJobContext(
        job=SimpleNamespace(),
        actor=user,
        notification=None,
        inputs={"report": report},
        parameters={"attachments": [attachment.job_record()], "event_digest": "a" * 64},
        checkpoint={},
    )

    EmailIngestAdapter().prepare(context)

    assert rows[user.key]["notification_email_mode"] == "NONE"
    assert rows[user.key]["notification_email_opt_out_epoch"] == 1
    assert owner_masks and all(mask == ("modified",) for mask in owner_masks)
    assert file.key in rows
    assert rows[report.key]["input_files"] == [file.key]
    assert report.deferred_job["key"] == "child-job"


def test_email_ingest_failure_surfaces_bounded_diagnostic(monkeypatch):
    from lagniappe.core.tools.deferred_jobs.adapters import email as email_adapters

    user = TestEntities.get("USER", {"name": "Owner", "owner": False})
    report = TestEntities.get(
        "REPORT",
        {
            "name": "Organize: image.jpg",
            "tool": "organize",
            "user": user,
            "parent": user,
            "status": "pending",
            "pending": True,
        },
    )
    report.origin = "email"
    saved = []
    feedback = []
    monkeypatch.setattr(
        email_adapters.Entities,
        "fetch_one",
        lambda *_args, **_kwargs: report,
    )
    monkeypatch.setattr(
        email_adapters.Entities,
        "save",
        lambda *entities: saved.extend(entities),
    )
    monkeypatch.setattr(
        ai_email,
        "send_report_feedback",
        lambda submitted, kind, *, message=None: feedback.append(
            (submitted, kind, message)
        ),
    )
    context = SimpleNamespace(
        actor=user,
        parameters={
            "provider_message_id": "private-provider-id",
            "attachments": [{"id": "private-attachment-id"}],
            "event_digest": "private-digest",
            "_diagnostic_code": "attachment_download_failed",
        },
        checkpoint={},
        input=lambda name: report if name == "report" else None,
    )
    error = ai_email.AIEmailProviderError("Resend returned an invalid attachment URL.")

    adapter = email_adapters.EmailIngestAdapter()
    adapter.failure(context, error)
    expected = (
        "The email submission could not be prepared. "
        "Diagnostic: attachment_download_failed. "
        "Resend returned an invalid attachment URL."
    )
    assert report.error == expected
    assert saved == [report]

    adapter.cleanup(context, terminal=True)
    adapter.external_delivery(context, succeeded=False, error=error)
    assert feedback == [(report, "failure", expected)]
    assert context.parameters == {"_diagnostic_message": expected}


def test_submission_contract_keeps_create_and_organize_report_only(monkeypatch):
    monkeypatch.setattr(
        "lagniappe.core.tools.cache.rate_limit.check_limit",
        lambda *_args: {"allowed": True, "retry_after": 0},
    )
    user = SimpleNamespace(access=lambda _required: True, urlsafe_key="user-one")
    message = SimpleNamespace(
        headers={},
        subject="Create this",
        text_body="Use the existing report workflow.",
        attachments=(InboundAttachment("file-1", "notes.txt", "text/plain", 10),),
    )
    update_instructions, update_files = ai_email._preflight_submission(
        SimpleNamespace(headers={}, subject="Complete the CLI task", text_body="", attachments=()),
        user, _config(),
    )
    assert update_files == ()
    assert "Complete the CLI task" in update_instructions
    with pytest.raises(AIEmailRejection, match="requires a subject, message body, or attachment"):
        ai_email._preflight_submission(
            SimpleNamespace(
                headers={}, subject="", text_body="", attachments=()
            ),
            user,
            _config(),
        )
    instructions, attachments = ai_email._preflight_submission(
        message,
        user,
        _config(),
    )
    assert instructions.startswith("Subject: Create this")
    assert [attachment.filename for attachment in attachments] == ["notes.txt"]


def test_optional_sdks_stay_lazy_at_module_import():
    import subprocess
    import sys

    probe = (
        "import sys; "
        "import lagniappe.core.tools.email.ai; "
        "import lagniappe.core.tools.files.extract; "
        "assert 'svix' not in sys.modules; "
        "assert 'google.cloud.documentai' not in sys.modules"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.unit
def test_smtp_reply_to_and_automation_email_footer():
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.tools.email import automations as email_automations
    from lagniappe.core.tools.email import smtp as smtp_email

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            pass

        def login(self, user, pwd):
            pass

        def send_message(self, message):
            sent_messages.append(message)

    smtp_cfg = {
        "provider": "smtp",
        "service": "SMTP",
        "host": "smtp.example.test",
        "port": 587,
        "security": "starttls",
        "username": "u",
        "password": "p",
        "senderEmail": "noreply@example.test",
        "senderName": "Lagniappe",
    }

    smtp_email.send_email(
        "user@example.test",
        "Digest",
        "Plain body",
        "<p>HTML body</p>",
        config=smtp_cfg,
        smtp_factory=FakeSMTP,  # type: ignore[arg-type]
        reply_to="ai@example.test\r\nBcc: evil@attacker.test",
    )
    assert len(sent_messages) == 1
    assert sent_messages[0]["Reply-To"] is None

    sent_messages.clear()
    smtp_email.send_email(
        "user@example.test",
        "Digest",
        "Plain body",
        "<p>HTML body</p>",
        config=smtp_cfg,
        smtp_factory=FakeSMTP,  # type: ignore[arg-type]
        reply_to="ai@example.test",
    )
    assert sent_messages[0]["Reply-To"] == "ai@example.test"

    row = DatastoreEntity(Key("automations", 42, project="test-project"))
    row["type"] = "automation"
    auto = Automation(row)
    auto.name = "Weekly Summary"
    rep = SimpleNamespace(
        urlsafe_key="rep-1",
        status="complete",
        summary="Done",
        proposal={"summary": "Done"},
        result=None,
    )
    _subject, text_body, html_body = email_automations.build_automation_email(
        auto, rep, base_url="https://app.example.test", reply_to="ai@example.test"  # type: ignore[arg-type]
    )
    assert "Reply to this email to follow up with AI." in text_body
    assert "Reply to this email to follow up with AI." in html_body


@pytest.mark.unit
def test_inbound_email_plus_addressing_note_and_automation_triggers(monkeypatch):
    from unittest.mock import Mock
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import AI
    from lagniappe.core.entities import Entities
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.properties.automation import normalize_inputs, normalize_slug
    from lagniappe.core.tools.automations import targets as automation_targets

    config = {
        "provider": "resend",
        "enabled": True,
        "domain": "mail.example.test",
        "resend": {
            "inboundApiKey": "in-key",
            "sendingApiKey": "send-key",
            "senderEmail": "noreply@mail.example.test",
            "senderName": "Lagniappe",
            "webhookSecret": "whsec_test",
            "domainId": "d1",
            "webhookId": "w1",
        },
    }
    assert ai_email._validate_recipient(["ai@mail.example.test"], config) == ("ai", None)
    assert ai_email._validate_recipient(["ai+note@mail.example.test"], config) == (
        "ai",
        "note",
    )
    assert ai_email._validate_recipient(
        ["ai+Morning_Brief@mail.example.test"], config
    ) == ("ai", "morning-brief")
    with pytest.raises(ai_email.AIEmailRejection):
        ai_email._validate_recipient(
            ["ai@mail.example.test", "ai+note@mail.example.test"], config
        )

    assert normalize_slug("Morning Briefing!") == "morning-briefing"
    with pytest.raises(ValueError, match="reserved"):
        normalize_slug("note")

    user = SimpleNamespace(
        key="u-key",
        urlsafe_key="u-urlsafe",
        email="alice@example.test",
        is_public=False,
        active=True,
        access=lambda level: level in {AI.ASK, AI.CREATE},
    )
    saved_notes = []
    sent_replies = []

    class FakeClient:
        def send_email(self, payload, *, idempotency_key):
            sent_replies.append((payload, idempotency_key))
            return {"id": "sent-1"}

    monkeypatch.setattr(
        Entities.NOTE,
        "save_idempotent",
        classmethod(
            lambda cls, data, offline_id=None: saved_notes.append((data, offline_id))
            or SimpleNamespace()
        ),
    )
    monkeypatch.setattr(Entities, "touch", Mock())
    monkeypatch.setattr(
        ai_email, "_site_home_url", lambda _cfg=None: "https://app.example.test/"
    )

    msg = ai_email.InboundMessage(
        provider_message_id="msg-1",
        sender="alice@example.test",
        recipients=("ai+note@mail.example.test",),
        subject="Gate code",
        text_body="4829",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="note",
    )
    ai_email._create_email_note(msg, user, (), "digest12345", config, FakeClient())
    assert len(saved_notes) == 1
    note_data, offline_id = saved_notes[0]
    assert note_data["visibility"] == "private"
    assert note_data["scope"] == "home"
    assert note_data["body"] == "Gate code\n\n4829"
    assert offline_id.startswith("email-note-")
    assert sent_replies[0][0]["subject"] == "Note saved to Home"

    monkeypatch.setattr(
        automation_targets, "find_user_automation_by_slug", lambda _u, _s: None
    )
    unknown_msg = ai_email.InboundMessage(
        provider_message_id="msg-2",
        sender="alice@example.test",
        recipients=("ai+missing-slug@mail.example.test",),
        subject="Run",
        text_body="Go",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="missing-slug",
    )
    with pytest.raises(ai_email.AIEmailRejection) as err:
        ai_email._trigger_email_automation(
            unknown_msg, user, (), "digest999", config, FakeClient()
        )
    assert err.value.code == "automation_not_found"

    loc_row = DatastoreEntity(Key("automations", 43, project="test-project"))
    loc_row["type"] = "automation"
    loc_auto = Automation(loc_row)
    loc_auto.name = "Check-in"
    loc_auto.trigger = "manual"
    loc_auto.inputs = normalize_inputs(["location"])
    monkeypatch.setattr(
        automation_targets, "find_user_automation_by_slug", lambda _u, _s: loc_auto
    )
    loc_msg = ai_email.InboundMessage(
        provider_message_id="msg-3",
        sender="alice@example.test",
        recipients=("ai+check-in@mail.example.test",),
        subject="Here",
        text_body="",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="check-in",
    )
    with pytest.raises(ai_email.AIEmailRejection) as err2:
        ai_email._trigger_email_automation(
            loc_msg, user, (), "digest888", config, FakeClient()
        )
    assert err2.value.code == "automation_inputs_unsupported"


@pytest.mark.unit
def test_trigger_email_automation_passes_deterministic_report_key(monkeypatch):
    from google.cloud.datastore import Entity as DatastoreEntity
    from google.cloud.datastore import Key
    from lagniappe.core.definitions import AI
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.properties.automation import normalize_inputs
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.automations import targets as automation_targets
    from lagniappe.core.tools.database import utility as database_utility

    config = _config()
    row = DatastoreEntity(Key("automations", 44, project="test-project"))
    row["type"] = "automation"
    automation = Automation(row)
    automation.name = "Digest"
    automation.trigger = "manual"
    automation.inputs = normalize_inputs([])
    user = SimpleNamespace(
        key="u-key",
        urlsafe_key="u-urlsafe",
        email="alice@example.test",
        is_public=False,
        active=True,
        access=lambda level: level in {AI.ASK, AI.CREATE},
    )
    digest = "ab" * 32
    expected_key = Key("activity", f"email-auto-{digest}", parent=automation.key)
    seen_keys = []
    sent_replies = []
    report = SimpleNamespace(urlsafe_key="rep-auto-email")

    class FakeClient:
        def send_email(self, payload, *, idempotency_key):
            sent_replies.append((payload, idempotency_key))
            if len(sent_replies) == 1:
                raise ai_email.AIEmailProviderError("transient reply failure")
            return {"id": "sent-1"}

    monkeypatch.setattr(
        automation_targets, "find_user_automation_by_slug", lambda _u, _s: automation
    )
    monkeypatch.setattr(
        database_utility,
        "create_named_key",
        lambda kind, name, parent=None: (
            expected_key
            if (kind, name, parent) == ("report", f"email-auto-{digest}", automation)
            else pytest.fail(f"Unexpected key request: {(kind, name, parent)}")
        ),
    )

    def fake_start(auto, actor, *, trigger_source, quick_text, input_files, report_key):
        seen_keys.append(report_key)
        return report, len(seen_keys) == 1

    monkeypatch.setattr(automation_runner, "start_automation_run", fake_start)
    monkeypatch.setattr(
        ai_email, "report_url", lambda rep: f"https://app.test/reports/{rep.urlsafe_key}"
    )

    message = ai_email.InboundMessage(
        provider_message_id="msg-auto",
        sender="alice@example.test",
        recipients=("ai+digest@inbound.example.com",),
        subject="Run digest",
        text_body="Please summarize.",
        headers={},
        received_at="2026-12-18T00:00:00Z",
        attachments=(),
        tag="digest",
    )
    client = FakeClient()
    with pytest.raises(ai_email.AIEmailProviderError, match="transient reply failure"):
        ai_email._trigger_email_automation(message, user, (), digest, config, client)
    returned = ai_email._trigger_email_automation(message, user, (), digest, config, client)

    assert returned is report
    assert seen_keys == [expected_key, expected_key]
    assert sent_replies[0][1] == sent_replies[1][1] == f"ai-email/automation/{digest[:40]}"
    assert sent_replies[1][0]["subject"] == "Automation started: Digest"
