#!/usr/bin/env python3
"""Build static HTML UI review pages, root dashboard, and verify manifest coverage.

Usage:
    venv/bin/python testing/site_review/tools/build_site.py
    venv/bin/python testing/site_review/tools/build_site.py --init-folders
    venv/bin/python testing/site_review/tools/build_site.py --init-polish
    venv/bin/python testing/site_review/tools/build_site.py --track polish
    venv/bin/python testing/site_review/tools/build_site.py --check-coverage --track none
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime
import html
import json
from pathlib import Path
import re
import sys
from typing import Any


REVIEW_ROOT = Path(__file__).resolve().parent.parent
APP_ROOT = REVIEW_ROOT.parent.parent
CHECKLISTS_DIR = REVIEW_ROOT / "checklists"
MANIFEST_PATH = REVIEW_ROOT / "manifest.json"
PERSONAS_PATH = REVIEW_ROOT / "personas.json"
TEMPLATES_DIR = REVIEW_ROOT / "templates"
DEFAULT_OUTPUT_DIR = APP_ROOT / "reports" / "site-review"

AUDIT_CATEGORIES = [
    ("permission-leak", "Permission Leak"),
    ("visual", "Visual"),
    ("consistency", "Consistency"),
    ("interaction", "Interaction"),
    ("a11y", "Accessibility (a11y)"),
]

POLISH_CATEGORIES = [
    ("spacing-alignment", "Spacing & Alignment"),
    ("visual-hierarchy", "Visual Hierarchy"),
    ("design-consistency", "Design Consistency"),
    ("focus-interaction", "Focus & Interaction"),
    ("states-copy", "States & Copy"),
]

PERM_ORDER = {
    "public": 0,
    "viewer": 1,
    "view": 1,
    "editor": 2,
    "edit": 2,
    "creator": 3,
    "create": 3,
    "admin": 4,
    "owner": 5,
}

PERM_CANONICAL = {
    "public": "public",
    "anonymous": "public",
    "viewer": "viewer",
    "view": "viewer",
    "view-only": "viewer",
    "editor": "editor",
    "edit": "editor",
    "creator": "creator",
    "create": "creator",
    "admin": "admin",
    "owner": "owner",
}

PERM_LABELS = {
    "public": "Public",
    "viewer": "View Only",
    "editor": "Edit",
    "creator": "Create",
    "admin": "Admin",
    "owner": "Owner",
}

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


@dataclass
class Issue:
    issue_id: str
    title: str
    permission: str
    viewport: str
    category: str
    severity: str
    route: str
    screenshot: str
    status: str
    problem: str
    solution: str
    section_heading: str = ""


@dataclass
class ChecklistStats:
    total: int = 0
    checked: int = 0
    deployed_only: int = 0

    @property
    def pct(self) -> int:
        return round((self.checked / self.total) * 100) if self.total else 0


@dataclass
class PageReport:
    slug: str
    title: str
    group: str
    status: str
    last_inspected: str | None
    include_public: bool
    notes: str
    routes: list[str]
    templates: list[str]
    scripts: list[str]
    checklist: ChecklistStats = field(default_factory=ChecklistStats)
    issues: list[Issue] = field(default_factory=list)


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_perm(raw: str, fallback: str = "viewer") -> str:
    cleaned = raw.strip().lower().strip("`")
    return PERM_CANONICAL.get(cleaned, fallback)


def infer_section_perm(heading: str) -> str:
    low = heading.lower()
    for token in ("public", "viewer", "view only", "editor", "edit", "creator", "create", "admin", "owner"):
        if token in low:
            key = token.replace(" only", "")
            return PERM_CANONICAL.get(key, "viewer")
    return "viewer"


def parse_checklist_stats(inspect_path: Path) -> ChecklistStats:
    if not inspect_path.exists():
        return ChecklistStats()
    text = inspect_path.read_text(encoding="utf-8")
    stats = ChecklistStats()
    in_deployed = False
    for line in text.splitlines():
        stripped = line.strip()
        if "Deployed-Site-Only" in stripped:
            in_deployed = True
        elif stripped.startswith("## "):
            in_deployed = False
        if re.match(r"^- \[[ xX]\] ", stripped):
            if in_deployed:
                if "*(List anything" not in stripped:
                    stats.deployed_only += 1
            else:
                if "*(" not in stripped or not stripped.endswith(")*"):
                    stats.total += 1
                    if stripped.startswith(("- [x] ", "- [X] ")):
                        stats.checked += 1
    return stats


def parse_md_header_meta(md_path: Path) -> dict[str, str]:
    """Read top-level `- **Key:** value` metadata lines before the first `## ` heading."""
    if not md_path.exists():
        return {}
    meta: dict[str, str] = {}
    meta_re = re.compile(r"^-\s+\*\*([^*:]+):\*\*\s*(.*?)\s*$")
    for line in md_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            break
        m = meta_re.match(line.strip())
        if m:
            key = m.group(1).strip().lower()
            val = m.group(2).strip().strip("`").strip()
            meta[key] = val
    return meta


def parse_issues_md(issues_path: Path) -> list[Issue]:
    """Parse structured Markdown issues from <slug>_issues.md."""
    if not issues_path.exists():
        return []
    lines = issues_path.read_text(encoding="utf-8").splitlines()
    issues: list[Issue] = []

    current_section = ""
    current_section_perm = "viewer"
    cur_header: tuple[str, str] | None = None
    cur_meta: dict[str, str] = {}
    cur_part: str | None = None  # "problem" | "solution"
    cur_problem: list[str] = []
    cur_solution: list[str] = []

    def flush() -> None:
        nonlocal cur_header, cur_meta, cur_part, cur_problem, cur_solution
        if cur_header is None:
            return
        issue_id, title = cur_header
        perm = normalize_perm(cur_meta.get("permission", current_section_perm), current_section_perm)
        viewport = cur_meta.get("viewport", "desktop").strip().lower() or "desktop"
        category = cur_meta.get("category", "visual").strip().lower() or "visual"
        severity = cur_meta.get("severity", "medium").strip().lower() or "medium"
        route = cur_meta.get("route", "").strip()
        screenshot = cur_meta.get("screenshot", "").strip()
        status = cur_meta.get("status", "open").strip().lower() or "open"
        issues.append(
            Issue(
                issue_id=issue_id,
                title=title,
                permission=perm,
                viewport=viewport,
                category=category,
                severity=severity,
                route=route,
                screenshot=screenshot,
                status=status,
                problem="\n".join(cur_problem).strip(),
                solution="\n".join(cur_solution).strip(),
                section_heading=current_section,
            )
        )
        cur_header = None
        cur_meta = {}
        cur_part = None
        cur_problem = []
        cur_solution = []

    issue_heading_re = re.compile(r"^###\s+(?:\[([^\]]+)\]\s*)?(.+?)\s*$")
    meta_re = re.compile(r"^-\s+\*\*([^*:]+):\*\*\s*(.*?)\s*$")

    for line in lines:
        if line.startswith("## "):
            flush()
            current_section = line[3:].strip()
            current_section_perm = infer_section_perm(current_section)
            continue

        m_issue = issue_heading_re.match(line)
        if m_issue:
            flush()
            raw_id = (m_issue.group(1) or f"ISSUE-{len(issues) + 1:02d}").strip()
            raw_title = m_issue.group(2).strip()
            cur_header = (raw_id, raw_title)
            continue

        if cur_header is None:
            continue

        stripped = line.strip()
        if stripped.startswith("#### "):
            sub = stripped[5:].strip().lower()
            if "problem" in sub or "observation" in sub:
                cur_part = "problem"
            elif "solution" in sub or "fix" in sub or "suggest" in sub or "polish" in sub:
                cur_part = "solution"
            else:
                cur_part = None
            continue

        if cur_part is None:
            m_meta = meta_re.match(stripped)
            if m_meta:
                key = m_meta.group(1).strip().lower()
                val = m_meta.group(2).strip().strip("`")
                cur_meta[key] = val
                continue

        if cur_part == "problem":
            cur_problem.append(line)
        elif cur_part == "solution":
            cur_solution.append(line)

    flush()
    return issues


def render_inline_md(text: str) -> str:
    """Render safe inline markdown (code spans, bold, italic, links) into HTML."""
    escaped = html.escape(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^)]+)\)",
        r'<a href="\2" target="_blank" rel="noopener">\1</a>',
        escaped,
    )
    return escaped


def render_block_md(md: str) -> str:
    """Minimal safe markdown-to-HTML renderer for Problem and Suggested Solution blocks."""
    if not md.strip():
        return '<p class="muted">No details provided.</p>'

    out: list[str] = []
    para: list[str] = []
    in_list = False
    in_code = False
    code_lines: list[str] = []

    def flush_para() -> None:
        nonlocal para
        if para:
            out.append(f"<p>{render_inline_md(' '.join(para))}</p>")
            para = []

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for line in md.splitlines():
        if line.strip().startswith("```"):
            flush_para()
            close_list()
            if in_code:
                out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
                code_lines = []
                in_code = False
            else:
                in_code = True
            continue

        if in_code:
            code_lines.append(line)
            continue

        stripped = line.strip()
        if not stripped:
            flush_para()
            close_list()
            continue

        if stripped.startswith(("- ", "* ")):
            flush_para()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{render_inline_md(stripped[2:].strip())}</li>")
        else:
            close_list()
            para.append(stripped)

    flush_para()
    close_list()
    if in_code and code_lines:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
    return "\n".join(out)


COMMON_CSS = """
:root {
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-subtle: #f1f3f7;
  --border: #dfe3eb;
  --text: #18202c;
  --text-muted: #5a6578;
  --accent: #2d5be3;
  --accent-soft: #eef2ff;
  --high-bg: #fdecec; --high-fg: #a61d24;
  --med-bg: #fff4e0; --med-fg: #9a5b00;
  --low-bg: #e9f5ee; --low-fg: #1d6b41;
  --leak-bg: #fbe7f3; --leak-fg: #9d174d;
  --radius: 10px;
  --shadow: 0 1px 2px rgba(16, 24, 40, 0.05);
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code {
  background: var(--surface-subtle);
  padding: 0.12em 0.38em;
  border-radius: 4px;
  font-size: 0.86em;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
pre {
  background: #161b22;
  color: #e6edf3;
  padding: 0.75rem 1rem;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 0.85em;
}
pre code { background: transparent; padding: 0; color: inherit; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 30;
  background: rgba(255, 255, 255, 0.96);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
  padding: 0.85rem 1.5rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1.25rem;
}
.topbar-title { display: flex; align-items: center; gap: 0.75rem; flex-wrap: wrap; }
.topbar h1 { margin: 0; font-size: 1.15rem; font-weight: 700; }
.topbar-links { display: flex; gap: 0.5rem; align-items: center; flex-wrap: wrap; }
.btn {
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.4rem 0.75rem;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.85rem;
  font-weight: 500;
  cursor: pointer;
}
.btn:hover { background: var(--surface-subtle); text-decoration: none; }
.btn-primary { background: var(--accent); border-color: var(--accent); color: #fff; }
.btn-primary:hover { background: #2349be; }
.badge {
  display: inline-flex;
  align-items: center;
  padding: 0.15rem 0.55rem;
  border-radius: 999px;
  font-size: 0.74rem;
  font-weight: 600;
  letter-spacing: 0.01em;
  background: var(--surface-subtle);
  color: var(--text-muted);
}
.badge-high { background: var(--high-bg); color: var(--high-fg); }
.badge-medium { background: var(--med-bg); color: var(--med-fg); }
.badge-low { background: var(--low-bg); color: var(--low-fg); }
.badge-leak { background: var(--leak-bg); color: var(--leak-fg); }
.badge-perm { background: var(--accent-soft); color: var(--accent); }
.badge-status-pending { background: #eef1f5; color: #526075; }
.badge-status-checklist_ready { background: #e8f1ff; color: #1d4ed8; }
.badge-status-inspected { background: #fff4e0; color: #9a5b00; }
.badge-status-fixed, .badge-status-polished { background: #e9f5ee; color: #1d6b41; }
.muted { color: var(--text-muted); }
"""

PAGE_CSS = """
.layout {
  display: grid;
  grid-template-columns: 260px 1fr;
  gap: 1.5rem;
  max-width: 1560px;
  margin: 0 auto;
  padding: 1.25rem 1.5rem 3rem;
}
.sidebar {
  position: sticky;
  top: 4.5rem;
  align-self: start;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1rem;
  box-shadow: var(--shadow);
  display: flex;
  flex-direction: column;
  gap: 1rem;
}
.filter-group h3 {
  margin: 0 0 0.45rem;
  font-size: 0.75rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--text-muted);
}
.pill-list { display: flex; flex-direction: column; gap: 0.3rem; }
.pill-row { display: flex; flex-wrap: wrap; gap: 0.35rem; }
.pill {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
  padding: 0.42rem 0.65rem;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text);
  font-size: 0.86rem;
  font-weight: 500;
  cursor: pointer;
  text-align: left;
  width: 100%;
}
.pill-row .pill { width: auto; justify-content: center; border-color: var(--border); background: var(--surface); padding: 0.3rem 0.6rem; font-size: 0.8rem; }
.pill:hover { background: var(--surface-subtle); }
.pill.active { background: var(--accent-soft); border-color: #c7d5ff; color: var(--accent); font-weight: 600; }
.pill .count {
  font-size: 0.75rem;
  padding: 0.05rem 0.45rem;
  border-radius: 999px;
  background: rgba(24, 32, 44, 0.07);
}
.pill.active .count { background: rgba(45, 91, 227, 0.16); }
select.control-select {
  width: 100%;
  padding: 0.45rem 0.6rem;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.86rem;
}
.issues-col { display: flex; flex-direction: column; gap: 1rem; min-width: 0; }
.meta-banner {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 0.9rem 1.15rem;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.75rem;
  box-shadow: var(--shadow);
}
.issue-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  overflow: hidden;
}
.issue-header {
  padding: 0.8rem 1.1rem;
  border-bottom: 1px solid var(--border);
  background: #fafbfd;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1rem;
}
.issue-title-wrap { display: flex; align-items: center; gap: 0.55rem; flex-wrap: wrap; min-width: 0; }
.issue-id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.8rem; font-weight: 700; color: var(--text-muted); }
.issue-title { margin: 0; font-size: 1rem; font-weight: 650; }
.issue-badges { display: flex; flex-wrap: wrap; gap: 0.35rem; align-items: center; }
.issue-body {
  display: grid;
  grid-template-columns: minmax(320px, 46%) 1fr;
  gap: 1.25rem;
  padding: 1.1rem;
  align-items: start;
}
.shot-pane {
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.5rem;
  text-align: center;
}
.shot-pane img {
  display: block;
  width: 100%;
  max-height: 460px;
  object-fit: contain;
  border-radius: 5px;
  cursor: zoom-in;
  background: #fff;
}
.shot-caption {
  margin-top: 0.45rem;
  font-size: 0.76rem;
  color: var(--text-muted);
  word-break: break-all;
}
.shot-missing {
  padding: 2.5rem 1rem;
  color: var(--text-muted);
  font-size: 0.88rem;
}
.detail-pane { display: flex; flex-direction: column; gap: 0.9rem; min-width: 0; }
.detail-section {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.75rem 0.95rem;
  background: #fff;
}
.detail-section h4 {
  margin: 0 0 0.4rem;
  font-size: 0.78rem;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--text-muted);
}
.detail-section.solution { background: #f8fbff; border-color: #d6e4ff; }
.detail-section p:first-of-type { margin-top: 0; }
.detail-section p:last-child, .detail-section ul:last-child { margin-bottom: 0; }
.triage-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.6rem;
  padding-top: 0.25rem;
}
.triage-row label { font-size: 0.82rem; font-weight: 600; color: var(--text-muted); }
.triage-row select {
  padding: 0.3rem 0.55rem;
  border-radius: 6px;
  border: 1px solid var(--border);
  font-size: 0.82rem;
}
.triage-row input[type="text"] {
  flex: 1 1 200px;
  padding: 0.32rem 0.6rem;
  border-radius: 6px;
  border: 1px solid var(--border);
  font-size: 0.82rem;
}
.empty-state {
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: var(--radius);
  padding: 2.5rem 1.5rem;
  text-align: center;
  color: var(--text-muted);
}
.empty-state h2 { margin: 0 0 0.4rem; color: var(--text); font-size: 1.05rem; }
.lightbox {
  position: fixed;
  inset: 0;
  z-index: 100;
  background: rgba(15, 23, 42, 0.88);
  display: none;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 1.5rem;
}
.lightbox.open { display: flex; }
.lightbox img {
  max-width: 94vw;
  max-height: 82vh;
  border-radius: 8px;
  background: #fff;
  box-shadow: 0 12px 40px rgba(0, 0, 0, 0.45);
}
.lightbox-bar {
  margin-top: 0.85rem;
  display: flex;
  align-items: center;
  gap: 0.75rem;
  color: #f8fafc;
  font-size: 0.9rem;
}
@media (max-width: 980px) {
  .layout { grid-template-columns: 1fr; padding: 1rem; }
  .sidebar { position: static; }
  .issue-body { grid-template-columns: 1fr; }
}
"""

INDEX_CSS = """
.container { max-width: 1380px; margin: 0 auto; padding: 1.5rem 1.5rem 3rem; }
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 0.9rem;
  margin-bottom: 1.5rem;
}
.kpi {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 1rem 1.1rem;
  box-shadow: var(--shadow);
}
.kpi-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-muted); }
.kpi-value { font-size: 1.7rem; font-weight: 700; margin-top: 0.25rem; }
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 1rem;
}
.toolbar input[type="search"] {
  padding: 0.48rem 0.75rem;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--surface);
  min-width: 240px;
  font-size: 0.88rem;
}
.table-wrap {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  overflow-x: auto;
  box-shadow: var(--shadow);
}
table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
th, td { padding: 0.75rem 0.9rem; text-align: left; border-bottom: 1px solid var(--border); vertical-align: middle; }
th { font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--text-muted); background: #fafbfd; }
tr:last-child td { border-bottom: none; }
tr:hover td { background: #fafcff; }
.perm-grid { display: flex; gap: 0.3rem; flex-wrap: wrap; }
.perm-chip {
  font-size: 0.72rem;
  font-weight: 600;
  padding: 0.12rem 0.42rem;
  border-radius: 5px;
  background: var(--surface-subtle);
  color: var(--text-muted);
}
.perm-chip.nonzero { background: var(--med-bg); color: var(--med-fg); }
.progress-bar {
  width: 96px;
  height: 7px;
  border-radius: 999px;
  background: var(--surface-subtle);
  overflow: hidden;
  display: inline-block;
  vertical-align: middle;
  margin-right: 0.45rem;
}
.progress-fill { height: 100%; background: var(--accent); }
"""


def build_page_html(report: PageReport, page_dir: Path, *, track: str = "audit") -> str:
    is_polish = track == "polish"
    perms_present = (["public"] if report.include_public else []) + (
        ["viewer", "editor", "owner"]
        if is_polish
        else ["viewer", "editor", "creator", "admin", "owner"]
    )
    perm_counts = {p: 0 for p in perms_present}
    for iss in report.issues:
        perm_counts[iss.permission] = perm_counts.get(iss.permission, 0) + 1

    sorted_issues = sorted(
        report.issues,
        key=lambda i: (
            PERM_ORDER.get(i.permission, 99),
            SEVERITY_ORDER.get(i.severity, 99),
            i.issue_id,
        ),
    )

    def perm_display(perm: str) -> str:
        if is_polish and perm == "editor":
            return "Edit (No Create)"
        if is_polish and perm == "owner":
            return "Owner / Full UI"
        return PERM_LABELS.get(perm, perm.title())

    all_perm_label = "All Views" if is_polish else "All Permissions"
    perm_buttons = [
        f'<button type="button" class="pill active" data-filter-perm="all">'
        f'<span>{all_perm_label}</span><span class="count">{len(sorted_issues)}</span></button>'
    ]
    for p in perms_present:
        perm_buttons.append(
            f'<button type="button" class="pill" data-filter-perm="{p}">'
            f'<span>{html.escape(perm_display(p))}</span>'
            f'<span class="count">{perm_counts.get(p, 0)}</span></button>'
        )

    categories = POLISH_CATEGORIES if is_polish else AUDIT_CATEGORIES
    category_options = "\n".join(
        f'          <option value="{html.escape(val)}">{html.escape(label)}</option>'
        for val, label in categories
    )
    problem_heading = "Observation" if is_polish else "Problem"
    solution_heading = "Suggested Polish" if is_polish else "Suggested Solution"
    item_singular = "item" if is_polish else "issue"
    item_plural = "items" if is_polish else "issues"
    perm_filter_heading = "View" if is_polish else "Permission Level"
    sev_heading = "Impact" if is_polish else "Severity"
    sort_perm_label = "View (Viewer &rarr; Owner)" if is_polish else "Permission Level (View &rarr; Owner)"
    sort_sev_label = "Impact (High &rarr; Low)" if is_polish else "Severity (High &rarr; Low)"
    sort_id_label = "Item ID" if is_polish else "Issue ID"
    page_title_suffix = "Lagniappe Visual Polish Review" if is_polish else "Lagniappe UI Review"
    back_href = "../index.html" if is_polish else "../../index.html"
    storage_prefix = "lagniappe-polish-triage" if is_polish else "lagniappe-review-triage"
    export_filename = f"{report.slug}_polish_triage.json" if is_polish else f"{report.slug}_triage.json"

    cards_html: list[str] = []
    for idx, iss in enumerate(sorted_issues):
        shot_rel = iss.screenshot
        shot_exists = bool(shot_rel) and (page_dir / shot_rel).exists()
        if shot_exists:
            shot_block = (
                f'<img src="{html.escape(shot_rel)}" alt="{html.escape(iss.title)}" '
                f'data-lightbox-index="{idx}" loading="lazy" />'
                f'<div class="shot-caption">{html.escape(shot_rel)}</div>'
            )
        elif shot_rel:
            shot_block = (
                f'<div class="shot-missing">Screenshot file not found:<br><code>{html.escape(shot_rel)}</code></div>'
            )
        else:
            shot_block = '<div class="shot-missing">No screenshot attached.</div>'

        sev_cls = f"badge-{iss.severity}" if iss.severity in ("high", "medium", "low") else ""
        cat_cls = "badge-leak" if iss.category == "permission-leak" else ""
        route_badge = f'<span class="badge"><code>{html.escape(iss.route)}</code></span>' if iss.route else ""

        cards_html.append(
            f"""
            <article class="issue-card"
              data-id="{html.escape(iss.issue_id)}"
              data-perm="{html.escape(iss.permission)}"
              data-perm-order="{PERM_ORDER.get(iss.permission, 99)}"
              data-viewport="{html.escape(iss.viewport)}"
              data-category="{html.escape(iss.category)}"
              data-severity="{html.escape(iss.severity)}"
              data-severity-order="{SEVERITY_ORDER.get(iss.severity, 99)}"
              data-default-status="{html.escape(iss.status)}">
              <div class="issue-header">
                <div class="issue-title-wrap">
                  <span class="issue-id">{html.escape(iss.issue_id)}</span>
                  <h2 class="issue-title">{html.escape(iss.title)}</h2>
                </div>
                <div class="issue-badges">
                  <span class="badge badge-perm">{html.escape(perm_display(iss.permission))}</span>
                  <span class="badge">{html.escape(iss.viewport)}</span>
                  <span class="badge {cat_cls}">{html.escape(iss.category)}</span>
                  <span class="badge {sev_cls}">{html.escape(iss.severity)}</span>
                  {route_badge}
                </div>
              </div>
              <div class="issue-body">
                <div class="shot-pane">{shot_block}</div>
                <div class="detail-pane">
                  <section class="detail-section">
                    <h4>{problem_heading}</h4>
                    {render_block_md(iss.problem)}
                  </section>
                  <section class="detail-section solution">
                    <h4>{solution_heading}</h4>
                    {render_block_md(iss.solution)}
                  </section>
                  <div class="triage-row">
                    <label for="triage-{idx}">Triage:</label>
                    <select id="triage-{idx}" data-triage-status="{html.escape(iss.issue_id)}">
                      <option value="open">Open</option>
                      <option value="approved">Approved to Fix</option>
                      <option value="fixed">Fixed</option>
                      <option value="deferred">Deferred / Wontfix</option>
                    </select>
                    <input type="text" placeholder="Reviewer notes..." data-triage-note="{html.escape(iss.issue_id)}" />
                  </div>
                </div>
              </div>
            </article>
            """
        )

    if not cards_html:
        if is_polish:
            cards_block = f"""
        <div class="empty-state">
          <h2>No polish items logged yet for {html.escape(report.title)}</h2>
          <p>Run <code>prompts/04_run_polish_pass.md</code> across View Only, Edit (No Create), and Owner views on Desktop (1280&times;800) and Mobile (390&times;844), then update <code>{html.escape(report.slug)}_polish.md</code>.</p>
          <p class="muted">Re-run <code>tools/build_site.py --track polish</code> after updating <code>{html.escape(report.slug)}_polish.md</code>.</p>
        </div>
        """
        else:
            cards_block = f"""
        <div class="empty-state">
          <h2>No issues logged yet for {html.escape(report.title)}</h2>
          <p>Run <code>prompts/01_build_inspect_checklist.md</code> to populate <code>{html.escape(report.slug)}_inspect.md</code>,
          then run <code>prompts/02_run_page_review.md</code> to inspect across permissions and capture screenshots.</p>
          <p class="muted">Re-run <code>tools/build_site.py</code> after updating <code>{html.escape(report.slug)}_issues.md</code>.</p>
        </div>
        """
    else:
        cards_block = "\n".join(cards_html)

    status_label = report.status.replace("_", " ").title()
    inspected_str = report.last_inspected or "Not yet inspected"
    if is_polish:
        meta_right = (
            f"{len(report.templates)} templates / {len(report.scripts)} TS modules"
            f" &middot; Last inspected: {html.escape(inspected_str)}"
            f' &middot; Showing <span id="visible-count">{len(sorted_issues)}</span> / {len(sorted_issues)}'
        )
        topbar_links_html = f"""
      <a class="btn" href="../../index.html">UI Audit</a>
      <a class="btn" href="../../POLISH_GUIDE.md">Polish Guide</a>
      <a class="btn" href="{html.escape(report.slug)}_polish.md">Polish (.md)</a>
      <button type="button" class="btn btn-primary" id="export-triage">Export Triage JSON</button>"""
    else:
        checklist_str = (
            f"{report.checklist.checked}/{report.checklist.total} checklist items ({report.checklist.pct}%)"
            if report.checklist.total
            else "Checklist stub (not generated yet)"
        )
        meta_right = (
            f"{html.escape(checklist_str)} &middot; Last inspected: {html.escape(inspected_str)}"
            f' &middot; Showing <span id="visible-count">{len(sorted_issues)}</span> / {len(sorted_issues)}'
        )
        topbar_links_html = f"""
      <a class="btn" href="{html.escape(report.slug)}_inspect.md">Checklist (.md)</a>
      <a class="btn" href="{html.escape(report.slug)}_issues.md">Issues (.md)</a>
      <button type="button" class="btn btn-primary" id="export-triage">Export Triage JSON</button>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(report.title)} — {page_title_suffix}</title>
  <style>{COMMON_CSS}{PAGE_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-title">
      <a class="btn" href="{back_href}">&larr; All Pages</a>
      <h1>{html.escape(report.title)}</h1>
      <span class="badge badge-status-{html.escape(report.status)}">{html.escape(status_label)}</span>
      <span class="badge">{len(sorted_issues)} {item_singular if len(sorted_issues) == 1 else item_plural}</span>
    </div>
    <div class="topbar-links">{topbar_links_html}
    </div>
  </header>

  <div class="layout">
    <aside class="sidebar">
      <div class="filter-group">
        <h3>{perm_filter_heading}</h3>
        <div class="pill-list">
          {"".join(perm_buttons)}
        </div>
      </div>

      <div class="filter-group">
        <h3>Sort Order</h3>
        <select id="sort-order" class="control-select">
          <option value="perm">{sort_perm_label}</option>
          <option value="severity">{sort_sev_label}</option>
          <option value="viewport">Viewport (Desktop / Mobile)</option>
          <option value="id">{sort_id_label}</option>
        </select>
      </div>

      <div class="filter-group">
        <h3>Viewport</h3>
        <div class="pill-row">
          <button type="button" class="pill active" data-filter-viewport="all">All</button>
          <button type="button" class="pill" data-filter-viewport="desktop">Desktop</button>
          <button type="button" class="pill" data-filter-viewport="mobile">Mobile</button>
        </div>
      </div>

      <div class="filter-group">
        <h3>Category</h3>
        <select id="filter-category" class="control-select">
          <option value="all">All Categories</option>
{category_options}
        </select>
      </div>

      <div class="filter-group">
        <h3>{sev_heading}</h3>
        <div class="pill-row">
          <button type="button" class="pill active" data-filter-severity="all">All</button>
          <button type="button" class="pill" data-filter-severity="high">High</button>
          <button type="button" class="pill" data-filter-severity="medium">Medium</button>
          <button type="button" class="pill" data-filter-severity="low">Low</button>
        </div>
      </div>

      <div class="filter-group">
        <h3>Triage Status</h3>
        <select id="filter-triage" class="control-select">
          <option value="all">All Statuses</option>
          <option value="open">Open</option>
          <option value="approved">Approved to Fix</option>
          <option value="fixed">Fixed</option>
          <option value="deferred">Deferred / Wontfix</option>
        </select>
      </div>
    </aside>

    <main class="issues-col">
      <div class="meta-banner">
        <div>
          <strong>Scope:</strong> {html.escape(report.notes)}
        </div>
        <div class="muted" style="font-size: 0.84rem;">
          {meta_right}
        </div>
      </div>

      <div id="issues-container" style="display:flex;flex-direction:column;gap:1rem;">
        {cards_block}
      </div>

      <div id="no-match-state" class="empty-state" style="display:none;">
        <h2>No matching {item_plural}</h2>
        <p>Adjust the view, viewport, category, or {sev_heading.lower()} filters in the sidebar.</p>
      </div>
    </main>
  </div>

  <div class="lightbox" id="lightbox" role="dialog" aria-modal="true" aria-label="Screenshot preview">
    <img id="lightbox-img" src="" alt="" />
    <div class="lightbox-bar">
      <button type="button" class="btn" id="lb-prev">&larr; Prev</button>
      <span id="lb-caption"></span>
      <button type="button" class="btn" id="lb-next">Next &rarr;</button>
      <button type="button" class="btn" id="lb-close">Close (Esc)</button>
    </div>
  </div>

  <script>
  (() => {{
    const STORAGE_KEY = "{storage_prefix}:{report.slug}";
    const state = {{ perm: "all", viewport: "all", severity: "all", category: "all", triage: "all", sort: "perm" }};
    const container = document.getElementById("issues-container");
    const cards = Array.from(container.querySelectorAll(".issue-card"));
    const visibleCountEl = document.getElementById("visible-count");
    const noMatchEl = document.getElementById("no-match-state");

    function loadTriage() {{
      try {{ return JSON.parse(localStorage.getItem(STORAGE_KEY) || "{{}}"); }}
      catch {{ return {{}}; }}
    }}
    function saveTriage(data) {{
      try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(data)); }} catch {{}}
    }}

    const triageData = loadTriage();
    cards.forEach((card) => {{
      const id = card.dataset.id;
      const saved = triageData[id] || {{}};
      const status = saved.status || card.dataset.defaultStatus || "open";
      card.dataset.triage = status;
      const sel = card.querySelector("[data-triage-status]");
      const inp = card.querySelector("[data-triage-note]");
      if (sel) {{
        sel.value = status;
        sel.addEventListener("change", () => {{
          card.dataset.triage = sel.value;
          triageData[id] = {{ ...(triageData[id] || {{}}), status: sel.value }};
          saveTriage(triageData);
          apply();
        }});
      }}
      if (inp) {{
        inp.value = saved.note || "";
        inp.addEventListener("input", () => {{
          triageData[id] = {{ ...(triageData[id] || {{}}), note: inp.value }};
          saveTriage(triageData);
        }});
      }}
    }});

    function apply() {{
      const ordered = [...cards].sort((a, b) => {{
        if (state.sort === "perm") {{
          return Number(a.dataset.permOrder) - Number(b.dataset.permOrder) || Number(a.dataset.severityOrder) - Number(b.dataset.severityOrder);
        }}
        if (state.sort === "severity") {{
          return Number(a.dataset.severityOrder) - Number(b.dataset.severityOrder) || Number(a.dataset.permOrder) - Number(b.dataset.permOrder);
        }}
        if (state.sort === "viewport") {{
          return a.dataset.viewport.localeCompare(b.dataset.viewport) || Number(a.dataset.permOrder) - Number(b.dataset.permOrder);
        }}
        return a.dataset.id.localeCompare(b.dataset.id);
      }});
      let shown = 0;
      ordered.forEach((card) => {{
        container.appendChild(card);
        const matchPerm = state.perm === "all" || card.dataset.perm === state.perm;
        const matchVp = state.viewport === "all" || card.dataset.viewport === state.viewport || card.dataset.viewport === "both";
        const matchSev = state.severity === "all" || card.dataset.severity === state.severity;
        const matchCat = state.category === "all" || card.dataset.category === state.category;
        const matchTri = state.triage === "all" || card.dataset.triage === state.triage;
        const ok = matchPerm && matchVp && matchSev && matchCat && matchTri;
        card.style.display = ok ? "" : "none";
        if (ok) shown++;
      }});
      if (visibleCountEl) visibleCountEl.textContent = String(shown);
      if (noMatchEl && cards.length > 0) noMatchEl.style.display = shown === 0 ? "" : "none";
    }}

    function bindPills(attr, key) {{
      const btns = document.querySelectorAll(`[data-filter-${{attr}}]`);
      btns.forEach((btn) => {{
        btn.addEventListener("click", () => {{
          btns.forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
          state[key] = btn.getAttribute(`data-filter-${{attr}}`);
          apply();
        }});
      }});
    }}
    bindPills("perm", "perm");
    bindPills("viewport", "viewport");
    bindPills("severity", "severity");

    document.getElementById("filter-category").addEventListener("change", (e) => {{ state.category = e.target.value; apply(); }});
    document.getElementById("filter-triage").addEventListener("change", (e) => {{ state.triage = e.target.value; apply(); }});
    document.getElementById("sort-order").addEventListener("change", (e) => {{ state.sort = e.target.value; apply(); }});

    document.getElementById("export-triage").addEventListener("click", () => {{
      const payload = {{
        slug: "{report.slug}",
        track: "{track}",
        exported_at: new Date().toISOString(),
        issues: cards.map((c) => ({{
          id: c.dataset.id,
          permission: c.dataset.perm,
          viewport: c.dataset.viewport,
          severity: c.dataset.severity,
          status: c.dataset.triage,
          note: (triageData[c.dataset.id] || {{}}).note || "",
        }})),
      }};
      const blob = new Blob([JSON.stringify(payload, null, 2)], {{ type: "application/json" }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "{export_filename}";
      a.click();
      URL.revokeObjectURL(url);
    }});

    // Lightbox for visible screenshots
    const lb = document.getElementById("lightbox");
    const lbImg = document.getElementById("lightbox-img");
    const lbCap = document.getElementById("lb-caption");
    let visibleImgs = [];
    let lbPos = 0;

    function openLightbox(img) {{
      visibleImgs = Array.from(document.querySelectorAll(".issue-card")).filter((c) => c.style.display !== "none").map((c) => c.querySelector(".shot-pane img")).filter(Boolean);
      lbPos = Math.max(0, visibleImgs.indexOf(img));
      renderLightbox();
      lb.classList.add("open");
    }}
    function renderLightbox() {{
      const img = visibleImgs[lbPos];
      if (!img) return;
      lbImg.src = img.src;
      lbImg.alt = img.alt;
      lbCap.textContent = `${{lbPos + 1}} / ${{visibleImgs.length}} — ${{img.alt}}`;
    }}
    function closeLightbox() {{ lb.classList.remove("open"); }}

    document.querySelectorAll(".shot-pane img").forEach((img) => img.addEventListener("click", () => openLightbox(img)));
    document.getElementById("lb-close").addEventListener("click", closeLightbox);
    document.getElementById("lb-prev").addEventListener("click", () => {{ if (!visibleImgs.length) return; lbPos = (lbPos - 1 + visibleImgs.length) % visibleImgs.length; renderLightbox(); }});
    document.getElementById("lb-next").addEventListener("click", () => {{ if (!visibleImgs.length) return; lbPos = (lbPos + 1) % visibleImgs.length; renderLightbox(); }});
    lb.addEventListener("click", (e) => {{ if (e.target === lb) closeLightbox(); }});
    document.addEventListener("keydown", (e) => {{
      if (!lb.classList.contains("open")) return;
      if (e.key === "Escape") closeLightbox();
      if (e.key === "ArrowLeft") document.getElementById("lb-prev").click();
      if (e.key === "ArrowRight") document.getElementById("lb-next").click();
    }});

    apply();
  }})();
  </script>
