"""Tooling smoke tests for load-bearing config surfaces."""

import ast
import copy
from dataclasses import FrozenInstanceError
import importlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import types

import pytest
import yaml

from runner import context as runner_context

pytestmark = pytest.mark.tooling


@pytest.fixture
def settings_config(monkeypatch, tmp_path):
    """Exercise the real package against disposable files, including reloads."""
    original_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    for name in original_modules:
        sys.modules.pop(name)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(tmp_path))
    try:
        yield importlib.import_module("config")
    finally:
        for name in list(sys.modules):
            if name == "config" or name.startswith("config."):
                sys.modules.pop(name)
        sys.modules.update(original_modules)


@pytest.fixture
def saved_projection_settings(settings_config):
    config = settings_config
    config.File.APP_SETTINGS_YAML.save(
        {
            "APP_NAME": "Saved app",
            "GOOGLE_CLOUD_PROJECT": "project-1",
            "PREFIX": "",
            "SERVER_NAME": "production.example.test",
            "SERVER_PORT": "443",
            "ANALYTICS": False,
            "AI_OBSERVABILITY": False,
            "AGENT_ACCESS_ENABLED": False,
            "PUBLIC_MANUAL": False,
            "EXPERIMENTS_ENABLED": True,
            "EXPERIMENTS_EXECUTION_ENABLED": True,
            "EXPERIMENTS_DIAGNOSTICS": "summary",
            "NESTED": {"items": [{"label": "saved"}]},
        }
    )
    config.File.DEV_YAML.save(
        {
            "gcloud_config": {"PROJECT": "project-1"},
            "dev_settings": {"SERVER_NAME": "127.0.0.1", "SERVER_PORT": "5050"},
            "test_settings": {"SERVER_NAME": "127.0.0.1", "SERVER_PORT": "5000"},
        }
    )
    return config


def test_runtime_settings_own_nested_values_and_return_independent_copies(
    settings_config,
):
    config = settings_config
    source = {"TOKEN": "secret-value", "NESTED": {"items": [{"enabled": True}]}}
    snapshot = config.RuntimeSettings(config.Environment.PRODUCTION, source)
    source["NESTED"]["items"][0]["enabled"] = False

    assert snapshot.values["NESTED"]["items"][0]["enabled"] is True
    with pytest.raises(TypeError):
        snapshot.values["TOKEN"] = "changed"
    with pytest.raises(TypeError):
        snapshot.values["NESTED"]["items"][0]["enabled"] = False
    with pytest.raises(AttributeError):
        snapshot.values["NESTED"]["items"].append({})
    with pytest.raises(FrozenInstanceError):
        snapshot.environment = config.Environment.TESTING
    assert "secret-value" not in repr(snapshot)

    copied = snapshot.as_dict()
    assert isinstance(copied["NESTED"]["items"], list)
    copied["NESTED"]["items"][0]["enabled"] = False
    copied["NESTED"]["items"].append({"enabled": False})
    assert snapshot.as_dict() == {
        "TOKEN": "secret-value",
        "NESTED": {"items": [{"enabled": True}]},
    }


def test_settings_drafts_own_documents_and_preserve_internal_aliases(
    saved_projection_settings,
):
    config = saved_projection_settings
    first, second = config.SettingsDraft(), config.Settings()
    assert config.Settings is config.SettingsDraft
    original = copy.deepcopy(second.APP)
    first.APP["NESTED"]["items"][0]["label"] = "changed"
    first.DEV_CONFIG["SERVER_PORT"] = "9000"
    first.GCLOUD_CONFIG["PROJECT"] = "changed-project"
    assert original == second.APP
    assert second.DEV_CONFIG["SERVER_PORT"] == "5050"
    assert second.GCLOUD_CONFIG["PROJECT"] == "project-1"
    for name in (
        "APP",
        "DEV",
        "DEPLOY",
        "NODE",
        "INDEX",
        "MANIFEST",
        "BROWSER_PROTOCOL",
    ):
        assert getattr(first, name) is not getattr(second, name)
    assert first.DEV_CONFIG is first.DEV["dev_settings"]
    assert first.TEST_CONFIG is first.DEV["test_settings"]
    assert first.GCLOUD_CONFIG is first.DEV["gcloud_config"]


def test_runtime_loading_is_independent_of_drafts_and_generated_documents(
    saved_projection_settings, monkeypatch
):
    config = saved_projection_settings
    config.File.DEV_YAML.value.write_text("[invalid YAML", encoding="utf-8")
    config.File.APP_YAML.value.write_text("[invalid YAML", encoding="utf-8")
    real_load = config.File.load

    def production_load(file_ref):
        assert file_ref is config.File.APP_SETTINGS_YAML
        return real_load(file_ref)

    monkeypatch.setattr(config.File, "load", production_load)
    monkeypatch.setattr(
        config,
        "SettingsDraft",
        lambda: pytest.fail("runtime constructed an installer draft"),
    )
    snapshot = config.load_runtime_settings(config.Environment.PRODUCTION)
    assert snapshot.as_dict()["APP_NAME"] == "Saved app"
    assert config._settings_draft is None
    config.File.APP_SETTINGS_YAML.save({"APP_NAME": "New saved app"})
    assert snapshot.as_dict()["APP_NAME"] == "Saved app"
    assert config.load_runtime_settings(config.Environment.PRODUCTION).as_dict() == {
        "APP_NAME": "New saved app"
    }


@pytest.mark.parametrize(
    "environment,port,analytics",
    [
        ("production", 443, False),
        ("development", "5050", False),
        ("testing", "5000", True),
    ],
)
def test_runtime_and_draft_projections_preserve_environment_precedence(
    saved_projection_settings, environment, port, analytics
):
    config = saved_projection_settings
    environment = config.Environment(environment)
    draft = config.SettingsDraft()
    snapshot = config.load_runtime_settings(environment)
    projected = snapshot.as_dict()
    assert projected == draft.snapshot(environment).as_dict()
    assert projected["SERVER_PORT"] == port
    assert projected["ANALYTICS"] is analytics
    if environment == config.Environment.TESTING:
        assert projected["BASE_URL"] == "http://127.0.0.1:5000"
        assert projected["AI_OBSERVABILITY"] is True
        assert projected["AGENT_ACCESS_ENABLED"] is True
        assert projected["PUBLIC_MANUAL"] is True
        assert projected["EXPERIMENTS_ENABLED"] is False
        assert projected["EXPERIMENTS_EXECUTION_ENABLED"] is False
        assert projected["EXPERIMENTS_DIAGNOSTICS"] == "off"
        assert (
            projected["AGENT_ACCESS_EMAIL"]
            == config.constants.DEFAULT_AGENT_ACCESS_EMAIL
        )
        assert (
            projected["AGENT_ACCESS_NAME"] == config.constants.DEFAULT_AGENT_ACCESS_NAME
        )
        assert (
            projected["AGENT_ACCESS_CODE"]
            == config.constants.DEFAULT_AGENT_ACCESS_TEST_CODE
        )
        draft.TEST_CONFIG.update(
            {
                "ANALYTICS": False,
                "AI_OBSERVABILITY": False,
                "AGENT_ACCESS_ENABLED": False,
                "PUBLIC_MANUAL": False,
                "AGENT_ACCESS_CODE": "explicit-code",
                "EXPERIMENTS_ENABLED": True,
                "EXPERIMENTS_EXECUTION_ENABLED": True,
                "EXPERIMENTS_DIAGNOSTICS": "trace",
            }
        )
        draft.save(config.File.DEV_YAML)
        updated = config.load_runtime_settings(environment).as_dict()
        assert updated == draft.snapshot(environment).as_dict()
        for key in (
            "ANALYTICS",
            "AI_OBSERVABILITY",
            "AGENT_ACCESS_ENABLED",
            "PUBLIC_MANUAL",
        ):
            assert updated[key] is False
        assert updated["AGENT_ACCESS_CODE"] == "explicit-code"
        assert updated["EXPERIMENTS_ENABLED"] is True
        assert updated["EXPERIMENTS_EXECUTION_ENABLED"] is True
        assert updated["EXPERIMENTS_DIAGNOSTICS"] == "trace"
    else:
        assert projected["EXPERIMENTS_ENABLED"] is True
        assert projected["EXPERIMENTS_EXECUTION_ENABLED"] is True
        assert projected["EXPERIMENTS_DIAGNOSTICS"] == "summary"


def test_draft_projections_observe_edits_without_saving_or_aliasing(
    saved_projection_settings, monkeypatch
):
    config = saved_projection_settings
    draft = config.SettingsDraft()
    old_snapshot = draft.snapshot(config.Environment.TESTING)
    old_dev = draft.dev_config
    monkeypatch.setattr(
        config.File, "load", lambda *args: pytest.fail("draft read from disk")
    )
    monkeypatch.setattr(
        config.File, "save", lambda *args: pytest.fail("draft wrote to disk")
    )
    draft.APP["APP_NAME"] = "Draft app"
    draft.APP["NESTED"]["items"][0]["label"] = "draft"
    draft.DEV_CONFIG["SERVER_PORT"] = "9000"
    draft.TEST_CONFIG.update({"SERVER_PORT": "9001", "AI_OBSERVABILITY": False})
    assert draft.app_config["APP_NAME"] == "Draft app"
    assert draft.dev_config["APP_NAME"] == "Draft app"
    assert draft.dev_config["SERVER_PORT"] == "9000"
    assert draft.test_config["APP_NAME"] == "Draft app"
    assert draft.test_config["BASE_URL"] == "http://127.0.0.1:9001"
    assert draft.test_config["AI_OBSERVABILITY"] is False
    assert old_snapshot.as_dict()["NESTED"]["items"][0]["label"] == "saved"
    assert old_dev["SERVER_PORT"] == "5050"
    for projected in (draft.app_config, draft.dev_config, draft.test_config):
        projected["NESTED"]["items"].clear()
    assert draft.APP["NESTED"]["items"] == [{"label": "draft"}]


