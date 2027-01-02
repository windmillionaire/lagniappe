"""Signed inbound-email boundary and handoff to saved AI report workflows."""

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from config.ai_email import AIEmailConfig
    from lagniappe.core.entities.ai_report import AIReport

from contextlib import ExitStack
from dataclasses import dataclass, replace
from datetime import datetime, UTC
from email import policy
from email.parser import Parser
from html import escape
import hashlib
import hmac
import json
import re
import tempfile
from urllib.parse import quote, urlparse
import uuid

from bs4 import BeautifulSoup
import requests
lazy from svix.webhooks import Webhook, WebhookVerificationError
from werkzeug.datastructures import FileStorage, Headers
from werkzeug.utils import secure_filename

from config.ai_email import AI_EMAIL_ALIAS, AI_EMAIL_LIMITS, normalize_email_address


RESEND_API_ROOT = "https://api.resend.com"
RESEND_TIMEOUT = 15
REPLY_MARKER = "--- Reply above this line to start a new report ---"
SPOOL_MEMORY_BYTES = 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 64 * 1024
_PROVIDER_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,254}$")
_CONTENT_TYPE_PATTERN = re.compile(
    r"^[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+$"
)
_INLINE_IMAGE_MARKER_PATTERN = re.compile(
    r"\[\s*image\s*:\s*([^\]\r\n]+?)\s*\]", re.IGNORECASE
)
_IGNORED_INLINE_CONTAINER_PATTERN = re.compile(
    r"(?:^|[\s_-])(?:gmail[-_]?signature|apple[-_]?signature|signature|"
    r"gmail[-_]?quote|yahoo[-_]?quoted|quoted|moz[-_]?cite)(?:$|[\s_-])",
    re.IGNORECASE,
)


class AttachmentRecord(TypedDict):
    id: str
    filename: str
    content_type: str
    size: int


class ReceivedEvent(TypedDict):
    type: str
    data: dict[str, object]


class AIEmailWebhookError(ValueError):
    """Raised when a webhook cannot cross the signed request boundary."""


class AIEmailProviderError(RuntimeError):
    """Raised for a bounded provider operation that should be retried."""


class AIEmailRejection(ValueError):
    """A safe, correctable submission rejection for a known user."""

    def __init__(self, code: str, message: str, *, silent: bool = False) -> None:
        super().__init__(message)
        self.code = str(code)
        self.public_message = str(message)
        self.silent = bool(silent)


@dataclass(frozen=True)
class InboundAttachment:
    """Provider-neutral attachment metadata with no signed URL."""

    id: str
    filename: str
    content_type: str
    size: int
    content_disposition: str | None = None
    content_id: str | None = None
    include_inline: bool = False

    @property
    def inline(self) -> bool:
        if self.content_disposition:
            return self.content_disposition == "inline"
        return bool(self.content_id)

    @property
    def submitted(self) -> bool:
        """Return whether this part should enter the report attachment pipeline."""
        return not self.inline or self.include_inline

    def job_record(self) -> AttachmentRecord:
        return {
            "id": self.id,
            "filename": self.filename,
            "content_type": self.content_type,
            "size": self.size,
        }

    def display_record(self) -> dict[str, str | int]:
        return {
            "filename": self.filename,
            "content_type": self.content_type,
            "size": self.size,
        }


@dataclass(frozen=True)
class InboundMessage:
    """Provider-neutral received message used by submission policy."""

    provider_message_id: str
    sender: str
    recipients: tuple[str, ...]
    subject: str
    text_body: str
    headers: dict[str, object]
    received_at: str
    attachments: tuple[InboundAttachment, ...]
    tag: str | None = None


@dataclass(frozen=True)
class AIEmailSubmissionResult:
    """Bounded result returned to the webhook route."""

    state: str
    code: str | None = None
    report: AIReport | None = None


def _header(headers, name):
    wanted = name.casefold()
    for key, value in (headers or {}).items():
        if str(key).casefold() == wanted:
            return str(value or "")
    return ""


def verify_svix_signature(raw_body: bytes, headers: Mapping[str, str] | Headers, webhook_secret: str) -> str:
    """Verify a Resend/Svix signature against the untouched request bytes."""
    if not isinstance(raw_body, bytes):
        raise AIEmailWebhookError("Webhook body must be raw bytes.")

    try:
        Webhook(webhook_secret).verify(raw_body, dict(headers.items()))
    except WebhookVerificationError as error:
        raise AIEmailWebhookError() from error
    except Exception as error:
        # The SDK can surface malformed secrets, bodies, headers, or signature
        # entries through ordinary decoding and value exceptions.
        raise AIEmailWebhookError() from error

    event_id = _header(headers, "svix-id").strip()
    if not event_id:
        raise AIEmailWebhookError()
    return event_id


def parse_resend_event(raw_body: bytes) -> ReceivedEvent:
    """Decode one signed Resend event without retaining its raw payload."""
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AIEmailWebhookError("Webhook body is not valid UTF-8 JSON.") from error
    if not isinstance(payload, dict):
        raise AIEmailWebhookError("Webhook event must be an object.")
    event_type = payload.get("type")
    data = payload.get("data")
    if not isinstance(event_type, str) or not isinstance(data, dict):
        raise AIEmailWebhookError("Webhook event shape is invalid.")
    return {"type": event_type, "data": data}