</body>
</html>
"""


def _render_dashboard_html(
    *,
    title: str,
    heading: str,
    total_pages: int,
    topbar_links_html: str,
    kpis: list[tuple[str, str, str]],
    headers: list[str],
    rows_html: str,
    generated_note: str,
) -> str:
    kpi_html = "".join(
        f'<div class="kpi"><div class="kpi-label">{html.escape(label)}</div>'
        f'<div class="kpi-value"{(" " + style) if style else ""}>{html.escape(value)}</div></div>'
        for label, value, style in kpis
    )
    th_html = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)}</title>
  <style>{COMMON_CSS}{INDEX_CSS}</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-title">
      <h1>{html.escape(heading)}</h1>
      <span class="badge">{total_pages} Page Types</span>
    </div>
    <div class="topbar-links">{topbar_links_html}
    </div>
  </header>

  <main class="container">
    <section class="kpi-grid">
      {kpi_html}
    </section>

    <div class="toolbar">
      <input type="search" id="search-pages" placeholder="Filter page types..." />
      <div class="muted" style="font-size:0.82rem;">{generated_note}</div>
    </div>

    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            {th_html}
          </tr>
        </thead>
        <tbody id="pages-tbody">
          {rows_html}
        </tbody>
      </table>
    </div>
  </main>

  <script>
  (() => {{
    const input = document.getElementById("search-pages");
    const rows = Array.from(document.querySelectorAll("#pages-tbody tr"));
    input.addEventListener("input", () => {{
      const q = input.value.trim().toLowerCase();
      rows.forEach((row) => {{
        row.style.display = !q || row.dataset.search.includes(q) ? "" : "none";
      }});
    }});
  }})();
  </script>
</body>
</html>
"""


