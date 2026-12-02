"""Lagniappe setup command-line boundary."""

from runner.presentation import output as print
from runner import presentation as ui

import argparse
import json
import sys


class _SetupArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.color = False


def _agent_flags_parent() -> _SetupArgumentParser:
    """Shared agent flags accepted after any subcommand without clobbering top-level flags."""
    parent = _SetupArgumentParser(add_help=False)
    parent.add_argument(
        "--agent",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Run non-interactively for AI assistants using structured output and the localhost browser vault",
    )
    parent.add_argument(
        "--answers",
        metavar="FILE",
        default=argparse.SUPPRESS,
        help="Path to non-secret JSON/YAML answers file for --agent mode",
    )
    parent.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        default=argparse.SUPPRESS,
        help="Emit structured JSON output for --agent mode",
    )
    return parent


def _parser() -> argparse.ArgumentParser:
    agent_flags = _agent_flags_parent()
    parser = _SetupArgumentParser(description="Lagniappe setup")
    parser.add_argument("--experiments", action="store_true", help="Create a dedicated experiments installation with an Administrator agent")
    parser.add_argument(
        "--agent",
        action="store_true",
        default=False,
        help="Run non-interactively for AI assistants using Secret Manager and the localhost browser vault",
    )
    parser.add_argument(
        "--answers",
        metavar="FILE",
        default=None,
        help="Path to non-secret JSON/YAML answers file for --agent mode",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        default=False,
        help="Emit structured JSON output for --agent mode",
    )
    commands = parser.add_subparsers(
        dest="command",
        metavar="COMMAND",
        help="Setup operation; omit for a full installation",
    )
    commands.add_parser(
        "doctor",
        parents=[agent_flags],
        help="Inspect an existing installation without repairing it",
    )
    commands.add_parser(
        "repair",
        parents=[agent_flags],
        help="Reconcile and validate an existing installation",
    )
    commands.add_parser(
        "auth",
        parents=[agent_flags],
        help="Refresh Google Cloud CLI and Application Default Credentials",
    )
    commands.add_parser(
        "url",
        parents=[agent_flags],
        help="Configure a custom domain",
    )
    commands.add_parser(
        "email",
        parents=[agent_flags],
        help="Replace authentication-email delivery",
    )
    commands.add_parser(
        "oauth",
        parents=[agent_flags],
        help="Replace and verify Google Sign-In OAuth settings",
    )
    commands.add_parser("ai", parents=[agent_flags], help="Configure and deploy AI access policy")
    commands.add_parser(
        "mcp",
        parents=[agent_flags],
        help="Build or reconcile the selected MCP service and app configuration",
    )
    commands.add_parser(
        "ai-email",
        parents=[agent_flags],
        help="Configure, deploy, and activate Resend AI email submissions",
    )
    commands.add_parser(
        "security",
        parents=[agent_flags],
        help="Configure Redis transport security",
    )
    secrets_cmd = commands.add_parser(
        "secrets",
        parents=[agent_flags],
        help="Migrate runtime secrets to GCP Secret Manager",
    )
    secrets_actions = secrets_cmd.add_subparsers(dest="secrets_action", required=True)
    secrets_actions.add_parser(
        "migrate",
        parents=[agent_flags],
        help="Move local_yaml runtime secrets into GCP Secret Manager and strip them from disk",
    )
    commands.add_parser(
        "jobs",
        parents=[agent_flags],
        help="Configure deferred-job recovery after deploying the app",
    )
    commands.add_parser(
        "monitoring",
        parents=[agent_flags],
        help="Reconcile App Engine memory monitoring after deployment",
    )
    commands.add_parser(
        "update",
        parents=[agent_flags],
        help="Update with new settings",
    )
    upgrade = commands.add_parser(
        "upgrade",
        parents=[agent_flags],
        help="Replace source from a remote branch, update settings, and deploy",
    )
    upgrade.add_argument(
        "--branch",
        help="Reset to origin/BRANCH instead of origin/main",
    )
    commands.add_parser(
        "development",
        parents=[agent_flags],
        help="Add development tooling to an existing installation",
    )
    commands.add_parser(
        "handoff",
        parents=[agent_flags],
        help="Transfer delegated installer access to the permanent Owner",
    )
    backup = commands.add_parser(
        "backup",
        parents=[agent_flags],
        help="Create, prepare, list, or explicitly delete manual backups",
    )
    backup_commands = backup.add_subparsers(dest="backup_action", required=True)
    backup_commands.add_parser(
        "create", parents=[agent_flags], help="Create or resume a manual backup"
    )
    backup_commands.add_parser(
        "list", parents=[agent_flags], help="List completed manual backups"
    )
    backup_prepare = backup_commands.add_parser(
        "prepare",
        parents=[agent_flags],
        help="Prepare one automatic Google backup as a manual backup",
    )
    backup_prepare.add_argument("backup_id", metavar="BACKUP_ID")
    backup_delete = backup_commands.add_parser(
        "delete", parents=[agent_flags], help="Delete one manual backup"
    )
    backup_delete.add_argument("backup_id", metavar="BACKUP_ID")

    archive = commands.add_parser(
        "archive",
        parents=[agent_flags],
        help="Build a portable archive, or validate one without Google access",
    )
    archive.add_argument("archive_target", nargs="?", metavar="BACKUP_ID|validate")
    archive.add_argument("validation_path", nargs="?", metavar="ARCHIVE_PATH")
    archive.add_argument("--output", metavar="PATH")
    archive.add_argument("--zip", action="store_true", dest="zip_output")

    restore = commands.add_parser(
        "restore",
        parents=[agent_flags],
        help="Preflight or run a maintenance-gated merge into (default)",
    )
    restore.add_argument("backup_id", metavar="BACKUP_ID")
    restore.add_argument("--dry-run", action="store_true")
    return parser