def test_draft_save_preserves_identity_and_publishes_only_selected_files(
    saved_projection_settings, monkeypatch
):
    config = saved_projection_settings
    draft = config.SettingsDraft()
    app, dev, test = draft.APP, draft.DEV_CONFIG, draft.TEST_CONFIG
    snapshot = config.load_runtime_settings(config.Environment.PRODUCTION)
    draft.APP["APP_NAME"] = "Changed app"
    draft.DEV_CONFIG["SERVER_PORT"] = "9000"
    assert draft.save(config.File.DEV_YAML) == ("DEV_YAML",)
    assert draft.save(config.File.DEV_YAML) == ()
    assert config.File.APP_SETTINGS_YAML.load()["APP_NAME"] == "Saved app"
    assert config.File.DEV_YAML.load()["dev_settings"]["SERVER_PORT"] == "9000"
    assert draft.save(config.File.APP_SETTINGS_YAML) == ("APP_SETTINGS_YAML",)
    assert (
        config.load_runtime_settings(config.Environment.PRODUCTION).as_dict()[
            "APP_NAME"
        ]
        == "Changed app"
    )
    assert snapshot.as_dict()["APP_NAME"] == "Saved app"
    assert draft.APP is app and draft.DEV_CONFIG is dev and draft.TEST_CONFIG is test
    with pytest.raises(ValueError, match="Unsupported generated file"):
        draft.save(config.File.BROWSER_PROTOCOL_JSON)

    draft.APP["APP_NAME"] = "Unpublished app"

    def fail_replace(*args):
        raise OSError("forced publication failure")

    monkeypatch.setattr(config.os, "replace", fail_replace)
    with pytest.raises(OSError, match="forced publication failure"):
        draft.save(config.File.APP_SETTINGS_YAML)
    assert config.File.APP_SETTINGS_YAML.load()["APP_NAME"] == "Changed app"
    assert draft.APP["APP_NAME"] == "Unpublished app"


def test_saved_settings_reader_preserves_raw_values_without_loading_a_draft(
    settings_config, monkeypatch
):
    config = settings_config
    config.File.APP_SETTINGS_YAML.value.write_text(
        'BUILD_ID: old\nAI_ENABLED: "True"\nPORT: "6379"\nAUTH: \'{"enabled":true}\'\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(
        config,
        "SettingsDraft",
        lambda: pytest.fail("export constructed an installer draft"),
    )
    assert config.read_saved_app_settings() == {
        "AI_ENABLED": "True",
        "PORT": "6379",
        "AUTH": '{"enabled":true}',
    }
    config.File.APP_SETTINGS_YAML.value.write_text(
        "APP_NAME: Updated\n", encoding="utf-8"
    )
    assert config.read_saved_app_settings() == {"APP_NAME": "Updated"}
    assert config._settings_draft is None


def test_settings_singleton_is_lazy_and_reloads_saved_documents(
    saved_projection_settings,
):
    config = saved_projection_settings
    assert config._settings_draft is None
    with pytest.raises(AttributeError):
        _ = config.unknown_setting_attribute
    first = config.SETTINGS
    assert first is config.SETTINGS
    assert first.APP["APP_NAME"] == "Saved app"
    config.File.APP_SETTINGS_YAML.save({"APP_NAME": "After upgrade"})
    config.SETTINGS = first  # Old source generations eagerly bound this name.
    config = importlib.reload(config)
    assert config._settings_draft is None
    assert config.SETTINGS is not first
    assert config.SETTINGS.APP == {"APP_NAME": "After upgrade"}
    assert first.APP["APP_NAME"] == "Saved app"


def test_hosted_runtime_projection_preserves_validated_overrides(
    saved_projection_settings, monkeypatch
):
    config = saved_projection_settings
    base_url = "https://e2e-abcdef1234567890-dot-e2e-dot-project-1.uc.r.appspot.com"
    environment = {
        "LAGNIAPPE_HOSTED_E2E": "true",
        "LAGNIAPPE_HOSTED_E2E_ROLE": "runner",
        "LAGNIAPPE_HOSTED_E2E_BASE_URL": base_url,
        "LAGNIAPPE_HOSTED_E2E_PREFIX": "test-",
        "LAGNIAPPE_HOSTED_E2E_RUNTIME_SERVICE_ACCOUNT_EMAIL": "runner@project-1.iam.gserviceaccount.com",
        "LAGNIAPPE_HOSTED_E2E_VERSION": "e2e-abcdef1234567890",
        "LAGNIAPPE_HOSTED_E2E_SOURCE": "a" * 40,
        "LAGNIAPPE_HOSTED_E2E_BUILD_ID": "b1234567",
        "LAGNIAPPE_HOSTED_E2E_SERVICE": "e2e",
        "LAGNIAPPE_HOSTED_E2E_CALLER_EMAIL": "runner@project-1.iam.gserviceaccount.com",
        "LAGNIAPPE_HOSTED_E2E_JOB": "lagniappe-e2e",
        "CLOUD_RUN_JOB": "lagniappe-e2e",
    }
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    draft = config.SettingsDraft()
    draft.TEST_CONFIG.update(
        {"BASE_URL": "http://ignored.test", "ADMIN_EMAIL": "ignored@example.test"}
    )
    draft.save(config.File.DEV_YAML)
    projected = config.load_runtime_settings(config.Environment.TESTING).as_dict()
    assert projected == draft.test_config
    assert projected["BASE_URL"] == base_url
    assert projected["SERVER_PORT"] == "443"
    assert projected["PREFIX"] == "test-"
    assert projected["ADMIN_EMAIL"] == "admin@test.com"
    assert (
        projected["RUNTIME_SERVICE_ACCOUNT_EMAIL"]
        == "runner@project-1.iam.gserviceaccount.com"
    )
    assert projected["HOSTED_E2E_BUILD_ID"] == "b1234567"
    assert projected["EXPERIMENTS_ENABLED"] is False
    assert projected["EXPERIMENTS_EXECUTION_ENABLED"] is False
    assert projected["EXPERIMENTS_DIAGNOSTICS"] == "off"
    monkeypatch.setenv(
        "LAGNIAPPE_HOSTED_E2E_RUNTIME_SERVICE_ACCOUNT_EMAIL",
        "runner@wrong.iam.gserviceaccount.com",
    )
    with pytest.raises(RuntimeError, match="runtime identity"):
        config.load_runtime_settings(config.Environment.TESTING)
    with pytest.raises(RuntimeError, match="runtime identity"):
        draft.snapshot(config.Environment.TESTING)


def _load_recovery_module(monkeypatch):
    """Load recovery contracts without executing runtime config file reads."""
    config_path = Path(__file__).resolve().parents[2] / "config"
    config_package = types.ModuleType("config")
    config_package.__path__ = [str(config_path)]
    monkeypatch.setitem(sys.modules, "config", config_package)
    monkeypatch.delitem(sys.modules, "config.recovery", raising=False)
    return importlib.import_module("config.recovery")


def test_atomic_config_write_preserves_valid_file_and_restricts_secrets(
    monkeypatch,
    tmp_path,
):
    import config

    target = tmp_path / "lagniappe_settings.yaml"
    target.write_text("APP_NAME: Existing\n", encoding="utf-8")

    with pytest.raises(ValueError, match="empty"):
        config._atomic_write_text(target, "", owner_only=True)
    assert target.read_text(encoding="utf-8") == "APP_NAME: Existing\n"

    original_replace = config.os.replace
    monkeypatch.setattr(
        config.os,
        "replace",
        lambda source, destination: (_ for _ in ()).throw(
            OSError("forced replace failure")
        ),
    )
    with pytest.raises(OSError, match="forced"):
        config._atomic_write_text(
            target,
            "APP_NAME: Replacement\n",
            owner_only=True,
        )
    assert target.read_text(encoding="utf-8") == "APP_NAME: Existing\n"
    assert not list(tmp_path.glob(".lagniappe_settings.yaml.*.tmp"))

    monkeypatch.setattr(config.os, "replace", original_replace)
    assert config._atomic_write_text(
        target,
        "APP_NAME: Replacement\n",
        owner_only=True,
    )
    assert target.read_bytes() == b"APP_NAME: Replacement\n"
    if config.os.name != "nt":
        assert target.stat().st_mode & 0o777 == 0o600


def test_generation_manifest_tracks_constants_and_required_outputs(
    monkeypatch,
    tmp_path,
):
    import config

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    first = app_dir / "first.yaml"
    second = app_dir / "second.json"
    constants = app_dir / "config" / "constants.py"
    constants.parent.mkdir()
    first.write_text("name: one\n", encoding="utf-8")
    second.write_text('{"name": "two"}\n', encoding="utf-8")
    constants.write_text(
        'BUILD_ID = "b1111111"\nINDEX_YAML = {"indexes": []}\n',
        encoding="utf-8",
    )

    class Ref:
        def __init__(self, value):
            self.value = value

        def exists(self):
            return self.value.exists()

    stored = {}

    class ManifestRef:
        def save(self, payload):
            stored.clear()
            stored.update(payload)
            return True

        def load(self):
            return dict(stored)

    monkeypatch.setattr(config, "APP_DIR", app_dir)
    monkeypatch.setattr(config, "GENERATION_FILES", (Ref(first), Ref(second)))
    monkeypatch.setattr(config, "GENERATION_SOURCE_FILE", constants)
    monkeypatch.setattr(
        config,
        "File",
        types.SimpleNamespace(GENERATION_JSON=ManifestRef()),
    )

    assert config.write_generation_manifest()
    assert config.verify_generation_manifest()

    first.write_text("name: locally changed\n", encoding="utf-8")
    assert config.verify_generation_manifest()

    constants.write_text(
        'BUILD_ID = "b2222222"\nINDEX_YAML = {"indexes": []}\n',
        encoding="utf-8",
    )
    assert config.verify_generation_manifest()

    constants.write_text(
        'BUILD_ID = "b2222222"\nINDEX_YAML = {"indexes": [{"kind": "new"}]}\n',
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="different constants generation"):
        config.verify_generation_manifest()

    constants.write_text(
        'BUILD_ID = "b1111111"\nINDEX_YAML = {"indexes": []}\n',
        encoding="utf-8",
    )
    second.write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="missing or empty"):
        config.verify_generation_manifest()


def test_gcloudignore_uploads_only_canonical_runtime_config():
    ignore = (Path(__file__).resolve().parents[2] / ".gcloudignore").read_text(
        encoding="utf-8"
    )

    assert "/config/files/*" in ignore
    assert "!/config/files/lagniappe_settings.yaml" in ignore
    assert "!/config/files/redis_ca.pem" in ignore
    assert "/archives/" in ignore.splitlines()
    assert "/installer/" in ignore
    assert "/runner/" in ignore
    assert "/mcp/" in ignore
    assert "/testing/" in ignore
    assert "/setup/" not in ignore
    assert "**/gha-creds-*.json" in ignore
    for local_only in (
        "lagniappe_dev.yaml",
        "lagniappe_generation.json",
        "google_oauth_credentials.json",
        "recovery",
        ".tmp",
        ".backup",
    ):
        assert f"!/config/files/{local_only}" not in ignore


def test_google_location_aliases_keep_app_engine_and_regional_resources_distinct():
    from config.locations import (
        normalize_app_engine_location,
        normalize_resource_region,
    )

    assert normalize_app_engine_location("us-central1") == "us-central"
    assert normalize_app_engine_location("us-central") == "us-central"
    assert normalize_resource_region("us-central") == "us-central1"
    assert normalize_resource_region("us-central1") == "us-central1"
    assert normalize_app_engine_location("europe-west1") == "europe-west"
    assert normalize_resource_region("europe-west") == "europe-west1"
    assert normalize_app_engine_location("asia-northeast1") == "asia-northeast1"
    assert normalize_resource_region("asia-northeast1") == "asia-northeast1"


