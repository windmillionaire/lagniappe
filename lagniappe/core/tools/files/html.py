"""Named HTML safety policies, Markdown rendering, and text conversion."""

from collections.abc import Iterable, Mapping
import html as html_module
from typing import TYPE_CHECKING, Literal
import xml.etree.ElementTree as etree

if TYPE_CHECKING:
    from lagniappe.core.entities.form import Form
    from lagniappe.core.entities.history import FormHistory
import re
import textwrap
import threading
import unicodedata
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from bs4.element import NavigableString
import markdown
from markdown import util as markdown_util
from markdown.blockprocessors import BlockProcessor
from markdown.extensions import md_in_html
import nh3

from .constants import CODE_MIMETYPES, TEXT_MIMETYPES


NARROW_HTML_TAGS = {
    "a", "aside", "blockquote", "br", "code", "del", "details", "em",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "ol", "p", "pre",
    "s", "strike", "strong", "sub", "summary", "sup", "table", "tbody",
    "td", "th", "thead", "tr", "u", "ul",
}
CLEAN_CONTENT_TAGS = {
    "applet", "audio", "base", "button", "canvas", "embed", "form", "frame",
    "frameset", "iframe", "img", "input", "link", "math", "meta",
    "noscript", "object", "option", "picture", "script", "select", "source",
    "style", "svg", "textarea", "track", "video",
}
SAFE_LINK_SCHEMES = {"http", "https", "mailto"}
TASK_LIST_TYPE = "taskList"
TASK_ITEM_TYPE = "taskItem"
CALLOUT_TYPE = "callout"
CALLOUT_KINDS = {"note", "tip", "warning"}
CALLOUT_MARKER_PATTERN = re.compile(
    r"^[ \t]*\[!(NOTE|TIP|WARNING)\][ \t]*$", re.IGNORECASE
)
_QUOTE_LINE_PATTERN = re.compile(r"(^|\n)[ ]{0,3}>[ ]?(.*)")
_QUOTE_PREFIX_PATTERN = re.compile(r"^[ ]{0,3}>[ ]?(.*)")
IMAGE_FIGURE_TYPE = "image"
CODE_LANGUAGE_CLASS_PATTERN = re.compile(
    r"^language-([a-z0-9][a-z0-9+#-]{0,30})$", re.IGNORECASE
)
HTML_FRAGMENT_PATTERN = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
TASK_BLOCK_TAGS = {
    "aside", "blockquote", "details", "figure", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "ol", "p", "pre", "table", "ul",
}
FLOW_TEXT_TAGS = {
    "blockquote", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p",
    "summary", "td", "th",
}
IMAGE_STYLE_PROPERTIES = {
    "display",
    "float",
    "margin",
    "margin-left",
    "margin-right",
    "width",
}
TEXT_ALIGN_TAGS = frozenset({"p", "h1", "h2", "h3", "h4", "h5", "h6"})
SAFE_TEXT_ALIGN_VALUES = frozenset({"left", "center", "right", "justify"})
MAX_IMAGE_TEXT_ATTRIBUTE = 500
_RESERVED_HEADING_IDS = frozenset({"main", "content", "token"})


class SafeHTML(str):
    """HTML that passed its final named server-side safety policy."""

    __slots__ = ()


def _stamp_safe_html(value):
    """Stamp output only after a named policy has completed every transform."""
    return SafeHTML(value)


def _canonical_code_language_class(value):
    if not isinstance(value, str):
        return None
    for token in value.split():
        match = CODE_LANGUAGE_CLASS_PATTERN.fullmatch(token.strip())
        if match:
            return f"language-{match.group(1).lower()}"
    return None


