"""Tooling tests for setup validation and configuration helpers."""

import copy
import json
from pathlib import Path
import shutil
import sys
import types

import pytest
import yaml

from installer import commands, credentials, project_bootstrap, setup_target

from installer.errors import SetupCancelled, SetupError

from testing.utility.setup_fakes import (
    SpinnerRecorder,
    completed_process,
    spinner_factory,
)

pytestmark = pytest.mark.tooling

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def _target(project_id, *, account="owner@example.com"):
    return setup_target.SetupTarget("Demo", "demo", account, project_id)


def _use_isolated_app_dir(monkeypatch, app_dir):
    (app_dir / "main.py").write_text("", encoding="utf-8")
    config_dir = app_dir / "config"
    config_dir.mkdir()
    shutil.copyfile(
        REPOSITORY_ROOT / "config" / "constants.py",
        config_dir / "constants.py",
    )
    for name in list(sys.modules):
        if name == "config" or name.startswith("config."):
            sys.modules.pop(name, None)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(app_dir))
    monkeypatch.chdir(app_dir)


def _fake_formatter():
    return types.SimpleNamespace(
        initialize=lambda: types.SimpleNamespace(
            success=lambda message: message,
            info=lambda message: message,
            warning=lambda message, diagnostic=None: message + ("\n" + str(diagnostic) if diagnostic else ""),
            error=lambda message, error=None: message,
            progress=spinner_factory(SpinnerRecorder()),
        )
    )


@pytest.fixture
def isolated_setup_config(monkeypatch, tmp_path):
    _use_isolated_app_dir(monkeypatch, tmp_path)


@pytest.fixture
def adc_transaction(tmp_path):
    with credentials._adc_auth_transaction(tmp_path / "adc.json") as transaction:
        yield transaction


@pytest.fixture
def generation_reload_isolation():
    """Restore import state after exercising in-process configuration reloads."""
    from installer import config_builders
    from runner import deploy, frontend_build, frontend_bundle

    modules = (config_builders, frontend_build, frontend_bundle, deploy)
    namespaces = [(module, vars(module).copy()) for module in modules]
    config_modules = {
        name: module for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    try:
        yield
    finally:
        for name in list(sys.modules):
            if name == "config" or name.startswith("config."):
                sys.modules.pop(name, None)
        sys.modules.update(config_modules)
        for module, namespace in namespaces:
            vars(module).clear()
            vars(module).update(namespace)


def _stub_existing_install_preflight(
    monkeypatch,
    create_config,
    *,
    app_name,
    account,
    project_id,
):
    preflight = {
        "project": {"state": "available", "details": {}, "error": None},
        "billing_account": "billing-1",
        "billing_enabled": True,
        "enabled_apis": set(project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS),
        "missing_apis": [],
    }
    identity = {
        "state": "success",
        "principal": account,
        "project": project_id,
        "quota_project": project_id,
        "error": None,
    }
    monkeypatch.setattr(
        setup_target,
        "_active_cli_identity",
        lambda: {
            "configuration": setup_target._gcloud_configuration_name(app_name),
            "account": account,
            "project": project_id,
        },
    )
    monkeypatch.setattr(project_bootstrap, "_target_preflight", lambda target: preflight)
    monkeypatch.setattr(
        setup_target,
        "_preflight_operator_authority",
        lambda selected_account, target, **kwargs: types.SimpleNamespace(),
    )
    monkeypatch.setattr(
        credentials,
        "_ensure_adc_principal",
        lambda target, **kwargs: identity,
    )
    monkeypatch.setattr(
        credentials,
        "_set_adc_quota_project",
        lambda target, spinner, **kwargs: identity,
    )
    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        lambda target, **kwargs: {
            "installer": [],
            "billing": [],
            "deployer": [],
        },
    )
    monkeypatch.setattr(
        create_config,
        "_display_install_identity_summary",
        lambda target_preflight, adc: None,
    )
    monkeypatch.setattr(
        project_bootstrap,
        "_apply_target_preflight",
        lambda target, target_preflight, project_ready=None: None,
    )
    monkeypatch.setattr("builtins.input", lambda prompt: "y")


def test_setup_validators_cover_expected_inputs():
    from installer import admin
    from installer.domain.validation import (
        validate_cloudflare_api_token,
        validate_domain,
    )

    assert validate_domain("app.example.com")
    assert not validate_domain("-bad.example.com")
    assert validate_cloudflare_api_token("scoped-token-" + ("a" * 20))
    assert not validate_cloudflare_api_token("short")
    assert admin.validate_oauth_client_id("1234-test.apps.googleusercontent.com")
    assert not admin.validate_oauth_client_id("not-google")


def test_validate_input_retries_allows_empty_and_exits(monkeypatch):
    from installer.utils import validate_input

    answers = iter(["", "bad", "ok"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    @validate_input("Value", validation_fn=lambda value: value == "ok")
    def get_value(value):
        return value

    assert get_value() == "ok"

    monkeypatch.setattr("builtins.input", lambda prompt: "")

    @validate_input("Optional", allow_empty=True)
    def get_optional_value(value):
        return value

    assert get_optional_value() == ""

    prompts = []
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: prompts.append(prompt) or "",
    )

    @validate_input("Suggested", default="chosen-value")
    def get_default_value(value):
        return value

    assert get_default_value() == "chosen-value"
    assert [" ".join(prompt.split()) for prompt in prompts] == [
        "? Suggested (chosen-value) [Enter to keep; x to exit]"
    ]

    monkeypatch.setattr("builtins.input", lambda prompt: "x")

    @validate_input("Value")
    def never_returns(value):
        return value

    with pytest.raises(SetupCancelled):
        never_returns()


def test_validate_project_id_and_project_state_are_non_mutating(
    monkeypatch,
    isolated_setup_config,
):

    calls = []

    def fake_gcloud(command, check=True):
        calls.append((command, check))
        return completed_process(command, returncode=1, stderr="not found")

    monkeypatch.setattr(setup_target, "run_gcloud_command", fake_gcloud)

    assert not setup_target.validate_project_id("BadProject")
    assert not calls
    assert setup_target.validate_project_id("valid-project-1")
    assert not calls
    assert setup_target._project_state("valid-project-1") == {
        "state": "absent",
        "details": None,
        "error": None,
    }
    assert calls == [
        (
            ["projects", "describe", "valid-project-1", "--format=json"],
            False,
        )
    ]

    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, check=True: completed_process(
            command,
            stdout='{"projectId": "valid-project-1"}',
        ),
    )
    assert setup_target._project_state("valid-project-1") == {
        "state": "available",
        "details": {"projectId": "valid-project-1"},
        "error": None,
    }

    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, check=True: completed_process(
            command,
            returncode=1,
            stderr=(
                "PERMISSION_DENIED: the caller does not have permission "
                "(or it may not exist)"
            ),
        ),
    )
    assert setup_target._project_state("valid-project-1") == {
        "state": "unverified",
        "details": None,
        "error": (
            "the project is either unused or inaccessible to the selected account"
        ),
    }


def test_gcloud_account_selection_requires_an_explicit_authenticated_identity(
    monkeypatch,
    isolated_setup_config,
    capsys,
):
    from runner import gcloud

    checked = []
    commands = []
    monkeypatch.setattr(
        gcloud,
        "check_account_authentication",
        lambda account: checked.append(account),
    )
    def run_gcloud(command, **kwargs):
        commands.append((command, kwargs))
        if command[:2] == ["auth", "list"]:
            return completed_process(command, stdout="installer@example.com\n")
        return completed_process(command, stdout="short-lived-token")

    monkeypatch.setattr(setup_target, "run_gcloud_command", run_gcloud)
    monkeypatch.setattr(setup_target, "GCLOUD_CLI", "gcloud")
    answers = iter(["maybe", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert setup_target._get_gcloud_account("") == "installer@example.com"
    assert checked == ["installer@example.com"]
    assert commands == [
        (
            [
                "auth",
                "list",
                "--filter=status:ACTIVE",
                "--format=value(account)",
            ],
            {"check": False},
        ),
        (
            ["auth", "print-access-token", "installer@example.com"],
            {"check": False, "timeout": 60},
        )
    ]
    output = capsys.readouterr().out
    assert "The active gcloud CLI account is: installer@example.com" in output
    assert "Enter Y to confirm this account" in output
    assert (
        "Verified gcloud CLI installation account: installer@example.com"
        in output
    )

    commands.clear()
    checked.clear()
    assert setup_target._get_gcloud_account("saved@example.com") == (
        "saved@example.com"
    )
    assert checked == ["saved@example.com"]
    assert commands == []

    monkeypatch.setattr("builtins.input", lambda prompt: "n")
    with pytest.raises(SetupCancelled, match="account confirmation"):
        setup_target._get_gcloud_account("")
    assert "gcloud auth login" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, **kwargs: (
            completed_process(command, stdout="installer@example.com\n")
            if command[:2] == ["auth", "list"]
            else completed_process(command, returncode=1, stderr="login expired")
        ),
    )
    with pytest.raises(RuntimeError, match="could not be verified"):
        setup_target._get_gcloud_account("")


def test_project_id_selection_prefers_requested_name_and_suffixes_collisions(
    monkeypatch,
    isolated_setup_config,
):
    import installer as setup_pkg
    from installer import create_config

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setattr(create_config.secrets, "token_hex", lambda length: "abc123")
    monkeypatch.setattr(
        setup_target,
        "_gcloud_debug_value",
        lambda command: {
            "state": setup_target.GCLOUD_VALUE_UNSET,
            "value": None,
            "error": None,
            "command": command,
        },
    )
    inspected = []
    monkeypatch.setattr(
        setup_target,
        "_project_state",
        lambda project_id: inspected.append(project_id)
        or {
            "state": "unverified",
            "details": None,
            "error": "unused or inaccessible",
        },
    )
    prompts = []
    answers = iter(["", "y"])
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: prompts.append(prompt) or next(answers),
    )

    assert setup_target._get_gcloud_project("", "demo-app") == "demo-app"
    assert inspected == ["demo-app"]
    assert setup_target.validate_project_id("demo-app")
    assert [" ".join(prompt.split()) for prompt in prompts] == [
        "? Google Cloud project ID (demo-app) [Enter to keep; or type a different project ID]",
        "? Create a new project 'demo-app' [y/N]",
    ]

    def matching_active_config(command):
        value = (
            "active-project-1"
            if command == ["config", "get-value", "project"]
            else "demo-app"
        )
        return {
            "state": setup_target.GCLOUD_VALUE_SUCCESS,
            "value": value,
            "error": None,
            "command": command,
        }

    monkeypatch.setattr(
        setup_target,
        "_gcloud_debug_value",
        matching_active_config,
    )
    monkeypatch.setattr(
        setup_target,
        "_project_state",
        lambda project_id: {
            "state": (
                "available"
                if project_id == "active-project-1"
                else "unverified"
            ),
            "details": (
                {"projectId": project_id}
                if project_id == "active-project-1"
                else None
            ),
            "error": None,
        },
    )
    prompts.clear()
    answers = iter(["y"])
    assert (
        setup_target._get_gcloud_project("", "demo-app")
        == "active-project-1"
    )
    assert [" ".join(prompt.split()) for prompt in prompts] == [
        "? Use the existing project 'active-project-1' [y/N]"
    ]

    monkeypatch.setattr(
        setup_target,
        "_project_state",
        lambda project_id: {
            "state": (
                "available"
                if project_id in {"active-project-1", "demo-app"}
                else "unverified"
            ),
            "details": (
                {"projectId": project_id}
                if project_id in {"active-project-1", "demo-app"}
                else None
            ),
            "error": None,
        },
    )
    prompts.clear()
    answers = iter(["n", "", "n", "", "y"])
    assert setup_target._get_gcloud_project("", "demo-app") == "demo-app-abc123"
    assert [" ".join(prompt.split()) for prompt in prompts] == [
        "? Use the existing project 'active-project-1' [y/N]",
        "? Google Cloud project ID (demo-app) [Enter to keep; or type a different project ID]",
        "? Use the existing project 'demo-app' [y/N]",
        "? Google Cloud project ID (demo-app-abc123) [Enter to keep; or type a different project ID]",
        "? Create a new project 'demo-app-abc123' [y/N]",
    ]

    def matching_exact_active_config(command):
        result = matching_active_config(command)
        if command == ["config", "get-value", "project"]:
            result["value"] = "demo-app"
        return result

    monkeypatch.setattr(
        setup_target,
        "_gcloud_debug_value",
        matching_exact_active_config,
    )
    prompts.clear()
    answers = iter(["n", "", "y"])
    assert setup_target._get_gcloud_project("", "demo-app") == "demo-app-abc123"
    assert [" ".join(prompt.split()) for prompt in prompts] == [
        "? Use the existing project 'demo-app' [y/N]",
        "? Google Cloud project ID (demo-app-abc123) [Enter to keep; or type a different project ID]",
        "? Create a new project 'demo-app-abc123' [y/N]",
    ]

    def mismatched_active_config(command):
        result = matching_active_config(command)
        if command != ["config", "get-value", "project"]:
            result["value"] = "different-installation"
        return result

    monkeypatch.setattr(
        setup_target,
        "_gcloud_debug_value",
        mismatched_active_config,
    )
    prompts.clear()
    answers = iter(["", "y"])
    assert (
        setup_target._get_gcloud_project("", "new-lagniappe")
        == "new-lagniappe"
    )
    assert not any("active-project-1" in prompt for prompt in prompts)

    prompts.clear()
    answers = iter(["", "n"])
    with pytest.raises(
        SetupCancelled,
        match="Installation cancelled during project selection",
    ):
        setup_target._get_gcloud_project("", "new-lagniappe")
    assert (
        " ".join(prompts[-1].split())
        == "? Create a new project 'new-lagniappe' [y/N]"
    )


