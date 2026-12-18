#!/usr/bin/env python3
"""Safely unpack an exported QA feedback .zip bundle and summarize notes + screenshots."""

from __future__ import annotations

import argparse
import json
import re
import zipfile
from pathlib import Path
from typing import Any

DEFAULT_UNPACK_ROOT = Path("reports") / "qa" / "feedback"


def sanitize_dir_name(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", name.strip().lower()).strip(".-")
    return cleaned or "qa-feedback"


def safe_extract_zip(bundle_path: Path, dest_dir: Path) -> list[Path]:
    """Extract zip members into dest_dir while rejecting path-traversal entries."""
    dest_root = dest_dir.resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []

    with zipfile.ZipFile(bundle_path, "r") as zf:
        for info in zf.infolist():
            member_name = info.filename
            if not member_name or member_name.endswith("/"):
                continue
            member_path = Path(member_name)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise ValueError(f"Unsafe zip member path rejected: {member_name!r}")
            target = (dest_root / member_path).resolve()
            if dest_root not in target.parents:
                raise ValueError(f"Zip member escapes target directory: {member_name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                dst.write(src.read())
            extracted.append(target)

    return extracted


def summarize_unpacked(dest_dir: Path) -> dict[str, Any]:
    dest_root = dest_dir.resolve()
    notes_path = dest_root / "qa-notes.md"
    json_path = dest_root / "qa-feedback.json"

    summary: dict[str, Any] = {
        "directory": str(dest_root),
        "notesPath": str(notes_path) if notes_path.exists() else None,
        "feedbackJsonPath": str(json_path) if json_path.exists() else None,
        "flaggedItems": [],
        "checkedIds": [],
        "screenshots": [],
    }

    if json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        summary["checkedIds"] = data.get("checkedIds", [])
        for item in data.get("items", []):
            shots = [
                {
                    "path": str((dest_root / s["filename"]).resolve()),
                    "caption": s.get("caption", ""),
                }
                for s in item.get("screenshots", [])
            ]
            summary["screenshots"].extend(shots)
            if item.get("flagged") or item.get("note") or shots:
                summary["flaggedItems"].append(
                    {
                        "id": item.get("id"),
                        "title": item.get("title"),
                        "checked": bool(item.get("checked")),
                        "flagged": bool(item.get("flagged")),
                        "note": item.get("note", ""),
                        "screenshots": shots,
                    }
                )
        for shot in data.get("overallScreenshots", []):
            summary["screenshots"].append(
                {
                    "path": str((dest_root / shot["filename"]).resolve()),
                    "caption": shot.get("caption", ""),
                }
            )
    else:
        for path in sorted(dest_root.rglob("*")):
            if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}:
                summary["screenshots"].append({"path": str(path.resolve()), "caption": ""})

    return summary


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Unpack an exported QA feedback .zip bundle into reports/qa/feedback/."
    )
    parser.add_argument("bundle", help="Path to the exported *-qa-bundle.zip file.")
    parser.add_argument(
        "-o",
        "--output-dir",
        help="Target extraction directory (defaults to reports/qa/feedback/<bundle-stem>).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary instead of plain text.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    bundle_path = Path(args.bundle).expanduser().resolve()
    if not bundle_path.exists():
        raise FileNotFoundError(f"Bundle not found: {bundle_path}")

    dest_dir = (
        Path(args.output_dir)
        if args.output_dir
        else DEFAULT_UNPACK_ROOT / sanitize_dir_name(bundle_path.stem)
    )
    safe_extract_zip(bundle_path, dest_dir)
    summary = summarize_unpacked(dest_dir)

    if args.as_json:
        print(json.dumps(summary, indent=2))
        return 0

    print(f"Unpacked QA feedback to: {summary['directory']}")
    if summary["notesPath"]:
        print(f"Notes: {summary['notesPath']}")
    if summary["flaggedItems"]:
        print(f"\nFlagged / noted items ({len(summary['flaggedItems'])}):")
        for item in summary["flaggedItems"]:
            status = "FLAGGED" if item["flagged"] else ("checked" if item["checked"] else "open")
            print(f"- [{status}] {item['id']}: {item['title']}")
            if item["note"]:
                print(f"    Note: {item['note']}")
            for shot in item["screenshots"]:
                cap = f" ({shot['caption']})" if shot["caption"] else ""
                print(f"    Screenshot: {shot['path']}{cap}")
    else:
        print("\nNo flagged or noted items.")

    if summary["screenshots"]:
        print(f"\nAll extracted screenshots ({len(summary['screenshots'])}):")
        for shot in summary["screenshots"]:
            print(f"  {shot['path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
