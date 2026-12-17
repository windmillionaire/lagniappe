"""Bounded Markdown for an editable Page, checked against the replacement renderer."""

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lagniappe.core.definitions.asset import ImageAsset

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag
from markdownify import MarkdownConverter

from lagniappe.core.tools.files.html import (
    CALLOUT_KINDS,
    CALLOUT_MARKER_PATTERN,
    CALLOUT_TYPE,
    IMAGE_FIGURE_TYPE,
    TASK_ITEM_TYPE,
    TASK_LIST_TYPE,
    _bounded_caption_text,
    _bounded_plain_attribute,
    _canonical_image_style,
    _same_resource_url,
    render_markdown,
    sanitize_html,
    sanitize_public_document_html,
)


MAX_EDIT_MARKDOWN_BYTES = 64 * 1024
DOC_IMAGE_PREFIX = "doc-image:"
DOC_IMAGE_TOKEN_PATTERN = re.compile(r"^doc-image:(image_[A-Za-z0-9_-]{1,100})$")
_BACKTICK_RUNS_PATTERN = re.compile(r"`+")
_PRE_LEADING_NL_PATTERN = re.compile(r"^[ \n]*\n")
_DEFAULT_MIN_WIDTH_STYLE_PATTERN = re.compile(r"^min-width:\s*\d+(?:\.\d+)?px;?$")


def owned_document_images(
    entity: object, *, field_id: str | None = None
) -> dict[str, str]:
    """Return `{asset_name: url}` for inline image assets owned by `entity`."""
    prefix = f"image_{field_id}_" if field_id else "image_"
    images: dict[str, str] = {}
    raw_assets = getattr(entity, "assets", None)
    if not isinstance(raw_assets, dict):
        return images
    get_asset = getattr(entity, "get_asset", None)
    if not callable(get_asset):
        return images
    for name, definition in raw_assets.items():
        if (
            not isinstance(name, str)
            or not name.startswith(prefix)
            or not isinstance(definition, dict)
            or definition.get("type") != "image"
        ):
            continue
        asset = get_asset(name)
        url = getattr(asset, "url", None) if asset is not None else None
        if isinstance(url, str) and url:
            images[name] = url
    return images


def owned_document_image_sources(
    owned_images: Mapping[str, str] | None,
) -> list[tuple[str, str]]:
    """Build `render_markdown(image_sources=...)` pairs for doc-image tokens and owned URLs."""
    if not owned_images:
        return []
    sources: list[tuple[str, str]] = []
    for name, url in owned_images.items():
        if name and url:
            sources.append((f"{DOC_IMAGE_PREFIX}{name}", url))
            sources.append((url, url))
    return sources


@dataclass(frozen=True)
class EmbeddedDocumentImage:
    """One owned image asset currently embedded in an entity's live document."""

    name: str
    token: str
    alt: str
    caption: str
    mimetype: str
    size: int | None
    asset: ImageAsset


def _owned_document_image_assets(
    entity: object, *, field_id: str | None = None
) -> dict[str, tuple[str, ImageAsset]]:
    prefix = f"image_{field_id}_" if field_id else "image_"
    images: dict[str, tuple[str, ImageAsset]] = {}
    raw_assets = getattr(entity, "assets", None)
    if not isinstance(raw_assets, dict):
        return images
    get_asset = getattr(entity, "get_asset", None)
    if not callable(get_asset):
        return images
    for name, definition in raw_assets.items():
        if (
            not isinstance(name, str)
            or not name.startswith(prefix)
            or not isinstance(definition, dict)
            or definition.get("type") != "image"
        ):
            continue
        asset = get_asset(name)
        url = getattr(asset, "url", None) if asset is not None else None
        if asset is not None and isinstance(url, str) and url:
            images[name] = (url, asset)
    return images