def _perm_chips_html(report: PageReport, keys: list[str]) -> str:
    counts = {k: 0 for k in keys}
    for i in report.issues:
        if i.permission in counts:
            counts[i.permission] += 1
    short = {"public": "Pub", "viewer": "V", "editor": "E", "creator": "C", "admin": "A", "owner": "O"}
    chips = []
    for k in keys:
        c = counts.get(k, 0)
        cls = "perm-chip nonzero" if c > 0 else "perm-chip"
        chips.append(f'<span class="{cls}" title="{PERM_LABELS[k]}">{short[k]}: {c}</span>')
    return "".join(chips)


def build_root_index_html(reports: list[PageReport], generated_at: str) -> str:
    total_pages = len(reports)
    checklists_ready = sum(1 for r in reports if r.status in ("checklist_ready", "inspected", "fixed") or r.checklist.total > 0)
    inspected_pages = sum(1 for r in reports if r.status in ("inspected", "fixed"))
    all_issues = [i for r in reports for i in r.issues]
    open_issues = [i for i in all_issues if i.status != "fixed"]
    perm_leaks = [i for i in open_issues if i.category == "permission-leak"]
    high_sev = [i for i in open_issues if i.severity == "high"]

    rows: list[str] = []
    for r in reports:
        keys = (["public"] if r.include_public else []) + ["viewer", "editor", "creator", "admin", "owner"]
        status_label = r.status.replace("_", " ").title()
        chk = (
            f'<span class="progress-bar"><span class="progress-fill" style="width:{r.checklist.pct}%"></span></span>'
            f'<span>{r.checklist.checked}/{r.checklist.total}</span>'
            if r.checklist.total
            else '<span class="muted">Stub</span>'
        )
        rows.append(
            f"""
            <tr data-search="{html.escape((r.title + ' ' + r.slug + ' ' + r.group + ' ' + r.notes).lower())}" data-status="{html.escape(r.status)}">
              <td>
                <strong><a href="pages/{html.escape(r.slug)}/index.html">{html.escape(r.title)}</a></strong><br>
                <span class="muted" style="font-size:0.78rem;">{html.escape(r.group)} &middot; <code>pages/{html.escape(r.slug)}/</code></span>
              </td>
              <td><span class="badge badge-status-{html.escape(r.status)}">{html.escape(status_label)}</span></td>
              <td>{chk}</td>
              <td><strong>{len(r.issues)}</strong></td>
              <td><div class="perm-grid">{_perm_chips_html(r, keys)}</div></td>
              <td class="muted" style="font-size:0.82rem;">{len(r.templates)} tpl / {len(r.scripts)} ts</td>
              <td>
                <a class="btn" href="pages/{html.escape(r.slug)}/index.html">Viewer</a>
                <a class="btn" href="pages/{html.escape(r.slug)}/{html.escape(r.slug)}_inspect.md">Inspect</a>
                <a class="btn" href="pages/{html.escape(r.slug)}/{html.escape(r.slug)}_issues.md">Issues</a>
              </td>
            </tr>
            """
        )

    return _render_dashboard_html(
        title="Lagniappe Site UI Review — Dashboard",
        heading="Lagniappe Site UI Review",
        total_pages=total_pages,
        topbar_links_html="""
      <a class="btn" href="REVIEW_GUIDE.md">Review Guide</a>
      <a class="btn" href="personas.json">Personas</a>
      <a class="btn" href="manifest.json">Manifest</a>
      <a class="btn" href="README.md">README</a>
      <a class="btn btn-primary" href="polish/index.html">Visual Polish &rarr;</a>""",
        kpis=[
            ("Page Types", str(total_pages), ""),
            ("Checklists Ready", f"{checklists_ready} / {total_pages}", ""),
            ("Pages Inspected", f"{inspected_pages} / {total_pages}", ""),
            ("Open Issues", str(len(open_issues)), ""),
            ("Permission Leaks", str(len(perm_leaks)), 'style="color:var(--leak-fg)"'),
            ("High Severity", str(len(high_sev)), 'style="color:var(--high-fg)"'),
        ],
        headers=["Page Type", "Status", "Checklist", "Issues", "By Permission (V / E / C / A / O)", "Surface", "Links"],
        rows_html="".join(rows),
        generated_note=f"Generated {html.escape(generated_at)} by <code>tools/build_site.py</code>",
    )


