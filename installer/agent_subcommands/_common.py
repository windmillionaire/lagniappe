"""Shared helpers for non-interactive agent subcommand handlers."""

from __future__ import annotations

from collections.abc import Callable

from config import SettingsDraft
from installer.agent_mode import _effective_app_url, agent_stream_guard

EMPTY_ALLOWED_KEYS: frozenset[str] = frozenset()


def _resolve_draft(draft: SettingsDraft | None) -> SettingsDraft:
    if draft is not None:
        return draft
    from config import SETTINGS

    return SETTINGS


def _save_app_settings(draft: SettingsDraft) -> None:
    from config import File

    draft.save(File.APP_SETTINGS_YAML)


def _default_deploy() -> None:
    from installer.deploy import deploy_to_app_engine

    deploy_to_app_engine(print_final_summary=False)


def _call_prepare(prepare_fn: Callable[[], object] | None) -> None:
    if prepare_fn is not None:
        prepare_fn()
    else:
        from installer.verify import prepare_existing_installation

        prepare_existing_installation()


def _run_prepare(
    prepare_fn: Callable[[], object] | None,
    json_output: bool,
) -> None:
    with agent_stream_guard(json_output):
        _call_prepare(prepare_fn)


__all__ = [
    "EMPTY_ALLOWED_KEYS",
    "_call_prepare",
    "_default_deploy",
    "_effective_app_url",
    "_resolve_draft",
    "_run_prepare",
    "_save_app_settings",
]