def test_delegated_project_picker_lists_only_direct_owner_projects(
    monkeypatch,
    isolated_setup_config,
    capsys,
):

    commands = []
    discovered = [
        {
            "projectId": "zulu-project-1",
            "name": "Zulu Project",
            "projectNumber": "300",
        },
        {
            "projectId": "alpha-project-1",
            "displayName": "Alpha Project",
            "name": "projects/100",
            "projectNumber": "100",
        },
        {"projectId": "bad", "name": "Invalid ID"},
    ]

    def run_gcloud(command, check=True):
        commands.append((command, check))
        if command[:2] == ["projects", "list"]:
            return completed_process(command, stdout=json.dumps(discovered))
        project_id = command[2]
        condition = (
            {
                "title": "temporary",
                "expression": (
                    "request.time < timestamp('2030-01-01T00:00:00Z')"
                ),
            }
            if project_id == "alpha-project-1"
            else None
        )
        binding = {
            "role": "roles/owner",
            "members": ["user:installer@example.com"],
        }
        if condition:
            binding["condition"] = condition
        return completed_process(
            command,
            stdout=json.dumps({"bindings": [binding]}),
        )

    monkeypatch.setattr(setup_target, "run_gcloud_command", run_gcloud)
    inspected = []
    monkeypatch.setattr(
        setup_target,
        "_project_state",
        lambda project_id: inspected.append(project_id)
        or {
            "state": "available",
            "details": {"projectId": project_id},
            "error": None,
        },
    )
    answers = iter(["9", ""])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))

    assert setup_target._select_existing_gcloud_project(
        "installer@example.com"
    ) == ("Zulu Project", "zulu-project-1")
    assert commands[0] == (
        [
            "projects",
            "list",
            "--filter=lifecycleState=ACTIVE",
            "--format=json",
            "--account=installer@example.com",
        ],
        False,
    )
    assert [command[0][2] for command in commands[1:]] == [
        "alpha-project-1",
        "zulu-project-1",
    ]
    assert inspected == ["zulu-project-1"]
    output = capsys.readouterr().out
    assert "Alpha Project" not in output
    assert "1. Zulu Project (zulu-project-1)" in output
    assert "Enter one of the project numbers shown above" in output

    commands.clear()
    inspected.clear()
    monkeypatch.setattr("builtins.input", lambda prompt: "1")
    assert setup_target._select_existing_gcloud_project(
        "installer@example.com", direct_owner_required=False
    ) == ("Alpha Project", "alpha-project-1")
    assert commands == [
        (
            [
                "projects",
                "list",
                "--filter=lifecycleState=ACTIVE",
                "--format=json",
                "--account=installer@example.com",
            ],
            False,
        )
    ]
    assert inspected == ["alpha-project-1"]
    output = capsys.readouterr().out
    assert "projects accessible to installer@example.com" in output
    assert "1. Alpha Project (alpha-project-1)" in output
    assert "2. Zulu Project (zulu-project-1)" in output

    def no_owner_projects(command, check=True):
        if command[:2] == ["projects", "list"]:
            return completed_process(
                command,
                stdout=json.dumps([discovered[1]]),
            )
        return completed_process(
            command,
            stdout=json.dumps(
                {
                    "bindings": [
                        {
                            "role": "roles/owner",
                            "members": ["user:installer@example.com"],
                            "condition": {"title": "conditional"},
                        }
                    ]
                }
            ),
        )

    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        no_owner_projects,
    )
    with pytest.raises(
        RuntimeError,
        match="direct, unconditional Project Owner role",
    ):
        setup_target._list_owned_projects("installer@example.com")