def _provider_id(value, label):
    identifier = str(value or "").strip()
    if not _PROVIDER_ID_PATTERN.fullmatch(identifier):
        raise AIEmailProviderError(f"Resend {label} ID is invalid.")
    return identifier


class ResendAIEmailClient:
    """Small runtime Resend adapter for received messages, files, and feedback."""

    def __init__(
        self,
        inbound_api_key: str,
        sending_api_key: str,
        *,
        request: Callable[..., requests.Response] | None = None,
        download_request: Callable[..., requests.Response] | None = None,
    ) -> None:
        self.inbound_api_key = inbound_api_key
        self.sending_api_key = sending_api_key
        self.request = request or requests.request
        self.download_request = download_request or requests.get

    def _request(self, method, path, api_key, *, json_data=None, headers=None):
        request_headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Lagniappe-AI-Email/1",
        }
        request_headers.update(headers or {})
        try:
            response = self.request(
                method,
                f"{RESEND_API_ROOT}{path}",
                headers=request_headers,
                json=json_data,
                timeout=RESEND_TIMEOUT,
            )
        except (requests.ConnectionError, requests.Timeout) as error:
            raise AIEmailProviderError("Resend API request was unavailable.") from error
        if not response.ok:
            raise AIEmailProviderError(
                f"Resend API returned HTTP {response.status_code}."
            )
        try:
            payload = response.json()
        except ValueError as error:
            raise AIEmailProviderError("Resend API returned invalid JSON.") from error
        if not isinstance(payload, dict):
            raise AIEmailProviderError("Resend API returned an invalid object.")
        return payload

    def retrieve_received_email(self, email_id: str) -> dict[str, object]:
        email_id = _provider_id(email_id, "received-email")
        return self._request(
            "GET",
            f"/emails/receiving/{quote(email_id, safe='')}",
            self.inbound_api_key,
        )

    def list_received_attachments(self, email_id: str) -> list[object]:
        email_id = _provider_id(email_id, "received-email")
        payload = self._request(
            "GET",
            f"/emails/receiving/{quote(email_id, safe='')}/attachments",
            self.inbound_api_key,
        )
        data = payload.get("data")
        if not isinstance(data, list):
            raise AIEmailProviderError("Resend returned an invalid attachment list.")
        return data

    def retrieve_received_attachment(self, email_id: str, attachment_id: str) -> dict[str, object]:
        email_id = _provider_id(email_id, "received-email")
        attachment_id = _provider_id(attachment_id, "attachment")
        return self._request(
            "GET",
            f"/emails/receiving/{quote(email_id, safe='')}/attachments/"
            f"{quote(attachment_id, safe='')}",
            self.inbound_api_key,
        )

    def download_received_attachment(
        self,
        email_id: str,
        attachment: AttachmentRecord,
        *,
        max_file_bytes: int,
        max_total_bytes: int,
        total_bytes: int = 0,
    ) -> tuple[FileStorage, int]:
        """Return a bounded spooled upload without exposing the signed URL."""
        metadata = self.retrieve_received_attachment(email_id, attachment["id"])
        download_url = str(metadata.get("download_url") or "").strip()
        parsed = urlparse(download_url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or not (
                parsed.hostname == "cdn.resend.app"
                or parsed.hostname == "resend.com"
                or parsed.hostname.endswith(".resend.com")
            )
        ):
            raise AIEmailProviderError("Resend returned an invalid attachment URL.")
        with ExitStack() as cleanup:
            spool = cleanup.enter_context(
                tempfile.SpooledTemporaryFile(max_size=SPOOL_MEMORY_BYTES, mode="w+b")
            )
            actual = 0
            response = None
            try:
                try:
                    response = self.download_request(
                        download_url,
                        stream=True,
                        timeout=RESEND_TIMEOUT,
                    )
                except (requests.ConnectionError, requests.Timeout) as error:
                    raise AIEmailProviderError(
                        "Resend attachment download was unavailable."
                    ) from error
                if not response.ok:
                    raise AIEmailProviderError(
                        f"Resend attachment download returned HTTP {response.status_code}."
                    )
                for chunk in response.iter_content(chunk_size=DOWNLOAD_CHUNK_BYTES):
                    if not chunk:
                        continue
                    actual += len(chunk)
                    if actual > max_file_bytes or total_bytes + actual > max_total_bytes:
                        raise AIEmailRejection(
                            "attachment_contract",
                            "One or more attachments exceeded the AI email size limit.",
                        )
                    spool.write(chunk)
                if actual <= 0:
                    raise AIEmailRejection(
                        "attachment_contract",
                        "Empty attachments cannot be submitted by email.",
                    )
                spool.seek(0)
                filename = secure_filename(attachment.get("filename") or "") or "attachment.bin"
                upload = FileStorage(
                    stream=spool,
                    filename=filename,
                    content_type=(
                        attachment.get("content_type") or "application/octet-stream"
                    ),
                    content_length=actual,
                )
            finally:
                if response is not None and hasattr(response, "close"):
                    response.close()
            cleanup.pop_all()  # FileStorage owns the open stream on success.
            return upload, actual

    def send_email(self, payload: Mapping[str, object], *, idempotency_key: str) -> dict[str, object]:
        return self._request(
            "POST",
            "/emails",
            self.sending_api_key,
            json_data=payload,
            headers={"Idempotency-Key": idempotency_key},
        )


