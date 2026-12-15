"""Time paired external AVL builds, then audit their outputs with avl_speed_check.py.

Use a new output directory. Each measurement includes translation, process
startup, solver I/O and normalization. The Navion timer wraps run_slice itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path
from statistics import median
from time import perf_counter
from typing import Any
from unittest.mock import patch

import numpy as np

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))
import benchlib
import navion_slice
import score

ROOT = Path(__file__).resolve().parents[2]


def _study(out: Path, digest: str) -> dict[str, float]:
    """Run all seven matched-Re cases with the full five-lattice study."""
    cases = [c for c in benchlib.load_cases() if c["id"].startswith("neely1947.wing-")]
    if len(cases) != 7:
        raise ValueError("expected all seven TN 1270 smooth wings")
    mach = score.WING_MACH
    FlightCondition.from_mach(mach)  # load ISA before either timer
    records = {}
    arrays = {}

    def capture(sid: str, view: dict, settings: dict) -> Any:
        result = execute(AvlAdapter(), view, {**settings, "options": {"nchord": 24, "nspan": 48}})
        arrays[view["aircraft"].meta.name] = result.values
        return result

    start = perf_counter()
    for case in cases:
        block = next(b for b in case["measurements"] if b["conditions"].get("reynolds"))
        re = block["conditions"]["reynolds"]
        name = case["id"]
        pred = score.wing_at_test_reynolds("avl", case, re, mach, capture)[0]
        indicator = pred.pop("_indicator")
        records[name] = {
            **pred,
            "unconverged": indicator["unconverged"],
            "lattices": indicator["lattices"],
        }
        print(out.name, name, pred["CL_alpha"], flush=True)
    times = {"seven_wings": perf_counter() - start}
    for name, values in arrays.items():
        np.savez(out / f"{name}.npz", **values)
    data = {"sha256": digest, "seconds": times, "aero": records}
    (out / "measurement.json").write_text(json.dumps(data, sort_keys=True, allow_nan=False))
    return times


def _measure(tools: Path, out: Path, digest: str, study: bool) -> dict[str, float]:
    out.mkdir()
    detected = AvlAdapter().detect()
    if (
        not detected.available
        or detected.executable_sha256 != digest
        or Path(detected.location).resolve() != (tools / "bin/avl").resolve()
    ):
        raise RuntimeError(f"Unexpected AVL for {tools}: {detected}")
    if study:
        return _study(out, digest)
    case = next(c for c in benchlib.load_cases() if c["id"].startswith("neely1947.wing-"))
    mach = score.WING_MACH
    re = next(
        b["conditions"]["reynolds"] for b in case["measurements"] if b["conditions"].get("reynolds")
    )
    scaled = score.scaled_wing_case(case, re / score.sea_level_reynolds(case, mach))
    view = {
        "aircraft": score.wing_aircraft(scaled),
        "moment_ref_struct": scaled["geometry"]["reference"]["moment_ref_m"],
    }
    speed = FlightCondition.from_mach(mach).velocity
    a = score.WING_ALPHAS
    fit = (a >= score.WING_FIT[0]) & (a <= score.WING_FIT[1])
    times = {}
    for nc, ns, angles in [(12, 24, a), (24, 48, a), (24, 96, a[fit])]:
        # Isolated meshes, not a substitute for the separate convergence study.
        name = f"{nc}x{ns}x{len(angles)}"
        settings = {
            "options": {"nchord": nc, "nspan": ns},
            "conditions": [{"velocity": speed, "alpha": math.radians(x)} for x in angles],
            "strips": False,
            "hinge_moments": False,
            "derivatives": True,
            "derivative_vars": ["alpha"],
            "convergence": False,
        }
        start = perf_counter()
        result = execute(AvlAdapter(), view, settings)
        times[name] = perf_counter() - start
        win = (angles >= score.WING_FIT[0]) & (angles <= score.WING_FIT[1])
        slope, _ = score.linear_fit(angles[win], result["CL"][win])
        print(out.name, case["id"], name, times[name], "s, slope /deg", slope, flush=True)
        np.savez(out / f"{name}.npz", **result.values)
    start = perf_counter()
    run = navion_slice.run_slice(out)
    times["navion"] = perf_counter() - start
    times.update({k: run["timing"][k] for k in ("run_all", "rerun", "report")})
    solver = run["summary"]["steps"]["4_aerodynamics"]["solvers"]["derivatives"]
    if not solver["version"].endswith(digest):
        raise RuntimeError(f"Unexpected graph solver: {solver}")
    data = {
        "summary": run["summary"],
        "sha256": digest,
        "seconds": times,
        "aero": {n: run["results"][n]["outputs"] for n in ("aero_lattice", "derivatives")},
    }
    (out / "measurement.json").write_text(json.dumps(data, sort_keys=True, allow_nan=False))
    print(out.name, times, flush=True)
    return times


def main() -> None:
    """Measure median wall seconds for each build with alternating run order."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path, help="reference tools directory")
    parser.add_argument("output", type=Path)
    parser.add_argument("--candidate", type=Path, default=ROOT / ".tools")
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument(
        "--study", action="store_true", help="time all seven wings with refinement instead"
    )
    args = parser.parse_args()
    builds = {"reference": args.reference.resolve(), "candidate": args.candidate.resolve()}
    hashes = {
        k: hashlib.sha256((v / "bin/avl").read_bytes()).hexdigest() for k, v in builds.items()
    }
    if args.pairs < 1 or len(set(hashes.values())) != 2:
        parser.error("use at least one pair and two distinct AVL binaries")
    args.output.mkdir(parents=True)
    print(hashes, "OMP_NUM_THREADS", os.getenv("OMP_NUM_THREADS"), flush=True)
    timings: dict[str, list[dict[str, float]]] = {k: [] for k in builds}
    for i in range(args.pairs):
        for k in reversed(builds) if i % 2 else builds:
            with patch.dict(os.environ, AEROFORGE_TOOLS_DIR=str(builds[k])):
                timings[k].append(
                    _measure(builds[k], args.output.resolve() / f"{i}-{k}", hashes[k], args.study)
                )
    for workload in timings["reference"][0]:
        ref, fast = (median(row[workload] for row in rows) for rows in timings.values())
        print(f"{workload}  {ref:.6f} s  {fast:.6f} s  {ref / fast:.2f}x")
    from avl_speed_check import audit

    audit(args.output)


if __name__ == "__main__":
    main()