def test_initial_target_choice_uses_delegated_picker_or_ordinary_name_flow(
    monkeypatch,
    isolated_setup_config,
    capsys,
):

    selections = []

    def select_existing(account, *, direct_owner_required):
        selections.append((account, direct_owner_required))
        return "Existing App", "existing-project-1"

    monkeypatch.setattr(
        setup_target,
        "_select_existing_gcloud_project",
        select_existing,
    )
    monkeypatch.setattr(
        setup_target,
        "_get_app_name",
        lambda: pytest.fail("existing project should supply the app name"),
    )
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert setup_target._select_initial_target("installer@example.com") == (
        "Existing App",
        "existing-project-1",
    )
    assert selections == [("installer@example.com", True)]

    answers = iter(["n", "y"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert setup_target._select_initial_target("installer@example.com") == (
        "Existing App",
        "existing-project-1",
    )
    assert selections[-1] == ("installer@example.com", False)

    monkeypatch.setattr(setup_target, "_get_app_name", lambda: "New App")
    monkeypatch.setattr(
        setup_target,
        "_get_gcloud_project",
        lambda project_id, sanitized_name: "new-app-project-1",
    )
    answers = iter(["maybe", "n", "maybe", "n"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    assert setup_target._select_initial_target("installer@example.com") == (
        "New App",
        "new-app-project-1",
    )
    output = capsys.readouterr().out
    assert "Enter Y for a delegated installation" in output
    assert "Enter Y to select an existing project" in output


def test_adc_identity_reports_principal_project_and_quota(
    monkeypatch,
    isolated_setup_config,
):
    import installer.utils as setup_utils
    import google.auth

    fake_credentials = types.SimpleNamespace(quota_project_id="quota-project-1")
    requested_scopes = []

    monkeypatch.setattr(setup_utils, "install_if_missing", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        google.auth,
        "default",
        lambda scopes: requested_scopes.extend(scopes)
        or (fake_credentials, "adc-project-1"),
    )
    monkeypatch.setattr(
        credentials,
        "_get_current_account_email",
        lambda selected_credentials: "owner@example.com",
    )

    assert credentials._adc_identity() == {
        "state": "success",
        "principal": "owner@example.com",
        "project": "adc-project-1",
        "quota_project": "quota-project-1",
        "error": None,
    }
    assert "https://www.googleapis.com/auth/cloud-platform" in requested_scopes


def test_adc_principal_mismatch_requires_explicit_reauthentication(
    monkeypatch,
    isolated_setup_config,
    adc_transaction,
):
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    identities = iter(
        [
            {
                "state": "success",
                "principal": "wrong@example.com",
                "project": "old-project-1",
                "quota_project": "old-project-1",
                "error": None,
            },
            {
                "state": "success",
                "principal": "owner@example.com",
                "project": "target-project-1",
                "quota_project": "target-project-1",
                "error": None,
            },
        ]
    )
    login_calls = []
    monkeypatch.setattr(credentials, "_adc_identity", lambda: next(identities))
    monkeypatch.setattr(
        credentials,
        "_run_adc_login",
        lambda account, project_id=None, **kwargs: login_calls.append((account, project_id))
        or completed_process(),
    )

    identity = credentials._ensure_adc_principal(
        _target("target-project-1"),
        transaction=adc_transaction,
    )

    assert identity["principal"] == "owner@example.com"
    assert login_calls == [("owner@example.com", "target-project-1")]


def test_billing_selection_defers_to_project_console_when_cli_returns_no_open_account(
    monkeypatch,
    capsys,
    isolated_setup_config,
):
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: pytest.fail(f"billing selection should be deferred: {prompt}"),
    )

    assert project_bootstrap._select_billing_account([]) is None
    assert project_bootstrap._select_billing_account(
        [
            {
                "name": "billingAccounts/closed-1",
                "displayName": "Closed",
                "open": False,
            }
        ]
    ) is None
    assert capsys.readouterr().out == ""


def test_project_billing_authorization_uses_existing_account_and_project_console(
    monkeypatch,
    capsys,
    isolated_setup_config,
):
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    opened = []
    monkeypatch.setattr(
        project_bootstrap.webbrowser,
        "open_new_tab",
        lambda url: opened.append(url) or True,
    )
    billing_states = iter(
        [
            {"billingEnabled": False},
            {
                "billingEnabled": True,
                "billingAccountName": "billingAccounts/billing-1",
            },
        ]
    )
    checks = []
    monkeypatch.setattr(
        project_bootstrap,
        "_load_gcloud_json",
        lambda command, description: checks.append((command, description))
        or next(billing_states),
    )
    prompts = []
    answers = iter(["", ""])
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: prompts.append(prompt) or next(answers),
    )

    assert (
        project_bootstrap._authorize_project_billing("target-project-1")
        == "billing-1"
    )
    assert opened == [
        "https://console.cloud.google.com/billing/linkedaccount"
        "?project=target-project-1"
    ]
    assert len(checks) == 2
    assert (
        " ".join(prompts[0].split())
        == "? Link the existing billing account [Enter to continue; x to exit]"
    )
    output = capsys.readouterr().out
    assert "select 'Link a billing account'" in output
    assert "existing billing account" in " ".join(output.split())
    assert "create a billing account" not in output


def test_target_preflight_selects_billing_and_reports_required_apis(
    monkeypatch,
    isolated_setup_config,
):

    fake_config = types.SimpleNamespace(
        constants=types.SimpleNamespace(
            REQUIRED_GOOGLE_CLOUD_APIS={
                "enabled.googleapis.com": "Enabled",
                "missing.googleapis.com": "Missing",
            }
        )
    )
    monkeypatch.setitem(sys.modules, "config", fake_config)
    monkeypatch.setattr(
        setup_target,
        "_project_state",
        lambda project_id: {"state": "available", "details": {}, "error": None},
    )

    def fake_load(command, description):
        if command[:3] == ["billing", "accounts", "list"]:
            assert command == [
                "billing",
                "accounts",
                "list",
                "--format=json",
            ]
            return [
                {
                    "name": "billingAccounts/billing-1",
                    "displayName": "Primary",
                    "open": True,
                }
            ]
        assert command[:3] == ["billing", "projects", "describe"]
        return {"billingEnabled": False}

    monkeypatch.setattr(project_bootstrap, "_load_gcloud_json", fake_load)
    monkeypatch.setattr(
        project_bootstrap,
        "run_gcloud_command",
        lambda command, check=False: completed_process(
            command,
            stdout="enabled.googleapis.com\n",
        ),
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: pytest.fail(
            f"the sole existing billing account should be automatic: {prompt}"
        ),
    )

    preflight = project_bootstrap._target_preflight(_target("target-project-1"))

    assert preflight["billing_account"] == "billing-1"
    assert not preflight["billing_enabled"]
    assert preflight["enabled_apis"] == {"enabled.googleapis.com"}
    assert preflight["missing_apis"] == ["missing.googleapis.com"]


def test_target_preflight_defers_billing_discovery_until_new_project_exists(
    monkeypatch,
    isolated_setup_config,
):

    fake_config = types.SimpleNamespace(
        constants=types.SimpleNamespace(
            REQUIRED_GOOGLE_CLOUD_APIS={"one.googleapis.com": "One"}
        )
    )
    monkeypatch.setitem(sys.modules, "config", fake_config)
    monkeypatch.setattr(
        setup_target,
        "_project_state",
        lambda project_id: {"state": "absent", "details": None, "error": None},
    )
    monkeypatch.setattr(
        project_bootstrap,
        "_load_gcloud_json",
        lambda command, description: pytest.fail(
            f"provider discovery ran before the new project existed: {command}"
        ),
    )

    preflight = project_bootstrap._target_preflight(_target("target-project-1"))

    assert preflight["billing_account"] is None
    assert not preflight["billing_enabled"]
    assert preflight["enabled_apis"] == set()
    assert preflight["missing_apis"] == ["one.googleapis.com"]


def test_apply_target_preflight_creates_and_bills_confirmed_project(
    monkeypatch,
    isolated_setup_config,
):
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    events = []

    def fake_gcloud(command, check=False, **kwargs):
        events.append(command)
        return completed_process(command)

    monkeypatch.setattr(project_bootstrap, "run_gcloud_command", fake_gcloud)
    monkeypatch.setattr(
        project_bootstrap,
        "_load_gcloud_json",
        lambda command, description: events.append(command)
        or {
            "billingEnabled": True,
            "billingAccountName": "billingAccounts/billing-1",
        },
    )
    preflight = {
        "project": {
            "state": "unverified",
            "details": None,
            "error": "unused or inaccessible",
        },
        "billing_account": "billing-1",
        "billing_enabled": False,
        "enabled_apis": set(project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS),
        "missing_apis": ["one.googleapis.com"],
    }

    project_bootstrap._apply_target_preflight(
        _target("target-project-1"),
        preflight,
        project_ready=lambda: events.append("project-ready"),
    )

    assert events == [
        ["projects", "create", "target-project-1"],
        "project-ready",
        [
            "billing",
            "projects",
            "link",
            "target-project-1",
            "--billing-account=billing-1",
        ],
        [
            "billing",
            "projects",
            "describe",
            "target-project-1",
            "--format=json",
        ],
        [
            "services",
            "list",
            "--enabled",
            "--project=target-project-1",
            "--format=value(config.name)",
        ],
    ]


def test_apply_target_preflight_authorizes_billing_after_project_creation_when_cli_list_is_empty(
    monkeypatch,
    isolated_setup_config,
):
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    events = []

    monkeypatch.setattr(
        project_bootstrap,
        "run_gcloud_command",
        lambda command, check=False, **kwargs: events.append(command)
        or completed_process(command),
    )
    monkeypatch.setattr(
        project_bootstrap,
        "_authorize_project_billing",
        lambda project_id: events.append(["authorize-billing", project_id])
        or "billing-1",
    )
    monkeypatch.setattr(
        project_bootstrap,
        "_load_gcloud_json",
        lambda command, description: (
            events.append(command)
            or (
                []
                if command[:3] == ["billing", "accounts", "list"]
                else {
                    "billingEnabled": True,
                    "billingAccountName": "billingAccounts/billing-1",
                }
            )
        ),
    )
    preflight = {
        "project": {"state": "absent", "details": None, "error": None},
        "billing_account": None,
        "billing_enabled": False,
        "enabled_apis": set(),
        "missing_apis": ["one.googleapis.com"],
    }

    project_bootstrap._apply_target_preflight(
        _target("target-project-1"),
        preflight,
        project_ready=lambda: events.append("project-ready"),
    )

    assert preflight["billing_account"] == "billing-1"
    assert events[:4] == [
        ["projects", "create", "target-project-1"],
        [
            "services",
            "enable",
            "cloudbilling.googleapis.com",
            "cloudresourcemanager.googleapis.com",
            "serviceusage.googleapis.com",
            "--project=target-project-1",
            "--quiet",
        ],
        ["billing", "accounts", "list", "--format=json"],
        "project-ready",
    ]
    assert ["authorize-billing", "target-project-1"] in events


def test_apply_target_preflight_rediscovers_and_links_existing_billing_account(
    monkeypatch,
    isolated_setup_config,
):
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    events = []

    def fake_gcloud(command, check=False, **kwargs):
        events.append(command)
        if command[:3] == ["services", "list", "--enabled"]:
            return completed_process(
                command,
                stdout="\n".join(project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS),
            )
        return completed_process(command)

    def fake_load(command, description):
        events.append(command)
        if command[:3] == ["billing", "accounts", "list"]:
            return [
                {
                    "name": "billingAccounts/billing-1",
                    "displayName": "Primary",
                    "open": True,
                }
            ]
        return {
            "billingEnabled": True,
            "billingAccountName": "billingAccounts/billing-1",
        }

    monkeypatch.setattr(project_bootstrap, "run_gcloud_command", fake_gcloud)
    monkeypatch.setattr(project_bootstrap, "_load_gcloud_json", fake_load)
    monkeypatch.setattr(
        project_bootstrap,
        "_authorize_project_billing",
        lambda project_id: pytest.fail(
            "browser fallback should not run when the existing account is visible"
        ),
    )
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: pytest.fail(
            f"the sole existing billing account should be automatic: {prompt}"
        ),
    )
    preflight = {
        "project": {"state": "absent", "details": None, "error": None},
        "billing_account": None,
        "billing_enabled": False,
        "enabled_apis": set(),
        "missing_apis": sorted(project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS),
    }

    project_bootstrap._apply_target_preflight(
        _target("target-project-1"),
        preflight,
        project_ready=lambda: events.append("project-ready"),
    )

    assert preflight["billing_account"] == "billing-1"
    assert events[:4] == [
        ["projects", "create", "target-project-1"],
        [
            "services",
            "enable",
            "cloudbilling.googleapis.com",
            "cloudresourcemanager.googleapis.com",
            "serviceusage.googleapis.com",
            "--project=target-project-1",
            "--quiet",
        ],
        ["billing", "accounts", "list", "--format=json"],
        "project-ready",
    ]
    assert [
        "billing",
        "projects",
        "link",
        "target-project-1",
        "--billing-account=billing-1",
    ] in events


def test_google_cloud_terms_failure_has_account_specific_repair(
    monkeypatch,
    isolated_setup_config,
):
    import config
    import installer as setup_pkg

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    config.SETTINGS.GCLOUD_CONFIG["ACCOUNT"] = "installer@business.example"
    provider_detail = (
        "ERROR: The terms of service 'cloud' must be accepted. "
        "violations: tos_id=cloud reason: UREQ_TOS_NOT_ACCEPTED "
        "Help Token: do-not-repeat-this-token"
    )
    monkeypatch.setattr(
        project_bootstrap,
        "run_gcloud_command",
        lambda command, **kwargs: completed_process(
            command,
            returncode=1,
            stderr=provider_detail,
        ),
    )
    preflight = {
        "project": {"state": "available", "details": {}, "error": None},
        "billing_account": "billing-1",
        "billing_enabled": True,
        "enabled_apis": set(),
        "missing_apis": sorted(project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS),
    }

    assert commands._is_google_cloud_terms_error(provider_detail)
    assert not commands._is_google_cloud_terms_error("permission denied")
    with pytest.raises(SetupError) as error:
        project_bootstrap._apply_target_preflight(
            _target("project-1", account="installer@business.example"), preflight
        )

    assert "installer@business.example" in str(error.value)
    assert "Help Token" not in str(error.value)
    assert error.value.repair_action == (
        "Sign in as 'installer@business.example' at "
        f"{commands.GOOGLE_CLOUD_TERMS_URL}, accept the Google Cloud "
        "service terms, then rerun ./setup.sh."
    )


def test_app_name_validation_rejects_control_characters_and_long_names(
    isolated_setup_config,
):

    assert setup_target._validate_app_name("My Installation")
    assert not setup_target._validate_app_name("")
    assert not setup_target._validate_app_name("bad\nname")
    assert not setup_target._validate_app_name("bad\x7fname")
    assert not setup_target._validate_app_name("x" * 81)
    assert setup_target._gcloud_configuration_name("🎉") == "lagniappe"
    assert setup_target._gcloud_configuration_name("A") == "a-setup"


def test_cli_identity_snapshot_fails_closed_on_unset_or_error(
    monkeypatch,
    isolated_setup_config,
):

    results = iter(
        [
            {
                "state": setup_target.GCLOUD_VALUE_SUCCESS,
                "value": "demo",
                "error": None,
                "command": [],
            },
            {
                "state": setup_target.GCLOUD_VALUE_UNSET,
                "value": None,
                "error": None,
                "command": [],
            },
            {
                "state": setup_target.GCLOUD_VALUE_ERROR,
                "value": None,
                "error": "permission denied",
                "command": [],
            },
        ]
    )
    monkeypatch.setattr(setup_target, "_gcloud_debug_value", lambda command: next(results))

    with pytest.raises(RuntimeError, match=r"account=\(unset\).*permission denied"):
        setup_target._active_cli_identity()

    values = {
        "configurations": "demo",
        "account": "owner@example.com",
        "project": "target-project-1",
    }

    def successful_value(command):
        key = "configurations" if "configurations" in command else command[-1]
        return {
            "state": setup_target.GCLOUD_VALUE_SUCCESS,
            "value": values[key],
            "error": None,
            "command": command,
        }

    monkeypatch.setattr(setup_target, "_gcloud_debug_value", successful_value)
    assert setup_target._active_cli_identity() == {
        "configuration": "demo",
        "account": "owner@example.com",
        "project": "target-project-1",
    }


def test_set_application_defaults_deep_copies_templates(monkeypatch, tmp_path):
    _use_isolated_app_dir(monkeypatch, tmp_path)

    import config
    import runner.gcloud as switcher
    import installer as setup_pkg
    from config import constants
    from installer import create_config

    original_handlers = copy.deepcopy(constants.APP_HANDLERS)
    original_index = copy.deepcopy(constants.INDEX_YAML)

    (tmp_path / "package.json").write_text(json.dumps({"version": "1.0.0"}))
    config.SETTINGS.NODE = config.File.PACKAGE_JSON.load()
    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    config.SETTINGS.APP.update(
        {
            "APP_NAME": "My App",
            "ADMIN_NAME": "Owner",
            "ADMIN_EMAIL": "admin@example.com",
            "GOOGLE_SIGNIN_ENABLED": True,
            "DEPLOY_SCALING_TYPE": "automatic",
            "DEPLOY_MAX_INSTANCES": "2",
            "DEPLOY_IDLE_TIMEOUT": "15m",
            "DEPLOY_WORKER_COUNT": "3",
            "DEPLOY_INSTANCE_CLASS": "F2",
            "DEPLOY_MIN_INSTANCES": "1",
            "RUNTIME_SERVICE_ACCOUNT_EMAIL": (
                "svc@my-project-1.iam.gserviceaccount.com"
            ),
            "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": (
                "svc@my-project-1.iam.gserviceaccount.com"
            ),
        }
    )
    monkeypatch.setattr(
        setup_target, "_get_gcloud_account", lambda account: "admin@example.com"
    )
    monkeypatch.setattr(
        setup_target,
        "_get_gcloud_project",
        lambda project_id, sanitized_app_name: "my-project-1",
    )
    monkeypatch.setattr(switcher, "config_gcloud", lambda: None)
    monkeypatch.setattr(
        credentials, "_set_adc_quota_project", lambda project, sp, **kwargs: None
    )
    _stub_existing_install_preflight(
        monkeypatch,
        create_config,
        app_name="My App",
        account="admin@example.com",
        project_id="my-project-1",
    )

    assert create_config.set_application_defaults()

    app_yaml = yaml.safe_load((tmp_path / "lagniappe.yaml").read_text())
    dev_config = yaml.safe_load(
        (tmp_path / "config" / "files" / "lagniappe_dev.yaml").read_text()
    )

    assert app_yaml["service_account"] == (
        "svc@my-project-1.iam.gserviceaccount.com"
    )
    assert app_yaml["inbound_services"] == ["warmup"]
    assert app_yaml["handlers"] == original_handlers
    assert dev_config["gcloud_config"]["PROJECT"] == "my-project-1"
    assert dev_config["gcloud_config"]["ACCOUNT"] == "admin@example.com"

    assert original_index == config.SETTINGS.INDEX
    config.SETTINGS.DEPLOY["handlers"][0]["http_headers"]["Cache-Control"] = (
        "changed after generation"
    )
    config.SETTINGS.INDEX["indexes"][0]["properties"][0]["name"] = (
        "changed after generation"
    )
    assert original_handlers == constants.APP_HANDLERS
    assert original_index == constants.INDEX_YAML


def test_set_application_defaults_generates_fresh_settings(monkeypatch, tmp_path):
    _use_isolated_app_dir(monkeypatch, tmp_path)

    import config
    import runner.gcloud as switcher
    import installer as setup_pkg
    from installer import create_config

    (tmp_path / "package.json").write_text(json.dumps({"version": "9.8.7"}))
    config.SETTINGS.NODE = config.File.PACKAGE_JSON.load()
    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    config.SETTINGS.APP["APP_NAME"] = "Fresh App"
    config.SETTINGS.APP["ADMIN_NAME"] = "Owner"
    config.SETTINGS.APP["ADMIN_EMAIL"] = "owner@example.com"
    config.SETTINGS.APP["GOOGLE_SIGNIN_ENABLED"] = True

    token_calls = []

    def fake_token_hex(length):
        token_calls.append(length)
        return f"token-{length}"

    monkeypatch.setattr(create_config.secrets, "token_hex", fake_token_hex)
    monkeypatch.setattr(
        create_config.secrets,
        "token_urlsafe",
        lambda length: f"url-token-{length}",
    )
    monkeypatch.setattr(
        setup_target, "_get_gcloud_account", lambda account: "owner@example.com"
    )
    monkeypatch.setattr(
        setup_target,
        "_get_gcloud_project",
        lambda project_id, sanitized_app_name: "fresh-project-1",
    )
    monkeypatch.setattr(switcher, "config_gcloud", lambda: None)
    monkeypatch.setattr(
        credentials, "_set_adc_quota_project", lambda project, sp, **kwargs: None
    )
    _stub_existing_install_preflight(
        monkeypatch,
        create_config,
        app_name="Fresh App",
        account="owner@example.com",
        project_id="fresh-project-1",
    )

    assert create_config.set_application_defaults()

    settings = yaml.safe_load(
        (tmp_path / "config" / "files" / "lagniappe_settings.yaml").read_text()
    )
    dev_config = yaml.safe_load(
        (tmp_path / "config" / "files" / "lagniappe_dev.yaml").read_text()
    )

    assert settings["APP_NAME"] == "Fresh App"
    assert settings["GOOGLE_CLOUD_PROJECT"] == "fresh-project-1"
    assert settings["INSTALLER_EMAIL"] == "owner@example.com"
    assert settings["DEPLOYER_EMAIL"] == "owner@example.com"
    assert settings["ADMIN_EMAIL"] == "owner@example.com"
    assert settings["BOOTSTRAP_ADMIN_EMAIL"] == ""
    assert settings["VERSION"] == "9.8.7"
    assert "BUILD_ID" not in settings
    assert settings["GIBBERISH"] == "token-16"
    assert settings["SECRET_KEY"] == "token-32"
    assert settings["AGENT_ACCESS_ENABLED"] == "False"
    assert settings["AGENT_ACCESS_EMAIL"] == "agent@localhost"
    assert settings["AGENT_ACCESS_NAME"] == "Agent"
    assert settings["AGENT_ACCESS_CODE"] == "url-token-32"
    assert "EXTERNAL_AGENT_API_ENABLED" not in settings
    app_yaml = yaml.safe_load((tmp_path / "lagniappe.yaml").read_text())
    assert app_yaml["instance_class"] == "F2"
    assert app_yaml["automatic_scaling"] == {
        "min_instances": "0",
        "max_instances": "1",
        "max_concurrent_requests": 8,
    }
    assert "basic_scaling" not in app_yaml
    assert app_yaml["inbound_services"] == ["warmup"]
    assert token_calls == [16, 32]
    assert dev_config["gcloud_config"] == {
        "NAME": "fresh-app",
        "ACCOUNT": "owner@example.com",
        "PROJECT": "fresh-project-1",
        "BILLING_ACCOUNT": "billing-1",
    }


def test_set_application_defaults_persists_prompted_name_before_cloud_change(
    monkeypatch,
    tmp_path,
    capsys,
):
    _use_isolated_app_dir(monkeypatch, tmp_path)

    import config
    import runner.gcloud as switcher
    from installer import admin
    from installer import create_config

    (tmp_path / "package.json").write_text(json.dumps({"version": "1.0.0"}))
    config.SETTINGS.NODE = config.File.PACKAGE_JSON.load()

    account = "owner@example.com"
    project_id = "named-project-1"
    identity = {
        "state": "success",
        "principal": account,
        "project": None,
        "quota_project": None,
        "error": None,
    }
    preflight = {
        "project": {"state": "absent", "details": None, "error": None},
        "billing_account": None,
        "billing_enabled": False,
        "enabled_apis": set(),
        "missing_apis": ["one.googleapis.com"],
    }
    cloud_boundary = []
    adc_events = []
    permission_checks = []

    monkeypatch.setattr(
        setup_target,
        "_select_initial_target",
        lambda selected_account: ("Named App", project_id),
    )
    monkeypatch.setattr(
        setup_target,
        "_get_gcloud_project",
        lambda saved_project, sanitized_name: project_id,
    )
    monkeypatch.setattr(
        admin,
        "collect_owner_and_signin_choice",
        lambda selected_installer: config.SETTINGS.APP.update(
            {"ADMIN_NAME": "Owner", "ADMIN_EMAIL": account}
        )
        or True,
    )
    monkeypatch.setattr(setup_target, "_get_gcloud_account", lambda saved: account)
    monkeypatch.setattr(switcher, "config_gcloud", lambda: None)
    monkeypatch.setattr(
        setup_target,
        "_active_cli_identity",
        lambda: {
            "configuration": "named-app",
            "account": account,
            "project": project_id,
        },
    )
    def target_preflight(target):
        draft = config.File.DEV_YAML.load()
        assert draft["setup_draft"] == {"APP_NAME": "Named App"}
        assert draft["gcloud_config"]["NAME"] == "named-app"
        assert draft["gcloud_config"]["ACCOUNT"] == account
        assert draft["gcloud_config"]["PROJECT"] == project_id
        return preflight

    monkeypatch.setattr(project_bootstrap, "_target_preflight", target_preflight)
    monkeypatch.setattr(
        credentials,
        "_ensure_adc_principal",
        lambda target, **kwargs: adc_events.append(
            ("premature-adc", target.account, target.project_id)
        ),
    )
    monkeypatch.setattr(
        credentials,
        "_set_adc_quota_project",
        lambda target, spinner, **kwargs: adc_events.append(("project-adc", target.project_id))
        or {
            **identity,
            "project": project_id,
            "quota_project": project_id,
        },
    )
    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        lambda target, **kwargs: permission_checks.append((target, kwargs))
        or {
            "installer": [],
            "billing": [],
            "deployer": [],
        },
    )

    def apply_preflight(target, target_preflight, project_ready=None):
        persisted = config.File.APP_SETTINGS_YAML.load()
        cloud_boundary.append(
            {
                "target": target.project_id,
                "app_name": persisted["APP_NAME"],
                "saved_project": persisted["GOOGLE_CLOUD_PROJECT"],
                "dev_exists": config.File.DEV_YAML.exists(),
                "app_yaml_exists": config.File.APP_YAML.exists(),
            }
        )
        assert project_ready is not None
        project_ready()
        target_preflight["billing_account"] = "billing-1"

    monkeypatch.setattr(
        project_bootstrap,
        "_apply_target_preflight",
        apply_preflight,
    )
    prompts = []
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: prompts.append(prompt) or "y",
    )

    assert create_config.set_application_defaults()
    output = capsys.readouterr().out
    assert "Configuration" in output
    assert "Creating the confirmed local configuration draft" not in output
    assert "ADC authentication: after project creation" not in output
    assert "Project state:" not in output
    assert " ".join(prompts[-1].split()) == "? Continue with installation [y/N]"
    assert set() == config.SETTINGS._SETUP_ENABLED_GOOGLE_CLOUD_APIS
    assert cloud_boundary == [
        {
            "target": project_id,
            "app_name": "Named App",
            "saved_project": project_id,
            "dev_exists": True,
            "app_yaml_exists": True,
        }
    ]
    assert adc_events == [("project-adc", project_id)]
    assert permission_checks == [
        (
            project_id,
            {
                "billing_account": None,
                "require_billing_link": False,
            },
        )
    ]
    assert config.File.DEV_YAML.load()["gcloud_config"]["BILLING_ACCOUNT"] == (
        "billing-1"
    )

    monkeypatch.setattr(
        project_bootstrap,
        "_apply_target_preflight",
        lambda *args, **kwargs: pytest.fail(
            "cloud mutation must not run after cancellation"
        ),
    )
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    with pytest.raises(SetupCancelled):
        create_config.set_application_defaults()

    persisted = config.File.APP_SETTINGS_YAML.load()
    assert persisted["APP_NAME"] == "Named App"
    assert persisted["GOOGLE_CLOUD_PROJECT"] == project_id
    assert config.File.DEV_YAML.exists()
    assert config.File.APP_YAML.exists()
    assert "setup_draft" not in config.File.DEV_YAML.load()


