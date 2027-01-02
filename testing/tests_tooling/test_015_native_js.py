"""Reporter and metadata contracts using supplied inventory data, without Node."""

import errno
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from testing.utility import (
    native_js,
    native_js_pytest,
    template_contracts,
    contract_common,
)


pytestmark = pytest.mark.tooling


@pytest.fixture
def native_inventory(tmp_path, monkeypatch):
    path = tmp_path / "testing/tests_js/test_example.mjs"
    path.parent.mkdir(parents=True)
    path.write_text("// inventory is supplied to keep this a Python tooling test\n")
    rows = [
        dict(
            name="test_example",
            lineno=5,
            start_lineno=1,
            end_lineno=10,
            status="test",
            metadata_text="@matrix example : saved\n@template example.html::form\n@style button.submit",
            calls=["save"],
            selectors=['[data-role="saved"]'],
            source="example",
        )
    ]
    parsed = {"cases": rows, "imports": []}
    monkeypatch.setattr(native_js, "inventory", lambda path: parsed)
    monkeypatch.setattr(
        native_js, "inventories", lambda paths: {str(p.resolve()): parsed for p in paths}
    )
    return path, rows


def test_native_metadata_uses_existing_test_and_template_contracts(
    tmp_path, native_inventory
):
    path, _ = native_inventory
    tests = contract_common.collect_contract_tests(tmp_path)
    case = tests["tests_js/test_example.mjs::test_example"]
    assert case.styles == ["button.submit"]
    assert "package-lock.json" in native_js.execution_dependencies(path, tmp_path)
    refs = template_contracts.collect_template_references(tmp_path, path.name)
    assert [ref.nodeid for ref in refs] == [case.nodeid]
    assert refs[0].template_ref == "example.html::form"
    template = tmp_path / "lagniappe/web/templates/example.html"
    template.parent.mkdir(parents=True)
    template.write_text('{% macro form() %}<p data-role="saved"></p>{% endmacro %}')
    report = template_contracts.build_report(tmp_path, path.name)
    assert any(
        "data-role=saved" in evidence.matches
        for evidence in report.entries[0].selector_evidence
    )


def test_native_reporter_requires_one_result_and_rejects_late_failures():
    passed = {"type": "test:pass", "name": "test_example", "nesting": 0}
    assert (
        native_js.interpret_result(json.dumps(passed), "", 0, "test_example") == passed
    )
    for output, diagnostic in (
        ("", "matching results 0"),
        ("invalid json", "Invalid Node reporter output"),
        (json.dumps(passed) + "\n" + json.dumps(passed), "matching results 2"),
        (
            json.dumps(passed)
            + "\n"
            + json.dumps(
                {"type": "test:fail", "name": "file", "error": "late failure"}
            ),
            "late failure",
        ),
    ):
        with pytest.raises(native_js.JavaScriptFailure) as error:
            native_js.interpret_result(output, "", 0, "test_example")
        assert diagnostic in str(error.value)

    with pytest.raises(native_js.JavaScriptFailure, match="exit 1"):
        native_js.interpret_result(
            json.dumps(passed), "process exited unexpectedly", 1, "test_example"
        )


def test_interpret_file_results_verifies_clean_batches_and_flags_fallback_cases():
    pass_a = {"type": "test:pass", "name": "test_a", "nesting": 0}
    pass_b = {"type": "test:pass", "name": "test_b", "nesting": 0}
    fail_b = {"type": "test:fail", "name": "test_b", "nesting": 0, "error": "boom"}
    hook_fail = {"type": "test:fail", "name": "bootstrap.mjs", "nesting": 0, "error": "hook"}

    # Clean multi-case batch needs zero fallbacks.
    verified, fallback = native_js.interpret_file_results(
        "\n".join(json.dumps(row) for row in (pass_a, pass_b)),
        "",
        0,
        ["test_a", "test_b"],
    )
    assert verified == {"test_a": pass_a, "test_b": pass_b}
    assert fallback == set()

    # Single attributed case failure keeps passing sibling and falls back only the failing case.
    verified, fallback = native_js.interpret_file_results(
        "\n".join(json.dumps(row) for row in (pass_a, fail_b)),
        "",
        1,
        ["test_a", "test_b"],
    )
    assert verified == {"test_a": pass_a}
    assert fallback == {"test_b"}

    # Missing case (e.g. process.exit(0) mid-file) falls back the missing case.
    verified, fallback = native_js.interpret_file_results(
        json.dumps(pass_a),
        "",
        0,
        ["test_a", "test_b"],
    )
    assert verified == {"test_a": pass_a}
    assert fallback == {"test_b"}

    # Hook/file-level failure, invalid JSON, or unattributed non-zero exit fall back the full file.
    for output, returncode in (
        ("\n".join(json.dumps(row) for row in (pass_a, pass_b, hook_fail)), 1),
        ("not json", 0),
        ("\n".join(json.dumps(row) for row in (pass_a, pass_b)), 1),
    ):
        verified, fallback = native_js.interpret_file_results(
            output, "", returncode, ["test_a", "test_b"]
        )
        assert verified == {}
        assert fallback == {"test_a", "test_b"}