def embedded_document_images(
    entity: object,
    *,
    source_html: str | None = None,
) -> list[EmbeddedDocumentImage]:
    """Return unique owned image assets actually embedded in the live document, in order."""
    owned = _owned_document_image_assets(entity)
    if not owned:
        return []
    if source_html is None:
        properties = getattr(entity, "properties", None)
        document = getattr(properties, "document", None) if properties is not None else None
        raw_html = (
            getattr(document, "source_html", None)
            if document is not None
            else None
        )
        if not isinstance(raw_html, str) and document is not None:
            raw_html = getattr(document, "html", None)
        html = raw_html if isinstance(raw_html, str) else ""
    else:
        html = source_html
    if not html or "<img" not in html.casefold():
        return []

    soup = BeautifulSoup(html, "html.parser")
    seen: set[str] = set()
    embedded: list[EmbeddedDocumentImage] = []
    for img in soup.find_all("img"):
        src = img.get("src")
        if not src:
            continue
        matched_name: str | None = None
        matched_asset: ImageAsset | None = None
        for name, (url, asset) in owned.items():
            if _same_resource_url(src, url):
                matched_name = name
                matched_asset = asset
                break
        if matched_name is None or matched_asset is None or matched_name in seen:
            continue
        seen.add(matched_name)
        alt = _bounded_plain_attribute(img.get("alt")) or ""
        caption = ""
        parent = img.parent
        if isinstance(parent, Tag) and parent.name == "figure":
            caption = _bounded_caption_text(parent.find("figcaption", recursive=False)) or ""
        raw_size = getattr(matched_asset, "size", None)
        size = int(raw_size) if isinstance(raw_size, int) and not isinstance(raw_size, bool) else None
        mimetype = str(getattr(matched_asset, "content_type", None) or "image/jpeg")
        embedded.append(
            EmbeddedDocumentImage(
                name=matched_name,
                token=f"{DOC_IMAGE_PREFIX}{matched_name}",
                alt=alt,
                caption=caption,
                mimetype=mimetype,
                size=size,
                asset=matched_asset,
            )
        )
    return embedded


def document_image_summaries(
    entity: object,
    *,
    source_html: str | None = None,
) -> list[dict[str, object]]:
    """Return compact JSON-safe metadata for images currently embedded in a document."""
    summaries: list[dict[str, object]] = []
    for image in embedded_document_images(entity, source_html=source_html):
        entry: dict[str, object] = {
            "ref": image.token,
            "mimetype": image.mimetype,
        }
        if image.alt:
            entry["alt"] = image.alt
        if image.caption:
            entry["caption"] = image.caption
        if image.size is not None:
            entry["size"] = image.size
        summaries.append(entry)
    return summaries


def _format_markdown_image(alt: str, token: str, caption: str | None = None) -> str:
    safe_alt = alt.replace("\\", "\\\\").replace("[", r"\[").replace("]", r"\]")
    if not caption:
        return f"![{safe_alt}]({token})"
    if '"' not in caption:
        return f'![{safe_alt}]({token} "{caption}")'
    if "'" not in caption:
        return f"![{safe_alt}]({token} '{caption}')"
    escaped_caption = caption.replace('"', "&quot;")
    return f'![{safe_alt}]({token} "{escaped_caption}")'


def _adjacent_element(el: Tag, *, previous: bool) -> Tag | None:
    cursor = el.previous_sibling if previous else el.next_sibling
    while cursor is not None:
        if isinstance(cursor, Tag):
            return cursor
        if str(cursor).strip():
            return None
        cursor = cursor.previous_sibling if previous else cursor.next_sibling
    return None


def _is_opposite_unordered_list(first: Tag, second: Tag | None) -> bool:
    return (
        first.name == "ul"
        and second is not None
        and second.name == "ul"
        and (first.get("data-type") == TASK_LIST_TYPE)
        != (second.get("data-type") == TASK_LIST_TYPE)
    )