def test_dependency_upgrade_tracks_all_requirement_files():
    from runner import upgrade

    assert [path.as_posix() for path in upgrade.REQUIREMENTS_PATHS] == [
        "requirements-installer.txt",
        "requirements.txt",
        "requirements-dev.txt",
        "build/font-requirements.txt",
    ]


def test_dependency_upgrade_resolves_and_rewrites_all_requirement_files(
    monkeypatch,
    tmp_path,
):
    from runner import upgrade
    from runner.upgrade import python_packages

    setup_requirements = tmp_path / "requirements-installer.txt"
    runtime_requirements = tmp_path / "requirements.txt"
    dev_requirements = tmp_path / "requirements-dev.txt"
    font_requirements = tmp_path / "font-requirements.txt"
    setup_requirements.write_text("yaspin==3.4.0\n", encoding="utf-8")
    runtime_requirements.write_text("flask==3.1.2\n", encoding="utf-8")
    dev_requirements.write_text("ruff==0.15.21\n", encoding="utf-8")
    font_requirements.write_text("fonttools==4.59.2\n", encoding="utf-8")

    requirement_paths = (
        setup_requirements,
        runtime_requirements,
        dev_requirements,
        font_requirements,
    )
    monkeypatch.setattr(python_packages, "REQUIREMENTS_PATHS", requirement_paths)
    monkeypatch.setattr(
        python_packages,
        "collect_pip_installed_versions",
        lambda packages, report: {},
    )

    commands = []

    def resolve(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(python_packages, "run_command", resolve)

    report = upgrade.UpgradeReport()
    assert upgrade.upgrade_pip_packages(report)
    assert commands == [
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--upgrade",
            "--upgrade-strategy",
            "only-if-needed",
            "yaspin",
            "flask",
            "ruff",
            "fonttools",
        ]
    ]

    freeze = "\n".join(["yaspin==3.5.0", "Flask==3.1.3", "ruff==0.15.22", "fonttools==4.60.2"])
    monkeypatch.setattr(
        python_packages,
        "run_command",
        lambda command, **kwargs: subprocess.CompletedProcess(
            command,
            0,
            f"{freeze}\n",
            "",
        ),
    )

    assert upgrade.update_requirements_files(report)
    assert setup_requirements.read_text(encoding="utf-8") == "yaspin==3.5.0\n"
    assert runtime_requirements.read_text(encoding="utf-8") == "flask==3.1.3\n"
    assert dev_requirements.read_text(encoding="utf-8") == "ruff==0.15.22\n"
    assert font_requirements.read_text(encoding="utf-8") == "fonttools==4.60.2\n"


def test_dependency_upgrade_report_includes_setup_pins(capsys):
    from runner import upgrade

    report = upgrade.UpgradeReport()
    report.add_change(
        "pip",
        "yaspin",
        "3.4.0",
        "3.5.0",
        "requirements-installer.txt",
    )
    report.add_change("pip", "fonttools", "4.59.2", "4.60.2", "build/font-requirements.txt")

    markdown = upgrade.render_upgrade_report(report)
    assert "requirements-installer.txt Pins" in markdown
    assert "build/font-requirements.txt Pins" in markdown
    assert "yaspin" in markdown

    report_path = Path("reports/upgrade-test.md")
    upgrade.print_upgrade_summary(report, True, report_path)
    output = capsys.readouterr().out
    assert "pip packages" in output
    assert "yaspin" in output
    assert str(report_path) in output


def test_dependency_upgrade_updates_node_version_pin(monkeypatch, tmp_path):
    from runner import upgrade
    from runner.upgrade import node

    responses = iter(
        [
            subprocess.CompletedProcess(["node", "--version"], 0, "v24.11.0\n", ""),
            subprocess.CompletedProcess(["which", "n"], 0, "/usr/local/bin/n\n", ""),
            subprocess.CompletedProcess(["sudo", "n", "lts"], 0, "", ""),
            subprocess.CompletedProcess(["node", "--version"], 0, "v26.5.0\n", ""),
        ]
    )
    pin_path = tmp_path / ".nvmrc"
    (tmp_path / "package.json").write_text(json.dumps({"engines": {"node": ">=24.0.0"}, "name": "example"}))
    (tmp_path / "package-lock.json").write_text(json.dumps({"packages": {"": {"engines": {"node": ">=24.0.0"}}}}))
    docker_path = tmp_path / upgrade.NODE_DOCKERFILE_PATH
    docker_path.parent.mkdir(parents=True)
    docker_path.write_text("FROM node:24-bookworm-slim@sha256:" + "a" * 64 + " AS node-runtime\n")
    image = "node:26.5.0-bookworm-slim@sha256:" + "b" * 64
    monkeypatch.setattr(node, "resolve_node_image", lambda version: image)
    original_update_pin = upgrade.update_node_version_pin

    monkeypatch.setattr(upgrade.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(node, "run_command", lambda *args, **kwargs: next(responses))
    monkeypatch.setattr(
        node,
        "update_node_version_pin",
        lambda version, report: original_update_pin(version, report, pin_path),
    )

    report = upgrade.UpgradeReport()
    assert upgrade.upgrade_node(report)
    assert pin_path.read_text(encoding="utf-8") == "26.5.0\n"
    assert json.loads((tmp_path / "package.json").read_text())["engines"]["node"] == ">=26.5.0"
    assert json.loads((tmp_path / "package-lock.json").read_text())["packages"][""]["engines"]["node"] == ">=26.5.0"
    assert docker_path.read_text() == f"FROM {image} AS node-runtime\n"
    assert any(
        change.name == "Node.js pin" and change.after == "26.5.0"
        for change in report.changes
    )


def test_python_config_package_resolves_expected_repo_files(monkeypatch, tmp_path):
    app_dir = tmp_path / "demo-app"
    config_files_dir = app_dir / "config" / "files"
    config_files_dir.mkdir(parents=True)

    (app_dir / "main.py").write_text("")
    (app_dir / "package.json").write_text("{}")
    (app_dir / "index.yaml").write_text("indexes: []\n")
    (app_dir / "lagniappe.yaml").write_text("runtime: python315\n")
    (config_files_dir / "lagniappe_settings.yaml").write_text(
        yaml.safe_dump(
            {
                "APP_NAME": "Demo",
                "GIBBERISH": "secret",
                "AI_MODEL": "gemini-test",
                "AI_UTILITY_MODEL": "gemini-lite-test",
                "AI_IMAGE_MODEL": "imagen-test",
                "BUILD_ID": "stale-local-build",
                "FIREBASE_CONFIG": '{"apiKey": "demo"}',
                "AI_ENABLED": "True",
                "EXTERNAL_AI_ENABLED": "False",
                "REDIS_PORT": "6379",
                "AUTH_EMAIL_CONFIG": {"senderEmail": "owner@example.com"},
            }
        )
    )
    (config_files_dir / "lagniappe_dev.yaml").write_text(
        yaml.safe_dump(
            {
                "gcloud_config": {
                    "NAME": "demo",
                    "ACCOUNT": "owner@example.com",
                    "PROJECT": "project-1",
                },
                "dev_settings": {
                    "SERVER_NAME": "127.0.0.1",
                    "SERVER_PORT": "5050",
                },
                "test_settings": {
                    "SERVER_NAME": "127.0.0.1",
                    "SERVER_PORT": "5000",
                    "PREFIX": "test-",
                },
            }
        )
    )

    original_config_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    for name in list(original_config_modules):
        sys.modules.pop(name, None)

    # Repository upgrades reload config after replacing the checkout, while an
    # old-generation runner.testing module may still be cached by Python.
    stale_testing = types.ModuleType("runner.testing")
    monkeypatch.setitem(sys.modules, "runner.testing", stale_testing)

    def restore_config_modules():
        for name in [
            name
            for name in sys.modules
            if name == "config" or name.startswith("config.")
        ]:
            sys.modules.pop(name, None)
        sys.modules.update(original_config_modules)

    monkeypatch.setattr(runner_context, "REPOSITORY_ROOT", app_dir)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(app_dir))
    monkeypatch.chdir(app_dir)
    monkeypatch.setenv("FLASK_ENV", "testing")
    # monkeypatch.setenv("LAGNIAPPE_GCLOUD_CONFIGURED", "demo")

    try:
        from config import APP_DIR, Directory, Environment, File, SETTINGS, constants

        assert sys.modules["runner.testing"] is stale_testing
        assert app_dir == APP_DIR
        assert Directory.CONFIG.value == config_files_dir
        assert Environment.TESTING.value == "testing"
        assert SETTINGS.APP["AI_ENABLED"] is True
        assert SETTINGS.APP["EXTERNAL_AI_ENABLED"] is False
        assert SETTINGS.APP["REDIS_PORT"] == 6379
        assert SETTINGS.APP["FIREBASE_CONFIG"] == {"apiKey": "demo"}
        assert SETTINGS.APP["AUTH_EMAIL_CONFIG"] == {
            "senderEmail": "owner@example.com"
        }

        for file_ref in [
            File.APP_YAML,
            File.DEV_YAML,
            File.APP_SETTINGS_YAML,
            File.INDEX_YAML,
            File.PACKAGE_JSON,
        ]:
            assert file_ref.exists(), file_ref.name

        assert SETTINGS.test_config["BASE_URL"].startswith("http://")
        assert SETTINGS.test_config["AGENT_ACCESS_ENABLED"] is True
        assert SETTINGS.test_config["ANALYTICS"] is True
        assert SETTINGS.test_config["AI_OBSERVABILITY"] is True
        assert SETTINGS.test_config["PUBLIC_MANUAL"] is True
        assert "BUILD_ID" not in SETTINGS.app_config
        assert "BUILD_ID" not in SETTINGS.app_settings
        assert (
            SETTINGS.test_config["AGENT_ACCESS_CODE"]
            == constants.DEFAULT_AGENT_ACCESS_TEST_CODE
        )
        assert (
            SETTINGS.test_config["AGENT_ACCESS_EMAIL"]
            == constants.DEFAULT_AGENT_ACCESS_EMAIL
        )
        assert (
            SETTINGS.test_config["AGENT_ACCESS_NAME"]
            == constants.DEFAULT_AGENT_ACCESS_NAME
        )
        assert SETTINGS.GCLOUD_CONFIG["NAME"] == "demo"
        assert SETTINGS.GCLOUD_CONFIG["PROJECT"] == "project-1"
        assert SETTINGS.dev_config["SERVER_PORT"] == "5050"

        SETTINGS.TEST_CONFIG.update(
            {
                "AGENT_ACCESS_ENABLED": False,
                "AGENT_ACCESS_CODE": "custom-test-code",
                "AI_OBSERVABILITY": False,
            }
        )
        assert SETTINGS.test_config["AGENT_ACCESS_ENABLED"] is False
        assert SETTINGS.test_config["AGENT_ACCESS_CODE"] == "custom-test-code"
        assert SETTINGS.test_config["AI_OBSERVABILITY"] is False

        SETTINGS.APP["BUILD_ID"] = "stale-local-build"
        File.APP_SETTINGS_YAML.save(SETTINGS.APP)
        saved_settings = yaml.safe_load(
            (config_files_dir / "lagniappe_settings.yaml").read_text()
        )
        assert "BUILD_ID" not in saved_settings
    finally:
        restore_config_modules()