def _canonical_text_align_style(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    align: str | None = None
    for declaration in value.split(";"):
        if ":" not in declaration:
            continue
        name, raw_value = declaration.split(":", 1)
        if name.strip().lower() != "text-align":
            continue
        candidate = raw_value.strip().lower()
        if candidate in SAFE_TEXT_ALIGN_VALUES:
            align = candidate
    return f"text-align: {align}" if align else None


def _filter_narrow_attribute(tag, attribute, value):
    if tag == "code" and attribute == "class":
        return _canonical_code_language_class(value)
    if tag in TEXT_ALIGN_TAGS and attribute == "style":
        return _canonical_text_align_style(value)
    if attribute not in {"colspan", "rowspan"}:
        return value
    try:
        span = int(value)
    except (TypeError, ValueError):
        return None
    return str(span) if 1 < span <= 100 else None


def _filter_rich_attribute(tag, attribute, value):
    if tag in {"img", "figure"} and attribute == "style":
        return _canonical_image_style(value)
    return _filter_narrow_attribute(tag, attribute, value)


_TAG_ATTRIBUTE_VALUES = {
    "ul": {"data-type": {TASK_LIST_TYPE}},
    "li": {
        "data-type": {TASK_ITEM_TYPE},
        "data-checked": {"true", "false"},
    },
    "aside": {
        "data-type": {CALLOUT_TYPE},
        "data-callout": CALLOUT_KINDS,
    },
    "details": {
        "open": {"", "open"},
    },
    "figure": {
        "data-type": {IMAGE_FIGURE_TYPE},
    },
}
_NARROW_ATTRIBUTES = {
    "a": {"href", "title"},
    "code": {"class"},
    "td": {"colspan", "rowspan"},
    "th": {"colspan", "rowspan"},
    **{tag: {"style"} for tag in TEXT_ALIGN_TAGS},
}
_NARROW_CLEANER = nh3.Cleaner(
    tags=NARROW_HTML_TAGS,
    clean_content_tags=CLEAN_CONTENT_TAGS,
    attributes=_NARROW_ATTRIBUTES,
    attribute_filter=_filter_narrow_attribute,
    strip_comments=True,
    link_rel="noopener noreferrer",
    tag_attribute_values=_TAG_ATTRIBUTE_VALUES,
    url_schemes=SAFE_LINK_SCHEMES,
    url_relative="pass_through",
    filter_style_properties={"text-align"},
)
_RICH_CLEANER = nh3.Cleaner(
    tags=NARROW_HTML_TAGS | {"figcaption", "figure", "img"},
    clean_content_tags=CLEAN_CONTENT_TAGS - {"img"},
    attributes={
        **_NARROW_ATTRIBUTES,
        "figcaption": set(),
        "figure": {"style"},
        "img": {"alt", "src", "style", "title"},
    },
    attribute_filter=_filter_rich_attribute,
    strip_comments=True,
    link_rel="noopener noreferrer",
    tag_attribute_values=_TAG_ATTRIBUTE_VALUES,
    url_schemes=SAFE_LINK_SCHEMES,
    url_relative="pass_through",
    filter_style_properties=IMAGE_STYLE_PROPERTIES | {"text-align"},
)


def strip_tags[T](html_content: T, *, preserve_whitespace: bool = False) -> str | T:
    """Strip HTML tags, optionally retaining multiline text's whitespace."""
    if not isinstance(html_content, str):
        return html_content
    soup = BeautifulSoup(html_content, "html.parser")
    text = soup.get_text(separator=" ")
    return text if preserve_whitespace else re.sub(r"\s+", " ", text).strip()


def _canonicalize_task_item(soup, item):
    control = item.find(
        lambda tag: tag.name in {"label", "input"}
        and (
            "task-list-control" in tag.attrs.get("class", [])
            or tag.attrs.get("type") == "checkbox"
        ),
        recursive=False,
    )
    checkbox = control.find("input", attrs={"type": "checkbox"}) if control else None
    if checkbox is None and getattr(control, "name", None) == "input":
        checkbox = control
    checked = checkbox is not None and checkbox.has_attr("checked")

    if control is not None:
        control.extract()
    content = [child.extract() for child in list(item.contents)]

    item.clear()
    item.attrs = {
        "data-type": TASK_ITEM_TYPE,
        "data-checked": "true" if checked else "false",
    }
    for child in content:
        if isinstance(child, NavigableString) and not str(child).strip():
            continue
        item.append(child)


def _canonicalize_task_list(soup, task_list, items):
    task_list.name = "ul"
    task_list.attrs = {"data-type": TASK_LIST_TYPE}
    for item in items:
        _canonicalize_task_item(soup, item)


def _normalize_task_lists(content):
    soup = BeautifulSoup(content, "html.parser")
    task_lists = [
        tag
        for tag in soup.find_all(["ul", "ol"])
        if "task-list" in tag.attrs.get("class", [])
    ]

    for task_list in reversed(task_lists):
        if task_list.parent is None:
            continue
        items = task_list.find_all("li", recursive=False)
        kinds = ["task-list-item" in item.attrs.get("class", []) for item in items]
        if not any(kinds):
            task_list.attrs.pop("class", None)
            continue
        if all(kinds):
            _canonicalize_task_list(soup, task_list, items)
            continue

        groups = []
        for item, is_task in zip(items, kinds, strict=True):
            if not groups or groups[-1][0] != is_task:
                groups.append((is_task, []))
            groups[-1][1].append(item)

        original_name = task_list.name
        for is_task, grouped_items in groups:
            replacement = soup.new_tag("ul" if is_task else original_name)
            task_list.insert_before(replacement)
            for item in grouped_items:
                replacement.append(item.extract())
            if is_task:
                _canonicalize_task_list(soup, replacement, grouped_items)
        task_list.decompose()

    return str(soup)


def _collapse_flow_newlines(content):
    """Turn source wrapping into spaces without changing semantic hard breaks."""
    soup = BeautifulSoup(content, "html.parser")
    for node in list(soup.find_all(string=True)):
        parent = node.parent
        if parent is None or parent.name == "pre" or parent.find_parent("pre"):
            continue

        value = str(node)
        if "\n" not in value:
            continue
        if not value.strip():
            block_boundary = any(
                getattr(sibling, "name", None) in TASK_BLOCK_TAGS
                for sibling in (node.previous_sibling, node.next_sibling)
            )
            if parent.name in FLOW_TEXT_TAGS and not block_boundary:
                node.replace_with(" ")
            else:
                node.extract()
            continue

        previous = node.previous_sibling
        if getattr(previous, "name", None) == "br":
            value = re.sub(r"^[ \t]*\n[ \t]*", "", value, count=1)
        value = re.sub(r"[ \t]*\n[ \t]*", " ", value)
        node.replace_with(value)
    return str(soup)


def _prepare_canonical_task_lists(content):
    """Reduce only exact task-list ancestry to semantic list state."""
    soup = BeautifulSoup(content, "html.parser")
    for task_list in soup.find_all("ul", attrs={"data-type": TASK_LIST_TYPE}):
        element_children = task_list.find_all(recursive=False)
        items = [child for child in element_children if child.name == "li"]
        valid = bool(items) and len(items) == len(element_children) and all(
            item.get("data-type") == TASK_ITEM_TYPE for item in items
        )
        if not valid:
            task_list.attrs = {}
            for item in items:
                item.attrs = {}
            continue

        task_list.attrs = {"data-type": TASK_LIST_TYPE}
        for item in items:
            checked = str(item.get("data-checked", "false")).lower() == "true"
            wrapper = item.find("div", recursive=False)
            if wrapper is not None:
                content_nodes = [child.extract() for child in list(wrapper.contents)]
            else:
                label = item.find("label", recursive=False)
                if label is not None:
                    label.extract()
                content_nodes = [child.extract() for child in list(item.contents)]
            item.clear()
            item.attrs = {
                "data-type": TASK_ITEM_TYPE,
                "data-checked": "true" if checked else "false",
            }
            for child in content_nodes:
                if isinstance(child, NavigableString) and not str(child).strip():
                    continue
                item.append(child)
    return str(soup)


def _rebuild_task_item(soup, item):
    """Rebuild fixed inert editor scaffolding from validated semantic state."""
    checked = item.get("data-checked") == "true"
    content = [child.extract() for child in list(item.contents)]

    label = soup.new_tag("label")
    checkbox = soup.new_tag("input")
    checkbox.attrs = {"type": "checkbox", "disabled": ""}
    if checked:
        checkbox.attrs["checked"] = ""
    label.append(checkbox)
    label.append(soup.new_tag("span"))

    wrapper = soup.new_tag("div")
    paragraph = None

    def flush_paragraph():
        nonlocal paragraph
        if paragraph is not None:
            wrapper.append(paragraph)
            paragraph = None

    for child in content:
        if isinstance(child, NavigableString) and not str(child).strip():
            continue
        if getattr(child, "name", None) in TASK_BLOCK_TAGS:
            flush_paragraph()
            wrapper.append(child)
            continue
        current_paragraph = soup.new_tag("p") if paragraph is None else paragraph
        paragraph = current_paragraph
        if not current_paragraph.contents and isinstance(child, NavigableString):
            child = NavigableString(str(child).lstrip())
        current_paragraph.append(child)
    flush_paragraph()

    first_content = next(
        (
            child
            for child in wrapper.contents
            if not isinstance(child, NavigableString) or str(child).strip()
        ),
        None,
    )
    if getattr(first_content, "name", None) != "p":
        wrapper.insert(0, soup.new_tag("p"))

    item.clear()
    item.attrs = {
        "data-type": TASK_ITEM_TYPE,
        "data-checked": "true" if checked else "false",
    }
    item.append(label)
    item.append(wrapper)


def _is_internal_href(href: object) -> bool:
    if not isinstance(href, str):
        return False
    value = href.strip()
    return value.startswith(("/", "#", "?")) and not value.startswith("//")


def _finalize_clean_html(content):
    """Canonicalize links and rebuild task controls after nh3 cleaning."""
    soup = BeautifulSoup(content, "html.parser")
    for link in soup.find_all("a"):
        href = link.get("href")
        if href and not _is_internal_href(href):
            link.attrs["target"] = "_blank"
            link.attrs["rel"] = "noopener noreferrer"
        else:
            link.attrs.pop("target", None)
            link.attrs.pop("rel", None)

    valid_task_items = set()
    valid_task_lists = set()
    task_lists = soup.find_all("ul", attrs={"data-type": TASK_LIST_TYPE})
    for task_list in reversed(task_lists):
        element_children = task_list.find_all(recursive=False)
        items = [child for child in element_children if child.name == "li"]
        if not items or len(items) != len(element_children) or any(
            item.get("data-type") != TASK_ITEM_TYPE
            or item.get("data-checked") not in {"true", "false"}
            for item in items
        ):
            task_list.attrs = {}
            continue
        valid_task_lists.add(id(task_list))
        for item in items:
            _rebuild_task_item(soup, item)
            valid_task_items.add(id(item))

    for task_list in soup.find_all("ul"):
        if id(task_list) not in valid_task_lists:
            task_list.attrs = {}
    for item in soup.find_all("li"):
        if id(item) not in valid_task_items:
            item.attrs = {}

    for aside in soup.find_all("aside"):
        if aside.get("data-type") == CALLOUT_TYPE:
            kind = aside.get("data-callout")
            aside.attrs = {
                "data-type": CALLOUT_TYPE,
                "data-callout": kind if kind in CALLOUT_KINDS else "note",
            }
        else:
            aside.attrs = {}

    valid_summaries = set()
    for details in soup.find_all("details"):
        details.attrs = {"open": ""} if details.has_attr("open") else {}
        summaries = details.find_all("summary", recursive=False)
        if summaries:
            primary = summaries[0]
            primary.attrs = {}
            valid_summaries.add(id(primary))
            for heading in list(primary.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])):
                heading.unwrap()
            if details.contents and details.contents[0] is not primary:
                details.insert(0, primary.extract())
            for extra in summaries[1:]:
                extra.unwrap()
        else:
            summary = soup.new_tag("summary")
            details.insert(0, summary)
            valid_summaries.add(id(summary))

    for summary in list(soup.find_all("summary")):
        if id(summary) not in valid_summaries:
            summary.unwrap()

    for code in soup.find_all("code"):
        if code.parent is None or code.parent.name != "pre":
            code.attrs.pop("class", None)
            continue
        raw_classes = code.get("class")
        class_text = (
            " ".join(raw_classes) if isinstance(raw_classes, list) else raw_classes
        )
        canonical_class = _canonical_code_language_class(class_text)
        if canonical_class:
            code.attrs["class"] = canonical_class
        else:
            code.attrs.pop("class", None)

    valid_figcaptions = set()
    for figure in list(soup.find_all("figure")):
        img = figure.find("img", recursive=False)
        caption = figure.find("figcaption", recursive=False)
        caption_text = _bounded_caption_text(caption)
        if img is None or caption is None or not caption_text:
            if caption is not None:
                caption.decompose()
            figure.unwrap()
            continue
        style = _canonical_image_style(figure.get("style"))
        figure.attrs = {"data-type": IMAGE_FIGURE_TYPE}
        if style:
            figure.attrs["style"] = style
        caption.attrs = {}
        caption.clear()
        caption.append(caption_text)
        valid_figcaptions.add(id(caption))

    for figcaption in list(soup.find_all("figcaption")):
        if id(figcaption) not in valid_figcaptions:
            figcaption.unwrap()
    return str(soup)