def build_polish_root_index_html(reports: list[PageReport], generated_at: str) -> str:
    total_pages = len(reports)
    polished_pages = sum(1 for r in reports if r.status in ("inspected", "polished", "fixed"))
    all_items = [i for r in reports for i in r.issues]
    open_items = [i for i in all_items if i.status != "fixed"]
    focus_items = [i for i in open_items if i.category == "focus-interaction"]
    high_impact = [i for i in open_items if i.severity == "high"]
    fixed_items = [i for i in all_items if i.status == "fixed"]

    rows: list[str] = []
    for r in reports:
        keys = (["public"] if r.include_public else []) + ["viewer", "editor", "owner"]
        status_label = r.status.replace("_", " ").title()
        rows.append(
            f"""
            <tr data-search="{html.escape((r.title + ' ' + r.slug + ' ' + r.group + ' ' + r.notes).lower())}" data-status="{html.escape(r.status)}">
              <td>
                <strong><a href="{html.escape(r.slug)}/index.html">{html.escape(r.title)}</a></strong><br>
                <span class="muted" style="font-size:0.78rem;">{html.escape(r.group)} &middot; <code>polish/{html.escape(r.slug)}/</code></span>
              </td>
              <td><span class="badge badge-status-{html.escape(r.status)}">{html.escape(status_label)}</span></td>
              <td><strong>{len(r.issues)}</strong></td>
              <td><div class="perm-grid">{_perm_chips_html(r, keys)}</div></td>
              <td class="muted" style="font-size:0.82rem;">{len(r.templates)} tpl / {len(r.scripts)} ts</td>
              <td>
                <a class="btn" href="{html.escape(r.slug)}/index.html">Viewer</a>
                <a class="btn" href="{html.escape(r.slug)}/{html.escape(r.slug)}_polish.md">Polish (.md)</a>
              </td>
            </tr>
            """
        )

    return _render_dashboard_html(
        title="Lagniappe Visual Polish Review — Dashboard",
        heading="Lagniappe Visual Polish Review",
        total_pages=total_pages,
        topbar_links_html="""
      <a class="btn" href="../index.html">&larr; UI Audit</a>
      <a class="btn" href="../POLISH_GUIDE.md">Polish Guide</a>
      <a class="btn" href="../fixtures.json">Fixtures</a>
      <a class="btn" href="../README.md">README</a>""",
        kpis=[
            ("Page Types", str(total_pages), ""),
            ("Pages Polished", f"{polished_pages} / {total_pages}", ""),
            ("Open Polish Items", str(len(open_items)), ""),
            ("Focus & Interaction", str(len(focus_items)), 'style="color:var(--accent)"'),
            ("High Impact", str(len(high_impact)), 'style="color:var(--high-fg)"'),
            ("Fixed", str(len(fixed_items)), 'style="color:#1d6b41"'),
        ],
        headers=["Page Type", "Status", "Items", "By View (V / E / O)", "Surface", "Links"],
        rows_html="".join(rows),
        generated_note=f"Generated {html.escape(generated_at)} by <code>tools/build_site.py --track polish</code>",
    )


