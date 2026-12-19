"""Tests for the tracked implement-and-review workspace skill and QA checklist scripts."""

from __future__ import annotations

import importlib.util
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "implement-and-review"
SCRIPTS_DIR = SKILL_DIR / "scripts"
TEMPLATE_PATH = SKILL_DIR / "resources" / "checklist-template.html"


def _load_script(name: str) -> Any:
    path = SCRIPTS_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"skill_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_skill_definition_and_resources_present() -> None:
    skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---\n")
    assert "\nname: implement-and-review\n" in skill_md
    assert "\ndescription:" in skill_md
    assert TEMPLATE_PATH.is_file()

    gitignore_path = REPO_ROOT / ".gitignore"
    if (REPO_ROOT / ".git").exists() or gitignore_path.is_file():
        gitignore = gitignore_path.read_text(encoding="utf-8")
        assert ".agents/" not in gitignore.splitlines()

    gcloudignore = (REPO_ROOT / ".gcloudignore").read_text(encoding="utf-8")
    assert "/.agents/" in gcloudignore.splitlines()
    assert "/reports/" in gcloudignore.splitlines()


def test_build_checklist_renders_safe_embedded_json_and_defaults(tmp_path: Path) -> None:
    builder = _load_script("build_checklist")
    spec = {
        "slug": "Feature A / Round 1",
        "title": "Feature A — Visual QA Checklist",
        "badge": "Round 1",
        "scope": "Interactive review checks",
        "calloutHtml": "<strong>Seeded:</strong> test fixtures ready",
        "defaultChecked": ["item-passed"],
        "sections": [
            {
                "id": "core",
                "title": "Core Flow",
                "items": [
                    {
                        "id": "item-passed",
                        "title": "Already passing check",
                        "detail": "Safe literal </script><script>alert(1)</script> text",
                    },
                    {
                        "id": "item-recheck",
                        "title": "Fixed item",
                        "detailHtml": "Press <kbd>Ctrl</kbd>+<kbd>K</kbd>",
                        "recheck": True,
                    },
                ],
            }
        ],
    }

    spec_path = tmp_path / "spec.json"
    out_path = tmp_path / "reports" / "qa" / "feature-a-checklist.html"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")

    rc = builder.main([str(spec_path), "--output", str(out_path)])
    assert rc == 0
    rendered = out_path.read_text(encoding="utf-8")

    assert "__PAGE_TITLE__" not in rendered
    assert "__CHECKLIST_CONFIG_JSON__" not in rendered
    assert "</script><script>alert(1)</script>" not in rendered

    match = re.search(
        r'<script id="qa-checklist-config" type="application/json">(.*?)</script>',
        rendered,
        flags=re.DOTALL,
    )
    assert match is not None
    embedded = json.loads(match.group(1))
    assert embedded["slug"] == "feature-a-round-1"
    assert embedded["storageKey"] == "qa-feature-a-round-1"
    assert embedded["defaultChecked"] == {"item-passed": True}
    assert embedded["sections"][0]["num"] == "1"
    assert embedded["sections"][0]["items"][1]["recheck"] is True


def test_build_checklist_rejects_duplicate_item_ids() -> None:
    builder = _load_script("build_checklist")
    bad_spec = {
        "title": "Duplicate Test",
        "sections": [
            {
                "id": "s1",
                "title": "Section 1",
                "items": [
                    {"id": "dup", "title": "First"},
                    {"id": "dup", "title": "Second"},
                ],
            }
        ],
    }
    with pytest.raises(ValueError, match="Duplicate checklist item id"):
        builder.normalize_spec(bad_spec)


def test_unpack_feedback_extracts_bundle_and_blocks_zip_slip(tmp_path: Path) -> None:
    unpacker = _load_script("unpack_feedback")

    good_zip = tmp_path / "feature-a-qa-bundle.zip"
    png_bytes = b"\x89PNG\r\n\x1a\nfake-png-payload"
    feedback_payload = {
        "schemaVersion": 1,
        "slug": "feature-a",
        "checkedIds": ["item-ok"],
        "flaggedIds": ["item-bug"],
        "items": [
            {
                "id": "item-ok",
                "title": "Working item",
                "checked": True,
                "flagged": False,
                "note": "",
                "screenshots": [],
            },
            {
                "id": "item-bug",
                "title": "Misaligned badge",
                "checked": False,
                "flagged": True,
                "note": "Icon sits 2px low",
                "screenshots": [
                    {
                        "filename": "screenshots/item-bug-1.png",
                        "caption": "Badge alignment",
                        "mimeType": "image/png",
                    }
                ],
            },
        ],
        "overallScreenshots": [],
    }

    with zipfile.ZipFile(good_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("qa-notes.md", "# Feature A — QA Notes\n- [ ] Misaligned badge [FLAGGED]\n")
        zf.writestr("qa-feedback.json", json.dumps(feedback_payload))
        zf.writestr("screenshots/item-bug-1.png", png_bytes)

    extract_dir = tmp_path / "out"
    rc = unpacker.main([str(good_zip), "--output-dir", str(extract_dir)])
    assert rc == 0
    assert (extract_dir / "screenshots" / "item-bug-1.png").read_bytes() == png_bytes

    summary = unpacker.summarize_unpacked(extract_dir)
    assert summary["checkedIds"] == ["item-ok"]
    assert len(summary["flaggedItems"]) == 1
    assert summary["flaggedItems"][0]["id"] == "item-bug"
    assert summary["flaggedItems"][0]["screenshots"][0]["caption"] == "Badge alignment"

    evil_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("../escape.txt", "nope")

    with pytest.raises(ValueError, match="Unsafe zip member path"):
        unpacker.safe_extract_zip(evil_zip, tmp_path / "evil-out")
