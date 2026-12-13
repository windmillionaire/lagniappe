"""Append sanitized report fragments without rebuilding existing editor nodes."""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Buffer
from typing import NotRequired, TypedDict, cast

from bs4 import BeautifulSoup
from bs4.element import NavigableString
from pycrdt import Doc, Map, XmlElement, XmlFragment, XmlText


class DocumentReceipt(TypedDict):
    state: str
    signature: NotRequired[dict[str, str | None]]


type Document = Doc[XmlFragment | Map]


def report_receipts(doc: Document) -> Map[DocumentReceipt]:
    """The report root is a Map in every initialized collaborative document."""
    return cast(Map[DocumentReceipt], doc["lagniappeReports"])


def _replacements(doc: Document) -> Map[dict[str, str]]:
    return cast(Map[dict[str, str]], doc["lagniappeReplacements"])


def _fragment(doc: Document) -> XmlFragment:
    return cast(XmlFragment, doc["default"])


def load_document(snapshot: object = None) -> Document:
    doc = Doc(
        {"default": XmlFragment(), "lagniappeReports": Map(), "lagniappeReplacements": Map()},
        client_id=secrets.randbits(32),
    )
    if snapshot:
        if not isinstance(snapshot, (str, Buffer)):
            raise TypeError("Expected an encoded document snapshot")
        doc.apply_update(base64.b64decode(snapshot, validate=True))
    return doc


def encode_document(doc: Document) -> str:
    return base64.b64encode(doc.get_update()).decode("ascii")


def merge_documents(*snapshots: str | bytes | None) -> str:
    doc = load_document()
    for snapshot in snapshots:
        if snapshot:
            doc.apply_update(base64.b64decode(snapshot, validate=True))
    return encode_document(doc)


def _document_structure(doc: Document) -> str:
    def project(node):
        if isinstance(node, XmlText):
            return ["text", node.diff()]
        return [
            getattr(node, "tag", "fragment"),
            dict(node.attributes.__iter__()) if isinstance(node, XmlElement) else {},
            [project(child) for child in node.children],
        ]

    return json.dumps(
        project(_fragment(doc)),
        sort_keys=True,
        separators=(",", ":"),
    )


def document_structure(snapshot: str | bytes | None) -> str:
    return _document_structure(load_document(snapshot))


def document_state(
    snapshot: str | bytes | None,
) -> tuple[
    list[tuple[int, int]], str, dict[str, DocumentReceipt], dict[str, dict[str, str]]
]:
    """Compare IDs/clocks and content, not nondeterministic binary map ordering."""
    doc = load_document(snapshot)
    values = iter(doc.get_state())

    def integer():
        value = shift = 0
        for byte in values:
            value |= (byte & 127) << shift
            if byte < 128:
                return value
            shift += 7
        raise ValueError("Invalid document state vector")

    vector = sorted((integer(), integer()) for _ in range(integer()))
    return vector, _document_structure(doc), dict(report_receipts(doc).items()), dict(_replacements(doc).items())


_BLOCK_CHILD_TAGS = {
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "ul",
    "ol",
    "blockquote",
    "pre",
    "table",
    "hr",
    "img",
    "figure",
    "aside",
    "details",
}
_CALLOUT_KINDS = {"note", "tip", "warning"}


def _image_layout_from_style(value: object) -> tuple[str, str, str]:
    width = "100%"
    float_value = "none"
    alignment = "center"
    if not isinstance(value, str) or not value.strip():
        return width, float_value, alignment
    declarations: dict[str, str] = {}
    for declaration in value.split(";"):
        if ":" not in declaration:
            continue
        name, raw = declaration.split(":", 1)
        declarations[name.strip().lower()] = raw.strip().lower()
    width_match = re.fullmatch(r"(\d{1,3})(?:\.0+)?%", declarations.get("width", ""))
    if width_match:
        width = f"{min(100, max(10, int(width_match.group(1))))}%"
    if declarations.get("float") in {"left", "right"}:
        float_value = declarations["float"]
        return width, float_value, "center"
    margin_left = declarations.get("margin-left")
    margin_right = declarations.get("margin-right")
    if margin_left == "auto" and margin_right != "auto":
        alignment = "right"
    elif margin_right == "auto" and margin_left != "auto":
        alignment = "left"
    return width, float_value, alignment


def _bounded_caption_text(node) -> str | None:
    if node is None:
        return None
    raw = node.get_text(" ", strip=True)
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:500] or None