def test_app_engine_chunk_handler_uses_immutable_cache_before_general_js():
    constants_path = Path(__file__).resolve().parents[2] / "config" / "constants.py"
    spec = importlib.util.spec_from_file_location(
        "lagniappe_constants_under_test",
        constants_path,
    )
    constants = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(constants)

    handlers = constants.APP_HANDLERS
    css_handler = next(
        handler for handler in handlers if handler.get("url") == "/(.*\\.css)$"
    )
    chunk_index = next(
        index
        for index, handler in enumerate(handlers)
        if handler.get("url") == "/chunks/(.*\\.js)$"
    )
    general_js_index = next(
        index
        for index, handler in enumerate(handlers)
        if handler.get("url") == "/(.*\\.m?js)$"
    )
    chunk_handler = handlers[chunk_index]

    assert css_handler["mime_type"] == "text/css; charset=utf-8"
    assert chunk_index < general_js_index
    assert chunk_handler["http_headers"]["Cache-Control"] == (
        "public, max-age=31536000, immutable"
    )
    assert "expiration" not in chunk_handler
    font_handler = next(
        handler for handler in handlers if handler.get("url") == "/fonts/(.*\\.woff2)"
    )
    general_js_handler = handlers[general_js_index]
    sw_index = next(
        index
        for index, handler in enumerate(handlers)
        if handler.get("url") == "/sw.js"
    )
    assert font_handler["http_headers"]["Cache-Control"] == (
        "public, max-age=31536000, immutable"
    )
    assert general_js_handler["http_headers"]["Cache-Control"] == (
        "public, max-age=31536000, immutable"
    )
    assert sw_index < general_js_index
    assert handlers[sw_index]["http_headers"]["Cache-Control"] == "no-cache"


def test_app_engine_pdfjs_wasm_handlers_precede_general_js():
    constants_path = Path(__file__).resolve().parents[2] / "config" / "constants.py"
    spec = importlib.util.spec_from_file_location(
        "lagniappe_constants_under_test",
        constants_path,
    )
    constants = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(constants)

    handlers = constants.APP_HANDLERS
    wasm_handler = next(
        handler
        for handler in handlers
        if handler.get("url") == "/pdfjs/wasm/(.*\\.wasm)$"
    )
    pdfjs_index = next(
        index
        for index, handler in enumerate(handlers)
        if handler.get("url") == "/pdfjs/wasm/(.*\\.js)$"
    )
    general_js_index = next(
        index
        for index, handler in enumerate(handlers)
        if handler.get("url") == "/(.*\\.m?js)$"
    )
    general_js_handler = handlers[general_js_index]

    pdfjs_js_handler = handlers[pdfjs_index]
    assert wasm_handler["mime_type"] == "application/wasm"
    assert wasm_handler["http_headers"]["Cache-Control"] == "no-cache"
    assert wasm_handler["expiration"] == "0s"
    assert pdfjs_js_handler["http_headers"]["Cache-Control"] == "no-cache"
    assert pdfjs_js_handler["expiration"] == "0s"
    assert pdfjs_index < general_js_index
    assert general_js_handler["mime_type"] == "text/javascript"
    assert re.fullmatch(general_js_handler["url"], "/pdf.worker.min.mjs")
    assert re.fullmatch(
        general_js_handler["upload"],
        "lagniappe/web/static/pdf.worker.min.mjs",
    )


def test_app_engine_dynamic_handler_allowlist_covers_registered_routes():
    repository_root = Path(__file__).resolve().parents[2]
    constants_path = repository_root / "config" / "constants.py"
    spec = importlib.util.spec_from_file_location(
        "lagniappe_constants_under_test",
        constants_path,
    )
    constants = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(constants)

    blueprint_tree = ast.parse(
        (repository_root / "lagniappe/web/start/blueprints.py").read_text()
    )
    registration_assignment = next(
        node
        for node in blueprint_tree.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == "BLUEPRINT_REGISTRATIONS"
            for target in node.targets
        )
    )
    registration_calls = registration_assignment.value.elts
    registrations = {
        call.args[0].value: (
            call.args[1].value
            if len(call.args) > 1 and isinstance(call.args[1], ast.Constant)
            else None
        )
        for call in registration_calls
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "BlueprintRegistration"
        and call.args
        and isinstance(call.args[0], ast.Constant)
    }
    assert len(registrations) == len(registration_calls)
    blueprint_prefixes = {
        prefix.removeprefix("/").split("/", 1)[0]
        for prefix in registrations.values()
        if prefix is not None
    }
    assert blueprint_prefixes == set(constants.APP_BLUEPRINT_ROUTE_PREFIXES)
    unprefixed_blueprints = {
        binding for binding, prefix in registrations.items() if prefix is None
    }
    assert unprefixed_blueprints == {"home"}

    root_prefixes = set()
    has_root_route = False
    for route_path in sorted(
        (repository_root / "lagniappe/web/routes/home").glob("*.py")
    ):
        route_tree = ast.parse(route_path.read_text())
        for node in ast.walk(route_tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and isinstance(decorator.func.value, ast.Name)
                    and decorator.func.value.id == "home"
                    and decorator.func.attr == "route"
                    and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                ):
                    continue
                route = decorator.args[0].value
                if route == "/":
                    has_root_route = True
                else:
                    root_prefixes.add(route.removeprefix("/").split("/", 1)[0])

    main_tree = ast.parse((repository_root / "main.py").read_text())
    root_prefixes.update(
        node.args[0].value.removeprefix("/").split("/", 1)[0]
        for node in ast.walk(main_tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "app"
        and node.func.attr == "route"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    )
    assert has_root_route
    assert root_prefixes == set(constants.APP_ROOT_ROUTE_PREFIXES)

    script_urls = [
        handler["url"]
        for handler in constants.APP_HANDLERS
        if handler.get("script") == "auto"
    ]
    assert script_urls == [
        *(
            f"/{prefix}(/.*)?$"
            for prefix in (
                *constants.APP_BLUEPRINT_ROUTE_PREFIXES,
                *constants.APP_ROOT_ROUTE_PREFIXES,
            )
        ),
        "/$",
    ]
    assert constants.APP_HANDLERS[-1] == {
        "url": "/(.*)$",
        "mime_type": "text/html; charset=utf-8",
        "secure": "always",
        "static_files": "lagniappe/web/static/404.html",
        "upload": "lagniappe/web/static/404.html",
        "expiration": "0s",
        "http_headers": {
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
        },
    }
    assert not (
        repository_root / "app_engine_404" / "handler-anchor.txt"
    ).exists()
    static_404_page = repository_root / "lagniappe/web/static/404.html"
    assert static_404_page.is_file()
    assert "That page was not found on this server." in static_404_page.read_text()


def test_runtime_deploy_surface_flags_ignored_local_imports_and_missing_requirements(
    monkeypatch, tmp_path
):
    app_dir = tmp_path / "demo-app"
    config_files_dir = app_dir / "config" / "files"
    installer_dir = app_dir / "installer"
    runner_dir = app_dir / "runner"
    routes_dir = app_dir / "lagniappe" / "web" / "routes"
    testing_route_dir = routes_dir / "testing"
    config_files_dir.mkdir(parents=True)
    installer_dir.mkdir()
    runner_dir.mkdir()
    testing_route_dir.mkdir(parents=True)

    (app_dir / "main.py").write_text(
        "\n".join(
            [
                "import json",
                "import requests",
                "from flask import Flask",
                "from google.cloud import firestore_admin_v1",
                "from installer.deployment import normalize_deployment_settings",
                "from runner.context import REPOSITORY_ROOT",
            ]
        )
    )
    (installer_dir / "__init__.py").write_text("")
    (installer_dir / "deployment.py").write_text("")
    (runner_dir / "__init__.py").write_text("")
    (runner_dir / "context.py").write_text("")
    (routes_dir / "__init__.py").write_text("from .testing import testing\n")
    (testing_route_dir / "__init__.py").write_text("testing = object()\n")
    (app_dir / ".gcloudignore").write_text(
        "installer/\nrunner/\ntesting/\n.gcloudignore\n"
    )
    (app_dir / "requirements.txt").write_text(
        "flask==3.1.3\ngoogle-cloud-firestore==2.28.0\n"
    )
    (app_dir / "package.json").write_text(json.dumps({"version": "1.0"}))
    (app_dir / "index.yaml").write_text("indexes: []\n")
    (app_dir / "lagniappe.yaml").write_text("runtime: python315\n")
    (config_files_dir / "lagniappe_settings.yaml").write_text("{}\n")
    (config_files_dir / "lagniappe_dev.yaml").write_text(
        "gcloud_config: {}\ndev_settings: {}\ntest_settings: {}\n"
    )

    original_config_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    for name in list(original_config_modules):
        sys.modules.pop(name, None)
    original_runner_deploy = sys.modules.pop("runner.deploy", None)

    monkeypatch.setattr(runner_context, "REPOSITORY_ROOT", app_dir)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(app_dir))
    monkeypatch.chdir(app_dir)
    try:
        from runner.deploy import (
            runtime_deploy_surface_issues,
            verify_runtime_deploy_surface,
        )

        issues = runtime_deploy_surface_issues(app_dir)
        assert any("installer.deployment" in issue for issue in issues)
        assert any("runner.context" in issue for issue in issues)
        assert any("lagniappe.web.routes.testing" in issue for issue in issues)
        assert any("lagniappe/web/routes/testing/" in issue for issue in issues)
        assert any("excluded by .gcloudignore" in issue for issue in issues)
        assert any("imports 'requests'" in issue for issue in issues)
        assert not any("imports 'flask'" in issue for issue in issues)
        assert not any("firestore_admin_v1" in issue for issue in issues)

        with pytest.raises(RuntimeError, match="Runtime deploy surface check failed"):
            verify_runtime_deploy_surface(app_dir)

        (app_dir / ".gcloudignore").write_text(
            "/installer/\n/runner/\n/testing/\n.gcloudignore\n"
        )
        issues = runtime_deploy_surface_issues(app_dir)
        assert any("installer.deployment" in issue for issue in issues)
        assert any("runner.context" in issue for issue in issues)
        assert not any("lagniappe.web.routes.testing" in issue for issue in issues)
    finally:
        for name in [
            name
            for name in sys.modules
            if name == "config" or name.startswith("config.")
        ]:
            sys.modules.pop(name, None)
        sys.modules.update(original_config_modules)
        sys.modules.pop("runner.deploy", None)
        # importlib.reload requires the package attribute and module cache to
        # refer to the same module after this isolated deployment import.
        import runner
        if original_runner_deploy is not None:
            sys.modules["runner.deploy"] = original_runner_deploy
            runner.deploy = original_runner_deploy
        else:
            runner.__dict__.pop("deploy", None)