def _canonical_image_style(value):
    if not isinstance(value, str) or not value.strip():
        return None
    declarations = {}
    for declaration in value.split(";"):
        if ":" not in declaration:
            continue
        name, raw_value = declaration.split(":", 1)
        declarations[name.strip().lower()] = raw_value.strip().lower()

    width_match = re.fullmatch(r"(\d{1,3})(?:\.0+)?%", declarations.get("width", ""))
    width = int(width_match.group(1)) if width_match else 100
    width = min(100, max(10, width))
    float_value = declarations.get("float", "none")
    if float_value not in {"left", "right", "none"}:
        float_value = "none"

    styles = [f"width: {width}%", "display: block"]
    if float_value in {"left", "right"}:
        styles.extend(
            [
                f"float: {float_value}",
                (
                    "margin: 0 1em 1em 0"
                    if float_value == "left"
                    else "margin: 0 0 1em 1em"
                ),
            ]
        )
    else:
        styles.append("float: none")
        margin_left = declarations.get("margin-left")
        margin_right = declarations.get("margin-right")
        if margin_left == "auto" and margin_right != "auto":
            styles.extend(["margin-left: auto", "margin-right: 0"])
        elif margin_right == "auto" and margin_left != "auto":
            styles.extend(["margin-right: auto", "margin-left: 0"])
        else:
            styles.extend(["margin-left: auto", "margin-right: auto"])
    return "; ".join(styles)