def test_existing_project_prepares_bootstrap_apis_before_adc(
    monkeypatch,
    tmp_path,
):
    _use_isolated_app_dir(monkeypatch, tmp_path)

    import config
    import installer as setup_pkg
    import runner.gcloud as switcher
    from installer import create_config

    (tmp_path / "package.json").write_text(json.dumps({"version": "1.0.0"}))
    config.SETTINGS.NODE = config.File.PACKAGE_JSON.load()
    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    account = "owner@example.com"
    project_id = "existing-project-1"
    config.SETTINGS.APP.update(
        {
            "APP_NAME": "Existing App",
            "ADMIN_NAME": "Owner",
            "ADMIN_EMAIL": account,
            "GOOGLE_SIGNIN_ENABLED": True,
        }
    )
    monkeypatch.setattr(setup_target, "_get_gcloud_account", lambda saved: account)
    monkeypatch.setattr(
        setup_target,
        "_get_gcloud_project",
        lambda saved, generated: project_id,
    )
    monkeypatch.setattr(switcher, "config_gcloud", lambda: None)
    monkeypatch.setattr(
        setup_target,
        "_active_cli_identity",
        lambda: {
            "configuration": "existing-app",
            "account": account,
            "project": project_id,
        },
    )
    preflight = {
        "project": {"state": "available", "details": {}, "error": None},
        "billing_account": "billing-1",
        "billing_enabled": True,
        "enabled_apis": set(),
        "missing_apis": sorted(project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS),
    }
    monkeypatch.setattr(project_bootstrap, "_target_preflight", lambda target: preflight)
    monkeypatch.setattr(
        setup_target,
        "_preflight_operator_authority",
        lambda selected_account, target: object(),
    )
    monkeypatch.setattr(
        credentials,
        "_ensure_adc_principal",
        lambda *args, **kwargs: events.append("principal") or identity,
    )
    events = []
    identity = {
        "state": "success",
        "principal": account,
        "project": project_id,
        "quota_project": project_id,
        "error": None,
    }
    monkeypatch.setattr(
        credentials,
        "_set_adc_quota_project",
        lambda target, spinner, **kwargs: events.append("adc") or identity,
    )
    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        lambda target, **kwargs: events.append("permissions") or {},
    )
    monkeypatch.setattr(
        create_config,
        "_display_install_identity_summary",
        lambda target_preflight, adc: events.append(("summary", adc["state"])),
    )

    def apply_preflight(target, target_preflight, project_ready=None):
        events.append("prepare-apis")
        assert project_ready is not None
        target_preflight["enabled_apis"].update(
            project_bootstrap.BOOTSTRAP_GOOGLE_CLOUD_APIS
        )
        project_ready()

    monkeypatch.setattr(project_bootstrap, "_apply_target_preflight", apply_preflight)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")

    assert create_config.set_application_defaults()
    assert events == [
        ("summary", "pending"),
        "prepare-apis",
        "principal",
        "adc",
        "permissions",
    ]


