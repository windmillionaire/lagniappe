"""Unit tests for security hardening changes."""

import json
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from markupsafe import Markup

from lagniappe.core.entities import Entities
from lagniappe.core.tools.files import constants as file_constants
from lagniappe.core.tools.files import html as file_html


@pytest.mark.unit
def test_htmlize_sanitizes_markdown_html():
    """Markdown rendering should strip active HTML and unsafe links."""
    content = """# Heading
<script>alert("xss")</script>
<a href="javascript:alert('bad')">Bad</a>
<a href="https://example.com">Good</a>"""

    html = file_html.htmlize(content, "text/markdown")

    assert "<script" not in html
    assert 'href="https://example.com"' in html
    assert 'rel="noopener noreferrer"' in html
    assert ">Bad<" in html
    assert BeautifulSoup(html, "html.parser").find("a", string="Bad").get("href") is None


@pytest.mark.unit
def test_htmlize_preserves_markdown_tables_and_sanitizes_cells():
    """Markdown tables should render while unsafe cell content is stripped."""
    content = """| Work | Link |
|---|---|
| Keep `response_mime_type` | <a href="https://example.com">Good</a> |
| Drop unsafe content | <a href="javascript:alert('bad')">Bad</a><img src=x onerror=alert('bad')> |
<script>alert("xss")</script>
"""

    html = file_html.htmlize(content, "text/markdown")

    assert "<table>" in html
    assert "<thead>" in html
    assert "<tbody>" in html
    assert "<th>Work</th>" in html
    assert "Keep <code>response_mime_type</code>" in html
    assert 'href="https://example.com"' in html
    assert 'rel="noopener noreferrer"' in html
    assert "<script" not in html
    assert "<img" not in html
    assert "javascript:" not in html
    # Markdown may escape rejected markup into harmless visible text.
    # Check executable attributes in the parsed document, not words in text.
    soup = BeautifulSoup(html, "html.parser")
    assert all(
        not attribute.lower().startswith("on")
        for tag in soup.find_all(True)
        for attribute in tag.attrs
    )


@pytest.mark.unit
def test_htmlize_sanitizes_text_html():
    """HTML previews should keep safe formatting and drop active content."""
    content = """
    <p>Hello <strong>world</strong></p>
    <iframe src="https://example.com/embed"></iframe>
    <img src="https://example.com/image.png" onerror="alert('xss')">
    <a href="mailto:test@example.com" onclick="alert('xss')">Mail</a>
    <table><tr><td colspan="2" rowspan="999">Cell</td></tr></table>
    """

    html = file_html.htmlize(content, "text/html")

    assert "<iframe" not in html
    assert "<img" not in html
    assert "onclick" not in html
    assert 'href="mailto:test@example.com"' in html
    assert 'colspan="2"' in html
    assert "rowspan" not in html
    assert BeautifulSoup(html, "html.parser").find("strong").get_text() == "world"


@pytest.mark.unit
def test_render_markdown_collapses_soft_wrapped_lines():
    """Soft source wraps should flow while explicit breaks stay meaningful."""
    content = (
        """A sentence that wraps
onto another source line.

- A bullet that wraps
onto another source line.

An explicit break."""
        + "  \nAfter the break."
    )

    html = file_html.render_markdown(content)
    soup = BeautifulSoup(html, "html.parser")

    assert len(soup.find_all("br")) == 1
    assert " ".join(soup.find("p").get_text().split()) == (
        "A sentence that wraps onto another source line."
    )
    assert "\n" not in soup.find("p").get_text()
    assert " ".join(soup.find("li").get_text().split()) == (
        "A bullet that wraps onto another source line."
    )
    assert "\n" not in soup.find("li").get_text()
    assert len(soup.find_all("p", recursive=False)) == 2
    explicit = soup.find_all("p", recursive=False)[1]
    assert explicit.find("br").next_sibling == "After the break."


@pytest.mark.unit
def test_render_markdown_preserves_code_block_newlines():
    """Whitespace normalization must not alter fenced code content."""
    html = file_html.render_markdown("```text\nfirst line\nsecond line\n```")
    soup = BeautifulSoup(html, "html.parser")

    assert soup.find("code").get_text() == "first line\nsecond line\n"


@pytest.mark.unit
@pytest.mark.parametrize("marker", ["-", "1."])
def test_render_markdown_keeps_loose_list_paragraphs_without_spacer_text(marker):
    html = file_html.render_markdown(
        f"{marker} **First**\n    *item.*\n\n"
        "    Another paragraph.\n\n    - Nested item\n\n"
        f"{marker} **Second** item."
    )
    soup = BeautifulSoup(html, "html.parser")
    first = soup.find("li")

    assert [child.name for child in first.contents] == ["p", "p", "ul"]
    assert first.p.get_text() == "First item."
    assert first.p.strong.get_text() == "First"
    assert first.p.em.get_text() == "item."
    assert first.find_all("p", recursive=False)[1].get_text() == "Another paragraph."
    assert first.ul.li.get_text() == "Nested item"
    assert soup.find_all("li")[-1].p.get_text() == "Second item."