def _same_resource_url(source, target):
    source_url = urlsplit(str(source or ""))
    target_url = urlsplit(str(target or ""))
    if not source_url.path or source_url.path != target_url.path:
        return False
    source_web = source_url.scheme in {"", "http", "https"}
    target_web = target_url.scheme in {"", "http", "https"}
    if not source_web or not target_web:
        return (
            source_url.scheme == target_url.scheme
            and not source_url.netloc
            and not target_url.netloc
            and not source_url.query
            and not target_url.query
            and not source_url.fragment
            and not target_url.fragment
        )
    if source_url.netloc or target_url.netloc:
        return bool(source_url.netloc and source_url.netloc == target_url.netloc)
    return True


def _resolve_image_source(src, image_sources):
    for original, rewritten in image_sources:
        if _same_resource_url(src, original):
            return rewritten
    return None


def _is_sole_in_paragraph(node):
    parent = node.parent
    return (
        parent is not None
        and parent.name == "p"
        and not parent.attrs
        and all(
            child is node
            or (isinstance(child, NavigableString) and not str(child).strip())
            for child in parent.contents
        )
    )


def _bounded_plain_attribute(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"[\x00-\x1f\x7f]", "", value).strip()
    return value[:MAX_IMAGE_TEXT_ATTRIBUTE] or None