class _DocumentMarkdownConverter(MarkdownConverter):
    """Serialize Lagniappe editor HTML back into clean round-trippable Markdown."""

    def __init__(
        self,
        *,
        owned_images: Mapping[str, str] | None = None,
        use_asset_urls: bool = False,
        heading_style: str = "ATX",
        bullets: str = "-",
        code_language_callback=None,
    ) -> None:
        super().__init__(
            heading_style=heading_style,
            bullets=bullets,
            code_language_callback=code_language_callback,
        )
        self._owned_images = dict(owned_images or {})
        self._use_asset_urls = use_asset_urls

    def _doc_image_token(self, src: object) -> str | None:
        if not src or not self._owned_images:
            return None
        for name, url in self._owned_images.items():
            if _same_resource_url(src, url):
                return url if self._use_asset_urls else f"{DOC_IMAGE_PREFIX}{name}"
        return None

    def convert_img(self, el, text, parent_tags):
        if el.parent is not None and el.parent.name == "figure":
            return ""
        token = self._doc_image_token(el.get("src"))
        if not token:
            return ""
        alt = _bounded_plain_attribute(el.get("alt")) or ""
        rendered = _format_markdown_image(alt, token)
        if "_inline" in parent_tags:
            return rendered
        return f"\n\n{rendered}\n\n"

    def convert_figcaption(self, el, text, parent_tags):
        if el.parent is not None and el.parent.name == "figure":
            return ""
        return text

    def convert_figure(self, el, text, parent_tags):
        if "_inline" in parent_tags:
            return text
        img = el.find("img", recursive=False)
        if img is None:
            return text
        token = self._doc_image_token(img.get("src"))
        if not token:
            return ""
        alt = _bounded_plain_attribute(img.get("alt")) or ""
        caption = _bounded_caption_text(el.find("figcaption", recursive=False))
        return f"\n\n{_format_markdown_image(alt, token, caption)}\n\n"

    def convert_aside(self, el, text, parent_tags):
        if "_inline" in parent_tags or el.get("data-type") != CALLOUT_TYPE:
            return text
        body = (text or "").strip(" \t\r\n")
        if not body:
            return ""
        kind = str(el.get("data-callout") or "note").strip().lower()
        if kind not in CALLOUT_KINDS:
            kind = "note"
        lines = [f"> [!{kind.upper()}]"]
        for line in body.split("\n"):
            lines.append(f"> {line}" if line else ">")
        return "\n\n" + "\n".join(lines) + "\n\n"

    def convert_blockquote(self, el, text, parent_tags):
        body = (text or "").strip(" \t\r\n")
        if "_inline" in parent_tags:
            return f" {body} "
        if not body:
            return "\n"
        lines = body.split("\n")
        if CALLOUT_MARKER_PATTERN.match(lines[0]):
            lines[0] = lines[0].replace("[!", r"\[!", 1)
        quoted = "\n".join(f"> {line}" if line else ">" for line in lines)
        return f"\n{quoted}\n\n"

    def convert_summary(self, el, text, parent_tags):
        summary = re.sub(r"\s+", " ", (text or "").strip())
        return f"<summary>{summary}</summary>\n\n"

    def convert_details(self, el, text, parent_tags):
        if "_inline" in parent_tags:
            return text
        open_attr = " open" if el.has_attr("open") else ""
        inner = (text or "").strip("\n")
        return f"\n\n<details{open_attr}>\n{inner}\n</details>\n\n"

    def convert_p(self, el, text, parent_tags):
        stripped = (text or "").strip(" \t\r\n")
        if "_inline" in parent_tags:
            return f" {stripped} "
        if not stripped:
            return ""
        next_sibling = _adjacent_element(el, previous=False)
        if next_sibling is not None and next_sibling.name in {"ul", "ol"}:
            parent = el.parent
            in_list_item = parent is not None and (
                parent.name == "li"
                or (
                    parent.name == "div"
                    and parent.parent is not None
                    and parent.parent.name == "li"
                    and parent.parent.get("data-type") == TASK_ITEM_TYPE
                )
            )
            if in_list_item:
                return f"\n\n{stripped}\n"
        return f"\n\n{stripped}\n\n"

    def convert_list(self, el, text, parent_tags):
        if "li" in parent_tags:
            return "\n" + text.rstrip()
        prev_sibling = _adjacent_element(el, previous=True)
        next_sibling = _adjacent_element(el, previous=False)
        leading = "\n" if _is_opposite_unordered_list(el, prev_sibling) else "\n\n"
        if _is_opposite_unordered_list(el, next_sibling):
            trailing = "\n"
        elif next_sibling is not None and next_sibling.name not in {"ul", "ol"}:
            trailing = "\n\n"
        else:
            trailing = "\n"
        return leading + text.rstrip("\n") + trailing

    convert_ul = convert_list
    convert_ol = convert_list

    def convert_li(self, el, text, parent_tags):
        text = (text or "").strip()
        if not text:
            return "\n"
        parent = el.parent
        is_task = (
            el.get("data-type") == TASK_ITEM_TYPE
            and parent is not None
            and parent.name == "ul"
            and parent.get("data-type") == TASK_LIST_TYPE
        )
        if is_task:
            bullet = "- [x] " if el.get("data-checked") == "true" else "- [ ] "
        elif parent is not None and parent.name == "ol":
            raw_start = parent.get("start")
            start = int(raw_start) if raw_start and str(raw_start).isnumeric() else 1
            bullet = f"{start + len(el.find_previous_siblings('li'))}. "
        else:
            bullet = "- "
        lines = text.split("\n")
        indented = [bullet + lines[0]]
        for line in lines[1:]:
            indented.append("    " + line if line else "")
        return "\n".join(indented) + "\n"

    def convert_pre(self, el, text, parent_tags):
        if not text:
            return ""
        code_language = _code_language(el)
        body = _PRE_LEADING_NL_PATTERN.sub("", text).rstrip(" \n")
        max_ticks = max(
            (len(match) for match in _BACKTICK_RUNS_PATTERN.findall(body)),
            default=0,
        )
        fence = "`" * max(3, max_ticks + 1)
        return f"\n\n{fence}{code_language}\n{body}\n{fence}\n\n"