def _code_block_language(pre_node) -> str | None:
    code = pre_node.find("code", recursive=False)
    if code is None:
        return None
    classes = code.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    for token in classes:
        if isinstance(token, str) and token.lower().startswith("language-"):
            lang = token[9:].strip().lower()
            if lang:
                return lang
    return None


def _append_block_children(element, contents, *, ensure_non_empty=True):
    """Append mixed block/inline children, wrapping loose inline runs in paragraphs."""
    pending = []
    appended = False
    for child in contents:
        if getattr(child, "name", None) in _BLOCK_CHILD_TAGS:
            if any(
                not isinstance(part, NavigableString) or str(part).strip()
                for part in pending
            ):
                paragraph = XmlElement("paragraph")
                element.children.append(paragraph)
                _append_nodes(paragraph, pending)
                appended = True
            pending = []
            _append_nodes(element, [child])
            appended = True
        else:
            pending.append(child)
    if (ensure_non_empty and not appended) or any(
        not isinstance(part, NavigableString) or str(part).strip()
        for part in pending
    ):
        paragraph = XmlElement("paragraph")
        element.children.append(paragraph)
        _append_nodes(paragraph, pending)


def _append_nodes(parent, nodes, marks=None):
    marks = marks or {}
    text = None
    for node in nodes:
        if isinstance(node, NavigableString):
            value = str(node)
            if not value or (
                not value.strip()
                and (
                    isinstance(parent, XmlFragment)
                    or getattr(parent, "tag", None)
                    in {
                        "blockquote",
                        "callout",
                        "details",
                        "table",
                        "tableRow",
                        "bulletList",
                        "orderedList",
                        "taskList",
                    }
                )
            ):
                continue
            if text is None:
                text = XmlText()
                parent.children.append(text)
            text.insert(len(text), value, marks)
            continue
        tag = node.name
        mark = {
            "strong": "bold",
            "em": "italic",
            "s": "strike",
            "strike": "strike",
            "del": "strike",
            "u": "underline",
            "sub": "subscript",
            "sup": "superscript",
            "code": "code",
            "a": "link",
        }.get(tag)
        if mark:
            href = node.get("href")
            internal_link = (
                isinstance(href, str)
                and href.strip().startswith(("/", "#", "?"))
                and not href.strip().startswith("//")
            )
            attrs = (
                {
                    "href": href,
                    "target": None if internal_link else "_blank",
                    "rel": None if internal_link else "noopener noreferrer",
                    "class": None,
                }
                if mark == "link"
                else {}
            )
            _append_nodes(parent, node.contents, {**marks, mark: attrs})
            text = None
            continue
        text = None
        attributes = {}
        kind = {
            "p": "paragraph",
            "blockquote": "blockquote",
            "ul": "bulletList",
            "ol": "orderedList",
            "li": "listItem",
            "pre": "codeBlock",
            "br": "hardBreak",
            "hr": "horizontalRule",
            "table": "table",
            "tr": "tableRow",
            "td": "tableCell",
            "th": "tableHeader",
        }.get(tag)
        if tag in {"thead", "tbody", "tfoot"}:
            _append_nodes(parent, node.contents)
            continue
        if tag == "p" and node.find(["img", "figure"]) is not None:
            # TipTap images are block nodes; split any paragraph that wraps one.
            _append_block_children(parent, list(node.contents), ensure_non_empty=False)
            continue
        if tag == "summary":
            _append_nodes(parent, node.contents, marks)
            continue
        if tag == "aside":
            if node.get("data-type") != "callout":
                _append_nodes(parent, node.contents, marks)
                continue
            callout_kind = node.get("data-callout")
            kind = "callout"
            attributes = {
                "kind": callout_kind if callout_kind in _CALLOUT_KINDS else "note",
            }
        elif tag == "details":
            kind = "details"
            attributes = {"open": node.has_attr("open")}
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            kind, attributes = "heading", {"level": int(tag[1])}
        elif tag == "pre":
            language = _code_block_language(node)
            if language:
                attributes = {"language": language}
        elif tag == "ol":
            attributes = {"start": int(node.get("start", 1))}
        elif tag == "ul" and node.get("data-type") == "taskList":
            kind = "taskList"
        elif tag == "li" and node.get("data-type") == "taskItem":
            kind, attributes = (
                "taskItem",
                {"checked": node.get("data-checked") == "true"},
            )
        elif tag in {"td", "th"}:
            attributes = {
                "colspan": int(node.get("colspan", 1)),
                "rowspan": int(node.get("rowspan", 1)),
                "colwidth": None,
            }
        elif tag == "img":
            src = node.get("src")
            if not src:
                continue
            width, float_value, alignment = _image_layout_from_style(node.get("style"))
            kind = "image"
            attributes = {
                "src": src,
                "alt": node.get("alt") or None,
                "title": node.get("title") or None,
                "caption": None,
                "width": width,
                "float": float_value,
                "alignment": alignment,
            }
        elif tag == "figure":
            img = node.find("img")
            src = img.get("src") if img is not None else None
            if img is None or not src:
                continue
            width, float_value, alignment = _image_layout_from_style(
                node.get("style") or img.get("style")
            )
            kind = "image"
            attributes = {
                "src": src,
                "alt": img.get("alt") or None,
                "title": img.get("title") or None,
                "caption": _bounded_caption_text(node.find("figcaption")),
                "width": width,
                "float": float_value,
                "alignment": alignment,
            }
        if kind is None:
            raise ValueError(f"Unsupported report document element: {tag}")
        # pycrdt annotates attributes as strings, but its Yjs binding also
        # persists the numeric heading level and list start used by the editor.
        element = XmlElement(kind, attributes=cast(dict[str, str], attributes))
        parent.children.append(element)
        if tag in {"img", "figure"}:
            continue
        if tag == "pre":
            element.children.append(XmlText(node.get_text()))
        elif tag == "aside":
            _append_block_children(element, list(node.contents))
        elif tag == "details":
            summary_el = XmlElement("detailsSummary")
            element.children.append(summary_el)
            summary_consumed = False
            body_contents = []
            for child in node.contents:
                if not summary_consumed and getattr(child, "name", None) == "summary":
                    summary_consumed = True
                    _append_nodes(summary_el, child.contents)
                else:
                    body_contents.append(child)
            _append_block_children(element, body_contents)
        elif tag in {"li", "td", "th"}:
            # ProseMirror list items/cells require block children even for a
            # compact Markdown renderer's bare inline contents.
            contents = []
            for child in node.contents:
                if kind == "taskItem" and getattr(child, "name", None) == "label":
                    continue
                if kind == "taskItem" and getattr(child, "name", None) == "div":
                    contents.extend(child.contents)
                else:
                    contents.append(child)
            _append_block_children(element, contents)
        else:
            _append_nodes(element, node.contents, marks)