@pytest.mark.unit
def test_render_markdown_creates_editor_task_lists():
    """GFM task Markdown should become safe TipTap-compatible task nodes."""
    content = """- [ ] First task wraps
onto another source line.
    - [x] Nested complete
- [X] Complete ~~now~~"""

    html = file_html.render_markdown(content)
    soup = BeautifulSoup(html, "html.parser")
    task_list = soup.find("ul", attrs={"data-type": "taskList"})
    items = task_list.find_all("li", attrs={"data-type": "taskItem"})

    assert [item["data-checked"] for item in items] == ["false", "true", "true"]
    assert " ".join(items[0].find("p").get_text().split()) == (
        "First task wraps onto another source line."
    )
    assert not items[0].find("p").get_text().startswith(" ")
    assert items[0].find("ul", attrs={"data-type": "taskList"}) is not None
    assert all(item.find("div", recursive=False) is not None for item in items)
    assert all(item.find("input").has_attr("disabled") for item in items)
    assert not items[0].find("input").has_attr("checked")
    assert items[1].find("input").has_attr("checked")
    assert soup.find("del").get_text() == "now"
    assert "class=" not in html


@pytest.mark.unit
def test_render_markdown_splits_mixed_task_lists():
    """Ordinary items in a task list should remain ordinary list items."""
    html = file_html.render_markdown("- [ ] Task\n- Ordinary\n- [x] Done")
    soup = BeautifulSoup(html, "html.parser")
    lists = soup.find_all(["ul", "ol"], recursive=False)

    assert [item.attrs.get("data-type") for item in lists] == [
        "taskList",
        None,
        "taskList",
    ]
    assert lists[1].get_text(" ", strip=True) == "Ordinary"
    assert lists[1].find("input") is None


@pytest.mark.unit
def test_render_markdown_preserves_adjacent_list_kinds():
    """A following ordered list should not be folded into a bullet list."""
    html = file_html.render_markdown(
        "- First bullet\n- Second bullet\n\n1. First step\n2. Second step"
    )
    soup = BeautifulSoup(html, "html.parser")

    assert soup.find("ul").get_text(" ", strip=True) == "First bullet Second bullet"
    assert soup.find("ol").get_text(" ", strip=True) == "First step Second step"


@pytest.mark.unit
def test_render_markdown_normalizes_indented_html_source():
    """Explicitly converted HTML source should format safely despite outer indent."""
    html = file_html.render_markdown(
        """
        <p><strong>Note</strong></p>
        <script>alert("bad")</script>
        <a href="javascript:alert('bad')">Bad link</a>
        """
    )

    assert "<strong>Note</strong>" in html
    assert "script" not in html
    assert "javascript:" not in html


@pytest.mark.unit
def test_sanitize_html_restricts_task_controls():
    """Only inert canonical task checkboxes should survive sanitization."""
    content = """<ul data-type="taskList">
    <li data-type="taskItem" data-checked="true">
      <label><input type="text" onclick="alert(1)"><span style="color:red"></span></label>
      <div><p>Task</p><input type="checkbox"></div>
    </li>
    </ul>"""

    html = file_html.sanitize_html(content)
    soup = BeautifulSoup(html, "html.parser")
    controls = soup.find_all("input")

    assert len(controls) == 1
    assert controls[0].attrs == {"type": "checkbox", "disabled": "", "checked": ""}
    assert soup.find("span").attrs == {}
    assert "onclick" not in html


@pytest.mark.unit
def test_sanitize_html_drops_active_content_and_unwraps_unknown_markup():
    content = """<!-- hidden -->
    <custom><strong>Keep</strong></custom>
    <script>script text</script><style>style text</style>
    <iframe src='https://example.test'>frame text</iframe>
    <svg><script>svg script</script><text>svg text</text></svg>
    <math><mi>math text</mi></math><form><button>submit</button></form>
    <video src='/track'>video text</video><object>object text</object>
    <p onclick='alert(1)' style='position:fixed'>Safe paragraph</p>
    """

    html = file_html.sanitize_html(content)

    assert "<strong>Keep</strong>" in html
    assert "Safe paragraph" in html
    assert not any(
        value in html
        for value in (
            "hidden",
            "script text",
            "style text",
            "frame text",
            "svg text",
            "math text",
            "submit",
            "video text",
            "object text",
            "onclick",
            "position:fixed",
        )
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "unsafe_url",
    [
        "javascript:alert(1)",
        "java&#x73;cript:alert(1)",
        "jav&#x09;ascript:alert(1)",
        "data:text/html,alert(1)",
        "vbscript:msgbox(1)",
    ],
)
def test_sanitize_html_rejects_obfuscated_active_link_schemes(unsafe_url):
    html = file_html.sanitize_html(f'<a href="{unsafe_url}">bad</a>')
    assert BeautifulSoup(html, "html.parser").find("a").get("href") is None


