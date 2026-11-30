"""Central dispatcher for ``./setup.sh --agent <subcommand>``."""

from __future__ import annotations

from typing import Any

from installer.agent_mode import (
    EXIT_ERROR,
    EXIT_NEEDS_INPUT,
    AgentAnswersError,
    AgentNeedsActionError,
    AgentNeedsInputError,
    emit_agent_result,
)
from installer.errors import SetupError

from .lifecycle import (
    run_agent_archive,
    run_agent_backup,
    run_agent_handoff,
    run_agent_restore,
)
from .platform import (
    run_agent_ai,
    run_agent_auth,
    run_agent_development,
    run_agent_doctor,
    run_agent_jobs,
    run_agent_mcp,
    run_agent_monitoring,
    run_agent_repair,
    run_agent_secrets_migrate,
    run_agent_update,
    run_agent_upgrade,
)
from .providers import (
    run_agent_ai_email,
    run_agent_email,
    run_agent_oauth,
    run_agent_security,
    run_agent_url,
)


def _command_label(args: Any) -> str:
    command = str(getattr(args, "command", "") or "")
    if command == "secrets":
        action = str(getattr(args, "secrets_action", "") or "")
        return f"secrets {action}".strip()
    if command == "backup":
        action = str(getattr(args, "backup_action", "") or "")
        return f"backup {action}".strip()
    if command == "archive" and getattr(args, "archive_target", None) == "validate":
        return "archive validate"
    return command


def dispatch_agent_command(args: Any) -> int:
    """Execute any setup subcommand in non-interactive ``--agent`` mode."""
    command = str(getattr(args, "command", "") or "")
    label = _command_label(args)
    answers_path = getattr(args, "answers", None)
    json_output = bool(getattr(args, "json_output", False))

    try:
        if command == "doctor":
            code, payload = run_agent_doctor(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "repair":
            code, payload = run_agent_repair(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "auth":
            code, payload = run_agent_auth(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "url":
            code, payload = run_agent_url(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "email":
            code, payload = run_agent_email(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "ai-email":
            code, payload = run_agent_ai_email(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "oauth":
            code, payload = run_agent_oauth(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "security":
            code, payload = run_agent_security(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "ai":
            code, payload = run_agent_ai(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "mcp":
            code, payload = run_agent_mcp(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "secrets":
            code, payload = run_agent_secrets_migrate(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "jobs":
            code, payload = run_agent_jobs(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "monitoring":
            code, payload = run_agent_monitoring(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "development":
            code, payload = run_agent_development(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "update":
            code, payload = run_agent_update(
                answers_path=answers_path, json_output=json_output
            )
        elif command == "upgrade":
            code, payload = run_agent_upgrade(
                branch=getattr(args, "branch", None),
                answers_path=answers_path,
                json_output=json_output,
            )
        elif command == "backup":
            code, payload = run_agent_backup(
                action=str(getattr(args, "backup_action", "") or ""),
                backup_id=getattr(args, "backup_id", None),
                answers_path=answers_path,
                json_output=json_output,
            )
        elif command == "archive":
            code, payload = run_agent_archive(
                archive_target=getattr(args, "archive_target", None),
                validation_path=getattr(args, "validation_path", None),
                output=getattr(args, "output", None),
                zip_output=bool(getattr(args, "zip_output", False)),
                answers_path=answers_path,
                json_output=json_output,
            )
        elif command == "restore":
            code, payload = run_agent_restore(
                backup_id=str(getattr(args, "backup_id", "") or ""),
                dry_run=bool(getattr(args, "dry_run", False)),
                answers_path=answers_path,
                json_output=json_output,
            )
        elif command == "handoff":
            code, payload = run_agent_handoff(
                answers_path=answers_path, json_output=json_output
            )
        else:
            emit_agent_result(
                {
                    "status": "error",
                    "command": label,
                    "code": "unsupported_command",
                    "message": f"Unsupported agent subcommand: {label}",
                },
                json_output=json_output,
            )
            return EXIT_ERROR
    except AgentAnswersError as error:
        emit_agent_result(
            {
                "status": "error",
                "command": label,
                "code": "invalid_answers",
                "message": str(error),
            },
            json_output=json_output,
        )
        return error.exit_code
    except AgentNeedsInputError as error:
        payload_in: dict[str, object] = {
            "status": "needs_input",
            "command": label,
            "missing_fields": [item.to_dict() for item in error.missing_fields],
            "message": str(error),
        }
        if error.context:
            payload_in["context"] = error.context
        emit_agent_result(payload_in, json_output=json_output)
        return EXIT_NEEDS_INPUT
    except AgentNeedsActionError as error:
        payload_act: dict[str, object] = {
            "status": "needs_action",
            "command": label,
            "action": error.action,
            "instructions": list(error.instructions),
            "links": [dict(link) for link in error.links],
            "message": str(error),
        }
        if error.details:
            payload_act["details"] = error.details
        if error.resume_command:
            payload_act["resume_command"] = error.resume_command
        if error.resume_answers_hint:
            payload_act["resume_answers_hint"] = error.resume_answers_hint
        emit_agent_result(payload_act, json_output=json_output)
        return EXIT_NEEDS_INPUT
    except SetupError as error:
        payload_err: dict[str, object] = {
            "status": "error",
            "command": label,
            "code": error.category,
            "message": str(error),
        }
        if error.repair_action:
            payload_err["repair_action"] = error.repair_action
        emit_agent_result(payload_err, json_output=json_output)
        return error.exit_code

    if payload.get("_already_emitted"):
        return code
    emit_agent_result(payload, json_output=json_output)
    return code


__all__ = [
    "dispatch_agent_command",
    "run_agent_ai",
    "run_agent_ai_email",
    "run_agent_archive",
    "run_agent_auth",
    "run_agent_backup",
    "run_agent_development",
    "run_agent_doctor",
    "run_agent_email",
    "run_agent_handoff",
    "run_agent_jobs",
    "run_agent_mcp",
    "run_agent_monitoring",
    "run_agent_oauth",
    "run_agent_repair",
    "run_agent_restore",
    "run_agent_secrets_migrate",
    "run_agent_security",
    "run_agent_update",
    "run_agent_upgrade",
    "run_agent_url",
]