def test_delegated_setup_automatically_enables_google_and_installer_bootstrap(
    monkeypatch, tmp_path, capsys
):
    _use_isolated_app_dir(monkeypatch, tmp_path)

    import config
    from installer import admin

    monkeypatch.setattr(admin, "_get_admin_name", lambda: "Business Owner")
    monkeypatch.setattr(
        admin, "_get_admin_email", lambda: "OWNER@business.example"
    )
    monkeypatch.setattr(
        admin,
        "configure_google_signin_choice",
        lambda: pytest.fail(
            "delegated setup must not ask whether to enable Google sign-in"
        ),
    )

    assert admin.collect_owner_and_signin_choice(
        "INSTALLER@business.example"
    ) is True
    assert config.SETTINGS.APP["ADMIN_NAME"] == "Business Owner"
    assert config.SETTINGS.APP["ADMIN_EMAIL"] == "owner@business.example"
    assert config.SETTINGS.APP["GOOGLE_SIGNIN_ENABLED"] is True
    owner_prompt = capsys.readouterr().out
    normalized_owner_prompt = " ".join(owner_prompt.split())
    assert "Permanent site Owner" in normalized_owner_prompt
    assert (
        "exact Google account email, not a forwarding alias"
        in normalized_owner_prompt
    )
    assert (
        "Owner does not need to sign in on this computer"
        in normalized_owner_prompt
    )

    new_project = {
        "project": {"state": "absent"},
        "billing_enabled": False,
    }
    with pytest.raises(RuntimeError, match="existing Google Cloud project"):
        admin._configure_delegated_bootstrap(
            new_project, "INSTALLER@business.example", app_settings=config.SETTINGS.APP
        )

    ready_project = {
        "project": {"state": "available"},
        "billing_enabled": True,
    }
    events = []
    project_client = object()

    def check_owner(project_id, owner_email, *, client=None):
        events.append(("owner", project_id, owner_email, client))
        return True

    monkeypatch.setattr(
        "builtins.input",
        lambda prompt: pytest.fail(
            "delegated bootstrap access must not require another prompt"
        ),
    )
    config.SETTINGS.APP["GOOGLE_SIGNIN_ENABLED"] = False
    config.SETTINGS.APP["BOOTSTRAP_ADMIN_EMAIL"] = ""
    assert admin._configure_delegated_bootstrap(
        ready_project,
        "INSTALLER@business.example",
        project_id="project-1",
        project_client=project_client,
        owner_checker=check_owner,
        app_settings=config.SETTINGS.APP,
    )
    assert config.SETTINGS.APP["BOOTSTRAP_ADMIN_EMAIL"] == (
        "installer@business.example"
    )
    assert config.SETTINGS.APP["GOOGLE_SIGNIN_ENABLED"] is True
    assert events == [
        (
            "owner",
            "project-1",
            "owner@business.example",
            project_client,
        )
    ]
    output = capsys.readouterr().out
    assert "Delegated installer application access is ready" in output
    assert "permanent Owner binding was read" not in output
    assert "Allow this installer account" not in output

    signin_choices = []
    config.SETTINGS.APP["ADMIN_EMAIL"] = "installer@business.example"
    monkeypatch.setattr(
        admin,
        "configure_google_signin_choice",
        lambda: signin_choices.append("asked") or False,
    )
    assert admin.collect_owner_and_signin_choice(
        "installer@business.example"
    ) is False
    assert signin_choices == ["asked"]


def test_existing_project_checks_cli_installer_permissions_before_adc_authentication(
    monkeypatch,
    capsys,
):

    events = []
    project_client = object()

    monkeypatch.setattr(
        setup_target,
        "_gcloud_project_client",
        lambda account: events.append(("cli-token", account)) or project_client,
    )
    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        lambda project_id, **kwargs: events.append(
            ("permissions", project_id, kwargs.get("client"))
        ),
    )
    monkeypatch.setattr(
        credentials,
        "_ensure_adc_principal",
        lambda *args, **kwargs: pytest.fail(
            "CLI authority preflight must not read or authenticate ADC"
        ),
    )

    assert setup_target._preflight_operator_authority(
        "installer@example.test",
        "project-1",
    ) is project_client
    assert events == [
        ("cli-token", "installer@example.test"),
        ("permissions", "project-1", project_client),
    ]
    assert "gcloud CLI installer access is ready" in capsys.readouterr().out

    def reject_permissions(*args, **kwargs):
        raise RuntimeError("missing required permission")

    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        reject_permissions,
    )
    with pytest.raises(RuntimeError, match="before ADC authentication") as error:
        setup_target._preflight_operator_authority(
            "installer@example.test",
            "project-1",
            client=project_client,
        )
    assert "Application Default Credentials were not changed" in str(error.value)
    assert "missing required permission" in str(error.value)


def test_gcloud_project_client_uses_selected_cli_account_without_adc(monkeypatch):
    from google.cloud import resourcemanager_v3
    from google.oauth2 import credentials as oauth_credentials
    from installer import utils

    events = []
    project_client = object()
    credential = object()

    monkeypatch.setattr(utils, "install_if_missing", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, **kwargs: events.append(
            ("gcloud", command, kwargs)
        )
        or completed_process(command, stdout="short-lived-token\n"),
    )
    monkeypatch.setattr(
        oauth_credentials,
        "Credentials",
        lambda *, token: events.append(("credential", token)) or credential,
    )
    monkeypatch.setattr(
        resourcemanager_v3,
        "ProjectsClient",
        lambda *, credentials: events.append(("client", credentials))
        or project_client,
    )

    assert setup_target._gcloud_project_client(
        "installer@example.test"
    ) is project_client
    assert events == [
        (
            "gcloud",
            ["auth", "print-access-token", "installer@example.test"],
            {"check": False, "timeout": 60},
        ),
        ("credential", "short-lived-token"),
        ("client", credential),
    ]

    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, **kwargs: completed_process(
            command,
            returncode=1,
            stderr="expired login",
        ),
    )
    with pytest.raises(RuntimeError, match=r"setup\.sh auth"):
        setup_target._gcloud_project_client("installer@example.test")


def test_update_config_sets_application_version_from_package(monkeypatch, generation_reload_isolation):
    import config
    from config import constants
    from installer import create_config

    email = {"version": 1, "aliases": {"ai": "ai", "ask": "ask"}}
    settings = types.SimpleNamespace(
        APP={"VERSION": "1.0", "AI_EMAIL_CONFIG": email},
        NODE={"version": "2.0"},
    )
    calls = []

    monkeypatch.setattr(config, "SETTINGS", settings)
    monkeypatch.setattr(constants, "DEFAULT_GOOGLE_SIGNIN_ENABLED", True)
    def fake_set_default_config():
        calls.append(("defaults", settings.APP["VERSION"]))
        settings.APP.setdefault("AGENT_ACCESS_ENABLED", False)

    monkeypatch.setattr(create_config, "_set_default_config", fake_set_default_config)

    assert create_config.update_config() == "2.0"
    assert settings.APP["VERSION"] == "2.0"
    assert "BUILD_ID" not in settings.APP
    assert settings.APP["AGENT_ACCESS_ENABLED"] is False
    assert settings.APP["GOOGLE_SIGNIN_ENABLED"] is True
    assert calls == [("defaults", "2.0")]
    assert settings.APP["AI_EMAIL_CONFIG"] is email
    assert email == {"version": 1, "aliases": {"ai": "ai", "ask": "ask"}}