def _bounded_caption_text(node):
    if node is None:
        return None
    normalized = re.sub(r"\s+", " ", node.get_text(" ", strip=True))
    return _bounded_plain_attribute(normalized)


def _prepare_owned_images(content, image_sources):
    soup = BeautifulSoup(content, "html.parser")
    sources = list(image_sources or [])
    figures_with_images = {
        id(figure) for figure in soup.find_all("figure") if figure.find("img")
    }
    for image in list(soup.find_all("img")):
        match = next(
            (
                rewritten
                for original, rewritten in sources
                if _same_resource_url(image.get("src"), original)
            ),
            None,
        )
        if not match:
            image.decompose()
            continue
        attrs = {"src": match}
        for name in ("alt", "title"):
            if value := _bounded_plain_attribute(image.get(name)):
                attrs[name] = value
        if style := _canonical_image_style(image.get("style")):
            attrs["style"] = style
        image.attrs = attrs

    for figure in reversed(soup.find_all("figure")):
        if figure.parent is None:
            continue
        images = figure.find_all("img")
        if not images:
            if id(figure) in figures_with_images:
                figure.decompose()
            else:
                for caption in list(figure.find_all("figcaption")):
                    caption.unwrap()
                figure.unwrap()
            continue

        primary = images[0]
        raw_caption = figure.find("figcaption")
        caption_text = _bounded_caption_text(raw_caption)
        layout_style = _canonical_image_style(
            figure.get("style")
        ) or _canonical_image_style(primary.get("style"))

        if not caption_text:
            if layout_style:
                primary.attrs["style"] = layout_style
            for caption in list(figure.find_all("figcaption")):
                caption.decompose()
            figure.unwrap()
            continue

        primary.extract()
        for caption in list(figure.find_all("figcaption")):
            caption.decompose()
        stray_children = [
            child.extract()
            for child in list(figure.contents)
            if not isinstance(child, NavigableString) or str(child).strip()
        ]
        for child in reversed(stray_children):
            figure.insert_after(child)

        figure.clear()
        figure.attrs = {"data-type": IMAGE_FIGURE_TYPE}
        if layout_style:
            figure.attrs["style"] = layout_style
        primary.attrs.pop("style", None)
        figcaption = soup.new_tag("figcaption")
        figcaption.append(caption_text)
        figure.append(primary)
        figure.append(figcaption)
    return str(soup)


