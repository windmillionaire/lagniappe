"""Agent-mode handlers for data lifecycle and delegated handoff subcommands.

Covers ``backup`` (``list``, ``create``, ``prepare``, ``delete``), ``archive``
(build & ``validate``), ``restore`` (``--dry-run`` & live confirmed merge), and
``handoff`` (confirmed IAM/deployer transfer).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from config import SettingsDraft
from installer.agent_mode import (
    EXIT_ERROR,
    EXIT_OK,
    AgentNeedsInputError,
    MissingField,
    agent_stream_guard,
    as_bool,
    load_agent_answers,
)

EMPTY_ALLOWED_KEYS: frozenset[str] = frozenset()

BACKUP_DELETE_ALLOWED_KEYS = frozenset(
    {
        "confirm_delete",
        "confirm_backup_id",
    }
)

RESTORE_ALLOWED_KEYS = frozenset(
    {
        "confirm_restore",
        "confirm_backup_id",
    }
)

HANDOFF_ALLOWED_KEYS = frozenset(
    {
        "confirm_handoff",
        "confirm_owner_email",
    }
)


def _resolve_draft(draft: SettingsDraft | None) -> SettingsDraft:
    if draft is not None:
        return draft
    from config import SETTINGS

    return SETTINGS


def _manifest_summary(manifest: Any) -> dict[str, object]:
    if isinstance(manifest, Mapping):
        return {str(k): v for k, v in manifest.items()}
    return {
        "backup_id": str(getattr(manifest, "backup_id", "")),
        "export_completed_at": str(getattr(manifest, "export_completed_at", "")),
        "source_database_id": str(getattr(manifest, "source_database_id", "")),
        "consistency": str(getattr(manifest, "consistency", "")),
        "application_version": str(getattr(manifest, "application_version", "")),
    }


def run_agent_backup(
    *,
    action: str,
    backup_id: str | None = None,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    validate_fn: Callable[[], object] | None = None,
    prepare_fn: Callable[[], object] | None = None,
    list_backups_fn: Callable[..., list[Any]] | None = None,
    create_backup_fn: Callable[[], Any] | None = None,
    prepare_backup_fn: Callable[[str], Any] | None = None,
    delete_backup_fn: Callable[..., bool] | None = None,
) -> tuple[int, dict[str, object]]:
    """Run ``backup list|create|prepare|delete`` in agent mode."""
    if action == "list":
        load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
        with agent_stream_guard(json_output):
            if validate_fn is not None:
                validate_fn()
            else:
                from installer.verify import validate_installation

                validate_installation()
            if list_backups_fn is not None:
                manifests = list_backups_fn(announce=False)
            else:
                from installer.data_lifecycle import backup as lifecycle_backup

                manifests = lifecycle_backup.list_backups(announce=False)
        items = [_manifest_summary(m) for m in manifests]
        return EXIT_OK, {
            "status": "ok",
            "command": "backup list",
            "backups": items,
            "count": len(items),
            "message": f"Found {len(items)} completed manual backup(s).",
        }

    if action == "create":
        load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
        with agent_stream_guard(json_output):
            if prepare_fn is not None:
                prepare_fn()
            else:
                from installer.verify import prepare_existing_installation

                prepare_existing_installation()
            if create_backup_fn is not None:
                manifest = create_backup_fn()
            else:
                from installer.data_lifecycle import backup as lifecycle_backup

                manifest = lifecycle_backup.create_backup()
        summary = _manifest_summary(manifest)
        return EXIT_OK, {
            "status": "ok",
            "command": "backup create",
            "backup": summary,
            "message": f"Manual backup {summary.get('backup_id') or ''} created.",
        }

    if action == "prepare":
        load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
        target_id = str(backup_id or "").strip()
        with agent_stream_guard(json_output):
            if prepare_fn is not None:
                prepare_fn()
            else:
                from installer.verify import prepare_existing_installation

                prepare_existing_installation()
            if prepare_backup_fn is not None:
                manifest = prepare_backup_fn(target_id)
            else:
                from installer.data_lifecycle import backup as lifecycle_backup

                manifest = lifecycle_backup.prepare_automatic_backup(target_id)
        summary = _manifest_summary(manifest)
        return EXIT_OK, {
            "status": "ok",
            "command": "backup prepare",
            "backup": summary,
            "message": f"Automatic backup {target_id} prepared as manual backup {summary.get('backup_id') or ''}.",
        }

    if action == "delete":
        answers = load_agent_answers(
            answers_path, allowed_keys=BACKUP_DELETE_ALLOWED_KEYS
        )
        target_id = str(backup_id or "").strip()
        with agent_stream_guard(json_output):
            if prepare_fn is not None:
                prepare_fn()
            else:
                from installer.verify import prepare_existing_installation

                prepare_existing_installation()

        confirm_word = str(answers.get("confirm_delete") or "").strip()
        confirm_id = str(answers.get("confirm_backup_id") or "").strip()
        if confirm_word != "DELETE" or confirm_id != target_id:
            raise AgentNeedsInputError(
                f"Confirm permanent deletion of backup '{target_id}' in your answers file before proceeding.",
                [
                    MissingField(
                        key="confirm_delete",
                        label="Type DELETE to confirm permanent deletion",
                        help_text="Must be the exact string 'DELETE'.",
                    ),
                    MissingField(
                        key="confirm_backup_id",
                        label="Confirm exact backup ID to delete",
                        default=target_id,
                        help_text=f"Must exactly match '{target_id}'.",
                    ),
                ],
                context={"backup_id": target_id},
            )

        with agent_stream_guard(json_output):
            if delete_backup_fn is not None:
                delete_backup_fn(target_id, confirm=lambda _prompt: "DELETE")
            else:
                from installer.data_lifecycle import backup as lifecycle_backup

                lifecycle_backup.delete_backup(
                    target_id, confirm=lambda _prompt: "DELETE"
                )
        return EXIT_OK, {
            "status": "ok",
            "command": "backup delete",
            "backup_id": target_id,
            "deleted": True,
            "message": f"Backup {target_id} permanently deleted.",
        }

    return EXIT_ERROR, {
        "status": "error",
        "command": f"backup {action}",
        "code": "unsupported_action",
        "message": f"Unsupported backup action: {action}",
    }


def run_agent_archive(
    *,
    archive_target: str | None = None,
    validation_path: str | None = None,
    output: str | None = None,
    zip_output: bool = False,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    prepare_fn: Callable[[], object] | None = None,
    validate_archive_fn: Callable[[str], Mapping[str, object]] | None = None,
    build_archive_fn: Callable[..., Path] | None = None,
) -> tuple[int, dict[str, object]]:
    """Run ``archive`` build or ``archive validate`` in agent mode."""
    load_agent_answers(answers_path, allowed_keys=EMPTY_ALLOWED_KEYS)
    if archive_target == "validate":
        target_path = str(validation_path or "")
        with agent_stream_guard(json_output):
            if validate_archive_fn is not None:
                result = dict(validate_archive_fn(target_path))
            else:
                from installer.data_lifecycle.validation import validate_archive

                result = dict(validate_archive(target_path))
        return EXIT_OK, {
            "status": "ok",
            "command": "archive validate",
            "valid": True,
            **result,
            "message": (
                f"Archive {result.get('archive_id', '')} is valid "
                f"({result.get('entities', 0)} entities, {result.get('files', 0)} files)."
            ),
        }

    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()
        if build_archive_fn is not None:
            published = build_archive_fn(
                archive_target, output=output, zip_output=zip_output
            )
        else:
            from installer.data_lifecycle.archive import build_archive

            published = build_archive(
                archive_target, output=output, zip_output=zip_output
            )
    return EXIT_OK, {
        "status": "ok",
        "command": "archive",
        "backup_id": archive_target,
        "output_path": str(published),
        "zip_output": bool(zip_output),
        "next_steps": [
            "This archive contains private owner-visible content and is not encrypted. Protect it as sensitive data."
        ],
        "message": f"Portable archive published at {published}.",
    }


def _sanitized_restore_plan(plan: Mapping[str, Any]) -> dict[str, object]:
    keep = (
        "restore_id",
        "backup_id",
        "project_id",
        "application_version",
        "safety_database",
        "maintenance_version",
        "merge",
    )
    summary: dict[str, object] = {}
    for key in keep:
        if key in plan:
            summary[key] = plan[key]
    return summary


def run_agent_restore(
    *,
    backup_id: str,
    dry_run: bool = False,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    validate_fn: Callable[[], object] | None = None,
    prepare_fn: Callable[[], object] | None = None,
    restore_plan_fn: Callable[[str], Mapping[str, Any]] | None = None,
    restore_backup_fn: Callable[..., Mapping[str, Any]] | None = None,
) -> tuple[int, dict[str, object]]:
    """Run ``restore --dry-run`` or confirmed live in-place ``restore``."""
    allowed = EMPTY_ALLOWED_KEYS if dry_run else RESTORE_ALLOWED_KEYS
    answers = load_agent_answers(answers_path, allowed_keys=allowed)
    target_id = str(backup_id).strip()

    if dry_run:
        with agent_stream_guard(json_output):
            if validate_fn is not None:
                validate_fn()
            else:
                from installer.verify import validate_installation

                validate_installation()
            if restore_plan_fn is not None:
                plan = restore_plan_fn(target_id)
            else:
                from installer.data_lifecycle.restore import restore_plan

                plan = restore_plan(target_id)
        return EXIT_OK, {
            "status": "ok",
            "command": "restore",
            "dry_run": True,
            "plan": _sanitized_restore_plan(plan),
            "message": f"Restore dry run complete for backup {target_id}; no resources were changed.",
        }

    with agent_stream_guard(json_output):
        if prepare_fn is not None:
            prepare_fn()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()
        if restore_plan_fn is not None:
            plan = restore_plan_fn(target_id)
        else:
            from installer.data_lifecycle.restore import restore_plan

            plan = restore_plan(target_id)

    plan_summary = _sanitized_restore_plan(plan)
    confirm_word = str(answers.get("confirm_restore") or "").strip()
    confirm_id = str(answers.get("confirm_backup_id") or "").strip()
    if confirm_word != "RESTORE" or confirm_id != target_id:
        raise AgentNeedsInputError(
            f"Review the restore preflight plan for '{target_id}' and confirm before placing the app in maintenance and modifying live data.",
            [
                MissingField(
                    key="confirm_restore",
                    label="Type RESTORE to confirm in-place live restore",
                    help_text="Must be the exact string 'RESTORE'.",
                ),
                MissingField(
                    key="confirm_backup_id",
                    label="Confirm exact backup ID to restore",
                    default=target_id,
                    help_text=f"Must exactly match '{target_id}'.",
                ),
            ],
            context={"plan": plan_summary},
        )

    with agent_stream_guard(json_output):
        if restore_backup_fn is not None:
            completed_plan = restore_backup_fn(
                target_id,
                dry_run=False,
                confirmation=lambda _prompt: "RESTORE",
            )
        else:
            from installer.data_lifecycle.restore import restore_backup

            completed_plan = restore_backup(
                target_id,
                dry_run=False,
                confirmation=lambda _prompt: "RESTORE",
            )

    completed_summary = _sanitized_restore_plan(completed_plan)
    return EXIT_OK, {
        "status": "ok",
        "command": "restore",
        "dry_run": False,
        "plan": completed_summary,
        "next_steps": [
            "Cache data was cleared. Sign in as the Owner, open Admin → Site Settings → Maintenance, and select Refresh Cache."
        ],
        "message": f"Restore {completed_summary.get('restore_id', target_id)} merged into (default).",
    }


def run_agent_handoff(
    *,
    answers_path: str | Path | None = None,
    json_output: bool = False,
    draft: SettingsDraft | None = None,
    handoff_fn: Callable[..., int] | None = None,
) -> tuple[int, dict[str, object]]:
    """Transfer delegated installer access to the permanent Owner with explicit confirmation."""
    answers = load_agent_answers(answers_path, allowed_keys=HANDOFF_ALLOWED_KEYS)
    active_draft = _resolve_draft(draft)
    settings = active_draft.APP
    project_id = str(
        settings.get("GOOGLE_CLOUD_PROJECT")
        or active_draft.GCLOUD_CONFIG.get("PROJECT")
        or ""
    ).strip()
    installer_email = str(settings.get("INSTALLER_EMAIL") or "").strip().casefold()
    owner_email = str(settings.get("ADMIN_EMAIL") or "").strip().casefold()

    if not all((project_id, installer_email, owner_email)):
        return EXIT_ERROR, {
            "status": "error",
            "command": "handoff",
            "code": "handoff_invalid_state",
            "message": "Handoff requires project, installer, and permanent Owner identities.",
        }
    if installer_email == owner_email:
        return EXIT_ERROR, {
            "status": "error",
            "command": "handoff",
            "code": "handoff_not_delegated",
            "message": "Installer and permanent Owner are identical; handoff applies only to delegated installations.",
        }

    confirmed = as_bool(answers.get("confirm_handoff"), False)
    confirm_owner = str(answers.get("confirm_owner_email") or "").strip().casefold()
    if not confirmed or confirm_owner != owner_email:
        raise AgentNeedsInputError(
            f"Confirm transferring installation deployer & IAM access from {installer_email} to permanent Owner {owner_email}.",
            [
                MissingField(
                    key="confirm_handoff",
                    label="Confirm delegated installation handoff",
                    field_type="boolean",
                    default=True,
                    help_text=(
                        "Grants managed-resource access to the Owner, deploys the Owner as deployer, "
                        "and removes the installer's installation and project roles."
                    ),
                ),
                MissingField(
                    key="confirm_owner_email",
                    label="Confirm exact permanent Owner email",
                    default=owner_email,
                    help_text=f"Must match '{owner_email}'.",
                ),
            ],
            context={
                "project_id": project_id,
                "installer_email": installer_email,
                "owner_email": owner_email,
            },
        )

    with agent_stream_guard(json_output):
        if handoff_fn is not None:
            code = int(handoff_fn(confirm=lambda _prompt: "y"))
        else:
            from installer.handoff import handoff

            code = int(handoff(confirm=lambda _prompt: "y"))

    next_steps: list[str] = []
    auth_email = settings.get("AUTH_EMAIL_CONFIG")
    if isinstance(auth_email, Mapping) and installer_email in {
        str(auth_email.get(field) or "").strip().casefold()
        for field in ("senderEmail", "username")
    }:
        next_steps.append(
            f"Run ./setup.sh --agent email --answers <file> --json to replace authentication email for {installer_email} before deleting that mailbox."
        )
    next_steps.append(
        f"Delete the installer's Workspace account ({installer_email}) if no longer needed."
    )

    return (
        EXIT_OK if code == 0 else EXIT_ERROR,
        {
            "status": "ok" if code == 0 else "error",
            "command": "handoff",
            "project_id": project_id,
            "installer_email": installer_email,
            "owner_email": owner_email,
            "next_steps": next_steps,
            "message": (
                f"Delegated installation handoff to {owner_email} complete."
                if code == 0
                else "Delegated installation handoff did not complete."
            ),
        },
    )
