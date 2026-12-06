"""Download hosted execution artifacts and format operator result summaries."""

from __future__ import annotations

import shutil
import xml.etree.ElementTree as ElementTree
from datetime import UTC, datetime
from pathlib import Path

from config import APP_DIR
from runner.e2e_inventory import LOCAL_DURATIONS_PATH

from .runtime import (
    EXECUTION_RE,
    HostedE2EError,
    STATE_ROOT,
    _activate,
    _environment,
    _infrastructure,
    _load_json,
)


def _evidence_exit_status(document: object) -> int:
    status = document.get("exit_status") if isinstance(document, dict) else None
    if type(status) is not int:
        raise HostedE2EError("Hosted result manifest requires an integer exit status.")
    return status


def format_execute_summary(
    payload: dict[str, object],
    *,
    downloaded: bool = True,
    state_root: Path = STATE_ROOT,
    result_root: Path | None = None,
    environment: str = "standard",
) -> str:
    """Format an operator-facing summary for one hosted execution result."""
    execution = str(payload.get("execution") or "unknown")
    exit_status = _evidence_exit_status(payload)
    result = "PASSED" if exit_status == 0 else "FAILED"
    lines = [
        "",
        f"Hosted E2E {result}",
        f"Execution: {execution}",
        f"Suite: {payload.get('suite') or 'unknown'}",
    ]
    source = str(payload.get("source") or "").strip()
    if source:
        lines.append(f"Source: {source}")
    version = str(payload.get("version") or "").strip()
    build_id = str(payload.get("build_id") or "").strip()
    if version or build_id:
        deployment = version or "unknown version"
        if build_id:
            deployment = f"{deployment} (build {build_id})"
        lines.append(f"Deployment: {deployment}")

    started_at = payload.get("suite_started_at")
    finished_at = payload.get("suite_finished_at")
    if isinstance(started_at, str) and isinstance(finished_at, str):
        try:
            started = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
            finished = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
            elapsed = max(0, int((finished - started).total_seconds()))
            hours, remainder = divmod(elapsed, 3600)
            minutes, seconds = divmod(remainder, 60)
            if hours:
                duration = f"{hours}h {minutes}m {seconds}s"
            elif minutes:
                duration = f"{minutes}m {seconds}s"
            else:
                duration = f"{seconds}s"
            lines.append(f"Duration: {duration}")
        except ValueError:
            pass

    selected = _environment(environment)
    result_root = (
        Path(result_root)
        if result_root is not None
        else Path(state_root) / selected.result_directory
    )
    destination = result_root / execution
    junit_path = destination / "junit.xml"
    if downloaded and junit_path.is_file():
        try:
            testcases = ElementTree.parse(junit_path).getroot().findall(".//testcase")
        except (ElementTree.ParseError, OSError):
            testcases = []
        if testcases:
            outcomes = {}
            teardown_errors = 0
            for testcase in testcases:
                identity = (
                    testcase.get("classname") or "",
                    testcase.get("name") or "",
                )
                outcome = outcomes.setdefault(
                    identity,
                    {"failure": None, "error": None, "skipped": False},
                )
                failure = testcase.find("failure")
                error = testcase.find("error")
                skipped = testcase.find("skipped")
                if failure is not None and outcome["failure"] is None:
                    outcome["failure"] = failure
                if error is not None and outcome["error"] is None:
                    outcome["error"] = error
                if error is not None:
                    teardown_errors += 1
                if skipped is not None:
                    outcome["skipped"] = True

            failed = [
                (identity, outcome)
                for identity, outcome in outcomes.items()
                if outcome["failure"] is not None or outcome["error"] is not None
            ]
            skipped_count = sum(
                outcome["skipped"]
                and outcome["failure"] is None
                and outcome["error"] is None
                for outcome in outcomes.values()
            )
            passed = len(outcomes) - len(failed) - skipped_count
            lines.append(
                f"Tests: {len(outcomes):,} total — {passed:,} passed, "
                f"{len(failed):,} failed, {skipped_count:,} skipped"
            )
            if teardown_errors:
                lines.append(f"Additional error records: {teardown_errors:,}")
            if failed:
                lines.append("Failed tests:")
                for (classname, name), outcome in failed[:12]:
                    parts = classname.split(".") if classname else []
                    module_indexes = [
                        index
                        for index, part in enumerate(parts)
                        if part.startswith("test_")
                    ]
                    if parts and module_indexes and parts[0].startswith("tests_"):
                        module_index = module_indexes[-1]
                        test_path = Path(
                            "testing", *parts[: module_index + 1]
                        ).with_suffix(".py")
                        qualifiers = parts[module_index + 1 :]
                        nodeid_parts = [test_path.as_posix(), *qualifiers, name]
                        nodeid = "::".join(part for part in nodeid_parts if part)
                    else:
                        nodeid = f"{classname}::{name}" if classname else name
                    problem = (
                        outcome["failure"]
                        if outcome["failure"] is not None
                        else outcome["error"]
                    )
                    message = str(problem.get("message") or "").splitlines()[0].strip()
                    lines.append(f"  - {nodeid}")
                    if message:
                        lines.append(f"    {message}")
                remaining = len(failed) - 12
                if remaining > 0:
                    lines.append(f"  - …and {remaining} more; see JUnit XML below.")

    if downloaded:
        lines.append(f"Artifacts: {destination.resolve()}")
        if junit_path.is_file():
            lines.append(f"JUnit XML: {junit_path.resolve()}")
    else:
        lines.append("Results were left in Cloud Storage and were not downloaded.")
        lines.append(
            f"Download later: venv/bin/python run.py hosted-e2e results --execution {execution}"
        )
    return "\n".join(lines)