def parse_mailbox(value: object) -> str:
    """Return one normalized mailbox while preserving exact local-part spelling."""
    if not isinstance(value, str) or any(ord(character) < 32 for character in value):
        raise AIEmailRejection("sender_unknown", "Sender address is invalid.", silent=True)
    try:
        header = Parser(policy=policy.default).parsestr(f"From: {value}\n\n")["From"]
        addresses = tuple(header.addresses)
        named_groups = tuple(
            group for group in header.groups if group.display_name is not None
        )
    except (AttributeError, IndexError, TypeError, ValueError):
        addresses = ()
        named_groups = ()
        header = None
    if (
        header is None
        or header.defects
        or len(addresses) != 1
        or named_groups
        or not addresses[0].addr_spec
    ):
        raise AIEmailRejection("sender_unknown", "Sender address is invalid.", silent=True)
    try:
        return normalize_email_address(addresses[0].addr_spec)
    except ValueError as error:
        raise AIEmailRejection(
            "sender_unknown", "Sender address is invalid.", silent=True
        ) from error


def _normalize_subject(value):
    text = str(value or "").replace("\r", " ").replace("\n", " ")
    text = "".join(
        character if ord(character) >= 32 and ord(character) != 127 else " "
        for character in text
    )
    return " ".join(text.split()).strip()


