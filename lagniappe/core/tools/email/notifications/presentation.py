"""Notification-email copy, grouping, multipart rendering, and sending."""

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, TypedDict, cast

if TYPE_CHECKING:
    from lagniappe.core.tools.database.get import Identifier
    from google.cloud.datastore import Entity as DatastoreRow
    from lagniappe.core.entities.user import User

from html import escape

from lagniappe import CONFIG

from ...database import notification_email as email_database
from .. import smtp
from . import links
from .capture import (
    DOCUMENT_MENTION_EVENT,
    TASK_ASSIGNMENT_EVENT,
    TASK_COMPLETION_EVENT,
)


class NotificationCopy(TypedDict):
    subject: str | None
    title: str
    text: str
    html: str
    standalone_headings: bool


def _generic(item: Mapping[str, object], _app_name: str) -> NotificationCopy:
    return {
        "subject": None,
        "title": str(item.get("title") or "Notification"),
        "text": str(item.get("body") or ""),
        "html": escape(str(item.get("body") or "")),
        "standalone_headings": True,
    }


def _document_mention(item: Mapping[str, object], app_name: str) -> NotificationCopy:
    document_name = str(item.get("document_name") or "document")
    return {
        "subject": f"{app_name} document mention",
        "title": "Document mention",
        "text": f"You were mentioned in the {document_name} document.",
        "html": f"You were mentioned in the <i>{escape(document_name)}</i> document.",
        "standalone_headings": False,
    }


def _task_assignment(item: Mapping[str, object], app_name: str) -> NotificationCopy:
    sender_name = str(item.get("sender_name") or "A user")
    task_name = str(item.get("task_name") or "task")
    return {
        "subject": f"Task assigned on {app_name}",
        "title": "Task assigned",
        "text": f"{sender_name} assigned you the task {task_name}.",
        "html": (
            f"{escape(sender_name)} assigned you the task "
            f"<i>{escape(task_name)}</i>."
        ),
        "standalone_headings": False,
    }


def _task_completion(item: Mapping[str, object], app_name: str) -> NotificationCopy:
    sender_name = str(item.get("sender_name") or "A user")
    task_name = str(item.get("task_name") or "task")
    return {
        "subject": f"Task completed on {app_name}",
        "title": "Task completed",
        "text": f"{sender_name} completed the task {task_name}.",
        "html": (
            f"{escape(sender_name)} completed the task "
            f"<i>{escape(task_name)}</i>."
        ),
        "standalone_headings": False,
    }


EVENT_PRESENTATIONS = {
    DOCUMENT_MENTION_EVENT: _document_mention,
    TASK_ASSIGNMENT_EVENT: _task_assignment,
    TASK_COMPLETION_EVENT: _task_completion,
}


def presentation(item: Mapping[str, object], app_name: str) -> NotificationCopy:
    event_type = item.get("event_type")
    renderer = EVENT_PRESENTATIONS.get(event_type, _generic) if isinstance(event_type, str) else _generic
    return renderer(item, app_name)


def _valid_item_link(value: object) -> tuple[str, str] | None:
    if not isinstance(value, Mapping):
        return None
    path = str(value.get("path") or "").strip()
    label = str(value.get("label") or "").strip()
    if not path or not path.startswith("/") or path.startswith("//") or not label:
        return None
    return path, label


def _item_links(item: Mapping[str, object]) -> list[tuple[str, str]]:
    raw_links = item.get("links")
    if isinstance(raw_links, Sequence) and not isinstance(raw_links, (str, bytes)):
        entries = [
            parsed
            for entry in raw_links
            if (parsed := _valid_item_link(entry)) is not None
        ]
        if entries:
            return entries
    single = _valid_item_link(item.get("link"))
    return [single] if single is not None else []


def group_digest_messages(items: Sequence[Mapping[str, object]]) -> list[Mapping[str, object]]:
    grouped = []
    by_sender = {}
    for item in items:
        if item.get("source_type") != "message":
            grouped.append(item)
            continue
        sender = item.get("sender")
        sender_name = str(item.get("sender_name") or "a user")
        sender_id = (
            email_database.encoded_key(cast("Identifier", sender))
            if sender is not None
            else sender_name.casefold()
        )
        existing = by_sender.get(sender_id)
        item_link = _valid_item_link(item.get("link"))
        if existing is None:
            existing = dict(item)
            existing["title"] = f"Messages from {sender_name}"
            if item_link is not None:
                existing["links"] = [{"path": item_link[0], "label": item_link[1]}]
            grouped.append(existing)
            by_sender[sender_id] = existing
            continue
        bodies = [existing.get("body"), item.get("body")]
        existing["body"] = "\n\n".join(
            str(body).strip() for body in bodies if str(body or "").strip()
        )
        if item_link is not None:
            raw_existing = existing.get("links")
            existing_links: list[dict[str, str]] = (
                list(raw_existing) if isinstance(raw_existing, list) else []
            )
            if all(entry.get("path") != item_link[0] for entry in existing_links):
                existing_links.append({"path": item_link[0], "label": item_link[1]})
            existing["links"] = existing_links
    return grouped