def init_page_folders(
    manifest: dict[str, Any], output_dir: Path = DEFAULT_OUTPUT_DIR
) -> int:
    pages_dir = output_dir / "pages"
    inspect_tpl = (TEMPLATES_DIR / "inspect_template.md").read_text(encoding="utf-8")
    issues_tpl = (TEMPLATES_DIR / "issues_template.md").read_text(encoding="utf-8")
    created = 0

    for entry in manifest["pages"]:
        slug = entry["slug"]
        title = entry["title"]
        page_dir = pages_dir / slug
        (page_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        gitkeep = page_dir / "screenshots" / ".gitkeep"
        if not gitkeep.exists():
            gitkeep.write_text("", encoding="utf-8")

        inspect_file = page_dir / f"{slug}_inspect.md"
        if not inspect_file.exists():
            tracked_checklist = CHECKLISTS_DIR / f"{slug}_inspect.md"
            if tracked_checklist.is_file():
                content = tracked_checklist.read_text(encoding="utf-8")
            else:
                content = (
                    inspect_tpl.replace("<Page Type>", title)
                    .replace("<slug>", slug)
                    .replace("<route patterns>", ", ".join(entry.get("routes", [])))
                    .replace("<template paths>", ", ".join(entry.get("templates", [])))
                    .replace("<ts paths>", ", ".join(entry.get("scripts", [])))
                    .replace("<YYYY-MM-DD>", "TBD — run prompts/01_build_inspect_checklist.md")
                )
                if entry.get("include_public"):
                    public_block = (
                        "## 0. Public / Signed Out (`public` — unauthenticated)\n\n"
                        "### 0A. Permission & Visibility Gate\n"
                        "- [ ] *(Must appear for anonymous visitors)*\n"
                        "- [ ] *(Must NOT appear for anonymous visitors)*\n\n"
                        "### 0B. Interactive Affordances & States (Desktop & Mobile)\n"
                        "- [ ] *(Desktop)* ...\n"
                        "- [ ] *(Mobile)* ...\n\n"
                        "---\n\n"
                    )
                    content = content.replace("## 1. View Only", public_block + "## 1. View Only")
            inspect_file.write_text(content, encoding="utf-8")
            created += 1

        issues_file = page_dir / f"{slug}_issues.md"
        if not issues_file.exists():
            content = (
                issues_tpl.replace("<Page Type>", title)
                .replace("<slug>", slug)
                .replace("<YYYY-MM-DD or —>", "—")
            )
            if entry.get("include_public"):
                public_sec = "\n## 0. Public / Signed Out (`public`)\n\n_Not yet inspected._\n\n---\n\n"
                content = content.replace("\n## 1. View Only", public_sec + "## 1. View Only", 1)
            issues_file.write_text(content, encoding="utf-8")
            created += 1

    return created


def init_polish_folders(
    manifest: dict[str, Any], output_dir: Path = DEFAULT_OUTPUT_DIR
) -> int:
    polish_dir = output_dir / "polish"
    polish_tpl = (TEMPLATES_DIR / "polish_template.md").read_text(encoding="utf-8")
    created = 0

    for entry in manifest["pages"]:
        slug = entry["slug"]
        title = entry["title"]
        page_dir = polish_dir / slug
        (page_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        gitkeep = page_dir / "screenshots" / ".gitkeep"
        if not gitkeep.exists():
            gitkeep.write_text("", encoding="utf-8")

        polish_file = page_dir / f"{slug}_polish.md"
        if not polish_file.exists():
            content = (
                polish_tpl.replace("<Page Type>", title)
                .replace("<slug>", slug)
                .replace("<YYYY-MM-DD or —>", "—")
            )
            if entry.get("include_public"):
                public_sec = "\n## 0. Public / Signed Out (`public`)\n\n_Not yet inspected._\n\n---\n\n"
                content = content.replace("\n## 1. View Only", public_sec + "## 1. View Only", 1)
            polish_file.write_text(content, encoding="utf-8")
            created += 1

    return created


def check_coverage(manifest: dict[str, Any]) -> list[str]:
    """Verify 100% of Jinja templates and UI TypeScript modules exist and are mapped."""
    app_root = (REVIEW_ROOT / manifest["app_root"]).resolve()
    templates_root = app_root / "lagniappe" / "web" / "templates"
    scripts_root = app_root / "src" / "script"

    errors: list[str] = []
    if not templates_root.exists() or not scripts_root.exists():
        return [f"Could not locate app templates/scripts under {app_root}"]

    excluded = manifest.get("excluded_non_ui", {})
    excluded_templates = set(excluded.get("templates", []))
    excluded_prefixes = tuple(excluded.get("script_prefixes", []))
    excluded_suffixes = tuple(excluded.get("script_suffixes", []))

    mapped_templates = set(manifest.get("shared_chrome", {}).get("templates", []))
    mapped_scripts = set(manifest.get("shared_chrome", {}).get("scripts", []))
    for page in manifest["pages"]:
        mapped_templates.update(page.get("templates", []))
        mapped_scripts.update(page.get("scripts", []))

    actual_templates = {
        str(p.relative_to(templates_root))
        for p in templates_root.rglob("*.html")
    }
    actual_scripts = {
        f"src/script/{p.relative_to(scripts_root)}"
        for p in scripts_root.rglob("*.ts")
    }

    missing_templates = sorted((actual_templates - excluded_templates) - mapped_templates)
    stale_templates = sorted(mapped_templates - actual_templates)

    ui_scripts = {
        s
        for s in actual_scripts
        if not s.startswith(excluded_prefixes) and not s.endswith(excluded_suffixes)
    }
    missing_scripts = sorted(ui_scripts - mapped_scripts)
    stale_scripts = sorted(mapped_scripts - actual_scripts)

    if missing_templates:
        errors.append(f"Unmapped Jinja templates ({len(missing_templates)}): " + ", ".join(missing_templates))
    if stale_templates:
        errors.append(f"Non-existent templates in manifest ({len(stale_templates)}): " + ", ".join(stale_templates))
    if missing_scripts:
        errors.append(f"Unmapped UI TypeScript modules ({len(missing_scripts)}): " + ", ".join(missing_scripts))
    if stale_scripts:
        errors.append(f"Non-existent scripts in manifest ({len(stale_scripts)}): " + ", ".join(stale_scripts))

    return errors


def build_all(
    manifest: dict[str, Any], output_dir: Path = DEFAULT_OUTPUT_DIR
) -> list[PageReport]:
    pages_dir = output_dir / "pages"
    reports: list[PageReport] = []
    for entry in manifest["pages"]:
        slug = entry["slug"]
        page_dir = pages_dir / slug
        page_dir.mkdir(parents=True, exist_ok=True)
        inspect_path = page_dir / f"{slug}_inspect.md"
        if not inspect_path.exists():
            inspect_path = CHECKLISTS_DIR / f"{slug}_inspect.md"
        issues_path = page_dir / f"{slug}_issues.md"
        meta = parse_md_header_meta(issues_path)
        raw_status = meta.get("status", entry.get("status", "pending")).lower() or "pending"
        raw_date = meta.get("last inspected", "")
        last_inspected = (
            entry.get("last_inspected")
            if raw_date in ("", "—", "<YYYY-MM-DD or —>")
            else raw_date
        )

        report = PageReport(
            slug=slug,
            title=entry["title"],
            group=entry.get("group", "General"),
            status=raw_status,
            last_inspected=last_inspected,
            include_public=bool(entry.get("include_public", False)),
            notes=entry.get("notes", ""),
            routes=entry.get("routes", []),
            templates=entry.get("templates", []),
            scripts=entry.get("scripts", []),
            checklist=parse_checklist_stats(inspect_path),
            issues=parse_issues_md(issues_path),
        )
        (page_dir / "index.html").write_text(build_page_html(report, page_dir, track="audit"), encoding="utf-8")
        reports.append(report)

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "index.html").write_text(
        build_root_index_html(reports, generated_at),
        encoding="utf-8",
    )
    return reports


def build_polish_all(
    manifest: dict[str, Any], output_dir: Path = DEFAULT_OUTPUT_DIR
) -> list[PageReport]:
    polish_dir = output_dir / "polish"
    polish_dir.mkdir(parents=True, exist_ok=True)
    reports: list[PageReport] = []
    for entry in manifest["pages"]:
        slug = entry["slug"]
        page_dir = polish_dir / slug
        page_dir.mkdir(parents=True, exist_ok=True)
        polish_path = page_dir / f"{slug}_polish.md"
        meta = parse_md_header_meta(polish_path)
        raw_status = meta.get("status", "pending").lower() or "pending"
        raw_date = meta.get("last inspected", "")
        last_inspected = None if raw_date in ("", "—", "<YYYY-MM-DD or —>") else raw_date

        report = PageReport(
            slug=slug,
            title=entry["title"],
            group=entry.get("group", "General"),
            status=raw_status,
            last_inspected=last_inspected,
            include_public=bool(entry.get("include_public", False)),
            notes=entry.get("notes", ""),
            routes=entry.get("routes", []),
            templates=entry.get("templates", []),
            scripts=entry.get("scripts", []),
            issues=parse_issues_md(polish_path),
        )
        (page_dir / "index.html").write_text(build_page_html(report, page_dir, track="polish"), encoding="utf-8")
        reports.append(report)

    generated_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    (polish_dir / "index.html").write_text(
        build_polish_root_index_html(reports, generated_at),
        encoding="utf-8",
    )
    return reports


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Lagniappe UI review HTML pages and check coverage.")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for review cycle outputs and HTML viewers (default: reports/site-review).",
    )
    parser.add_argument("--init-folders", action="store_true", help="Create missing page folders and stub markdown files.")
    parser.add_argument("--init-polish", action="store_true", help="Create missing polish folders and stub markdown files.")
    parser.add_argument(
        "--track",
        choices=["all", "audit", "polish", "none"],
        default="all",
        help="Which review track to build (default: all).",
    )
    parser.add_argument("--check-coverage", action="store_true", help="Verify 100%% template and UI script coverage in manifest.json.")
    args = parser.parse_args()

    manifest = load_json(MANIFEST_PATH)
    output_dir = args.output_dir.resolve()

    if args.init_folders:
        created = init_page_folders(manifest, output_dir)
        print(f"Initialized page folders in {output_dir} ({created} new stub files created).")

    if args.init_polish:
        created = init_polish_folders(manifest, output_dir)
        print(f"Initialized polish folders in {output_dir} ({created} new stub files created).")

    if args.check_coverage:
        errors = check_coverage(manifest)
        if errors:
            for err in errors:
                print(f"COVERAGE ERROR: {err}", file=sys.stderr)
            return 1
        print("Coverage check PASSED: 100% of Jinja templates and UI TypeScript modules are mapped.")

    if args.track in ("all", "audit"):
        reports = build_all(manifest, output_dir)
        total_issues = sum(len(r.issues) for r in reports)
        print(f"Built {len(reports)} page viewers and {output_dir / 'index.html'} ({total_issues} total issues).")

    if args.track in ("all", "polish"):
        polish_reports = build_polish_all(manifest, output_dir)
        total_polish = sum(len(r.issues) for r in polish_reports)
        print(f"Built {len(polish_reports)} polish page viewers and {output_dir / 'polish' / 'index.html'} ({total_polish} total polish items).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
