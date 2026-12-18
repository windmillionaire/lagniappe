"""Creator-only email delivery for completed Automation runs."""

from __future__ import annotations

from collections.abc import Mapping
from html import escape
from typing import TYPE_CHECKING

from lagniappe import CONFIG
from lagniappe.core import exceptions
from lagniappe.core.definitions import AI
from lagniappe.core.tools.email import smtp as smtp_email
from lagniappe.core.tools.email.notifications.links import origin
from lagniappe.core.tools.files.html import render_markdown, strip_tags

if TYPE_CHECKING:
    from lagniappe.core.entities.ai_report import AIReport
    from lagniappe.core.entities.automation import Automation
    from lagniappe.core.entities.user import User


def automation_email_available(config: object = CONFIG) -> bool:
    """Return True when operator SMTP settings are complete enough to send email."""
    raw = getattr(config, "AUTH_EMAIL_CONFIG", None)
    try:
        smtp_email._smtp_config(raw)
        return True
    except Exception:
        return False


def _created_entity_links(report: AIReport, base_url: str) -> list[tuple[str, str]]:
    result = report.result if isinstance(report.result, dict) else None
    actions = result.get("actions") if isinstance(result, dict) else None
    if not isinstance(actions, list):
        return []
    links: list[tuple[str, str]] = []
    seen: set[str] = set()
    for record in actions:
        if not isinstance(record, dict):
            continue
        if record.get("status") != "complete":
            continue
        entity_info = record.get("entity")
        entity_map = entity_info if isinstance(entity_info, dict) else {}
        url = str(record.get("url") or entity_map.get("url") or "").strip()
        label = str(
            record.get("target_name")
            or entity_map.get("name")
            or record.get("summary")
            or ""
        ).strip()
        if not url or not label:
            continue
        full_url = url if url.startswith("http") else f"{base_url}{url}"
        if full_url in seen:
            continue
        seen.add(full_url)
        links.append((label, full_url))
    return links[:15]


def _created_notes(report: AIReport) -> list[str]:
    result = report.result if isinstance(report.result, dict) else None
    actions = result.get("actions") if isinstance(result, dict) else None
    if not isinstance(actions, list):
        return []
    notes: list[str] = []
    for record in actions:
        if not isinstance(record, dict):
            continue
        if record.get("status") != "complete" or record.get("type") != "create_note":
            continue
        body = str(record.get("body") or "").strip()
        if body:
            notes.append(body)
    return notes[:15]


def _ai_reply_to_address(config: object = CONFIG) -> str | None:
    if not getattr(config, "AI_ENABLED", False):
        return None
    public = getattr(config, "AI_EMAIL_PUBLIC", None)
    if not isinstance(public, Mapping) or not public.get("enabled"):
        return None
    addresses = public.get("addresses")
    address = (
        str(addresses.get("ai") or "").strip()
        if isinstance(addresses, Mapping)
        else ""
    )
    return address or None


def build_automation_email(
    automation: Automation,
    report: AIReport,
    *,
    base_url: str | None = None,
    reply_to: str | None = None,
) -> tuple[str, str, str]:
    """Build (subject, text_body, html_body) for one completed automation run."""
    app_name = str(getattr(CONFIG, "APP_NAME", None) or "Lagniappe").strip()
    root = (base_url or origin()).rstrip("/")
    report_url = f"{root}/tools/reports/{report.urlsafe_key}"
    automation_url = f"{root}/automations/{automation.urlsafe_key}"

    proposal = report.proposal if isinstance(report.proposal, dict) else {}
    answer_html = str(proposal.get("answer_html") or "").strip()
    answer_md = str(proposal.get("answer_markdown") or "").strip()
    summary = str(proposal.get("summary") or report.summary or "").strip()
    body_markdown = answer_md or summary or "Automation run completed."

    subject = f"{app_name} · {automation.name}"
    if report.status == "ready":
        subject = f"{subject} (Needs review)"

    rendered_html = answer_html or str(render_markdown(body_markdown))
    plain_content = strip_tags(rendered_html).strip() or body_markdown
    links = _created_entity_links(report, root)
    notes = _created_notes(report)

    text_lines = [plain_content, ""]
    if notes:
        text_lines.append("Notes created:")
        for note_body in notes:
            text_lines.append(f"- {note_body}")
        text_lines.append("")
    if links:
        text_lines.append("Updated items:")
        for label, url in links:
            text_lines.append(f"- {label}: {url}")
        text_lines.append("")
    text_lines.append(f"View full run: {report_url}")
    text_lines.append(f"Manage automation: {automation_url}")
    if reply_to:
        text_lines.append("Reply to this email to follow up with AI.")
    text_body = "\n".join(text_lines)

    notes_html = ""
    if notes:
        note_items = "".join(f"<li>{escape(note_body)}</li>" for note_body in notes)
        notes_html = f"<p><strong>Notes created</strong></p><ul>{note_items}</ul>"

    links_html = ""
    if links:
        items = "".join(
            f'<li><a href="{escape(url, quote=True)}">{escape(label)}</a></li>'
            for label, url in links
        )
        links_html = f"<p><strong>Updated items</strong></p><ul>{items}</ul>"

    reply_hint_html = (
        "<p style='font-size:12px;color:#6b7280;margin-top:6px;'>"
        "Reply to this email to follow up with AI."
        "</p>"
        if reply_to
        else ""
    )
    title_text = str(automation.name or "Automation")
    html_body = (
        f"<!doctype html><html><body style='font-family:sans-serif;line-height:1.5;color:#1f2937;'>"
        f"<h2 style='margin:0 0 12px 0;font-size:18px;'>{escape(title_text)}</h2>"
        f"<div>{rendered_html}</div>"
        f"{notes_html}"
        f"{links_html}"
        f"<hr style='border:none;border-top:1px solid #e5e7eb;margin:20px 0;'>"
        f"<p style='font-size:13px;color:#6b7280;'>"
        f"<a href='{escape(report_url, quote=True)}'>View full run</a> · "
        f"<a href='{escape(automation_url, quote=True)}'>Manage automation</a>"
        f"</p>{reply_hint_html}</body></html>"
    )
    return subject, text_body, html_body


def send_automation_email(
    automation: Automation,
    report: AIReport,
    recipient_user: User,
) -> bool:
    """Send the automation summary strictly to the automation creator's email."""
    owner_key = automation.properties.user.key
    if not owner_key or owner_key != recipient_user.key:
        return False
    recipient_email = str(getattr(recipient_user, "email", None) or "").strip()
    if not recipient_email or not automation_email_available():
        return False

    reply_to = (
        _ai_reply_to_address()
        if getattr(recipient_user, "access", None) and recipient_user.access(AI.ASK)
        else None
    )
    subject, text_body, html_body = build_automation_email(
        automation, report, reply_to=reply_to
    )
    try:
        return smtp_email.send_email(
            recipient_email,
            subject,
            text_body,
            html_body,
            reply_to=reply_to,
        )
    except Exception as error:
        exceptions.capture(
            error,
            context={
                "operation": "automation-email-send",
                "automation_key": automation.urlsafe_key,
                "report_key": report.urlsafe_key,
            },
        )
        return False