def _mode(args):
    return args.command or "install"


def _local_only(args):
    return args.command == "archive" and args.archive_target == "validate"


def _read_only(args):
    return (
        _local_only(args)
        or (args.command == "backup" and args.backup_action == "list")
        or (args.command == "restore" and args.dry_run)
    )


def _status(result: object) -> int:
    """Normalize every setup entry point to an honest process status."""
    if result is True:
        return 0
    if result is False or result is None:
        return 1
    if isinstance(result, int):
        return result
    from installer.errors import SetupError

    raise SetupError(
        f"Setup command returned an unsupported result: {type(result).__name__}."
    )


def _prepare_setup_dependencies(args):
    """Bootstrap focused modes before importing their dependency-backed handlers."""
    from contextlib import nullcontext, redirect_stdout

    stream_guard = (
        redirect_stdout(sys.stderr)
        if getattr(args, "agent", False) and getattr(args, "json_output", False)
        else nullcontext()
    )

    if _mode(args) == "install":
        if getattr(args, "agent", False):
            from installer.commands import check_gcloud_cli
            from installer.package_install import (
                ensure_pip_is_available,
                ensure_setup_dependencies,
            )

            with stream_guard:
                ensure_pip_is_available()
                check_gcloud_cli()
                ensure_setup_dependencies()
        # The full interactive installer owns this step so it can announce
        # recovery and ask for consent before changing the project environment.
        return

    with stream_guard:
        if _read_only(args):
            if _local_only(args):
                return
            from runner.gcloud import activate_repository_gcloud

            try:
                activate_repository_gcloud(
                    ensure_adc=True,
                    ensure_cli_token=True,
                )
            except RuntimeError as error:
                from installer.errors import SetupError

                raise SetupError(str(error)) from error
            return

        from installer.package_install import (
            ensure_pip_is_available,
            ensure_setup_dependencies,
        )

        ensure_pip_is_available()
        ensure_setup_dependencies()

        if _mode(args) == "auth":
            return

        mutating = _mode(args) != "doctor"
        try:
            if _mode(args) == "handoff":
                from installer.handoff import prepare_handoff_operator

                prepare_handoff_operator()
            else:
                from runner.gcloud import activate_repository_gcloud

                activate_repository_gcloud(
                    ensure_adc=mutating,
                    ensure_cli_token=mutating,
                )
        except RuntimeError as error:
            from installer.errors import SetupError

            raise SetupError(str(error)) from error


