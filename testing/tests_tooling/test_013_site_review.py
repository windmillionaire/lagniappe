"""Offline integrity and coverage checks for the site UI review framework."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import sys
from typing import Any

import pytest


pytestmark = pytest.mark.tooling
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
REVIEW_ROOT = REPOSITORY_ROOT / "testing" / "site_review"


def _load_build_site() -> Any:
    module_path = REVIEW_ROOT / "tools" / "build_site.py"
    spec = importlib.util.spec_from_file_location("site_review_build_site", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_site_review_manifest_covers_all_templates_and_ui_scripts():
    build_site = _load_build_site()
    manifest = build_site.load_json(REVIEW_ROOT / "manifest.json")

    assert (REVIEW_ROOT / manifest["app_root"]).resolve() == REPOSITORY_ROOT
    errors = build_site.check_coverage(manifest)
    assert errors == [], "\n".join(errors)


def test_site_review_framework_assets_are_complete_and_portable():
    manifest = json.loads((REVIEW_ROOT / "manifest.json").read_text(encoding="utf-8"))
    personas = json.loads((REVIEW_ROOT / "personas.json").read_text(encoding="utf-8"))

    for required in (
        "README.md",
        "REVIEW_GUIDE.md",
        "POLISH_GUIDE.md",
        "prompts/01_build_inspect_checklist.md",
        "prompts/02_run_page_review.md",
        "prompts/03_triage_and_fix.md",
        "prompts/04_run_polish_pass.md",
        "templates/inspect_template.md",
        "templates/issues_template.md",
        "templates/polish_template.md",
        "tools/build_site.py",
        "tools/seed_review_fixtures.py",
    ):
        assert (REVIEW_ROOT / required).is_file(), required

    slugs = [page["slug"] for page in manifest["pages"]]
    assert len(slugs) == len(set(slugs))
    for slug in slugs:
        checklist = REVIEW_ROOT / "checklists" / f"{slug}_inspect.md"
        assert checklist.is_file(), f"Missing tracked checklist for {slug}"
        assert checklist.stat().st_size > 0, slug

    owner = next(p for p in personas["personas"] if p["id"] == "owner")
    assert owner["email"] is None
    assert owner["managed_by_seeder"] is False

    home_dir = str(Path.home())
    machine_path_re = re.compile(
        r"(?:^|[\s\"'`(])(?:/home/[^/\s]+/|/Users/[^/\s]+/|C:\\Users\\)|lagniappe-site-review"
    )
    for path in REVIEW_ROOT.rglob("*"):
        if path.is_file() and path.suffix in {".md", ".json", ".py"}:
            text = path.read_text(encoding="utf-8")
            assert home_dir not in text, f"Local home directory leaked into {path}"
            assert not machine_path_re.search(text), f"Machine-specific path leaked into {path}"


def test_site_review_builder_initializes_and_builds_into_output_dir(tmp_path):
    build_site = _load_build_site()
    manifest = build_site.load_json(REVIEW_ROOT / "manifest.json")

    audit_created = build_site.init_page_folders(manifest, tmp_path)
    polish_created = build_site.init_polish_folders(manifest, tmp_path)
    assert audit_created == len(manifest["pages"]) * 2
    assert polish_created == len(manifest["pages"])

    audit_reports = build_site.build_all(manifest, tmp_path)
    polish_reports = build_site.build_polish_all(manifest, tmp_path)

    assert len(audit_reports) == len(manifest["pages"])
    assert len(polish_reports) == len(manifest["pages"])
    assert (tmp_path / "index.html").is_file()
    assert (tmp_path / "polish" / "index.html").is_file()
    for report in audit_reports:
        assert report.checklist.total > 0, report.slug
        assert (tmp_path / "pages" / report.slug / "index.html").is_file()
        assert (tmp_path / "polish" / report.slug / "index.html").is_file()


def test_site_review_builder_preserves_audit_vs_polish_fallbacks(tmp_path):
    build_site = _load_build_site()
    manifest = {
        "pages": [
            {
                "slug": "home",
                "title": "Home",
                "group": "Core",
                "status": "inspected",
                "last_inspected": "2026-01-15",
            }
        ]
    }

    audit_reports = build_site.build_all(manifest, tmp_path)
    polish_reports = build_site.build_polish_all(manifest, tmp_path)

    assert len(audit_reports) == 1
    assert audit_reports[0].status == "inspected"
    assert audit_reports[0].last_inspected == "2026-01-15"
    assert audit_reports[0].checklist.total > 0
    assert (tmp_path / "index.html").is_file()

    assert len(polish_reports) == 1
    assert polish_reports[0].status == "pending"
    assert polish_reports[0].last_inspected is None
    assert polish_reports[0].checklist.total == 0
    assert (tmp_path / "polish" / "index.html").is_file()
