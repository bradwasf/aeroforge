"""Pytest plugin used by ``scripts/check_gate.py`` for duration-aware scheduling and serial splits.

Loaded explicitly on the command line (``-p _gate_pytest_plugin``) so release runs that clear
``PYTEST_PLUGINS`` remain unaffected.

Responsibilities:
1. In ``--gate-partition=parallel``: after pytest applies any ``-m`` / ``-k`` selection, split out
   items marked ``serial``, record their exact node IDs and file paths on ``config.workeroutput``
   (or directly in non-xdist runs), and deselect them from the parallel phase.
2. Assign ``xdist_group`` markers for ``--dist loadgroup --no-loadscope-reorder``:
   - Every normal file is grouped into one ``file:<rel_path>`` work unit, preserving file-level
     ordering, module-scoped fixtures and ``@functools.cache`` reuse exactly like ``loadfile``.
   - A small audited allowlist of heavy parametrized files (:data:`ITEM_SPLIT_FILES`) is left
     ungrouped so independent cases fan out across workers instead of forming a 20-minute
     single-worker straggler. None have module/class-scoped fixtures or cross-test order
     dependencies; ``verify_airfoil_import.py`` has benign per-process counters and a small
     read-only lookup cache that are safe to duplicate per worker.
   - Work units are stable-sorted by descending historical duration (LPT) while preserving
     intra-group test order. Every xdist worker reads the same immutable duration snapshot so all
     workers collect an identical item order.
3. On the controller: verify every xdist worker reported the exact same serial manifest, atomically
   write the manifest file, and atomically write observed per-file and per-unit durations
   (``setup + call + teardown``) for diagnostics and future LPT scheduling.
4. In ``--gate-partition=serial``: verify the collected serial node IDs match the manifest written
   by the parallel phase exactly (fail closed on any mismatch).
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

# Audited heavy test files whose independent cases may fan out across xdist workers under
# ``--dist loadgroup`` (no module/class-scoped fixtures and no cross-test ordering dependencies;
# ``verify_airfoil_import.py`` carries benign per-process telemetry counters and a small read-only
# cache that are safe to duplicate across workers with no correctness effect).
ITEM_SPLIT_FILES: frozenset[str] = frozenset(
    {
        "tests/verify_geometry_r3_numerics.py",
        "tests/test_geometry_mitre_validity.py",
        "tests/verify_geometry_r4_numerics.py",
        "tests/verify_desktop_r4.py",
        "tests/verify_geometry_r6_mirror.py",
        "tests/verify_airfoil_import_r2.py",
        "tests/verify_airfoil_import.py",
        "tests/verify_desktop_r3.py",
    }
)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _rel_file(item: pytest.Item, rootpath: Path) -> str:
    try:
        return Path(item.path).resolve().relative_to(rootpath.resolve()).as_posix()
    except ValueError:
        return item.nodeid.split("::", 1)[0]


def _load_durations(path_str: str | None) -> tuple[dict[str, float], dict[str, float]]:
    if not path_str:
        return {}, {}
    p = Path(path_str)
    if not p.is_file():
        return {}, {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    if not isinstance(raw, dict):
        return {}, {}

    def _clean(section: Any) -> dict[str, float]:
        if not isinstance(section, dict):
            return {}
        return {
            k: float(v)
            for k, v in section.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and v >= 0
        }

    return _clean(raw.get("files")), _clean(raw.get("units"))


def reorder_and_group_items(
    items: list[pytest.Item],
    rootpath: Path,
    file_durations: dict[str, float],
    unit_durations: dict[str, float] | None = None,
    *,
    split_files: frozenset[str] = ITEM_SPLIT_FILES,
    apply_xdist_groups: bool = False,
) -> list[pytest.Item]:
    """Group items into loadgroup work units and stable-sort units by descending duration (LPT).

    - Files not in *split_files* form a single work unit (``file:<rel>``) preserving intra-file
      test order. When *apply_xdist_groups* is True, an ``xdist_group`` mark is attached unless
      the item already carries one.
    - Files in *split_files* keep each test item as its own work unit (no file-level group mark).
    - Unknown work units receive a conservative moderate priority (median/high fallback) so new
      slow tests do not sit at the very end, while known multi-minute giants still launch first.
    """
    if not items:
        return []
    units_map = unit_durations or {}
    has_hints = bool(file_durations or units_map)

    groups: dict[str, list[pytest.Item]] = {}
    group_weight: dict[str, float] = {}
    # Conservative priority for unknown files/items: above typical 1-10s files, below known 60s+ giants.
    unknown_weight = 60.0

    for item in items:
        rel = _rel_file(item, rootpath)
        existing_group = item.get_closest_marker("xdist_group")
        if existing_group is not None:
            gname = str(
                existing_group.kwargs.get("name")
                or (existing_group.args[0] if existing_group.args else rel)
            )
            key = f"explicit:{gname}"
            weight = units_map.get(key, file_durations.get(rel, unknown_weight))
        elif rel in split_files:
            key = f"item:{item.nodeid}"
            weight = units_map.get(item.nodeid, unknown_weight)
        else:
            key = f"file:{rel}"
            if apply_xdist_groups:
                item.add_marker(pytest.mark.xdist_group(name=key))
            weight = file_durations.get(rel, unknown_weight)
        groups.setdefault(key, []).append(item)
        if key not in group_weight:
            group_weight[key] = weight

    if not has_hints:
        return list(items)

    ordered_keys = sorted(groups.keys(), key=lambda k: -group_weight[k])
    out: list[pytest.Item] = []
    for k in ordered_keys:
        out.extend(groups[k])
    return out


# Backwards-compatible alias used by unit tests.
def reorder_items_by_file_duration(
    items: list[pytest.Item],
    rootpath: Path,
    durations: dict[str, float],
) -> list[pytest.Item]:
    if not durations or not items:
        return list(items)
    unknown_weight = max(durations.values(), default=10.0) + 1.0
    groups: dict[str, list[pytest.Item]] = {}
    for item in items:
        rel = _rel_file(item, rootpath)
        groups.setdefault(rel, []).append(item)
    ordered_files = sorted(groups.keys(), key=lambda f: -durations.get(f, unknown_weight))
    out: list[pytest.Item] = []
    for rel in ordered_files:
        out.extend(groups[rel])
    return out


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("aeroforge-gate")
    group.addoption(
        "--gate-partition",
        action="store",
        default="",
        choices=("", "parallel", "serial"),
        help="Partition mode for scripts/check_gate.py ('parallel' or 'serial').",
    )
    group.addoption(
        "--gate-serial-manifest",
        action="store",
        default="",
        help="Path to JSON manifest transferring exact serial node IDs from parallel to serial phase.",
    )
    group.addoption(
        "--gate-durations-in",
        action="store",
        default="",
        help="Read-only historical per-file/per-unit duration snapshot JSON for LPT scheduling.",
    )
    group.addoption(
        "--gate-durations-out",
        action="store",
        default="",
        help="Output JSON path for observed per-file and per-unit durations.",
    )


class _GatePlugin:
    def __init__(self, config: pytest.Config) -> None:
        self.config = config
        self.partition: str = config.getoption("--gate-partition") or ""
        self.manifest_path: str = config.getoption("--gate-serial-manifest") or ""
        self.file_durations_in, self.unit_durations_in = _load_durations(
            config.getoption("--gate-durations-in") or ""
        )
        self.durations_out: str = config.getoption("--gate-durations-out") or ""
        self.is_worker: bool = hasattr(config, "workerinput")
        self.local_manifest: dict[str, Any] | None = None
        self.worker_manifests: list[tuple[str, dict[str, Any] | None]] = []
        self.worker_errors: list[str] = []
        self.file_durations: dict[str, float] = defaultdict(float)
        self.unit_durations: dict[str, float] = defaultdict(float)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(
        self,
        session: pytest.Session,
        config: pytest.Config,
        items: list[pytest.Item],
    ) -> None:
        _ = session
        if self.partition == "parallel":
            serial_items = [it for it in items if it.get_closest_marker("serial") is not None]
            parallel_items = [it for it in items if it.get_closest_marker("serial") is None]
            serial_nodeids = [it.nodeid for it in serial_items]
            serial_files = sorted({_rel_file(it, config.rootpath) for it in serial_items})
            manifest = {"nodeids": serial_nodeids, "files": serial_files}
            self.local_manifest = manifest
            if hasattr(config, "workeroutput"):
                config.workeroutput["gate_serial_manifest"] = manifest
            if serial_items:
                config.hook.pytest_deselected(items=serial_items)
            items[:] = reorder_and_group_items(
                parallel_items,
                config.rootpath,
                self.file_durations_in,
                self.unit_durations_in,
                apply_xdist_groups=True,
            )
            return

        if self.partition == "serial":
            if not self.manifest_path:
                raise pytest.UsageError(
                    "--gate-partition=serial requires --gate-serial-manifest"
                )
            p = Path(self.manifest_path)
            if not p.is_file():
                raise pytest.UsageError(f"serial manifest missing: {p}")
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise pytest.UsageError(f"unreadable serial manifest {p}: {exc}") from exc
            if not isinstance(data, dict) or data.get("ok") is not True:
                raise pytest.UsageError(f"invalid serial manifest {p}")
            expected = sorted(data.get("nodeids", []))
            actual = sorted(it.nodeid for it in items)
            if actual != expected:
                missing = sorted(set(expected) - set(actual))
                extra = sorted(set(actual) - set(expected))
                raise pytest.UsageError(
                    "serial partition node ID mismatch against parallel-phase manifest: "
                    f"expected {len(expected)}, collected {len(actual)} "
                    f"(missing={missing[:5]}, extra={extra[:5]})"
                )

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any, error: Any) -> None:
        if self.is_worker:
            return
        wid = getattr(getattr(node, "gateway", None), "id", "?")
        if error is not None:
            self.worker_errors.append(f"worker {wid} exited with error: {error}")
        workeroutput = getattr(node, "workeroutput", None)
        manifest = (
            workeroutput.get("gate_serial_manifest")
            if isinstance(workeroutput, dict)
            else None
        )
        self.worker_manifests.append((str(wid), manifest))

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if self.is_worker or not self.durations_out:
            return
        if report.when in ("setup", "call", "teardown"):
            dur = float(getattr(report, "duration", 0.0) or 0.0)
            rel = report.nodeid.split("::", 1)[0]
            self.file_durations[rel] += dur
            if rel in ITEM_SPLIT_FILES:
                self.unit_durations[report.nodeid] += dur

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        _ = exitstatus
        if self.is_worker:
            return

        if self.partition == "parallel" and self.manifest_path:
            manifest_out = Path(self.manifest_path)
            using_xdist = bool(getattr(self.config.option, "numprocesses", None))
            resolved: dict[str, Any] | None = None
            err: str | None = None

            if using_xdist:
                if self.worker_errors:
                    err = "; ".join(self.worker_errors)
                elif not self.worker_manifests:
                    err = "no xdist worker reported a serial manifest"
                else:
                    first = self.worker_manifests[0][1]
                    if not isinstance(first, dict):
                        err = f"worker {self.worker_manifests[0][0]} omitted serial manifest"
                    else:
                        for wid, m in self.worker_manifests[1:]:
                            if m != first:
                                err = (
                                    f"worker {wid} disagreed on serial manifest "
                                    f"({m!r} != {first!r})"
                                )
                                break
                        if err is None:
                            resolved = {
                                "ok": True,
                                "nodeids": list(first["nodeids"]),
                                "files": list(first["files"]),
                                "workers": len(self.worker_manifests),
                            }
            else:
                if isinstance(self.local_manifest, dict):
                    resolved = {
                        "ok": True,
                        "nodeids": list(self.local_manifest["nodeids"]),
                        "files": list(self.local_manifest["files"]),
                        "workers": 1,
                    }
                else:
                    err = "parallel partition did not collect a serial manifest"

            if err is not None:
                print(f"gate-pytest-plugin: {err}", file=sys.stderr)
                if session.exitstatus in (0, 5):
                    session.exitstatus = 1
            elif resolved is not None:
                _atomic_write_json(manifest_out, resolved)

        if self.durations_out and (self.file_durations or self.unit_durations):
            _atomic_write_json(
                Path(self.durations_out),
                {
                    "files": {k: round(v, 4) for k, v in sorted(self.file_durations.items())},
                    "units": {k: round(v, 4) for k, v in sorted(self.unit_durations.items())},
                },
            )


def pytest_configure(config: pytest.Config) -> None:
    # Register xdist_group even when running with `-p no:xdist` under `--strict-markers`.
    config.addinivalue_line(
        "markers", "xdist_group(name): group tests on one xdist worker (--dist loadgroup)"
    )
    if any(
        config.getoption(opt)
        for opt in (
            "--gate-partition",
            "--gate-serial-manifest",
            "--gate-durations-in",
            "--gate-durations-out",
        )
    ):
        config.pluginmanager.register(_GatePlugin(config), name="aeroforge_gate_plugin")