def append_fragment(
    snapshot: str | None, html: str, operation_id: str, *, html_after: str | None = None
) -> tuple[str | None, DocumentReceipt]:
    """Return a new snapshot and a durable retry receipt; never reset old IDs."""
    doc = load_document(snapshot)
    receipts = report_receipts(doc)
    if operation_id in receipts:
        return snapshot, receipts[operation_id]
    root = _fragment(doc)
    _append_nodes(root, BeautifulSoup(html, "html.parser").contents)
    receipt: DocumentReceipt = {"state": "applied"}
    if html_after is not None:
        receipt["signature"] = {
            "html": hashlib.md5(html_after.strip().encode()).hexdigest()
            if html_after.strip()
            else None,
            "structure": hashlib.sha256(
                document_structure(encode_document(doc)).encode()
            ).hexdigest(),
        }
    receipts[operation_id] = receipt
    return encode_document(doc), receipt


def replace_fragment(
    snapshot: str | None,
    html: str,
    operation_id: str,
    *,
    previous_version: str,
    name: str,
) -> tuple[str | None, DocumentReceipt]:
    """Replace visible nodes as one edit, retaining tombstones and all receipts."""
    doc = load_document(snapshot)
    if operation_id in report_receipts(doc):
        return snapshot, report_receipts(doc)[operation_id]
    with doc.transaction():
        root = _fragment(doc)
        del root.children[:]
        _append_nodes(root, BeautifulSoup(html, "html.parser").contents)
        _replacements(doc)[operation_id] = {
            "key": previous_version, "name": name,
        }
        receipt: DocumentReceipt = {"state": "applied", "signature": {
            "html": hashlib.md5(html.strip().encode()).hexdigest() if html.strip() else None,
            "structure": hashlib.sha256(document_structure(encode_document(doc)).encode()).hexdigest(),
        }}
        report_receipts(doc)[operation_id] = receipt
    return encode_document(doc), receipt
