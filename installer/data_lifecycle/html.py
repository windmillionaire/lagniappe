"""Sanitized, network-free owner-oriented offline archive presentation."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
import html as html_stdlib
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
from typing import NotRequired, TypedDict

from .assets import ArchiveAsset
from .portable import (
    parse_reference_string,
    portable_name,
    unescape_reference_string,
    unportable_name,
)
from .provider import DataLifecycleError


class _Identity(TypedDict):
    type: str
    id: str
    namespace: str
    reserved_role: NotRequired[str]
    ancestors: NotRequired[list[dict[str, object]]]


class _Record(TypedDict):
    identity: _Identity
    properties: dict[str, object]
    children: NotRequired[dict[str, list[dict[str, object]]]]


class BuildResult(TypedDict):
    pages: int
    paths: list[str]


INDEX_SECTIONS = (
    ("project", "Projects"),
    ("category", "Categories"),
    ("note", "Notes"),
    ("report", "Reports"),
    ("form", "Forms"),
    ("user", "People"),
    ("group", "Groups"),
    ("public_group", "Public groups"),
    ("message_conversation", "Conversations (private)"),
)
LINKED_TYPES = {"page", "model", "task", "file"}
REFERENCE_PATTERN = re.compile(
    r"\Aref:(?:(?P<namespace>[^:]+):)?(?P<type>[^:]+):(?P<id>[^:]+)\Z"
)
REMOTE_PATTERN = re.compile(r"(?i)(?:https?:)?//|\b(?:https?|ftp|data):")
CODE_LANGUAGE_PATTERN = re.compile(r"\Alanguage-([a-z0-9][a-z0-9+#_-]{0,30})\Z", re.IGNORECASE)
CALLOUT_KINDS = frozenset({"note", "tip", "warning"})
SAFE_LENGTH_PATTERN = re.compile(r"\A\d+(?:\.\d+)?(?:%|px|rem|em)\Z")
SAFE_MARGIN_TOKEN = re.compile(r"\A(?:0|auto|\d+(?:\.\d+)?(?:%|px|rem|em))\Z")
ALLOWED_TAGS = {
    "a", "abbr", "aside", "b", "blockquote", "br", "code", "dd", "del", "details",
    "div", "dl", "dt", "em", "figcaption", "figure", "h1", "h2", "h3", "h4", "h5",
    "h6", "hr", "i", "img", "li", "mark", "ol", "p", "pre", "s", "section", "small",
    "span", "strike", "strong", "sub", "summary", "sup", "table", "tbody", "td",
    "th", "thead", "tr", "u", "ul",
}
DROP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "form"}
_INPUT_FIELD_TYPES = frozenset({"text", "date", "time", "number", "email", "tel"})
_FIELD_TYPE_LABELS = {
    "bookmark": "Bookmark",
    "checkbox": "Checkbox",
    "date": "Date",
    "email": "Email",
    "html": "Rich text",
    "input": "Text",
    "link": "Link",
    "location": "Location",
    "number": "Number",
    "radio": "Radio group",
    "select": "Select",
    "signature": "Signature",
    "status": "Status",
    "table": "Table",
    "tel": "Phone",
    "text": "Text",
    "textarea": "Long text",
    "time": "Time",
    "todo": "Todo list",
}


STYLE = """
:root{
  --font-sans:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
  --font-serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,Cambria,serif;
  --font-mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --bg:#f6f7f9;--surface:#ffffff;--surface-subtle:#f2f4f7;--surface-raised:#ffffff;
  --border:#d8dde6;--border-subtle:#e6eaf0;--shadow:0 1px 2px rgba(16,24,40,.06),0 1px 3px rgba(16,24,40,.04);
  --text:#1d2432;--text-strong:#101828;--text-muted:#556070;--text-faint:#6b7688;
  --link:#1c56b0;--link-hover:#143f82;
  --accent:#265eb5;--accent-bg:#edf3fc;--accent-border:#b7cdf0;--accent-text:#1b4587;
  --code-bg:#1a1f2b;--code-ink:#eef1f6;--code-border:#2d3444;--code-bar:rgba(255,255,255,.05);
  --inline-code-bg:#eef1f6;--inline-code-border:#dce1ea;
  --note-bg:#edf4fc;--note-border:#adc8ec;--note-label:#1d4b8f;
  --tip-bg:#ecf8f1;--tip-border:#9ed8b8;--tip-label:#17633b;
  --warn-bg:#fef4ec;--warn-border:#f2bd8b;--warn-label:#9a3c0c;
  --danger-bg:#fef2f2;--danger-border:#f5b5b0;--danger-text:#a61d14;
  --check-solid:#c84c14;--check-ink:#ffffff;
  --mark-bg:#fff1a8;--mark-text:#1d2432;
  --kind-project:#197a4b;--kind-project-bg:#ecf8f1;--kind-project-border:#a8dec0;
  --kind-category:#6d35b8;--kind-category-bg:#f4eefc;--kind-category-border:#ceb8f0;
  --kind-page:#1f5cb8;--kind-page-bg:#edf4fc;--kind-page-border:#b2ccf0;
  --kind-task:#c84c14;--kind-task-bg:#fef3eb;--kind-task-border:#f2be98;
  --kind-form:#8e4b20;--kind-form-bg:#faf2ec;--kind-form-border:#dfc0aa;
  --kind-user:#127482;--kind-user-bg:#ebfafc;--kind-user-border:#a2dce4;
  --kind-note:#946b00;--kind-note-bg:#fcf8e6;--kind-note-border:#e6d084;
  --kind-file:#4b5565;--kind-file-bg:#f1f3f7;--kind-file-border:#cfd6e0;
  --kind-sensitive:#b42318;--kind-sensitive-bg:#fef2f2;--kind-sensitive-border:#f5b5b0;
  color-scheme:light dark;
}
@media(prefers-color-scheme:dark){:root{
  --bg:#14171f;--surface:#1c202a;--surface-subtle:#232836;--surface-raised:#262c3b;
  --border:#313849;--border-subtle:#282e3d;--shadow:0 1px 3px rgba(0,0,0,.35);
  --text:#dce1ea;--text-strong:#f4f6fa;--text-muted:#a3adc0;--text-faint:#8590a6;
  --link:#7cb3ff;--link-hover:#a6cbff;
  --accent:#72a8f8;--accent-bg:#1c2940;--accent-border:#314d78;--accent-text:#a8cbff;
  --code-bg:#11141c;--code-ink:#e6ebf3;--code-border:#2a3142;--code-bar:rgba(255,255,255,.04);
  --inline-code-bg:#262d3d;--inline-code-border:#374055;
  --note-bg:#18273d;--note-border:#2d4f7c;--note-label:#8fc1ff;
  --tip-bg:#162d22;--tip-border:#285d42;--tip-label:#79dca7;
  --warn-bg:#362214;--warn-border:#78451f;--warn-label:#f8b279;
  --danger-bg:#381b1c;--danger-border:#7d3336;--danger-text:#fda4a0;
  --check-solid:#e0682c;--check-ink:#ffffff;
  --mark-bg:#5c4a12;--mark-text:#fef3c7;
  --kind-project:#68d39a;--kind-project-bg:#162d22;--kind-project-border:#295c42;
  --kind-category:#c39bff;--kind-category-bg:#271e3b;--kind-category-border:#4b3773;
  --kind-page:#7cb3ff;--kind-page-bg:#18273d;--kind-page-border:#2f4e7a;
  --kind-task:#f5985b;--kind-task-bg:#362214;--kind-task-border:#754421;
  --kind-form:#d9a079;--kind-form-bg:#2f2219;--kind-form-border:#614431;
  --kind-user:#6ad0de;--kind-user-bg:#142c30;--kind-user-border:#265a63;
  --kind-note:#e5c35b;--kind-note-bg:#302914;--kind-note-border:#665521;
  --kind-file:#a4b0c4;--kind-file-bg:#232836;--kind-file-border:#3d465b;
  --kind-sensitive:#f9807a;--kind-sensitive-bg:#381b1c;--kind-sensitive-border:#7d3336;
}}
*{box-sizing:border-box}
html{background:var(--bg);color:var(--text);font-family:var(--font-sans);line-height:1.6;-webkit-font-smoothing:antialiased}
body{max-width:74rem;margin:0 auto;padding:1.5rem 1.25rem 3.5rem}
a{color:var(--link);text-decoration-thickness:1px;text-underline-offset:.18em}
a:hover{color:var(--link-hover)}
a:focus-visible,summary:focus-visible,input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
h1,h2,h3,h4{color:var(--text-strong);line-height:1.22;letter-spacing:-.01em}
h1{font-size:clamp(1.75rem,3.6vw,2.5rem);margin:.25rem 0 .75rem;text-wrap:balance}
h2{font-size:1.18rem;margin:0 0 .9rem;display:flex;align-items:center;gap:.5rem;flex-wrap:wrap}
h3{font-size:1.02rem;margin:.1rem 0 .45rem}
p{margin:0 0 .85rem}
p:last-child{margin-bottom:0}
code{font-family:var(--font-mono);font-size:.87em;background:var(--inline-code-bg);border:1px solid var(--inline-code-border);border-radius:.3rem;padding:.08em .34em;overflow-wrap:anywhere}
[data-kind="project"]{--kind:var(--kind-project);--kind-bg:var(--kind-project-bg);--kind-border:var(--kind-project-border)}
[data-kind="category"]{--kind:var(--kind-category);--kind-bg:var(--kind-category-bg);--kind-border:var(--kind-category-border)}
[data-kind="page"]{--kind:var(--kind-page);--kind-bg:var(--kind-page-bg);--kind-border:var(--kind-page-border)}
[data-kind="task"],[data-kind="model"]{--kind:var(--kind-task);--kind-bg:var(--kind-task-bg);--kind-border:var(--kind-task-border)}
[data-kind="form"]{--kind:var(--kind-form);--kind-bg:var(--kind-form-bg);--kind-border:var(--kind-form-border)}
[data-kind="user"],[data-kind="group"],[data-kind="public_group"]{--kind:var(--kind-user);--kind-bg:var(--kind-user-bg);--kind-border:var(--kind-user-border)}
[data-kind="note"]{--kind:var(--kind-note);--kind-bg:var(--kind-note-bg);--kind-border:var(--kind-note-border)}
[data-kind="file"],[data-kind="report"]{--kind:var(--kind-file);--kind-bg:var(--kind-file-bg);--kind-border:var(--kind-file-border)}
[data-kind="message_conversation"]{--kind:var(--kind-sensitive);--kind-bg:var(--kind-sensitive-bg);--kind-border:var(--kind-sensitive-border)}
.archive-header,.record,.panel{background:var(--surface);border:1px solid var(--border);border-radius:.75rem;padding:clamp(1.1rem,2.8vw,1.85rem);margin:1rem 0;box-shadow:var(--shadow)}
.archive-header{border-top:4px solid var(--accent)}
.record{border-top:4px solid var(--kind,var(--accent))}
.record>.panel{background:var(--surface-subtle);box-shadow:none;padding:1.1rem 1.25rem;margin:1.25rem 0;border-color:var(--border-subtle)}
.panel[data-kind]{border-top:3px solid var(--kind,var(--border))}
.panel-header{display:flex;align-items:baseline;justify-content:space-between;gap:.75rem;flex-wrap:wrap;margin-bottom:.85rem}
.panel-header h2{margin:0}
.panel-meta{color:var(--text-muted);font-size:.86rem}
.eyebrow{color:var(--kind,var(--text-muted));font-size:.78rem;font-weight:750;letter-spacing:.07em;text-transform:uppercase;margin:0 0 .25rem}
.breadcrumbs{display:flex;align-items:center;gap:.45rem;flex-wrap:wrap;margin:.1rem 0 1rem;font-size:.9rem;color:var(--text-muted)}
.breadcrumbs a{font-weight:550;text-decoration:none}
.breadcrumbs a:hover{text-decoration:underline}
.breadcrumbs span{color:var(--text-faint)}
.summary{color:var(--text-muted);max-width:56rem;font-size:1.02rem;white-space:pre-wrap;overflow-wrap:break-word}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(19rem,1fr));gap:1rem;align-items:start}
.grid>.panel{margin:0}
.record-list{list-style:none;padding:0;margin:0}
.record-list li{border-top:1px solid var(--border-subtle);padding:.68rem 0}
.record-list li:first-child{border-top:0;padding-top:.15rem}
.record-list li:last-child{padding-bottom:.1rem}
.record-list a{font-weight:600;text-decoration:none}
.record-list a:hover{text-decoration:underline}
.record-list small{display:block;color:var(--text-muted);margin-top:.18rem;font-size:.86rem;line-height:1.45}
.badges,.pill-list{display:flex;gap:.4rem;flex-wrap:wrap;list-style:none;padding:0;margin:0}
.badges{margin:.65rem 0 1rem}
.badges span,.pill-list li,.tag{display:inline-flex;align-items:center;border-radius:999px;background:var(--kind-bg,var(--accent-bg));border:1px solid var(--kind-border,var(--accent-border));color:var(--kind,var(--accent-text));padding:.14rem .62rem;font-size:.78rem;font-weight:650;line-height:1.45}
.tag-neutral{background:var(--surface-subtle);border-color:var(--border);color:var(--text-muted)}
.tag-required{background:var(--warn-bg);border-color:var(--warn-border);color:var(--warn-label)}
.warning{border:1px solid var(--warn-border);border-radius:.65rem;background:var(--warn-bg);color:var(--warn-label);padding:.85rem 1.05rem;margin:1rem 0;font-size:.94rem}
.warning a{color:inherit;font-weight:650}
.muted{color:var(--text-muted)}
.missing{color:var(--danger-text);font-weight:550}
.search{margin:1.25rem 0}
.search label{display:block;font-weight:650;font-size:.92rem;color:var(--text-strong)}
.search input{display:block;width:100%;margin-top:.4rem;padding:.7rem .9rem;border:1px solid var(--border);border-radius:.6rem;background:var(--surface);color:var(--text-strong);font:inherit;box-shadow:var(--shadow)}
.search input::placeholder{color:var(--text-faint)}
#search-results{list-style:none;padding:0;margin:.6rem 0 0;background:var(--surface);border-radius:.6rem;overflow:hidden}
#search-results:not(:empty){border:1px solid var(--border);box-shadow:var(--shadow)}
#search-results li{border-top:1px solid var(--border-subtle);padding:.55rem .85rem;display:flex;align-items:baseline;justify-content:space-between;gap:.75rem}
#search-results li:first-child{border-top:0}
#search-results a{font-weight:600;text-decoration:none}
#search-results a:hover{text-decoration:underline}
.details{display:grid;grid-template-columns:minmax(9rem,14.5rem) minmax(0,1fr);gap:.65rem 1.25rem;margin:.5rem 0}
.details dt{font-weight:650;color:var(--text-muted);font-size:.9rem;padding-top:.08rem}
.details dd{margin:0;min-width:0;overflow-wrap:break-word}
.details dd>ul:not(.pill-list):not(.checklist){margin:.15rem 0;padding-left:1.25rem}
.pre-wrap{white-space:pre-wrap;overflow-wrap:break-word}
.url-text{font-size:.83rem;word-break:break-all}
.external-link{display:inline-flex;flex-wrap:wrap;align-items:baseline;gap:.45rem}
.checklist{list-style:none;padding:0;margin:.2rem 0}
.checklist li{position:relative;padding-left:1.55rem;margin:.32rem 0}
.checklist li::before{content:"";position:absolute;left:0;top:.24em;width:1.02rem;height:1.02rem;border-radius:.25rem;border:1.5px solid var(--border);background:var(--surface)}
.checklist li[data-checked="true"]{color:var(--text-muted);text-decoration:line-through}
.checklist li[data-checked="true"]::before{background:var(--check-solid);border-color:var(--check-solid);content:"✓";color:var(--check-ink);font-size:.72rem;font-weight:800;line-height:1;display:grid;place-items:center;text-decoration:none}
.checklist-meta{font-size:.8rem;color:var(--text-muted);margin-bottom:.35rem;font-weight:600}
.table-scroll{max-width:100%;overflow-x:auto;margin:.45rem 0;border:1px solid var(--border);border-radius:.5rem;background:var(--surface)}
.data-table{width:100%;border-collapse:collapse;font-size:.9rem;line-height:1.45}
.data-table th,.data-table td{padding:.55rem .75rem;text-align:left;vertical-align:top;border-bottom:1px solid var(--border-subtle)}
.data-table tr:last-child td{border-bottom:0}
.data-table th{background:var(--surface-subtle);font-weight:680;color:var(--text-strong);white-space:nowrap}
.data-table td{color:var(--text)}
.media img{display:block;max-width:100%;max-height:42rem;width:auto;height:auto;margin:.6rem auto;border-radius:.55rem;border:1px solid var(--border-subtle)}
.nested{margin:.85rem 0;padding:.95rem 1.1rem;border:1px solid var(--border-subtle);border-left:3px solid var(--kind,var(--accent));border-radius:.5rem;background:var(--surface)}
.nested:last-child{margin-bottom:0}
.nested-meta{font-size:.82rem;color:var(--text-muted);margin-bottom:.45rem}
.note-card .note-body{white-space:pre-wrap;overflow-wrap:break-word;margin:.35rem 0 .5rem}
.sensitive{border-color:var(--danger-border);background:var(--danger-bg)}
.record.sensitive{border-top-color:var(--kind-sensitive)}
.empty{color:var(--text-muted);font-style:italic}
.meta{border-top:1px solid var(--border-subtle);color:var(--text-muted);font-size:.85rem;margin-top:1.5rem;padding-top:.9rem;display:flex;gap:.5rem 1.25rem;flex-wrap:wrap}
/* Archived rich document prose */
.document{margin:1.35rem 0;padding:1.35rem clamp(1rem,3vw,2rem);background:var(--surface);border:1px solid var(--border-subtle);border-left:4px solid var(--kind,var(--accent));border-radius:.55rem;font-family:var(--font-serif);font-size:1.03rem;line-height:1.72;color:var(--text-strong);overflow-wrap:break-word}
.document>*:first-child{margin-top:0}
.document>*:last-child{margin-bottom:0}
.document h1,.document h2,.document h3,.document h4{font-family:var(--font-serif);margin:1.5rem 0 .6rem;display:block}
.document h1{font-size:1.65rem}
.document h2{font-size:1.35rem;border-bottom:1px solid var(--border-subtle);padding-bottom:.25rem}
.document h3{font-size:1.14rem}
.document h4{font-size:1.02rem}
.document p{margin:0 0 .95rem}
.document ul,.document ol{margin:.6rem 0 1rem;padding-left:1.65rem}
.document li{margin:.3rem 0}
.document li>p{margin:0}
.document li>p+p{margin-top:.45rem}
.document hr{border:0;height:1px;background:var(--border);margin:1.75rem 0}
.document mark{background:var(--mark-bg);color:var(--mark-text);padding:.04em .22em;border-radius:.2rem}
.document blockquote{margin:1rem 0;padding:.2rem .75rem .2rem 1rem;border-left:3px solid var(--border);color:var(--text-muted);font-style:italic}
.document pre{position:relative;margin:1rem 0;padding:.95rem 1.1rem;border-radius:.45rem;background:var(--code-bg);color:var(--code-ink);border:1px solid var(--code-border);overflow-x:auto;font-family:var(--font-mono);font-size:.87rem;line-height:1.55}
.document pre[data-language]{padding-top:2.15rem}
.document pre[data-language]::before{content:attr(data-language);position:absolute;top:0;left:0;right:0;padding:.28rem .85rem;background:var(--code-bar);border-bottom:1px solid rgba(255,255,255,.08);font-family:var(--font-sans);font-size:.72rem;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:#a5b0c4}
.document pre code{background:transparent;border:0;padding:0;color:inherit;font-size:inherit;white-space:pre}
.document pre[data-language="prompt"]{background:var(--surface-subtle);color:var(--text-strong);border-color:var(--border);overflow-x:visible}
.document pre[data-language="prompt"]::before{background:var(--border-subtle);border-bottom-color:var(--border);color:var(--text-muted)}
.document pre[data-language="prompt"] code{font-family:var(--font-sans);font-size:.94rem;line-height:1.62;white-space:pre-wrap;overflow-wrap:break-word}
.document aside[data-type="callout"]{margin:1rem 0;padding:.85rem 1.05rem;border:1px solid var(--note-border);border-left:4px solid var(--note-label);border-radius:.45rem;background:var(--note-bg)}
.document aside[data-type="callout"]::before{content:"Note";display:block;margin-bottom:.35rem;font-family:var(--font-sans);font-size:.73rem;font-weight:750;letter-spacing:.06em;text-transform:uppercase;color:var(--note-label)}
.document aside[data-type="callout"][data-callout="tip"]{background:var(--tip-bg);border-color:var(--tip-border);border-left-color:var(--tip-label)}
.document aside[data-type="callout"][data-callout="tip"]::before{content:"Tip";color:var(--tip-label)}
.document aside[data-type="callout"][data-callout="warning"]{background:var(--warn-bg);border-color:var(--warn-border);border-left-color:var(--warn-label)}
.document aside[data-type="callout"][data-callout="warning"]::before{content:"Warning";color:var(--warn-label)}
.document aside[data-type="callout"]>*:last-child{margin-bottom:0}
.document details{margin:1rem 0;border:1px solid var(--border);border-radius:.45rem;background:var(--surface-subtle)}
.document details>summary{display:flex;align-items:baseline;gap:.55rem;padding:.65rem .9rem;list-style:none;font-family:var(--font-sans);font-size:.95rem;font-weight:650;color:var(--text-strong);cursor:pointer;user-select:none}
.document details>summary::-webkit-details-marker{display:none}
.document details>summary::before{content:"";flex:0 0 auto;width:.48rem;height:.48rem;margin-left:.1rem;border-right:2px solid var(--text-muted);border-bottom:2px solid var(--text-muted);transform:translateY(-.08rem) rotate(-45deg)}
.document details[open]>summary::before{transform:translateY(-.18rem) rotate(45deg)}
@media(prefers-reduced-motion:no-preference){.document details>summary::before{transition:transform .16s ease}}
.document details>:not(summary){margin-left:1.95rem;margin-right:.95rem}
.document details>:last-child:not(summary){margin-bottom:.8rem}
.document ul[data-type="taskList"]{list-style:none;padding-left:0;margin:.75rem 0 1rem}
.document ul[data-type="taskList"] ul[data-type="taskList"]{margin:.35rem 0 .25rem 1.45rem}
.document ul[data-type="taskList"]>li{position:relative;padding-left:1.65rem;margin:.38rem 0}
.document ul[data-type="taskList"]>li::before{content:"";position:absolute;left:0;top:.3em;width:1.02rem;height:1.02rem;border-radius:.25rem;border:1.5px solid var(--border);background:var(--surface)}
.document ul[data-type="taskList"]>li[data-checked="true"]::before{background:var(--check-solid);border-color:var(--check-solid);content:"✓";color:var(--check-ink);font-family:var(--font-sans);font-size:.72rem;font-weight:800;line-height:1;display:grid;place-items:center}
.document ul[data-type="taskList"]>li[data-checked="true"]>p,.document ul[data-type="taskList"]>li[data-checked="true"]>div>p{color:var(--text-muted);text-decoration:line-through}
.document img{max-width:100%;height:auto;border-radius:.4rem}
.document figure[data-type="image"]{margin:1rem 0;max-width:100%}
.document figure[data-type="image"]>img{display:block;width:100%;height:auto;margin:0}
.document figure[data-type="image"]>figcaption{margin-top:.45rem;font-family:var(--font-sans);font-size:.82rem;line-height:1.45;color:var(--text-muted);text-align:center}
.document .table-scroll{margin:1rem 0}
.document table{width:100%;border-collapse:collapse;font-family:var(--font-sans);font-size:.9rem;line-height:1.5}
.document th,.document td{padding:.55rem .75rem;text-align:left;vertical-align:top;border:1px solid var(--border)}
.document th{background:var(--surface-subtle);font-weight:680;color:var(--text-strong)}
.document th p,.document td p{margin:0}
.document::after{content:"";display:table;clear:both}
@media(max-width:42rem){
  body{padding:.75rem .75rem 2.5rem}
  .details{grid-template-columns:1fr;gap:.15rem}
  .details dd{margin-bottom:.75rem}
  .document img[style*="float" i],.document figure[data-type="image"][style*="float" i]{float:none!important;width:auto!important;max-width:100%;margin:0 auto 1rem!important}
}
@media print{
  :root{--bg:#fff;--surface:#fff;--surface-subtle:#f7f8fa;--text:#111;--text-strong:#000;--text-muted:#444;--border:#bbb;--border-subtle:#ddd}
  .search,script{display:none}
  body{max-width:none;padding:0;background:#fff}
  .archive-header,.record,.panel,.document{box-shadow:none;break-inside:avoid-page}
  .document details:not([open])>:not(summary){display:block}
}
""".strip()


def _filter_image_layout_style(raw: object) -> str | None:
    """Keep only inert image sizing/float layout declarations."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    kept: list[str] = []
    for declaration in raw.split(";"):
        if ":" not in declaration:
            continue
        prop, val = declaration.split(":", 1)
        prop = prop.strip().casefold()
        val = " ".join(val.strip().split())
        if not val or "url(" in val.casefold() or "expression" in val.casefold():
            continue
        if prop == "display" and val == "block":
            kept.append("display: block")
        elif prop == "float" and val in {"left", "right", "none"}:
            kept.append(f"float: {val}")
        elif prop == "width" and SAFE_LENGTH_PATTERN.fullmatch(val):
            kept.append(f"width: {val}")
        elif prop in {"margin", "margin-left", "margin-right"}:
            tokens = val.split()
            if 1 <= len(tokens) <= 4 and all(SAFE_MARGIN_TOKEN.fullmatch(tok) for tok in tokens):
                kept.append(f"{prop}: {' '.join(tokens)}")
    return "; ".join(kept) if kept else None


def _canonical_code_language(raw: object) -> str | None:
    if isinstance(raw, (list, tuple)):
        tokens = [str(item) for item in raw]
    elif isinstance(raw, str):
        tokens = raw.split()
    else:
        return None
    for token in tokens:
        match = CODE_LANGUAGE_PATTERN.fullmatch(token.strip())
        if match:
            return match.group(1).lower()
    return None


def _clean_span_attr(raw: object) -> str | None:
    try:
        span = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return str(span) if 1 < span <= 100 else None


def sanitize_stored_html(
    value: str,
    *,
    page_path: str,
    identities: set[tuple[str, str, str]],
    assets: Mapping[str, str] | None = None,
) -> str:
    """Keep inert document markup and rewrite known portable links locally."""
    from installer.package_install import install_if_missing

    install_if_missing(
        "bs4",
        "HTML parser for portable archive documents",
        package_name="beautifulsoup4",
    )
    from bs4 import BeautifulSoup, Comment

    soup = BeautifulSoup(str(value or ""), "html.parser")
    for comment in soup.find_all(string=lambda node: isinstance(node, Comment)):
        comment.extract()

    # Capture checkbox checked state and remove TipTap editor input/label scaffolding
    # before general tag filtering so task lists render cleanly as inert HTML.
    for task_item in list(soup.find_all("li")):
        if str(task_item.attrs.get("data-type") or "") != "taskItem":
            continue
        raw_checked = task_item.attrs.get("data-checked")
        checked = str(raw_checked).casefold() == "true" if raw_checked is not None else False
        for label in list(task_item.find_all("label", recursive=False)):
            checkbox = label.find("input", attrs={"type": "checkbox"})
            if checkbox is not None and checkbox.has_attr("checked") and raw_checked is None:
                checked = True
            label.decompose()
        for checkbox in list(task_item.find_all("input", recursive=False)):
            if checkbox.has_attr("checked") and raw_checked is None:
                checked = True
            checkbox.decompose()
        task_item.attrs["data-checked"] = "true" if checked else "false"

    for tag in list(soup.find_all(True)):
        if tag.parent is None:
            continue
        name = tag.name.casefold()
        if name not in ALLOWED_TAGS:
            tag.decompose() if name in DROP_CONTENT_TAGS else tag.unwrap()
            continue

        new_attrs: dict[str, str] = {}
        if name == "a":
            for attr in ("href", "title"):
                if attr in tag.attrs and tag.attrs[attr] is not None:
                    new_attrs[attr] = str(tag.attrs[attr])
        elif name == "img":
            for attr in ("src", "alt", "title"):
                if attr in tag.attrs and tag.attrs[attr] is not None:
                    new_attrs[attr] = str(tag.attrs[attr])
            layout = _filter_image_layout_style(tag.attrs.get("style"))
            if layout:
                new_attrs["style"] = layout
            new_attrs["loading"] = "lazy"
        elif name == "figure":
            if str(tag.attrs.get("data-type") or "") == "image":
                new_attrs["data-type"] = "image"
            layout = _filter_image_layout_style(tag.attrs.get("style"))
            if layout:
                new_attrs["style"] = layout
        elif name == "aside":
            if str(tag.attrs.get("data-type") or "") == "callout":
                new_attrs["data-type"] = "callout"
                kind = str(tag.attrs.get("data-callout") or "note").strip().casefold()
                new_attrs["data-callout"] = kind if kind in CALLOUT_KINDS else "note"
        elif name == "details":
            if tag.has_attr("open"):
                new_attrs["open"] = ""
        elif name == "ul":
            if str(tag.attrs.get("data-type") or "") == "taskList":
                new_attrs["data-type"] = "taskList"
        elif name == "li":
            if str(tag.attrs.get("data-type") or "") == "taskItem":
                new_attrs["data-type"] = "taskItem"
                checked = str(tag.attrs.get("data-checked") or "false").casefold() == "true"
                new_attrs["data-checked"] = "true" if checked else "false"
        elif name == "code":
            lang = _canonical_code_language(tag.attrs.get("class"))
            if lang:
                new_attrs["class"] = f"language-{lang}"
        elif name in {"td", "th"}:
            for attr in ("colspan", "rowspan"):
                cleaned = _clean_span_attr(tag.attrs.get(attr))
                if cleaned:
                    new_attrs[attr] = cleaned

        tag.attrs.clear()
        tag.attrs.update(new_attrs)

        for attribute in ("href", "src"):
            if attribute not in tag.attrs:
                continue
            raw = str(tag.attrs.get(attribute) or "").strip()
            if not raw:
                del tag.attrs[attribute]
                if name == "a":
                    tag.unwrap()
                elif name == "img":
                    tag.decompose()
                continue
            if raw in (assets or {}):
                tag.attrs[attribute] = posixpath.relpath(
                    (assets or {})[raw], posixpath.dirname(page_path)
                )
            else:
                rewritten = _rewrite_reference_url(raw, page_path, identities)
                if rewritten:
                    tag.attrs[attribute] = rewritten
                else:
                    del tag.attrs[attribute]
                    if name == "a":
                        tag.unwrap()
                    elif name == "img":
                        if raw.startswith("missing-asset:"):
                            placeholder = soup.new_tag("span", attrs={"class": "missing"})
                            placeholder.string = "[Unavailable image]"
                            tag.replace_with(placeholder)
                        else:
                            tag.decompose()

    # Drop empty figures left behind after stripping disallowed remote images.
    for figure in list(soup.find_all("figure")):
        if not figure.find("img") and not figure.find(class_="missing") and not figure.get_text(strip=True):
            figure.decompose()

    # Promote language label to parent <pre data-language="..."> for clean header styling.
    for pre in soup.find_all("pre"):
        code = pre.find("code", recursive=False)
        if code is not None:
            lang = _canonical_code_language(code.attrs.get("class"))
            if lang:
                pre.attrs["data-language"] = lang

    # Wrap tables in a horizontal scroll container so wide tables stay readable.
    for table in list(soup.find_all("table")):
        if table.find_parent("table") is not None:
            continue
        wrapper = soup.new_tag("div", attrs={"class": "table-scroll"})
        table.wrap(wrapper)

    return str(soup)


def _rewrite_reference_url(value, page_path, identities):
    if REMOTE_PATTERN.search(value) or value.casefold().startswith(("javascript:", "data:")):
        return None
    match = REFERENCE_PATTERN.fullmatch(value.strip("#/"))
    if not match:
        return value if value.startswith("#") and not value.startswith("#/") else None
    try:
        identity = (
            unportable_name(match.group("namespace")) if match.group("namespace") else "",
            unportable_name(match.group("type")),
            unportable_name(match.group("id")),
        )
    except DataLifecycleError:
        return None
    if identity not in identities:
        return None
    target = f"site/{portable_name(identity[1])}/{portable_name(identity[2])}/index.html"
    return posixpath.relpath(target, posixpath.dirname(page_path))


class OfflineHTMLBuilder:
    """Render presentation pages using only already-portable records and assets."""

    def __init__(
        self,
        root: str | Path,
        *,
        backup_id: str,
        created_at: str,
        consistency: str,
        warnings: Iterable[Mapping[str, object]] = (),
    ) -> None:
        self.root = Path(root)
        self.backup_id = backup_id
        self.created_at = created_at
        self.consistency = consistency
        self.warnings = list(warnings)

    def build(
        self, records: Iterable[_Record], assets: Iterable[ArchiveAsset] = ()
    ) -> BuildResult:
        all_records = list(records)
        self._all_records = {
            self._identity(record): record for record in all_records
        }
        self._records = all_records
        navigable_records = [
            record for record in all_records if self._is_navigable_record(record)
        ]
        self._records_by_identity = {
            self._identity(record): record for record in navigable_records
        }
        self._identity_set = set(self._all_records)
        navigable_identities = set(self._records_by_identity)
        self._assets = {asset["logical_id"]: asset for asset in assets}
        sections = defaultdict(list)
        search = []
        pages = []
        for record in self._records:
            identity = record["identity"]
            semantic_type = identity["type"]
            title = self._title(record)
            relative = PurePosixPath(
                "site", portable_name(semantic_type), portable_name(identity["id"]), "index.html"
            )
            self._write(
                relative,
                self._record_page(record, title, relative.as_posix()),
            )
            pages.append(relative.as_posix())
            if self._identity(record) not in navigable_identities:
                continue
            sections[semantic_type].append((title, relative.as_posix(), record))
            search.append(
                {
                    "title": title,
                    "type": self._type_label(semantic_type),
                    "kind": semantic_type,
                    "id": identity["id"],
                    "text": self._search_text(record),
                    "url": posixpath.relpath(relative.as_posix(), "site"),
                }
            )
        index = self._index_page(sections)
        self._write(PurePosixPath("site", "index.html"), index)
        search_payload = "window.LAGNIAPPE_SEARCH_INDEX=" + json.dumps(
            search, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ) + ";\n" + """const q=document.getElementById('search'),out=document.getElementById('search-results');
q?.addEventListener('input',()=>{const value=q.value.trim().toLowerCase();out.textContent='';if(!value)return;
for(const item of window.LAGNIAPPE_SEARCH_INDEX.filter(x=>(x.title+' '+x.type+' '+x.text).toLowerCase().includes(value)).slice(0,50)){
const li=document.createElement('li'),a=document.createElement('a'),tag=document.createElement('span');
a.href=item.url;a.textContent=item.title;tag.className='tag tag-neutral';tag.textContent=item.type;
li.append(a,tag);out.append(li);}});
"""
        self._write(PurePosixPath("site", "search-index.js"), search_payload)
        return {"pages": len(pages) + 1, "paths": ["site/index.html", *pages, "site/search-index.js"]}

    def _index_page(self, sections):
        content = [
            "<header class='archive-header'><p class='eyebrow'>Private portable archive</p>"
            "<h1>Lagniappe archive</h1>"
            f"<p class='summary'>Created {self._render_datetime(self.created_at)} from backup "
            f"<code>{html_stdlib.escape(self.backup_id)}</code>. The database and exact "
            "referenced file versions are bound to the selected backup snapshot.</p></header>",
            "<div class='search'><label for='search'>Search archive"
            "<input id='search' type='search' placeholder='Filter projects, categories, pages, tasks, notes, and form answers…' autocomplete='off'>"
            "</label><ul id='search-results' aria-live='polite'></ul></div>",
        ]
        if self.warnings:
            asset_failure = any(
                warning.get("code") == "asset-unavailable"
                for warning in self.warnings
            )
            explanation = (
                "One or more optional files could not be included."
                if asset_failure
                else "No archived file failed to download."
            )
            content.append(
                f"<p class='warning'>{len(self.warnings)} conversion notice "
                f"categor{'y was' if len(self.warnings) == 1 else 'ies were'} recorded. "
                f"{explanation} <a href='../README.md'>Review the details</a>.</p>"
            )
        cards = []
        for semantic_type, label in INDEX_SECTIONS:
            values = sorted(
                sections.get(semantic_type, []),
                key=lambda item: item[0].casefold(),
            )
            if not values:
                continue
            items = []
            for title, path, record in values:
                summary = self._record_summary(record)
                items.append(
                    f"<li><a href='{html_stdlib.escape(posixpath.relpath(path, 'site'))}'>"
                    f"{html_stdlib.escape(title)}</a>"
                    f"{f'<small>{html_stdlib.escape(summary)}</small>' if summary else ''}</li>"
                )
            cards.append(
                f"<section class='panel' data-kind='{html_stdlib.escape(semantic_type)}'>"
                f"<h2>{html_stdlib.escape(label)} ({len(values)})</h2>"
                f"<ul class='record-list'>{''.join(items)}</ul></section>"
            )
        content.append(f"<main class='grid'>{''.join(cards)}</main>")
        script = "<script src='search-index.js'></script>"
        return self._document("Lagniappe archive", "".join(content) + script)

    def _record_page(self, record, title, page_path):
        identity = record["identity"]
        semantic_type = identity["type"]
        sensitive = semantic_type == "message_conversation"
        badges = []
        properties = record["properties"]
        if properties.get("active") is False:
            badges.append("inactive")
        if properties.get("public") is False or properties.get("visibility") == "private":
            badges.append("private")
        if semantic_type == "task":
            badges.append("completed" if properties.get("completed") else "open")
        if semantic_type == "form" and properties.get("form_type"):
            badges.append(f"{str(properties['form_type']).replace('_', ' ')} form")
        if sensitive:
            badges.append("sensitive private content")
        badge_html = (
            f"<div class='badges'>{''.join(f'<span>{html_stdlib.escape(badge)}</span>' for badge in badges)}</div>"
            if badges
            else ""
        )
        renderers = {
            "category": self._category_content,
            "project": self._project_content,
            "model": self._model_content,
            "page": self._page_content,
            "task": self._task_content,
            "file": self._file_content,
            "form": self._form_content,
            "note": self._note_content,
            "report": self._report_content,
        }
        content = renderers.get(semantic_type, self._generic_content)(record, page_path)
        children = self._render_children(record, page_path)
        footer_parts = []
        if properties.get("created") and properties.get("created") != properties.get("modified"):
            footer_parts.append(f"<span>Created {self._render_value(properties['created'], page_path)}</span>")
        if properties.get("modified"):
            footer_parts.append(f"<span>Last updated {self._render_value(properties['modified'], page_path)}</span>")
        metadata = f"<footer class='meta'>{''.join(footer_parts)}</footer>" if footer_parts else ""
        body = (
            f"{self._breadcrumbs(record, page_path)}"
            f"<article class='record {'sensitive' if sensitive else ''}' data-kind='{html_stdlib.escape(semantic_type)}'>"
            f"<p class='eyebrow'>{html_stdlib.escape(self._type_label(semantic_type))}</p>"
            f"<h1>{html_stdlib.escape(title)}</h1>"
            f"{badge_html}{content}{children}{metadata}</article>"
        )
        return self._document(title, body)

    def _category_content(self, record, page_path):
        pages = self._dedupe_records(
            [
                *self._related("page", "model", record),
                *self._related("page", "categories", record),
            ]
        )
        content = [self._description(record)]
        forms = self._records_for_references(record["properties"].get("forms"), semantic_type="form")
        if forms:
            content.append(self._record_list("Forms", forms, page_path))
        content.append(
            self._record_list(
                "Pages",
                pages,
                page_path,
                empty="No pages were archived in this category.",
            )
        )
        return "".join(content)

    def _project_content(self, record, page_path):
        properties = record["properties"]
        content = [self._description(record)]
        document = (properties.get("assets") or {}).get("document")
        if document:
            content.append(self._render_value(document, page_path))
        models = self._related("model", "project", record)
        model_items = []
        for model in models:
            tracked = self._related("task", "model", model)
            model_desc = self._description(model)
            model_items.append(
                "<div class='nested' data-kind='model'>"
                f"<h3>{self._record_link(model, page_path)}</h3>"
                f"{model_desc}"
                f"{self._record_list('Tracked tasks', tracked, page_path, empty='No tracked tasks were archived.')}"
                "</div>"
            )
        content.append(
            "<section class='panel'><h2>Model tasks</h2>"
            f"{''.join(model_items) if model_items else '<p class=\'empty\'>No model tasks were archived.</p>'}"
            "</section>"
        )
        direct_tasks = [
            task
            for task in self._related("task", "project", record)
            if not self._reference_identity(task["properties"].get("model"))
        ]
        if direct_tasks:
            content.append(self._record_list("Other project tasks", direct_tasks, page_path))
        return "".join(content)

    def _model_content(self, record, page_path):
        return self._description(record) + self._record_list(
            "Tracked tasks",
            self._related("task", "model", record),
            page_path,
            empty="No tracked tasks were archived.",
        )

    def _page_content(self, record, page_path):
        properties = record["properties"]
        content = [self._description(record)]
        model_id = self._reference_identity(properties.get("model"))
        extra_categories = [
            cat
            for cat in self._records_for_references(
                properties.get("categories"), semantic_type="category"
            )
            if self._identity(cat) != model_id
        ]
        if extra_categories:
            cat_links = ", ".join(self._record_link(cat, page_path) for cat in extra_categories)
            content.append(self._details([("Also in categories", cat_links)]))
        asset_values = properties.get("assets") or {}
        image = asset_values.get("image") or asset_values.get("photo")
        if image:
            content.append(
                "<section class='panel media'><h2>Image</h2>"
                f"{self._render_value(image, page_path)}</section>"
            )
        submission_html = self._render_submission_section(record, page_path)
        if submission_html:
            content.append(submission_html)
        document = asset_values.get("document")
        if document:
            content.append(self._render_value(document, page_path))
        content.append(
            self._record_list(
                "Tasks",
                self._related("task", "page", record),
                page_path,
            )
        )
        notes_html = self._render_page_notes(record, page_path)
        if notes_html:
            content.append(notes_html)
        content.append(
            self._record_list(
                "Files",
                self._related("file", "pages", record),
                page_path,
            )
        )
        return "".join(content)

    def _task_content(self, record, page_path):
        properties = record["properties"]
        rows = [("Status", "Completed" if properties.get("completed") else "Open")]
        for label, name in (
            ("Page", "page"),
            ("Model task", "model"),
            ("Project", "project"),
            ("Form", "form"),
            ("Due", "due_date"),
            ("Completed", "completed_on"),
            ("Completed by", "completed_by"),
            ("Assigned to", "assigned_to"),
        ):
            if properties.get(name):
                rows.append((label, self._render_value(properties[name], page_path)))
        schedule = self._schedule_label(properties.get("schedule"))
        if schedule:
            rows.append(("Repeats", html_stdlib.escape(schedule)))
        content = [self._description(record), self._details(rows)]
        submission_html = self._render_submission_section(record, page_path)
        if submission_html:
            content.append(submission_html)
        content.append(
            self._record_list(
                "Files",
                self._related("file", "pages", record),
                page_path,
            )
        )
        return "".join(content)

    def _file_content(self, record, page_path):
        content = [self._description(record)]
        file_asset = (record["properties"].get("assets") or {}).get("file")
        if file_asset:
            content.append(
                "<section class='panel'><h2>Download</h2>"
                f"{self._render_value(file_asset, page_path)}</section>"
            )
        content.append(
            self._record_list(
                "Attached to",
                self._records_for_references(record["properties"].get("pages")),
                page_path,
            )
        )
        return "".join(content)

    def _form_content(self, record, page_path):
        properties = record["properties"]
        content = [self._description(record)]
        schema = self._parse_json_list(properties.get("schema")) or []
        details = []
        if properties.get("form_type"):
            details.append(("Form type", html_stdlib.escape(str(properties["form_type"]).replace("_", " ").title())))
        if properties.get("categories"):
            details.append(("Categories", self._render_value(properties["categories"], page_path)))
        if properties.get("projects"):
            details.append(("Projects", self._render_value(properties["projects"], page_path)))
        if details:
            content.append(self._details(details))
        if not schema:
            content.append(
                "<section class='panel'><h2>Form fields</h2>"
                "<p class='empty'>No form fields were archived.</p></section>"
            )
            return "".join(content)
        rows = []
        for field in schema:
            if not isinstance(field, dict):
                continue
            title = self._unescape_text(str(field.get("title") or field.get("id") or "Field"))
            required_badge = " <span class='tag tag-required'>required</span>" if field.get("required") else ""
            type_label = self._schema_field_type_label(field)
            summary = self._schema_field_details(field)
            rows.append(
                f"<tr><td><strong>{html_stdlib.escape(title)}</strong>{required_badge}</td>"
                f"<td><span class='tag tag-neutral'>{html_stdlib.escape(type_label)}</span></td>"
                f"<td>{summary}</td></tr>"
            )
        content.append(
            f"<section class='panel'><h2>Form fields ({len(rows)})</h2>"
            "<div class='table-scroll'><table class='data-table'>"
            "<thead><tr><th>Field</th><th>Type</th><th>Details</th></tr></thead>"
            f"<tbody>{''.join(rows)}</tbody></table></div></section>"
        )
        return "".join(content)

    def _note_content(self, record, page_path):
        properties = record["properties"]
        content = []
        body = properties.get("body")
        if isinstance(body, str) and body.strip():
            content.append(
                f"<div class='panel'><div class='pre-wrap'>{html_stdlib.escape(self._unescape_text(body.strip()))}</div></div>"
            )
        photo = (properties.get("assets") or {}).get("photo")
        if photo:
            content.append(
                "<section class='panel media'><h2>Photo</h2>"
                f"{self._render_value(photo, page_path)}</section>"
            )
        rows = []
        parent_ref = properties.get("parent") or properties.get("page")
        if parent_ref:
            rows.append(("Page", self._render_value(parent_ref, page_path)))
        for label, name in (
            ("Author", "user"),
            ("Scope", "scope"),
            ("Visibility", "visibility"),
        ):
            if not self._empty(properties.get(name)):
                rows.append((label, self._render_value(properties[name], page_path)))
        if rows:
            content.append(self._details(rows))
        return "".join(content)

    def _report_content(self, record, page_path):
        properties = record["properties"]
        content = [self._description(record)]
        rows = []
        for label, name in (
            ("Status", "status"),
            ("Summary", "summary"),
            ("Instructions", "instructions"),
            ("Body", "body"),
            ("Note", "note"),
            ("Error", "error"),
            ("Page", "parent"),
            ("Page", "page"),
            ("Author", "user"),
            ("Input files", "input_files"),
        ):
            if name == "page" and properties.get("parent"):
                continue
            value = properties.get(name)
            if not self._empty(value):
                rendered = (
                    f"<div class='pre-wrap'>{html_stdlib.escape(self._unescape_text(value))}</div>"
                    if isinstance(value, str) and name in {"summary", "instructions", "body", "note", "error"}
                    else self._render_value(value, page_path)
                )
                rows.append((label, rendered))
        if rows:
            content.append(self._details(rows))
        return "".join(content)

    def _generic_content(self, record, page_path):
        properties = record["properties"]
        fields = {
            "user": (("Email", "email"), ("Owner", "owner"), ("Timezone", "timezone"), ("Last login", "last_login")),
            "group": (("Description", "description"), ("Members", "members")),
            "public_group": (("Description", "description"), ("Members", "members")),
            "message_conversation": (("Description", "description"),),
        }.get(record["identity"]["type"], (("Description", "description"),))
        rows = [
            (label, self._render_value(properties[name], page_path))
            for label, name in fields
            if not self._empty(properties.get(name))
        ]
        return self._details(rows) if rows else ""

    def _render_page_notes(self, record, page_path):
        target_id = self._identity(record)
        notes = []
        seen: set[tuple[str, str, str]] = set()
        for candidate in self._records:
            if candidate["identity"]["type"] != "note":
                continue
            note_id = self._identity(candidate)
            if note_id in seen:
                continue
            props = candidate["properties"]
            matches = (
                self._contains_reference(props.get("parent"), target_id)
                or self._contains_reference(props.get("page"), target_id)
                or any(
                    self._reference_identity(ancestor) == target_id
                    for ancestor in (candidate["identity"].get("ancestors") or [])
                )
            )
            if matches:
                seen.add(note_id)
                notes.append(candidate)
        if not notes:
            return ""
        def _note_created_key(item):
            created = item["properties"].get("created")
            return str(created.get("$datetime") or "") if isinstance(created, dict) else ""

        notes.sort(key=_note_created_key, reverse=True)
        cards = []
        for note in notes:
            props = note["properties"]
            explicit_title = ""
            for key in ("name", "title"):
                raw_title = props.get(key)
                if isinstance(raw_title, str) and raw_title.strip():
                    explicit_title = self._unescape_text(raw_title.strip())
                    break
            navigable = self._identity(note) in self._records_by_identity
            meta_bits = []
            if props.get("user"):
                meta_bits.append(self._render_value(props["user"], page_path))
            if props.get("created"):
                meta_bits.append(self._render_value(props["created"], page_path))
            if props.get("visibility") == "private":
                meta_bits.append("<span class='tag tag-neutral'>private</span>")
            heading_html = ""
            if explicit_title:
                heading_html = (
                    f"<h3>{self._record_link(note, page_path)}</h3>"
                    if navigable
                    else f"<h3>{html_stdlib.escape(explicit_title)}</h3>"
                )
            elif navigable:
                target = f"site/{portable_name(note['identity']['type'])}/{portable_name(note['identity']['id'])}/index.html"
                href = posixpath.relpath(target, posixpath.dirname(page_path))
                meta_bits.append(f"<a href='{html_stdlib.escape(href)}'>Open note</a>")
            body_text = props.get("body")
            body_html = (
                f"<div class='note-body'>{html_stdlib.escape(self._unescape_text(body_text.strip()))}</div>"
                if isinstance(body_text, str) and body_text.strip()
                else ""
            )
            note_assets = props.get("assets")
            photo = note_assets.get("photo") if isinstance(note_assets, dict) else None
            photo_html = f"<div class='media'>{self._render_value(photo, page_path)}</div>" if photo else ""
            meta_line = f"<div class='nested-meta'>{' · '.join(meta_bits)}</div>" if meta_bits else ""
            cards.append(
                f"<article class='nested note-card' data-kind='note'>"
                f"{heading_html}{meta_line}{body_html}{photo_html}</article>"
            )
        return (
            f"<section class='panel'><h2>Notes ({len(notes)})</h2>"
            f"{''.join(cards)}</section>"
        )

    def _render_children(self, record, page_path):
        sections = []
        labels = {
            "task_history": "Task history",
            "document_history": "Pinned document versions",
            "message": "Messages",
        }
        for child_type, children in sorted((record.get("children") or {}).items()):
            items = []
            for child in children:
                properties = child["properties"]
                fallback_title = {
                    "message": "Message",
                    "document_history": "Pinned document version",
                }.get(child_type, "Completed task")
                title = properties.get("name") or fallback_title
                body = properties.get("body") or properties.get("description")
                details = []
                for label, name in (
                    ("From", "user"),
                    ("From", "sender"),
                    ("Completed", "completed_on"),
                    ("Completed by", "completed_by"),
                    ("Created", "created"),
                ):
                    if name == "sender" and properties.get("user"):
                        continue
                    if properties.get(name):
                        details.append(
                            (label, self._render_value(properties[name], page_path))
                        )
                submission_html = ""
                if child_type == "task_history":
                    submission_html = self._render_submission_body(
                        properties,
                        page_path,
                        parent_record=record,
                    )
                    attached_files = self._records_for_references(
                        properties.get("files"), semantic_type="file"
                    )
                    if attached_files:
                        file_links = ", ".join(
                            self._record_link(item, page_path) for item in attached_files
                        )
                        details.append(("Files", file_links))
                document = ""
                if child_type == "document_history":
                    document_asset = (properties.get("assets") or {}).get("document")
                    if document_asset:
                        document = self._render_value(document_asset, page_path)
                body_html = (
                    f"<p class='pre-wrap'>{html_stdlib.escape(self._unescape_text(str(body)))}</p>"
                    if body
                    else ""
                )
                items.append(
                    f"<article class='nested {'sensitive' if child_type == 'message' else ''}' "
                    f"data-kind='{'message_conversation' if child_type == 'message' else record['identity']['type']}'>"
                    f"<h3>{html_stdlib.escape(self._unescape_text(str(title)))}</h3>"
                    f"{body_html}{self._details(details)}{submission_html}{document}</article>"
                )
            sections.append(
                f"<section class='panel'><h2>{html_stdlib.escape(labels.get(child_type, child_type.replace('_', ' ').title()))} ({len(children)})</h2>"
                f"{''.join(items)}</section>"
            )
        return "".join(sections)

    def _render_submission_section(self, record, page_path):
        properties = record["properties"]
        form_record = self._resolve_form_record(properties)
        body = self._render_submission_body(properties, page_path)
        if not body:
            return ""
        form_meta = ""
        if form_record is not None:
            if self._identity(form_record) in self._records_by_identity:
                form_meta = f"<span class='panel-meta'>Form: {self._record_link(form_record, page_path)}</span>"
            else:
                form_meta = f"<span class='panel-meta'>Form: {html_stdlib.escape(self._title(form_record))}</span>"
        return (
            "<section class='panel'>"
            f"<div class='panel-header'><h2>Form answers</h2>{form_meta}</div>"
            f"{body}</section>"
        )

    def _render_submission_body(self, properties, page_path, *, parent_record=None):
        submission, envelope_form = self._extract_submission(properties)
        if not submission:
            return ""
        form_record = self._resolve_form_record(
            properties,
            parent_record=parent_record,
            fallback_form_ref=envelope_form,
        )
        schema = (
            self._parse_json_list(form_record["properties"].get("schema")) or []
            if form_record is not None
            else []
        )
        assets_map = properties.get("assets") if isinstance(properties.get("assets"), dict) else {}
        rows: list[tuple[str, str]] = []
        consumed: set[str] = set()
        for field in schema:
            if not isinstance(field, dict):
                continue
            field_id = field.get("id")
            if not isinstance(field_id, str) or not field_id:
                continue
            field_type = self._normalized_field_type(field)
            if field_type == "html":
                consumed.add(field_id)
                continue
            label = self._unescape_text(str(field.get("title") or field_id))
            if field_type == "status":
                statuses = self._evaluate_status_field(field, submission)
                if statuses:
                    pills = "".join(
                        f"<li>{html_stdlib.escape(self._unescape_text(text))}</li>"
                        for text in statuses
                    )
                    rows.append((label, f"<ul class='pill-list'>{pills}</ul>"))
                consumed.add(field_id)
                continue
            if field_id not in submission:
                if field_type == "signature" and field_id in assets_map:
                    rendered = self._render_value(assets_map[field_id], page_path)
                    if rendered:
                        rows.append((label, rendered))
                        consumed.add(field_id)
                continue
            consumed.add(field_id)
            rendered = self._render_submission_field(
                field,
                submission[field_id],
                page_path,
                assets_map=assets_map,
            )
            if rendered:
                rows.append((label, rendered))

        for raw_key, raw_value in submission.items():
            if raw_key in consumed:
                continue
            rendered = self._render_untyped_submission_value(
                raw_key, raw_value, page_path, assets_map=assets_map
            )
            if rendered:
                rows.append((self._humanize_field_key(raw_key), rendered))

        return self._details(rows)

    def _extract_submission(self, properties):
        submission = self._parse_json_object(properties.get("submission"))
        if submission:
            return submission, None
        envelope = self._parse_json_object(properties.get("completed_submission"))
        if isinstance(envelope, dict):
            nested = envelope.get("submission")
            parsed = self._parse_json_object(nested)
            if parsed:
                return parsed, envelope.get("form_key")
        return None, None

    def _resolve_form_record(self, properties, *, parent_record=None, fallback_form_ref=None):
        explicit_form = properties.get("form")
        candidates = [explicit_form, fallback_form_ref]
        if explicit_form is None and parent_record is not None:
            candidates.append(parent_record["properties"].get("form"))
        for candidate in candidates:
            identity = self._parse_portable_reference(candidate)
            if identity is not None:
                found = self._all_records.get(identity)
                if found is not None and found["identity"]["type"] == "form":
                    return found
        return None

    @staticmethod
    def _normalized_field_type(field: Mapping[str, object]) -> str:
        raw_type = str(field.get("type") or "").strip().casefold()
        if raw_type == "input":
            input_type = str(field.get("input") or "text").strip().casefold()
            return input_type if input_type in _INPUT_FIELD_TYPES else "text"
        return raw_type

    def _schema_field_type_label(self, field: Mapping[str, object]) -> str:
        field_type = self._normalized_field_type(field)
        if field_type == "link":
            return "Internal link" if field.get("location") == "in" else "External link"
        base = _FIELD_TYPE_LABELS.get(field_type, field_type.replace("_", " ").title() or "Field")
        if field_type == "select" and field.get("multiple"):
            return f"{base} (multiple)"
        return base

    def _schema_field_details(self, field: Mapping[str, object]) -> str:
        field_type = self._normalized_field_type(field)
        if field_type in {"select", "radio"}:
            options = field.get("options")
            if isinstance(options, list) and options:
                labels = [
                    self._unescape_text(str(opt.get("label") or opt.get("text") or opt.get("value") or ""))
                    for opt in options
                    if isinstance(opt, dict)
                ]
                labels = [item for item in labels if item]
                if labels:
                    return "<ul class='pill-list'>" + "".join(
                        f"<li class='tag-neutral'>{html_stdlib.escape(item)}</li>"
                        for item in labels
                    ) + "</ul>"
        elif field_type == "table":
            columns = field.get("columns")
            if isinstance(columns, list) and columns:
                titles = [
                    self._unescape_text(str(col.get("title") or col.get("id") or "Column"))
                    for col in columns
                    if isinstance(col, dict)
                ]
                if titles:
                    return f"<span class='muted'>Columns:</span> {html_stdlib.escape(', '.join(titles))}"
        elif field_type == "status":
            conditions = field.get("status")
            if isinstance(conditions, list) and conditions:
                labels = [
                    self._unescape_text(str(cond.get("text") or ""))
                    for cond in conditions
                    if isinstance(cond, dict) and cond.get("text")
                ]
                if labels:
                    return "<ul class='pill-list'>" + "".join(
                        f"<li class='tag-neutral'>{html_stdlib.escape(item)}</li>"
                        for item in labels
                    ) + "</ul>"
        placeholder = field.get("placeholder")
        if isinstance(placeholder, str) and placeholder.strip():
            return f"<span class='muted'>{html_stdlib.escape(self._unescape_text(placeholder.strip()))}</span>"
        return "<span class='muted'>—</span>"

    def _render_submission_field(self, field, value, page_path, *, assets_map):
        if value is None or value == "" or value == [] or value == {}:
            return ""
        field_id = str(field.get("id") or "")
        field_type = self._normalized_field_type(field)

        if field_type == "checkbox":
            return "Yes" if bool(value) else "No"

        if field_type == "textarea":
            return f"<div class='pre-wrap'>{html_stdlib.escape(self._unescape_text(str(value)))}</div>"

        if field_type == "date":
            return self._render_date_or_datetime(value)

        if field_type == "number":
            if isinstance(value, float) and value.is_integer():
                return html_stdlib.escape(str(int(value)))
            return html_stdlib.escape(self._unescape_text(str(value)))

        if field_type in {"text", "time", "email", "tel"}:
            return html_stdlib.escape(self._unescape_text(str(value)))

        if field_type in {"select", "radio"}:
            choices = self._option_labels(field)
            if isinstance(value, list):
                labels = [
                    choices.get(str(item), self._unescape_text(str(item)))
                    for item in value
                    if item not in (None, "")
                ]
                if not labels:
                    return ""
                return "<ul class='pill-list'>" + "".join(
                    f"<li>{html_stdlib.escape(label)}</li>" for label in labels
                ) + "</ul>"
            raw_str = str(value)
            return html_stdlib.escape(choices.get(raw_str, self._unescape_text(raw_str)))

        if field_type == "link":
            if field.get("location") == "in":
                return self._render_internal_link_value(value, page_path)
            return self._render_external_link_value(value)

        if field_type == "bookmark":
            parts = []
            link_html = self._render_external_link_value(value)
            if link_html:
                parts.append(link_html)
            if field_id and field_id in assets_map:
                parts.append(f"<div class='media'>{self._render_value(assets_map[field_id], page_path)}</div>")
            return "".join(parts)

        if field_type == "location":
            return self._render_location_value(value)

        if field_type == "signature":
            if field_id and field_id in assets_map:
                return f"<div class='media'>{self._render_value(assets_map[field_id], page_path)}</div>"
            if isinstance(value, dict) and "$asset" in value:
                return f"<div class='media'>{self._render_value(value, page_path)}</div>"
            return "Signed" if value else ""

        if field_type == "todo":
            return self._render_todo_value(value)

        if field_type == "table":
            return self._render_table_value(field, value, page_path, assets_map=assets_map)

        return self._render_untyped_submission_value(field_id, value, page_path, assets_map=assets_map)

    def _render_untyped_submission_value(self, key, value, page_path, *, assets_map):
        if value is None or value == "" or value == [] or value == {}:
            return ""
        if key in assets_map and isinstance(value, str) and value == key:
            return f"<div class='media'>{self._render_value(assets_map[key], page_path)}</div>"
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if isinstance(value, (int, float)):
            return html_stdlib.escape(str(value))
        if isinstance(value, str):
            ref_id = self._parse_portable_reference(value)
            if ref_id is not None:
                return self._render_identity_link(ref_id, page_path)
            missing = self._missing_reference_label(value)
            if missing is not None:
                return f"<span class='missing'>{html_stdlib.escape(missing)}</span>"
            text = self._unescape_text(value)
            if "\n" in text:
                return f"<div class='pre-wrap'>{html_stdlib.escape(text)}</div>"
            return html_stdlib.escape(text)
        if isinstance(value, dict):
            if any(tag in value for tag in ("$datetime", "$date", "$ref", "$missing_ref", "$asset", "$geopoint")):
                return self._render_value(value, page_path)
            if isinstance(value.get("items"), list):
                return self._render_todo_value(value)
            if isinstance(value.get("rows"), list):
                return self._render_table_value({"columns": []}, value, page_path, assets_map=assets_map)
            if value.get("url"):
                return self._render_external_link_value(value)
            if "id" in value and self._parse_portable_reference(value.get("id")) is not None:
                return self._render_internal_link_value(value, page_path)
            if value.get("address") or value.get("address2"):
                return self._render_location_value(value)
        if isinstance(value, list):
            if all(isinstance(item, dict) and "text" in item and "checked" in item for item in value):
                return self._render_todo_value({"items": value})
            rendered_items = [
                self._render_untyped_submission_value("", item, page_path, assets_map=assets_map)
                for item in value
            ]
            rendered_items = [item for item in rendered_items if item]
            if not rendered_items:
                return ""
            return "<ul>" + "".join(f"<li>{item}</li>" for item in rendered_items) + "</ul>"
        return self._render_value(value, page_path)

    def _render_internal_link_value(self, value, page_path):
        identity = self._parse_portable_reference(value)
        if identity is None and isinstance(value, dict):
            identity = self._parse_portable_reference(value.get("id"))
        if identity is not None:
            return self._render_identity_link(
                identity,
                page_path,
                fallback_label=(
                    self._unescape_text(str(value.get("name") or value.get("title") or ""))
                    if isinstance(value, dict)
                    else ""
                ),
            )
        if isinstance(value, dict):
            label = value.get("name") or value.get("title")
            if isinstance(label, str) and label.strip():
                return html_stdlib.escape(self._unescape_text(label.strip()))
            missing = self._missing_reference_label(value.get("id"))
            if missing:
                return f"<span class='missing'>{html_stdlib.escape(missing)}</span>"
        missing = self._missing_reference_label(value)
        if missing:
            return f"<span class='missing'>{html_stdlib.escape(missing)}</span>"
        return html_stdlib.escape(self._unescape_text(str(value)))

    def _render_external_link_value(self, value):
        if isinstance(value, str):
            cleaned = self._unescape_text(value.strip())
            return f"<code class='url-text'>{html_stdlib.escape(cleaned)}</code>" if cleaned else ""
        if not isinstance(value, dict):
            return html_stdlib.escape(self._unescape_text(str(value)))
        url = self._unescape_text(str(value.get("url") or "").strip())
        title = self._unescape_text(str(value.get("title") or value.get("name") or "").strip())
        if title and url and title != url:
            return (
                "<span class='external-link'>"
                f"<strong>{html_stdlib.escape(title)}</strong>"
                f"<code class='url-text'>{html_stdlib.escape(url)}</code></span>"
            )
        if url:
            return f"<code class='url-text'>{html_stdlib.escape(url)}</code>"
        if title:
            return html_stdlib.escape(title)
        return ""

    def _render_location_value(self, value):
        if isinstance(value, str):
            return html_stdlib.escape(self._unescape_text(value.strip()))
        if not isinstance(value, dict):
            return html_stdlib.escape(self._unescape_text(str(value)))
        address = self._unescape_text(str(value.get("address") or "").strip())
        address2 = self._unescape_text(str(value.get("address2") or "").strip())
        name = self._unescape_text(str(value.get("name") or "").strip())
        if address and address2 and address2.casefold() not in address.casefold():
            first, sep, rest = address.partition(",")
            formatted_address = f"{first}, {address2},{rest}" if sep else f"{address}, {address2}"
        else:
            formatted_address = address or address2
        if name and address and name.casefold() == address.casefold():
            name = ""
        display = f"{name}, {formatted_address}" if name and formatted_address else (name or formatted_address)
        return html_stdlib.escape(display)

    def _render_todo_value(self, value):
        parsed = self._parse_json_object(value) if isinstance(value, str) else value
        items_raw = parsed.get("items") if isinstance(parsed, dict) else parsed
        if not isinstance(items_raw, list):
            return html_stdlib.escape(self._unescape_text(str(value)))
        items = []
        checked_count = 0
        for item in items_raw:
            if isinstance(item, dict):
                text = self._unescape_text(str(item.get("text") or "").strip())
                checked = bool(item.get("checked"))
            else:
                text = self._unescape_text(str(item or "").strip())
                checked = False
            if not text:
                continue
            if checked:
                checked_count += 1
            items.append((text, checked))
        if not items:
            return ""
        summary = f"<div class='checklist-meta'>{checked_count} of {len(items)} complete</div>"
        li_html = "".join(
            f"<li data-checked='{'true' if checked else 'false'}'>{html_stdlib.escape(text)}</li>"
            for text, checked in items
        )
        return f"{summary}<ul class='checklist'>{li_html}</ul>"

    def _render_table_value(self, field, value, page_path, *, assets_map):
        parsed = self._parse_json_object(value) if isinstance(value, str) else value
        rows_raw = parsed.get("rows") if isinstance(parsed, dict) else parsed
        if not isinstance(rows_raw, list):
            return ""
        row_dicts = [row for row in rows_raw if isinstance(row, dict) and any(v not in (None, "", [], {}) for v in row.values())]
        if not row_dicts:
            return ""
        columns = [
            col for col in (field.get("columns") or [])
            if isinstance(col, dict) and isinstance(col.get("id"), str) and col.get("id")
        ]
        known_ids = {str(col["id"]) for col in columns}
        extra_ids: list[str] = []
        for row in row_dicts:
            for col_id in row:
                if col_id not in known_ids and col_id not in extra_ids:
                    extra_ids.append(col_id)
        all_columns: list[tuple[str, str, dict[str, object] | None]] = [
            (str(col["id"]), self._unescape_text(str(col.get("title") or col["id"])), col)
            for col in columns
        ]
        all_columns.extend((col_id, self._humanize_field_key(col_id), None) for col_id in extra_ids)
        headers = "".join(f"<th>{html_stdlib.escape(title)}</th>" for _cid, title, _col in all_columns)
        body_rows = []
        for row in row_dicts:
            cells = []
            for col_id, _title, col_def in all_columns:
                raw_cell = row.get(col_id)
                if col_def is not None:
                    cell_html = self._render_submission_field(
                        col_def, raw_cell, page_path, assets_map=assets_map
                    )
                else:
                    cell_html = self._render_untyped_submission_value(
                        col_id, raw_cell, page_path, assets_map=assets_map
                    )
                cells.append(f"<td>{cell_html}</td>")
            body_rows.append(f"<tr>{''.join(cells)}</tr>")
        return (
            "<div class='table-scroll'><table class='data-table'>"
            f"<thead><tr>{headers}</tr></thead>"
            f"<tbody>{''.join(body_rows)}</tbody></table></div>"
        )

    @staticmethod
    def _evaluate_status_field(field: Mapping[str, object], submission: Mapping[str, object]) -> list[str]:
        conditions = field.get("status")
        if not isinstance(conditions, list):
            return []
        active: list[str] = []
        for condition in conditions:
            if not isinstance(condition, dict):
                continue
            ref_id = condition.get("id")
            text = condition.get("text")
            if not isinstance(ref_id, str) or not isinstance(text, str) or not text.strip():
                continue
            field_value = submission.get(ref_id)
            if condition.get("type") == "checkbox":
                expected = bool(condition.get("value", condition.get("checked", True)))
                matched = bool(field_value) is expected
            else:
                expected = condition.get("value", condition.get("checked"))
                if isinstance(field_value, list):
                    matched = (
                        any(item in field_value for item in expected)
                        if isinstance(expected, list)
                        else expected in field_value
                    )
                else:
                    matched = field_value == expected
            if matched:
                active.append(text.strip())
        return active

    def _option_labels(self, field: Mapping[str, object]) -> dict[str, str]:
        options = field.get("options")
        if not isinstance(options, list):
            return {}
        mapping: dict[str, str] = {}
        for option in options:
            if not isinstance(option, dict):
                continue
            opt_val = option.get("value")
            opt_label = option.get("label") or option.get("text")
            if isinstance(opt_val, str) and isinstance(opt_label, str) and opt_label.strip():
                mapping[opt_val] = self._unescape_text(opt_label.strip())
        return mapping

    def _render_identity_link(self, identity, page_path, *, fallback_label=""):
        record = self._records_by_identity.get(identity)
        if record is not None:
            return self._record_link(record, page_path)
        hidden = self._all_records.get(identity)
        if hidden is not None:
            return html_stdlib.escape(self._title(hidden))
        if fallback_label:
            return html_stdlib.escape(fallback_label)
        return "<span class='missing'>Unavailable reference</span>"

    def _render_date_or_datetime(self, value):
        if isinstance(value, dict):
            if "$datetime" in value:
                return self._render_date_string(str(value["$datetime"]))
            if "$date" in value:
                return self._render_date_string(str(value["$date"]))
        if isinstance(value, str):
            return self._render_date_string(self._unescape_text(value.strip()))
        return html_stdlib.escape(str(value))

    @classmethod
    def _render_date_string(cls, raw: str) -> str:
        if not raw:
            return ""
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            try:
                parsed = datetime.strptime(raw, "%Y-%m-%d")
                text = f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
                return f"<time datetime='{html_stdlib.escape(raw)}'>{html_stdlib.escape(text)}</time>"
            except ValueError:
                return html_stdlib.escape(raw)
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            else:
                parsed = parsed.astimezone(UTC)
            if parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0:
                text = f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
                return f"<time datetime='{html_stdlib.escape(raw)}'>{html_stdlib.escape(text)}</time>"
        except (TypeError, ValueError):
            return html_stdlib.escape(raw)
        return cls._render_datetime(raw)

    def _render_value(self, value, page_path):
        if value is None:
            return ""
        if isinstance(value, bool):
            return "Yes" if value else "No"
        if isinstance(value, (int, float)):
            return html_stdlib.escape(str(value))
        if isinstance(value, str):
            ref_id = self._parse_portable_reference(value)
            if ref_id is not None:
                return self._render_identity_link(ref_id, page_path)
            return html_stdlib.escape(self._unescape_text(value))
        if isinstance(value, list):
            return "<ul>" + "".join(f"<li>{self._render_value(item, page_path)}</li>" for item in value) + "</ul>"
        if not isinstance(value, dict):
            return html_stdlib.escape(str(value))
        if "$datetime" in value:
            return self._render_datetime(value["$datetime"])
        if "$date" in value:
            return self._render_date_string(str(value["$date"]))
        if "$geopoint" in value and isinstance(value["$geopoint"], dict):
            geo = value["$geopoint"]
            return html_stdlib.escape(f"{geo.get('latitude')}, {geo.get('longitude')}")
        if "$ref" in value:
            identity = self._reference_identity(value)
            if identity is not None:
                return self._render_identity_link(identity, page_path)
            return "<span class='missing'>Unavailable reference</span>"
        if "$missing_ref" in value:
            missing = value["$missing_ref"]
            return f"<span class='missing'>Unavailable link ({html_stdlib.escape(missing['warning_id'])})</span>"
        if "$asset" in value:
            tag = value["$asset"]
            asset = self._assets.get(tag["logical_id"])
            if not asset or asset.get("status") != "available":
                warning = asset.get("warning_id", "asset-unavailable") if asset else "asset-unavailable"
                return f"<span class='missing'>Unavailable asset ({html_stdlib.escape(warning)})</span>"
            canonical_document = asset.get("canonical_document")
            if asset.get("type") == "html" and canonical_document:
                canonical = self.root / PurePosixPath(canonical_document)
                local_assets = {}
                entity = asset.get("entity") or {}
                for candidate in self._assets.values():
                    if (
                        candidate.get("status") == "available"
                        and "path" in candidate
                        and (candidate.get("entity") or {}) == entity
                    ):
                        local_assets[candidate.get("name")] = candidate["path"]
                        local_assets[candidate.get("logical_id")] = candidate["path"]
                        local_assets[
                            posixpath.relpath(
                                candidate["path"],
                                posixpath.dirname(canonical_document),
                            )
                        ] = candidate["path"]
                sanitized = sanitize_stored_html(
                    canonical.read_text(encoding="utf-8"),
                    page_path=page_path,
                    identities=self._identity_set,
                    assets=local_assets,
                )
                return f"<section class='document' aria-label='Archived document'>{sanitized}</section>"
            if "path" not in asset:
                raise ValueError("Available archive asset lacks a path.")
            href = posixpath.relpath(asset["path"], posixpath.dirname(page_path))
            label = html_stdlib.escape(tag.get("name") or "asset")
            preview = ""
            if str(asset.get("media_type") or "").startswith("image/"):
                preview = f"<br><img src='{html_stdlib.escape(href)}' alt='{label}' loading='lazy'>"
            else:
                label = f"Download {label}"
            return f"<a href='{html_stdlib.escape(href)}'>{label}</a>{preview}"
        return "<dl>" + "".join(
            f"<dt>{html_stdlib.escape(str(key))}</dt><dd>{self._render_value(nested, page_path)}</dd>"
            for key, nested in sorted(value.items())
        ) + "</dl>"

    def _record_list(self, title, records, page_path, *, empty=None):
        records = sorted(records, key=lambda item: self._title(item).casefold())
        if not records and not empty:
            return ""
        items = []
        for record in records:
            summary = self._record_summary(record)
            items.append(
                f"<li>{self._record_link(record, page_path)}"
                f"{f'<small>{html_stdlib.escape(summary)}</small>' if summary else ''}</li>"
            )
        body = (
            f"<ul class='record-list'>{''.join(items)}</ul>"
            if items
            else f"<p class='empty'>{html_stdlib.escape(empty or '')}</p>"
        )
        return f"<section class='panel'><h2>{html_stdlib.escape(title)}</h2>{body}</section>"

    def _details(self, rows):
        rows = [(label, value) for label, value in rows if value]
        if not rows:
            return ""
        return "<dl class='details'>" + "".join(
            f"<dt>{html_stdlib.escape(label)}</dt><dd>{value}</dd>"
            for label, value in rows
        ) + "</dl>"

    def _breadcrumbs(self, record, page_path):
        values = [
            f"<a href='{html_stdlib.escape(posixpath.relpath('site/index.html', posixpath.dirname(page_path)))}'>Archive home</a>"
        ]
        parent = self._parent_record(record)
        if parent is not None:
            grandparent = self._parent_record(parent)
            if grandparent is not None and self._identity(grandparent) != self._identity(record):
                values.extend(("<span>/</span>", self._record_link(grandparent, page_path)))
            values.extend(("<span>/</span>", self._record_link(parent, page_path)))
        return f"<nav class='breadcrumbs' aria-label='Breadcrumb'>{''.join(values)}</nav>"

    def _parent_record(self, record):
        properties = record["properties"]
        semantic_type = record["identity"]["type"]
        candidate = None
        if semantic_type == "page":
            candidate = properties.get("model")
        elif semantic_type == "task":
            candidate = properties.get("page") or properties.get("model") or properties.get("project")
        elif semantic_type == "model":
            candidate = properties.get("project")
        elif semantic_type == "file":
            values = properties.get("pages") or []
            candidate = values[0] if values else None
        elif semantic_type in {"note", "report"}:
            candidate = properties.get("parent") or properties.get("page")
        identity = self._reference_identity(candidate)
        return self._records_by_identity.get(identity) if identity is not None else None

    def _related(self, semantic_type, property_name, target):
        identity = self._identity(target)
        return [
            record
            for record in self._records
            if record["identity"]["type"] == semantic_type
            and self._contains_reference(record["properties"].get(property_name), identity)
        ]

    def _dedupe_records(self, records):
        unique = []
        seen: set[tuple[str, str, str]] = set()
        for record in records:
            identity = self._identity(record)
            if identity not in seen:
                seen.add(identity)
                unique.append(record)
        return unique

    def _records_for_references(self, value, semantic_type=None):
        values = value if isinstance(value, list) else [value]
        records = []
        for item in values:
            identity = self._reference_identity(item)
            record = self._records_by_identity.get(identity) if identity is not None else None
            if record is not None and (
                semantic_type is None or record["identity"]["type"] == semantic_type
            ):
                records.append(record)
        return records

    @classmethod
    def _contains_reference(cls, value, identity):
        if cls._reference_identity(value) == identity:
            return True
        if isinstance(value, list):
            return any(cls._contains_reference(item, identity) for item in value)
        return False

    @staticmethod
    def _reference_identity(value):
        if not isinstance(value, dict) or "$ref" not in value:
            return None
        reference = value["$ref"]
        return (
            reference.get("namespace") or "",
            reference.get("type"),
            reference.get("id"),
        )

    @classmethod
    def _parse_portable_reference(cls, value) -> tuple[str, str, str] | None:
        direct = cls._reference_identity(value)
        if direct is not None:
            return direct
        if isinstance(value, str) and value.startswith("ref:"):
            try:
                parsed = parse_reference_string(value)
            except DataLifecycleError:
                return None
            return parsed.namespace, parsed.type, parsed.id
        return None

    @staticmethod
    def _missing_reference_label(value) -> str | None:
        if isinstance(value, dict) and "$missing_ref" in value:
            missing = value["$missing_ref"]
            warning_id = missing.get("warning_id") if isinstance(missing, dict) else ""
            return f"Unavailable link ({warning_id})" if warning_id else "Unavailable reference"
        if isinstance(value, str) and value.startswith("missing:"):
            return "Unavailable reference"
        return None

    @staticmethod
    def _parse_json_object(value) -> dict[str, object] | None:
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            raw = unescape_reference_string(value).strip()
            if not raw.startswith("{"):
                return None
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, dict) else None
        return None

    @staticmethod
    def _parse_json_list(value) -> list[object] | None:
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            raw = unescape_reference_string(value).strip()
            if not raw.startswith("["):
                return None
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, list) else None
        return None

    @staticmethod
    def _unescape_text(value: str) -> str:
        return unescape_reference_string(value)

    @staticmethod
    def _humanize_field_key(key: str) -> str:
        cleaned = unescape_reference_string(str(key)).strip()
        return cleaned.replace("_", " ")

    @staticmethod
    def _identity(record) -> tuple[str, str, str]:
        identity = record["identity"]
        return identity.get("namespace") or "", identity["type"], identity["id"]

    def _is_navigable_record(self, record):
        identity = record["identity"]
        properties = record["properties"]
        if identity.get("reserved_role") or properties.get("reserved") is True:
            return False
        if identity["type"] == "page":
            parent_id = self._reference_identity(properties.get("model"))
            parent = self._all_records.get(parent_id) if parent_id is not None else None
            if parent is not None and (
                parent["identity"].get("reserved_role")
                or parent["properties"].get("reserved") is True
            ):
                return False
        return identity["type"] in {
            *(value[0] for value in INDEX_SECTIONS),
            *LINKED_TYPES,
        }

    def _record_link(self, record, page_path):
        identity = record["identity"]
        target = f"site/{portable_name(identity['type'])}/{portable_name(identity['id'])}/index.html"
        href = posixpath.relpath(target, posixpath.dirname(page_path))
        return f"<a href='{html_stdlib.escape(href)}'>{html_stdlib.escape(self._title(record))}</a>"

    def _record_summary(self, record):
        properties = record["properties"]
        semantic_type = record["identity"]["type"]
        if semantic_type == "task":
            status = "Completed" if properties.get("completed") else "Open"
            if isinstance(properties.get("due_date"), dict) and properties["due_date"].get("$datetime"):
                return f"{status} · due {self._datetime_text(properties['due_date'].get('$datetime'))}"
            return status
        if semantic_type == "file":
            return str(properties.get("filename") or "")
        if semantic_type == "form":
            schema = self._parse_json_list(properties.get("schema")) or []
            parts = []
            if properties.get("form_type"):
                parts.append(f"{str(properties['form_type']).replace('_', ' ').title()} form")
            if schema:
                parts.append(f"{len(schema)} field{'s' if len(schema) != 1 else ''}")
            desc = str(properties.get("description") or "").strip()
            if desc:
                parts.append(desc)
            return " · ".join(parts)
        return self._unescape_text(str(properties.get("description") or "")).strip()

    @staticmethod
    def _schedule_label(value):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                return "Configured schedule"
        if not isinstance(value, dict):
            return None
        recurring = value.get("recurring")
        if isinstance(recurring, dict):
            interval = max(1, int(recurring.get("interval") or 1))
            unit = str(recurring.get("unit") or "interval")
            unit = unit if interval == 1 else f"{unit}s"
            suffix = " after completion" if recurring.get("complete") else ""
            return f"Every {unit}{suffix}" if interval == 1 else f"Every {interval} {unit}{suffix}"
        return "Configured schedule"

    def _description(self, record):
        value = self._unescape_text(str(record["properties"].get("description") or "")).strip()
        return f"<p class='summary'>{html_stdlib.escape(value)}</p>" if value else ""

    @classmethod
    def _render_datetime(cls, value):
        text = cls._datetime_text(value)
        return f"<time datetime='{html_stdlib.escape(str(value))}'>{html_stdlib.escape(text)}</time>"

    @staticmethod
    def _datetime_text(value):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)
        except (TypeError, ValueError):
            return str(value)
        clock = parsed.strftime("%I:%M %p").lstrip("0")
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year} at {clock} UTC"

    @staticmethod
    def _empty(value):
        return value is None or value == "" or value == [] or value == {}

    @staticmethod
    def _type_label(semantic_type: str) -> str:
        return {
            "model": "Model task",
            "message_conversation": "Private conversation",
            "public_group": "Public group",
        }.get(semantic_type, semantic_type.replace("_", " ").title())

    @classmethod
    def _title(cls, record):
        properties = record["properties"]
        for key in ("name", "title", "email", "filename", "body"):
            value = properties.get(key)
            if isinstance(value, str) and value.strip():
                return cls._unescape_text(value.strip())[:160]
        identity = record["identity"]
        return f"{identity['type'].replace('_', ' ').title()} {identity['id']}"

    def _search_text(self, record):
        text: list[str] = []

        def visit_submission_value(val, field=None):
            if val is None or isinstance(val, bool):
                return
            if isinstance(val, (int, float)):
                text.append(str(val))
                return
            if isinstance(val, str):
                if val.startswith(("ref:", "missing:")):
                    ref_id = self._parse_portable_reference(val)
                    if ref_id is not None and ref_id in self._all_records:
                        text.append(self._title(self._all_records[ref_id]))
                    return
                if field is not None and self._normalized_field_type(field) in {"select", "radio"}:
                    choices = self._option_labels(field)
                    text.append(choices.get(val, self._unescape_text(val)))
                    return
                text.append(self._unescape_text(val))
                return
            if isinstance(val, list):
                for item in val:
                    visit_submission_value(item, field=field)
                return
            if isinstance(val, dict):
                if "$ref" in val:
                    ref_id = self._reference_identity(val)
                    if ref_id is not None and ref_id in self._all_records:
                        text.append(self._title(self._all_records[ref_id]))
                    return
                if any(k.startswith("$") for k in val):
                    return
                if isinstance(val.get("rows"), list):
                    col_map = {
                        c["id"]: c
                        for c in (field.get("columns") or [])
                        if isinstance(c, dict) and isinstance(c.get("id"), str)
                    } if field else {}
                    for row in val["rows"]:
                        if isinstance(row, dict):
                            for cid, cval in row.items():
                                visit_submission_value(cval, field=col_map.get(cid))
                    return
                if isinstance(val.get("items"), list):
                    for item in val["items"]:
                        if isinstance(item, dict) and isinstance(item.get("text"), str):
                            text.append(self._unescape_text(item["text"]))
                    return
                for sub_key, sub_val in val.items():
                    if sub_key not in {"id", "hash", "kind", "requires"}:
                        visit_submission_value(sub_val)

        def visit_properties(props, *, parent_record=None):
            if not isinstance(props, dict):
                return
            submission, envelope_form = self._extract_submission(props)
            if submission:
                form_record = self._resolve_form_record(
                    props, parent_record=parent_record, fallback_form_ref=envelope_form
                )
                schema = (
                    self._parse_json_list(form_record["properties"].get("schema")) or []
                    if form_record is not None
                    else []
                )
                fields_by_id = {
                    f["id"]: f
                    for f in schema
                    if isinstance(f, dict) and isinstance(f.get("id"), str)
                }
                for fid, fval in submission.items():
                    field = fields_by_id.get(fid)
                    if field is not None and isinstance(field.get("title"), str):
                        text.append(self._unescape_text(field["title"]))
                    visit_submission_value(fval, field=field)
            for key, value in props.items():
                if key in {"submission", "completed_submission", "schema", "requires", "hash", "assets"}:
                    continue
                visit(value)

        def visit(value):
            if isinstance(value, str):
                if not value.startswith(("ref:", "missing:")):
                    text.append(self._unescape_text(value))
            elif isinstance(value, list):
                for item in value:
                    visit(item)
            elif isinstance(value, dict) and not any(key.startswith("$") for key in value):
                for item in value.values():
                    visit(item)

        visit_properties(record["properties"])
        for child_list in (record.get("children") or {}).values():
            for child in child_list:
                if isinstance(child, dict):
                    visit_properties(child.get("properties"), parent_record=record)
        return " ".join(part for part in text if part)[:20_000]

    @staticmethod
    def _document(title, body):
        csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; img-src 'self' data:; media-src 'self'; object-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'"
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta http-equiv='Content-Security-Policy' content=\"{csp}\">"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html_stdlib.escape(title)}</title><style>{STYLE}</style></head><body>{body}</body></html>\n"
        )

    def _write(self, relative, content):
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.write_text(content, encoding="utf-8", newline="\n")


__all__ = ["OfflineHTMLBuilder", "sanitize_stored_html"]