def _latest_execution(infrastructure, *, environment="standard"):
    selected = _environment(environment)
    from google.cloud import storage

    client = storage.Client(project=infrastructure.project)
    bucket = client.bucket(infrastructure.artifact_bucket)
    manifests = [
        blob
        for blob in client.list_blobs(bucket, prefix="executions/")
        if blob.name.endswith("/manifest.json")
        and blob.name.split("/", 2)[1].startswith(f"{selected.job}-")
    ]
    if not manifests:
        raise HostedE2EError("No hosted E2E result artifacts exist.")
    newest = max(
        manifests,
        key=lambda blob: blob.updated or datetime.min.replace(tzinfo=UTC),
    )
    return newest.name.split("/", 2)[1]


def results(
    *,
    execution: str | None = None,
    latest: bool = False,
    include_report_archive: bool = True,
    environment: str = "standard",
) -> dict[str, object]:
    """Download one hosted execution result bundle for inspection."""
    selected = _environment(environment)
    _activate(adc=True)
    infrastructure = _infrastructure()
    state = _load_json(selected.state_path) or {}
    if latest:
        execution = _latest_execution(infrastructure, environment=selected.name)
    selected_execution = execution or state.get("last_execution")
    if (
        not isinstance(selected_execution, str)
        or not selected_execution.startswith(f"{selected.job}-")
        or not EXECUTION_RE.fullmatch(selected_execution)
    ):
        raise HostedE2EError("A valid Cloud Run execution name is required.")

    execution = selected_execution
    from google.cloud import storage

    destination = selected.result_root / execution
    destination.mkdir(parents=True, exist_ok=True)
    print(f"Downloading hosted test artifacts to {destination}", flush=True)
    client = storage.Client(project=infrastructure.project)
    bucket = client.bucket(infrastructure.artifact_bucket)
    downloaded = {}
    artifact_names = ["manifest.json", "junit.xml", "durations.json"]
    if include_report_archive:
        artifact_names.append("reports.tar.gz")
    for name in artifact_names:
        blob = bucket.blob(f"executions/{execution}/{name}")
        if not blob.exists(client=client):
            if name == "manifest.json":
                raise HostedE2EError(f"Hosted result is missing required {name}.")
            continue
        path = destination / name
        print(f"  downloading {name}...", end="", flush=True)
        blob.download_to_filename(path)
        print(f" {path.stat().st_size:,} bytes", flush=True)
        downloaded[name] = path

    manifest = _load_json(downloaded["manifest.json"])
    if (
        not manifest
        or manifest.get("schema_version") != 1
        or manifest.get("kind") != "hosted-e2e-result"
        or manifest.get("execution") != execution
    ):
        raise HostedE2EError("Hosted result manifest does not match its execution.")
    manifest_job = manifest.get("job")
    if manifest_job not in {None, selected.job}:
        raise HostedE2EError("Hosted result manifest belongs to another environment.")
    durations_file = downloaded.get("durations.json")
    if durations_file is not None:
        local_cache = APP_DIR / LOCAL_DURATIONS_PATH
        local_cache.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(durations_file, local_cache)
    return manifest
