#!/usr/bin/env python3
"""Render a standalone interactive HTML QA checklist from a JSON specification."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = SKILL_ROOT / "resources" / "checklist-template.html"
DEFAULT_OUTPUT_DIR = Path("reports") / "qa"


def sanitize_slug(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", value.strip().lower()).strip(".-")
    return cleaned or "qa-checklist"


def escape_json_for_script(payload: dict[str, Any]) -> str:
    """Serialize JSON safely for embedding inside an HTML <script> element."""
    raw = json.dumps(payload, ensure_ascii=False, indent=2)
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def normalize_spec(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Checklist specification must be a JSON object.")

    title = str(raw.get("title") or "Visual QA Checklist").strip()
    slug = sanitize_slug(str(raw.get("slug") or title))
    sections_raw = raw.get("sections")
    if not isinstance(sections_raw, list) or not sections_raw:
        raise ValueError("Checklist specification must include a non-empty 'sections' list.")

    seen_item_ids: set[str] = set()
    normalized_sections: list[dict[str, Any]] = []
    for idx, section in enumerate(sections_raw, start=1):
        if not isinstance(section, dict):
            raise ValueError(f"Section #{idx} must be an object.")
        sec_title = str(section.get("title") or "").strip()
        if not sec_title:
            raise ValueError(f"Section #{idx} is missing a 'title'.")
        sec_id = sanitize_slug(str(section.get("id") or f"section-{idx}-{sec_title}"))
        sec_num = str(section.get("num") or idx)

        items_raw = section.get("items")
        if not isinstance(items_raw, list) or not items_raw:
            raise ValueError(f"Section '{sec_title}' must include a non-empty 'items' list.")

        normalized_items: list[dict[str, Any]] = []
        for item_idx, item in enumerate(items_raw, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"Item #{item_idx} in '{sec_title}' must be an object.")
            item_title = str(item.get("title") or "").strip()
            if not item_title:
                raise ValueError(f"Item #{item_idx} in '{sec_title}' is missing a 'title'.")
            item_id = sanitize_slug(str(item.get("id") or f"{sec_id}-{item_idx}"))
            if item_id in seen_item_ids:
                raise ValueError(f"Duplicate checklist item id: '{item_id}'.")
            seen_item_ids.add(item_id)

            normalized_item: dict[str, Any] = {
                "id": item_id,
                "title": item_title,
                "recheck": bool(item.get("recheck", False)),
            }
            if "detailHtml" in item and item["detailHtml"] is not None:
                normalized_item["detailHtml"] = str(item["detailHtml"])
            else:
                normalized_item["detail"] = str(item.get("detail") or "")
            normalized_items.append(normalized_item)

        normalized_sections.append(
            {
                "id": sec_id,
                "num": sec_num,
                "title": sec_title,
                "items": normalized_items,
            }
        )

    default_checked_raw = raw.get("defaultChecked")
    default_checked: dict[str, bool] = {}
    if isinstance(default_checked_raw, list):
        for item_id in default_checked_raw:
            if isinstance(item_id, str) and item_id.strip():
                default_checked[item_id.strip()] = True
    elif isinstance(default_checked_raw, dict):
        for item_id, checked in default_checked_raw.items():
            if checked:
                default_checked[str(item_id).strip()] = True

    spec: dict[str, Any] = {
        "slug": slug,
        "title": title,
        "storageKey": str(raw.get("storageKey") or f"qa-{slug}").strip(),
        "exportPrefix": sanitize_slug(str(raw.get("exportPrefix") or f"{slug}-qa")),
        "defaultChecked": default_checked,
        "sections": normalized_sections,
    }

    for optional_key in (
        "badge",
        "targetUrl",
        "targetLabel",
        "scope",
        "callout",
        "calloutHtml",
        "summaryTitle",
        "summaryPrompt",
    ):
        val = raw.get(optional_key)
        if val is not None and str(val).strip():
            spec[optional_key] = str(val).strip()

    if isinstance(raw.get("meta"), list):
        spec["meta"] = [
            {"label": str(m["label"]).strip(), "value": str(m["value"]).strip()}
            for m in raw["meta"]
            if isinstance(m, dict) and m.get("label") and m.get("value")
        ]

    return spec


def render_checklist_html(spec: dict[str, Any], template_path: Path = TEMPLATE_PATH) -> str:
    normalized = normalize_spec(spec)
    template = template_path.read_text(encoding="utf-8")
    rendered = template.replace("__PAGE_TITLE__", html.escape(normalized["title"]))
    rendered = rendered.replace(
        "__CHECKLIST_CONFIG_JSON__",
        escape_json_for_script(normalized),
    )
    return rendered


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build an interactive HTML QA checklist from a JSON spec."
    )
    parser.add_argument(
        "input",
        help="Path to JSON spec file, or '-' to read JSON from stdin.",
    )
    parser.add_argument(
        "-o",
        "--output",
        help=(
            "Output HTML path. Defaults to reports/qa/<slug>-checklist.html "
            "relative to the current working directory."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.input == "-":
        raw_text = sys.stdin.read()
    else:
        raw_text = Path(args.input).read_text(encoding="utf-8")

    raw_spec = json.loads(raw_text)
    normalized = normalize_spec(raw_spec)
    rendered = render_checklist_html(normalized)

    output_path = (
        Path(args.output)
        if args.output
        else DEFAULT_OUTPUT_DIR / f"{normalized['slug']}-checklist.html"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")

    item_count = sum(len(sec["items"]) for sec in normalized["sections"])
    print(f"Wrote {output_path.resolve()} ({len(normalized['sections'])} sections, {item_count} items)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