def test_native_js_worker_and_batch_environment_overrides(monkeypatch):
    monkeypatch.delenv("LAGNIAPPE_JS_WORKERS", raising=False)
    monkeypatch.delenv("LAGNIAPPE_JS_BATCH", raising=False)
    assert 1 <= native_js.worker_count() <= native_js.DEFAULT_MAX_WORKERS
    assert native_js.batch_enabled() is True

    monkeypatch.setenv("LAGNIAPPE_JS_WORKERS", "3")
    assert native_js.worker_count() == 3
    monkeypatch.setenv("LAGNIAPPE_JS_WORKERS", "invalid")
    with pytest.raises(ValueError, match="LAGNIAPPE_JS_WORKERS"):
        native_js.worker_count()

    monkeypatch.setenv("LAGNIAPPE_JS_BATCH", "0")
    assert native_js.batch_enabled() is False
    monkeypatch.setenv("LAGNIAPPE_JS_BATCH", "false")
    assert native_js.batch_enabled() is False


def reported_case(name, passed=True):
    event = {"name": name, "type": "test:pass" if passed else "test:fail"}
    process = Mock(returncode=0 if passed else 1)
    process.communicate.return_value = (json.dumps(event), "")
    return process


def test_isolated_launch_error_preserves_verified_siblings_and_assertions(tmp_path, monkeypatch):
    path = tmp_path / "test_mixed.mjs"
    fault = OSError(errno.EFAULT, "Bad address")
    launch = Mock(side_effect=[reported_case("test_ok"), fault, fault, reported_case("test_assert", False)])
    monkeypatch.setattr(native_js, "node_binary", lambda: "/test/node")
    monkeypatch.setattr(native_js.subprocess, "Popen", launch)
    monkeypatch.setenv("LAGNIAPPE_JS_BATCH", "1")

    outcomes = native_js.run_file_cases(path, ["test_ok", "test_fault", "test_assert"])

    assert outcomes["test_ok"]["type"] == "test:pass"
    error = outcomes["test_fault"]
    assert isinstance(error, native_js.JavaScriptLaunchError)
    assert error.__cause__ is fault
    for detail in ("isolated", "test_fault", str(path), "/test/node", str(fault)):
        assert detail in str(error)
    assert error.__notes__ == ["Isolated fallback from 3 selected cases: test_ok, test_fault, test_assert"]
    assert isinstance(outcomes["test_assert"], native_js.JavaScriptFailure)
    assert launch.call_count == 4


@pytest.mark.parametrize("number,attempts", [(errno.EAGAIN, 2), (errno.EINTR, 2), (errno.EFAULT, 2), (errno.ENOENT, 1)])
def test_file_batch_launch_error_identifies_all_affected_cases(tmp_path, monkeypatch, number, attempts):
    path = tmp_path / "test_batch.mjs"
    fault = OSError(number, "injected launch failure")
    launch = Mock(side_effect=fault)
    monkeypatch.setattr(native_js, "node_binary", lambda: "/test/node")
    monkeypatch.setattr(native_js.subprocess, "Popen", launch)
    monkeypatch.setenv("LAGNIAPPE_JS_BATCH", "1")

    names = ["test_first", "test_last"]
    outcomes = native_js.run_file_cases(path, names)

    assert set(outcomes) == set(names)
    for error in outcomes.values():
        assert isinstance(error, native_js.JavaScriptLaunchError)
        assert error.__cause__ is fault
        for detail in ("batch", *names, str(path), "/test/node", str(fault)):
            assert detail in str(error)
    assert launch.call_count == attempts


def test_interrupted_node_launch_can_recover_once(tmp_path, monkeypatch):
    launch = Mock(side_effect=[InterruptedError(errno.EINTR, "interrupted"), reported_case("test_ok")])
    monkeypatch.setattr(native_js, "node_binary", lambda: "/test/node")
    monkeypatch.setattr(native_js.subprocess, "Popen", launch)

    assert native_js.run_case(tmp_path / "test_retry.mjs", "test_ok")["type"] == "test:pass"
    assert launch.call_count == 2


def _fake_config(base_dir: Path, args: list[str]):
    return SimpleNamespace(
        args=args,
        invocation_params=SimpleNamespace(dir=base_dir),
    )


def _inventory_row(name: str) -> dict:
    return {"cases": [{"name": name, "lineno": 1, "status": "test"}]}


def test_cached_inventory_batches_directory_discovery_once(tmp_path, monkeypatch):
    suite_dir = tmp_path / "tests_js"
    suite_dir.mkdir()
    paths = [suite_dir / f"test_{label}.mjs" for label in ("alpha", "beta", "gamma")]
    for path in paths:
        path.write_text("// stub\n")

    calls: list[list[str]] = []

    def fake_read(files: list[tuple[str, int, int]]) -> dict:
        batch = [file for file, _, _ in files]
        calls.append(batch)
        return {file: _inventory_row(Path(file).stem) for file in batch}

    monkeypatch.setattr(native_js, "_FILE_INVENTORIES", {})
    monkeypatch.setattr(native_js, "_read_inventories", fake_read)
    config = _fake_config(tmp_path, ["tests_js"])

    results = [native_js_pytest._cached_inventory(config, path) for path in paths]

    assert len(calls) == 1
    assert [Path(file) for file in calls[0]] == [path.resolve() for path in paths]
    assert [row["cases"][0]["name"] for row in results] == [
        "test_alpha",
        "test_beta",
        "test_gamma",
    ]