def _retain_original_images(
    content,
    original_html,
    *,
    image_sources=None,
    caption_from_title: bool = False,
):
    """Keep existing image layout and captions when Markdown rewrites surrounding text."""
    originals = (
        BeautifulSoup(original_html, "html.parser").find_all("img")
        if original_html
        else []
    )
    sources = list(image_sources or [])
    soup = BeautifulSoup(content, "html.parser")
    for image in list(soup.find_all("img")):
        raw_src = image.get("src")
        resolved_src = _resolve_image_source(raw_src, sources) if sources else None
        matched_original = None
        for index, original in enumerate(originals):
            orig_src = original.get("src")
            if _same_resource_url(raw_src, orig_src) or (
                resolved_src is not None
                and _same_resource_url(resolved_src, orig_src)
            ):
                # Repeated uses of one image can have different layouts.
                matched_original = originals.pop(index)
                break

        if not caption_from_title:
            if matched_original is None:
                continue
            image.attrs = dict(matched_original.attrs)
            orig_parent = matched_original.parent
            if orig_parent is not None and orig_parent.name == "figure":
                orig_caption = orig_parent.find("figcaption")
                caption_text = _bounded_caption_text(orig_caption)
                if caption_text and (
                    image.parent is None or image.parent.name != "figure"
                ):
                    figure = soup.new_tag("figure")
                    figure.attrs = dict(orig_parent.attrs)
                    figcaption = soup.new_tag("figcaption")
                    figcaption.append(caption_text)
                    parent = image.parent
                    if _is_sole_in_paragraph(image) and parent is not None:
                        parent.insert_before(figure)
                        figure.append(image.extract())
                        figure.append(figcaption)
                        parent.decompose()
                    else:
                        image.replace_with(figure)
                        figure.append(image)
                        figure.append(figcaption)
            continue

        orig_parent = matched_original.parent if matched_original is not None else None
        raw_layout_style = None
        if matched_original is not None:
            raw_layout_style = (
                orig_parent.get("style")
                if orig_parent is not None and orig_parent.name == "figure"
                else None
            ) or matched_original.get("style")
        else:
            raw_layout_style = (
                image.parent.get("style")
                if image.parent is not None and image.parent.name == "figure"
                else None
            ) or image.get("style")
        layout_style = _canonical_image_style(raw_layout_style)

        if image.parent is not None and image.parent.name == "figure":
            if layout_style and not image.parent.get("style"):
                image.parent.attrs["style"] = layout_style
            continue

        caption_text = _bounded_plain_attribute(image.get("title"))
        image.attrs.pop("title", None)
        alt_text = _bounded_plain_attribute(image.get("alt"))
        if alt_text:
            image.attrs["alt"] = alt_text
        else:
            image.attrs.pop("alt", None)

        parent = image.parent
        if caption_text:
            image.attrs.pop("style", None)
            figure = soup.new_tag("figure")
            figure.attrs = {"data-type": IMAGE_FIGURE_TYPE}
            if layout_style:
                figure.attrs["style"] = layout_style
            figcaption = soup.new_tag("figcaption")
            figcaption.append(caption_text)
            if _is_sole_in_paragraph(image) and parent is not None:
                parent.insert_before(figure)
                figure.append(image.extract())
                figure.append(figcaption)
                parent.decompose()
            else:
                image.replace_with(figure)
                figure.append(image)
                figure.append(figcaption)
        else:
            if layout_style:
                image.attrs["style"] = layout_style
            else:
                image.attrs.pop("style", None)
            if _is_sole_in_paragraph(image) and parent is not None:
                parent.unwrap()
    return str(soup)


def sanitize_html(content: object) -> SafeHTML:
    """Apply the narrow semantic HTML policy used by Markdown and files."""
    if not isinstance(content, str) or not content:
        return _stamp_safe_html("")
    reduced = _prepare_canonical_task_lists(content)
    return _stamp_safe_html(_finalize_clean_html(_NARROW_CLEANER.clean(reduced)))


def sanitize_form_content_html(content: object, form: Form | FormHistory, field_id: str) -> SafeHTML:
    """Apply the form-content policy and retain only this field's owned images."""
    if not isinstance(content, str) or not content:
        return _stamp_safe_html("")
    image_sources = []
    prefix = f"image_{field_id}_"
    for name, definition in getattr(form, "assets", {}).items():
        if not name.startswith(prefix) or definition.get("type") != "image":
            continue
        asset = form.get_asset(name)
        if asset and (url := getattr(asset, "url", None)):
            image_sources.append((url, url))
    prepared = _prepare_owned_images(content, image_sources)
    reduced = _prepare_canonical_task_lists(prepared)
    return _stamp_safe_html(_finalize_clean_html(_RICH_CLEANER.clean(reduced)))