def test_build_app_settings_refreshes_agent_access_defaults(monkeypatch, tmp_path):
    _use_isolated_app_dir(monkeypatch, tmp_path)

    from config import constants
    from installer import create_config

    settings = types.SimpleNamespace(
        APP={
            "VERSION": "1.0",
            "GIBBERISH": "existing-gibberish",
            "SECRET_KEY": "existing-secret",
            "AGENT_ACCESS_ENABLED": True,
            "AGENT_ACCESS_EMAIL": "",
            "AGENT_ACCESS_NAME": "Review Agent",
            "AGENT_ACCESS_CODE": "",
            # Legacy settings are removed during update rather than retained as
            # an inert deployment-wide feature gate.
            "EXTERNAL_AGENT_API_ENABLED": True,
            "REMOTE_MCP": {"enabled": True},
        },
        GCLOUD_CONFIG={
            "NAME": "project-1",
            "PROJECT": "project-1",
            "ACCOUNT": "owner@example.com",
        },
        NODE={"version": "2.0"},
    )
    token_calls = []

    monkeypatch.setitem(
        sys.modules,
        "config",
        types.SimpleNamespace(SETTINGS=settings, constants=constants),
    )
    monkeypatch.setattr(
        create_config.secrets,
        "token_urlsafe",
        lambda length: token_calls.append(length) or "generated-agent-code",
    )

    create_config._build_app_settings()

    assert settings.APP["AGENT_ACCESS_ENABLED"] is True
    assert settings.APP["AGENT_ACCESS_EMAIL"] == constants.DEFAULT_AGENT_ACCESS_EMAIL
    assert settings.APP["AGENT_ACCESS_NAME"] == "Review Agent"
    assert settings.APP["AGENT_ACCESS_CODE"] == "generated-agent-code"
    assert "EXTERNAL_AGENT_API_ENABLED" not in settings.APP
    assert "REMOTE_MCP" not in settings.APP
    assert settings.APP["AI_ENABLED"] is True
    assert settings.APP["AI_MODEL"] == constants.DEFAULT_AI_MODEL
    assert settings.APP["AI_UTILITY_MODEL"] == constants.DEFAULT_UTILITY_AI_MODEL
    assert settings.APP["AI_IMAGE_MODEL"] == constants.DEFAULT_AI_IMAGE_MODEL
    assert settings.APP["SOURCE_URL"] == constants.DEFAULT_SOURCE_URL
    assert settings.APP["SENTRY_TRACES_SAMPLE_RATE"] == 1.0
    assert settings.APP["SENTRY_PROFILE_SESSION_SAMPLE_RATE"] == 1.0
    assert settings.APP["REDIS_TLS"] is False
    assert settings.APP["VERSION"] == "2.0"
    assert settings.APP["INSTALLER_EMAIL"] == "owner@example.com"
    assert settings.APP["DEPLOYER_EMAIL"] == "owner@example.com"
    assert settings.APP["APP_ENGINE_LOCATION"] == "us-central"
    assert settings.APP["RESOURCE_REGION"] == "us-central1"
    assert settings.APP["RUNTIME_SERVICE_ACCOUNT_EMAIL"] == (
        "project-1@project-1.iam.gserviceaccount.com"
    )
    assert settings.APP["INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL"] == (
        "project-1@project-1.iam.gserviceaccount.com"
    )
    assert "AI_OBSERVABILITY" not in settings.APP
    assert "AI_OBSERVABILITY" not in constants.REQUIRED_APPLICATION_SETTINGS
    assert "EXTERNAL_AGENT_API_ENABLED" not in constants.REQUIRED_APPLICATION_SETTINGS
    assert token_calls == [32]

    settings.APP.update(
        {
            "AGENT_ACCESS_ENABLED": True,
            "AGENT_ACCESS_EMAIL": "changed@example.com",
            "AGENT_ACCESS_NAME": "Changed Agent",
            "AGENT_ACCESS_CODE": "changed-code",
            # A stale value introduced by an older settings file is removed on
            # every rebuild, regardless of its former value.
            "EXTERNAL_AGENT_API_ENABLED": False,
            "AI_ENABLED": False,
            "AI_UTILITY_MODEL": "custom-utility-model",
            "AI_IMAGE_MODEL": "custom-image-model",
            "AI_OBSERVABILITY": True,
            "SENTRY_TRACES_SAMPLE_RATE": 0.25,
            "SENTRY_PROFILE_SESSION_SAMPLE_RATE": 0.5,
            "SOURCE_URL": "https://example.test/custom-source",
            "REDIS_TLS": True,
            "REDIS_CA_CERT": "config/files/redis_ca.pem",
        }
    )
    token_calls.clear()

    create_config._build_app_settings()

    assert settings.APP["AGENT_ACCESS_EMAIL"] == "changed@example.com"
    assert settings.APP["AI_ENABLED"] is False
    assert settings.APP["AGENT_ACCESS_NAME"] == "Changed Agent"
    assert settings.APP["AGENT_ACCESS_CODE"] == "changed-code"
    assert "EXTERNAL_AGENT_API_ENABLED" not in settings.APP
    assert settings.APP["AI_UTILITY_MODEL"] == "custom-utility-model"
    assert settings.APP["AI_IMAGE_MODEL"] == "custom-image-model"
    assert settings.APP["AI_OBSERVABILITY"] is True
    assert settings.APP["SENTRY_TRACES_SAMPLE_RATE"] == 0.25
    assert settings.APP["SENTRY_PROFILE_SESSION_SAMPLE_RATE"] == 0.5
    assert settings.APP["SOURCE_URL"] == "https://example.test/custom-source"
    assert settings.APP["REDIS_TLS"] is True
    assert settings.APP["REDIS_CA_CERT"] == "config/files/redis_ca.pem"
    assert token_calls == []


def test_setup_config_status_save_and_gcloud_login_helpers(monkeypatch, tmp_path):
    app_dir = tmp_path
    _use_isolated_app_dir(monkeypatch, app_dir)

    from installer import config_file_status

    (app_dir / "lagniappe.yaml").write_text("runtime: python315\n")
    config_dir = app_dir / "config" / "files"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "lagniappe_dev.yaml").write_text("gcloud_config: {}\n")

    assert config_file_status() == {
        "APP_YAML": True,
        "DEV_YAML": True,
        "APP_SETTINGS_YAML": False,
    }

    (config_dir / "lagniappe_settings.yaml").write_text("APP_NAME: Demo\n")
    assert config_file_status()["APP_SETTINGS_YAML"] is True

    assert (
        credentials._adc_login_command("configured@example.com", "project-1")
        == credentials.format_command(
            [
                credentials.GCLOUD_CLI,
                "auth",
                "application-default",
                "login",
                "configured@example.com",
                "--project=project-1",
                "--scopes=openid,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/cloud-platform",
            ]
        )
    )
    assert (
        credentials._adc_login_command(
            "configured@example.com",
            "project-1",
            force=True,
        )
        == credentials.format_command(
            [
                credentials.GCLOUD_CLI,
                "auth",
                "application-default",
                "login",
                "--project=project-1",
                "--scopes=openid,https://www.googleapis.com/auth/userinfo.email,https://www.googleapis.com/auth/cloud-platform",
            ]
        )
    )
    assert "sqlservice.login" not in credentials._adc_login_command(
        "configured@example.com",
        "project-1",
    )

    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, check=False: completed_process(
            command, returncode=1, stderr="permission denied"
        ),
    )

    command = ["config", "get-value", "account"]
    assert setup_target._gcloud_debug_value(command) == {
        "state": setup_target.GCLOUD_VALUE_ERROR,
        "value": None,
        "error": "permission denied",
        "command": command,
    }

    monkeypatch.setattr(
        setup_target,
        "run_gcloud_command",
        lambda command, check=False: completed_process(command, stdout="(unset)\n"),
    )
    assert setup_target._gcloud_debug_value(command) == {
        "state": setup_target.GCLOUD_VALUE_UNSET,
        "value": None,
        "error": None,
        "command": command,
    }


def test_verify_installation_is_read_only_and_activation_is_explicit(monkeypatch):
    from installer import verify

    calls = []

    fake_settings = types.SimpleNamespace(
        GCLOUD_CONFIG={
            "NAME": "demo",
            "ACCOUNT": "owner@example.com",
            "PROJECT": "demo-project",
        }
    )

    from installer import commands

    monkeypatch.setattr(commands, "check_gcloud_cli", lambda: None)
    switcher = types.ModuleType("runner.gcloud")
    switcher.config_gcloud = lambda **kwargs: calls.append("activate")
    monkeypatch.setitem(sys.modules, "runner.gcloud", switcher)
    monkeypatch.setitem(
        sys.modules,
        "config",
        types.SimpleNamespace(
            SETTINGS=fake_settings,
            verify_generation_manifest=lambda: calls.append("generation"),
        ),
    )
    deploy = types.ModuleType("runner.deploy")
    deploy.verify_runtime_deploy_surface = lambda: calls.append("deploy-surface")
    monkeypatch.setitem(sys.modules, "runner.deploy", deploy)

    verify.verify_installation()
    assert calls == ["generation", "deploy-surface"]

    verify.activate_installation()
    assert calls == ["generation", "deploy-surface", "activate"]

    calls.clear()
    assert verify.prepare_existing_installation() is True
    assert calls == ["generation", "deploy-surface"]


def test_verify_application_config_reports_missing_areas(monkeypatch, capsys):
    import installer as setup_pkg
    from installer import create_config

    fake_config = types.SimpleNamespace(
        constants=types.SimpleNamespace(
            REQUIRED_APPLICATION_SETTINGS={
                "ADMIN_NAME": "Admin access",
                "ADMIN_EMAIL": "Admin access",
                "SECRET_KEY": "Security",
            }
        ),
        SETTINGS=types.SimpleNamespace(APP={}),
    )

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setitem(sys.modules, "config", fake_config)

    with pytest.raises(SetupError):
        create_config.verify_application_config(upgrade=True)

    output = capsys.readouterr().out

    assert "New features require additional settings" in output
    assert "Missing configuration areas: Admin access, Security" in output
    assert "preserving the current configuration" in output
    assert "ADMIN_EMAIL" not in output
    assert "SECRET_KEY" not in output


