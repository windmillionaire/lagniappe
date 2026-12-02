"""Localhost one-shot browser secret vault for zero-terminal AI-assisted installs.

This module uses only the Python standard library for its HTTP server and binds
strictly to ``127.0.0.1`` on an ephemeral port with a 256-bit single-use URL
token, per-session CSRF token, strict Host/Origin validation, ``no-store``
headers, and immediate shutdown after one validated submission. Submitted secret
values live strictly in RAM during validation and persistence and are never
printed to stdout/stderr or written to workspace files.
"""

from __future__ import annotations

import hmac
import html
import json
import secrets
import threading
import webbrowser
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs

MAX_FORM_BODY_BYTES = 64 * 1024
DEFAULT_VAULT_TIMEOUT_SECONDS = 15 * 60


class VaultError(RuntimeError):
    """Secret-free error raised when the localhost secret vault fails or expires."""


@dataclass(frozen=True)
class VaultLink:
    """Clickable external provider console link displayed inside a vault section."""

    label: str
    url: str


@dataclass(frozen=True)
class VaultCopyItem:
    """A labeled read-only value rendered with a one-click copy button."""

    label: str
    value: str


@dataclass(frozen=True)
class VaultField:
    """One browser form input in the localhost secret vault."""

    name: str
    label: str
    secret: bool = True
    required: bool = True
    placeholder: str = ""
    help_text: str = ""
    autocomplete: str = "off"
    multiline: bool = False
    default: str = ""
    accept_file: str = ""
    file_label: str = ""


@dataclass(frozen=True)
class VaultSection:
    """Grouped credentials for one provider (e.g., OAuth, Email, Redis, Sentry)."""

    section_id: str
    title: str
    description: str
    fields: tuple[VaultField, ...]
    links: tuple[VaultLink, ...] = ()
    copy_items: tuple[VaultCopyItem, ...] = ()
    steps: tuple[str, ...] = ()


@dataclass(frozen=True)
class VaultSubmitResult:
    """Outcome of validating and applying a vault form submission in RAM."""

    ok: bool
    summary: tuple[str, ...] = ()
    error: str = ""
    field_errors: Mapping[str, str] = field(default_factory=dict)


_BASE_SECURITY_HEADERS: tuple[tuple[str, str], ...] = (
    ("Cache-Control", "no-store, max-age=0"),
    ("Pragma", "no-cache"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "same-origin"),
)