def _heading_slug(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug[:64].strip("-") or "section"


def public_toc_headings(soup: BeautifulSoup) -> list:
    """Return top-level H1–H3 tags eligible for public anchors and ToC.

    Omits a sole opening ``<h1>`` title when lower-level headings provide the
    section outline, while retaining ``<h1>`` headings whenever a document uses
    multiple ``<h1>`` sections, has only ``<h1>`` headings, or places an
    ``<h1>`` after another heading.
    """
    candidates = [
        tag
        for tag in soup.find_all(["h1", "h2", "h3"])
        if tag.find_parent("details") is None
        and " ".join(tag.get_text(" ", strip=True).split())
    ]
    if not candidates:
        return []
    h1_tags = [tag for tag in candidates if tag.name == "h1"]
    if len(h1_tags) == 1 and candidates[0] is h1_tags[0] and len(candidates) > 1:
        return candidates[1:]
    return candidates


def _add_public_heading_anchors(content: str) -> str:
    """Stamp deterministic, non-reserved anchor IDs onto public ToC headings."""
    if not content or (
        "<h1" not in content and "<h2" not in content and "<h3" not in content
    ):
        return content
    soup = BeautifulSoup(content, "html.parser")
    used_ids: set[str] = set(_RESERVED_HEADING_IDS)
    mutated = False
    for tag in public_toc_headings(soup):
        text = " ".join(tag.get_text(" ", strip=True).split())
        base_slug = _heading_slug(text)
        candidate = base_slug
        counter = 2
        while candidate in used_ids:
            candidate = f"{base_slug}-{counter}"
            counter += 1
        used_ids.add(candidate)
        tag["id"] = candidate
        mutated = True
    return str(soup) if mutated else content


def sanitize_public_document_html(
    content: object,
    image_sources: Iterable[tuple[str, str]],
    *,
    heading_anchors: bool = False,
) -> SafeHTML:
    """Apply the anonymous public-document policy to transformed editor HTML."""
    if not isinstance(content, str) or not content:
        return _stamp_safe_html("")
    prepared = _prepare_owned_images(content, image_sources)
    reduced = _prepare_canonical_task_lists(prepared)
    finalized = _finalize_clean_html(_RICH_CLEANER.clean(reduced))
    if heading_anchors:
        finalized = _add_public_heading_anchors(finalized)
    return _stamp_safe_html(finalized)


class _CalloutBlockProcessor(BlockProcessor):
    """Parse GitHub-style `[!NOTE]`, `[!TIP]`, and `[!WARNING]` alert blocks."""

    def _split_block(self, block: str) -> tuple[str, str, list[str]] | None:
        match = _QUOTE_LINE_PATTERN.search(block)
        if not match:
            return None
        before = block[:match.start()]
        quote_start = match.start() + (1 if block[match.start():match.start() + 1] == "\n" else 0)
        lines = block[quote_start:].split("\n")
        cleaned: list[str] = []
        for line in lines:
            if line.strip() == ">":
                cleaned.append("")
            else:
                line_match = _QUOTE_PREFIX_PATTERN.match(line)
                cleaned.append(line_match.group(1) if line_match else line)
        if not cleaned:
            return None
        marker = CALLOUT_MARKER_PATTERN.match(cleaned[0])
        if not marker or not any(line.strip() for line in cleaned[1:]):
            return None
        return before, marker.group(1).lower(), cleaned[1:]

    def test(self, parent: etree.Element, block: str) -> bool:
        return (
            self._split_block(block) is not None
            and not markdown_util.nearing_recursion_limit()
        )

    def run(self, parent: etree.Element, blocks: list[str]) -> bool:
        block = blocks.pop(0)
        split = self._split_block(block)
        if split is None:
            blocks.insert(0, block)
            return False
        before, kind, body_lines = split
        if before.strip():
            self.parser.parseBlocks(parent, [before])
        aside = etree.SubElement(
            parent,
            "aside",
            {"data-type": CALLOUT_TYPE, "data-callout": kind},
        )
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
        for prep_name in ("fenced_code_block", "html_block"):
            if prep_name in self.parser.md.preprocessors:
                body_lines = self.parser.md.preprocessors[prep_name].run(body_lines)
        body = "\n".join(body_lines).strip("\n")
        if body:
            self.parser.state.set("blockquote")
            self.parser.parseChunk(aside, body)
            self.parser.state.reset()
        return True


class _DetailsHTMLExtractor(md_in_html.HTMLExtractorExtra):
    """Enable inner Markdown inside `<details>` and its `<summary>` automatically."""

    def get_state(
        self, tag: str, attrs: Mapping[str, str]
    ) -> Literal["block", "span", "off", None]:
        if (
            tag == "details"
            or (tag == "summary" and "details" in self.mdstack)
        ) and "markdown" not in attrs:
            attrs = {**attrs, "markdown": "1"}
        return super().get_state(tag, attrs)


class _DetailsHtmlBlockPreprocessor(md_in_html.HtmlBlockPreprocessor):
    """Extract HTML blocks using `_DetailsHTMLExtractor`."""

    def run(self, lines: list[str]) -> list[str]:
        assert self.md is not None
        source = "\n".join(lines)
        parser = _DetailsHTMLExtractor(self.md)
        parser.feed(source)
        parser.close()
        return "".join(parser.cleandoc).split("\n")


class _RichBlocksExtension(md_in_html.MarkdownInHtmlExtension):
    """Register GFM alert callouts and Markdown-inside-`<details>` support."""

    def extendMarkdown(self, md: markdown.Markdown) -> None:
        super().extendMarkdown(md)
        md.preprocessors.register(_DetailsHtmlBlockPreprocessor(md), "html_block", 20)
        md.parser.blockprocessors.register(
            _CalloutBlockProcessor(md.parser), "callout", 25
        )


_MARKDOWN_LOCAL = threading.local()


def _markdown_converter(*, attr_list: bool) -> markdown.Markdown:
    key = "attr_list" if attr_list else "default"
    converter = getattr(_MARKDOWN_LOCAL, key, None)
    if converter is None:
        extensions: list[str | markdown.Extension] = [
            "fenced_code",
            "sane_lists",
            "tables",
            "pymdownx.tasklist",
            "pymdownx.tilde",
            _RichBlocksExtension(),
        ]
        if attr_list:
            extensions.append("attr_list")
        converter = markdown.Markdown(
            extensions=extensions,
            extension_configs={
                "pymdownx.tasklist": {
                    "custom_checkbox": True,
                    "clickable_checkbox": False,
                },
                "pymdownx.tilde": {"subscript": False},
            },
        )
        setattr(_MARKDOWN_LOCAL, key, converter)
    converter.reset()
    return converter


def extract_markdown_images(text: object) -> list[dict[str, str]]:
    """Return rendered `<img>` attributes from Markdown without matching code blocks."""
    if not isinstance(text, str) or not text.strip():
        return []
    if text.lstrip().startswith("<") and HTML_FRAGMENT_PATTERN.search(text):
        text = textwrap.dedent(text).strip()
    converter = _markdown_converter(attr_list=False)
    soup = BeautifulSoup(converter.convert(text), "html.parser")
    images: list[dict[str, str]] = []
    for image in soup.find_all("img"):
        raw_src = image.get("src")
        src = str(raw_src).strip() if raw_src is not None else ""
        raw_alt = image.get("alt")
        alt = str(raw_alt).strip() if isinstance(raw_alt, str) else ""
        raw_title = image.get("title")
        title = str(raw_title).strip() if isinstance(raw_title, str) else ""
        images.append({"src": src, "alt": alt, "title": title})
    return images


def render_markdown(
    text: object,
    *,
    image_sources: Iterable[tuple[str, str]] | None = None,
    original_html: str | None = None,
    caption_from_title: bool = False,
) -> SafeHTML:
    """Render Markdown safely, optionally retaining images from existing content."""
    if not isinstance(text, str):
        return _stamp_safe_html("")
    if text.lstrip().startswith("<") and HTML_FRAGMENT_PATTERN.search(text):
        text = textwrap.dedent(text).strip()
    converter = _markdown_converter(attr_list=image_sources is not None)
    normalized = _normalize_task_lists(converter.convert(text))
    if image_sources is not None:
        source_pairs = list(image_sources)
        if original_html or caption_from_title:
            normalized = _retain_original_images(
                normalized,
                original_html or "",
                image_sources=source_pairs,
                caption_from_title=caption_from_title,
            )
        # Browser-local image identities are not general allowed URL schemes.
        # Carry only explicitly supplied identities through the rich sanitizer
        # using inert relative placeholders, then restore their draft tokens.
        sources, local_sources = [], {}
        for original, rewritten in source_pairs:
            if re.fullmatch(r"draft-image:[A-Za-z0-9_-]{1,100}", str(rewritten)):
                placeholder = f"/__builder_draft_image__/{rewritten.split(':', 1)[1]}"
                local_sources[placeholder] = rewritten
                sources.append((original, placeholder))
            else:
                sources.append((original, rewritten))
        rendered = str(sanitize_public_document_html(
            _collapse_flow_newlines(normalized), sources,
        ))
        for placeholder, original in local_sources.items():
            rendered = rendered.replace(f'src="{placeholder}"', f'src="{original}"')
        return _stamp_safe_html(rendered)
    return sanitize_html(_collapse_flow_newlines(normalized))


def htmlize(text: object, mimetype: str | None) -> SafeHTML:
    """Convert text content to sanitized HTML for its MIME type."""
    if mimetype == "text/html":
        return sanitize_html(text)
    if mimetype == "text/markdown":
        return render_markdown(text)
    if not isinstance(text, str):
        return _stamp_safe_html("")
    if mimetype in CODE_MIMETYPES:
        safe_mimetype = html_module.escape(str(mimetype), quote=True)
        escaped = html_module.escape(text)
        return _stamp_safe_html(
            f'<pre><code class="{safe_mimetype}">{escaped}</code></pre>'
        )
    if mimetype in TEXT_MIMETYPES.values() or isinstance(text, str):
        return _stamp_safe_html("\n".join(
            f"<p>{html_module.escape(line)}</p>"
            for line in text.split("\n")
            if line.strip()
        ))
    return _stamp_safe_html("")