def test_runtime_deploy_surface_flags_stray_virtualenv_without_scanning_site_packages(
    tmp_path,
):
    from runner.deploy import runtime_deploy_surface_issues

    app_dir = tmp_path / "demo-app"
    (app_dir / "venv" / "lib").mkdir(parents=True)
    (app_dir / "venv" / "pyvenv.cfg").write_text("version = 3.15.2\n", encoding="utf-8")
    (app_dir / "venv" / "lib" / "ignored.py").write_text(
        "import nonexistent_ignored_pkg\n", encoding="utf-8"
    )
    (app_dir / "venv-old" / "lib" / "site-packages").mkdir(parents=True)
    (app_dir / "venv-old" / "pyvenv.cfg").write_text(
        "version = 3.14.3\n", encoding="utf-8"
    )
    (app_dir / "venv-old" / "lib" / "site-packages" / "broken.py").write_text(
        "import nonexistent_third_party_pkg\nx = '\\('\ndef bad(:\n",
        encoding="utf-8",
    )
    (app_dir / "main.py").write_text("import json\n", encoding="utf-8")
    (app_dir / ".gcloudignore").write_text("venv/\n.gcloudignore\n", encoding="utf-8")
    (app_dir / "requirements.txt").write_text("", encoding="utf-8")

    issues = runtime_deploy_surface_issues(app_dir)
    assert len(issues) == 1
    assert issues[0].startswith("venv-old/: looks like a Python virtual environment")
    assert "pyvenv.cfg" in issues[0]
    assert not any("nonexistent_third_party_pkg" in issue for issue in issues)
    assert not any("nonexistent_ignored_pkg" in issue for issue in issues)


def test_runtime_upload_boundary_has_no_local_orchestration_imports(settings_config):
    from runner.deploy import runtime_deploy_surface_issues

    assert runtime_deploy_surface_issues(runner_context.REPOSITORY_ROOT) == []