def _dispatch(args):
    command = args.command
    if getattr(args, "agent", False) and command:
        from installer.agent_subcommands import dispatch_agent_command

        return dispatch_agent_command(args)
    if command == "auth":
        from installer.auth import authenticate

        return authenticate()
    if command == "doctor":
        from installer.doctor import run_doctor

        return run_doctor()
    if command == "repair":
        from installer.verify import repair_installation

        return repair_installation()
    if command == "url":
        from installer.custom_domain import add_custom_domain

        return add_custom_domain()
    if command == "email":
        from installer.auth_email import configure_auth_email

        return configure_auth_email()
    if command == "oauth":
        from installer.admin import configure_oauth

        return configure_oauth()
    if command == "ai":
        from installer.ai import configure_ai

        return configure_ai()
    if command == "mcp":
        from installer.mcp import configure_mcp

        return configure_mcp()
    if command == "ai-email":
        from installer.ai_email import configure_ai_email

        return configure_ai_email()
    if command == "security":
        from installer.security import configure_security

        return configure_security()
    if command == "secrets":
        from installer.secrets import configure_secrets_migrate

        return configure_secrets_migrate()
    if command == "jobs":
        from installer.verify import prepare_existing_installation

        prepare_existing_installation()
        from installer.gcloud import create_deferred_job_reconciler

        return create_deferred_job_reconciler()
    if command == "monitoring":
        from installer.verify import prepare_existing_installation

        prepare_existing_installation()
        from installer.monitoring import reconcile_memory_alert

        reconcile_memory_alert()
        return True
    if command == "update":
        from installer.upgrade import update

        return update(announce=False)
    if command == "upgrade":
        from installer.upgrade import upgrade

        return upgrade(branch=args.branch, announce=False)
    if command == "development":
        from installer.development import setup_development

        return setup_development()
    if command == "handoff":
        from installer.handoff import handoff

        return handoff()
    if command == "backup":
        from installer.data_lifecycle import backup as lifecycle_backup

        if args.backup_action == "list":
            from installer.verify import validate_installation

            validate_installation()
            lifecycle_backup.list_backups()
            return 0
        from installer.verify import prepare_existing_installation

        prepare_existing_installation()
        if args.backup_action == "create":
            lifecycle_backup.create_backup()
        elif args.backup_action == "prepare":
            lifecycle_backup.prepare_automatic_backup(args.backup_id)
        else:
            lifecycle_backup.delete_backup(args.backup_id)
        return 0
    if command == "archive":
        if args.archive_target == "validate":
            from installer.data_lifecycle.validation import validate_archive

            result = validate_archive(args.validation_path)
            print(ui.success(
                f"Archive {result['archive_id']} is valid "
                f"({result['entities']} entities, {result['files']} files)."
            ))
            return 0
        from installer.verify import prepare_existing_installation

        prepare_existing_installation()
        from installer.data_lifecycle.archive import build_archive

        build_archive(
            args.archive_target,
            output=args.output,
            zip_output=args.zip_output,
        )
        return 0
    if command == "restore":
        from installer.data_lifecycle.restore import restore_backup

        if args.dry_run:
            from installer.verify import validate_installation

            validate_installation()
        else:
            from installer.verify import prepare_existing_installation

            prepare_existing_installation()
        restore_backup(args.backup_id, dry_run=args.dry_run)
        return 0

    if getattr(args, "agent", False):
        from installer.agent_mode import run_agent_install

        return run_agent_install(
            answers_path=getattr(args, "answers", None),
            json_output=bool(getattr(args, "json_output", False)),
        )

    from installer.install import install

    return install(experiments=True) if getattr(args, "experiments", False) else install()


def main(argv: list[str] | None = None) -> int:
    from installer import verify_python_version

    verify_python_version()
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    args = parser.parse_args(arguments)
    if args.experiments and args.command:
        parser.error("--experiments is an installation option; later commands retain the saved setting")
    if args.experiments and args.agent:
        parser.error("--experiments cannot be combined with --agent")
    if (args.answers or args.json_output) and not args.agent:
        parser.error("--answers and --json require --agent")
    if args.command == "archive":
        if args.archive_target == "validate":
            if not args.validation_path:
                parser.error("archive validate requires ARCHIVE_PATH")
            if args.output or args.zip_output:
                parser.error("archive validate does not accept --output or --zip")
        elif args.validation_path:
            parser.error("archive accepts at most one BACKUP_ID")
    if getattr(args, "branch", None) is not None:
        args.branch = args.branch.strip()
        if not args.branch:
            parser.error("--branch requires a non-empty value")

    from installer import verify_setup_runtime

    verify_setup_runtime()
    _prepare_setup_dependencies(args)

    if args.command == "doctor" or _read_only(args):
        return _status(_dispatch(args))

    from installer.state import setup_operation

    with setup_operation(_mode(args), arguments):
        return _status(_dispatch(args))


def _emit_cli_json_error(
    code: str,
    message: str,
    *,
    repair_action: str | None = None,
) -> None:
    payload: dict[str, object] = {
        "status": "error",
        "code": code,
        "message": message,
    }
    if repair_action:
        payload["repair_action"] = repair_action
    sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    sys.stdout.flush()


def cli(argv: list[str] | None = None) -> int:
    from installer.errors import SetupCancelled, SetupError, SetupInterrupted

    raw_args = list(sys.argv[1:] if argv is None else argv)
    json_mode = "--agent" in raw_args and "--json" in raw_args

    try:
        return main(raw_args)
    except (SetupCancelled, SetupInterrupted) as error:
        if json_mode:
            _emit_cli_json_error(
                error.category,
                str(error),
                repair_action=error.repair_action,
            )
        else:
            print(ui.status(str(error)))
            if error.repair_action:
                print(ui.info(f"Repair action: {error.repair_action}"))
        return error.exit_code
    except SetupError as error:
        if json_mode:
            _emit_cli_json_error(
                error.category,
                str(error),
                repair_action=error.repair_action,
            )
        else:
            print(ui.error(f"Setup failed [{error.category}]", error), raw=True)
            if error.repair_action:
                print(f"Repair action: {error.repair_action}")
        return error.exit_code
    except Exception as error:
        if json_mode:
            _emit_cli_json_error("unexpected", str(error))
        else:
            print(ui.error("Setup failed [unexpected]", error), raw=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