def _structure(
    source: str, *, owned_images: Mapping[str, str] | None = None
) -> BeautifulSoup:
    tree = BeautifulSoup(source, "html.parser")
    # Layout whitespace between blocks is insignificant. Preserve whitespace in
    # prose and code, where stripping it could join words or change samples.
    for text in tree.find_all(string=True):
        parent = text.parent
        if (
            parent
            and parent.name
            in {
                "[document]",
                "table",
                "thead",
                "tbody",
                "tr",
                "ol",
                "ul",
                "blockquote",
                "aside",
                "details",
                "figure",
            }
            and not text.strip()
        ):
            text.extract()
    for strike in tree.find_all(["s", "strike"]):
        # TipTap serializes strikethrough as <s>, while Markdown renders <del>.
        if not strike.attrs:
            strike.name = "del"
    for wrapper in list(tree.find_all("div", class_="tableWrapper")):
        # TipTap wraps tables in <div class="tableWrapper"> when renderWrapper is enabled.
        wrapper_children = _nonblank_children(wrapper)
        if (
            wrapper.attrs == {"class": ["tableWrapper"]}
            and len(wrapper_children) == 1
            and isinstance(wrapper_children[0], Tag)
            and wrapper_children[0].name == "table"
        ):
            wrapper.unwrap()
    for table in tree.find_all("table"):
        if table.get("class") == ["editor-table"]:
            del table.attrs["class"]
        style = table.get("style")
        if isinstance(style, str) and _DEFAULT_MIN_WIDTH_STYLE_PATTERN.fullmatch(
            style.strip()
        ):
            del table.attrs["style"]
        colgroup = table.find("colgroup", recursive=False)
        if isinstance(colgroup, Tag) and not colgroup.attrs:
            cols = _nonblank_children(colgroup)
            if all(
                isinstance(col, Tag)
                and col.name == "col"
                and (
                    not col.attrs
                    or (
                        set(col.attrs) == {"style"}
                        and isinstance(col.get("style"), str)
                        and bool(
                            _DEFAULT_MIN_WIDTH_STYLE_PATTERN.fullmatch(
                                str(col.get("style")).strip()
                            )
                        )
                    )
                )
                for col in cols
            ):
                colgroup.decompose()
        if table.find("thead", recursive=False) is None:
            tbody = table.find("tbody", recursive=False)
            if isinstance(tbody, Tag):
                rows = tbody.find_all("tr", recursive=False)
                if rows:
                    first_cells = rows[0].find_all(["th", "td"], recursive=False)
                    if first_cells and all(cell.name == "th" for cell in first_cells):
                        thead = tree.new_tag("thead")
                        thead.append(rows[0].extract())
                        tbody.insert_before(thead)
                        if not tbody.find_all("tr", recursive=False):
                            tbody.decompose()
    for link in tree.find_all("a", href=True):
        # The shared renderer and TipTap Link extension supply these link policies.
        if set(link.get_attribute_list("rel")) in (
            {"noopener", "noreferrer"},
            {"noopener", "noreferrer", "nofollow"},
        ):
            del link.attrs["rel"]
        if link.get("target") == "_blank":
            del link.attrs["target"]
    for item in tree.find_all("li", attrs={"data-type": TASK_ITEM_TYPE}):
        # TipTap renders `<input type="checkbox" [checked="checked"]>`, while
        # sanitize_html rebuilds `<input disabled="" type="checkbox" [checked=""]>`.
        label = item.find("label", recursive=False)
        checkbox = (
            label.find("input", recursive=False) if isinstance(label, Tag) else None
        )
        if (
            isinstance(checkbox, Tag)
            and checkbox.get("type") == "checkbox"
            and set(checkbox.attrs) <= {"type", "disabled", "checked"}
        ):
            checked = checkbox.has_attr("checked")
            checkbox.attrs = (
                {"type": "checkbox", "disabled": "", "checked": ""}
                if checked
                else {"type": "checkbox", "disabled": ""}
            )
    for pre in tree.find_all("pre"):
        # Fenced Markdown blocks include one trailing newline inside <code>,
        # whereas TipTap omits it; both render identically in ProseMirror/HTML.
        code = pre.find("code", recursive=False)
        if code is not None and len(code.contents) == 1 and isinstance(code.contents[0], str):
            value = str(code.contents[0])
            if value.endswith("\n") and not value.endswith("\n\n"):
                code.contents[0].replace_with(value[:-1])
    for cell in tree.find_all(["td", "th"]):
        # TipTap always wraps cell content in <p>; single-paragraph cells match
        # Markdown pipe table cells identically in the CRDT bridge.
        children = _nonblank_children(cell)
        if (
            len(children) == 1
            and isinstance(children[0], Tag)
            and children[0].name == "p"
            and not children[0].attrs
        ):
            children[0].unwrap()
    for item in tree.find_all("li"):
        if item.get("data-type") == TASK_ITEM_TYPE:
            continue
        # TipTap always wraps list item text in <p>; unwrap a sole leading <p>
        # (with only optional nested lists) so tight Markdown lists round-trip.
        children = _nonblank_children(item)
        if (
            children
            and isinstance(children[0], Tag)
            and children[0].name == "p"
            and not children[0].attrs
            and all(
                isinstance(child, Tag) and child.name in {"ul", "ol"}
                for child in children[1:]
            )
        ):
            children[0].unwrap()
    # Leading/trailing spaces at the edge of flow text blocks (common when
    # editing in TipTap) are visually insignificant in HTML and stripped by
    # Markdown serialization. Never touch <pre> or <code>.
    for block in tree.find_all(
        ["p", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th", "summary", "li"]
    ):
        if block.name == "li" and block.get("data-type") == TASK_ITEM_TYPE:
            continue
        if block.find_parent("pre") is not None:
            continue
        if block.contents and isinstance(block.contents[0], NavigableString):
            trimmed = str(block.contents[0]).lstrip()
            if trimmed:
                block.contents[0].replace_with(trimmed)
            else:
                block.contents[0].extract()
        inline_end = len(block.contents) - 1
        if block.name == "li":
            while inline_end >= 0:
                tail = block.contents[inline_end]
                if isinstance(tail, Tag) and tail.name in {"ul", "ol"}:
                    inline_end -= 1
                    continue
                break
        if inline_end >= 0 and isinstance(block.contents[inline_end], NavigableString):
            trimmed = str(block.contents[inline_end]).rstrip()
            if trimmed:
                block.contents[inline_end].replace_with(trimmed)
            else:
                block.contents[inline_end].extract()
    if owned_images:
        owned_urls = list(owned_images.values())
        for img in tree.find_all("img"):
            if img.get("class") == ["editor-image"]:
                del img.attrs["class"]
            src = img.get("src")
            for url in owned_urls:
                if _same_resource_url(src, url):
                    img.attrs["src"] = url
                    break
            alt = img.get("alt")
            if alt is not None:
                bounded_alt = _bounded_plain_attribute(alt)
                if bounded_alt:
                    img.attrs["alt"] = bounded_alt
                else:
                    del img.attrs["alt"]
            if (style := img.get("style")) and (
                canonical_style := _canonical_image_style(style)
            ):
                img.attrs["style"] = canonical_style
        for figure in tree.find_all("figure"):
            if figure.get("data-type") == IMAGE_FIGURE_TYPE:
                if (style := figure.get("style")) and (
                    canonical_style := _canonical_image_style(style)
                ):
                    figure.attrs["style"] = canonical_style
                caption = figure.find("figcaption", recursive=False)
                if isinstance(caption, Tag) and not caption.attrs:
                    caption_text = _bounded_caption_text(caption)
                    if caption_text:
                        caption.clear()
                        caption.append(caption_text)
        for paragraph in list(tree.find_all("p")):
            if paragraph.attrs:
                continue
            children = _nonblank_children(paragraph)
            if (
                len(children) == 1
                and isinstance(children[0], Tag)
                and children[0].name in {"img", "figure"}
            ):
                paragraph.unwrap()
    # TipTap leaves bare empty <p></p> paragraphs as cursor anchors after block
    # nodes (which also become interior after append_page_document runs).
    for paragraph in list(tree.find_all("p")):
        parent = paragraph.parent
        if (
            parent is not None
            and parent.name in {"[document]", "aside", "details", "blockquote"}
            and not paragraph.attrs
            and not paragraph.find(True)
            and not paragraph.get_text().strip()
        ):
            has_other_content = any(
                sibling is not paragraph
                and (
                    isinstance(sibling, Tag)
                    or (isinstance(sibling, NavigableString) and str(sibling).strip())
                )
                for sibling in parent.contents
            )
            if parent.name == "[document]" or has_other_content:
                paragraph.extract()
    return tree


def _nonblank_children(element: Tag) -> list[object]:
    return [
        child
        for child in element.contents
        if not (isinstance(child, str) and not child.strip())
    ]


def _code_language(element) -> str:
    code = element.find("code", recursive=False)
    if code is None:
        return ""
    classes = code.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    for token in classes:
        if isinstance(token, str) and token.lower().startswith("language-"):
            return token[9:].strip().lower()
    return ""


def _as_markdown(
    source: str, *, owned_images: Mapping[str, str] | None = None
) -> tuple[str, bool]:
    active_images = dict(owned_images) if owned_images else None
    image_sources = owned_document_image_sources(active_images)
    clean = (
        str(
            sanitize_public_document_html(
                source,
                [(url, url) for url in active_images.values() if url],
            )
        )
        if active_images
        else str(sanitize_html(source))
    )
    text = _DocumentMarkdownConverter(
        owned_images=active_images,
        heading_style="ATX",
        bullets="-",
        code_language_callback=_code_language,
    ).convert(clean).strip()
    tree = _structure(clean, owned_images=active_images)

    def _rerender(candidate: str) -> str:
        if active_images:
            return str(
                render_markdown(
                    candidate,
                    image_sources=image_sources,
                    original_html=clean,
                    caption_from_title=True,
                )
            )
        return str(render_markdown(candidate))

    round_trips = _structure(_rerender(text), owned_images=active_images) == tree
    if not round_trips:
        # Markdown permits HTML blocks, including merged table cells and
        # non-standard nesting that compact Markdown cannot express.
        text = clean
        round_trips = _structure(_rerender(text), owned_images=active_images) == tree
    complete = round_trips and _structure(source, owned_images=active_images) == tree
    return text, complete


def document_edit_projection(
    source: str | None,
    *,
    has_snapshot: bool,
    owned_images: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Return Markdown and indicate whether replacing the document would preserve its structure."""
    if not source:
        return {
            "page_document_markdown": "",
            "page_document_markdown_complete": not has_snapshot,
            "page_document_markdown_truncated": False,
        }

    # Bound the input as well as the projection. Never parse a fragment cut
    # through a tag or present a partial document as a replacement.
    if len(source.encode()) > 4 * MAX_EDIT_MARKDOWN_BYTES:
        return {
            "page_document_markdown": "",
            "page_document_markdown_complete": False,
            "page_document_markdown_truncated": True,
        }

    try:
        text, complete = _as_markdown(source, owned_images=owned_images)
    except RecursionError:
        # Deeply nested rich documents can exceed the Markdown parser's stack.
        return {
            "page_document_markdown": "",
            "page_document_markdown_complete": False,
            "page_document_markdown_truncated": True,
        }
    encoded = text.encode()
    truncated = len(encoded) > MAX_EDIT_MARKDOWN_BYTES
    return {
        "page_document_markdown": encoded[:MAX_EDIT_MARKDOWN_BYTES].decode(
            errors="ignore"
        ),
        "page_document_markdown_complete": complete and not truncated,
        "page_document_markdown_truncated": truncated,
    }
