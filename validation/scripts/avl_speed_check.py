"""Audit measured pairs without rerunning either solver. Exit nonzero on any miss."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

# Fixed before timing. Allow binary64 dense-solve and output roundoff on
# coefficients, plus conditioning of differences and eigenvalues on diagnostics.
AERO = 1e-9
DERIVED = 1e-7


def _compare(a: Any, b: Any, path: str, tol: float, issues: list[str]) -> None:
    if type(a) is not type(b):
        issues.append(f"{path} type mismatch")
    elif isinstance(a, dict):
        if a.keys() != b.keys():
            issues.append(f"{path} key mismatch")
        for k in a.keys() & b.keys():
            _compare(a[k], b[k], f"{path}/{k}", tol, issues)
    elif isinstance(a, list):
        if len(a) != len(b):
            issues.append(f"{path} length mismatch")
        for i, (x, y) in enumerate(zip(a, b, strict=False)):
            label = x.get("node", x.get("path", i)) if isinstance(x, dict) else i
            _compare(x, y, f"{path}/{str(label).lstrip('/')}", tol, issues)
    elif isinstance(a, float):
        if abs(a - b) > tol * max(1, abs(a)) or not (math.isfinite(a) and math.isfinite(b)):
            issues.append(f"{path} {a} vs {b}")
    elif a != b:
        issues.append(f"{path} {a} vs {b}")


def _navion(data: dict[str, Any]) -> dict[str, Any]:
    # Only identity fields may vary. Require the correct digest before
    # removing the executable identity and its dependent graph hashes.
    summary = data["summary"]
    steps = summary["steps"]
    solver = steps["4_aerodynamics"]["solvers"]["derivatives"]
    if solver.pop("version") != "3.52+sha256:" + data["sha256"]:
        raise ValueError("incorrect solver provenance")
    for constraint in steps["6_performance"]["constraints"]["constraints"]:
        for item in constraint["inputs"]:
            item.pop("key")
    return summary


def _wing(ref: Path, fast: Path, issues: list[str], names: set[str]) -> None:
    grids = {"12x24x29.npz", "24x48x29.npz", "24x96x11.npz"}
    if names:
        if len(names) != 7:
            raise ValueError("missing wing")
        grids = {f"{name}.npz" for name in names}
    for folder in (ref, fast):
        if {p.name for p in folder.glob("*.npz")} != grids:
            raise ValueError(f"missing or unexpected grid in {folder}")
    for grid in sorted(grids):
        with np.load(ref / grid) as a, np.load(fast / grid) as b:
            if set(a.files) != set(b.files) or not a.files:
                raise ValueError(f"{grid} quantity mismatch")
            worst = 0.0
            for key in a.files:
                x, y = a[key], b[key]
                if x.shape != y.shape or x.dtype != y.dtype:
                    raise ValueError(f"{grid}/{key} array mismatch")
                if x.dtype == bool:
                    if not np.array_equal(x, y):
                        issues.append(f"{grid}/{key} classification mismatch")
                    continue
                finite = np.isfinite(x)
                if any(
                    not np.array_equal(f(x), f(y)) for f in (np.isnan, np.isposinf, np.isneginf)
                ):
                    issues.append(f"{grid}/{key} nonfinite mismatch")
                diff = np.abs(x[finite] - y[finite])
                worst = max(worst, float(diff.max(initial=0)))
                tol = DERIVED if key.endswith(("_num_err", "_num_order")) else AERO
                if np.any(diff > tol * np.maximum(1, np.abs(x[finite]))):
                    issues.append(f"{grid}/{key} difference above tolerance")
            print(grid, len(a.files), "arrays, max absolute difference", worst)


def audit(folder: Path) -> None:
    """Compare every quantity and diagnostic, including unstable relative changes."""
    refs = sorted(folder.glob("*-reference"))
    if not refs or len(refs) != len(list(folder.glob("*-candidate"))):
        raise ValueError("expected complete pairs")
    failures = 0
    first: dict[str, Path] = {}
    for ref in refs:
        fast = folder / ref.name.replace("-reference", "-candidate")
        a, b = (json.loads((p / "measurement.json").read_text()) for p in (ref, fast))
        if a["sha256"] == b["sha256"]:
            raise ValueError("identical executables")
        issues: list[str] = []
        for label, folder_path, data in (("reference", ref, a), ("candidate", fast, b)):
            if label not in first:
                first[label] = folder_path
                continue
            prior = json.loads((first[label] / "measurement.json").read_text())
            if any(data.get(k) != prior.get(k) for k in ("sha256", "aero", "summary")):
                issues.append(f"{folder_path.name} changed between repetitions")
            for file in first[label].glob("*.npz"):
                with np.load(file) as before, np.load(folder_path / file.name) as after:
                    for key in before.files:
                        if not np.array_equal(before[key], after[key], equal_nan=True):
                            issues.append(
                                f"{folder_path.name}/{file.name}/{key} changed between repetitions"
                            )
        study = "seven_wings" in a["seconds"]
        _wing(ref, fast, issues, set(a["aero"]) if study else set())
        _compare(a["aero"], b["aero"], "aero", AERO, issues)
        if study:
            for issue in sorted(issues):
                print(issue)
            failures += len(issues)
            continue
        x, y = _navion(a), _navion(b)
        _compare(x, y, "summary", DERIVED, issues)
        for s in (x, y):
            if not s["steps"]["12_report"]["content_hash_reproducible"]:
                issues.append("report hash mismatch")

        def signs(s: dict[str, Any]) -> dict[str, int]:
            return {m["label"]: int(np.sign(m["re"])) for m in s["steps"]["7_stability"]["modes"]}

        if signs(x) != signs(y):
            issues.append("mode stability changed")
        print(ref.name, y["validation"]["counts"], "differences outside tolerance", len(issues))
        for issue in sorted(issues):
            print(issue)
        failures += len(issues)
    if failures:
        raise SystemExit(f"{failures} differences outside tolerance across {len(refs)} pairs")


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