def render_email(subject: str, items: Sequence[Mapping[str, object]], *, digest: bool = False, overflow: int = 0) -> tuple[str, str]:
    app_name = str(getattr(CONFIG, "APP_NAME", "Lagniappe") or "Lagniappe")
    if digest:
        items = group_digest_messages(items)
    presentations = [presentation(item, app_name) for item in items]
    concise = bool(
        not digest
        and len(presentations) == 1
        and not presentations[0]["standalone_headings"]
    )
    text_lines = [] if concise or digest else [subject, ""]
    html_items = []
    for item, item_presentation in zip(items, presentations, strict=True):
        url = links.absolute_url(str(item.get("target_path") or "/"))
        shared_links = _item_links(item)
        if concise:
            text_lines.append(item_presentation["text"])
            for link_path, link_label in shared_links:
                text_lines.append(
                    f"Linked page: {link_label} ({links.absolute_url(link_path)})"
                )
            text_lines.extend((url, ""))
        else:
            text_lines.append(item_presentation["title"])
            if item_presentation["text"]:
                text_lines.append(item_presentation["text"])
            for link_path, link_label in shared_links:
                text_lines.append(
                    f"Linked page: {link_label} ({links.absolute_url(link_path)})"
                )
            text_lines.extend((url, ""))
        title_html = (
            ""
            if concise
            else (
                '<h2 style="font-size:16px;margin:0 0 6px">'
                f"{escape(item_presentation['title'])}</h2>"
            )
        )
        body_html = (
            '<div style="white-space:pre-wrap;margin:0 0 6px">'
            f"{item_presentation['html']}</div>"
            if item_presentation["html"]
            else ""
        )
        links_html = "".join(
            '<div style="margin:0 0 6px">Linked page: '
            f'<a href="{escape(links.absolute_url(link_path), quote=True)}">'
            f"{escape(link_label)}</a></div>"
            for link_path, link_label in shared_links
        )
        html_items.append(
            '<section style="margin:0 0 18px">'
            f"{title_html}{body_html}{links_html}"
            f'<a href="{escape(url, quote=True)}">Open in {escape(app_name)}</a>'
            "</section>"
        )
    if overflow:
        noun = "item is" if overflow == 1 else "items are"
        notice = f"{overflow} more {noun} available in {app_name}."
        text_lines.extend((notice, links.absolute_url("/"), links.absolute_url("/messages")))
        html_items.append(
            f"<p>{escape(notice)} "
            f'<a href="{escape(links.absolute_url("/"), quote=True)}">Notifications</a> · '
            f'<a href="{escape(links.absolute_url("/messages"), quote=True)}">Messages</a></p>'
        )
    heading_html = (
        ""
        if concise or digest
        else f'<h1 style="font-size:20px;margin:0 0 18px">{escape(subject)}</h1>'
    )
    html = (
        '<div style="font-family:system-ui,-apple-system,sans-serif;'
        'font-size:15px;line-height:1.45;color:#222;max-width:680px">'
        f"{heading_html}{''.join(html_items)}</div>"
    )
    return "\n".join(text_lines).strip(), html


def send(user: User, row: DatastoreRow, items: Sequence[Mapping[str, object]], *, digest: bool = False, overflow: int = 0) -> bool:
    app_name = str(getattr(CONFIG, "APP_NAME", "Lagniappe") or "Lagniappe")
    row_presentation = presentation(row, app_name)
    if digest:
        subject = f"{app_name} daily digest"
    elif row_presentation["subject"]:
        subject = row_presentation["subject"]
    elif (
        row.get("source_type") == "message"
        or row.get("record_type") == "message-candidate"
    ):
        subject = f"New messages on {app_name}"
    else:
        subject = f"New notification from {app_name}"
    text_body, html_body = render_email(
        subject, items, digest=digest, overflow=overflow
    )
    return smtp.send_email(
        str(user.email or ""),
        subject,
        text_body,
        html_body,
        message_id=links.message_id(row),
    )