@pytest.mark.unit
def test_sanitize_html_keeps_reviewed_link_schemes_and_fixed_attributes():
    html = file_html.sanitize_html(
        '<a href="/relative" title="R" rel="opener" target="frame">R</a>'
        '<a href="http://example.test">H</a>'
        '<a href="https://example.test">S</a>'
        '<a href="mailto:test@example.test">M</a>'
        '<a href="ftp://example.test">F</a>'
    )
    links = BeautifulSoup(html, "html.parser").find_all("a")

    assert [link.get("href") for link in links] == [
        "/relative",
        "http://example.test",
        "https://example.test",
        "mailto:test@example.test",
        None,
    ]
    assert links[0].get("target") is None
    assert links[0].get("rel") is None
    assert all(link.get("target") == "_blank" for link in links[1:4])
    assert all(link.get("rel") == ["noopener", "noreferrer"] for link in links[1:4])
    assert links[4].get("target") is None
    assert links[4].get("rel") is None


@pytest.mark.unit
def test_sanitize_html_bounds_table_spans():
    html = file_html.sanitize_html(
        '<table><tr><td colspan="1" rowspan="2">a</td>'
        '<th colspan="100" rowspan="101">b</th>'
        '<td colspan="2x" rowspan="-2">c</td></tr></table>'
    )
    cells = BeautifulSoup(html, "html.parser").find_all(["td", "th"])

    assert cells[0].attrs == {"rowspan": "2"}
    assert cells[1].attrs == {"colspan": "100"}
    assert cells[2].attrs == {}


@pytest.mark.unit
def test_sanitize_html_strips_task_attributes_outside_exact_ancestry():
    html = file_html.sanitize_html(
        '<li data-type="taskItem" data-checked="true"><input>Loose</li>'
        '<ul data-type="taskList"><li>Ordinary</li></ul>'
        '<ul data-type="taskList"><li data-type="taskItem" data-checked="true">'
        '<p>Task</p><input type="checkbox" onclick="bad()"></li></ul>'
    )
    soup = BeautifulSoup(html, "html.parser")

    assert soup.find_all("input") == [
        soup.find("ul", attrs={"data-type": "taskList"}).find("input")
    ]
    assert soup.find("li", string="Loose").attrs == {}
    assert soup.find("ul", string="Ordinary").attrs == {}
    checkbox = soup.find("ul", attrs={"data-type": "taskList"}).find("input")
    assert checkbox.attrs == {"type": "checkbox", "disabled": "", "checked": ""}


@pytest.mark.unit
def test_safe_html_policy_is_typed_idempotent_and_ephemeral():
    assert isinstance(file_html.sanitize_html(None), file_html.SafeHTML)
    assert file_html.sanitize_html(None) == ""
    assert isinstance(file_html.render_markdown(42), file_html.SafeHTML)

    once = file_html.sanitize_html('<p title="drop">Safe</p>')
    twice = file_html.sanitize_html(once)
    assert once == twice
    assert type(once + "") is str
    assert type(f"{once}") is str
    assert type(Markup(once)) is Markup
    restored = json.loads(json.dumps({"html": once}))["html"]
    assert restored == str(once)
    assert type(restored) is str


@pytest.mark.unit
def test_htmlize_escapes_code_plain_text_and_mimetype_attributes(monkeypatch):
    mimetype = 'text/x" onmouseover="bad'
    monkeypatch.setattr(file_html, "CODE_MIMETYPES", {mimetype})
    code = file_html.htmlize('<script>bad</script>', mimetype)
    plain = file_html.htmlize('<img src=x onerror=bad> & text', 'unknown/type')

    assert isinstance(code, file_html.SafeHTML)
    assert "<script>" not in code
    assert "&lt;script&gt;bad&lt;/script&gt;" in code
    assert 'onmouseover="bad"' not in code
    code_tag = BeautifulSoup(code, "html.parser").find("code")
    assert set(code_tag.attrs) == {"class"}
    assert code_tag.get_text() == "<script>bad</script>"
    assert "<img" not in plain
    assert "&lt;img src=x onerror=bad&gt; &amp; text" in plain


def _image_owner(url):
    assets = {
        "image_intro_owned": SimpleNamespace(url=url),
        "image_other_owned": SimpleNamespace(url="https://assets.test/form/image_other_owned.png"),
    }
    owner = SimpleNamespace(
        assets={name: {"type": "image"} for name in assets},
        get_asset=assets.get,
    )
    return owner


