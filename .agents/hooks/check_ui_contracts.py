#!/usr/bin/env python3
"""Antigravity PostToolUse hook guarding Lagniappe UI consistency contracts.

Reads the PostToolUse JSON payload from stdin. When a file edit/write modifies
a Jinja template under lagniappe/web/templates/ or a TypeScript module under
src/script/ (excluding generated/), runs testing/utility/ui_contracts.py on
that single file. Emits {} when clean or unrelated, and overwriteResult with
actionable remediation guidance when a UI contract violation is found.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(DEFAULT_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_REPO_ROOT))


def _repo_root() -> Path:
    override = os.environ.get("LAGNIAPPE_UI_HOOK_REPO_ROOT")
    return Path(override).resolve() if override else DEFAULT_REPO_ROOT.resolve()


def _extract_path(payload: dict[str, object], repo_root: Path) -> Path | None:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return None
    args = tool_call.get("args")
    if not isinstance(args, dict):
        return None
    for key in ("Path", "TargetFile", "path"):
        raw = args.get(key)
        if isinstance(raw, str) and raw.strip():
            candidate = Path(raw)
            if not candidate.is_absolute():
                cwd = payload.get("cwd")
                base = Path(cwd) if isinstance(cwd, str) and cwd else repo_root
                candidate = base / candidate
            return candidate.resolve()
    return None


def main() -> int:
    repo_root = _repo_root()
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        print("{}")
        return 0

    if not isinstance(payload, dict) or payload.get("error"):
        print("{}")
        return 0

    target = _extract_path(payload, repo_root)
    if target is None or not target.is_file():
        print("{}")
        return 0

    try:
        relative = target.relative_to(repo_root).as_posix()
    except ValueError:
        print("{}")
        return 0

    from testing.utility import ui_contracts

    if not ui_contracts.is_ui_source_path(relative):
        print("{}")
        return 0

    findings = ui_contracts.scan_paths(repo_root, [target])
    if not findings:
        print("{}")
        return 0

    lines = [
        f"Edit applied to {relative}, but Lagniappe UI consistency contracts flagged {len(findings)} issue(s):",
        *(
            f"- [{item['severity'].upper()}] {item['location']} ({item['kind']}): {item['message']}"
            for item in findings
        ),
        "Fix these using Lagniappe's macros/primitives/semantic styles (see the lagniappe-ui skill) before finishing.",
    ]
    print(json.dumps({"overwriteResult": "\n".join(lines)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