def _security_headers(script_nonce: str = "") -> tuple[tuple[str, str], ...]:
    script_directive = f"script-src 'nonce-{script_nonce}'; " if script_nonce else ""
    csp = (
        f"default-src 'none'; style-src 'unsafe-inline'; {script_directive}"
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    return (*_BASE_SECURITY_HEADERS, ("Content-Security-Policy", csp))


def _vault_mode(sections: Sequence[VaultSection]) -> str:
    if sections and all(
        section.section_id.startswith("cloudflare_") for section in sections
    ):
        return "cloudflare_transient"
    if sections and all(section.section_id == "redis_tls" for section in sections):
        return "redis_tls_cert"
    return "secret_manager"


def _render_vault_page(
    *,
    title: str,
    subtitle: str,
    sections: Sequence[VaultSection],
    action_path: str,
    csrf_token: str,
    script_nonce: str = "",
    error: str = "",
    field_errors: Mapping[str, str] | None = None,
    preserved_non_secret: Mapping[str, str] | None = None,
) -> str:
    field_errors = field_errors or {}
    preserved_non_secret = preserved_non_secret or {}
    error_banner = (
        f'<div class="alert error" role="alert">{html.escape(error)}</div>'
        if error
        else ""
    )

    section_blocks: list[str] = []
    copy_index = 0
    for section in sections:
        links_html = ""
        if section.links:
            rendered_links = " ".join(
                f'<a class="link-pill" href="{html.escape(link.url, quote=True)}" '
                f'target="_blank" rel="noopener noreferrer">'
                f"{html.escape(link.label)} ↗</a>"
                for link in section.links
            )
            links_html = f'<div class="links">{rendered_links}</div>'

        copy_html = ""
        if section.copy_items:
            copy_rows: list[str] = []
            for item in section.copy_items:
                copy_index += 1
                code_id = f"copy-val-{copy_index}"
                copy_rows.append(
                    '<div class="copy-item">'
                    f'<div class="copy-label">{html.escape(item.label)}</div>'
                    '<div class="copy-row">'
                    f'<code id="{code_id}" class="copy-code">{html.escape(item.value)}</code>'
                    f'<button type="button" class="copy-btn" data-copy-target="{code_id}">Copy</button>'
                    "</div>"
                    "</div>"
                )
            copy_html = f'<div class="copy-list">{"".join(copy_rows)}</div>'

        steps_html = ""
        if section.steps:
            step_items = "".join(f"<li>{html.escape(step)}</li>" for step in section.steps)
            steps_html = f'<ol class="steps">{step_items}</ol>'

        fields_html: list[str] = []
        for item in section.fields:
            field_id = f"field-{html.escape(item.name, quote=True)}"
            # Never re-populate secret values back into rendered HTML on retry.
            value = (
                ""
                if item.secret
                else preserved_non_secret.get(item.name, item.default)
            )
            req_attr = " required" if item.required else ""
            req_badge = (
                '<span class="req">Required</span>'
                if item.required
                else '<span class="opt">Optional</span>'
            )
            file_picker_html = ""
            if item.multiline and item.accept_file:
                picker_label = item.file_label or "Load from file"
                status_id = f"{field_id}-file-status"
                file_picker_html = (
                    '<div class="file-row">'
                    '<label class="file-btn">'
                    f"{html.escape(picker_label)}"
                    f'<input type="file" accept="{html.escape(item.accept_file, quote=True)}" '
                    f'data-file-target="{field_id}" data-file-status="{status_id}">'
                    "</label>"
                    f'<span id="{status_id}" class="file-status" aria-live="polite"></span>'
                    "</div>"
                )
            if item.multiline:
                control = (
                    f"{file_picker_html}"
                    f'<textarea id="{field_id}" name="{html.escape(item.name, quote=True)}" '
                    f'rows="4" placeholder="{html.escape(item.placeholder, quote=True)}"'
                    f"{req_attr}>{html.escape(value)}</textarea>"
                )
            else:
                input_type = "password" if item.secret else "text"
                control = (
                    f'<input id="{field_id}" type="{input_type}" '
                    f'name="{html.escape(item.name, quote=True)}" '
                    f'value="{html.escape(value, quote=True)}" '
                    f'placeholder="{html.escape(item.placeholder, quote=True)}" '
                    f'autocomplete="{html.escape(item.autocomplete, quote=True)}"'
                    f"{req_attr}>"
                )
            help_block = (
                f'<p class="help">{html.escape(item.help_text)}</p>'
                if item.help_text
                else ""
            )
            err_msg = field_errors.get(item.name)
            err_block = (
                f'<p class="field-error">{html.escape(err_msg)}</p>'
                if err_msg
                else ""
            )
            fields_html.append(
                f'<div class="field">'
                f'<label class="field-label" for="{field_id}">{html.escape(item.label)} {req_badge}</label>'
                f"{control}{help_block}{err_block}"
                f"</div>"
            )

        section_blocks.append(
            f'<section class="card">'
            f"<h2>{html.escape(section.title)}</h2>"
            f'<p class="desc">{html.escape(section.description)}</p>'
            f"{links_html}"
            f"{copy_html}"
            f"{steps_html}"
            f"{''.join(fields_html)}"
            f"</section>"
        )

    script_block = ""
    if script_nonce:
        script_block = f"""
<script nonce="{html.escape(script_nonce, quote=True)}">
(function () {{
  function fallbackCopy(el) {{
    var range = document.createRange();
    range.selectNodeContents(el);
    var sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
    try {{ document.execCommand('copy'); }} catch (e) {{}}
    sel.removeAllRanges();
  }}
  document.addEventListener('click', function (ev) {{
    var btn = ev.target.closest('[data-copy-target]');
    if (!btn) return;
    var el = document.getElementById(btn.getAttribute('data-copy-target'));
    if (!el) return;
    var text = el.textContent || '';
    var done = function () {{
      btn.textContent = 'Copied!';
      btn.classList.add('copied');
      setTimeout(function () {{
        btn.textContent = 'Copy';
        btn.classList.remove('copied');
      }}, 1600);
    }};
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(text).then(done, function () {{
        fallbackCopy(el);
        done();
      }});
    }} else {{
      fallbackCopy(el);
      done();
    }}
  }});
  document.addEventListener('change', function (ev) {{
    var input = ev.target.closest('input[type="file"][data-file-target]');
    if (!input || !input.files || !input.files[0]) return;
    var file = input.files[0];
    var target = document.getElementById(input.getAttribute('data-file-target'));
    var status = document.getElementById(input.getAttribute('data-file-status'));
    if (!target) return;
    file.text().then(function (contents) {{
      target.value = contents.trim();
      if (status) status.textContent = 'Loaded ' + file.name;
      input.value = '';
    }}, function () {{
      if (status) status.textContent = 'Could not read file; paste its contents instead.';
      input.value = '';
    }});
  }});
}})();
</script>"""

    vault_mode = _vault_mode(sections)
    if vault_mode == "cloudflare_transient":
        notice_html = (
            "<strong>Local-only one-shot vault:</strong> This Cloudflare API token is used "
            "once in memory to update your DNS records and is immediately discarded — it is "
            "never sent to your AI chat, saved to Google Cloud Secret Manager, printed to "
            "logs, or written to local disk."
        )
        submit_label = "Update Cloudflare DNS"
    elif vault_mode == "redis_tls_cert":
        notice_html = (
            "<strong>Local-only one-shot vault:</strong> This public Redis Cloud server "
            "CA certificate is validated over a live TLS connection and saved locally to "
            "<code>config/files/redis_ca.pem</code> (included in App Engine deploys) — "
            "never sent to your AI chat or printed to logs."
        )
        submit_label = "Verify &amp; Save TLS Certificate"
    else:
        notice_html = (
            "<strong>Local-only one-shot vault:</strong> These credentials are uploaded "
            "directly from this browser page to Google Cloud Secret Manager / Identity "
            "Platform — they are never sent to your AI chat, printed to logs, or saved to "
            "local disk. If you want your own copy (for example in a password manager), "
            "save them before submitting; otherwise you can retrieve runtime secrets later "
            "from Google Cloud Secret Manager (via the Cloud Console or "
            "<code>gcloud secrets versions access</code>)."
        )
        submit_label = "Test &amp; Save Credentials"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{html.escape(title)}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #f8fafc; color: #0f172a; margin: 0; padding: 2rem 1rem 4rem; }}
  main {{ max-width: 720px; margin: 0 auto; }}
  h1 {{ font-size: 1.5rem; margin: 0 0 0.5rem; }}
  .subtitle {{ color: #475569; margin: 0 0 1.5rem; line-height: 1.5; }}
  .notice {{ background: #eff6ff; border: 1px solid #bfdbfe; color: #1e3a8a; border-radius: 10px; padding: 0.9rem 1rem; margin-bottom: 1.25rem; font-size: 0.92rem; line-height: 1.45; }}
  .alert.error {{ background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; border-radius: 10px; padding: 0.9rem 1rem; margin-bottom: 1.25rem; font-weight: 500; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 1.25rem 1.4rem; margin-bottom: 1rem; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); }}
  .card h2 {{ font-size: 1.1rem; margin: 0 0 0.35rem; }}
  .desc {{ color: #475569; font-size: 0.92rem; margin: 0 0 0.9rem; line-height: 1.5; }}
  .links {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 1rem; }}
  .link-pill {{ display: inline-block; font-size: 0.85rem; font-weight: 500; text-decoration: none; color: #1d4ed8; background: #eff6ff; border: 1px solid #bfdbfe; padding: 0.4rem 0.75rem; border-radius: 999px; }}
  .link-pill:hover {{ background: #dbeafe; }}
  .copy-list {{ display: flex; flex-direction: column; gap: 0.6rem; margin-bottom: 1rem; }}
  .copy-item {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 0.55rem 0.75rem; }}
  .copy-label {{ font-size: 0.78rem; font-weight: 600; color: #475569; margin-bottom: 0.25rem; }}
  .copy-row {{ display: flex; align-items: center; gap: 0.6rem; justify-content: space-between; }}
  .copy-code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.85rem; color: #0f172a; word-break: break-all; user-select: all; }}
  .copy-btn {{ flex-shrink: 0; font: inherit; font-size: 0.8rem; font-weight: 600; padding: 0.3rem 0.65rem; border: 1px solid #cbd5e1; border-radius: 6px; background: #fff; color: #0f172a; cursor: pointer; }}
  .copy-btn:hover {{ background: #f1f5f9; border-color: #94a3b8; }}
  .copy-btn.copied {{ background: #dcfce7; border-color: #86efac; color: #166534; }}
  .steps {{ margin: 0 0 1.1rem; padding: 0.85rem 1rem 0.85rem 2.1rem; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; font-size: 0.88rem; color: #334155; line-height: 1.55; }}
  .steps li {{ margin-bottom: 0.45rem; }}
  .steps li:last-child {{ margin-bottom: 0; }}
  .field {{ margin-bottom: 1rem; }}
  .field:last-child {{ margin-bottom: 0; }}
  .field-label {{ display: flex; align-items: center; justify-content: space-between; font-size: 0.9rem; font-weight: 600; margin-bottom: 0.35rem; }}
  .file-row {{ display: flex; align-items: center; flex-wrap: wrap; gap: 0.6rem; margin-bottom: 0.45rem; }}
  .file-btn {{ display: inline-flex; align-items: center; font-size: 0.83rem; font-weight: 600; color: #0f766e; background: #f0fdfa; border: 1px solid #99f6e4; border-radius: 6px; padding: 0.35rem 0.7rem; cursor: pointer; }}
  .file-btn:hover {{ background: #ccfbf1; }}
  .file-btn input[type="file"] {{ display: none; }}
  .file-status {{ font-size: 0.82rem; color: #166534; font-weight: 500; }}
  .req {{ font-size: 0.75rem; font-weight: 500; color: #9a3412; background: #ffedd5; padding: 0.1rem 0.45rem; border-radius: 999px; }}
  .opt {{ font-size: 0.75rem; font-weight: 500; color: #475569; background: #f1f5f9; padding: 0.1rem 0.45rem; border-radius: 999px; }}
  input[type="text"], input[type="password"], textarea {{ width: 100%; box-sizing: border-box; font: inherit; font-size: 0.94rem; padding: 0.6rem 0.75rem; border: 1px solid #cbd5e1; border-radius: 8px; background: #fff; }}
  input[type="text"]:focus, input[type="password"]:focus, textarea:focus {{ outline: 2px solid #2563eb; border-color: #2563eb; }}
  .help {{ margin: 0.35rem 0 0; font-size: 0.82rem; color: #64748b; line-height: 1.4; }}
  .field-error {{ margin: 0.35rem 0 0; font-size: 0.84rem; color: #b91c1c; font-weight: 500; }}
  button[type="submit"] {{ width: 100%; font: inherit; font-weight: 600; font-size: 1rem; padding: 0.8rem 1rem; border: none; border-radius: 10px; background: #0f766e; color: #fff; cursor: pointer; }}
  button[type="submit"]:hover {{ background: #115e59; }}
</style>
</head>
<body>
<main>
  <h1>{html.escape(title)}</h1>
  <p class="subtitle">{html.escape(subtitle)}</p>
  <div class="notice">
    {notice_html}
  </div>
  {error_banner}
  <form method="post" action="{html.escape(action_path, quote=True)}">
    <input type="hidden" name="_csrf" value="{html.escape(csrf_token, quote=True)}">
    {''.join(section_blocks)}
    <button type="submit">{submit_label}</button>
  </form>
</main>{script_block}
</body>
</html>"""


def _render_complete_page(
    title: str,
    summary: Sequence[str],
    *,
    vault_mode: str = "secret_manager",
) -> str:
    items = "".join(f"<li>{html.escape(line)}</li>" for line in summary)
    if vault_mode == "cloudflare_transient":
        heading = "Cloudflare DNS updated"
        body_html = (
            "Your Cloudflare DNS records were updated and the one-shot token was "
            "discarded from memory (not saved anywhere). This local vault server has "
            "shut down; you can close this tab and return to your AI assistant."
        )
    elif vault_mode == "redis_tls_cert":
        heading = "Redis TLS certificate verified and saved"
        body_html = (
            "Your Redis Cloud server CA certificate was verified over a live TLS "
            "connection and saved to <code>config/files/redis_ca.pem</code>. This "
            "local vault server has shut down; you can close this tab and return to "
            "your AI assistant."
        )
    else:
        heading = "Credentials verified and saved"
        body_html = (
            "Your secrets were validated and uploaded directly to Google Cloud (not "
            "saved to local disk). This local vault server has shut down; you can "
            "close this tab and return to your AI assistant. You can retrieve runtime "
            "secrets later from Google Cloud Secret Manager in the Cloud Console or "
            "with <code>gcloud</code>."
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>{html.escape(title)} — Done</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #f8fafc; color: #0f172a; margin: 0; padding: 3rem 1rem; }}
  main {{ max-width: 560px; margin: 0 auto; background: #fff; border: 1px solid #bbf7d0; border-radius: 12px; padding: 1.75rem; }}
  h1 {{ font-size: 1.35rem; color: #166534; margin: 0 0 0.75rem; }}
  p {{ color: #475569; line-height: 1.5; }}
  ul {{ padding-left: 1.25rem; line-height: 1.6; }}
</style>
</head>
<body>
<main>
  <h1>{heading}</h1>
  <p>{body_html}</p>
  <ul>{items}</ul>
</main>
</body>
</html>"""


class OneShotSecretVault:
    """Ephemeral ``127.0.0.1`` HTTP server for collecting and validating secrets once."""

    def __init__(
        self,
        sections: Sequence[VaultSection],
        on_submit: Callable[[dict[str, str]], VaultSubmitResult],
        *,
        title: str = "Lagniappe Setup — Secure Credential Vault",
        subtitle: str = "Enter your provider credentials below to validate and save them directly to Google Cloud.",
    ) -> None:
        if not sections:
            raise ValueError("OneShotSecretVault requires at least one VaultSection.")
        self.sections = tuple(sections)
        self.on_submit = on_submit
        self.title = title
        self.subtitle = subtitle
        self.token = secrets.token_urlsafe(32)
        self.csrf_token = secrets.token_urlsafe(32)
        self._lock = threading.Lock()
        self._completed = threading.Event()
        self._consumed = False
        self._result: VaultSubmitResult | None = None
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = 0

    @property
    def port(self) -> int:
        return self._port

    @property
    def path(self) -> str:
        return f"/vault/{self.token}"

    @property
    def url(self) -> str:
        if not self._port:
            raise VaultError("Secret vault server has not been started.")
        return f"http://127.0.0.1:{self._port}{self.path}"

    def start(self) -> str:
        """Bind to 127.0.0.1 on an ephemeral port and start serving in a background thread."""
        vault = self
        known_fields = {
            item.name: item
            for section in self.sections
            for item in section.fields
        }

        class _VaultHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                # Never emit request paths (contains single-use token) or headers.
                return

            def _send_html(
                self, status: HTTPStatus, body: str, *, script_nonce: str = ""
            ) -> None:
                encoded = body.encode("utf-8")
                self.send_response(int(status))
                for header_name, header_value in _security_headers(script_nonce):
                    self.send_header(header_name, header_value)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(encoded)

            def _send_plain(self, status: HTTPStatus, message: str) -> None:
                encoded = message.encode("utf-8")
                self.send_response(int(status))
                for header_name, header_value in _security_headers():
                    self.send_header(header_name, header_value)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(encoded)

            def _expected_host(self) -> str:
                return f"127.0.0.1:{vault.port}"

            def _validate_host_and_path(self) -> bool:
                host = str(self.headers.get("Host") or "").strip()
                if not hmac.compare_digest(host, self._expected_host()):
                    self._send_plain(HTTPStatus.FORBIDDEN, "Invalid Host header.")
                    return False
                if not hmac.compare_digest(self.path, vault.path):
                    self._send_plain(HTTPStatus.NOT_FOUND, "Not found.")
                    return False
                return True

            def _validate_origin(self) -> bool:
                expected_origin = f"http://{self._expected_host()}"
                origin = self.headers.get("Origin")
                if origin is not None and origin.strip().casefold() != "null":
                    return hmac.compare_digest(origin.strip(), expected_origin)
                referer = self.headers.get("Referer")
                if referer is not None:
                    expected_prefix = f"{expected_origin}{vault.path}"
                    return hmac.compare_digest(referer.strip(), expected_prefix)
                return False

            def do_GET(self) -> None:
                if not self._validate_host_and_path():
                    return
                with vault._lock:
                    consumed = vault._consumed
                if consumed:
                    self._send_plain(
                        HTTPStatus.GONE,
                        "This one-shot vault session has already completed.",
                    )
                    return
                script_nonce = secrets.token_urlsafe(16)
                page = _render_vault_page(
                    title=vault.title,
                    subtitle=vault.subtitle,
                    sections=vault.sections,
                    action_path=vault.path,
                    csrf_token=vault.csrf_token,
                    script_nonce=script_nonce,
                )
                self._send_html(HTTPStatus.OK, page, script_nonce=script_nonce)

            def do_POST(self) -> None:
                if not self._validate_host_and_path():
                    return
                if not self._validate_origin():
                    self._send_plain(
                        HTTPStatus.FORBIDDEN, "Invalid request Origin or Referer."
                    )
                    return
                content_type = str(self.headers.get("Content-Type") or "").split(";", 1)[0].strip().casefold()
                if content_type != "application/x-www-form-urlencoded":
                    self._send_plain(
                        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                        "Unsupported Content-Type.",
                    )
                    return
                try:
                    content_length = int(self.headers.get("Content-Length") or "0")
                except ValueError:
                    self._send_plain(HTTPStatus.BAD_REQUEST, "Invalid Content-Length.")
                    return
                if content_length <= 0 or content_length > MAX_FORM_BODY_BYTES:
                    self._send_plain(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        "Form submission is empty or exceeds the size limit.",
                    )
                    return
                raw_body = self.rfile.read(content_length)
                parsed = parse_qs(
                    raw_body.decode("utf-8", errors="replace"),
                    keep_blank_values=True,
                )
                submitted_csrf = (parsed.get("_csrf") or [""])[0]
                if not hmac.compare_digest(submitted_csrf, vault.csrf_token):
                    self._send_plain(HTTPStatus.FORBIDDEN, "Invalid CSRF token.")
                    return

                values: dict[str, str] = {}
                preserved_non_secret: dict[str, str] = {}
                missing_errors: dict[str, str] = {}
                for field_name, spec in known_fields.items():
                    raw_val = (parsed.get(field_name) or [""])[0].strip()
                    values[field_name] = raw_val
                    if not spec.secret:
                        preserved_non_secret[field_name] = raw_val
                    if spec.required and not raw_val:
                        missing_errors[field_name] = f"{spec.label} is required."

                with vault._lock:
                    if vault._consumed:
                        self._send_plain(
                            HTTPStatus.GONE,
                            "This one-shot vault session has already completed.",
                        )
                        return

                if missing_errors:
                    script_nonce = secrets.token_urlsafe(16)
                    page = _render_vault_page(
                        title=vault.title,
                        subtitle=vault.subtitle,
                        sections=vault.sections,
                        action_path=vault.path,
                        csrf_token=vault.csrf_token,
                        script_nonce=script_nonce,
                        error="Please fill in all required fields and try again.",
                        field_errors=missing_errors,
                        preserved_non_secret=preserved_non_secret,
                    )
                    self._send_html(
                        HTTPStatus.BAD_REQUEST, page, script_nonce=script_nonce
                    )
                    return

                try:
                    outcome = vault.on_submit(values)
                except Exception as error:
                    outcome = VaultSubmitResult(
                        ok=False,
                        error=(
                            "Credential validation failed "
                            f"({type(error).__name__}). Check your entries and try again."
                        ),
                    )
                finally:
                    values.clear()

                if not outcome.ok:
                    script_nonce = secrets.token_urlsafe(16)
                    page = _render_vault_page(
                        title=vault.title,
                        subtitle=vault.subtitle,
                        sections=vault.sections,
                        action_path=vault.path,
                        csrf_token=vault.csrf_token,
                        script_nonce=script_nonce,
                        error=outcome.error or "Validation failed. Please check your entries.",
                        field_errors=outcome.field_errors,
                        preserved_non_secret=preserved_non_secret,
                    )
                    self._send_html(
                        HTTPStatus.BAD_REQUEST, page, script_nonce=script_nonce
                    )
                    return

                with vault._lock:
                    vault._consumed = True
                    vault._result = outcome

                self._send_html(
                    HTTPStatus.OK,
                    _render_complete_page(
                        vault.title,
                        outcome.summary,
                        vault_mode=_vault_mode(vault.sections),
                    ),
                )
                vault._completed.set()
                threading.Thread(target=vault.stop, daemon=True).start()

        server = ThreadingHTTPServer(("127.0.0.1", 0), _VaultHandler)
        server.daemon_threads = True
        self._server = server
        self._port = int(server.server_address[1])
        thread = threading.Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            daemon=True,
        )
        self._thread = thread
        thread.start()
        return self.url

    def wait(self, timeout: float = DEFAULT_VAULT_TIMEOUT_SECONDS) -> VaultSubmitResult:
        """Wait for one validated submission, then guarantee the server is closed."""
        try:
            finished = self._completed.wait(timeout=timeout)
            if not finished or self._result is None:
                raise VaultError(
                    "Timed out waiting for credentials in the local browser vault."
                )
            return self._result
        finally:
            self.stop()

    def stop(self) -> None:
        """Shut down and close the localhost socket cleanly."""
        server = self._server
        self._server = None
        if server is not None:
            server.shutdown()
            server.server_close()
        thread = self._thread
        self._thread = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)


def build_install_vault_sections(
    settings: Mapping[str, Any],
    *,
    include_oauth: bool = False,
    include_auth_email: bool = False,
    include_redis: bool = False,
    include_sentry: bool = False,
    auth_email_provider: str = "gmail",
) -> tuple[VaultSection, ...]:
    """Build declarative browser vault sections with clickable provider console links."""
    project_id = str(settings.get("GOOGLE_CLOUD_PROJECT") or "").strip()
    app_name = str(settings.get("APP_NAME") or "Lagniappe").strip()
    resource_region = str(settings.get("RESOURCE_REGION") or "us-central1").strip()
    app_origin = (
        f"https://{settings['CUSTOM_DOMAIN']}"
        if settings.get("CUSTOM_DOMAIN")
        else str(settings.get("APP_URL") or "").strip()
    )
    redirect_uri = str(settings.get("GOOGLE_LOGIN_URI") or "").strip()
    sections: list[VaultSection] = []

    if include_oauth:
        clients_url = (
            f"https://console.cloud.google.com/auth/clients?project={project_id}"
            if project_id
            else "https://console.cloud.google.com/auth/clients"
        )
        oauth_copy_items: list[VaultCopyItem] = []
        if app_origin:
            oauth_copy_items.append(
                VaultCopyItem("Authorized JavaScript origin", app_origin)
            )
        if redirect_uri:
            oauth_copy_items.append(
                VaultCopyItem("Authorized redirect URI", redirect_uri)
            )
        sections.append(
            VaultSection(
                section_id="google_oauth",
                title="Google Sign-In OAuth Web Client",
                description=(
                    "Create a Google OAuth Web client for your project so you can sign in "
                    "with Google, then load or paste its downloaded JSON below."
                ),
                links=(VaultLink("Open Google Auth Platform Clients", clients_url),),
                copy_items=tuple(oauth_copy_items),
                steps=(
                    'Click "Open Google Auth Platform Clients" above. If Google shows '
                    '"Google Auth Platform not configured yet", click "Get started" to '
                    f'complete the short one-time wizard: enter "{app_name}" as the App name, '
                    'pick your support email, choose "External" for Audience, enter your '
                    'contact email, and click "Create".',
                    'Click "Create client" (or "Create OAuth client"), choose Application '
                    'type "Web application", and paste the Authorized JavaScript origin and '
                    "Authorized redirect URI above into their matching sections, then click "
                    '"Create".',
                    'In the "OAuth client created" popup, click "Download JSON" right away '
                    "(Google only lets you download the client secret once before closing "
                    "that dialog). If you invite other people to sign in with Google later, "
                    'you can click "Publish app" under Audience (no Google review is needed '
                    "for basic sign-in).",
                    'Click "Choose downloaded .json file" below — or open the downloaded '
                    "JSON file in a text editor and copy-paste its entire contents into the box.",
                ),
                fields=(
                    VaultField(
                        name="oauth_credentials_json",
                        label="OAuth Web Client JSON",
                        secret=True,
                        required=True,
                        multiline=True,
                        accept_file=".json,application/json",
                        file_label="Choose downloaded .json file",
                        placeholder='{"web": {"client_id": "...", "client_secret": "..."}}',
                        help_text=(
                            "Load the downloaded .json file above or paste its full contents. "
                            "The Client Secret is sent directly to Identity Platform and never stored in Lagniappe files."
                        ),
                    ),
                ),
            )
        )

    if include_auth_email:
        provider = str(auth_email_provider or "gmail").strip().casefold()
        email_steps: tuple[str, ...] = ()
        if provider == "resend":
            email_links = (
                VaultLink("Open Resend API Keys", "https://resend.com/api-keys"),
                VaultLink("Open Resend Domains", "https://resend.com/domains"),
            )
            secret_label = "Resend SMTP API Key"
            secret_placeholder = "re_..."
            secret_help = "Used for authenticated Resend SMTP delivery (smtp.resend.com:465)."
            email_steps = (
                "Verify your sending domain under Resend Domains if you haven't already.",
                'Open Resend API Keys, click "Create API Key", choose "Sending access" '
                '(not "Full access" — Sending access is all you need for sign-in and '
                'invite emails; scope it to your verified sending domain), and paste '
                "the re_... key below.",
            )
        elif provider == "custom_smtp":
            email_links = ()
            secret_label = "SMTP Password"
            secret_placeholder = "SMTP password"
            secret_help = "Stored directly in GCP Secret Manager under AUTH_EMAIL_CONFIG.password."
        else:
            email_links = (
                VaultLink(
                    "Create Gmail App Password",
                    "https://accounts.google.com/AccountChooser?continue=https%3A%2F%2Fmyaccount.google.com%2Fapppasswords",
                ),
            )
            secret_label = "Gmail 16-character App Password"
            secret_placeholder = "xxxx xxxx xxxx xxxx"
            secret_help = "Spaces are stripped automatically. Tested live via SMTP before saving."
            email_steps = (
                'Click "Create Gmail App Password" above and sign in to the Gmail account that will send confirmation and invite emails (2-Step Verification must be enabled on that account).',
                'Enter an app name like "Lagniappe", click "Create", and paste the 16-character password below.',
            )

        sections.append(
            VaultSection(
                section_id="auth_email",
                title="Authentication Email Credential",
                description="Used to send sign-in links, confirmations, and password resets. Tested live before saving.",
                links=email_links,
                steps=email_steps,
                fields=(
                    VaultField(
                        name="auth_email_password",
                        label=secret_label,
                        secret=True,
                        required=True,
                        placeholder=secret_placeholder,
                        help_text=secret_help,
                    ),
                ),
            )
        )

    if include_redis:
        sections.append(
            VaultSection(
                section_id="redis",
                title="Redis Cloud Connection",
                description=(
                    "Lagniappe uses Redis for short-lived caching, sessions, and live sync. "
                    "Create a Redis Cloud database on Google Cloud (the free 30 MB plan works "
                    "great for testing; a paid plan is needed later for production/TLS)."
                ),
                links=(VaultLink("Open Redis Cloud Console", "https://cloud.redis.io/"),),
                copy_items=(
                    VaultCopyItem("Cloud vendor & region", f"Google Cloud — {resource_region}"),
                    VaultCopyItem("Data eviction policy", "volatile-ttl"),
                ),
                steps=(
                    'Click "Open Redis Cloud Console" above and create a new database with '
                    f'Cloud vendor "Google Cloud" and Region "{resource_region}", then click '
                    '"Create database".',
                    'Open the new database, click "Edit" (or Configuration → Performance & '
                    'Availability), change "Data eviction policy" from volatile-lru to '
                    '"volatile-ttl", and confirm "Review changes" / Save. (Why: volatile-ttl '
                    "evicts the soonest-expiring cache keys first instead of dropping active "
                    "sessions or locks if memory fills up.)",
                    'Back on the database overview page, find the "Access" card and click '
                    'the blue "Connect" button → "Redis CLI", copy the full redis-cli command, '
                    "and paste it below.",
                ),
                fields=(
                    VaultField(
                        name="redis_cli_command",
                        label="Redis CLI Command",
                        secret=True,
                        required=True,
                        placeholder="redis-cli -u redis://default:PASSWORD@HOST:PORT",
                        help_text="Tested live before saving; host, port, and password are parsed automatically.",
                    ),
                ),
            )
        )

    if include_sentry:
        sections.append(
            VaultSection(
                section_id="sentry",
                title="Sentry Error Monitoring DSN",
                description="Optional server DSN stored in Secret Manager (plus optional browser DSN).",
                links=(VaultLink("Open Sentry", "https://sentry.io/"),),
                fields=(
                    VaultField(
                        name="sentry_dsn",
                        label="Sentry Server DSN",
                        secret=True,
                        required=True,
                        placeholder="https://<key>@o0.ingest.sentry.io/<project>",
                    ),
                    VaultField(
                        name="sentry_js_dsn",
                        label="Sentry Browser DSN (optional; defaults to server DSN)",
                        secret=False,
                        required=False,
                        default=str(settings.get("SENTRY_JS_DSN") or ""),
                    ),
                ),
            )
        )

    return tuple(sections)


def build_cloudflare_vault_section(
    domain: str,
    *,
    purpose: str = "dns",
) -> VaultSection:
    """Build a one-shot Cloudflare API token vault section (used in RAM only)."""
    normalized_domain = str(domain or "").strip()
    target_label = normalized_domain or ("your sender domain" if purpose == "dmarc" else "your domain")
    if purpose == "dmarc":
        title = "Cloudflare API Token (DMARC Record)"
        token_name = "Lagniappe DMARC"
        description = (
            f"Create a short-lived Cloudflare API token so Lagniappe can publish or "
            f"verify the _dmarc TXT record for {target_label}. Used once in memory and "
            "discarded immediately."
        )
    else:
        title = "Cloudflare API Token (DNS-Only Automation)"
        token_name = "Lagniappe DNS"
        description = (
            f"Create a short-lived Cloudflare API token so Lagniappe can set up "
            f"DNS-only (unproxied) App Engine records for {target_label}. Used once in "
            "memory and discarded immediately."
        )
    copy_items: list[VaultCopyItem] = [
        VaultCopyItem("Suggested token name", token_name),
    ]
    if normalized_domain:
        copy_items.append(VaultCopyItem("Target domain / zone", normalized_domain))
    reuse_prefix = (
        f"Already have the scoped Cloudflare DNS token you created earlier for {target_label} "
        "(with DNS:Edit and Zone:Read)? You can paste it directly below — Lagniappe "
        "discarded it from memory and never saved it. Otherwise, "
        if purpose == "dmarc"
        else ""
    )
    steps = (
        f'{reuse_prefix}click "Open Cloudflare API Tokens" above, click "Create Token", '
        'and choose the "Edit zone DNS" template ("Use template").'
        if reuse_prefix
        else 'Click "Open Cloudflare API Tokens" above, click "Create Token", and choose '
        'the "Edit zone DNS" template ("Use template").',
        f'Enter a Token name (for example "{token_name}"). Under "Policies", click the '
        'pencil (edit) icon on "Zone policy" — it already starts with DNS → Edit selected.',
        'Expand "DNS & Zones" and check "Zone → Read" (leave "Zone → Edit" unchecked; '
        'you should see 2 permissions selected: DNS Edit and Zone Read).',
        f'Make sure the policy "Include" / Zone Resources is scoped to the zone for '
        f"{target_label}.",
        'Optionally pick a short "Token expiration" (for example "7 days" — Lagniappe '
        'uses this token once right now and never saves it), then click "Continue to '
        'summary" → "Create Token".',
        "Copy the generated token and paste it below.",
    )
    return VaultSection(
        section_id=f"cloudflare_{purpose}",
        title=title,
        description=description,
        links=(
            VaultLink(
                "Open Cloudflare API Tokens",
                "https://dash.cloudflare.com/profile/api-tokens",
            ),
        ),
        copy_items=tuple(copy_items),
        steps=steps,
        fields=(
            VaultField(
                name="cloudflare_api_token",
                label="Scoped Cloudflare API Token",
                secret=True,
                required=True,
                placeholder="Paste scoped Cloudflare API token",
                help_text=(
                    "Requires DNS:Edit and Zone:Read on the target zone. "
                    "Used once in RAM and discarded immediately."
                ),
            ),
        ),
    )


def build_email_vault_sections(
    settings: Mapping[str, Any],
    *,
    auth_email_provider: str = "gmail",
    include_cloudflare_dmarc: bool = False,
    sender_domain: str = "",
) -> tuple[VaultSection, ...]:
    """Build vault sections for authentication email plus optional Cloudflare DMARC."""
    sections = list(
        build_install_vault_sections(
            settings,
            include_auth_email=True,
            auth_email_provider=auth_email_provider,
        )
    )
    if include_cloudflare_dmarc:
        sections.append(
            build_cloudflare_vault_section(sender_domain, purpose="dmarc")
        )
    return tuple(sections)


def build_resend_ai_email_vault_section(domain: str) -> VaultSection:
    """Build a browser vault section for the Resend Full access receiving key."""
    normalized_domain = str(domain or "").strip()
    target_label = normalized_domain or "your inbound subdomain"
    copy_items: list[VaultCopyItem] = [
        VaultCopyItem("Suggested API key name", "Lagniappe AI Email Receiving"),
    ]
    if normalized_domain:
        copy_items.append(VaultCopyItem("Inbound receiving domain", normalized_domain))
    return VaultSection(
        section_id="resend_ai_email",
        title="Resend Full-Access API Key (AI Email Receiving)",
        description=(
            f"Create a separate Resend API key with Full access so Lagniappe can "
            f"configure email receiving on {target_label} and wire up its webhook."
        ),
        links=(
            VaultLink("Open Resend API Keys", "https://resend.com/api-keys"),
            VaultLink("Open Resend Domains", "https://resend.com/domains"),
        ),
        copy_items=tuple(copy_items),
        steps=(
            'Click "Open Resend API Keys" above, then click "Create API Key".',
            'Name it "Lagniappe AI Email Receiving" and select "Full access" permission '
            '(this must be a separate key from the "Sending access" key used for sign-in '
            "and invite emails).",
            'Click "Add", copy the "re_..." key right away (Resend only displays it once), '
            "and paste it below.",
        ),
        fields=(
            VaultField(
                name="resend_inbound_api_key",
                label="Resend Full-Access API Key",
                secret=True,
                required=True,
                placeholder="re_...",
                help_text=(
                    "Verified live against Resend domains/webhooks before saving. "
                    "Must differ from your authentication-email Sending key."
                ),
            ),
        ),
    )


def build_redis_tls_vault_section() -> VaultSection:
    """Build a browser vault section for pasting the Redis Cloud CA certificate PEM."""
    return VaultSection(
        section_id="redis_tls",
        title="Redis Cloud Server CA Certificate (redis_ca.pem)",
        description=(
            "Enable TLS on your paid Redis Cloud database and load its downloaded "
            "redis_ca.pem certificate below."
        ),
        links=(
            VaultLink("Open Redis Cloud Console", "https://cloud.redis.io/"),
            VaultLink(
                "Redis Cloud TLS Documentation",
                "https://redis.io/docs/latest/operate/rc/security/database-security/tls-ssl/",
            ),
        ),
        steps=(
            'Click "Open Redis Cloud Console" above, open your database, and click '
            '"Edit" → "Security".',
            'Turn on "Transport layer security (TLS)", leave "Mutual TLS" unchecked, '
            "and download + unzip the server certificate archive.",
            'Save the database configuration ("Review changes" / Save).',
            'Click "Choose redis_ca.pem file" below — or paste the full PEM certificate '
            "contents into the box.",
        ),
        fields=(
            VaultField(
                name="redis_ca_pem",
                label="redis_ca.pem Contents",
                secret=False,
                required=True,
                multiline=True,
                accept_file=".pem,.crt,application/x-pem-file",
                file_label="Choose redis_ca.pem file",
                placeholder="-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----",
                help_text=(
                    "Load redis_ca.pem above or paste its contents. Validated and tested "
                    "live over TLS before saving to config/files/redis_ca.pem."
                ),
            ),
        ),
    )


def _oauth_uri_values(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return ()
    return tuple(str(item).strip() for item in value if str(item).strip())


def parse_oauth_vault_inputs(
    values: Mapping[str, str],
    *,
    project_id: str = "",
    javascript_origin: str = "",
    redirect_uri: str = "",
) -> tuple[str, str]:
    """Extract and validate Google OAuth Web client_id + client_secret from vault inputs."""
    raw_json = str(values.get("oauth_credentials_json") or "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
        except json.JSONDecodeError as error:
            raise ValueError("OAuth credentials JSON is not valid JSON.") from error
        web = parsed.get("web") if isinstance(parsed, dict) else None
        if not isinstance(web, dict):
            raise ValueError(
                "OAuth credentials JSON must be a 'Web application' client containing a 'web' object."
            )
        client_id = str(web.get("client_id") or "").strip()
        client_secret = str(web.get("client_secret") or "").strip()
        expected_project = str(project_id or "").strip()
        file_project = str(web.get("project_id") or "").strip()
        if expected_project and file_project and file_project != expected_project:
            raise ValueError(
                f"OAuth credentials JSON belongs to project '{file_project}', "
                f"not the selected project '{expected_project}'."
            )
        expected_origin = str(javascript_origin or "").strip()
        if expected_origin and "javascript_origins" in web:
            origins = _oauth_uri_values(web.get("javascript_origins"))
            if expected_origin not in origins:
                raise ValueError(
                    "OAuth credentials JSON does not include the required "
                    f"Authorized JavaScript origin: {expected_origin}"
                )
        expected_redirect = str(redirect_uri or "").strip()
        if expected_redirect and "redirect_uris" in web:
            redirects = _oauth_uri_values(web.get("redirect_uris"))
            if expected_redirect not in redirects:
                raise ValueError(
                    "OAuth credentials JSON does not include the required "
                    f"Authorized redirect URI: {expected_redirect}"
                )
    else:
        client_id = str(values.get("oauth_client_id") or "").strip()
        client_secret = str(values.get("oauth_client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError(
            "Provide either the downloaded Web OAuth JSON or both Client ID and Client Secret."
        )
    return client_id, client_secret


def run_secret_vault(
    sections: Sequence[VaultSection],
    on_submit: Callable[[dict[str, str]], VaultSubmitResult],
    *,
    open_browser: bool = True,
    timeout: float = DEFAULT_VAULT_TIMEOUT_SECONDS,
    on_ready: Callable[[str], None] | None = None,
    title: str = "Lagniappe Setup — Secure Credential Vault",
    subtitle: str = "Enter your provider credentials below to validate and save them directly to Google Cloud.",
) -> VaultSubmitResult:
    """Start the one-shot browser vault, open the URL, and wait for a validated submit."""
    vault = OneShotSecretVault(
        sections,
        on_submit,
        title=title,
        subtitle=subtitle,
    )
    url = vault.start()
    if on_ready is not None:
        on_ready(url)
    if open_browser:
        with suppress(webbrowser.Error):
            webbrowser.open_new_tab(url)
    return vault.wait(timeout=timeout)