@pytest.mark.unit
def test_form_content_policy_keeps_only_owned_images():
    owned = "https://assets.test/form/image_intro_owned.png?signature=current"
    content = (
        '<p onclick="bad()">Text</p>'
        '<img src="https://assets.test/form/image_intro_owned.png?signature=old" '
        'alt="Diagram" onerror="bad()" '
        'style="width: 55%; float: left; position: fixed; background: url(javascript:bad)">'
        '<img src="https://external.test/tracker.png">'
        '<img src="https://assets.test/form/image_other_owned.png">'
        '<script>alert(1)</script>'
    )

    html = file_html.sanitize_form_content_html(
        content,
        _image_owner(owned),
        "intro",
    )
    soup = BeautifulSoup(html, "html.parser")
    images = soup.find_all("img")

    assert len(images) == 1
    assert images[0]["src"] == owned
    assert images[0]["alt"] == "Diagram"
    declarations = (part.split(":", 1) for part in images[0]["style"].split(";") if part.strip())
    assert {name.strip(): value.strip() for name, value in declarations} == {
        "width": "55%", "display": "block", "float": "left", "margin": "0 1em 1em 0",
    }
    assert "onclick" not in html
    assert "onerror" not in html
    assert "javascript" not in html
    assert "script" not in html
    assert file_html.sanitize_form_content_html(None, None, "intro") == ""
    assert isinstance(
        file_html.sanitize_form_content_html(None, None, "intro"),
        file_html.SafeHTML,
    )


@pytest.mark.unit
def test_public_document_policy_keeps_only_rewritten_owned_images():
    source = "https://private.test/page/image_first.png?signature=old"
    rewritten = "https://site.test/pages/public/id/images/image_first.png"
    html = file_html.sanitize_public_document_html(
        '<h2>Public</h2><img src="https://private.test/page/image_first.png">'
        '<img src="https://external.test/page/image_first.png">'
        '<img src="data:image/png;base64,AAAA"><iframe>embed</iframe>',
        [(source, rewritten)],
    )
    soup = BeautifulSoup(html, "html.parser")

    assert soup.find("img")["src"] == rewritten
    assert len(soup.find_all("img")) == 1
    assert "iframe" not in html
    assert "embed" not in html
    assert file_html.sanitize_public_document_html(None, []) == ""


@pytest.mark.unit
def test_owned_image_index_keeps_first_rewrite_and_distinguishes_local_references():
    html = file_html.sanitize_public_document_html(
        '<img src="http://cdn.test/a.png?v=1#thumb">'
        '<img src="//cdn.test/a.png">'
        '<img src="/a.png">'
        '<img src="https://[invalid/a.png">'
        '<img src="asset:photo">'
        '<img src="asset:photo?variant=other">'
        '<img src="asset:photo#unknown">'
        '<img src="asset://other/photo">'
        '<img src="other:photo">'
        '<img src="photo">',
        [
            ("https://cdn.test/a.png?v=old", "/first.png"),
            ("//cdn.test/a.png", "/second.png"),
            ("asset:photo", "/local.png"),
        ],
    )

    assert [img["src"] for img in BeautifulSoup(html, "html.parser").find_all("img")] == [
        "/first.png", "/first.png", "/local.png",
    ]


@pytest.mark.unit
def test_svg_removed_from_preview_mimetypes():
    """SVG should no longer be previewable inline."""
    assert "image/svg+xml" not in file_constants.PREVIEW_MIMETYPES


@pytest.mark.unit
def test_file_summary_strips_tags():
    """File summaries should be stored as plain text."""
    file = Entities.FILE(testing=True)
    file.summary = '<strong>Tax summary</strong><script>alert("xss")</script>'

    assert file.summary == "Tax summary"

    file.summary = "<p>First line\n\n  Indented\ttext  with spaces\nLast line</p>"
    assert file.summary == "First line\n\n  Indented\ttext  with spaces\nLast line"
    assert file.db["summary"] == file.summary


@pytest.mark.unit
def test_sanitize_html_preserves_callouts_and_normalizes_kinds():
    content = (
        '<aside data-type="callout" data-callout="tip" onclick="bad()">'
        "<p>Use <strong>shortcuts</strong><script>alert(1)</script></p></aside>"
        '<aside data-type="callout" data-callout="unknown"><p>Default note</p></aside>'
        '<aside data-callout="warning"><p>Not a callout</p></aside>'
        '<aside data-type="callout" data-callout="warning">'
        '<p><a href="javascript:alert(1)">Bad</a> <a href="https://example.test">Good</a></p></aside>'
    )

    html = file_html.sanitize_html(content)
    assert file_html.sanitize_html(html) == html
    assert "onclick" not in html
    assert "alert(1)" not in html

    soup = BeautifulSoup(html, "html.parser")
    asides = soup.find_all("aside")
    assert len(asides) == 4
    assert asides[0].attrs == {"data-type": "callout", "data-callout": "tip"}
    assert asides[0].get_text() == "Use shortcuts"
    assert asides[1].attrs == {"data-type": "callout", "data-callout": "note"}
    assert asides[2].attrs == {}
    assert asides[3].attrs == {"data-type": "callout", "data-callout": "warning"}
    links = asides[3].find_all("a")
    assert links[0].get("href") is None
    assert links[1].get("href") == "https://example.test"

    public_html = file_html.sanitize_public_document_html(content, [])
    assert 'data-type="callout"' in public_html
    assert 'data-callout="tip"' in public_html
    form_html = file_html.sanitize_form_content_html(content, _image_owner("https://assets.test/form/image_intro_owned.png"), "intro")
    assert 'data-callout="warning"' in form_html


