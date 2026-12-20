#!/usr/bin/env python3
"""Static UI consistency contract checks for Jinja templates and TypeScript.

Guards against common design-language regressions in Lagniappe:
- raw browser <details> without styles.disclosure.{summary,chevron};
- raw browser <select> without lp-select + styles.select.default;
- rounded-full text pills instead of squarish rounded-md .lp-badge badges;
- raw Tailwind palette color utilities instead of semantic OKLCH tokens;
- raw Material Symbols class names instead of semantic icon helpers; and
- raw <dialog> elements without styles.modal.wrapper / createModalDialog().
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable, Sequence
from pathlib import Path
import re
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from testing.utility.contract_common import (
    actionable_findings,
    git_changed_paths,
    provenance,
    relpath,
    repo_root_from_file,
    report_to_json,
    stable_finding_id,
    structured_report_payload,
)

TEMPLATE_ROOT = Path("lagniappe/web/templates")
SCRIPT_ROOT = Path("src/script")
GENERATED_SCRIPT_PREFIX = "src/script/generated/"

DETAILS_ALLOWLIST_PATHS: frozenset[str] = frozenset(
    {
        "lagniappe/web/templates/errors/500.html",
        "lagniappe/web/templates/manual/macros.html",
        "src/script/elements/editor/extensions/details.ts",
        "src/script/elements/primitives.ts",
    }
)
DETAILS_ALLOWLIST_ROLES: frozenset[str] = frozenset(
    {
        "proposal-document",
    }
)
SELECT_ALLOWLIST_PATHS: frozenset[str] = frozenset(
    {
        "src/script/elements/combobox/submitter.ts",
        "src/script/elements/editor/extensions/codeBlock.ts",
        "src/script/elements/primitives.ts",
    }
)
DIALOG_ALLOWLIST_PATHS: frozenset[str] = frozenset(
    {
        "src/script/shared/modalShell.ts",
    }
)
ROUNDED_FULL_ALLOWLIST_PATHS: frozenset[str] = frozenset(
    {
        "src/script/widgets/charts/historyCharts.ts",
    }
)
PALETTE_COLOR_ALLOWLIST_PATHS: frozenset[str] = frozenset()

HTML_DETAILS_OPEN_RE = re.compile(r"<details\b(?P<attrs>[^>]*)>", re.IGNORECASE | re.DOTALL)
HTML_SUMMARY_BLOCK_RE = re.compile(
    r"<summary\b(?P<attrs>[^>]*)>(?P<body>.*?)</summary>",
    re.IGNORECASE | re.DOTALL,
)
HTML_SELECT_OPEN_RE = re.compile(r"<select\b(?P<attrs>[^>]*)>", re.IGNORECASE | re.DOTALL)
HTML_DIALOG_OPEN_RE = re.compile(r"<dialog\b(?P<attrs>[^>]*)>", re.IGNORECASE | re.DOTALL)
TS_CREATE_ELEMENT_RE = re.compile(
    r"""createElement\(\s*["'](?P<tag>details|select|dialog)["']\s*\)"""
)
HTML_CLASS_ATTR_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])class\s*=\s*(?P<quote>["'])(?P<value>.*?)(?P=quote)""",
    re.DOTALL,
)
TS_STRING_LITERAL_RE = re.compile(
    r"""(?P<quote>["'`])(?P<value>(?:\\.|(?!\1).)*?)(?P=quote)""",
    re.DOTALL,
)
ROUNDED_FULL_RE = re.compile(r"\brounded-full\b")
BORDER_RADIUS_PILL_RE = re.compile(
    r"""borderRadius\s*=\s*["']9999?px["']|border-radius\s*:\s*9999?px"""
)
RAW_PALETTE_COLOR_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])"""
    r"""(?:(?:sm|md|lg|xl|2xl|hover|focus|focus-visible|active|disabled|dark|group-hover|peer-checked|data-\[[^\]]+\]):)*"""
    r"""(?:bg|text|border|ring|outline|divide|from|to|via)-"""
    r"""(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)"""
    r"""-\d{2,3}(?:/\d+)?(?![A-Za-z0-9_-])"""
)
RAW_MATERIAL_ICON_RE = re.compile(
    r"""(?<![A-Za-z0-9_-])material-(?:symbols-(?:rounded|outlined|sharp)|icons(?:-outlined|-round|-sharp)?)(?![A-Za-z0-9_-])"""
)
JINJA_COMMENT_RE = re.compile(r"\{#.*?#\}", re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
TS_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
TS_LINE_COMMENT_RE = re.compile(r"(?m)(^|[^:\\])//[^\n]*")
CIRCULAR_TOKEN_RE = re.compile(
    r"""(?:\bsize-\S+|\bh-full\b|\banimate-pulse\b|\bh-2\.5\s+flex-1\b|\bw-11\b|\bmin-w-4\s+h-4\b|\bw-(\d+(?:\.\d+)?)\s+h-\1\b|\bh-(\d+(?:\.\d+)?)\s+w-\2\b)"""
)
PILL_TEXT_CUE_RE = re.compile(r"""(?:\bpx-\S+|\btext-(?:xs|sm|base)\b|\btext-\[)""")
DATA_ROLE_RE = re.compile(r"""data-role\s*=\s*["'](?P<role>[^"']+)["']""")


def _line_number(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _mask_newlines_only(match: re.Match[str]) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _strip_template_comments(source: str) -> str:
    cleaned = JINJA_COMMENT_RE.sub(_mask_newlines_only, source)
    return HTML_COMMENT_RE.sub(_mask_newlines_only, cleaned)


def _strip_ts_comments(source: str) -> str:
    cleaned = TS_BLOCK_COMMENT_RE.sub(_mask_newlines_only, source)
    return TS_LINE_COMMENT_RE.sub(
        lambda m: m.group(1) + (" " * (len(m.group(0)) - len(m.group(1)))),
        cleaned,
    )


def _finding(
    kind: str,
    location: str,
    message: str,
    severity: str = "error",
) -> dict[str, str]:
    return {
        "id": stable_finding_id(kind, location, message),
        "kind": kind,
        "severity": severity,
        "location": location,
        "message": message,
    }


def _is_circular_or_bar_class(class_text: str) -> bool:
    return bool(CIRCULAR_TOKEN_RE.search(class_text))


def _check_template(relative_path: str, source: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    cleaned = _strip_template_comments(source)

    # 1. Raw <details> without styles.disclosure.{summary,chevron}
    if relative_path not in DETAILS_ALLOWLIST_PATHS:
        for match in HTML_DETAILS_OPEN_RE.finditer(cleaned):
            attrs = match.group("attrs")
            role_match = DATA_ROLE_RE.search(attrs)
            if role_match and role_match.group("role") in DETAILS_ALLOWLIST_ROLES:
                continue
            line = _line_number(cleaned, match.start())
            tail = cleaned[match.end() : match.end() + 2000]
            summary_match = HTML_SUMMARY_BLOCK_RE.search(tail)
            summary_attrs = summary_match.group("attrs") if summary_match else ""
            summary_body = summary_match.group("body") if summary_match else ""
            has_styled_summary = "styles.disclosure.summary" in summary_attrs or (
                "list-none" in summary_attrs
                and "-webkit-details-marker" in summary_attrs
            )
            summary_ok = bool(
                summary_match
                and has_styled_summary
                and "styles.disclosure.chevron" in summary_body
            )
            if not summary_ok:
                findings.append(
                    _finding(
                        "raw-details-element",
                        f"{relative_path}:{line}",
                        "Raw <details> is missing styles.disclosure.summary and/or "
                        "styles.disclosure.chevron. Use common.disclosure(...) or "
                        "apply styles.disclosure.{summary,chevron} with render_icon('down', ...).",
                    )
                )

    # 2. Raw <select> without lp-select wrapper and styles.select.default
    if relative_path not in SELECT_ALLOWLIST_PATHS:
        for match in HTML_SELECT_OPEN_RE.finditer(cleaned):
            line = _line_number(cleaned, match.start())
            attrs = match.group("attrs")
            before = cleaned[max(0, match.start() - 400) : match.start()]
            has_wrapper = "lp-select" in before or "lp-select" in attrs
            has_style = "styles.select." in attrs
            if not (has_wrapper and has_style):
                findings.append(
                    _finding(
                        "raw-select-element",
                        f"{relative_path}:{line}",
                        "Raw browser <select> is missing lp-select and/or styles.select.default. "
                        "Use common.select(...) in Jinja and mount SelectBox / initSelectBoxes() in TypeScript.",
                    )
                )

    # 3. Raw <dialog> without styles.modal.wrapper
    if relative_path not in DIALOG_ALLOWLIST_PATHS:
        for match in HTML_DIALOG_OPEN_RE.finditer(cleaned):
            attrs = match.group("attrs")
            if "styles.modal.wrapper" not in attrs and "lp-modal" not in attrs:
                line = _line_number(cleaned, match.start())
                findings.append(
                    _finding(
                        "raw-dialog-element",
                        f"{relative_path}:{line}",
                        "Raw <dialog> is missing styles.modal.wrapper. Use styles.modal.* "
                        "with <dialog id='modal' closedby='any'>.",
                    )
                )

    # 4. rounded-full text pills, raw Tailwind palette colors, raw Material classes
    for match in HTML_CLASS_ATTR_RE.finditer(cleaned):
        class_value = match.group("value")
        line = _line_number(cleaned, match.start())

        if (
            relative_path not in ROUNDED_FULL_ALLOWLIST_PATHS
            and ROUNDED_FULL_RE.search(class_value)
            and PILL_TEXT_CUE_RE.search(class_value)
            and not _is_circular_or_bar_class(class_value)
        ):
            findings.append(
                _finding(
                    "rounded-full-pill",
                    f"{relative_path}:{line}",
                    "Avoid rounded-full on text badges/pills. Lagniappe uses squarish "
                    "rounded-md badges with .lp-badge (optical text-box centering): "
                    "use badge.pill(...) or styles.badge.{default,compact,neutral,count}.",
                )
            )

        if relative_path not in PALETTE_COLOR_ALLOWLIST_PATHS:
            for color_match in RAW_PALETTE_COLOR_RE.finditer(class_value):
                findings.append(
                    _finding(
                        "raw-palette-color",
                        f"{relative_path}:{line}",
                        f"Raw Tailwind palette color '{color_match.group(0)}'. Use semantic "
                        "OKLCH tokens (canvas, surface, base-*, kind-*, page-*, task-*, "
                        "project-*, form-*, category-*, user-*, note-*, file-*, delete-*, code).",
                    )
                )

        if RAW_MATERIAL_ICON_RE.search(class_value):
            findings.append(
                _finding(
                    "raw-material-icon",
                    f"{relative_path}:{line}",
                    "Avoid raw Material icon classes. Use render_icon('<semantic-id>') "
                    "with an ID from src/style/icons.yaml.",
                )
            )

    return findings


def _check_script(relative_path: str, source: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    cleaned = _strip_ts_comments(source)

    # 1. Raw createElement("details" | "select" | "dialog")
    for match in TS_CREATE_ELEMENT_RE.finditer(cleaned):
        tag = match.group("tag")
        line = _line_number(cleaned, match.start())
        window_start = max(0, match.start() - 500)
        window_end = min(len(cleaned), match.end() + 700)
        window = cleaned[window_start:window_end]

        if tag == "details" and relative_path not in DETAILS_ALLOWLIST_PATHS:
            if (
                "STYLES.disclosure.summary" not in window
                or "STYLES.disclosure.chevron" not in window
            ):
                findings.append(
                    _finding(
                        "raw-details-element",
                        f"{relative_path}:{line}",
                        "Raw document.createElement('details') without Lagniappe disclosure styles. "
                        "Use primitives.disclosure(...) from src/script/elements/primitives.ts.",
                    )
                )
        elif tag == "select" and relative_path not in SELECT_ALLOWLIST_PATHS:
            if "lp-select" not in window or "STYLES.select." not in window:
                findings.append(
                    _finding(
                        "raw-select-element",
                        f"{relative_path}:{line}",
                        "Raw document.createElement('select') without lp-select + STYLES.select.*. "
                        "Use primitives.select(...) + SelectBox / initSelectBoxes().",
                    )
                )
        elif (
            tag == "dialog"
            and relative_path not in DIALOG_ALLOWLIST_PATHS
            and "STYLES.modal.wrapper" not in window
            and "lp-modal" not in window
        ):
            findings.append(
                _finding(
                    "raw-dialog-element",
                    f"{relative_path}:{line}",
                    "Raw document.createElement('dialog') without modal shell. "
                    "Use createModalDialog() from src/script/shared/modalShell.ts.",
                )
            )

    # 2. Inline HTML strings & class strings in TS
    for match in TS_STRING_LITERAL_RE.finditer(cleaned):
        value = match.group("value")
        line = _line_number(cleaned, match.start())

        if (
            relative_path not in ROUNDED_FULL_ALLOWLIST_PATHS
            and ROUNDED_FULL_RE.search(value)
            and PILL_TEXT_CUE_RE.search(value)
            and not _is_circular_or_bar_class(value)
        ):
            findings.append(
                _finding(
                    "rounded-full-pill",
                    f"{relative_path}:{line}",
                    "Avoid rounded-full on text badges/pills. Lagniappe uses squarish "
                    "rounded-md badges with .lp-badge (optical text-box centering): "
                    "use primitives.badge({ ..., variant }) or STYLES.badge.{default,compact,neutral,count}.",
                )
            )

        if relative_path not in PALETTE_COLOR_ALLOWLIST_PATHS:
            for color_match in RAW_PALETTE_COLOR_RE.finditer(value):
                findings.append(
                    _finding(
                        "raw-palette-color",
                        f"{relative_path}:{line}",
                        f"Raw Tailwind palette color '{color_match.group(0)}'. Use semantic "
                        "OKLCH tokens (canvas, surface, base-*, kind-*, page-*, task-*, "
                        "project-*, form-*, category-*, user-*, note-*, file-*, delete-*, code).",
                    )
                )

        if RAW_MATERIAL_ICON_RE.search(value):
            findings.append(
                _finding(
                    "raw-material-icon",
                    f"{relative_path}:{line}",
                    "Avoid raw Material icon classes. Use createIcon('<semantic-id>') or "
                    "setIcon(el, '<semantic-id>') with an ID from src/style/icons.yaml.",
                )
            )

        if (
            relative_path not in DETAILS_ALLOWLIST_PATHS
            and HTML_DETAILS_OPEN_RE.search(value)
            and (
                "STYLES.disclosure.summary" not in value
                or "STYLES.disclosure.chevron" not in value
            )
        ):
            findings.append(
                _finding(
                    "raw-details-element",
                    f"{relative_path}:{line}",
                    "Raw <details> in template literal without STYLES.disclosure.{summary,chevron}. "
                    "Use primitives.disclosure(...) from src/script/elements/primitives.ts.",
                )
            )

        if (
            relative_path not in SELECT_ALLOWLIST_PATHS
            and HTML_SELECT_OPEN_RE.search(value)
            and ("lp-select" not in value or "STYLES.select." not in value)
        ):
            findings.append(
                _finding(
                    "raw-select-element",
                    f"{relative_path}:{line}",
                    "Raw <select> in template literal without lp-select + STYLES.select.*. "
                    "Use primitives.select(...) + SelectBox / initSelectBoxes().",
                )
            )

    if relative_path not in ROUNDED_FULL_ALLOWLIST_PATHS:
        for match in BORDER_RADIUS_PILL_RE.finditer(cleaned):
            line = _line_number(cleaned, match.start())
            findings.append(
                _finding(
                    "rounded-full-pill",
                    f"{relative_path}:{line}",
                    "Avoid border-radius 999px/9999px on UI badges/pills. Use squarish "
                    "rounded-md badges via primitives.badge(...) / STYLES.badge.*.",
                )
            )

    return findings


def is_ui_source_path(relative_path: str) -> bool:
    normalized = relative_path.replace("\\", "/")
    if normalized.startswith(GENERATED_SCRIPT_PREFIX):
        return False
    if normalized.startswith(f"{TEMPLATE_ROOT.as_posix()}/") and normalized.endswith(
        ".html"
    ):
        return True
    return normalized.startswith(f"{SCRIPT_ROOT.as_posix()}/") and normalized.endswith(
        (".ts", ".mts")
    )


def scan_text(relative_path: str, source: str) -> list[dict[str, str]]:
    normalized = relative_path.replace("\\", "/")
    if normalized.endswith(".html"):
        return _check_template(normalized, source)
    if normalized.endswith((".ts", ".mts", ".js", ".mjs")):
        return _check_script(normalized, source)
    return []


def iter_ui_files(repo_root: Path) -> Iterable[Path]:
    templates_dir = repo_root / TEMPLATE_ROOT
    if templates_dir.is_dir():
        for path in sorted(templates_dir.rglob("*.html")):
            yield path
    script_dir = repo_root / SCRIPT_ROOT
    if script_dir.is_dir():
        for path in sorted(script_dir.rglob("*.ts")):
            relative = relpath(path, repo_root)
            if is_ui_source_path(relative):
                yield path


def scan_paths(repo_root: Path, paths: Sequence[Path]) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    seen: set[Path] = set()
    for candidate in paths:
        resolved = candidate if candidate.is_absolute() else (repo_root / candidate)
        resolved = resolved.resolve()
        if resolved in seen or not resolved.is_file():
            continue
        seen.add(resolved)
        relative = relpath(resolved, repo_root)
        if not is_ui_source_path(relative):
            continue
        source = resolved.read_text(encoding="utf-8")
        findings.extend(scan_text(relative, source))
    return sorted(
        findings,
        key=lambda item: (item["location"], item["kind"], item["message"]),
    )


def scan_repository(repo_root: Path) -> list[dict[str, str]]:
    return scan_paths(repo_root, list(iter_ui_files(repo_root)))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py ui-contracts",
        description="Static UI consistency contract checks for templates and TypeScript.",
    )
    parser.add_argument(
        "--changed",
        nargs="?",
        const="HEAD",
        default=None,
        metavar="BASE",
        help="Check only git-changed templates and TypeScript files against BASE (default HEAD).",
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        default=None,
        help="Check only specific file paths (relative to repo root or absolute).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit non-zero when error findings are present.",
    )
    parser.add_argument(
        "--fail-on",
        choices=("error", "warning"),
        default="error",
        help="Minimum severity that fails --check (default: error).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable structured JSON output.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    repo_root = repo_root_from_file()

    if args.paths is not None:
        targets = [Path(raw) for raw in args.paths]
        mode = "paths"
    elif args.changed is not None:
        changed = git_changed_paths(repo_root, base=args.changed)
        targets = [repo_root / path for path in sorted(changed) if is_ui_source_path(path)]
        mode = f"changed:{args.changed}"
    else:
        targets = list(iter_ui_files(repo_root))
        mode = "all"

    findings = scan_paths(repo_root, targets)
    actionable = actionable_findings(findings, fail_on=args.fail_on)

    if args.json:
        payload = structured_report_payload(
            kind="ui-contracts-report",
            report={
                "mode": mode,
                "files_checked": len(targets),
                "finding_count": len(findings),
            },
            report_provenance=provenance(repo_root, ["ui-contracts", *(argv or [])]),
            findings=findings,
        )
        print(report_to_json(payload))
    else:
        if findings:
            print(
                f"UI consistency contracts found {len(findings)} issue(s) "
                f"across {len(targets)} file(s):"
            )
            for item in findings:
                print(
                    f"  [{item['severity'].upper()}] {item['location']} "
                    f"({item['kind']}): {item['message']}"
                )
        else:
            print(f"UI consistency contracts valid ({len(targets)} file(s) checked).")

    return 1 if args.check and actionable else 0


if __name__ == "__main__":
    raise SystemExit(main())