def _html_to_text(value):
    soup = BeautifulSoup(str(value or ""), "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return soup.get_text("\n")


def normalize_message_body(text: object, html: object = None) -> str:
    """Normalize provider text without broad reply or quote heuristics."""
    source = text if isinstance(text, str) and text.strip() else _html_to_text(html)
    source = str(source or "").replace("\r\n", "\n").replace("\r", "\n")
    source = "".join(
        character
        for character in source
        if character in {"\n", "\t"} or (ord(character) >= 32 and ord(character) != 127)
    )
    marker_index = source.find(REPLY_MARKER)
    if marker_index >= 0:
        source = source[:marker_index]
    lines = [line.rstrip(" \t") for line in source.split("\n")]
    normalized = "\n".join(lines).strip(" \t\n")
    return re.sub(r"\n{4,}", "\n\n\n", normalized)


def _attachment_reference_key(value):
    return secure_filename(str(value or "")).casefold()


def _content_id_key(value):
    key = str(value or "").strip()
    if key[:4].casefold() == "cid:":
        key = key[4:]
    return key.strip("<> ").casefold()


def _ignored_inline_image(image):
    for node in (image, *image.parents):
        if getattr(node, "name", None) == "blockquote":
            return True
        if not hasattr(node, "attrs"):
            continue
        attributes = []
        for name in ("id", "class", "data-smartmail"):
            value = node.attrs.get(name)
            if isinstance(value, (list, tuple)):
                attributes.extend(str(item) for item in value)
            elif value:
                attributes.append(str(value))
        if _IGNORED_INLINE_CONTAINER_PATTERN.search(" ".join(attributes)):
            return True
    return False


def _matching_inline_images(attachment, html):
    raw_html = str(html or "")
    marker_index = raw_html.find(REPLY_MARKER)
    if marker_index >= 0:
        raw_html = raw_html[:marker_index]
    if not raw_html.strip():
        return ()

    filename = _attachment_reference_key(attachment.filename)
    content_id = _content_id_key(attachment.content_id)
    matches = []
    soup = BeautifulSoup(raw_html, "html.parser")
    for image in soup.find_all("img"):
        source = str(image.get("src") or "").strip()
        source_id = (
            _content_id_key(source) if source.casefold().startswith("cid:") else ""
        )
        alternate = _attachment_reference_key(image.get("alt"))
        if (content_id and source_id == content_id) or (
            filename and alternate == filename
        ):
            matches.append(image)
    return tuple(matches)


def _select_inline_attachments(attachments, body, html):
    """Select intentional inline content while filtering signature and reply art."""
    ordinary = tuple(item for item in attachments if not item.inline)
    inline = tuple(item for item in attachments if item.inline)
    if not inline:
        return frozenset()

    marker_filenames = {
        _attachment_reference_key(match)
        for match in _INLINE_IMAGE_MARKER_PATTERN.findall(body or "")
    }
    meaningful_body = _INLINE_IMAGE_MARKER_PATTERN.sub("", body or "").strip()
    image_only_message = not meaningful_body and not ordinary
    selected = set()
    for attachment in inline:
        matching_images = _matching_inline_images(attachment, html)
        if any(not _ignored_inline_image(image) for image in matching_images):
            selected.add(attachment.id)
            continue
        if matching_images:
            continue
        if _attachment_reference_key(attachment.filename) in marker_filenames:
            selected.add(attachment.id)
            continue
        if image_only_message:
            selected.add(attachment.id)
    return frozenset(selected)


_PLUS_TAG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _validate_recipient(recipients, config):
    if not isinstance(recipients, (list, tuple)):
        raise AIEmailRejection("route_invalid", "AI email recipient is invalid.")
    from lagniappe.core.properties.automation import normalize_slug

    expected_domain = str(config["domain"]).casefold()
    alias_lower = AI_EMAIL_ALIAS.casefold()
    recognized: list[tuple[str, str | None]] = []
    for value in recipients:
        try:
            mailbox = parse_mailbox(value)
        except AIEmailRejection:
            continue
        local, domain = mailbox.rsplit("@", 1)
        if domain.casefold() != expected_domain:
            continue
        local_lower = local.casefold()
        if local_lower == alias_lower:
            recognized.append(("ai", None))
        elif local_lower.startswith(f"{alias_lower}+"):
            raw_tag = local[len(alias_lower) + 1 :]
            if not _PLUS_TAG_PATTERN.fullmatch(raw_tag):
                raise AIEmailRejection(
                    "route_invalid",
                    "AI email plus-address tag is invalid.",
                )
            normalized_tag = normalize_slug(raw_tag, allow_reserved=True)
            if not normalized_tag:
                raise AIEmailRejection(
                    "route_invalid",
                    "AI email plus-address tag is invalid.",
                )
            recognized.append(("ai", normalized_tag))
    unique = tuple(dict.fromkeys(recognized))
    if len(unique) != 1:
        raise AIEmailRejection(
            "route_invalid",
            "Send the message to exactly one Lagniappe AI email address.",
        )
    return unique[0]


def _normalize_attachment(value):
    if not isinstance(value, dict):
        raise AIEmailRejection(
            "attachment_contract", "Resend returned invalid attachment metadata."
        )
    identifier = _provider_id(value.get("id"), "attachment")
    filename = secure_filename(str(value.get("filename") or "")) or "attachment.bin"
    content_type = (
        str(value.get("content_type") or "application/octet-stream")
        .split(";", 1)[0]
        .strip()
        .casefold()
    )
    if not _CONTENT_TYPE_PATTERN.fullmatch(content_type):
        content_type = "application/octet-stream"
    disposition = str(value.get("content_disposition") or "").casefold() or None
    content_id = str(value.get("content_id") or "").strip() or None
    try:
        size = int(value.get("size", ""))
    except (TypeError, ValueError) as error:
        raise AIEmailRejection(
            "attachment_contract", "Attachment sizes could not be verified."
        ) from error
    return InboundAttachment(
        id=identifier,
        filename=filename,
        content_type=content_type,
        size=size,
        content_disposition=disposition,
        content_id=content_id,
    )


def normalize_resend_message(message: object, attachments: Sequence[object], config: AIEmailConfig) -> InboundMessage:
    """Validate a Resend response and return only provider-neutral fields."""
    if not isinstance(message, dict):
        raise AIEmailProviderError("Resend returned an invalid received email.")
    email_id = _provider_id(message.get("id"), "received-email")
    recipients = message.get("to")
    if not isinstance(recipients, list):
        raise AIEmailProviderError("Resend returned invalid recipients.")
    _alias, tag = _validate_recipient(recipients, config)
    sender = parse_mailbox(message.get("from"))
    subject = _normalize_subject(message.get("subject"))
    body = normalize_message_body(message.get("text"), message.get("html"))
    headers = message.get("headers")
    if not isinstance(headers, dict):
        headers = {}
    normalized_attachments = tuple(_normalize_attachment(item) for item in attachments)
    selected_inline = _select_inline_attachments(
        normalized_attachments,
        body,
        message.get("html"),
    )
    normalized_attachments = tuple(
        replace(item, include_inline=item.id in selected_inline)
        for item in normalized_attachments
    )
    received_at = _normalize_subject(message.get("created_at"))[:64]
    return InboundMessage(
        provider_message_id=email_id,
        sender=sender,
        recipients=tuple(str(item) for item in recipients),
        subject=subject,
        text_body=body,
        headers=headers,
        received_at=received_at,
        attachments=normalized_attachments,
        tag=tag,
    )


def _automated_message(message):
    headers = message.headers
    auto_submitted = _header(headers, "auto-submitted").strip().casefold()
    if auto_submitted and auto_submitted != "no":
        return True
    if any(
        _header(headers, name).strip()
        for name in (
            "list-id",
            "list-post",
            "list-unsubscribe",
            "x-auto-response-suppress",
            "x-autoreply",
            "x-autorespond",
        )
    ):
        return True
    precedence = _header(headers, "precedence").strip().casefold()
    if precedence in {"bulk", "list", "junk"}:
        return True
    content_type = _header(headers, "content-type").casefold()
    return "multipart/report" in content_type or "message/delivery-status" in content_type


def _instructions(subject, body):
    return f"Subject: {subject or '(no subject)'}\n\n{body}".rstrip()


def _preflight_submission(message, user, config):
    from lagniappe.core.definitions import AI
    from lagniappe.core.tools.cache.rate_limit import check_limit

    if _automated_message(message):
        raise AIEmailRejection("automated_mail", "Automated mail is ignored.", silent=True)
    if not user.access(AI.ASK):
        raise AIEmailRejection(
            "ai_access_denied",
            "Your account does not currently have access to AI reports.",
        )

    submitted = tuple(item for item in message.attachments if item.submitted)
    limits = AI_EMAIL_LIMITS
    if len(submitted) > limits["maxFiles"]:
        raise AIEmailRejection(
            "attachment_contract",
            f"A maximum of {limits['maxFiles']} attachments may be submitted.",
        )
    if any(item.size <= 0 for item in submitted):
        raise AIEmailRejection(
            "attachment_contract", "Empty attachments cannot be submitted by email."
        )
    if any(item.size > limits["maxFileBytes"] for item in submitted):
        raise AIEmailRejection(
            "attachment_contract", "Each attachment must be no larger than 30 MiB."
        )
    if sum(item.size for item in submitted) > limits["maxTotalFileBytes"]:
        raise AIEmailRejection(
            "attachment_contract", "Attachments may total no more than 50 MiB."
        )
    instructions = _instructions(message.subject, message.text_body)
    if not (message.subject or message.text_body or submitted):
        raise AIEmailRejection("body_required", "AI email requires a subject, message body, or attachment.")
    if len(instructions.encode("utf-8")) > limits["maxBodyBytes"]:
        raise AIEmailRejection(
            "body_too_large", "The email subject and message body exceed 64 KiB."
        )

    for scope, limit, window in (
        ("ai-email-hour", limits["hourlyPerUser"], 3600),
        ("ai-email-day", limits["dailyPerUser"], 86400),
    ):
        result = check_limit(scope, user.urlsafe_key, limit, window)
        if not result["allowed"]:
            minutes = max((int(result["retry_after"]) + 59) // 60, 1)
            raise AIEmailRejection(
                "rate_limited",
                f"AI email submission limit reached. Try again in about {minutes} minute(s).",
            )
    return instructions, submitted


def _compact_report_name(message, attachments):
    source = message.subject or " ".join(message.text_body.split())
    if not source:
        source = attachments[0].filename if len(attachments) == 1 else f"{len(attachments)} files"
    return f"AI: {source[:80]}{'...' if len(source) > 80 else ''}"


def report_url(report: AIReport, config: Mapping[str, object] | None = None) -> str:
    if config is None:
        from lagniappe import CONFIG

        domain = CONFIG.CUSTOM_DOMAIN
    else:
        domain = config.get("applicationDomain") or config.get("customDomain")
    return f"https://{domain}/tools/reports/{report.urlsafe_key}"


def receiving_address(config: AIEmailConfig) -> str:
    return f"{AI_EMAIL_ALIAS}@{config['domain']}"


def _stored_email(user):
    """Normalize a stored mailbox without turning legacy bad data into retries."""
    try:
        return normalize_email_address(user.email)
    except ValueError:
        return ""


def _feedback_payload(config, user, kind, *, report=None, message=None):
    label = "AI"
    link = report_url(report) if report is not None else None
    if kind == "acceptance":
        subject = f"{label} email accepted"
        text = f"Your email was accepted and a {label} report is being prepared."
        text += " Any proposed changes will require review in Lagniappe."
    elif kind == "success":
        is_answer = bool(report and report.output_kind == "answer")
        subject = f"{label} {'answer' if is_answer else 'proposal'} ready"
        summary = str(
            (getattr(report, "proposal", None) or {}).get("summary") or ""
        ).strip()
        if is_answer:
            text = (
                summary[:4000]
                if summary
                else "Your answer is ready."
            )
        else:
            lead = f"Your {label} proposal is ready for review. No changes were applied."
            text = f"{lead}\n\n{summary[:2000]}" if summary else lead
    elif kind == "failure":
        subject = f"{label} report could not be completed"
        text = message or "The report could not be completed. Open it for details."
    else:
        subject = f"{label} email was not accepted"
        text = message or "The email could not be submitted."
    if link:
        text = f"{text}\n\nOpen report: {link}"
    text = f"{text}\n\n{REPLY_MARKER}"
    html_parts = [f"<p>{escape(paragraph)}</p>" for paragraph in text.split("\n\n")]
    if link:
        escaped_link = escape(link, quote=True)
        html_parts = [
            part.replace(
                escape(f"Open report: {link}"),
                f'Open report: <a href="{escaped_link}">{escaped_link}</a>',
            )
            for part in html_parts
        ]
    resend = config["resend"]
    reply_to = receiving_address(config)
    return {
        "from": f"{resend['senderName']} <{resend['senderEmail']}>",
        "to": [user.email],
        "reply_to": reply_to,
        "subject": subject,
        "text": text,
        "html": "".join(html_parts),
        "headers": {
            "Auto-Submitted": "auto-generated",
            "X-Auto-Response-Suppress": "All",
        },
    }


def _feedback_digest(value):
    from lagniappe import CONFIG

    return hmac.new(
        str(CONFIG.SECRET_KEY).encode("utf-8"),
        str(value).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def send_report_feedback(report: AIReport, kind: str, *, message: str | None = None, client: ResendAIEmailClient | None = None) -> dict[str, object] | None:
    """Send one idempotent acceptance/result email for an email-origin report."""
    from lagniappe import CONFIG

    if report.origin != "email" or not report.available:
        return None
    user = report.user
    if user is None:
        raise AIEmailProviderError("Email report user is unavailable.")
    config = CONFIG.AI_EMAIL_CONFIG
    if not config:
        raise AIEmailProviderError("AI email feedback is unavailable.")
    client = client or ResendAIEmailClient(
        config["resend"]["inboundApiKey"],
        config["resend"]["sendingApiKey"],
    )
    digest = _feedback_digest(f"{report.urlsafe_key}:{kind}")
    return client.send_email(
        _feedback_payload(
            config,
            user,
            kind,
            report=report,
            message=message,
        ),
        idempotency_key=f"ai-email/{kind}/{digest[:40]}",
    )


def _send_rejection(config, user, rejection, digest, client):
    return client.send_email(
        _feedback_payload(
            config,
            user,
            "rejection",
            message=rejection.public_message,
        ),
        idempotency_key=f"ai-email/rejection/{digest[:40]}",
    )


def _site_home_url(config: Mapping[str, object] | None = None) -> str:
    if config is None:
        from lagniappe import CONFIG

        domain = CONFIG.CUSTOM_DOMAIN
    else:
        domain = config.get("applicationDomain") or config.get("customDomain")
    return f"https://{domain}/"


def _send_direct_reply(
    config,
    user,
    *,
    subject: str,
    text: str,
    link_label: str | None = None,
    link_url: str | None = None,
    idempotency_key: str,
    client: ResendAIEmailClient,
):
    body_text = text
    if link_url and link_label:
        body_text = f"{body_text}\n\n{link_label}: {link_url}"
    body_text = f"{body_text}\n\n{REPLY_MARKER}"
    html_parts = [f"<p>{escape(paragraph)}</p>" for paragraph in body_text.split("\n\n")]
    if link_url and link_label:
        escaped_link = escape(link_url, quote=True)
        html_parts = [
            part.replace(
                escape(f"{link_label}: {link_url}"),
                f'{escape(link_label)}: <a href="{escaped_link}">{escaped_link}</a>',
            )
            for part in html_parts
        ]
    resend = config["resend"]
    return client.send_email(
        {
            "from": f"{resend['senderName']} <{resend['senderEmail']}>",
            "to": [user.email],
            "reply_to": receiving_address(config),
            "subject": subject,
            "text": body_text,
            "html": "".join(html_parts),
            "headers": {
                "Auto-Submitted": "auto-generated",
                "X-Auto-Response-Suppress": "All",
            },
        },
        idempotency_key=idempotency_key,
    )


def _create_email_note(message, user, attachments, digest, config, client):
    from lagniappe.core.definitions import FileConsumer, enforce_file_consumer
    from lagniappe.core.entities import Entities

    if len(attachments) > 1 or any(
        not item.content_type.casefold().startswith("image/") for item in attachments
    ):
        raise AIEmailRejection(
            "note_attachments_unsupported",
            "ai+note@ accepts at most one image attachment.",
        )
    parts = [part for part in (message.subject, message.text_body) if part]
    body = "\n\n".join(parts).strip()
    if not body and not attachments:
        raise AIEmailRejection(
            "body_required",
            "Send note text or an image attachment to save a Home note.",
        )

    photo_upload = None
    try:
        if attachments:
            photo_record = attachments[0].job_record()
            photo_upload, actual_size = client.download_received_attachment(
                message.provider_message_id,
                photo_record,
                max_file_bytes=AI_EMAIL_LIMITS["maxFileBytes"],
                max_total_bytes=AI_EMAIL_LIMITS["maxTotalFileBytes"],
            )
            enforce_file_consumer(
                photo_upload,
                FileConsumer.AI_EMAIL_ATTACHMENT,
                filename=photo_record["filename"],
                size=actual_size,
            )
        note = Entities.NOTE.save_idempotent(
            {
                "parent": user,
                "user": user,
                "body": body,
                "visibility": "private",
                "scope": "home",
                "photo": photo_upload,
            },
            offline_id=f"email-note-{digest[:40]}",
        )
        Entities.touch(user)
    finally:
        if photo_upload is not None:
            photo_upload.close()

    _send_direct_reply(
        config,
        user,
        subject="Note saved to Home",
        text="Your private note was saved to your Home notes.",
        link_label="Open Home",
        link_url=_site_home_url(),
        idempotency_key=f"ai-email/note/{digest[:40]}",
        client=client,
    )
    return note


def _trigger_email_automation(message, user, attachments, digest, config, client):
    from lagniappe.core import exceptions
    from lagniappe.core.definitions import FileConsumer, Fetch, enforce_file_consumer
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.automations import runner as automation_runner
    from lagniappe.core.tools.automations import targets as automation_targets
    from lagniappe.core.tools.database import utility as database_utility

    slug = str(message.tag or "").strip().casefold()
    automation = automation_targets.find_user_automation_by_slug(user, slug)
    if automation is None:
        raise AIEmailRejection(
            "automation_not_found",
            f"No automation matching email trigger '{slug}' was found in your account.",
        )

    unsupported_inputs = [
        name for name in automation.input_types if name in {"voice", "location"}
    ]
    if unsupported_inputs:
        raise AIEmailRejection(
            "automation_inputs_unsupported",
            f"Automation '{automation.name}' requires browser input ({', '.join(unsupported_inputs)}) and cannot be triggered by email.",
        )

    if len(attachments) > 1 or any(
        not item.content_type.casefold().startswith("image/") for item in attachments
    ):
        raise AIEmailRejection(
            "automation_attachments_unsupported",
            "Email automation triggers support at most one image attachment.",
        )
    if "image" in automation.input_types and not attachments:
        raise AIEmailRejection(
            "automation_image_required",
            f"Automation '{automation.name}' requires an image attachment.",
        )

    image_files = []
    if attachments:
        record = attachments[0].job_record()
        identity = hashlib.sha256(f"{digest}:{record['id']}".encode()).hexdigest()
        file_key = database_utility.create_named_key("file", f"email-{identity}")
        existing_file = Entities.fetch_one(file_key, request=Fetch.direct())
        if isinstance(existing_file, Entities.FILE):
            image_files.append(existing_file)
        else:
            upload, actual_size = client.download_received_attachment(
                message.provider_message_id,
                record,
                max_file_bytes=AI_EMAIL_LIMITS["maxFileBytes"],
                max_total_bytes=AI_EMAIL_LIMITS["maxTotalFileBytes"],
            )
            try:
                enforce_file_consumer(
                    upload,
                    FileConsumer.AI_EMAIL_ATTACHMENT,
                    filename=record["filename"],
                    size=actual_size,
                )
                file_entity = Entities.FILE.create(
                    upload=upload,
                    data={
                        "filename": record["filename"],
                        "mimetype": record["content_type"],
                    },
                    key=file_key,
                    report_user=user,
                )
            finally:
                upload.close()
            image_files.append(file_entity)

    quick_parts = [part for part in (message.subject, message.text_body) if part]
    quick_text = "\n\n".join(quick_parts).strip() or None
    report_key = database_utility.create_named_key(
        "report", f"email-auto-{digest}", automation
    )
    try:
        report, _started = automation_runner.start_automation_run(
            automation,
            user,
            trigger_source="email",
            quick_text=quick_text,
            input_files=image_files or None,
            report_key=report_key,
        )
    except (PermissionError, exceptions.ValidationError) as error:
        raise AIEmailRejection("automation_rejected", str(error)) from error

    _send_direct_reply(
        config,
        user,
        subject=f"Automation started: {automation.name}",
        text=f"Your email triggered the automation '{automation.name}'.",
        link_label="Open run",
        link_url=report_url(report),
        idempotency_key=f"ai-email/automation/{digest[:40]}",
        client=client,
    )
    return report


def _create_email_report(
    message, user, instructions, attachments, digest, config
):
    from lagniappe.core.definitions import DeferredJobSpec, DeferredJobType, Fetch
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import utility as database_utility
    from lagniappe.core.tools.deferred_jobs.service import DeferredJobs

    key = database_utility.create_named_key("report", f"email-{digest}", user)
    report = Entities.fetch_one(key, request=Fetch.direct())
    if not isinstance(report, Entities.REPORT):
        report = Entities.REPORT.create(
            {
                "parent": user,
                "user": user,
                "name": _compact_report_name(message, attachments),
                "instructions": instructions,
                "status": "pending",
                "pending": True,
                "origin": "email",
                "inbound_manifest": {
                    "subject": message.subject,
                    "body": message.text_body,
                        "alias": receiving_address(config),
                    "received_at": message.received_at,
                    "attachments": [item.display_record() for item in attachments],
                },
            },
            key=key,
        )
        Entities.save(report)

    DeferredJobs.start(
        DeferredJobSpec(
            job_type=DeferredJobType.EMAIL_INGEST,
            actor=user,
            inputs={"report": report},
            parameters={
                "provider_message_id": message.provider_message_id,
                "attachments": [item.job_record() for item in attachments],
                "event_digest": digest,
            },
            notification_body="Preparing AI report from email...",
            notification_target=report,
            client={},
            idempotency_key=f"ai-email/ingest/{digest}",
        )
    )
    return report


def _claim_digest(digest_secret: str, scope: str, identifier: str) -> str:
    return hmac.new(
        str(digest_secret).encode("utf-8"),
        f"{scope}:{identifier}".encode(),
        hashlib.sha256,
    ).hexdigest()


def _rfc_message_id(
    raw_message: Mapping[str, object], headers: Mapping[str, object]
) -> str | None:
    raw = raw_message.get("message_id")
    candidate = raw.strip() if isinstance(raw, str) else ""
    if not candidate:
        candidate = _header(headers, "message-id").strip()
    candidate = candidate.strip("<> \t\r\n")
    if (
        not candidate
        or len(candidate) > 512
        or any(ord(character) <= 32 or ord(character) == 127 for character in candidate)
    ):
        return None
    return candidate


def _has_expected_attachments(
    event_data: Mapping[str, object], raw_message: Mapping[str, object]
) -> bool:
    for container in (event_data, raw_message):
        attachments = container.get("attachments")
        if isinstance(attachments, list) and bool(attachments):
            return True
    return False


def process_resend_email(event: ReceivedEvent, event_id: str, config: AIEmailConfig, digest_secret: str, *, client: ResendAIEmailClient | None = None) -> AIEmailSubmissionResult:
    """Retrieve, authorize, and durably hand one signed event to report ingestion."""
    from lagniappe.core.definitions import Fetch
    from lagniappe.core.entities import Entities
    from lagniappe.core.tools.database import get as database_get
    from lagniappe.core.tools.database import ai_email as email_database

    if event.get("type") != "email.received":
        return AIEmailSubmissionResult("ignored")
    event_digest = _claim_digest(digest_secret, "resend", event_id)
    lease_token = uuid.uuid4().hex
    now = datetime.now(UTC)
    claimed_digests: list[str] = []

    def _release_claimed() -> None:
        release_time = datetime.now(UTC)
        for claimed_digest in reversed(claimed_digests):
            email_database.release_ai_email_event(
                claimed_digest, lease_token, release_time
            )
        claimed_digests.clear()

    def _finish_claimed(state: str) -> None:
        finish_time = datetime.now(UTC)
        for claimed_digest in reversed(claimed_digests):
            email_database.finish_ai_email_event(
                claimed_digest, lease_token, state, finish_time
            )
        claimed_digests.clear()

    def _acquire_claim(digest: str) -> AIEmailSubmissionResult | None:
        claim = email_database.claim_ai_email_event(digest, lease_token, now)
        if claim.get("claimed"):
            claimed_digests.append(digest)
            return None
        reason = claim.get("reason")
        if reason == "terminal":
            _finish_claimed("ignored")
        else:
            _release_claimed()
        return AIEmailSubmissionResult("duplicate", code=reason)

    duplicate = _acquire_claim(event_digest)
    if duplicate is not None:
        return duplicate

    client = client or ResendAIEmailClient(
        config["resend"]["inboundApiKey"],
        config["resend"]["sendingApiKey"],
    )
    terminal_state = None
    try:
        event_data = event.get("data") or {}
        email_id = _provider_id(event_data.get("email_id"), "received-email")
        email_digest = _claim_digest(digest_secret, "resend-email", email_id)
        duplicate = _acquire_claim(email_digest)
        if duplicate is not None:
            return duplicate

        raw_message = client.retrieve_received_email(email_id)
        if str(raw_message.get("id") or "") != email_id:
            raise AIEmailProviderError("Resend returned a different received email.")
        attachment_rows = client.list_received_attachments(email_id)
        if _has_expected_attachments(event_data, raw_message) and not attachment_rows:
            raise AIEmailProviderError("Resend attachment metadata is not ready yet.")
        message = normalize_resend_message(raw_message, attachment_rows, config)

        raw_user = database_get.user(message.sender)
        user = (
            Entities.fetch_one(raw_user, request=Fetch.direct()) if raw_user else None
        )
        if (
            not isinstance(user, Entities.USER)
            or user.is_public
            or not user.active
            or _stored_email(user) != message.sender
        ):
            terminal_state = "ignored"
            return AIEmailSubmissionResult("ignored", code="sender_unknown")

        rfc_message_id = _rfc_message_id(raw_message, message.headers)
        if rfc_message_id:
            rfc_digest = _claim_digest(
                digest_secret,
                "rfc-message",
                f"{message.sender}:{message.tag or ''}:{rfc_message_id}",
            )
            duplicate = _acquire_claim(rfc_digest)
            if duplicate is not None:
                return duplicate

        try:
            instructions, attachments = _preflight_submission(
                message, user, config
            )
            if message.tag == "note":
                _create_email_note(
                    message, user, attachments, email_digest, config, client
                )
                terminal_state = "accepted"
                return AIEmailSubmissionResult("accepted", code="note_created")
            if message.tag:
                report = _trigger_email_automation(
                    message, user, attachments, email_digest, config, client
                )
                terminal_state = "accepted"
                return AIEmailSubmissionResult(
                    "accepted", code="automation_started", report=report
                )
        except AIEmailRejection as rejection:
            if rejection.silent:
                terminal_state = "ignored"
                return AIEmailSubmissionResult("ignored", code=rejection.code)
            _send_rejection(config, user, rejection, email_digest, client)
            terminal_state = "rejected"
            return AIEmailSubmissionResult("rejected", code=rejection.code)

        report = _create_email_report(
            message,
            user,
            instructions,
            attachments,
            email_digest,
            config,
        )
        terminal_state = "accepted"
        return AIEmailSubmissionResult("accepted", report=report)
    except AIEmailRejection as rejection:
        terminal_state = "ignored" if rejection.silent else "rejected"
        return AIEmailSubmissionResult(terminal_state, code=rejection.code)
    except Exception:
        _release_claimed()
        raise
    finally:
        if terminal_state:
            _finish_claimed(terminal_state)


__all__ = [
    "AIEmailProviderError",
    "AIEmailRejection",
    "AIEmailSubmissionResult",
    "AIEmailWebhookError",
    "InboundAttachment",
    "InboundMessage",
    "REPLY_MARKER",
    "ResendAIEmailClient",
    "normalize_message_body",
    "normalize_resend_message",
    "parse_mailbox",
    "parse_resend_event",
    "process_resend_email",
    "receiving_address",
    "report_url",
    "send_report_feedback",
    "verify_svix_signature",
]