@pytest.mark.unit
def test_sanitize_html_preserves_details_and_enforces_summary_structure():
    content = (
        '<details open onclick="bad()"><summary class="x"><h2>Section Title</h2></summary>'
        "<p>Open body</p><script>bad()</script></details>"
        '<details open="evil"><p>Body first</p><summary>Moved title</summary>'
        "<summary>Extra summary</summary></details>"
        "<details><p>Missing summary</p></details>"
        "<summary>Orphan summary</summary>"
    )

    html = file_html.sanitize_html(content)
    assert file_html.sanitize_html(html) == html
    assert "onclick" not in html
    assert "bad()" not in html

    soup = BeautifulSoup(html, "html.parser")
    details_list = soup.find_all("details")
    assert len(details_list) == 3

    assert details_list[0].attrs == {"open": ""}
    first_summary = details_list[0].contents[0]
    assert first_summary.name == "summary"
    assert first_summary.attrs == {}
    assert first_summary.find("h2") is None
    assert first_summary.get_text() == "Section Title"

    assert details_list[1].attrs == {}
    assert details_list[1].contents[0].name == "summary"
    assert details_list[1].contents[0].get_text() == "Moved title"
    assert len(details_list[1].find_all("summary")) == 1
    assert "Extra summary" in details_list[1].get_text()

    assert details_list[2].attrs == {}
    assert details_list[2].contents[0].name == "summary"
    assert details_list[2].contents[0].get_text() == ""

    # Orphan <summary> outside <details> is unwrapped while keeping its text.
    assert len(soup.find_all("summary")) == 3
    assert "Orphan summary" in soup.get_text()

    public_html = file_html.sanitize_public_document_html(
        '<details open=""><summary>FAQ</summary><p>Answer</p></details>', []
    )
    assert str(public_html) == '<details open=""><summary>FAQ</summary><p>Answer</p></details>'


@pytest.mark.unit
def test_sanitize_html_preserves_pre_code_language_class_only():
    content = (
        '<pre><code class="evil LANGUAGE-Python extra">def f():\n    return 1</code></pre>'
        '<pre><code class="language-bad! evil">plain</code></pre>'
        '<p><code class="language-python">inline</code></p>'
    )

    html = file_html.sanitize_html(content)
    assert file_html.sanitize_html(html) == html

    soup = BeautifulSoup(html, "html.parser")
    codes = soup.find_all("code")
    assert len(codes) == 3
    assert codes[0].attrs == {"class": ["language-python"]}
    assert codes[1].attrs == {}
    assert codes[2].attrs == {}

    rendered = file_html.render_markdown("```typescript\nconst x: number = 1;\n```")
    assert '<code class="language-typescript">' in str(rendered)

    public_html = file_html.sanitize_public_document_html(
        '<pre><code class="language-rust">fn main() {}</code></pre>', []
    )
    assert '<code class="language-rust">' in str(public_html)