def test_offline_mutation_contracts_check_the_real_registry(monkeypatch):
    root = runner_context.REPOSITORY_ROOT
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(root / "testing/fixtures/offline-runtime"))
    monkeypatch.setenv("FLASK_ENV", "testing")
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    cli = ["run.py", "mutation-contracts", "--check", "--json"]
    result = subprocess.run([sys.executable, *cli], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout
    assert json.loads(result.stdout)["errors"] == []

    # Remove a real persisted relation while leaving the entity class intact.
    # Run the same CLI in the process containing the altered contract registry.
    drift = """
from dataclasses import replace
import runpy
import sys

from lagniappe.core.definitions.mutation_contracts import ENTITY_MUTATION_CONTRACTS

user = ENTITY_MUTATION_CONTRACTS["user"]
ENTITY_MUTATION_CONTRACTS["user"] = replace(
    user, relations=tuple(relation for relation in user.relations if relation.name != "groups")
)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    result = subprocess.run([sys.executable, "-c", drift, *cli], cwd=root, capture_output=True, text=True)
    assert result.returncode == 1, result.stderr or result.stdout
    assert "user is missing persisted relations: groups" in json.loads(result.stdout)["errors"]



def test_recovery_snapshot_is_complete_flat_and_merges_live_settings(monkeypatch):
    recovery = _load_recovery_module(monkeypatch)

    persisted = {
        "CONFIG_KIND": recovery.CONFIG_KIND,
        "CONFIG_SCHEMA_VERSION": str(recovery.CONFIG_SCHEMA_VERSION),
        "APP_NAME": "Custom Name",
        "GOOGLE_CLOUD_PROJECT": "custom-project-1",
        "RUNTIME_SERVICE_ACCOUNT_EMAIL": (
            "runtime@custom-project-1.iam.gserviceaccount.com"
        ),
        "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": (
            "runtime@custom-project-1.iam.gserviceaccount.com"
        ),
        "SENTRY_AUTH_TOKEN": "sentry-secret",
        "DEPLOY_MAX_INSTANCES": "1",
        "AI_MODEL": "persisted-model",
        "BUILD_ID": "generated-build",
        "FIREBASE_CONFIG": {"apiKey": "retired"},
        "REDIS_TLS": False,
    }

    snapshot = recovery.build_recovery_snapshot(
        persisted,
        deployment_settings={
            "DEPLOY_MAX_INSTANCES": "3",
            "version": 8,
            "IGNORED": "not-owned",
        },
        ai_settings={
            "AI_MODEL": "live-model",
            "AI_LOCATION": "global",
            "version": 4,
        },
        public_page_settings={
            "PUBLIC_PAGE_INDEXING": True,
            "version": 2,
            "IGNORED_PUBLIC": "not-owned",
        },
    )

    assert snapshot["APP_NAME"] == "Custom Name"
    assert snapshot["RUNTIME_SERVICE_ACCOUNT_EMAIL"].startswith("runtime@")
    assert snapshot["SENTRY_AUTH_TOKEN"] == "sentry-secret"
    assert snapshot["DEPLOY_MAX_INSTANCES"] == "3"
    assert snapshot["AI_MODEL"] == "live-model"
    assert snapshot["AI_LOCATION"] == "global"
    assert snapshot["PUBLIC_PAGE_INDEXING"] is True
    assert snapshot["CONFIG_KIND"] == recovery.CONFIG_KIND
    assert snapshot["CONFIG_SCHEMA_VERSION"] == recovery.CONFIG_SCHEMA_VERSION
    assert snapshot["GOOGLE_SIGNIN_ENABLED"] is True
    assert snapshot["BOOTSTRAP_ADMIN_EMAIL"] == ""
    assert "BUILD_ID" not in snapshot
    assert "FIREBASE_CONFIG" not in snapshot
    assert "version" not in snapshot
    assert "IGNORED" not in snapshot
    assert "IGNORED_PUBLIC" not in snapshot
    assert persisted["DEPLOY_MAX_INSTANCES"] == "1"


def test_public_page_settings_normalize_boolean_values():
    from config.public_pages import (
        ConfigPublicPageSettingsError,
        normalize_public_page_settings,
    )

    assert normalize_public_page_settings(
        {"PUBLIC_PAGE_INDEXING": "true"}
    ) == {
        "PUBLIC_DIRECTORY_ENABLED": True,
        "PUBLIC_PAGE_INDEXING": True,
        "PUBLIC_FEED_ENABLED": False,
        "PUBLIC_HOME_INTRO": "",
        "PUBLIC_HOME_LINKS": [],
    }
    assert normalize_public_page_settings(
        {"PUBLIC_PAGE_INDEXING": "off"}
    ) == {
        "PUBLIC_DIRECTORY_ENABLED": False,
        "PUBLIC_PAGE_INDEXING": False,
        "PUBLIC_FEED_ENABLED": False,
        "PUBLIC_HOME_INTRO": "",
        "PUBLIC_HOME_LINKS": [],
    }
    assert normalize_public_page_settings(
        {
            "PUBLIC_DIRECTORY_ENABLED": True,
            "PUBLIC_PAGE_INDEXING": False,
            "PUBLIC_FEED_ENABLED": "true",
            "PUBLIC_HOME_INTRO": "  Hello\r\n\r\n\r\nworld  ",
            "PUBLIC_HOME_LINKS": '[{"label":"GitHub","url":"https://github.com/example/repo"},{"label":"Contact","url":"mailto:hi@example.test"},{"label":"Demo","url":"/users/login"},{"label":"","url":""}]',
        }
    ) == {
        "PUBLIC_DIRECTORY_ENABLED": True,
        "PUBLIC_PAGE_INDEXING": False,
        "PUBLIC_FEED_ENABLED": True,
        "PUBLIC_HOME_INTRO": "Hello\n\nworld",
        "PUBLIC_HOME_LINKS": [
            {"label": "GitHub", "url": "https://github.com/example/repo"},
            {"label": "Contact", "url": "mailto:hi@example.test"},
            {"label": "Demo", "url": "/users/login"},
        ],
    }
    with pytest.raises(ConfigPublicPageSettingsError):
        normalize_public_page_settings({"PUBLIC_PAGE_INDEXING": "sometimes"})
    with pytest.raises(ConfigPublicPageSettingsError):
        normalize_public_page_settings({"PUBLIC_HOME_INTRO": "x" * 501})
    with pytest.raises(ConfigPublicPageSettingsError):
        normalize_public_page_settings(
            {"PUBLIC_HOME_LINKS": [{"label": "Bad", "url": "javascript:alert(1)"}]}
        )
    with pytest.raises(ConfigPublicPageSettingsError):
        normalize_public_page_settings(
            {"PUBLIC_HOME_LINKS": [{"label": "No URL", "url": ""}]}
        )
    with pytest.raises(ConfigPublicPageSettingsError):
        normalize_public_page_settings(
            {
                "PUBLIC_HOME_LINKS": [
                    {"label": f"L{i}", "url": f"https://example.test/{i}"}
                    for i in range(5)
                ]
            }
        )


def test_recovery_display_redacts_nested_and_flat_secrets_without_mutation():
    from config import recovery

    settings = {
        "APP_NAME": "Custom Name",
        "SECRET_KEY": "top-secret",
        "SENTRY_DSN": "https://secret@example.test/1",
        "AUTH_EMAIL_CONFIG": {"password": "smtp-secret"},
        "FIREBASE_CONFIG": json.dumps(
            {
                "apiKey": "firebase-secret",
                "projectId": "custom-project-1",
            }
        ),
        "REDIS_CA_PEM": "certificate-data",
    }

    displayed = recovery.redact_settings_for_display(settings)

    assert displayed["APP_NAME"] == "Custom Name"
    assert displayed["SECRET_KEY"] == recovery.REDACTED_VALUE
    assert displayed["SENTRY_DSN"] == recovery.REDACTED_VALUE
    assert displayed["AUTH_EMAIL_CONFIG"]["password"] == recovery.REDACTED_VALUE
    assert "firebase-secret" not in displayed["FIREBASE_CONFIG"]
    assert recovery.REDACTED_VALUE in displayed["FIREBASE_CONFIG"]
    assert displayed["REDIS_CA_PEM"] == recovery.REDACTED_VALUE
    assert settings["SECRET_KEY"] == "top-secret"
    assert settings["AUTH_EMAIL_CONFIG"]["password"] == "smtp-secret"


def _valid_recovery_document():
    from config import recovery

    return {
        "CONFIG_KIND": recovery.CONFIG_KIND,
        "CONFIG_SCHEMA_VERSION": recovery.CONFIG_SCHEMA_VERSION,
        "APP_NAME": "Recovered App",
        "ADMIN_EMAIL": "owner@example.com",
        "GOOGLE_CLOUD_PROJECT": "recovered-project-1",
        "GIBBERISH": "bucket-secret",
        "APP_ENGINE_LOCATION": "us-central",
        "RESOURCE_REGION": "us-central1",
        "OCR_LOCATION": "us",
        "APP_URL": "https://recovered-project-1.us-central1.r.appspot.com",
        "GOOGLE_LOGIN_URI": (
            "https://recovered-project-1.us-central1.r.appspot.com/users/google-signin"
        ),
        "RUNTIME_SERVICE_ACCOUNT_EMAIL": (
            "runtime@recovered-project-1.iam.gserviceaccount.com"
        ),
        "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": (
            "runtime@recovered-project-1.iam.gserviceaccount.com"
        ),
        "FIREBASE_CONFIG": json.dumps(
            {
                "apiKey": "firebase-api-key",
                "projectId": "recovered-project-1",
                "appId": "firebase-app-1",
                "messagingSenderId": "123456789",
                "vapidKey": "firebase-vapid-key",
            }
        ),
        "IDENTITY_PLATFORM_CONFIG": {
            "apiKey": "identity-api-key",
            "projectId": "recovered-project-1",
        },
        "AUTH_EMAIL_CONFIG": {
            "provider": "smtp",
            "service": "Resend",
            "host": "smtp.resend.com",
            "port": 465,
            "security": "ssl",
            "username": "resend",
            "password": "provider-key",
            "senderEmail": "noreply@example.com",
            "senderName": "Recovered App",
        },
        "OCR_PROCESSOR_ID": (
            "projects/recovered-project-1/locations/us/processors/processor-1"
        ),
    }


def test_recovery_document_cross_checks_all_persisted_project_identities():
    from config import recovery

    recovered = recovery.validate_recovery_document(_valid_recovery_document())

    assert recovered["GOOGLE_CLOUD_PROJECT"] == "recovered-project-1"
    assert recovered["CONFIG_SCHEMA_VERSION"] == recovery.CONFIG_SCHEMA_VERSION
    assert recovered["GOOGLE_SIGNIN_ENABLED"] is True
    assert recovered["BOOTSTRAP_ADMIN_EMAIL"] == ""
    assert recovered["RUNTIME_SERVICE_ACCOUNT_EMAIL"].startswith("runtime@")
    assert "FIREBASE_CONFIG" not in recovered
    assert recovered["IDENTITY_PLATFORM_CONFIG"] == {
        "apiKey": "identity-api-key",
        "projectId": "recovered-project-1",
    }
    assert recovered["APP_ENGINE_LOCATION"] == "us-central"
    assert recovered["RESOURCE_REGION"] == "us-central1"
    assert recovered["INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL"] == (
        "runtime@recovered-project-1.iam.gserviceaccount.com"
    )

    custom_domain = _valid_recovery_document()
    custom_domain["CUSTOM_DOMAIN"] = "lagniappe.example.com"
    custom_domain["GOOGLE_LOGIN_URI"] = (
        "https://lagniappe.example.com/users/google-signin"
    )
    assert recovery.validate_recovery_document(custom_domain)

    delegated = _valid_recovery_document()
    delegated["BOOTSTRAP_ADMIN_EMAIL"] = " Installer@Business.Example "
    assert recovery.validate_recovery_document(delegated)[
        "BOOTSTRAP_ADMIN_EMAIL"
    ] == "installer@business.example"

    google_disabled = _valid_recovery_document()
    google_disabled["GOOGLE_SIGNIN_ENABLED"] = False
    assert (
        recovery.validate_recovery_document(google_disabled)[
            "GOOGLE_SIGNIN_ENABLED"
        ]
        is False
    )

    numeric_ocr_parent = _valid_recovery_document()
    numeric_ocr_parent["OCR_PROCESSOR_ID"] = (
        "projects/552322920786/locations/us/processors/processor-1"
    )
    assert recovery.validate_recovery_document(numeric_ocr_parent)


def test_recovery_upgrades_schema_2_and_discards_legacy_messaging_config(monkeypatch):
    recovery = _load_recovery_module(monkeypatch)

    document = _valid_recovery_document()
    document["CONFIG_SCHEMA_VERSION"] = 2

    recovered = recovery.validate_recovery_document(document)

    assert recovered["CONFIG_SCHEMA_VERSION"] == 3
    assert "FIREBASE_CONFIG" not in recovered


@pytest.mark.parametrize(
    ("setting", "message"),
    [
        ("CONFIG_SCHEMA_VERSION", "CONFIG_SCHEMA_VERSION"),
        ("APP_ENGINE_LOCATION", "APP_ENGINE_LOCATION"),
        ("RESOURCE_REGION", "RESOURCE_REGION"),
        ("RUNTIME_SERVICE_ACCOUNT_EMAIL", "RUNTIME_SERVICE_ACCOUNT_EMAIL"),
        (
            "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL",
            "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL",
        ),
        ("IDENTITY_PLATFORM_CONFIG", "IDENTITY_PLATFORM_CONFIG"),
        ("AUTH_EMAIL_CONFIG", "AUTH_EMAIL_CONFIG"),
    ],
)
def test_recovery_requires_complete_current_configuration(setting, message):
    from config import recovery

    document = _valid_recovery_document()
    document.pop(setting)

    with pytest.raises(recovery.RecoveryConfigurationError, match=message):
        recovery.validate_recovery_document(document)


def test_recovery_validates_and_normalizes_auth_email_smtp():
    from config import recovery

    snapshot = _valid_recovery_document()
    snapshot["AUTH_EMAIL_CONFIG"] = {
        "provider": "smtp",
        "service": "Resend",
        "host": "smtp.resend.com",
        "port": "465",
        "security": "SSL",
        "username": "resend",
        "password": "provider-key",
        "senderEmail": "noreply@example.com",
        "senderName": "Recovered App",
    }
    recovered = recovery.validate_recovery_document(snapshot)
    assert recovered["AUTH_EMAIL_CONFIG"]["service"] == "Resend"
    assert recovered["AUTH_EMAIL_CONFIG"]["port"] == 465
    assert recovered["AUTH_EMAIL_CONFIG"]["security"] == "ssl"

    snapshot["AUTH_EMAIL_CONFIG"]["security"] = "plaintext"
    with pytest.raises(recovery.RecoveryConfigurationError, match="AUTH_EMAIL_CONFIG"):
        recovery.validate_recovery_document(snapshot)


def test_recovery_accepts_and_redacts_optional_ai_email_config():
    from config import recovery

    snapshot = _valid_recovery_document()
    snapshot["AI_EMAIL_CONFIG"] = {
        "provider": "resend",
        "enabled": False,
        "domain": "inbound.example.com",
        "resend": {
            "domainId": "domain-1",
            "webhookId": "webhook-1",
            "webhookSecret": "whsec_secret",
            "inboundApiKey": "re_full",
            "sendingApiKey": "re_send",
            "senderEmail": "noreply@example.com",
            "senderName": "Lagniappe",
        },
    }

    recovered = recovery.validate_recovery_document(snapshot)
    displayed = recovery.redact_settings_for_display(recovered)

    assert recovered["AI_EMAIL_CONFIG"]["domain"] == "inbound.example.com"
    assert displayed["AI_EMAIL_CONFIG"]["resend"]["webhookSecret"] == "[REDACTED]"
    assert displayed["AI_EMAIL_CONFIG"]["resend"]["inboundApiKey"] == "[REDACTED]"
    assert displayed["AI_EMAIL_CONFIG"]["resend"]["sendingApiKey"] == "[REDACTED]"


def test_recovery_rejects_current_configuration_identity_mismatch():
    from config import recovery

    cases = [
        (
            lambda value: value.update(CONFIG_KIND="different-kind"),
            "CONFIG_KIND",
        ),
        (
            lambda value: value.update(GOOGLE_CLOUD_PROJECT="ambient-project-1"),
            "RUNTIME_SERVICE_ACCOUNT_EMAIL",
        ),
        (
            lambda value: value.update(
                RUNTIME_SERVICE_ACCOUNT_EMAIL=(
                    "runtime@wrong-project-1.iam.gserviceaccount.com"
                )
            ),
            "RUNTIME_SERVICE_ACCOUNT_EMAIL",
        ),
        (
            lambda value: value.update(
                IDENTITY_PLATFORM_CONFIG={
                    "apiKey": "identity-api-key",
                    "projectId": "wrong-project-1",
                }
            ),
            "IDENTITY_PLATFORM_CONFIG.projectId",
        ),
        (
            lambda value: value.update(APP_URL="https://wrong-project-1.appspot.com"),
            "APP_URL",
        ),
        (
            lambda value: value.update(
                OCR_PROCESSOR_ID=(
                    "projects/wrong-project-1/locations/us/processors/processor-1"
                )
            ),
            "OCR_PROCESSOR_ID",
        ),
        (
            lambda value: value.update(
                INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL=(
                    "other@recovered-project-1.iam.gserviceaccount.com"
                )
            ),
            "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL",
        ),
    ]
    for mutate, message in cases:
        document = _valid_recovery_document()
        mutate(document)

        with pytest.raises(recovery.RecoveryConfigurationError, match=message):
            recovery.validate_recovery_document(document)


def test_recovery_redis_ca_round_trips_through_one_file(monkeypatch, tmp_path):
    from config import recovery

    source_root = tmp_path / "source"
    source_ca = source_root / "config" / "files" / "redis_ca.pem"
    source_ca.parent.mkdir(parents=True)
    source_ca.write_text("-----BEGIN CERTIFICATE-----\nCA\n-----END CERTIFICATE-----\n")

    validated = []

    def validate(path, *, app_dir=None):
        resolved = Path(path)
        if not resolved.is_absolute():
            resolved = Path(app_dir) / resolved
        assert resolved.is_file()
        validated.append(resolved)
        return resolved

    monkeypatch.setattr(recovery, "validate_redis_ca_cert", validate)
    settings = {
        "CONFIG_KIND": recovery.CONFIG_KIND,
        "CONFIG_SCHEMA_VERSION": recovery.CONFIG_SCHEMA_VERSION,
        "REDIS_TLS": True,
        "REDIS_CA_CERT": "config/files/redis_ca.pem",
        "RUNTIME_SERVICE_ACCOUNT_EMAIL": ("runtime@project-1.iam.gserviceaccount.com"),
        "INTERNAL_CALLER_SERVICE_ACCOUNT_EMAIL": (
            "runtime@project-1.iam.gserviceaccount.com"
        ),
    }

    pem = recovery.read_recovery_redis_ca(settings, app_dir=source_root)
    snapshot = recovery.build_recovery_snapshot(settings, redis_ca_pem=pem)
    restore_root = tmp_path / "restore"
    target = recovery.materialize_recovery_redis_ca(
        snapshot,
        app_dir=restore_root,
    )

    assert snapshot["REDIS_CA_PEM"] == source_ca.read_text()
    assert snapshot["REDIS_CA_CERT"] == "config/files/redis_ca.pem"
    assert target == restore_root / "config" / "files" / "redis_ca.pem"
    assert target.read_text() == source_ca.read_text()
    assert validated[0] == source_ca
    assert len(validated) == 2
    assert validated[1].parent == target.parent


def test_redis_client_kwargs_support_verified_tls(monkeypatch, tmp_path):
    from config import redis as redis_config

    ca_bundle = tmp_path / "config" / "files" / "redis_ca.pem"
    ca_bundle.parent.mkdir(parents=True)
    ca_bundle.write_text("test CA bundle")
    validated = []
    monkeypatch.setattr(
        redis_config.ssl,
        "create_default_context",
        lambda **kwargs: validated.append(kwargs) or types.SimpleNamespace(),
    )

    plain = redis_config.redis_client_kwargs(
        {
            "REDIS_HOST": "redis.example.com",
            "REDIS_PORT": 12345,
            "REDIS_PASSWORD": "secret",
            "REDIS_TLS": False,
        },
        app_dir=tmp_path,
        retry_on_timeout=True,
    )
    assert plain == {
        "host": "redis.example.com",
        "port": 12345,
        "password": "secret",
        "retry_on_timeout": True,
    }

    tls = redis_config.redis_client_kwargs(
        {
            "REDIS_HOST": "redis.example.com",
            "REDIS_PORT": 12345,
            "REDIS_PASSWORD": "secret",
            "REDIS_TLS": "true",
            "REDIS_CA_CERT": "config/files/redis_ca.pem",
        },
        app_dir=tmp_path,
        socket_timeout=5,
    )
    assert tls == {
        "host": "redis.example.com",
        "port": 12345,
        "password": "secret",
        "socket_timeout": 5,
        "ssl": True,
        "ssl_ca_certs": str(ca_bundle),
        "ssl_cert_reqs": "required",
        "ssl_check_hostname": True,
    }
    assert validated == [{"cafile": str(ca_bundle)}]


def test_redis_connection_options_require_complete_endpoint():
    from config.redis import redis_client_kwargs, redis_connection_kwargs

    assert redis_client_kwargs({}) == {"host": None, "port": None, "password": None}
    with pytest.raises(ValueError, match="REDIS_HOST"):
        redis_connection_kwargs({})
    with pytest.raises(ValueError, match="REDIS_PORT"):
        redis_connection_kwargs({"REDIS_HOST": "cache.example"})
    assert redis_connection_kwargs(
        {"REDIS_HOST": "cache.example", "REDIS_PORT": "6379"},
        socket_connect_timeout=5,
    ) == {
        "host": "cache.example", "port": 6379, "password": None,
        "socket_connect_timeout": 5,
    }


def test_redis_tls_requires_a_valid_ca_bundle(monkeypatch, tmp_path):
    from config import redis as redis_config

    settings = {
        "REDIS_HOST": "redis.example.com",
        "REDIS_PORT": 12345,
        "REDIS_PASSWORD": "secret",
        "REDIS_TLS": True,
        "REDIS_CA_CERT": "missing.pem",
    }
    with pytest.raises(redis_config.RedisTLSConfigurationError, match="not found"):
        redis_config.redis_client_kwargs(settings, app_dir=tmp_path)

    invalid = tmp_path / "invalid.pem"
    invalid.write_text("not a certificate")
    settings["REDIS_CA_CERT"] = str(invalid)
    monkeypatch.setattr(
        redis_config.ssl,
        "create_default_context",
        lambda **kwargs: (_ for _ in ()).throw(OSError("invalid")),
    )
    with pytest.raises(redis_config.RedisTLSConfigurationError, match="valid readable"):
        redis_config.redis_client_kwargs(settings, app_dir=tmp_path)

    settings["REDIS_TLS"] = "sometimes"
    with pytest.raises(redis_config.RedisTLSConfigurationError, match="boolean"):
        redis_config.redis_client_kwargs(settings, app_dir=tmp_path)


def test_deploy_version_update_keeps_package_lock_in_sync(monkeypatch, tmp_path):
    app_dir = tmp_path / "demo-app"
    config_files_dir = app_dir / "config" / "files"
    config_files_dir.mkdir(parents=True)
    (app_dir / "main.py").write_text("")
    (app_dir / "package.json").write_text(json.dumps({"version": "1.23"}))
    (app_dir / "index.yaml").write_text("indexes: []\n")
    (app_dir / "lagniappe.yaml").write_text("runtime: python315\n")
    (config_files_dir / "lagniappe_settings.yaml").write_text("{}\n")
    (config_files_dir / "lagniappe_dev.yaml").write_text("{}\n")

    original_config_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    for name in list(original_config_modules):
        sys.modules.pop(name, None)
    original_runner_deploy = sys.modules.pop("runner.deploy", None)
    monkeypatch.setattr(runner_context, "REPOSITORY_ROOT", app_dir)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(app_dir))
    monkeypatch.chdir(app_dir)

    lock_path = app_dir / "package-lock.json"
    lock_path.write_text(
        json.dumps(
            {
                "name": "lagniappe",
                "version": "1.23",
                "lockfileVersion": 3,
                "packages": {
                    "": {
                        "name": "lagniappe",
                        "version": "1.23",
                        "dependencies": {"example": "^1.0.0"},
                    },
                    "node_modules/example": {
                        "version": "1.0.0",
                        "funding": {"type": "GitHub Sponsors ❤"},
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    try:
        from runner.deploy import update_package_lock_version

        assert update_package_lock_version("1.24")
    finally:
        for name in [
            name
            for name in sys.modules
            if name == "config" or name.startswith("config.")
        ]:
            sys.modules.pop(name, None)
        sys.modules.update(original_config_modules)
        sys.modules.pop("runner.deploy", None)
        # importlib.reload requires the package attribute and module cache to
        # refer to the same module after this isolated deployment import.
        import runner
        if original_runner_deploy is not None:
            sys.modules["runner.deploy"] = original_runner_deploy
            runner.deploy = original_runner_deploy
        else:
            runner.__dict__.pop("deploy", None)

    package_lock = json.loads(lock_path.read_text())
    assert package_lock["version"] == "1.24"
    assert package_lock["packages"][""]["version"] == "1.24"
    assert package_lock["packages"]["node_modules/example"]["version"] == "1.0.0"
    lock_text = lock_path.read_text(encoding="utf-8")
    assert "GitHub Sponsors ❤" in lock_text
    assert "\\u2764" not in lock_text


def test_deploy_modes_separate_dev_build_from_setup_publish(
    monkeypatch,
    tmp_path,
    capsys,
):
    app_dir = tmp_path / "demo-app"
    config_files_dir = app_dir / "config" / "files"
    config_source_dir = app_dir / "config"
    chunks_dir = app_dir / "lagniappe" / "web" / "static" / "chunks"
    static_dir = app_dir / "lagniappe" / "web" / "static"
    config_files_dir.mkdir(parents=True)
    chunks_dir.mkdir(parents=True)
    static_dir.mkdir(parents=True, exist_ok=True)

    (app_dir / "main.py").write_text("")
    (app_dir / "requirements.txt").write_text("flask==3.1.3\n")
    (app_dir / "package.json").write_text(json.dumps({"version": "1.23"}))
    (app_dir / "index.yaml").write_text("indexes: [{kind: tasks, properties: [{name: due}]}]\n")
    (app_dir / "lagniappe.yaml").write_text("runtime: python315\n")
    (config_source_dir / "constants.py").write_text(
        'BUILD_ID = "b1111111"\nINDEX_YAML = {"indexes": []}\n',
        encoding="utf-8",
    )
    (static_dir / "manifest.json").write_text(
        json.dumps({"name": "Old", "short_name": "Old", "icons": []})
    )
    (config_files_dir / "lagniappe_settings.yaml").write_text(
        "APP_NAME: Demo\nVERSION: '1.23'\n"
    )
    (config_files_dir / "lagniappe_dev.yaml").write_text(
        "gcloud_config: {}\ndev_settings: {}\ntest_settings: {}\n"
    )
    (chunks_dir / "existing.js").write_text("console.log('built');\n")

    original_config_modules = {
        name: module
        for name, module in sys.modules.items()
        if name == "config" or name.startswith("config.")
    }
    for name in list(original_config_modules):
        sys.modules.pop(name, None)
    original_runner_deploy = sys.modules.pop("runner.deploy", None)

    monkeypatch.setattr(runner_context, "REPOSITORY_ROOT", app_dir)
    monkeypatch.setenv("LAGNIAPPE_CONFIG_ROOT", str(app_dir))
    monkeypatch.chdir(app_dir)
    try:
        from config import SETTINGS
        from config import constants as deployed_constants
        from runner.deploy import deploy as deploy_app

        deploy_module = importlib.import_module("runner.deploy")
        monkeypatch.setattr(deploy_module, "GCLOUD_CLI", None)
        monkeypatch.setattr(deploy_module, "NPM_CLI", None)
        SETTINGS.DEPLOY["handlers"] = json.loads(
            json.dumps(deployed_constants.APP_HANDLERS)
        )
        SETTINGS.APP["GOOGLE_CLOUD_PROJECT"] = "demo-project"
        SETTINGS.save()

        commands = []
        preflight_snapshots = []
        build_versions = []
        frontend_inspections = []
        frontend_verifications = []
        frontend_state = {"current": False}
        frontend_build_id = {"value": "b1234567"}

        def fake_preflight(app_dir=None):
            preflight_snapshots.append(
                {
                    "version": SETTINGS.NODE["version"],
                    "chunk_exists": (chunks_dir / "existing.js").exists(),
                    "commands": list(commands),
                }
            )
            return True

        monkeypatch.setattr(
            deploy_module, "verify_runtime_deploy_surface", fake_preflight
        )
        def fake_verify_frontend_build(**kwargs):
            frontend_verifications.append(kwargs)
            return types.SimpleNamespace(
                metadata={"build_id": frontend_build_id["value"]}
            )

        monkeypatch.setattr(
            deploy_module,
            "verify_frontend_build",
            fake_verify_frontend_build,
        )
        monkeypatch.setattr(
            deploy_module,
            "inspect_frontend_build",
            lambda reader, **kwargs: (
                frontend_inspections.append(kwargs)
                or (
                    (types.SimpleNamespace(metadata={"mode": "production"}), [])
                    if frontend_state["current"]
                    else (
                        None,
                        ["Frontend build was created from different source inputs."],
                    )
                )
            ),
        )

        from runner import datastore_indexes

        list_indexes = ["gcloud", "datastore", "indexes", "list", "--project", "demo-project", "--format=json"]

        def fake_run_command(command, **kwargs):
            commands.append((command, kwargs))
            if command == list_indexes:
                rows = [{
                    "kind": "tasks", "ancestor": "NONE", "state": "READY",
                    "properties": [{"name": "due", "direction": "ASCENDING"}],
                }]
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(rows))
            if command == ["npm", "run", "build"]:
                package_json = json.loads(
                    (app_dir / "package.json").read_text(encoding="utf-8")
                )
                build_versions.append(package_json["version"])
                frontend_build_id["value"] = "b7654321"
            return subprocess.CompletedProcess(command, 0)

        monkeypatch.setattr(datastore_indexes, "GCLOUD_CLI", None)
        monkeypatch.setattr(datastore_indexes, "run_command", fake_run_command)
        monkeypatch.setattr(deploy_module, "run_command", fake_run_command)

        assert deploy_app(
            build_assets=False,
            deploy_indexes=True,
            quiet=True,
            capture_output=True,
            announce_progress=False,
        )
        from runner.presentation import success

        assert capsys.readouterr().out == success("Deployment complete") + "\n"
        assert preflight_snapshots == [
            {"version": "1.23", "chunk_exists": True, "commands": []}
        ]
        assert SETTINGS.NODE["version"] == "1.23"
        assert SETTINGS.APP["VERSION"] == "1.23"
        package_json = json.loads(
            (app_dir / "package.json").read_text(encoding="utf-8")
        )
        assert package_json["version"] == "1.23"
        assert (chunks_dir / "existing.js").exists()
        assert commands == [
            (
                [
                    "gcloud",
                    "app",
                    "deploy",
                    str(app_dir / "index.yaml"),
                    "--quiet",
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": True},
            ),
            (list_indexes, {}),
            (
                [
                    "gcloud",
                    "app",
                    "deploy",
                    str(app_dir / "lagniappe.yaml"),
                    "--quiet",
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": True, "timeout": 1800},
            ),
        ]
        assert build_versions == []
        assert frontend_inspections == []
        assert frontend_verifications == [
            {
                "app_dir": app_dir,
                "expected_mode": "production",
                "expected_version": "1.23",
            }
        ]


        commands.clear()
        preflight_snapshots.clear()
        frontend_inspections.clear()
        frontend_verifications.clear()

        assert deploy_app()
        assert preflight_snapshots == [
            {"version": "1.23", "chunk_exists": True, "commands": []}
        ]
        assert SETTINGS.NODE["version"] == "1.23"
        assert SETTINGS.APP["VERSION"] == "1.23"
        assert build_versions == ["1.23"]
        assert chunks_dir.exists()
        assert frontend_inspections == [
            {"expected_mode": "production", "expected_version": "1.23"}
        ]
        assert frontend_verifications == [
            {
                "app_dir": app_dir,
                "expected_mode": "production",
                "expected_version": "1.23",
            }
        ]
        assert commands == [
            (
                ["npm", "run", "build"],
                {"check": True, "capture_output": False},
            ),
            (
                [
                    "gcloud",
                    "app",
                    "deploy",
                    str(app_dir / "lagniappe.yaml"),
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": False, "timeout": 1800},
            ),
        ]
        capsys.readouterr()

        commands.clear()
        preflight_snapshots.clear()
        build_versions.clear()
        frontend_inspections.clear()
        frontend_verifications.clear()
        frontend_state["current"] = True

        assert deploy_app(announce_completion=False)
        output = capsys.readouterr().out
        assert "Current production frontend bundle detected; preserving it" in output
        assert "running npm run build" not in output
        assert preflight_snapshots == [
            {"version": "1.23", "chunk_exists": True, "commands": []}
        ]
        assert build_versions == []
        assert frontend_inspections == [
            {"expected_mode": "production", "expected_version": "1.23"}
        ]
        assert frontend_verifications == [
            {
                "app_dir": app_dir,
                "expected_mode": "production",
                "expected_version": "1.23",
            }
        ]
        assert commands == [
            (
                [
                    "gcloud",
                    "app",
                    "deploy",
                    str(app_dir / "lagniappe.yaml"),
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": False, "timeout": 1800},
            )
        ]

        in_progress_commands = []
        in_progress_calls = {"deploy": 0}

        def in_progress_then_succeed(command, **kwargs):
            in_progress_commands.append((command, kwargs))
            if command[:3] == ["gcloud", "app", "deploy"]:
                in_progress_calls["deploy"] += 1
                if in_progress_calls["deploy"] == 1:
                    return subprocess.CompletedProcess(
                        command,
                        1,
                        stdout="",
                        stderr=(
                            "ERROR: (gcloud.app.deploy) ABORTED: Cannot operate on "
                            "apps/demo-project/services/default because an operation "
                            "is already in progress by operation-12345-abcdef"
                        ),
                    )
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        monkeypatch.setattr(deploy_module, "run_command", in_progress_then_succeed)
        assert deploy_app(
            build_assets=False,
            quiet=True,
            capture_output=True,
            announce_progress=False,
            announce_completion=False,
        )
        assert in_progress_commands == [
            (
                [
                    "gcloud",
                    "app",
                    "deploy",
                    str(app_dir / "lagniappe.yaml"),
                    "--quiet",
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": True, "timeout": 1800},
            ),
            (
                [
                    "gcloud",
                    "app",
                    "operations",
                    "wait",
                    "operation-12345-abcdef",
                    "--quiet",
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": True, "timeout": 1800},
            ),
            (
                [
                    "gcloud",
                    "app",
                    "deploy",
                    str(app_dir / "lagniappe.yaml"),
                    "--quiet",
                    "--project",
                    "demo-project",
                ],
                {"check": False, "capture_output": True, "timeout": 1800},
            ),
        ]

        def failed_deploy(command, **kwargs):
            return subprocess.CompletedProcess(
                command,
                1,
                stdout="",
                stderr="provider permission denied",
            )

        monkeypatch.setattr(deploy_module, "run_command", failed_deploy)
        with pytest.raises(RuntimeError, match="provider permission denied"):
            deploy_app(
                build_assets=False,
                capture_output=True,
                announce_progress=False,
            )

        commands.clear()
        monkeypatch.setattr(
            deploy_module,
            "verify_frontend_build",
            lambda **_kwargs: (_ for _ in ()).throw(
                RuntimeError("Frontend build is incomplete or stale")
            ),
        )
        with pytest.raises(RuntimeError, match="Frontend build is incomplete"):
            deploy_app(build_assets=False)
        assert commands == []
    finally:
        for name in [
            name
            for name in sys.modules
            if name == "config" or name.startswith("config.")
        ]:
            sys.modules.pop(name, None)
        sys.modules.update(original_config_modules)
        sys.modules.pop("runner.deploy", None)
        # importlib.reload requires the package attribute and module cache to
        # refer to the same module after this isolated deployment import.
        import runner
        if original_runner_deploy is not None:
            sys.modules["runner.deploy"] = original_runner_deploy
            runner.deploy = original_runner_deploy
        else:
            runner.__dict__.pop("deploy", None)


def test_recovery_preserves_ai_policy_without_implicitly_selecting_mcp():
    from config import recovery
    from installer.mcp import requested

    snapshot = _valid_recovery_document()
    legacy = recovery.validate_recovery_document(snapshot)
    assert "EXTERNAL_AI_ENABLED" not in legacy
    assert not requested(legacy)
    snapshot.update(AI_ENABLED=False, EXTERNAL_AI_ENABLED=False, MCP_VERSION="a" * 32, MCP_NAME="cwright-mcp")
    restored = recovery.validate_recovery_document(snapshot)
    assert restored["AI_ENABLED"] is False
    assert restored["EXTERNAL_AI_ENABLED"] is False
    assert restored["MCP_VERSION"] == "a" * 32
    assert restored["MCP_NAME"] == "cwright-mcp"
    for field, value in (("AI_ENABLED", "false"), ("EXTERNAL_AI_ENABLED", 1), ("MCP_VERSION", "manual-version"), ("MCP_NAME", "bad;command")):
        with pytest.raises(recovery.RecoveryConfigurationError, match="AI configuration"):
            recovery.validate_recovery_document({**snapshot, field: value})


def test_manifest_theme_color_and_split_maskable_icons():
    from config import constants
    from runner.deploy import update_manifest

    assert constants.MANIFEST["theme_color"] == constants.THEME_COLOR
    assert [icon["purpose"] for icon in constants.MANIFEST["icons"]] == [
        "any",
        "any",
        "maskable",
    ]

    legacy_manifest = {
        "name": "Old",
        "short_name": "Old",
        "theme_color": "#005b9a",
        "icons": [
            {"src": "/images/logo-192x192.png", "sizes": "192x192", "type": "image/png"},
            {
                "src": "/images/logo-512x512.png?v=1",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    }
    update_manifest(
        app_settings={"APP_NAME": "Updated", "SITE_IMAGE_VERSION": 42},
        manifest=legacy_manifest,
    )
    assert legacy_manifest["theme_color"] == constants.THEME_COLOR
    assert legacy_manifest["name"] == "Updated"
    assert [
        (icon.get("purpose"), icon["src"]) for icon in legacy_manifest["icons"]
    ] == [
        (None, "/images/logo-192x192.png?v=42"),
        ("any", "/images/logo-512x512.png?v=42"),
        ("maskable", "/images/logo-512x512.png?v=42"),
    ]
    assert legacy_manifest["share_target"] == constants.MANIFEST["share_target"]
    assert legacy_manifest["share_target"] is not constants.MANIFEST["share_target"]


def test_manifest_share_target_contract_is_valid_for_chromium():
    import json
    from pathlib import Path
    import re
    from config import constants

    share_target = constants.MANIFEST["share_target"]
    assert share_target["action"] == "/tools/share-target"
    assert share_target["method"] == "POST"
    assert share_target["enctype"] == "multipart/form-data"
    params = share_target["params"]
    assert params["title"] == "title"
    assert params["text"] == "text"
    assert params["url"] == "url"
    files = params["files"]
    assert len(files) == 1
    assert files[0]["name"] == "files"
    accept = files[0]["accept"]
    assert accept
    assert "*/*" not in accept
    mime_re = re.compile(r"^[a-z0-9.+-]+/(\*|[a-z0-9.+-]+)$")
    ext_re = re.compile(r"^\.[a-z0-9]+$")
    for token in accept:
        assert mime_re.fullmatch(token) or ext_re.fullmatch(token), token

    tracked = json.loads(
        Path("lagniappe/web/static/manifest.json").read_text(encoding="utf-8")
    )
    assert tracked["share_target"] == share_target
