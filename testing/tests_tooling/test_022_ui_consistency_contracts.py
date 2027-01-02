"""Tooling checks for Lagniappe UI consistency contracts and the lagniappe-ui skill."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from testing.utility import ui_contracts

pytestmark = pytest.mark.tooling

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = REPO_ROOT / ".agents" / "skills" / "lagniappe-ui"
HOOK_SCRIPT = REPO_ROOT / ".agents" / "hooks" / "check_ui_contracts.py"
HOOKS_JSON = REPO_ROOT / ".agents" / "hooks.json"


def test_ui_contracts_catch_raw_details_and_accept_disclosure() -> None:
    bad_html = """
    <details class="rounded-md border p-3">
      <summary class="cursor-pointer font-semibold">Advanced</summary>
      <div>Body</div>
    </details>
    """
    good_html = """
    <details class="group rounded-md border p-3">
      <summary class="{{ styles.disclosure.summary }} font-semibold">
        <span>Advanced</span>
        {{ render_icon("down", styles.disclosure.chevron) }}
      </summary>
      <div>Body</div>
    </details>
    """
    assert [f["kind"] for f in ui_contracts.scan_text("lagniappe/web/templates/x.html", bad_html)] == [
        "raw-details-element"
    ]
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_html) == []

    bad_ts = 'const d = document.createElement("details");'
    good_ts = 'const { details } = primitives.disclosure({ title: "More" });'
    assert [f["kind"] for f in ui_contracts.scan_text("src/script/widgets/x.ts", bad_ts)] == [
        "raw-details-element"
    ]
    assert ui_contracts.scan_text("src/script/widgets/x.ts", good_ts) == []


def test_ui_contracts_catch_raw_select_and_accept_lp_select() -> None:
    bad_html = """
    <select name="mode" class="h-8 rounded-md border">
      <option value="a">A</option>
    </select>
    """
    good_html = """
    <div class="{{ styles.select.wrapper }}" lp-select>
      <select name="mode" class="{{ styles.select.default }}">
        <option value="a">A</option>
      </select>
      {{ render_icon("dropdown", styles.select.icon) }}
    </div>
    """
    assert [f["kind"] for f in ui_contracts.scan_text("lagniappe/web/templates/x.html", bad_html)] == [
        "raw-select-element"
    ]
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_html) == []

    bad_ts = 'const s = document.createElement("select");'
    good_ts = 'const el = primitives.select({ name: "mode", options: [] });'
    assert [f["kind"] for f in ui_contracts.scan_text("src/script/widgets/x.ts", bad_ts)] == [
        "raw-select-element"
    ]
    assert ui_contracts.scan_text("src/script/widgets/x.ts", good_ts) == []


def test_ui_contracts_catch_rounded_full_pills_and_allow_circles() -> None:
    bad_html = '<span class="inline-flex rounded-full bg-kind-bg px-2 py-0.5 text-xs font-semibold">Beta</span>'
    good_dot = '<span class="size-2 shrink-0 rounded-full bg-note-default"></span>'
    good_avatar = '<div class="size-8 rounded-full bg-surface text-base-dark"></div>'
    good_bar = '<div class="h-full rounded-full bg-page-default/80"></div>'
    good_badge = '<span class="{{ styles.badge.compact }}"><span>Beta</span></span>'

    assert [f["kind"] for f in ui_contracts.scan_text("lagniappe/web/templates/x.html", bad_html)] == [
        "rounded-full-pill"
    ]
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_dot) == []
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_avatar) == []
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_bar) == []
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_badge) == []

    bad_ts = 'badge.className = "rounded-full bg-user-solid px-2 py-0.5 text-xs text-white";'
    good_ts_dot = 'dot.className = "inline-block size-2 shrink-0 rounded-full";'
    assert [f["kind"] for f in ui_contracts.scan_text("src/script/widgets/x.ts", bad_ts)] == [
        "rounded-full-pill"
    ]
    assert ui_contracts.scan_text("src/script/widgets/x.ts", good_ts_dot) == []


def test_ui_contracts_catch_raw_palette_colors_icons_and_dialogs() -> None:
    bad_html = """
    <dialog class="p-4 bg-slate-900 text-gray-100">
      <span class="material-symbols-rounded">close</span>
    </dialog>
    """
    kinds = {
        item["kind"]
        for item in ui_contracts.scan_text("lagniappe/web/templates/x.html", bad_html)
    }
    assert kinds == {"raw-dialog-element", "raw-palette-color", "raw-material-icon"}


def test_repository_ui_consistency_contracts_are_clean() -> None:
    findings = ui_contracts.scan_repository(REPO_ROOT)
    formatted = "\n".join(
        f"  [{item['severity'].upper()}] {item['location']} ({item['kind']}): {item['message']}"
        for item in findings
    )
    assert findings == [], f"Unexpected UI consistency findings:\n{formatted}"


def test_lagniappe_ui_skill_and_hook_files_are_valid_and_portable() -> None:
    skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    catalog_md = (SKILL_DIR / "references" / "ui-catalog.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---\n")
    assert "\nname: lagniappe-ui\n" in skill_md
    assert "\ndescription:" in skill_md
    assert "ui-catalog.md" in skill_md
    assert len(catalog_md.strip()) > 200
    assert HOOK_SCRIPT.is_file()
    assert HOOKS_JSON.is_file()

    home_dir = str(Path.home())
    machine_path_re = re.compile(r"(?:^|[\s\"'`(])(?:/home/[^/\s]+/|/Users/[^/\s]+/|C:\\Users\\)")
    for path in (
        SKILL_DIR / "SKILL.md",
        SKILL_DIR / "references" / "ui-catalog.md",
        HOOK_SCRIPT,
        HOOKS_JSON,
    ):
        text = path.read_text(encoding="utf-8")
        assert home_dir not in text, f"Local home directory leaked into {path}"
        assert not machine_path_re.search(text), f"Machine-specific path leaked into {path}"


def test_post_tool_use_hook_reports_ui_violations_and_stays_silent_when_clean(
    tmp_path: Path,
) -> None:
    def _run_hook(
        payload: dict[str, object], *, env_extra: dict[str, str] | None = None
    ) -> dict[str, object]:
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        result = subprocess.run(
            [sys.executable, str(HOOK_SCRIPT)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
            env=env,
        )
        assert result.stderr == ""
        return json.loads(result.stdout)

    # Clean real template -> empty JSON object (no noise)
    clean_out = _run_hook(
        {
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": str(REPO_ROOT / "lagniappe/web/templates/badge.html")},
            }
        }
    )
    assert clean_out == {}

    # Unrelated file outside templates/scripts -> empty JSON object
    unrelated_file = tmp_path / "notes.md"
    unrelated_file.write_text("<details><summary>ok</summary></details>", encoding="utf-8")
    unrelated_out = _run_hook(
        {
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(unrelated_file)},
            }
        }
    )
    assert unrelated_out == {}

    # Synthetic template under isolated tmp_path repo root -> overwriteResult with findings
    bad_template = tmp_path / "lagniappe/web/templates/sample.html"
    bad_template.parent.mkdir(parents=True)
    bad_template.write_text(
        '<details><summary>Raw</summary></details>\n'
        '<span class="rounded-full px-2 py-0.5 text-xs">Pill</span>\n',
        encoding="utf-8",
    )
    bad_out = _run_hook(
        {
            "toolCall": {
                "name": "write_file",
                "args": {"Path": str(bad_template)},
            }
        },
        env_extra={"LAGNIAPPE_UI_HOOK_REPO_ROOT": str(tmp_path)},
    )

    assert set(bad_out.keys()) == {"overwriteResult"}
    assert "raw-details-element" in str(bad_out["overwriteResult"])
    assert "rounded-full-pill" in str(bad_out["overwriteResult"])


def test_ui_contracts_catch_unknown_semantic_color_utilities_and_unmapped_data_kinds() -> None:
    bad_html = """
    <div data-kind="analytics" class="text-kind-default">View</div>
    <div data-kind="bogus">Unknown</div>
    <span class="text-success-default bg-page-medium">Metric</span>
    """
    findings = ui_contracts.scan_text("lagniappe/web/templates/x.html", bad_html)
    assert sorted(item["kind"] for item in findings) == [
        "unknown-semantic-color-utility",
        "unknown-semantic-color-utility",
        "unmapped-data-kind",
        "unmapped-data-kind",
    ]

    good_html = """
    <div data-kind="analytics" class="flex flex-col">
      <span data-kind="public" class="text-kind-default">Public</span>
      <span data-kind="task_history" class="text-kind-default">History</span>
      <span class="text-success text-base bg-page-bg">OK</span>
    </div>
    """
    assert ui_contracts.scan_text("lagniappe/web/templates/x.html", good_html) == []

    bad_ts = """
    el.className = "text-xs font-semibold text-success-dark";
    el.dataset.kind = "bogus";
    """
    assert sorted(
        item["kind"] for item in ui_contracts.scan_text("src/script/widgets/x.ts", bad_ts)
    ) == ["unknown-semantic-color-utility", "unmapped-data-kind"]

    good_ts = """
    el.className = "text-xs font-semibold text-success";
    el.dataset.kind = "public";
    """
    assert ui_contracts.scan_text("src/script/widgets/x.ts", good_ts) == []


def test_css_cascade_layers_and_kind_token_defaults_are_wired() -> None:
    main_css = (REPO_ROOT / "src/style/main.css").read_text(encoding="utf-8")
    kinds_css = (REPO_ROOT / "src/style/kinds.css").read_text(encoding="utf-8")
    tables_css = (REPO_ROOT / "src/style/tables.css").read_text(encoding="utf-8")
    state_css = (REPO_ROOT / "src/style/state.css").read_text(encoding="utf-8")

    assert main_css.startswith("@layer theme, base, components, utilities, overrides;")
    for line in main_css.splitlines():
        if line.startswith('@import "./'):
            assert " layer(" in line, f"Unlayered stylesheet import in main.css: {line}"
    assert '@import "./base.css" layer(base);' in main_css
    assert '@import "./media.css" layer(base);' in main_css
    assert '@import "./kinds.css" layer(components);' in main_css
    assert '@import "./navigation.css" layer(overrides);' in main_css
    assert '@import "./state.css" layer(overrides);' in main_css
    assert 'data-full-width="true"' in state_css
    assert ":root {" in kinds_css and "--kind-solid:" in kinds_css
    assert '[data-kind="public"]' in kinds_css
    assert '[data-kind="task_history"]' in kinds_css
    assert '[data-kind="task_history"]' not in tables_css