@pytest.mark.unit
def test_rich_policies_preserve_owned_image_figures_and_strip_orphans():
    source = "https://private.test/page/image_fig.png?signature=old"
    rewritten = "https://site.test/pages/public/id/images/image_fig.png"
    content = (
        '<figure data-type="image" onclick="bad()" '
        'style="width: 50%; float: left; position: fixed">'
        '<img src="https://private.test/page/image_fig.png" alt="Chart" style="width: 80%">'
        '<figcaption onclick="bad()"><strong>Figure 1:</strong>\nOverview<script>alert(1)</script></figcaption>'
        '</figure>'
        '<figure data-type="image" style="width: 40%; margin-left: auto; margin-right: 0">'
        '<img src="https://private.test/page/image_fig.png">'
        '<figcaption>   </figcaption>'
        '</figure>'
        '<figure data-type="image">'
        '<img src="https://external.test/tracker.png">'
        '<figcaption>Rejected caption</figcaption>'
        '</figure>'
        '<figcaption>Orphan caption</figcaption>'
    )

    public_html = file_html.sanitize_public_document_html(content, [(source, rewritten)])
    assert file_html.sanitize_public_document_html(
        public_html, [(rewritten, rewritten)]
    ) == public_html
    assert "onclick" not in public_html
    assert "script" not in public_html
    assert "Rejected caption" not in public_html

    soup = BeautifulSoup(public_html, "html.parser")
    figures = soup.find_all("figure")
    assert len(figures) == 1
    assert figures[0]["data-type"] == "image"
    declarations = (
        part.split(":", 1) for part in figures[0]["style"].split(";") if part.strip()
    )
    assert {name.strip(): value.strip() for name, value in declarations} == {
        "width": "50%",
        "display": "block",
        "float": "left",
        "margin": "0 1em 1em 0",
    }
    fig_img = figures[0].find("img", recursive=False)
    assert fig_img is not None
    assert fig_img["src"] == rewritten
    assert fig_img["alt"] == "Chart"
    assert "style" not in fig_img.attrs
    figcaption = figures[0].find("figcaption", recursive=False)
    assert figcaption is not None
    assert figcaption.attrs == {}
    assert figcaption.find("strong") is None
    assert figcaption.get_text() == "Figure 1: Overview"

    # Empty caption figure unwrapped to bare <img> retaining canonical layout style.
    bare_imgs = [img for img in soup.find_all("img") if img.parent.name != "figure"]
    assert len(bare_imgs) == 1
    bare_decls = {
        name.strip(): value.strip()
        for part in bare_imgs[0]["style"].split(";")
        if part.strip()
        for name, value in [part.split(":", 1)]
    }
    assert bare_decls["width"] == "40%"
    assert bare_decls["margin-left"] == "auto"
    assert len(soup.find_all("figcaption")) == 1
    assert "Orphan caption" in soup.get_text()

    # Form-content policy also preserves owned captioned figures.
    owned_form_img = "https://assets.test/form/image_intro_owned.png?signature=current"
    form_html = file_html.sanitize_form_content_html(
        '<figure data-type="image" style="width: 75%; margin-left: auto; margin-right: auto">'
        '<img src="https://assets.test/form/image_intro_owned.png" alt="Field photo">'
        "<figcaption>Step 2 reference</figcaption></figure>",
        _image_owner(owned_form_img),
        "intro",
    )
    form_soup = BeautifulSoup(form_html, "html.parser")
    assert form_soup.find("figure")["data-type"] == "image"
    assert form_soup.find("img")["src"] == owned_form_img
    assert form_soup.find("figcaption").get_text() == "Step 2 reference"

    # Markdown rewrite with original_html retains captioned figure wrapper and layout.
    rewritten_md = file_html.render_markdown(
        f"Updated intro.\n\n![Chart]({rewritten})",
        image_sources=[(rewritten, rewritten)],
        original_html=str(public_html),
    )
    md_soup = BeautifulSoup(rewritten_md, "html.parser")
    md_figure = md_soup.find("figure")
    assert md_figure is not None
    md_decls = {
        name.strip(): value.strip()
        for part in md_figure["style"].split(";")
        if part.strip()
        for name, value in [part.split(":", 1)]
    }
    assert md_decls["width"] == "50%"
    assert md_figure.find("figcaption").get_text() == "Figure 1: Overview"

    # Narrow policy never admits figure/figcaption/img elements.
    narrow = file_html.sanitize_html(str(public_html))
    narrow_soup = BeautifulSoup(narrow, "html.parser")
    assert narrow_soup.find("figure") is None
    assert narrow_soup.find("figcaption") is None
    assert narrow_soup.find("img") is None


@pytest.mark.unit
def test_sanitizers_preserve_safe_text_align_and_strip_unsafe_block_styles():
    content = (
        '<blockquote><p style="text-align: right; color: red; position: fixed">— Neon</p></blockquote>'
        '<h2 style="text-align: center; width: 50%; float: left">Centered</h2>'
        '<h1 style="text-align: left">Left Title</h1>'
        '<p style="text-align: justify">Justified body</p>'
        '<p style="text-align: right !important">Important rejected</p>'
        '<p style="width: 50%; float: left">Image styles rejected on p</p>'
        '<p style="background: url(javascript:alert(1))">Unsafe rejected</p>'
    )

    for rendered in (
        file_html.sanitize_public_document_html(content, []),
        file_html.sanitize_html(content),
    ):
        assert "position" not in rendered
        assert "color" not in rendered
        assert "width" not in rendered
        assert "float" not in rendered
        assert "javascript" not in rendered
        assert "!important" not in rendered

        soup = BeautifulSoup(rendered, "html.parser")
        quote_p = soup.select_one("blockquote > p")
        assert quote_p is not None and quote_p.get("style") == "text-align:right"
        h2 = soup.find("h2")
        assert h2 is not None and h2.get("style") == "text-align:center"
        h1 = soup.find("h1")
        assert h1 is not None and h1.get("style") == "text-align:left"

        paragraphs = [p for p in soup.find_all("p") if p.parent.name != "blockquote"]
        assert paragraphs[0].get("style") == "text-align:justify"
        assert "style" not in paragraphs[1].attrs
        assert "style" not in paragraphs[2].attrs
        assert "style" not in paragraphs[3].attrs

    public_once = file_html.sanitize_public_document_html(content, [])
    assert file_html.sanitize_public_document_html(public_once, []) == public_once


