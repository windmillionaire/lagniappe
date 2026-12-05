"""Discover named resources and group collected E2E stories without app imports."""

from __future__ import annotations

import ast
import inspect
import json
import math
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, NotRequired, Protocol, TypedDict

from runner.e2e_parallel import Batch

if TYPE_CHECKING:
    import pytest


class CollectionSession(Protocol):
    @property
    def items(self) -> Sequence[pytest.Function]: ...


type ScannedModule = tuple[
    ast.Module, dict[str, ast.FunctionDef | ast.AsyncFunctionDef], dict[str, ast.expr]
]


class CollectedTest(TypedDict):
    nodeid: str
    fixtures: list[list[str]]
    serial: bool
    serial_phase: NotRequired[str | None]
    group: NotRequired[str | None]


class InventoriedTest(CollectedTest):
    resources: list[str]
    estimated_seconds: float


ENUMS = frozenset({"Pages", "Tasks", "Projects", "Categories", "Forms", "Files",
                   "ModelTasks", "Users", "Groups"})


def pytest_collection_finish(session: CollectionSession) -> None:
    destination = os.environ.get("LAGNIAPPE_E2E_COLLECTION")
    if not destination:
        return
    root = Path(__file__).resolve().parents[1]
    records = []
    for item in session.items:
        fixtures = []
        for name in item.fixturenames:
            definitions = item._fixtureinfo.name2fixturedefs.get(name, ())
            if definitions:
                function = inspect.unwrap(definitions[-1].func)
                path = inspect.getsourcefile(function)
                if path and Path(path).is_relative_to(root):
                    fixtures.append([str(Path(path).relative_to(root)), function.__name__])
        marker = item.get_closest_marker("e2e_serial")
        phase = marker.kwargs.get("phase", "after") if marker else None
        if marker and phase not in {"before", "after"}:
            raise ValueError(f"Invalid e2e_serial phase for {item.nodeid}: {phase}")
        group_marker = item.get_closest_marker("e2e_group")
        group = None
        if group_marker:
            if (len(group_marker.args) != 1 or group_marker.kwargs
                    or not isinstance(group_marker.args[0], str) or not group_marker.args[0].strip()):
                raise ValueError(f"e2e_group requires one nonempty name for {item.nodeid}")
            group = group_marker.args[0]
        records.append({"nodeid": item.nodeid, "serial": bool(marker),
                        "serial_phase": phase, "group": group, "fixtures": fixtures})
    Path(destination).write_text(json.dumps(records), encoding="utf-8")


def discover_resources(
    root: Path,
    path: str,
    name: str,
    fixtures: Sequence[Sequence[str]] = (),
    *,
    modules: dict[str, ScannedModule] | None = None,
) -> frozenset[str]:
    """Follow test helpers/constants and fixtures; no transitive entity graph."""
    visited, resources = set(), set()
    modules = {} if modules is None else modules

    def scan(relative, symbol):
        identity = (relative, symbol)
        if identity in visited:
            return
        visited.add(identity)
        if relative not in modules:
            tree = ast.parse((root / relative).read_text(encoding="utf-8"))
            functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
                functions.update({f"{cls.name}::{n.name}": n for n in cls.body
                                  if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))})
            constants = {t.id: n.value for n in tree.body if isinstance(n, ast.Assign)
                         for t in n.targets if isinstance(t, ast.Name)}
            modules[relative] = tree, functions, constants
        tree, functions, constants = modules[relative]
        aliases, imports = {}, {}
        node = functions.get(symbol, constants.get(symbol))
        imports_to_scan = [*tree.body, *ast.walk(node)] if node is not None else tree.body
        for n in imports_to_scan:
            if isinstance(n, ast.ImportFrom) and n.module:
                if n.module.startswith("testing.definitions"):
                    aliases.update({a.asname or a.name: a.name for a in n.names if a.name in ENUMS})
                if n.module.startswith("testing."):
                    target = n.module.replace(".", "/") + ".py"
                    if (root / target).is_file():
                        imports.update({a.asname or a.name: (target, a.name) for a in n.names})
        node = functions.get(symbol, constants.get(symbol))
        if node is None:
            return
        for child in ast.walk(node):
            if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name):
                enum = aliases.get(child.value.id, child.value.id)
                if enum in ENUMS:
                    resources.add(f"{enum}.{child.attr}")
            elif isinstance(child, ast.Name) and child.id in constants:
                scan(relative, child.id)
            elif isinstance(child, ast.Name) and child.id in imports:
                scan(*imports[child.id])
            elif isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id in functions:
                scan(relative, child.func.id)

    scan(path, name)
    for fixture_path, fixture_name in fixtures:
        scan(fixture_path, fixture_name)
    # Anonymous contexts have no shared user row or persisted settings.
    resources.discard("Users.ANONYMOUS")
    return frozenset(resources)