def test_cached_inventory_falls_back_per_file_when_batch_fails(tmp_path, monkeypatch):
    suite_dir = tmp_path / "tests_js"
    suite_dir.mkdir()
    good_a = suite_dir / "test_a.mjs"
    bad = suite_dir / "test_bad.mjs"
    good_b = suite_dir / "test_b.mjs"
    for path in (good_a, bad, good_b):
        path.write_text("// stub\n")

    batch_calls = 0
    single_calls: list[str] = []

    def fake_read(files: list[tuple[str, int, int]]) -> dict:
        nonlocal batch_calls
        if len(files) > 1:
            batch_calls += 1
            raise ValueError("malformed syntax in test_bad.mjs")
        file_path = files[0][0]
        single_calls.append(file_path)
        if file_path == str(bad.resolve()):
            raise ValueError("malformed syntax in test_bad.mjs")
        return {file_path: _inventory_row(Path(file_path).stem)}

    monkeypatch.setattr(native_js, "_FILE_INVENTORIES", {})
    monkeypatch.setattr(native_js, "_read_inventories", fake_read)
    config = _fake_config(tmp_path, ["tests_js"])

    assert native_js_pytest._cached_inventory(config, good_a)["cases"][0]["name"] == "test_a"
    with pytest.raises(ValueError, match="test_bad.mjs"):
        native_js_pytest._cached_inventory(config, bad)
    assert native_js_pytest._cached_inventory(config, good_b)["cases"][0]["name"] == "test_b"

    assert batch_calls == 1
    assert single_calls == [str(good_a.resolve()), str(bad.resolve()), str(good_b.resolve())]


def test_session_runner_close_cancels_active_process_group_promptly(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("POSIX process-group killpg contract")

    real_popen = subprocess.Popen
    started = threading.Event()
    killed: list[tuple[int, int]] = []
    processes: list[subprocess.Popen[str]] = []

    def fake_popen(_command, **kwargs):
        process = real_popen(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            stdout=kwargs["stdout"],
            stderr=kwargs["stderr"],
            text=kwargs["text"],
            start_new_session=kwargs["start_new_session"],
        )
        processes.append(process)
        started.set()
        return process

    real_killpg = os.killpg

    def spy_killpg(pgid: int, sig: int) -> None:
        killed.append((pgid, sig))
        real_killpg(pgid, sig)

    monkeypatch.setattr(native_js, "node_binary", lambda: "/test/node")
    monkeypatch.setattr(native_js.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(native_js.os, "killpg", spy_killpg)
    monkeypatch.setattr(native_js, "worker_count", lambda: 2)

    file_a = tmp_path / "test_a.mjs"
    file_b = tmp_path / "test_b.mjs"
    cleanups = []
    items = [
        SimpleNamespace(path=file, name="test_case", case={"status": "test"})
        for file in (file_a, file_b)
    ]
    monkeypatch.setattr(native_js_pytest, "JavaScriptItem", SimpleNamespace)
    session = SimpleNamespace(
        items=items,
        config=SimpleNamespace(
            option=SimpleNamespace(maxfail=0),
            add_cleanup=cleanups.append,
        ),
    )

    runner = native_js_pytest._JavaScriptSessionRunner(session)
    assert cleanups == [runner.close]
    assert started.wait(timeout=5)
    start = time.monotonic()
    runner.close()
    for future in runner._futures.values():
        if not future.cancelled():
            assert future.result(timeout=5) == {}
    elapsed = time.monotonic() - start

    assert elapsed < 3.0
    assert killed
    assert all(sig == signal.SIGKILL for _, sig in killed)
    for process in processes:
        assert process.poll() is not None


def test_run_file_cases_stops_fallback_loop_when_cancelled(tmp_path, monkeypatch):
    cancel_event = threading.Event()
    launched_cases: list[str] = []

    def fake_run_case(_path, name, **_kwargs):
        launched_cases.append(name)
        if name == "test_first":
            cancel_event.set()
            raise native_js.JavaScriptFailure("boom")
        return {"type": "test:pass", "name": name}

    monkeypatch.setattr(native_js, "batch_enabled", lambda: False)
    monkeypatch.setattr(native_js, "run_case", fake_run_case)

    outcomes = native_js.run_file_cases(
        tmp_path / "test_fallback.mjs",
        ["test_first", "test_second", "test_third"],
        cancel_event=cancel_event,
    )

    assert launched_cases == ["test_first"]
    assert list(outcomes) == ["test_first"]
    assert isinstance(outcomes["test_first"], native_js.JavaScriptFailure)