@pytest.mark.unit
def test_render_markdown_converts_gfm_callout_alerts():
    """GFM alert blockquotes should render into canonical sanitized callouts."""
    content = """
> [!NOTE]
> Plain **note** with a [link](https://example.test).

> [!tip]
> - First tip
> - Second tip

> [!Warning]
> Checklist:
>
> - [ ] Verify breaker
> - [x] Label panel
>
> ```prompt
> Summarize the inspection findings.
> ```

> [!TIP]
> <script>alert(1)</script><a href="javascript:alert(1)">Bad</a> Safe text
"""
    rendered = file_html.render_markdown(content)
    assert isinstance(rendered, file_html.SafeHTML)
    assert "<script" not in rendered
    assert "javascript:" not in rendered

    soup = BeautifulSoup(rendered, "html.parser")
    asides = soup.find_all("aside")
    assert len(asides) == 4
    assert [aside.attrs for aside in asides] == [
        {"data-type": "callout", "data-callout": "note"},
        {"data-type": "callout", "data-callout": "tip"},
        {"data-type": "callout", "data-callout": "warning"},
        {"data-type": "callout", "data-callout": "tip"},
    ]
    assert asides[0].find("strong").get_text() == "note"
    assert asides[0].find("a")["href"] == "https://example.test"
    assert [li.get_text() for li in asides[1].find_all("li")] == [
        "First tip",
        "Second tip",
    ]
    assert asides[2].find("ul", attrs={"data-type": "taskList"}) is not None
    prompt_code = asides[2].find("code", class_="language-prompt")
    assert prompt_code is not None
    assert prompt_code.get_text() == "Summarize the inspection findings.\n"
    assert asides[3].find("a").get("href") is None
    assert "Safe text" in asides[3].get_text()

    # Non-callout blockquotes remain ordinary blockquotes.
    non_callout_cases = [
        "> [!IMPORTANT]\n> Unsupported alert kind stays a blockquote.",
        "> [!TIP] Inline text on marker line stays a blockquote.",
        "> [!NOTE]",
        "> Leading quote line\n> [!TIP]\n> Marker not on first line stays a blockquote.",
    ]
    for case in non_callout_cases:
        quote_soup = BeautifulSoup(file_html.render_markdown(case), "html.parser")
        assert quote_soup.find("aside") is None
        assert quote_soup.find("blockquote") is not None


@pytest.mark.unit
def test_render_markdown_parses_markdown_inside_details():
    """<details>/<summary> blocks should parse inner Markdown safely without markdown='1'."""
    content = """
<details>
<summary>Checklist with **emphasis**</summary>
- [ ] Verify backup
- [x] Refresh cache
</details>

<details open>
<summary>Prompt & Nested Callout</summary>

> [!TIP]
> Nested **callout** inside toggle.

```prompt
Turn these notes into three action items.
```

<details>
<summary>Inner toggle</summary>
Inner *italic* paragraph.
</details>
</details>

<details open="evil" onclick="bad()">
<summary>Sanitized<script>alert(1)</script></summary>
<a href="javascript:alert(1)">Bad</a> and **good**.
</details>

```html
<details><summary>Literal</summary>
- not a list
</details>
```
"""
    rendered = file_html.render_markdown(content)
    assert isinstance(rendered, file_html.SafeHTML)
    assert "<script" not in rendered
    assert "onclick" not in rendered
    assert "javascript:" not in rendered

    soup = BeautifulSoup(rendered, "html.parser")
    top_details = soup.find_all("details", recursive=False)
    assert len(top_details) == 3

    assert top_details[0].attrs == {}
    assert top_details[0].find("summary", recursive=False).find("strong").get_text() == "emphasis"
    task_items = top_details[0].find_all("li", attrs={"data-type": "taskItem"})
    assert [item["data-checked"] for item in task_items] == ["false", "true"]

    assert top_details[1].attrs == {"open": ""}
    nested_callout = top_details[1].find("aside", attrs={"data-type": "callout"})
    assert nested_callout is not None
    assert nested_callout["data-callout"] == "tip"
    assert top_details[1].find("code", class_="language-prompt") is not None
    inner_details = top_details[1].find("details")
    assert inner_details is not None
    assert inner_details.find("em").get_text() == "italic"

    assert top_details[2].attrs == {}
    assert top_details[2].find("a").get("href") is None
    assert top_details[2].find("strong").get_text() == "good"

    html_code = soup.find("code", class_="language-html")
    assert html_code is not None
    assert "<details><summary>Literal</summary>" in html_code.get_text()