def story_batches(
    root: Path,
    records: Sequence[CollectedTest],
    *,
    workers: int = 3,
    durations: Mapping[str, float] | None = None,
) -> tuple[list[Batch], list[InventoriedTest]]:
    """Place marked groups first, then balance cases; reserve resources per test."""
    if type(workers) is not int or workers < 1:
        raise ValueError("E2E workers must be a positive integer")
    durations = durations or {}
    fallback = median(durations.values()) if durations else 5.0
    ordinary, serial, before = [], [], []
    inventory: list[InventoriedTest] = []
    groups = {}
    modules = {}
    for record in records:
        nodeid = record["nodeid"].removeprefix("testing/")
        path, name = nodeid.split("::", 1)
        resources = discover_resources(root, "testing/" + path, name.split("[")[0], record["fixtures"], modules=modules)
        estimate = durations.get(nodeid, fallback)
        inventory.append({**record, "resources": sorted(resources), "estimated_seconds": estimate})
        if record["serial"]:
            (before if record.get("serial_phase") == "before" else serial).append((nodeid, resources))
            continue
        if group := record.get("group"):
            groups.setdefault(group, []).append((nodeid, estimate))
        else:
            ordinary.append((nodeid, estimate))
    order = {record["nodeid"].removeprefix("testing/"): i for i, record in enumerate(records)}
    bins = [[] for _ in range(workers)]
    totals = [0.0] * workers
    units = sorted(groups.values(), key=lambda rows: -sum(estimate for _, estimate in rows))
    units.extend([(nodeid, estimate)] for nodeid, estimate in sorted(ordinary, key=lambda row: -row[1]))
    for unit in units:
        worker = min(range(workers), key=lambda i: (totals[i], len(bins[i]), i))
        bins[worker].append([nodeid for nodeid, _ in unit])
        totals[worker] += sum(estimate for _, estimate in unit)
    batches = []
    for i, units in enumerate(bins):
        if units:
            units.sort(key=lambda nodes: min(order[node] for node in nodes))
            selected = ["testing/" + node for nodes in units for node in nodes]
            batches.append(Batch(f"stories-{i + 1}", selected[0],
                                 additional_nodeids=tuple(selected[1:])))
    for name, group in (("stories-before", before), ("stories-serial", serial)):
        if group:
            selected = ["testing/" + node for node, _ in group]
            batch = Batch(name, selected[0], frozenset().union(*(resources for _, resources in group)),
                          exclusive=True, additional_nodeids=tuple(selected[1:]))
            if name == "stories-before":
                batches.insert(0, batch)
            else:
                batches.append(batch)
    return batches, inventory


LOCAL_DURATIONS_PATH = Path("reports/e2e-durations.json")


def parse_duration_estimates(raw: object) -> dict[str, float]:
    """Extract finite positive E2E durations from a nodeid-to-seconds mapping."""
    if not isinstance(raw, Mapping):
        return {}
    estimates: dict[str, float] = {}
    for node, value in raw.items():
        if not isinstance(node, str):
            continue
        normalized = node.removeprefix("testing/")
        if not normalized.startswith("tests_e2e/"):
            continue
        if (
            isinstance(value, (float, int))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and value > 0
        ):
            estimates[normalized] = float(value)
    return estimates


def write_duration_estimates(
    destination: Path,
    outcomes: Mapping[str, Mapping[str, object]],
) -> dict[str, float]:
    """Write passed E2E test durations for future worker bin-packing."""
    estimates: dict[str, float] = {}
    for node, row in sorted(outcomes.items()):
        if not isinstance(node, str) or not isinstance(row, Mapping):
            continue
        if row.get("outcome") != "passed":
            continue
        normalized = node.removeprefix("testing/")
        if not normalized.startswith("tests_e2e/"):
            continue
        duration = row.get("duration")
        if (
            isinstance(duration, (float, int))
            and not isinstance(duration, bool)
            and math.isfinite(duration)
            and duration > 0
        ):
            estimates[normalized] = round(float(duration), 3)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(f"{destination.suffix}.tmp")
    temporary.write_text(
        json.dumps(estimates, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(destination)
    return estimates


def duration_estimates(root: Path) -> dict[str, float]:
    """Historical timings guide placement only; they never supply run outcomes."""
    hints = os.environ.get("LAGNIAPPE_E2E_DURATIONS")
    path = Path(hints) if hints else root / LOCAL_DURATIONS_PATH
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return parse_duration_estimates(raw)
