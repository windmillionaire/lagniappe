"""Sanitized, network-free content-first offline archive presentation."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
import html as html_stdlib
from html.parser import HTMLParser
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


STYLE = """
:root{
  --font-sans:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
  --font-serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,Cambria,serif;
  --font-mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --bg:#f8f9fb;--surface:#ffffff;--surface-subtle:#f2f4f7;--surface-hover:#edf0f5;
  --border:#e2e6ee;--border-strong:#cfd6e2;
  --text:#1f2735;--text-strong:#101622;--text-muted:#5a6578;--text-faint:#7a8599;
  --link:#1c58b5;--link-hover:#13408a;
  --active-bg:#e9f1fc;--active-text:#164899;
  --pill-bg:#eef2f7;--pill-border:#dde3ec;--pill-text:#3c4657;
  --code-bg:#181c26;--code-ink:#edf1f7;--code-border:#2b3242;--code-bar:rgba(255,255,255,.05);
  --inline-code-bg:#eff2f7;--inline-code-border:#dfe4ed;
  --note-bg:#eef5fd;--note-border:#bfd5f2;--note-accent:#245eb8;
  --tip-bg:#edf9f2;--tip-border:#b2dfc5;--tip-accent:#1a7243;
  --warn-bg:#fef5ec;--warn-border:#f3c89c;--warn-accent:#a34510;
  --danger-bg:#fef2f2;--danger-border:#f3bab6;--danger-text:#a82219;
  --done-bg:#eaf7ef;--done-border:#b7e2c8;--done-text:#16653a;
  --check-solid:#c84c14;--check-ink:#ffffff;
  --mark-bg:#fff0a6;--mark-text:#1a202c;
  color-scheme:light dark;
}
@media(prefers-color-scheme:dark){:root{
  --bg:#12151c;--surface:#181c25;--surface-subtle:#1f2430;--surface-hover:#252c3b;
  --border:#283040;--border-strong:#364156;
  --text:#d5dce8;--text-strong:#f2f5fa;--text-muted:#94a0b5;--text-faint:#727f96;
  --link:#7cb3ff;--link-hover:#a8ccff;
  --active-bg:#1c2b44;--active-text:#9ac5ff;
  --pill-bg:#222836;--pill-border:#313b4f;--pill-text:#bcc6d8;
  --code-bg:#0f1219;--code-ink:#e6ebf3;--code-border:#252c3d;--code-bar:rgba(255,255,255,.04);
  --inline-code-bg:#222836;--inline-code-border:#323b4f;
  --note-bg:#162438;--note-border:#2a4870;--note-accent:#7eb6ff;
  --tip-bg:#14291f;--tip-border:#24533c;--tip-accent:#6fd69e;
  --warn-bg:#302013;--warn-border:#6b401e;--warn-accent:#f5ab70;
  --danger-bg:#33191b;--danger-border:#702f33;--danger-text:#fca5a1;
  --done-bg:#152a20;--done-border:#25553d;--done-text:#79dba5;
  --check-solid:#e0682c;--check-ink:#ffffff;
  --mark-bg:#5a4814;--mark-text:#fef3c7;
}}
*{box-sizing:border-box}
html{background:var(--bg);color:var(--text);font-family:var(--font-sans);line-height:1.6;-webkit-font-smoothing:antialiased}
body{margin:0;min-height:100vh}
a{color:var(--link);text-decoration-thickness:1px;text-underline-offset:.18em}
a:hover{color:var(--link-hover)}
a:focus-visible,summary:focus-visible,input:focus-visible{outline:2px solid var(--link);outline-offset:2px}
h1,h2,h3,h4{color:var(--text-strong);line-height:1.25;letter-spacing:-.012em}
h1{font-size:clamp(1.65rem,3vw,2.2rem);margin:0 0 .5rem;font-weight:720;text-wrap:balance}
h2{font-size:1.1rem;font-weight:680;margin:0 0 .85rem}
h3{font-size:.98rem;font-weight:650;margin:0 0 .35rem}
p{margin:0 0 .85rem}
p:last-child{margin-bottom:0}
code{font-family:var(--font-mono);font-size:.86em;background:var(--inline-code-bg);border:1px solid var(--inline-code-border);border-radius:.28rem;padding:.06em .32em;overflow-wrap:anywhere}
/* App shell */
.shell{display:grid;grid-template-columns:17.5rem minmax(0,1fr);min-height:100vh}
.sidebar{position:sticky;top:0;height:100vh;overflow-y:auto;background:var(--surface);border-right:1px solid var(--border);padding:1.25rem .95rem 1.5rem;display:flex;flex-direction:column;gap:1.1rem}
.brand{padding:0 .35rem}
.brand a{display:block;font-size:1rem;font-weight:720;color:var(--text-strong);text-decoration:none;letter-spacing:-.01em}
.brand a:hover{color:var(--link)}
.brand small{display:block;color:var(--text-faint);font-size:.78rem;margin-top:.12rem}
.search-box{position:relative}
.search-box label{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
.search-box input{display:block;width:100%;padding:.52rem .72rem;border:1px solid var(--border);border-radius:.5rem;background:var(--bg);color:var(--text-strong);font:inherit;font-size:.88rem}
.search-box input::placeholder{color:var(--text-faint)}
#search-results{list-style:none;padding:0;margin:.45rem 0 0;background:var(--surface);border-radius:.5rem;max-height:22rem;overflow-y:auto}
#search-results:not(:empty){border:1px solid var(--border)}
#search-results li{border-top:1px solid var(--border);padding:.45rem .65rem}
#search-results li:first-child{border-top:0}
#search-results a{display:block;font-size:.86rem;font-weight:600;text-decoration:none;color:var(--text-strong)}
#search-results a:hover{color:var(--link)}
#search-results small{display:block;font-size:.75rem;color:var(--text-muted);margin-top:.08rem}
.nav-heading{font-size:.72rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--text-faint);padding:0 .5rem;margin:0 0 .35rem}
.nav-list{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:.12rem}
.nav-list a{display:flex;align-items:center;justify-content:space-between;gap:.5rem;padding:.42rem .55rem;border-radius:.45rem;color:var(--text);text-decoration:none;font-size:.9rem;font-weight:500}
.nav-list a:hover{background:var(--surface-hover);color:var(--text-strong)}
.nav-list a.active{background:var(--active-bg);color:var(--active-text);font-weight:650}
.nav-count{font-size:.76rem;color:var(--text-faint);font-variant-numeric:tabular-nums;flex:0 0 auto}
.nav-list a.active .nav-count{color:var(--active-text);opacity:.85}
.sidebar-footer{margin-top:auto;padding-top:.9rem;border-top:1px solid var(--border);display:flex;flex-direction:column;gap:.75rem}
.sidebar-meta{padding:0 .5rem;font-size:.78rem;color:var(--text-faint)}
.sidebar-meta a{color:var(--text-muted)}
/* Main content pane */
.main{padding:2rem clamp(1.25rem,4vw,3rem) 4rem;min-width:0}
.main-inner{max-width:54rem;margin:0 auto}
.page-header{margin:0 0 1.5rem;padding-bottom:1.15rem;border-bottom:1px solid var(--border)}
.breadcrumbs{display:flex;align-items:center;gap:.4rem;flex-wrap:wrap;margin:0 0 .55rem;font-size:.84rem;color:var(--text-muted)}
.breadcrumbs a{color:var(--text-muted);text-decoration:none;font-weight:550}
.breadcrumbs a:hover{color:var(--link);text-decoration:underline}
.breadcrumbs .sep{color:var(--text-faint)}
.header-meta{display:flex;align-items:center;gap:.5rem .9rem;flex-wrap:wrap;margin-top:.55rem;font-size:.86rem;color:var(--text-muted)}
.summary{color:var(--text-muted);font-size:1rem;white-space:pre-wrap;overflow-wrap:break-word;margin:.45rem 0 0;max-width:48rem}
.badges,.pill-list{display:flex;gap:.38rem;flex-wrap:wrap;list-style:none;padding:0;margin:0}
.badges{margin-top:.65rem}
.pill,.badges span,.pill-list li{display:inline-flex;align-items:center;border-radius:999px;background:var(--pill-bg);border:1px solid var(--pill-border);color:var(--pill-text);padding:.1rem .58rem;font-size:.76rem;font-weight:600;line-height:1.45}
.pill-done{background:var(--done-bg);border-color:var(--done-border);color:var(--done-text)}
.pill-sensitive{background:var(--danger-bg);border-color:var(--danger-border);color:var(--danger-text)}
.notice{border:1px solid var(--border);border-radius:.6rem;background:var(--surface);color:var(--text-muted);padding:.75rem 1rem;margin:0 0 1.35rem;font-size:.88rem}
.notice-warn{border-color:var(--warn-border);background:var(--warn-bg);color:var(--warn-accent)}
.notice-warn a{color:inherit;font-weight:650}
.muted{color:var(--text-muted)}
.missing{color:var(--danger-text);font-weight:550}
.empty{color:var(--text-muted);font-style:italic}
/* Overview category grid */
.cat-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(21rem,1fr));gap:1rem;align-items:start}
.cat-card{background:var(--surface);border:1px solid var(--border);border-radius:.65rem;padding:1.05rem 1.15rem}
.cat-card-head{display:flex;align-items:baseline;justify-content:space-between;gap:.65rem;margin-bottom:.35rem}
.cat-card-head a{font-size:1.02rem;font-weight:680;color:var(--text-strong);text-decoration:none}
.cat-card-head a:hover{color:var(--link)}
.cat-card-desc{font-size:.86rem;color:var(--text-muted);margin:0 0 .65rem}
.cat-preview{list-style:none;padding:0;margin:.5rem 0 0;border-top:1px solid var(--border)}
.cat-preview li{border-top:1px solid var(--border);padding:.38rem 0;font-size:.88rem}
.cat-preview li:first-child{border-top:0;padding-top:.5rem}
.cat-preview a{text-decoration:none;color:var(--text)}
.cat-preview a:hover{color:var(--link);text-decoration:underline}
.cat-more{display:inline-block;margin-top:.45rem;font-size:.82rem;font-weight:600;text-decoration:none}
.cat-more:hover{text-decoration:underline}
/* Category pages list */
.page-list{display:flex;flex-direction:column;gap:.65rem}
.page-row{display:flex;gap:1rem;align-items:flex-start;background:var(--surface);border:1px solid var(--border);border-radius:.65rem;padding:.95rem 1.1rem;transition:border-color .12s ease}
.page-row:hover{border-color:var(--border-strong)}
.page-thumb{width:4.25rem;height:4.25rem;flex:0 0 auto;border-radius:.45rem;object-fit:cover;border:1px solid var(--border);background:var(--surface-subtle)}
.page-row-body{min-width:0;flex:1}
.page-row-title{display:inline-block;font-size:1.02rem;font-weight:650;color:var(--text-strong);text-decoration:none;margin-bottom:.18rem}
.page-row-title:hover{color:var(--link);text-decoration:underline}
.page-row-desc{font-size:.89rem;color:var(--text-muted);margin:0 0 .35rem;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.page-row-meta{font-size:.8rem;color:var(--text-faint);display:flex;gap:.35rem .75rem;flex-wrap:wrap}
/* Content sections on a Page */
.section{margin:1.75rem 0}
.section-head{display:flex;align-items:baseline;justify-content:space-between;gap:.75rem;flex-wrap:wrap;margin-bottom:.75rem}
.section-head h2{margin:0}
.section-sub{font-size:.82rem;color:var(--text-faint)}
.card{background:var(--surface);border:1px solid var(--border);border-radius:.65rem;padding:1.1rem 1.25rem}
.cover-media{margin:0 0 1.5rem}
.cover-media img{display:block;max-width:100%;max-height:28rem;width:auto;height:auto;border-radius:.6rem;border:1px solid var(--border)}
.cover-media a{display:inline-block;font-size:.82rem;color:var(--text-muted);margin-top:.35rem}
/* Details / form answers */
.details{display:grid;grid-template-columns:minmax(8.5rem,13.5rem) minmax(0,1fr);margin:0}
.details dt,.details dd{padding:.55rem 0;border-top:1px solid var(--border)}
.details dt:first-of-type,.details dd:first-of-type{border-top:0;padding-top:.1rem}
.details dt{font-weight:600;color:var(--text-muted);font-size:.88rem;padding-right:1rem}
.details dd{margin:0;min-width:0;overflow-wrap:break-word;font-size:.94rem}
.details dd>ul:not(.pill-list):not(.checklist){margin:.1rem 0;padding-left:1.2rem}
.pre-wrap{white-space:pre-wrap;overflow-wrap:break-word}
.url-text{font-size:.82rem;word-break:break-all}
.external-link{display:inline-flex;flex-wrap:wrap;align-items:baseline;gap:.45rem}
.checklist{list-style:none;padding:0;margin:.15rem 0}
.checklist li{position:relative;padding-left:1.5rem;margin:.28rem 0}
.checklist li::before{content:"";position:absolute;left:0;top:.24em;width:1rem;height:1rem;border-radius:.24rem;border:1.5px solid var(--border-strong);background:var(--surface)}
.checklist li[data-checked="true"]{color:var(--text-muted);text-decoration:line-through}
.checklist li[data-checked="true"]::before{background:var(--check-solid);border-color:var(--check-solid);content:"✓";color:var(--check-ink);font-size:.7rem;font-weight:800;line-height:1;display:grid;place-items:center;text-decoration:none}
.checklist-meta{font-size:.79rem;color:var(--text-muted);margin-bottom:.3rem;font-weight:600}
.table-scroll{max-width:100%;overflow-x:auto;margin:.35rem 0;border:1px solid var(--border);border-radius:.45rem;background:var(--surface)}
.data-table{width:100%;border-collapse:collapse;font-size:.88rem;line-height:1.45}
.data-table th,.data-table td{padding:.5rem .7rem;text-align:left;vertical-align:top;border-bottom:1px solid var(--border)}
.data-table tr:last-child td{border-bottom:0}
.data-table th{background:var(--surface-subtle);font-weight:650;color:var(--text-strong);white-space:nowrap}
.data-table td{color:var(--text)}
/* Tasks, notes, files inline */
.stack{display:flex;flex-direction:column;gap:.75rem}
.task-card,.note-card,.file-card,.msg-card{background:var(--surface);border:1px solid var(--border);border-radius:.6rem;padding:.9rem 1.05rem}
.task-head{display:flex;align-items:baseline;justify-content:space-between;gap:.65rem;flex-wrap:wrap}
.task-title-wrap{display:flex;align-items:baseline;gap:.5rem;flex-wrap:wrap}
.task-check{font-weight:700;font-size:.9rem;color:var(--text-faint)}
.task-card[data-completed="true"] .task-check{color:var(--done-text)}
.task-meta,.note-meta{font-size:.82rem;color:var(--text-muted);margin-top:.3rem;display:flex;gap:.35rem .85rem;flex-wrap:wrap}
.task-body{margin-top:.65rem;padding-top:.65rem;border-top:1px solid var(--border)}
.note-body{white-space:pre-wrap;overflow-wrap:break-word;margin-top:.45rem}
.media-inline img{display:block;max-width:100%;max-height:24rem;width:auto;height:auto;margin-top:.55rem;border-radius:.45rem;border:1px solid var(--border)}
.file-row{display:flex;align-items:baseline;justify-content:space-between;gap:.75rem;flex-wrap:wrap}
.file-name{font-weight:600;color:var(--text-strong)}
.file-dl{font-size:.85rem;font-weight:600;text-decoration:none}
.file-dl:hover{text-decoration:underline}
.history-disclosure{margin-top:.7rem;border:1px solid var(--border);border-radius:.45rem;background:var(--surface-subtle)}
.history-disclosure>summary{padding:.48rem .75rem;font-size:.85rem;font-weight:600;color:var(--text-strong);cursor:pointer;list-style:none;display:flex;align-items:center;gap:.45rem;user-select:none}
.history-disclosure>summary::-webkit-details-marker{display:none}
.history-disclosure>summary::before{content:"";width:.42rem;height:.42rem;border-right:1.75px solid var(--text-muted);border-bottom:1.75px solid var(--text-muted);transform:rotate(-45deg)}
.history-disclosure[open]>summary::before{transform:translateY(-.08rem) rotate(45deg)}
.history-list{padding:.25rem .75rem .75rem;display:flex;flex-direction:column;gap:.65rem}
.history-item{background:var(--surface);border:1px solid var(--border);border-radius:.45rem;padding:.75rem .9rem}
.sensitive-card{border-color:var(--danger-border);background:var(--danger-bg)}
.meta-footer{margin-top:2rem;padding-top:.9rem;border-top:1px solid var(--border);color:var(--text-faint);font-size:.82rem;display:flex;gap:.4rem 1.2rem;flex-wrap:wrap}
/* Archived rich document prose */
.document{margin:1.5rem 0;padding:1.5rem clamp(1.1rem,3vw,2rem);background:var(--surface);border:1px solid var(--border);border-radius:.65rem;font-family:var(--font-serif);font-size:1.02rem;line-height:1.74;color:var(--text-strong);overflow-wrap:break-word}
.document>*:first-child{margin-top:0}
.document>*:last-child{margin-bottom:0}
.document h1,.document h2,.document h3,.document h4{font-family:var(--font-serif);margin:1.5rem 0 .6rem}
.document h1{font-size:1.6rem}
.document h2{font-size:1.3rem;border-bottom:1px solid var(--border);padding-bottom:.25rem}
.document h3{font-size:1.12rem}
.document h4{font-size:1rem}
.document p{margin:0 0 .95rem}
.document ul,.document ol{margin:.55rem 0 1rem;padding-left:1.6rem}
.document li{margin:.28rem 0}
.document li>p{margin:0}
.document li>p+p{margin-top:.45rem}
.document hr{border:0;height:1px;background:var(--border);margin:1.75rem 0}
.document mark{background:var(--mark-bg);color:var(--mark-text);padding:.04em .22em;border-radius:.2rem}
.document blockquote{margin:1rem 0;padding:.15rem .75rem .15rem 1rem;border-left:3px solid var(--border-strong);color:var(--text-muted);font-style:italic}
.document pre{position:relative;margin:1rem 0;padding:.9rem 1.05rem;border-radius:.45rem;background:var(--code-bg);color:var(--code-ink);border:1px solid var(--code-border);overflow-x:auto;font-family:var(--font-mono);font-size:.86rem;line-height:1.55}
.document pre[data-language]{padding-top:2.1rem}
.document pre[data-language]::before{content:attr(data-language);position:absolute;top:0;left:0;right:0;padding:.26rem .85rem;background:var(--code-bar);border-bottom:1px solid rgba(255,255,255,.08);font-family:var(--font-sans);font-size:.71rem;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:#a5b0c4}
.document pre code{background:transparent;border:0;padding:0;color:inherit;font-size:inherit;white-space:pre}
.document pre[data-language="prompt"]{background:var(--surface-subtle);color:var(--text-strong);border-color:var(--border);overflow-x:visible}
.document pre[data-language="prompt"]::before{background:var(--surface-hover);border-bottom-color:var(--border);color:var(--text-muted)}
.document pre[data-language="prompt"] code{font-family:var(--font-sans);font-size:.93rem;line-height:1.62;white-space:pre-wrap;overflow-wrap:break-word}
.document aside[data-type="callout"]{margin:1rem 0;padding:.8rem 1rem;border:1px solid var(--note-border);border-left:3px solid var(--note-accent);border-radius:.45rem;background:var(--note-bg)}
.document aside[data-type="callout"]::before{content:"Note";display:block;margin-bottom:.3rem;font-family:var(--font-sans);font-size:.72rem;font-weight:750;letter-spacing:.06em;text-transform:uppercase;color:var(--note-accent)}
.document aside[data-type="callout"][data-callout="tip"]{background:var(--tip-bg);border-color:var(--tip-border);border-left-color:var(--tip-accent)}
.document aside[data-type="callout"][data-callout="tip"]::before{content:"Tip";color:var(--tip-accent)}
.document aside[data-type="callout"][data-callout="warning"]{background:var(--warn-bg);border-color:var(--warn-border);border-left-color:var(--warn-accent)}
.document aside[data-type="callout"][data-callout="warning"]::before{content:"Warning";color:var(--warn-accent)}
.document aside[data-type="callout"]>*:last-child{margin-bottom:0}
.document details{margin:1rem 0;border:1px solid var(--border);border-radius:.45rem;background:var(--surface-subtle)}
.document details>summary{display:flex;align-items:baseline;gap:.55rem;padding:.6rem .9rem;list-style:none;font-family:var(--font-sans);font-size:.94rem;font-weight:650;color:var(--text-strong);cursor:pointer;user-select:none}
.document details>summary::-webkit-details-marker{display:none}
.document details>summary::before{content:"";flex:0 0 auto;width:.45rem;height:.45rem;margin-left:.1rem;border-right:1.75px solid var(--text-muted);border-bottom:1.75px solid var(--text-muted);transform:translateY(-.08rem) rotate(-45deg)}
.document details[open]>summary::before{transform:translateY(-.16rem) rotate(45deg)}
@media(prefers-reduced-motion:no-preference){.document details>summary::before,.history-disclosure>summary::before{transition:transform .16s ease}}
.document details>:not(summary){margin-left:1.85rem;margin-right:.9rem}
.document details>:last-child:not(summary){margin-bottom:.75rem}
.document ul[data-type="taskList"]{list-style:none;padding-left:0;margin:.7rem 0 1rem}
.document ul[data-type="taskList"] ul[data-type="taskList"]{margin:.3rem 0 .2rem 1.4rem}
.document ul[data-type="taskList"]>li{position:relative;padding-left:1.6rem;margin:.34rem 0}
.document ul[data-type="taskList"]>li::before{content:"";position:absolute;left:0;top:.3em;width:1rem;height:1rem;border-radius:.24rem;border:1.5px solid var(--border-strong);background:var(--surface)}
.document ul[data-type="taskList"]>li[data-checked="true"]::before{background:var(--check-solid);border-color:var(--check-solid);content:"✓";color:var(--check-ink);font-family:var(--font-sans);font-size:.7rem;font-weight:800;line-height:1;display:grid;place-items:center}
.document ul[data-type="taskList"]>li[data-checked="true"]>p,.document ul[data-type="taskList"]>li[data-checked="true"]>div>p{color:var(--text-muted);text-decoration:line-through}
.document img{max-width:100%;height:auto;border-radius:.4rem}
.document figure[data-type="image"]{margin:1rem 0;max-width:100%}
.document figure[data-type="image"]>img{display:block;width:100%;height:auto;margin:0}
.document figure[data-type="image"]>figcaption{margin-top:.4rem;font-family:var(--font-sans);font-size:.82rem;line-height:1.45;color:var(--text-muted);text-align:center}
.document .table-scroll{margin:1rem 0}
.document table{width:100%;border-collapse:collapse;font-family:var(--font-sans);font-size:.89rem;line-height:1.5}
.document th,.document td{padding:.52rem .72rem;text-align:left;vertical-align:top;border:1px solid var(--border)}
.document th{background:var(--surface-subtle);font-weight:650;color:var(--text-strong)}
.document th p,.document td p{margin:0}
.document::after{content:"";display:table;clear:both}
@media(max-width:54rem){
  .shell{grid-template-columns:1fr}
  .sidebar{position:static;height:auto;border-right:0;border-bottom:1px solid var(--border);padding:1rem}
  .nav-list{flex-direction:row;flex-wrap:wrap;gap:.3rem}
  .nav-list a{background:var(--surface-subtle);padding:.32rem .6rem;font-size:.85rem}
  .sidebar-footer{margin-top:.25rem;padding-top:.7rem}
  .main{padding:1.25rem 1rem 3rem}
}
@media(max-width:40rem){
  .details{grid-template-columns:1fr}
  .details dt{padding-bottom:.1rem;border-top:1px solid var(--border)}
  .details dd{border-top:0;padding-top:0;padding-bottom:.65rem}
  .details dt:first-of-type{border-top:0}
  .page-row{flex-direction:column}
  .document img[style*="float" i],.document figure[data-type="image"][style*="float" i]{float:none!important;width:auto!important;max-width:100%;margin:0 auto 1rem!important}
}
@media print{
  :root{--bg:#fff;--surface:#fff;--surface-subtle:#f6f7f9;--text:#111;--text-strong:#000;--text-muted:#444;--border:#ccc;--border-strong:#999}
  .sidebar,script{display:none}
  .shell{display:block}
  .main{padding:0}
  .main-inner{max-width:none}
  .card,.document,.task-card,.note-card,.file-card{break-inside:avoid-page}
  details:not([open])>:not(summary){display:block}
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

    for figure in list(soup.find_all("figure")):
        if not figure.find("img") and not figure.find(class_="missing") and not figure.get_text(strip=True):
            figure.decompose()

    for pre in soup.find_all("pre"):
        code = pre.find("code", recursive=False)
        if code is not None:
            lang = _canonical_code_language(code.attrs.get("class"))
            if lang:
                pre.attrs["data-language"] = lang

    for table in list(soup.find_all("table")):
        if table.find_parent("table") is not None:
            continue
        wrapper = soup.new_tag("div", attrs={"class": "table-scroll"})
        table.wrap(wrapper)

    return str(soup)


class _PlainTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.chunks: list[str] = []

    def handle_data(self, data: str) -> None:
        if data:
            self.chunks.append(data)


def _html_to_plain_text(html_fragment: str) -> str:
    if not html_fragment:
        return ""
    parser = _PlainTextExtractor()
    parser.feed(html_fragment)
    parser.close()
    return " ".join(" ".join(parser.chunks).split())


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
    """Render a clean, Categories-first offline reader from portable records and assets."""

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
        self._records = all_records
        self._all_records = {self._identity(record): record for record in all_records}
        self._assets = {asset["logical_id"]: asset for asset in assets}

        self._categories = sorted(
            [r for r in all_records if r["identity"]["type"] == "category" and self._is_visible_record(r)],
            key=lambda r: self._title(r).casefold(),
        )
        self._pages = sorted(
            [r for r in all_records if r["identity"]["type"] == "page" and self._is_visible_record(r)],
            key=lambda r: self._title(r).casefold(),
        )
        self._conversations = sorted(
            [r for r in all_records if r["identity"]["type"] == "message_conversation" and self._is_visible_record(r)],
            key=lambda r: self._title(r).casefold(),
        )

        self._rendered_records = {
            self._identity(r): r
            for r in (*self._categories, *self._pages, *self._conversations)
        }
        self._rendered_identities = set(self._rendered_records)

        # Map each Category to its Pages, and collect any Pages with no visible Category.
        self._category_pages: dict[tuple[str, str, str], list[_Record]] = {}
        categorized_page_ids: set[tuple[str, str, str]] = set()
        for category in self._categories:
            cat_id = self._identity(category)
            members = self._dedupe_records(
                [
                    p
                    for p in self._pages
                    if self._contains_reference(p["properties"].get("model"), cat_id)
                    or self._contains_reference(p["properties"].get("categories"), cat_id)
                ]
            )
            members.sort(key=lambda r: self._title(r).casefold())
            self._category_pages[cat_id] = members
            for member in members:
                categorized_page_ids.add(self._identity(member))

        self._uncategorized_pages = [
            p for p in self._pages if self._identity(p) not in categorized_page_ids
        ]

        # Collect Home Notes (notes not attached to any visible Page).
        visible_page_ids = {self._identity(p) for p in self._pages}
        self._page_notes_map: dict[tuple[str, str, str], list[_Record]] = {
            pid: [] for pid in visible_page_ids
        }
        self._home_notes: list[_Record] = []
        for record in all_records:
            if record["identity"]["type"] != "note" or not self._is_visible_record(record):
                continue
            owner_page_id = self._note_page_owner(record, visible_page_ids)
            if owner_page_id is not None:
                self._page_notes_map[owner_page_id].append(record)
            else:
                self._home_notes.append(record)
        for note_list in self._page_notes_map.values():
            note_list.sort(key=self._created_sort_key, reverse=True)
        self._home_notes.sort(key=self._created_sort_key, reverse=True)

        pages_written: list[str] = []
        search: list[dict[str, str]] = []

        # Categories
        for category in self._categories:
            relative = self._record_relpath(category)
            self._write(relative, self._category_page(category, relative.as_posix()))
            pages_written.append(relative.as_posix())
            search.append(
                {
                    "title": self._title(category),
                    "context": f"Category · {len(self._category_pages[self._identity(category)])} pages",
                    "text": self._unescape_text(str(category["properties"].get("description") or "")),
                    "url": posixpath.relpath(relative.as_posix(), "site"),
                }
            )

        # Uncategorized Pages collection (only if needed)
        if self._uncategorized_pages:
            uncat_rel = PurePosixPath("site", "uncategorized", "index.html")
            self._write(uncat_rel, self._uncategorized_page(uncat_rel.as_posix()))
            pages_written.append(uncat_rel.as_posix())

        # Pages (with inline form answers, document, tasks + project tags, notes, files)
        for page in self._pages:
            relative = self._record_relpath(page)
            page_html, doc_plain_text = self._render_page_record(page, relative.as_posix())
            self._write(relative, page_html)
            pages_written.append(relative.as_posix())
            primary_cat = self._primary_category_for_page(page)
            context = self._title(primary_cat) if primary_cat is not None else "Page"
            search.append(
                {
                    "title": self._title(page),
                    "context": context,
                    "text": self._page_search_text(page, doc_plain_text),
                    "url": posixpath.relpath(relative.as_posix(), "site"),
                }
            )

        # Home Notes page (only if non-empty)
        if self._home_notes:
            notes_rel = PurePosixPath("site", "notes", "index.html")
            self._write(notes_rel, self._home_notes_page(notes_rel.as_posix()))
            pages_written.append(notes_rel.as_posix())
            home_note_text = " ".join(
                self._unescape_text(str(n["properties"].get("body") or ""))
                for n in self._home_notes
            )[:12_000]
            search.append(
                {
                    "title": f"Home notes ({len(self._home_notes)})",
                    "context": "Notes",
                    "text": home_note_text,
                    "url": "notes/index.html",
                }
            )

        # Private Messages index + conversations (only if non-empty)
        if self._conversations:
            msgs_rel = PurePosixPath("site", "messages", "index.html")
            self._write(msgs_rel, self._messages_index_page(msgs_rel.as_posix()))
            pages_written.append(msgs_rel.as_posix())
            for convo in self._conversations:
                relative = self._record_relpath(convo)
                self._write(relative, self._conversation_page(convo, relative.as_posix()))
                pages_written.append(relative.as_posix())
                search.append(
                    {
                        "title": self._title(convo),
                        "context": "Private messages",
                        "text": self._conversation_search_text(convo),
                        "url": posixpath.relpath(relative.as_posix(), "site"),
                    }
                )

        # Archive Overview (site/index.html)
        index_html = self._index_page()
        self._write(PurePosixPath("site", "index.html"), index_html)

        search_payload = (
            "window.LAGNIAPPE_SEARCH_INDEX="
            + json.dumps(search, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
            + ";\n"
            + """const q=document.getElementById('search'),out=document.getElementById('search-results');
const root=document.body.dataset.root||'';
q?.addEventListener('input',()=>{const value=q.value.trim().toLowerCase();out.textContent='';if(!value)return;
for(const item of window.LAGNIAPPE_SEARCH_INDEX.filter(x=>(x.title+' '+x.context+' '+x.text).toLowerCase().includes(value)).slice(0,40)){
const li=document.createElement('li'),a=document.createElement('a'),sub=document.createElement('small');
a.href=root+item.url;a.textContent=item.title;sub.textContent=item.context;li.append(a,sub);out.append(li);}});
"""
        )
        self._write(PurePosixPath("site", "search-index.js"), search_payload)
        return {
            "pages": len(pages_written) + 1,
            "paths": ["site/index.html", *pages_written, "site/search-index.js"],
        }

    # ------------------------------------------------------------------
    # Shell & Navigation
    # ------------------------------------------------------------------

    def _sidebar(self, page_path: str, *, active_nav: str = "") -> str:
        home_href = posixpath.relpath("site/index.html", posixpath.dirname(page_path))
        cat_items: list[str] = []
        for category in self._categories:
            cat_id = self._identity(category)
            target = self._record_relpath(category).as_posix()
            href = posixpath.relpath(target, posixpath.dirname(page_path))
            count = len(self._category_pages[cat_id])
            is_active = active_nav == target
            cls = " class='active' aria-current='page'" if is_active else ""
            cat_items.append(
                f"<li><a href='{html_stdlib.escape(href)}'{cls}>"
                f"<span>{html_stdlib.escape(self._title(category))}</span>"
                f"<span class='nav-count'>{count}</span></a></li>"
            )
        if self._uncategorized_pages:
            target = "site/uncategorized/index.html"
            href = posixpath.relpath(target, posixpath.dirname(page_path))
            cls = " class='active' aria-current='page'" if active_nav == target else ""
            cat_items.append(
                f"<li><a href='{html_stdlib.escape(href)}'{cls}>"
                f"<span>Uncategorized</span>"
                f"<span class='nav-count'>{len(self._uncategorized_pages)}</span></a></li>"
            )

        categories_nav = (
            "<nav aria-label='Categories'>"
            "<p class='nav-heading'>Categories</p>"
            f"<ul class='nav-list'>{''.join(cat_items)}</ul></nav>"
            if cat_items
            else ""
        )

        footer_links: list[str] = []
        if self._home_notes:
            target = "site/notes/index.html"
            href = posixpath.relpath(target, posixpath.dirname(page_path))
            cls = " class='active' aria-current='page'" if active_nav == target else ""
            footer_links.append(
                f"<li><a href='{html_stdlib.escape(href)}'{cls}>"
                f"<span>Home notes</span><span class='nav-count'>{len(self._home_notes)}</span></a></li>"
            )
        if self._conversations:
            target = "site/messages/index.html"
            href = posixpath.relpath(target, posixpath.dirname(page_path))
            cls = " class='active' aria-current='page'" if active_nav == target else ""
            footer_links.append(
                f"<li><a href='{html_stdlib.escape(href)}'{cls}>"
                f"<span>Private messages</span><span class='nav-count'>{len(self._conversations)}</span></a></li>"
            )

        footer_bits: list[str] = []
        if footer_links:
            footer_bits.append(f"<nav aria-label='Other'><ul class='nav-list'>{''.join(footer_links)}</ul></nav>")
        readme_href = posixpath.relpath("README.md", posixpath.dirname(page_path))
        footer_bits.append(
            f"<div class='sidebar-meta'><a href='{html_stdlib.escape(readme_href)}'>Archive README</a></div>"
        )
        footer_html = f"<div class='sidebar-footer'>{''.join(footer_bits)}</div>"

        return (
            "<aside class='sidebar'>"
            "<div class='brand'>"
            f"<a href='{html_stdlib.escape(home_href)}'>Lagniappe archive</a>"
            f"<small>{html_stdlib.escape(self._short_date_text(self.created_at))}</small>"
            "</div>"
            "<div class='search-box'>"
            "<label for='search'>Search archive</label>"
            "<input id='search' type='search' placeholder='Search pages, tasks, notes…' autocomplete='off'>"
            "<ul id='search-results' aria-live='polite'></ul>"
            "</div>"
            f"{categories_nav}{footer_html}</aside>"
        )

    def _shell(self, title: str, main_html: str, page_path: str, *, active_nav: str = "") -> str:
        site_root_rel = posixpath.relpath("site", posixpath.dirname(page_path))
        root_prefix = "" if site_root_rel == "." else f"{site_root_rel.rstrip('/')}/"
        script_src = posixpath.relpath("site/search-index.js", posixpath.dirname(page_path))
        body = (
            "<div class='shell'>"
            f"{self._sidebar(page_path, active_nav=active_nav)}"
            f"<main class='main'><div class='main-inner'>{main_html}</div></main>"
            "</div>"
            f"<script src='{html_stdlib.escape(script_src)}'></script>"
        )
        return self._document(title, body, root_prefix=root_prefix)

    # ------------------------------------------------------------------
    # Top-level Views
    # ------------------------------------------------------------------

    def _index_page(self) -> str:
        page_path = "site/index.html"
        file_count = sum(1 for r in self._records if r["identity"]["type"] == "file")
        stats = [
            f"{len(self._categories)} categor{'y' if len(self._categories) == 1 else 'ies'}",
            f"{len(self._pages)} page{'' if len(self._pages) == 1 else 's'}",
        ]
        if file_count:
            stats.append(f"{file_count} file{'' if file_count == 1 else 's'}")

        parts = [
            "<header class='page-header'>"
            "<h1>Lagniappe archive</h1>"
            f"<div class='header-meta'><span>{' · '.join(stats)}</span>"
            f"<span>Created {self._render_datetime(self.created_at)}</span>"
            f"<span>Backup <code>{html_stdlib.escape(self.backup_id)}</code></span></div>"
            "</header>"
        ]

        notice_html = self._index_notice()
        if notice_html:
            parts.append(notice_html)

        cards: list[str] = []
        for category in self._categories:
            cat_id = self._identity(category)
            members = self._category_pages[cat_id]
            cat_href = posixpath.relpath(self._record_relpath(category).as_posix(), "site")
            desc = self._unescape_text(str(category["properties"].get("description") or "")).strip()
            preview_items = "".join(
                f"<li><a href='{html_stdlib.escape(posixpath.relpath(self._record_relpath(p).as_posix(), 'site'))}'>"
                f"{html_stdlib.escape(self._title(p))}</a></li>"
                for p in members[:5]
            )
            preview_html = f"<ul class='cat-preview'>{preview_items}</ul>" if preview_items else "<p class='empty'>No pages</p>"
            more_html = (
                f"<a class='cat-more' href='{html_stdlib.escape(cat_href)}'>View all {len(members)} pages →</a>"
                if len(members) > 5
                else ""
            )
            cards.append(
                "<section class='cat-card'>"
                "<div class='cat-card-head'>"
                f"<a href='{html_stdlib.escape(cat_href)}'>{html_stdlib.escape(self._title(category))}</a>"
                f"<span class='pill'>{len(members)}</span></div>"
                f"{f'<p class=\"cat-card-desc\">{html_stdlib.escape(desc)}</p>' if desc else ''}"
                f"{preview_html}{more_html}</section>"
            )

        if self._uncategorized_pages:
            preview_items = "".join(
                f"<li><a href='{html_stdlib.escape(posixpath.relpath(self._record_relpath(p).as_posix(), 'site'))}'>"
                f"{html_stdlib.escape(self._title(p))}</a></li>"
                for p in self._uncategorized_pages[:5]
            )
            more_html = (
                f"<a class='cat-more' href='uncategorized/index.html'>View all {len(self._uncategorized_pages)} pages →</a>"
                if len(self._uncategorized_pages) > 5
                else ""
            )
            cards.append(
                "<section class='cat-card'>"
                "<div class='cat-card-head'>"
                "<a href='uncategorized/index.html'>Uncategorized</a>"
                f"<span class='pill'>{len(self._uncategorized_pages)}</span></div>"
                f"<ul class='cat-preview'>{preview_items}</ul>{more_html}</section>"
            )

        if cards:
            parts.append(f"<div class='cat-grid'>{''.join(cards)}</div>")
        else:
            parts.append("<p class='empty'>No pages were archived.</p>")

        return self._shell("Lagniappe archive", "".join(parts), page_path)

    def _index_notice(self) -> str:
        if not self.warnings:
            return ""
        asset_failure = any(w.get("code") == "asset-unavailable" for w in self.warnings)
        categories: set[str] = set()
        for warning in self.warnings:
            if warning.get("code") == "missing-reference":
                categories.add("missing-reference")
            else:
                categories.add(str(warning.get("category") or warning.get("code") or "notice"))
        count = len(categories)
        if asset_failure:
            return (
                f"<p class='notice notice-warn'>{count} conversion notice "
                f"categor{'y was' if count == 1 else 'ies were'} recorded. "
                "One or more optional files could not be included. "
                "<a href='../README.md'>Review the details</a>.</p>"
            )
        return (
            f"<p class='notice'>{count} conversion notice "
            f"categor{'y was' if count == 1 else 'ies were'} recorded. "
            "No archived file failed to download. "
            "<a href='../README.md'>Review the details</a>.</p>"
        )

    def _category_page(self, category: _Record, page_path: str) -> str:
        cat_id = self._identity(category)
        title = self._title(category)
        members = self._category_pages[cat_id]
        desc = self._description(category)
        header = (
            "<header class='page-header'>"
            f"<h1>{html_stdlib.escape(title)}</h1>"
            f"<div class='header-meta'><span>{len(members)} page{'' if len(members) == 1 else 's'}</span></div>"
            f"{desc}</header>"
        )
        list_html = self._render_page_rows(members, page_path, empty="No pages were archived in this category.")
        return self._shell(title, header + list_html, page_path, active_nav=page_path)

    def _uncategorized_page(self, page_path: str) -> str:
        header = (
            "<header class='page-header'>"
            "<h1>Uncategorized</h1>"
            f"<div class='header-meta'><span>{len(self._uncategorized_pages)} page"
            f"{'' if len(self._uncategorized_pages) == 1 else 's'}</span></div>"
            "</header>"
        )
        list_html = self._render_page_rows(self._uncategorized_pages, page_path, empty="No uncategorized pages.")
        return self._shell("Uncategorized", header + list_html, page_path, active_nav=page_path)

    def _render_page_rows(self, pages: list[_Record], page_path: str, *, empty: str) -> str:
        if not pages:
            return f"<p class='empty'>{html_stdlib.escape(empty)}</p>"
        rows: list[str] = []
        for page in pages:
            title = self._title(page)
            href = posixpath.relpath(self._record_relpath(page).as_posix(), posixpath.dirname(page_path))
            desc = self._unescape_text(str(page["properties"].get("description") or "")).strip()
            thumb_html = self._page_thumbnail(page, page_path)
            tasks = self._page_tasks(page)
            files = self._page_files(page)
            notes = self._page_notes_map.get(self._identity(page), [])
            meta_bits: list[str] = []
            if tasks:
                open_count = sum(1 for t in tasks if not t["properties"].get("completed"))
                done_count = len(tasks) - open_count
                if open_count and done_count:
                    meta_bits.append(f"{open_count} open, {done_count} completed tasks")
                elif open_count:
                    meta_bits.append(f"{open_count} open task{'' if open_count == 1 else 's'}")
                else:
                    meta_bits.append(f"{done_count} completed task{'' if done_count == 1 else 's'}")
            if files:
                meta_bits.append(f"{len(files)} file{'' if len(files) == 1 else 's'}")
            if notes:
                meta_bits.append(f"{len(notes)} note{'' if len(notes) == 1 else 's'}")
            modified = page["properties"].get("modified")
            if isinstance(modified, dict) and modified.get("$datetime"):
                meta_bits.append(f"Updated {self._short_date_text(modified['$datetime'])}")
            meta_html = (
                f"<div class='page-row-meta'>{''.join(f'<span>{html_stdlib.escape(bit)}</span>' for bit in meta_bits)}</div>"
                if meta_bits
                else ""
            )
            rows.append(
                "<article class='page-row'>"
                f"{thumb_html}"
                "<div class='page-row-body'>"
                f"<a class='page-row-title' href='{html_stdlib.escape(href)}'>{html_stdlib.escape(title)}</a>"
                f"{f'<p class=\"page-row-desc\">{html_stdlib.escape(desc)}</p>' if desc else ''}"
                f"{meta_html}</div></article>"
            )
        return f"<div class='page-list'>{''.join(rows)}</div>"

    def _page_thumbnail(self, page: _Record, page_path: str) -> str:
        raw_assets = page["properties"].get("assets")
        if not isinstance(raw_assets, dict):
            return ""
        image = raw_assets.get("image") or raw_assets.get("photo")
        if not isinstance(image, dict) or "$asset" not in image:
            return ""
        asset = self._assets.get(image["$asset"]["logical_id"])
        if not asset or asset.get("status") != "available" or "path" not in asset:
            return ""
        if not str(asset.get("media_type") or "").startswith("image/"):
            return ""
        src = posixpath.relpath(asset["path"], posixpath.dirname(page_path))
        return f"<img class='page-thumb' src='{html_stdlib.escape(src)}' alt='' loading='lazy'>"

    # ------------------------------------------------------------------
    # Page Record View (Self-Contained: Answers, Document, Tasks, Notes, Files)
    # ------------------------------------------------------------------

    def _render_page_record(self, record: _Record, page_path: str) -> tuple[str, str]:
        properties = record["properties"]
        title = self._title(record)
        primary_cat = self._primary_category_for_page(record)
        active_nav = self._record_relpath(primary_cat).as_posix() if primary_cat is not None else "site/uncategorized/index.html"

        crumbs = [
            f"<a href='{html_stdlib.escape(posixpath.relpath('site/index.html', posixpath.dirname(page_path)))}'>Archive</a>"
        ]
        if primary_cat is not None:
            crumbs.extend(("<span class='sep'>/</span>", self._record_link(primary_cat, page_path)))
        breadcrumb_html = f"<nav class='breadcrumbs' aria-label='Breadcrumb'>{''.join(crumbs)}</nav>"

        badges: list[str] = []
        if properties.get("active") is False:
            badges.append("inactive")
        if properties.get("public") is False or properties.get("visibility") == "private":
            badges.append("private")
        extra_cats = self._secondary_categories_for_page(record, primary_cat)
        extra_cat_html = ""
        if extra_cats:
            links = ", ".join(self._record_link(c, page_path) for c in extra_cats)
            extra_cat_html = f"<div class='header-meta'><span>Also in {links}</span></div>"
        badge_html = (
            f"<div class='badges'>{''.join(f'<span>{html_stdlib.escape(b)}</span>' for b in badges)}</div>"
            if badges
            else ""
        )

        parts = [
            "<article>",
            f"<header class='page-header'>{breadcrumb_html}"
            f"<h1>{html_stdlib.escape(title)}</h1>"
            f"{self._description(record)}{extra_cat_html}{badge_html}</header>",
        ]

        raw_assets_val = properties.get("assets")
        raw_assets = raw_assets_val if isinstance(raw_assets_val, dict) else {}
        image = raw_assets.get("image") or raw_assets.get("photo")
        if image:
            cover_html = self._render_cover_image(image, page_path)
            if cover_html:
                parts.append(cover_html)

        submission_html = self._render_submission_section(record, page_path)
        if submission_html:
            parts.append(submission_html)

        doc_plain_text = ""
        document = raw_assets.get("document")
        if document:
            doc_html, doc_plain_text = self._render_document_asset(document, page_path)
            if doc_html:
                parts.append(doc_html)

        tasks_html = self._render_page_tasks(record, page_path)
        if tasks_html:
            parts.append(tasks_html)

        notes_html = self._render_notes_section(
            self._page_notes_map.get(self._identity(record), []),
            page_path,
            heading="Notes",
        )
        if notes_html:
            parts.append(notes_html)

        files_html = self._render_files_section(self._page_files(record), page_path)
        if files_html:
            parts.append(files_html)

        pinned_html = self._render_pinned_documents(record, page_path)
        if pinned_html:
            parts.append(pinned_html)

        footer_parts: list[str] = []
        if properties.get("created") and properties.get("created") != properties.get("modified"):
            footer_parts.append(f"<span>Created {self._render_value(properties['created'], page_path)}</span>")
        if properties.get("modified"):
            footer_parts.append(f"<span>Last updated {self._render_value(properties['modified'], page_path)}</span>")
        if footer_parts:
            parts.append(f"<footer class='meta-footer'>{''.join(footer_parts)}</footer>")
        parts.append("</article>")

        return self._shell(title, "".join(parts), page_path, active_nav=active_nav), doc_plain_text

    def _render_cover_image(self, image_tag, page_path: str) -> str:
        if not isinstance(image_tag, dict) or "$asset" not in image_tag:
            return ""
        asset = self._assets.get(image_tag["$asset"]["logical_id"])
        if not asset or asset.get("status") != "available":
            warning = asset.get("warning_id", "asset-unavailable") if asset else "asset-unavailable"
            return f"<p class='missing'>Unavailable image ({html_stdlib.escape(warning)})</p>"
        if "path" not in asset:
            return ""
        href = posixpath.relpath(asset["path"], posixpath.dirname(page_path))
        label = html_stdlib.escape(image_tag["$asset"].get("name") or "Image")
        return (
            "<figure class='cover-media'>"
            f"<img src='{html_stdlib.escape(href)}' alt='{label}' loading='lazy'>"
            f"<a href='{html_stdlib.escape(href)}'>Open full image</a>"
            "</figure>"
        )

    def _render_document_asset(self, document_tag, page_path: str) -> tuple[str, str]:
        if not isinstance(document_tag, dict) or "$asset" not in document_tag:
            return "", ""
        asset = self._assets.get(document_tag["$asset"]["logical_id"])
        if not asset or asset.get("status") != "available":
            warning = asset.get("warning_id", "asset-unavailable") if asset else "asset-unavailable"
            return f"<p class='missing'>Unavailable document ({html_stdlib.escape(warning)})</p>", ""
        canonical_document = asset.get("canonical_document")
        if asset.get("type") == "html" and canonical_document:
            canonical = self.root / PurePosixPath(canonical_document)
            local_assets = self._local_assets_for_document(asset, canonical_document)
            sanitized = sanitize_stored_html(
                canonical.read_text(encoding="utf-8"),
                page_path=page_path,
                identities=self._rendered_identities,
                assets=local_assets,
            )
            if not sanitized.strip():
                return "", ""
            plain = _html_to_plain_text(sanitized)
            return f"<section class='document' aria-label='Archived document'>{sanitized}</section>", plain
        return self._render_value(document_tag, page_path), ""

    def _local_assets_for_document(self, asset: ArchiveAsset, canonical_document: str) -> dict[str, str]:
        local_assets: dict[str, str] = {}
        entity = asset.get("entity") or {}
        for candidate in self._assets.values():
            if (
                candidate.get("status") == "available"
                and "path" in candidate
                and (candidate.get("entity") or {}) == entity
            ):
                if candidate.get("name"):
                    local_assets[str(candidate["name"])] = candidate["path"]
                local_assets[candidate["logical_id"]] = candidate["path"]
                local_assets[
                    posixpath.relpath(candidate["path"], posixpath.dirname(canonical_document))
                ] = candidate["path"]
        return local_assets

    def _render_page_tasks(self, page: _Record, page_path: str) -> str:
        tasks = self._page_tasks(page)
        if not tasks:
            return ""
        # Open tasks first, then completed, each sorted alphabetically.
        tasks.sort(key=lambda t: (bool(t["properties"].get("completed")), self._title(t).casefold()))
        cards: list[str] = []
        for task in tasks:
            props = task["properties"]
            completed = bool(props.get("completed"))
            title = self._title(task)
            check = "✓" if completed else "○"
            tags: list[str] = []
            project_name = self._task_project_name(task)
            if project_name:
                tags.append(f"<span class='pill'>{html_stdlib.escape(project_name)}</span>")
            status_cls = "pill pill-done" if completed else "pill"
            tags.append(f"<span class='{status_cls}'>{'Completed' if completed else 'Open'}</span>")

            meta_bits: list[str] = []
            if props.get("due_date"):
                meta_bits.append(f"Due {self._render_value(props['due_date'], page_path)}")
            if props.get("completed_on"):
                meta_bits.append(f"Completed {self._render_value(props['completed_on'], page_path)}")
            if props.get("completed_by"):
                meta_bits.append(f"Completed by {self._render_value(props['completed_by'], page_path)}")
            if props.get("assigned_to"):
                meta_bits.append(f"Assigned to {self._render_value(props['assigned_to'], page_path)}")
            schedule = self._schedule_label(props.get("schedule"))
            if schedule:
                meta_bits.append(f"Repeats {html_stdlib.escape(schedule).lower()}")

            desc = self._unescape_text(str(props.get("description") or "")).strip()
            body_chunks: list[str] = []
            if desc:
                body_chunks.append(f"<p class='pre-wrap'>{html_stdlib.escape(desc)}</p>")
            sub_html = self._render_submission_body(props, page_path)
            if sub_html:
                body_chunks.append(sub_html)
            task_files = self._task_files(task)
            if task_files:
                file_items = "".join(self._render_file_item(f, page_path) for f in task_files)
                body_chunks.append(f"<div class='stack'>{file_items}</div>")

            history_children = (task.get("children") or {}).get("task_history") or []
            history_html = ""
            if history_children:
                history_cards: list[str] = []
                for child in history_children:
                    raw_cprops = child.get("properties")
                    cprops = raw_cprops if isinstance(raw_cprops, dict) else {}
                    ctitle = self._unescape_text(str(cprops.get("name") or "Completed task"))
                    cbody = cprops.get("body") or cprops.get("description")
                    cdetails: list[tuple[str, str]] = []
                    for label, key in (
                        ("Completed", "completed_on"),
                        ("Completed by", "completed_by"),
                        ("Created", "created"),
                    ):
                        if cprops.get(key):
                            cdetails.append((label, self._render_value(cprops[key], page_path)))
                    csub = self._render_submission_body(cprops, page_path, parent_record=task)
                    cfiles = self._records_for_all_references(cprops.get("files"), semantic_type="file")
                    cfiles_html = (
                        "<div class='stack'>"
                        + "".join(self._render_file_item(f, page_path) for f in cfiles)
                        + "</div>"
                        if cfiles
                        else ""
                    )
                    history_cards.append(
                        "<div class='history-item'>"
                        f"<h3>{html_stdlib.escape(ctitle)}</h3>"
                        f"{f'<p class=\"pre-wrap\">{html_stdlib.escape(self._unescape_text(str(cbody)))}</p>' if cbody else ''}"
                        f"{self._details(cdetails)}{csub}{cfiles_html}</div>"
                    )
                history_html = (
                    "<details class='history-disclosure'>"
                    f"<summary>Task history ({len(history_children)})</summary>"
                    f"<div class='history-list'>{''.join(history_cards)}</div></details>"
                )

            body_html = f"<div class='task-body'>{''.join(body_chunks)}</div>" if body_chunks else ""
            meta_html = (
                f"<div class='task-meta'>{''.join(f'<span>{bit}</span>' for bit in meta_bits)}</div>"
                if meta_bits
                else ""
            )
            cards.append(
                f"<article class='task-card' data-completed='{'true' if completed else 'false'}'>"
                "<div class='task-head'>"
                f"<div class='task-title-wrap'><span class='task-check' aria-hidden='true'>{check}</span>"
                f"<h3>{html_stdlib.escape(title)}</h3></div>"
                f"<div class='pill-list'>{''.join(tags)}</div></div>"
                f"{meta_html}{body_html}{history_html}</article>"
            )

        return (
            f"<section class='section'><div class='section-head'><h2>Tasks ({len(tasks)})</h2></div>"
            f"<div class='stack'>{''.join(cards)}</div></section>"
        )

    def _render_notes_section(self, notes: list[_Record], page_path: str, *, heading: str) -> str:
        if not notes:
            return ""
        cards = [self._render_note_card(note, page_path) for note in notes]
        return (
            f"<section class='section'><div class='section-head'><h2>{html_stdlib.escape(heading)} ({len(notes)})</h2></div>"
            f"<div class='stack'>{''.join(cards)}</div></section>"
        )

    def _render_note_card(self, note: _Record, page_path: str) -> str:
        props = note["properties"]
        meta_bits: list[str] = []
        if props.get("user"):
            meta_bits.append(self._render_value(props["user"], page_path))
        if props.get("created"):
            meta_bits.append(self._render_value(props["created"], page_path))
        if props.get("visibility") == "private":
            meta_bits.append("<span class='pill'>private</span>")
        explicit_title = ""
        for key in ("name", "title"):
            val = props.get(key)
            if isinstance(val, str) and val.strip():
                explicit_title = self._unescape_text(val.strip())
                break
        body = props.get("body")
        body_html = (
            f"<div class='note-body'>{html_stdlib.escape(self._unescape_text(body.strip()))}</div>"
            if isinstance(body, str) and body.strip()
            else ""
        )
        note_assets = props.get("assets")
        photo = note_assets.get("photo") if isinstance(note_assets, dict) else None
        photo_html = f"<div class='media-inline'>{self._render_value(photo, page_path)}</div>" if photo else ""
        meta_html = f"<div class='note-meta'>{' · '.join(meta_bits)}</div>" if meta_bits else ""
        heading_html = f"<h3>{html_stdlib.escape(explicit_title)}</h3>" if explicit_title else ""
        return f"<article class='note-card'>{heading_html}{meta_html}{body_html}{photo_html}</article>"

    def _render_files_section(self, files: list[_Record], page_path: str) -> str:
        if not files:
            return ""
        files.sort(key=lambda r: self._title(r).casefold())
        items = [self._render_file_item(file_record, page_path) for file_record in files]
        return (
            f"<section class='section'><div class='section-head'><h2>Files ({len(files)})</h2></div>"
            f"<div class='stack'>{''.join(items)}</div></section>"
        )

    def _render_file_item(self, file_record: _Record, page_path: str) -> str:
        props = file_record["properties"]
        title = self._title(file_record)
        filename = self._unescape_text(str(props.get("filename") or "")).strip()
        desc = self._unescape_text(str(props.get("description") or props.get("summary") or "")).strip()
        raw_assets_val = props.get("assets")
        raw_assets = raw_assets_val if isinstance(raw_assets_val, dict) else {}
        file_tag = raw_assets.get("file")

        action_html = ""
        preview_html = ""
        if isinstance(file_tag, dict) and "$asset" in file_tag:
            asset = self._assets.get(file_tag["$asset"]["logical_id"])
            if not asset or asset.get("status") != "available":
                warning = asset.get("warning_id", "asset-unavailable") if asset else "asset-unavailable"
                action_html = f"<span class='missing'>Unavailable ({html_stdlib.escape(warning)})</span>"
            elif "path" in asset:
                href = posixpath.relpath(asset["path"], posixpath.dirname(page_path))
                dl_label = f"Download {filename}" if filename and filename != title else "Download"
                action_html = f"<a class='file-dl' href='{html_stdlib.escape(href)}'>{html_stdlib.escape(dl_label)}</a>"
                if str(asset.get("media_type") or "").startswith("image/"):
                    preview_html = (
                        "<div class='media-inline'>"
                        f"<img src='{html_stdlib.escape(href)}' alt='{html_stdlib.escape(title)}' loading='lazy'></div>"
                    )

        sub_html = (
            f"<div class='note-meta'>{html_stdlib.escape(filename)}</div>"
            if filename and filename != title and not action_html
            else ""
        )
        desc_html = f"<p class='note-meta'>{html_stdlib.escape(desc)}</p>" if desc else ""
        return (
            "<article class='file-card'>"
            f"<div class='file-row'><span class='file-name'>{html_stdlib.escape(title)}</span>{action_html}</div>"
            f"{sub_html}{desc_html}{preview_html}</article>"
        )

    def _render_pinned_documents(self, record: _Record, page_path: str) -> str:
        pinned = (record.get("children") or {}).get("document_history") or []
        if not pinned:
            return ""
        items: list[str] = []
        for child in pinned:
            raw_cprops = child.get("properties")
            cprops = raw_cprops if isinstance(raw_cprops, dict) else {}
            ctitle = self._unescape_text(str(cprops.get("name") or "Pinned document version"))
            created_html = (
                f" · {self._render_value(cprops['created'], page_path)}"
                if cprops.get("created")
                else ""
            )
            raw_cassets = cprops.get("assets")
            cassets = raw_cassets if isinstance(raw_cassets, dict) else {}
            doc_tag = cassets.get("document")
            doc_html = self._render_document_asset(doc_tag, page_path)[0] if doc_tag else ""
            items.append(
                "<details class='history-disclosure'>"
                f"<summary>{html_stdlib.escape(ctitle)}<span class='muted'>{created_html}</span></summary>"
                f"<div class='history-list'>{doc_html or '<p class=\"empty\">Empty snapshot</p>'}</div></details>"
            )
        return (
            f"<section class='section'><div class='section-head'>"
            f"<h2>Pinned document versions ({len(pinned)})</h2></div>{''.join(items)}</section>"
        )

    # ------------------------------------------------------------------
    # Secondary Views (Home Notes & Private Messages)
    # ------------------------------------------------------------------

    def _home_notes_page(self, page_path: str) -> str:
        header = (
            "<header class='page-header'>"
            "<h1>Home notes</h1>"
            f"<div class='header-meta'><span>{len(self._home_notes)} note"
            f"{'' if len(self._home_notes) == 1 else 's'}</span></div>"
            "</header>"
        )
        cards = [self._render_note_card(note, page_path) for note in self._home_notes]
        body = f"<div class='stack'>{''.join(cards)}</div>" if cards else "<p class='empty'>No home notes.</p>"
        return self._shell("Home notes", header + body, page_path, active_nav=page_path)

    def _messages_index_page(self, page_path: str) -> str:
        header = (
            "<header class='page-header'>"
            "<h1>Private messages</h1>"
            "<div class='badges'><span class='pill-sensitive'>sensitive private content</span></div>"
            "</header>"
        )
        rows: list[str] = []
        for convo in self._conversations:
            href = posixpath.relpath(self._record_relpath(convo).as_posix(), posixpath.dirname(page_path))
            msgs = (convo.get("children") or {}).get("message") or []
            rows.append(
                "<article class='page-row'>"
                "<div class='page-row-body'>"
                f"<a class='page-row-title' href='{html_stdlib.escape(href)}'>{html_stdlib.escape(self._title(convo))}</a>"
                f"<div class='page-row-meta'><span>{len(msgs)} message{'' if len(msgs) == 1 else 's'}</span></div>"
                "</div></article>"
            )
        body = f"<div class='page-list'>{''.join(rows)}</div>"
        return self._shell("Private messages", header + body, page_path, active_nav=page_path)

    def _conversation_page(self, convo: _Record, page_path: str) -> str:
        title = self._title(convo)
        msgs_href = posixpath.relpath("site/messages/index.html", posixpath.dirname(page_path))
        header = (
            "<header class='page-header'>"
            f"<nav class='breadcrumbs'><a href='{html_stdlib.escape(msgs_href)}'>Private messages</a></nav>"
            f"<h1>{html_stdlib.escape(title)}</h1>"
            "<div class='badges'><span class='pill-sensitive'>sensitive private content</span></div>"
            "</header>"
        )
        messages = (convo.get("children") or {}).get("message") or []
        cards: list[str] = []
        for child in messages:
            raw_cprops = child.get("properties")
            cprops = raw_cprops if isinstance(raw_cprops, dict) else {}
            meta_bits: list[str] = []
            sender = cprops.get("sender_name") or cprops.get("sender") or cprops.get("user")
            if sender:
                meta_bits.append(self._render_value(sender, page_path))
            if cprops.get("created"):
                meta_bits.append(self._render_value(cprops["created"], page_path))
            body = cprops.get("body") or cprops.get("description") or ""
            meta_html = f"<div class='note-meta'>{' · '.join(meta_bits)}</div>" if meta_bits else ""
            cards.append(
                "<article class='msg-card sensitive-card'>"
                f"{meta_html}<div class='note-body'>{html_stdlib.escape(self._unescape_text(str(body)))}</div></article>"
            )
        section = (
            f"<section class='section'><div class='section-head'><h2>Messages ({len(messages)})</h2></div>"
            f"<div class='stack'>{''.join(cards)}</div></section>"
            if cards
            else "<p class='empty'>No messages were archived.</p>"
        )
        return self._shell(title, header + section, page_path, active_nav="site/messages/index.html")

    # ------------------------------------------------------------------
    # Form Submissions (Schema-Aware + Graceful Fallback)
    # ------------------------------------------------------------------

    def _render_submission_section(self, record: _Record, page_path: str) -> str:
        properties = record["properties"]
        body = self._render_submission_body(properties, page_path)
        if not body:
            return ""
        form_record = self._resolve_form_record(properties)
        form_sub = (
            f"<span class='section-sub'>{html_stdlib.escape(self._title(form_record))}</span>"
            if form_record is not None
            else ""
        )
        return (
            "<section class='section'>"
            f"<div class='section-head'><h2>Form answers</h2>{form_sub}</div>"
            f"<div class='card'>{body}</div></section>"
        )

    def _render_submission_body(self, properties, page_path: str, *, parent_record=None) -> str:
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
                        rows.append((label, f"<div class='media-inline'>{rendered}</div>"))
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
            parsed = self._parse_json_object(envelope.get("submission"))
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

    def _render_submission_field(self, field, value, page_path: str, *, assets_map) -> str:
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
                parts.append(f"<div class='media-inline'>{self._render_value(assets_map[field_id], page_path)}</div>")
            return "".join(parts)
        if field_type == "location":
            return self._render_location_value(value)
        if field_type == "signature":
            if field_id and field_id in assets_map:
                return f"<div class='media-inline'>{self._render_value(assets_map[field_id], page_path)}</div>"
            if isinstance(value, dict) and "$asset" in value:
                return f"<div class='media-inline'>{self._render_value(value, page_path)}</div>"
            return "Signed" if value else ""
        if field_type == "todo":
            return self._render_todo_value(value)
        if field_type == "table":
            return self._render_table_value(field, value, page_path, assets_map=assets_map)
        return self._render_untyped_submission_value(field_id, value, page_path, assets_map=assets_map)

    def _render_untyped_submission_value(self, key, value, page_path: str, *, assets_map) -> str:
        if value is None or value == "" or value == [] or value == {}:
            return ""
        if key in assets_map and isinstance(value, str) and value == key:
            return f"<div class='media-inline'>{self._render_value(assets_map[key], page_path)}</div>"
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

    def _render_internal_link_value(self, value, page_path: str) -> str:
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

    def _render_external_link_value(self, value) -> str:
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

    def _render_location_value(self, value) -> str:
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

    def _render_todo_value(self, value) -> str:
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

    def _render_table_value(self, field, value, page_path: str, *, assets_map) -> str:
        parsed = self._parse_json_object(value) if isinstance(value, str) else value
        rows_raw = parsed.get("rows") if isinstance(parsed, dict) else parsed
        if not isinstance(rows_raw, list):
            return ""
        row_dicts = [
            row
            for row in rows_raw
            if isinstance(row, dict) and any(v not in (None, "", [], {}) for v in row.values())
        ]
        if not row_dicts:
            return ""
        columns = [
            col
            for col in (field.get("columns") or [])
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

    # ------------------------------------------------------------------
    # Generic Value Rendering & Relationships
    # ------------------------------------------------------------------

    def _render_identity_link(self, identity, page_path: str, *, fallback_label: str = "") -> str:
        record = self._rendered_records.get(identity)
        if record is not None:
            return self._record_link(record, page_path)
        hidden = self._all_records.get(identity)
        if hidden is not None:
            return html_stdlib.escape(self._title(hidden))
        if fallback_label:
            return html_stdlib.escape(fallback_label)
        return "<span class='missing'>Unavailable reference</span>"

    def _render_value(self, value, page_path: str) -> str:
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
                return self._render_document_asset(value, page_path)[0]
            if "path" not in asset:
                raise ValueError("Available archive asset lacks a path.")
            href = posixpath.relpath(asset["path"], posixpath.dirname(page_path))
            label = html_stdlib.escape(tag.get("name") or "asset")
            if str(asset.get("media_type") or "").startswith("image/"):
                return (
                    f"<a href='{html_stdlib.escape(href)}'>{label}</a>"
                    f"<br><img src='{html_stdlib.escape(href)}' alt='{label}' loading='lazy'>"
                )
            return f"<a href='{html_stdlib.escape(href)}'>Download {label}</a>"
        return "<dl>" + "".join(
            f"<dt>{html_stdlib.escape(str(key))}</dt><dd>{self._render_value(nested, page_path)}</dd>"
            for key, nested in sorted(value.items())
        ) + "</dl>"

    def _details(self, rows: list[tuple[str, str]]) -> str:
        rows = [(label, value) for label, value in rows if value]
        if not rows:
            return ""
        return "<dl class='details'>" + "".join(
            f"<dt>{html_stdlib.escape(label)}</dt><dd>{value}</dd>"
            for label, value in rows
        ) + "</dl>"

    def _primary_category_for_page(self, page: _Record) -> _Record | None:
        model_id = self._reference_identity(page["properties"].get("model"))
        if model_id is not None:
            candidate = self._rendered_records.get(model_id)
            if candidate is not None and candidate["identity"]["type"] == "category":
                return candidate
        raw_cats = page["properties"].get("categories")
        for ref in raw_cats if isinstance(raw_cats, list) else []:
            cat_id = self._reference_identity(ref)
            if cat_id is not None:
                candidate = self._rendered_records.get(cat_id)
                if candidate is not None and candidate["identity"]["type"] == "category":
                    return candidate
        return None

    def _secondary_categories_for_page(
        self, page: _Record, primary_cat: _Record | None
    ) -> list[_Record]:
        primary_id = self._identity(primary_cat) if primary_cat is not None else None
        extras: list[_Record] = []
        raw_cats = page["properties"].get("categories")
        for ref in raw_cats if isinstance(raw_cats, list) else []:
            cat_id = self._reference_identity(ref)
            if cat_id is None or cat_id == primary_id:
                continue
            candidate = self._rendered_records.get(cat_id)
            if candidate is not None and candidate["identity"]["type"] == "category":
                extras.append(candidate)
        return self._dedupe_records(extras)

    def _page_tasks(self, page: _Record) -> list[_Record]:
        return self._related("task", "page", page)

    def _page_files(self, page: _Record) -> list[_Record]:
        page_id = self._identity(page)
        files = []
        for record in self._records:
            if record["identity"]["type"] != "file":
                continue
            props = record["properties"]
            if self._contains_reference(props.get("page"), page_id) or self._contains_reference(
                props.get("pages"), page_id
            ):
                if props.get("task") and not self._contains_reference(props.get("page"), page_id):
                    continue
                files.append(record)
        return self._dedupe_records(files)

    def _task_files(self, task: _Record) -> list[_Record]:
        task_id = self._identity(task)
        files = [
            record
            for record in self._records
            if record["identity"]["type"] == "file"
            and (
                self._contains_reference(record["properties"].get("task"), task_id)
                or self._contains_reference(record["properties"].get("tasks"), task_id)
                or self._contains_reference(record["properties"].get("pages"), task_id)
            )
        ]
        files.extend(
            self._records_for_all_references(task["properties"].get("files"), semantic_type="file")
        )
        return self._dedupe_records(files)

    def _task_project_name(self, task: _Record) -> str:
        props = task["properties"]
        project_id = self._reference_identity(props.get("project"))
        if project_id is None:
            model_id = self._reference_identity(props.get("model"))
            model = self._all_records.get(model_id) if model_id is not None else None
            if model is not None:
                project_id = self._reference_identity(model["properties"].get("project"))
        project = self._all_records.get(project_id) if project_id is not None else None
        if project is not None and project["identity"]["type"] == "project":
            return self._title(project)
        return ""

    def _note_page_owner(
        self, note: _Record, visible_page_ids: set[tuple[str, str, str]]
    ) -> tuple[str, str, str] | None:
        props = note["properties"]
        for candidate in (props.get("parent"), props.get("page")):
            ref_id = self._reference_identity(candidate)
            if ref_id in visible_page_ids:
                return ref_id
        for ancestor in note["identity"].get("ancestors") or []:
            ref_id = self._reference_identity(ancestor)
            if ref_id in visible_page_ids:
                return ref_id
        return None

    def _related(self, semantic_type: str, property_name: str, target: _Record) -> list[_Record]:
        identity = self._identity(target)
        return [
            record
            for record in self._records
            if record["identity"]["type"] == semantic_type
            and self._contains_reference(record["properties"].get(property_name), identity)
        ]

    def _records_for_all_references(self, value, semantic_type: str | None = None) -> list[_Record]:
        values = value if isinstance(value, list) else [value]
        found: list[_Record] = []
        for item in values:
            identity = self._reference_identity(item)
            record = self._all_records.get(identity) if identity is not None else None
            if record is not None and (
                semantic_type is None or record["identity"]["type"] == semantic_type
            ):
                found.append(record)
        return found

    def _dedupe_records(self, records: list[_Record]) -> list[_Record]:
        unique: list[_Record] = []
        seen: set[tuple[str, str, str]] = set()
        for record in records:
            identity = self._identity(record)
            if identity not in seen:
                seen.add(identity)
                unique.append(record)
        return unique

    def _is_visible_record(self, record: _Record) -> bool:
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
        return True

    @staticmethod
    def _record_relpath(record: _Record) -> PurePosixPath:
        identity = record["identity"]
        return PurePosixPath(
            "site", portable_name(identity["type"]), portable_name(identity["id"]), "index.html"
        )

    def _record_link(self, record: _Record, page_path: str) -> str:
        target = self._record_relpath(record).as_posix()
        href = posixpath.relpath(target, posixpath.dirname(page_path))
        return f"<a href='{html_stdlib.escape(href)}'>{html_stdlib.escape(self._title(record))}</a>"

    # ------------------------------------------------------------------
    # Search Indexing
    # ------------------------------------------------------------------

    def _page_search_text(self, page: _Record, doc_plain_text: str) -> str:
        parts: list[str] = []
        desc = self._unescape_text(str(page["properties"].get("description") or "")).strip()
        if desc:
            parts.append(desc)
        self._collect_submission_search_text(page["properties"], parts)
        if doc_plain_text:
            parts.append(doc_plain_text[:8_000])
        for task in self._page_tasks(page):
            parts.append(self._title(task))
            proj = self._task_project_name(task)
            if proj:
                parts.append(proj)
            tdesc = self._unescape_text(str(task["properties"].get("description") or "")).strip()
            if tdesc:
                parts.append(tdesc)
            self._collect_submission_search_text(task["properties"], parts)
            for task_file in self._task_files(task):
                parts.append(self._title(task_file))
                tfname = str(task_file["properties"].get("filename") or "").strip()
                if tfname:
                    parts.append(tfname)
            for child in (task.get("children") or {}).get("task_history") or []:
                raw_cprops = child.get("properties")
                if isinstance(raw_cprops, dict):
                    self._collect_submission_search_text(raw_cprops, parts, parent_record=task)
        for note in self._page_notes_map.get(self._identity(page), []):
            body = self._unescape_text(str(note["properties"].get("body") or "")).strip()
            if body:
                parts.append(body)
        for file_rec in self._page_files(page):
            parts.append(self._title(file_rec))
            fname = str(file_rec["properties"].get("filename") or "").strip()
            if fname:
                parts.append(fname)
        return " ".join(part for part in parts if part)[:20_000]

    def _conversation_search_text(self, convo: _Record) -> str:
        parts: list[str] = []
        for child in (convo.get("children") or {}).get("message") or []:
            raw_cprops = child.get("properties")
            body = raw_cprops.get("body") if isinstance(raw_cprops, dict) else None
            if isinstance(body, str) and body.strip():
                parts.append(self._unescape_text(body.strip()))
        return " ".join(parts)[:12_000]

    def _collect_submission_search_text(self, props: Mapping[str, object], out: list[str], *, parent_record=None) -> None:
        submission, envelope_form = self._extract_submission(props)
        if not submission:
            return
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

        def visit(val, field=None):
            if val is None or isinstance(val, bool):
                return
            if isinstance(val, (int, float)):
                out.append(str(val))
                return
            if isinstance(val, str):
                if val.startswith(("ref:", "missing:")):
                    ref_id = self._parse_portable_reference(val)
                    if ref_id is not None and ref_id in self._all_records:
                        out.append(self._title(self._all_records[ref_id]))
                    return
                if field is not None and self._normalized_field_type(field) in {"select", "radio"}:
                    choices = self._option_labels(field)
                    out.append(choices.get(val, self._unescape_text(val)))
                    return
                out.append(self._unescape_text(val))
                return
            if isinstance(val, list):
                for item in val:
                    visit(item, field=field)
                return
            if isinstance(val, dict):
                if "$ref" in val:
                    ref_id = self._reference_identity(val)
                    if ref_id is not None and ref_id in self._all_records:
                        out.append(self._title(self._all_records[ref_id]))
                    return
                if any(k.startswith("$") for k in val):
                    return
                if isinstance(val.get("rows"), list):
                    col_map = (
                        {
                            c["id"]: c
                            for c in (field.get("columns") or [])
                            if isinstance(c, dict) and isinstance(c.get("id"), str)
                        }
                        if field
                        else {}
                    )
                    for row in val["rows"]:
                        if isinstance(row, dict):
                            for cid, cval in row.items():
                                visit(cval, field=col_map.get(cid))
                    return
                if isinstance(val.get("items"), list):
                    for item in val["items"]:
                        if isinstance(item, dict) and isinstance(item.get("text"), str):
                            out.append(self._unescape_text(item["text"]))
                    return
                for sub_key, sub_val in val.items():
                    if sub_key not in {"id", "hash", "kind", "requires"}:
                        visit(sub_val)

        for fid, fval in submission.items():
            field = fields_by_id.get(fid)
            if field is not None and isinstance(field.get("title"), str):
                out.append(self._unescape_text(field["title"]))
            visit(fval, field=field)

    # ------------------------------------------------------------------
    # Parsing, Formatting & Low-Level Helpers
    # ------------------------------------------------------------------

    @classmethod
    def _contains_reference(cls, value, identity) -> bool:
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
        return unescape_reference_string(str(key)).strip().replace("_", " ")

    @staticmethod
    def _identity(record) -> tuple[str, str, str]:
        identity = record["identity"]
        return identity.get("namespace") or "", identity["type"], identity["id"]

    @staticmethod
    def _created_sort_key(record: _Record) -> str:
        created = record["properties"].get("created")
        return str(created.get("$datetime") or "") if isinstance(created, dict) else ""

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

    def _description(self, record: _Record) -> str:
        value = self._unescape_text(str(record["properties"].get("description") or "")).strip()
        return f"<p class='summary'>{html_stdlib.escape(value)}</p>" if value else ""

    def _render_date_or_datetime(self, value) -> str:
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
            parsed = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
            if parsed.hour == 0 and parsed.minute == 0 and parsed.second == 0:
                text = f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
                return f"<time datetime='{html_stdlib.escape(raw)}'>{html_stdlib.escape(text)}</time>"
        except (TypeError, ValueError):
            return html_stdlib.escape(raw)
        return cls._render_datetime(raw)

    @classmethod
    def _render_datetime(cls, value) -> str:
        text = cls._datetime_text(value)
        return f"<time datetime='{html_stdlib.escape(str(value))}'>{html_stdlib.escape(text)}</time>"

    @staticmethod
    def _datetime_text(value) -> str:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)
        except (TypeError, ValueError):
            return str(value)
        clock = parsed.strftime("%I:%M %p").lstrip("0")
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year} at {clock} UTC"

    @staticmethod
    def _short_date_text(value) -> str:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)
        except (TypeError, ValueError):
            return str(value)
        return f"{parsed.strftime('%b')} {parsed.day}, {parsed.year}"

    @classmethod
    def _title(cls, record) -> str:
        properties = record["properties"]
        for key in ("name", "title", "email", "filename", "body"):
            value = properties.get(key)
            if isinstance(value, str) and value.strip():
                return cls._unescape_text(value.strip())[:160]
        identity = record["identity"]
        return f"{identity['type'].replace('_', ' ').title()} {identity['id']}"

    @staticmethod
    def _document(title: str, body: str, *, root_prefix: str = "") -> str:
        csp = "default-src 'none'; style-src 'unsafe-inline'; script-src 'self'; img-src 'self' data:; media-src 'self'; object-src 'none'; frame-src 'none'; form-action 'none'; base-uri 'none'"
        return (
            "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta http-equiv='Content-Security-Policy' content=\"{csp}\">"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html_stdlib.escape(title)}</title><style>{STYLE}</style></head>"
            f"<body data-root='{html_stdlib.escape(root_prefix)}'>{body}</body></html>\n"
        )

    def _write(self, relative: PurePosixPath, content: str) -> None:
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.write_text(content, encoding="utf-8", newline="\n")


__all__ = ["OfflineHTMLBuilder", "sanitize_stored_html"]