@pytest.mark.unit
def test_render_markdown_supports_prompt_code_blocks():
    """Prompt-tagged code fences should preserve the language-prompt class."""
    rendered = file_html.render_markdown(
        "```prompt\nSummarize the attached inspection PDF into three action items.\n```"
    )
    soup = BeautifulSoup(rendered, "html.parser")
    code = soup.find("code")
    assert code is not None
    assert code.attrs == {"class": ["language-prompt"]}
    assert code.get_text() == "Summarize the attached inspection PDF into three action items.\n"


@pytest.mark.unit
def test_render_markdown_doc_image_tokens_preserve_layout_and_update_alt_and_captions():
    """doc-image: tokens should preserve layout, apply bounded alt/captions, and drop unknown sources."""
    panel_url = "/assets/page-1/image_panel.png"
    wiring_url = "/assets/page-1/image_wiring.jpg"
    original_html = (
        f'<img src="{panel_url}" alt="Old panel" class="editor-image" '
        'style="width: 60%; display: block; float: left; margin: 0 1em 1em 0">'
        '<figure data-type="image" '
        'style="width: 75%; display: block; float: right; margin: 0 0 1em 1em">'
        f'<img src="{wiring_url}" alt="Old wiring" class="editor-image">'
        "<figcaption>Original wiring caption</figcaption>"
        "</figure>"
    )
    image_sources = [
        ("doc-image:image_panel", panel_url),
        (panel_url, panel_url),
        ("doc-image:image_wiring", wiring_url),
        (wiring_url, wiring_url),
    ]
    long_alt = "A" * 620
    long_caption = "C" * 620

    # 1. Reorder images, add a caption to the uncaptioned image, update alt & caption on the
    #    captioned image, and attempt to smuggle unknown/external/cross-scheme images.
    markdown_source = (
        f'![{long_alt}](doc-image:image_wiring "{long_caption}")\n\n'
        "Updated prose between images.\n\n"
        '![Labeled panel](doc-image:image_panel "Main subpanel after labeling")\n\n'
        '![Missing](doc-image:image_missing "Should drop")\n\n'
        '![Spoof](javascript:image_panel "Should drop")\n\n'
        '![External](https://evil.test/tracker.png "Should drop")'
    )
    rendered = file_html.render_markdown(
        markdown_source,
        image_sources=image_sources,
        original_html=original_html,
        caption_from_title=True,
    )
    assert isinstance(rendered, file_html.SafeHTML)
    assert "evil.test" not in rendered
    assert "image_missing" not in rendered
    assert "Should drop" not in rendered
    assert "javascript:" not in rendered

    soup = BeautifulSoup(rendered, "html.parser")
    figures = soup.find_all("figure")
    assert len(figures) == 2
    assert all(fig.parent.name != "p" for fig in figures)

    # First figure: wiring (moved before panel, keeps width: 75%; float: right, bounded alt/caption)
    wiring_fig = figures[0]
    assert "width: 75%" in wiring_fig["style"]
    assert "float: right" in wiring_fig["style"]
    wiring_img = wiring_fig.find("img", recursive=False)
    assert wiring_img["src"] == wiring_url
    assert wiring_img["alt"] == "A" * 500
    assert "title" not in wiring_img.attrs
    assert wiring_fig.find("figcaption", recursive=False).get_text() == "C" * 500

    # Second figure: panel (upgraded to captioned figure, keeps width: 60%; float: left)
    panel_fig = figures[1]
    assert "width: 60%" in panel_fig["style"]
    assert "float: left" in panel_fig["style"]
    panel_img = panel_fig.find("img", recursive=False)
    assert panel_img["src"] == panel_url
    assert panel_img["alt"] == "Labeled panel"
    assert panel_fig.find("figcaption", recursive=False).get_text() == "Main subpanel after labeling"

    # 2. Removing a caption unwraps <figure> back to bare <img> while preserving layout style.
    uncaptioned = file_html.render_markdown(
        "![Clean wiring](doc-image:image_wiring)",
        image_sources=image_sources,
        original_html=original_html,
        caption_from_title=True,
    )
    uncap_soup = BeautifulSoup(uncaptioned, "html.parser")
    assert uncap_soup.find("figure") is None
    assert uncap_soup.find("figcaption") is None
    bare = uncap_soup.find("img")
    assert bare is not None
    assert bare.parent.name != "p"
    assert bare["src"] == wiring_url
    assert bare["alt"] == "Clean wiring"
    bare_decls = {
        k.strip(): v.strip()
        for part in bare["style"].split(";")
        if part.strip()
        for k, v in [part.split(":", 1)]
    }
    assert bare_decls["width"] == "75%"
    assert bare_decls["float"] == "right"
