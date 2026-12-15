"""Measure Navion mesh sensitivity at the saved derivative trim, without retrimming.

Run after examples/navion_slice.py, passing its summary.json. The three meshes
share the same aircraft, flight state, control commands and CG. Run AVL's own
multilevel study on each mesh. Body-axis flags are propagated to every rotated
quantity that uses them. A lack of flags does not bound numerical error.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from aeroforge.analyses._atmosphere import dynamic_viscosity, isa
from aeroforge.analyses.nodes._lateral import buildup, fin_off
from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero.avl import AvlAdapter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples"))
import navion_slice as navion

# Five surface halves. Doubling either count would need 5*16*64 = 5120
# vortices, above AVL 3.52 NVMAX=5000 (src/ADIMEN.INC). Increasing by half
# fits and retains divisibility by four for AVL's directional lattice study.
GRIDS = ((16, 32), (24, 32), (16, 48))

# Reproduction only, not a physics tolerance. Same trim, deck and solver.
# Allow ~10 x 2560 binary64 epsilons for accumulation over the base mesh
# and conversion to stability axes, using a unit scale near zero.
REPLAY_TOL = 10 * 2560 * sys.float_info.epsilon


def _inputs(key: str) -> tuple[str, ...]:
    # navion_slice._stability_axes rotates both moment and rate pairs.
    if key.startswith(("Cl_", "Cn_")):
        suffix = key[3:]
        if suffix in {"p", "r"}:
            return ("Cl_p", "Cl_r", "Cn_p", "Cn_r")
        return ("Cl_" + suffix, "Cn_" + suffix)
    return (key,)


def _run(summary: dict[str, Any], chord: int, span: int) -> dict[str, Any]:
    steps = summary["steps"]
    d = steps["4_aerodynamics"]["derivatives"]
    model = json.loads((navion.NAVION / "navion.aircraft.json").read_text())
    # Match the graph's sorted JSON-pointer traversal for AVL surface order.
    wings = model["geometry"]["wings"]
    model["geometry"]["wings"] = dict(sorted(wings.items()))
    condition = model["operating_conditions"][d["condition"]]
    grid = f"{chord}x{span}"
    options = {**steps["2_configuration"]["avl_corrections"], "nchord": chord, "nspan": span}
    aircraft = load_aircraft(model)
    cg = [d["cg_x"], d["cg_y"], d["cg_z"]]
    dt = condition.get("delta_isa", 0.0)
    settings = {
        "conditions": [
            {
                "alpha": d["alpha_trim"],
                "velocity": d["airspeed"],
                "altitude": d["altitude"],
                "delta_isa": dt,
            }
        ],
        "controls": {"elevator": d["elevator_trim"]},
        "options": options,
        "derivatives": True,
        "convergence": True,
    }
    view = {"aircraft": aircraft, "moment_ref_struct": cg}
    out = execute(AvlAdapter(), view, settings)
    study = out.settings["lattice_study"]
    if not study["enabled"] or study["lattices"][-1] != grid:
        raise RuntimeError(f"AVL did not complete the requested {grid} study: {study}")
    raw = {k: float(out[k][0]) for _, k, _, _ in navion._DERIVS}
    bad = set(study["unconverged"])
    converged = bool(out["lattice_converged"][0])
    hybrid = steps["2_configuration"].get("lateral_buildup")
    if hybrid:
        at = isa(d["altitude"], dt)
        re_m = at.density * d["airspeed"] / dynamic_viscosity(at.temperature)
        lat = buildup(aircraft, cg, d["alpha_trim"], d["mach"], re_m)
        bare, bare_options = fin_off(aircraft, options)
        reduced = execute(
            AvlAdapter(), {**view, "aircraft": bare}, {**settings, "options": bare_options}
        )
        aux = reduced.settings["lattice_study"]
        if not aux["enabled"] or aux["lattices"][-1] != grid:
            raise RuntimeError(f"Fin-off lattice study failed for {grid}")
        bare_bad = set(aux["unconverged"])
        converged = converged and bool(reduced["lattice_converged"][0])
        keys = [f"{k}_{v}" for k in ("CY", "Cl", "Cn") for v in ("beta", "p", "r")]
        raw.update(
            lat.apply(
                {k: float(out[k][0]) for k in keys},
                {k: float(reduced[k][0]) for k in keys},
                d["alpha_trim"],
            )
        )
    stability = {**raw, **navion._stability_axes(raw, d["alpha_trim"])}
    saved = {r["quantity"]: r for r in summary["validation"]["rows"]}
    values = {}
    for label, key, _, _ in navion._DERIVS:
        row = saved[label]
        x, ref, band = stability[key], row["teper"], row["band"]
        if not math.isfinite(x):
            raise ValueError(f"{grid}: nonfinite {label}")
        ok = math.copysign(1, x) == math.copysign(1, ref) and abs(x - ref) <= band
        flagged = sorted(bad.intersection(_inputs(key)))
        if hybrid:
            if key in {"CY_beta", "Cn_beta"}:
                flagged = []  # Empirical only at fixed trim.
            elif key in {"Cl_beta", "Cl_r", "Cn_r"}:
                flagged = ["fin-off:" + k for k in sorted(bare_bad.intersection(_inputs(key)))]
        values[label] = {
            "value": x,
            "units": "1" if key.endswith(("_p", "_q", "_r")) else "1/rad",
            "in_band": ok,
            "flagged_inputs": flagged,
        }
    return {
        "grid": grid,
        "vortices": out.settings["n_vortex"],
        "converged": converged,
        "CL": float(out["CL"][0]),
        "Cm": float(out["Cm"][0]),
        "values": values,
    }


def _verify(summary: dict[str, Any], base: dict[str, Any]) -> float:
    saved = {r["quantity"]: r for r in summary["validation"]["rows"]}
    d = summary["steps"]["4_aerodynamics"]["derivatives"]
    pairs = {k: (base[k], d[k + "_trim"]) for k in ("CL", "Cm")}
    for label, item in base["values"].items():
        row = saved[label]
        pairs[label] = (item["value"], row["slice"])
        if item["in_band"] != (row["status"] == "agree"):
            raise ValueError(f"Replay changed {label} verdict")
    for label, (actual, expected) in pairs.items():
        if not math.isclose(actual, expected, rel_tol=REPLAY_TOL, abs_tol=REPLAY_TOL):
            raise ValueError(f"Replay failed for {label}: {actual} vs {expected}")
    return max(abs(x - y) for x, y in pairs.values())


def main() -> None:
    """Report fixed-trim sensitivity of stability-axis derivatives, SI units."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="Navion summary.json")
    parser.add_argument("--json", type=Path, help="write all results and body-axis flags")
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text())
    base = _run(summary, *GRIDS[0])
    error = _verify(summary, base)
    print(
        f"Base replay max absolute difference {error:.4g}, tolerance {REPLAY_TOL:.4g}", flush=True
    )
    meshes = [base] + [_run(summary, *grid) for grid in GRIDS[1:]]
    for mesh in meshes:
        vals = mesh["values"]
        print(
            f"{mesh['grid']}: {mesh['vortices']} vortices, converged={mesh['converged']}, "
            f"{sum(item['in_band'] for item in vals.values())}/{len(vals)} in band, "
            f"{sum(bool(item['flagged_inputs']) for item in vals.values())} with flagged inputs"
        )
    print("Stability axes. * = unconverged input, ! = outside the original band or wrong sign.")
    print("quantity   units       16x32         24x32         16x48        Δchord         Δspan")
    for label, item in base["values"].items():
        entries = [m["values"][label] for m in meshes]
        fields = "".join(
            f"{v['value']:+12.7f}{'*' if v['flagged_inputs'] else ' '}{' ' if v['in_band'] else '!'}"
            for v in entries
        )
        delta = [v["value"] - item["value"] for v in entries[1:]]
        print(f"{label:10s} {item['units']:5s} {fields} {delta[0]:+13.5g} {delta[1]:+13.5g}")
    if args.json:
        args.json.write_text(
            json.dumps(meshes, allow_nan=False, indent=2, ensure_ascii=False) + "\n"
        )


if __name__ == "__main__":
    main()