@pytest.mark.parametrize(
    "upgrade,policy,answers,expected_policy,expect_mcp",
    [
        (True, {}, ["y", "y", "cwright-mcp", "n"], {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": True}, True),
        (True, {}, ["y", "n", "n"], {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": False}, False),
        (True, {}, ["n", "n"], {"AI_ENABLED": False, "EXTERNAL_AI_ENABLED": False}, False),
        (True, {}, ["n", "y", "cwright-mcp"], {"AI_ENABLED": False, "EXTERNAL_AI_ENABLED": True}, True),
        (True, {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": False}, [], {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": False}, False),
        (True, {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": True, "MCP_NAME": "saved-mcp"}, [], {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": True}, True),
        (True, {"AI_ENABLED": False, "EXTERNAL_AI_ENABLED": True, "MCP_NAME": "saved-mcp"}, [], {"AI_ENABLED": False, "EXTERNAL_AI_ENABLED": True}, True),
        (True, {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": True}, ["cwright-mcp"], {"AI_ENABLED": True, "EXTERNAL_AI_ENABLED": True}, True),
        (False, {}, [], {}, False),
    ],
    ids=[
        "enable-mcp",
        "decline-mcp",
        "disable-both",
        "external-only",
        "saved-disabled",
        "saved-enabled",
        "saved-external-only",
        "missing-name",
        "ordinary-update",
    ],
)
def test_upgrade_collects_missing_ai_choices(
    monkeypatch, upgrade, policy, answers, expected_policy, expect_mcp,
):
    import config
    import installer as setup_pkg
    from installer import create_config, mcp, optional

    saved = []
    settings = types.SimpleNamespace(APP={**policy, "AI_MODEL": "saved-model"})
    settings.save = lambda: saved.append(dict(settings.APP))
    monkeypatch.setattr(config, "SETTINGS", settings)
    monkeypatch.setattr(config.constants, "REQUIRED_APPLICATION_SETTINGS", {})
    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setattr(optional, "FORMATTER", _fake_formatter())
    prompts = []
    responses = iter(answers)

    def answer(prompt):
        prompts.append(" ".join(prompt.split()))
        return next(responses)

    monkeypatch.setattr("builtins.input", answer)

    assert create_config.verify_application_config(upgrade=upgrade)
    assert {
        key: settings.APP[key]
        for key in ("AI_ENABLED", "EXTERNAL_AI_ENABLED")
        if key in settings.APP
    } == expected_policy
    assert mcp.requested(settings.APP) is expect_mcp
    assert settings.APP["AI_MODEL"] == "saved-model"
    assert bool(saved) is bool(answers)
    assert len(prompts) == len(answers)
    if expect_mcp:
        assert settings.APP["MCP_NAME"] == policy.get("MCP_NAME", "cwright-mcp")
    if answers:
        if "EXTERNAL_AI_ENABLED" not in policy:
            assert prompts[0] == "? Enable AI features [Y/n]"
            assert prompts[1] == "? Enable external API and MCP access [y/N]"
        else:
            assert prompts[0] == "? MCP connection name (lagniappe-mcp)"
        assert saved[-1] == settings.APP
        prompts.clear()
        saved.clear()
        assert create_config.verify_application_config(upgrade=True)
        assert prompts == []
        assert saved == []


def test_verify_application_config_requires_google_client_only_when_enabled(
    monkeypatch,
    capsys,
):
    import installer as setup_pkg
    from installer import create_config

    settings = types.SimpleNamespace(APP={"GOOGLE_SIGNIN_ENABLED": False})
    fake_config = types.SimpleNamespace(
        constants=types.SimpleNamespace(
            REQUIRED_APPLICATION_SETTINGS={
                "GOOGLE_SIGNIN_ENABLED": "Authentication",
            }
        ),
        SETTINGS=settings,
    )
    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setitem(sys.modules, "config", fake_config)

    assert create_config.verify_application_config()

    settings.APP["GOOGLE_SIGNIN_ENABLED"] = True
    with pytest.raises(SetupError):
        create_config.verify_application_config()
    assert "Missing configuration areas: Authentication" in capsys.readouterr().out

    settings.APP["GOOGLE_CLIENT_ID"] = "1234-web.apps.googleusercontent.com"
    assert create_config.verify_application_config()


def test_verify_application_config_rejects_keyless_identity_mismatch(
    monkeypatch,
    capsys,
):
    import installer as setup_pkg
    from installer import create_config

    fake_config = types.SimpleNamespace(
        constants=types.SimpleNamespace(
            REQUIRED_APPLICATION_SETTINGS={
                "GOOGLE_CLOUD_PROJECT": "Google Cloud project",
                "RUNTIME_SERVICE_ACCOUNT_EMAIL": "Google Cloud runtime identity",
                "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": (
                    "Internal request identity"
                ),
            }
        ),
        SETTINGS=types.SimpleNamespace(
            APP={
                "GOOGLE_CLOUD_PROJECT": "project-1",
                "RUNTIME_SERVICE_ACCOUNT_EMAIL": (
                    "runtime@wrong-project.iam.gserviceaccount.com"
                ),
                "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": (
                    "other@wrong-project.iam.gserviceaccount.com"
                ),
            }
        ),
    )
    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setitem(sys.modules, "config", fake_config)

    with pytest.raises(SetupError):
        create_config.verify_application_config()

    assert "Google Cloud keyless identity" in capsys.readouterr().out


def test_verify_application_config_reports_invalid_redis_tls(monkeypatch, capsys):
    import installer as setup_pkg
    from installer import create_config

    class FakeTLSConfigurationError(ValueError):
        pass

    fake_config = types.ModuleType("config")
    fake_config.__path__ = ["config"]
    fake_config.constants = types.SimpleNamespace(
        REQUIRED_APPLICATION_SETTINGS={"REDIS_TLS": "Redis"}
    )
    fake_config.SETTINGS = types.SimpleNamespace(
        APP={
            "REDIS_TLS": True,
            "REDIS_CA_CERT": "config/files/missing.pem",
        }
    )
    fake_redis = types.ModuleType("config.redis")
    fake_redis.RedisTLSConfigurationError = FakeTLSConfigurationError
    fake_redis.redis_client_kwargs = lambda settings: (_ for _ in ()).throw(
        FakeTLSConfigurationError("missing CA")
    )

    monkeypatch.setattr(setup_pkg, "FORMATTER", _fake_formatter())
    monkeypatch.setitem(sys.modules, "config", fake_config)
    monkeypatch.setitem(sys.modules, "config.redis", fake_redis)

    with pytest.raises(SetupError):
        create_config.verify_application_config(upgrade=True)

    output = capsys.readouterr().out
    assert "Missing configuration areas: Redis transport security" in output


@pytest.mark.parametrize("scaling", ["automatic", "basic"])
def test_config_builders_preserve_inputs_and_generate_independent_documents(scaling, monkeypatch):
    from config import constants
    from installer import config_builders
    from runner import deploy

    monkeypatch.setattr(deploy, "SETTINGS", object())

    app = {
        "APP_NAME": "Independent App",
        "DEPLOY_SCALING_TYPE": scaling,
        "DEPLOY_INSTANCE_CLASS": "F2" if scaling == "automatic" else "B2",
        "SITE_IMAGE_VERSION": 7,
        "SECRET_KEY": "saved-secret",
        "GIBBERISH": None,
        "AGENT_ACCESS_CODE": "saved-code",
        "AI_ENABLED": False,
    }
    gcloud = {"NAME": "independent", "ACCOUNT": "owner@example.test", "PROJECT": "project-1"}
    deployment = {"custom": "preserved"}
    dev, test = {"SERVER_PORT": 9001}, {"PREFIX": "custom-test"}
    indexes = {"custom": "preserved"}
    manifest = {
        "name": "Previous Installation",
        "short_name": "Previous",
        "icons": [{"src": "/icon.png?v=2"}],
    }
    inputs = copy.deepcopy((app, gcloud, deployment, dev, test, indexes, manifest))
    templates = copy.deepcopy((constants.APP_HANDLERS, constants.INDEX_YAML, constants.MANIFEST))

    built_app = config_builders.build_app_settings(
        app, gcloud, version="9.9.9", secret_defaults={}
    )
    built_app, built_deploy = config_builders.build_deploy_yaml(built_app, deployment)
    built_dev, built_test = config_builders.build_dev_yaml(dev, test)
    built_indexes = config_builders.build_index_yaml(indexes)
    built_manifest = config_builders.build_manifest(built_app, manifest)

    assert built_app["VERSION"] == "9.9.9"
    assert built_app["SECRET_KEY"] == "saved-secret"
    assert built_app["GIBBERISH"] is None
    assert built_app["AGENT_ACCESS_CODE"] == "saved-code"
    assert built_app["AI_ENABLED"] is False
    assert built_deploy["service_account"] == "independent@project-1.iam.gserviceaccount.com"
    assert built_deploy["custom"] == "preserved"
    assert "automatic_scaling" in built_deploy
    assert "basic_scaling" not in built_deploy
    assert built_deploy["instance_class"] == "F2"
    assert built_deploy["automatic_scaling"]["min_instances"] == "0"
    assert "DEPLOY_WORKER_COUNT" not in built_app
    assert "DEPLOY_IDLE_TIMEOUT" not in built_app
    assert "--worker-class gthread -w 2 --threads 4" in built_deploy["entrypoint"]
    urls = [handler["url"] for handler in built_deploy["handlers"]]
    assert urls.index("/pdfjs/wasm/(.*\\.js)$") < urls.index("/(.*\\.m?js)$")
    assert built_dev["SERVER_PORT"] == 9001
    assert built_test["PREFIX"] == "custom-test"
    assert built_indexes["custom"] == "preserved"
    assert built_app["APP_NAME"] == "Independent App"
    assert built_manifest["name"] == "Independent App"
    assert built_manifest["short_name"] == "Independent App"
    assert built_manifest["icons"] == [{"src": "/icon.png?v=7"}]
    assert (app, gcloud, deployment, dev, test, indexes, manifest) == inputs
    assert config_builders.build_manifest(built_app, manifest) == built_manifest

    built_deploy["handlers"][0]["url"] = "changed"
    built_indexes["indexes"].append({"kind": "Changed"})
    built_manifest["icons"][0]["src"] = "changed"
    assert templates == (constants.APP_HANDLERS, constants.INDEX_YAML, constants.MANIFEST)
    assert (app, gcloud, deployment, dev, test, indexes, manifest) == inputs


def test_update_config_refreshes_preloaded_builders_and_current_settings(
    monkeypatch, tmp_path, generation_reload_isolation
):
    _use_isolated_app_dir(monkeypatch, tmp_path)
    import config
    from installer import config_builders, create_config
    from runner import deploy

    config.SETTINGS.APP.update({"APP_NAME": "Refreshed App"})
    config.SETTINGS.NODE["version"] = "9.9.9"
    config.SETTINGS.GCLOUD_CONFIG.update(
        {"NAME": "refreshed", "ACCOUNT": "owner@example.test", "PROJECT": "project-1"}
    )
    app = config.SETTINGS.APP
    monkeypatch.setattr(
        config_builders, "build_app_settings",
        lambda *args, **kwargs: pytest.fail("stale pre-upgrade builder was used"),
    )
    monkeypatch.setattr(deploy, "SETTINGS", object())
    monkeypatch.setattr(
        deploy, "update_manifest",
        lambda: pytest.fail("stale pre-upgrade manifest updater was used"),
    )

    assert create_config.update_config() == "9.9.9"
    assert config.SETTINGS.APP is app
    assert config.File.APP_SETTINGS_YAML.load()["VERSION"] == "9.9.9"
    assert config.SETTINGS.APP["APP_NAME"] == "Refreshed App"
    assert config.SETTINGS.MANIFEST["name"] == "Refreshed App"
    assert config.SETTINGS.MANIFEST["short_name"] == "Refreshed App"


def _configure_adc_quota_test(monkeypatch, spinner):
    # The runner image intentionally does not install the gcloud CLI. These
    # tests exercise the rendered recovery command, not binary discovery.
    monkeypatch.setattr(credentials, "GCLOUD_CLI", "gcloud")

    import installer as setup_pkg

    fake_formatter = types.SimpleNamespace(
        initialize=lambda: types.SimpleNamespace(
            success=lambda message: message,
            info=lambda message: message,
            warning=lambda message, diagnostic=None: message + ("\n" + str(diagnostic) if diagnostic else ""),
            error=lambda message, error=None: message,
            progress=spinner_factory(spinner),
        )
    )
    monkeypatch.setattr(setup_pkg, "FORMATTER", fake_formatter)



def test_adc_authentication_is_kept_only_after_project_permission_confirmation(
    monkeypatch,
    tmp_path,
    capsys,
):
    from installer import create_config

    cloud_sdk_dir = tmp_path / "gcloud"
    cloud_sdk_dir.mkdir()
    adc_path = cloud_sdk_dir / "application_default_credentials.json"
    previous_credentials = '{"principal": "previous@example.com"}\n'
    new_credentials = '{"principal": "selected@example.com"}\n'
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(cloud_sdk_dir))

    def authenticate(command, **kwargs):
        adc_path.write_text(new_credentials, encoding="utf-8")
        return completed_process(command)

    monkeypatch.setattr(credentials.subprocess, "run", authenticate)
    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        lambda project_id, **kwargs: (_ for _ in ()).throw(
            RuntimeError("selected account lacks project permissions")
        ),
    )

    adc_path.write_text(previous_credentials, encoding="utf-8")
    with (
        pytest.raises(RuntimeError, match="lacks project permissions"),
        credentials._adc_auth_transaction() as transaction,
    ):
        credentials._run_adc_login(
            "selected@example.com",
            "selected-project-1",
            transaction=transaction,
        )
        create_config._confirm_operator_permissions("selected-project-1", transaction=transaction)
    assert adc_path.read_text(encoding="utf-8") == previous_credentials
    assert "restored the Application Default Credentials" in capsys.readouterr().out

    adc_path.unlink()
    with (
        pytest.raises(RuntimeError, match="lacks project permissions"),
        credentials._adc_auth_transaction() as transaction,
    ):
        credentials._run_adc_login(
            "selected@example.com",
            "selected-project-1",
            transaction=transaction,
        )
        create_config._confirm_operator_permissions("selected-project-1", transaction=transaction)
    assert not adc_path.exists()
    assert "next setup run will reopen authentication" in capsys.readouterr().out

    monkeypatch.setattr(
        setup_target,
        "_require_operator_permissions",
        lambda project_id, **kwargs: {
            "installer": [],
            "billing": [],
            "deployer": [],
        },
    )
    with credentials._adc_auth_transaction() as transaction:
        credentials._run_adc_login(
            "selected@example.com",
            "selected-project-1",
            transaction=transaction,
        )
        create_config._confirm_operator_permissions("selected-project-1", transaction=transaction)
    assert adc_path.read_text(encoding="utf-8") == new_credentials


def test_installer_adc_defaults_to_repo_local_path_without_touching_global_adc(
    monkeypatch,
    tmp_path,
):
    import os
    import config
    from runner import adc as runner_adc

    global_gcloud = tmp_path / "global-gcloud"
    global_gcloud.mkdir()
    global_adc = global_gcloud / "application_default_credentials.json"
    global_adc.write_text('{"principal": "global@example.com"}\n', encoding="utf-8")
    repo_adc = tmp_path / "repo" / "config" / "files" / "application_default_credentials.json"

    monkeypatch.delenv("CLOUDSDK_CONFIG", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.setattr(config, "repository_adc_path", lambda: repo_adc)
    monkeypatch.setattr(runner_adc, "default_gcloud_config_dir", lambda: global_gcloud)

    assert credentials._adc_credentials_path() == repo_adc

    def fake_login(command, **kwargs):
        temp_config = Path(os.environ["CLOUDSDK_CONFIG"])
        assert temp_config != global_gcloud
        assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ
        (temp_config / "application_default_credentials.json").write_text(
            '{"principal": "selected@example.com"}\n',
            encoding="utf-8",
        )
        return completed_process(command)

    monkeypatch.setattr(credentials.subprocess, "run", fake_login)

    with (
        pytest.raises(SetupCancelled),
        credentials._adc_auth_transaction() as transaction,
    ):
        credentials._run_adc_login(
            "selected@example.com",
            "selected-project-1",
            transaction=transaction,
        )
        assert repo_adc.read_text(encoding="utf-8") == '{"principal": "selected@example.com"}\n'
        assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == str(repo_adc)
        raise SetupCancelled()

    assert not repo_adc.exists()
    assert "GOOGLE_APPLICATION_CREDENTIALS" not in os.environ
    assert global_adc.read_text(encoding="utf-8") == '{"principal": "global@example.com"}\n'

    with credentials._adc_auth_transaction() as transaction:
        credentials._run_adc_login(
            "selected@example.com",
            "selected-project-1",
            transaction=transaction,
        )
        transaction.commit()

    assert repo_adc.read_text(encoding="utf-8") == '{"principal": "selected@example.com"}\n'
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == str(repo_adc)
    assert global_adc.read_text(encoding="utf-8") == '{"principal": "global@example.com"}\n'


@pytest.mark.parametrize("failure", [SetupCancelled, KeyboardInterrupt])
@pytest.mark.parametrize("prior", [False, True])
def test_adc_transaction_rolls_back_uncommitted_interruption(tmp_path, failure, prior):
    path = tmp_path / "adc.json"
    previous = '{"principal":"prior@example.test"}\n'
    if prior:
        path.write_text(previous)
    with (
        pytest.raises(failure),
        credentials._adc_auth_transaction(path) as transaction,
    ):
        transaction.capture()
        path.write_text('{"principal":"unconfirmed@example.test"}')
        # Multiple browser attempts must retain the original snapshot.
        transaction.capture()
        raise failure()
    if prior:
        assert path.read_text() == previous
        if sys.platform != "win32":
            assert path.stat().st_mode & 0o777 == 0o600
    else:
        assert not path.exists()


def test_adc_transaction_rejects_existing_credentials_and_keeps_committed_identity(tmp_path):
    path = tmp_path / "adc.json"
    path.write_text("rejected existing ADC")
    with credentials._adc_auth_transaction(path) as transaction:
        transaction.reject_current()
    assert not path.exists()

    path.write_text("previous ADC")
    with (
        pytest.raises(SetupCancelled),
        credentials._adc_auth_transaction(path) as transaction,
    ):
        transaction.capture()
        path.write_text("confirmed ADC")
        transaction.commit()
        raise SetupCancelled()
    assert path.read_text() == "confirmed ADC"


def test_new_project_forces_transactional_adc_refresh(monkeypatch, tmp_path):
    spinner = SpinnerRecorder()
    _configure_adc_quota_test(monkeypatch, spinner)
    quota_project_command = [
        "auth",
        "application-default",
        "set-quota-project",
        "project-1",
        "--quiet",
    ]
    login_calls = []
    gcloud_calls = []
    delays = []
    quota_results = iter(
        [
            completed_process(
                quota_project_command,
                returncode=1,
                stderr="Project not found or deleted.",
            ),
            completed_process(
                quota_project_command,
                returncode=1,
                stderr="Project not found or deleted.",
            ),
            completed_process(quota_project_command),
        ]
    )

    monkeypatch.setattr(
        credentials,
        "_run_adc_login",
        lambda account, project_id, force=False, **kwargs: login_calls.append(
            (account, project_id, force)
        )
        or completed_process(),
    )
    monkeypatch.setattr(
        credentials,
        "run_gcloud_command",
        lambda command, check=True, timeout=None: (
            gcloud_calls.append((command, timeout)) or next(quota_results)
        ),
    )
    monkeypatch.setattr(credentials.time, "sleep", delays.append)
    monkeypatch.setattr(
        credentials,
        "_adc_identity",
        lambda: {
            "state": "success",
            "principal": "owner@example.com",
            "project": "project-1",
            "quota_project": "project-1",
            "error": None,
        },
    )

    with credentials._adc_auth_transaction(tmp_path / "adc.json") as transaction:
        transaction.refresh_required = True
        assert credentials._set_adc_quota_project(
            _target("project-1"), spinner, transaction=transaction
        )[
            "project"
        ] == "project-1"

    assert login_calls == [("owner@example.com", "project-1", True)]
    assert any(
        message.startswith("A new project was selected")
        for message in spinner.messages
    )
    assert gcloud_calls == [
        (quota_project_command, credentials.ADC_QUOTA_TIMEOUT),
        (quota_project_command, credentials.ADC_QUOTA_TIMEOUT),
        (quota_project_command, credentials.ADC_QUOTA_TIMEOUT),
    ]
    assert delays == [2, 4]


def test_set_application_defaults_refreshes_adc_login_after_quota_failure(monkeypatch, adc_transaction):
    spinner = SpinnerRecorder()
    _configure_adc_quota_test(monkeypatch, spinner)

    quota_project_command = [
        "auth",
        "application-default",
        "set-quota-project",
        "project-1",
        "--quiet",
    ]
    quota_results = iter(
        [
            completed_process(
                quota_project_command,
                returncode=1,
                stderr="quota project mismatch",
            ),
            completed_process(quota_project_command),
        ]
    )
    gcloud_calls = []

    def fake_run_gcloud_command(command, check=True, timeout=None):
        gcloud_calls.append((command, timeout))
        return next(quota_results)

    login_calls = []

    monkeypatch.setattr(credentials, "run_gcloud_command", fake_run_gcloud_command)
    monkeypatch.setattr(
        credentials,
        "_run_adc_login",
        lambda account, project_id, **kwargs: login_calls.append((account, project_id))
        or completed_process(),
    )
    monkeypatch.setattr(
        credentials,
        "_adc_identity",
        lambda: {
            "state": "success",
            "principal": "owner@example.com",
            "project": "project-1",
            "quota_project": "project-1",
            "error": None,
        },
    )

    assert credentials._set_adc_quota_project(
        _target("project-1"), spinner, transaction=adc_transaction
    ) == {
        "state": "success",
        "principal": "owner@example.com",
        "project": "project-1",
        "quota_project": "project-1",
        "error": None,
    }

    assert gcloud_calls == [
        (quota_project_command, credentials.ADC_QUOTA_TIMEOUT),
        (quota_project_command, credentials.ADC_QUOTA_TIMEOUT),
    ]
    assert login_calls == [("owner@example.com", "project-1")]
    assert spinner.fails == []
    assert any(
        message.startswith("ADC is separate") for message in spinner.messages
    )
    assert any("Opening browser" in message for message in spinner.messages)
    assert not any(
        "Failed to set ADC quota project" in message for message in spinner.messages
    )
    assert not any("quota project mismatch" in message for message in spinner.messages)
    messages = " ".join(" ".join(spinner.messages).split())
    assert (
        "gcloud auth application-default login owner@example.com --project=project-1 "
        "--scopes=openid,https://www.googleapis.com/auth/userinfo.email,"
        "https://www.googleapis.com/auth/cloud-platform"
        in messages
    )


def test_set_application_defaults_exits_when_adc_login_refresh_fails(monkeypatch, adc_transaction):
    spinner = SpinnerRecorder()
    _configure_adc_quota_test(monkeypatch, spinner)

    monkeypatch.setattr(
        credentials,
        "run_gcloud_command",
        lambda command, check=True, timeout=None: completed_process(
            command, returncode=1, stderr="quota project mismatch"
        ),
    )
    monkeypatch.setattr(
        credentials,
        "_run_adc_login",
        lambda account, project_id, **kwargs: completed_process(
            returncode=1, stderr="browser auth cancelled"
        ),
    )
    with pytest.raises(SetupError) as error:
        credentials._set_adc_quota_project(
            _target("project-1"), spinner, transaction=adc_transaction
        )

    assert len(spinner.fails) == 1
    assert any(
        message.startswith("ADC is separate") for message in spinner.messages
    )
    assert not any(
        "Failed to set ADC quota project" in message for message in spinner.messages
    )
    assert not any("quota project mismatch" in message for message in spinner.messages)
    assert not any(
        "browser auth cancelled" in message for message in spinner.messages
    )
    assert any("Opening browser" in message for message in spinner.messages)
    assert any("ADC login did not complete" in message for message in spinner.messages)
    assert commands.GOOGLE_CLOUD_TERMS_URL in error.value.repair_action
    assert "owner@example.com" in error.value.repair_action
    messages = " ".join(" ".join(spinner.messages).split())
    assert (
        "gcloud auth application-default login owner@example.com --project=project-1 "
        "--scopes=openid,https://www.googleapis.com/auth/userinfo.email,"
        "https://www.googleapis.com/auth/cloud-platform"
        in messages
    )


def test_gcloud_switcher_exports_project_for_child_processes(monkeypatch):
    import os
    import config
    from runner import gcloud as switcher

    calls = []
    shared_configuration = {"account": "owner@example.com", "project": "project-1"}
    monkeypatch.setattr(
        config,
        "SETTINGS",
        types.SimpleNamespace(
            GCLOUD_CONFIG={
                "NAME": "lagniappe",
                "ACCOUNT": "owner@example.com",
                "PROJECT": "project-1",
            }
        ),
    )
    monkeypatch.setattr(switcher, "get_active_configuration", lambda: "lagniappe")
    monkeypatch.setattr(
        switcher,
        "get_configuration_value",
        lambda key, configuration=None: shared_configuration[key],
    )
    monkeypatch.setattr(
        switcher,
        "check_account_authentication",
        lambda account: calls.append(("auth", account)),
    )
    monkeypatch.setattr(
        switcher,
        "list_configurations",
        lambda: [{"name": "lagniappe"}],
    )
    monkeypatch.setattr(
        switcher,
        "ensure_configuration_properties",
        lambda *args: calls.append(("ensure", args)),
    )
    monkeypatch.setattr(
        switcher,
        "activate_configuration",
        lambda name: calls.append(("activate", name)),
    )

    for key in [
        "CLOUDSDK_CORE_ACCOUNT",
        "CLOUDSDK_CORE_PROJECT",
        "CLOUDSDK_ACTIVE_CONFIG_NAME",
        "GOOGLE_CLOUD_PROJECT",
        "GCLOUD_PROJECT",
        "GOOGLE_CLOUD_QUOTA_PROJECT",
    ]:
        monkeypatch.delenv(key, raising=False)

    switcher.config_gcloud()

    assert calls == [
        ("auth", "owner@example.com"),
        ("ensure", ("lagniappe", "owner@example.com", "project-1")),
    ]
    assert os.environ["CLOUDSDK_ACTIVE_CONFIG_NAME"] == "lagniappe"
    assert os.environ["GOOGLE_CLOUD_PROJECT"] == "project-1"
    assert os.environ["GCLOUD_PROJECT"] == "project-1"
    assert os.environ["GOOGLE_CLOUD_QUOTA_PROJECT"] == "project-1"

    # A different checkout switches the same named configuration after startup.
    # Children must retain the verified operator, not follow the changed file.
    shared_configuration.update(account="other@example.com", project="other-project")
    import subprocess
    result = subprocess.run(
        [sys.executable, "-c", "import os, json; print(json.dumps([os.environ['CLOUDSDK_CORE_ACCOUNT'], os.environ['CLOUDSDK_CORE_PROJECT']]))"],
        capture_output=True, text=True, check=True,
    )
    assert json.loads(result.stdout) == ["owner@example.com", "project-1"]


def test_incomplete_saved_gcloud_config_fails_before_provider_access(monkeypatch):
    import config
    from runner import gcloud as switcher

    monkeypatch.setattr(config, "SETTINGS", types.SimpleNamespace(GCLOUD_CONFIG={"NAME": "lagniappe"}))
    monkeypatch.setattr(switcher, "get_active_configuration", lambda: pytest.fail("unexpected provider access"))
    with pytest.raises(RuntimeError, match="name, account, and project"):
        switcher.config_gcloud()
