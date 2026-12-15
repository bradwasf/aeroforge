"""Measure Navion mesh sensitivity at the saved derivative trim, without retrimming.

Run after examples/navion_slice.py, passing its summary.json. The meshes
share the same aircraft, flight state, control commands and CG. Use AVL's multilevel
study wherever the strip counts divide by four. Otherwise show direct
changes only and report the convergence indicator as unavailable. Body-axis flags are propagated to every rotated
quantity that uses them. A lack of flags does not bound numerical error.
Use --directional with the revised example for independent three-level
checks of the final derivatives. This exits with status 1 for unresolved
indicators even when the direct mesh changes are small.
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
from aeroforge.analyses.nodes._yaw import AileronYawData, yaw_updates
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
    config = steps["2_configuration"]
    saved_options = config["avl_corrections"]
    options = {**saved_options, "nchord": chord, "nspan": span}
    sizes = {span}
    if overrides := saved_options.get("nspan_by_surface"):
        counts = {name: n * span // saved_options["nspan"] for name, n in overrides.items()}
        if any(counts[k] * saved_options["nspan"] != n * span for k, n in overrides.items()):
            raise ValueError("surface counts must scale exactly")
        options["nspan_by_surface"] = counts
        sizes.update(counts.values())
    grid = "/".join(f"{chord}x{n}" for n in sorted(sizes))
    assess = all(n % 4 == 0 for n in (chord, *sizes))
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
        "convergence": assess,
    }
    view = {"aircraft": aircraft, "moment_ref_struct": cg}
    out = execute(AvlAdapter(), view, settings)
    study = out.settings["lattice_study"]
    if assess and (not study["enabled"] or study["lattices"][-1] != grid):
        raise RuntimeError(f"AVL did not complete the requested {grid} study: {study}")
    raw = {k: float(out[k][0]) for _, k, _, _ in navion._DERIVS}
    bad = set(study.get("unconverged", []))
    converged = bool(out["lattice_converged"][0]) if assess else None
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
        if assess and not aux["enabled"]:
            raise RuntimeError(f"Fin-off lattice study failed for {grid}")
        bare_bad = set(aux.get("unconverged", []))
        converged = converged and bool(reduced["lattice_converged"][0])
        keys = [f"{k}_{v}" for k in ("CY", "Cl", "Cn") for v in ("beta", "p", "r")]
        raw.update(
            lat.apply(
                {k: float(out[k][0]) for k in keys},
                {k: float(reduced[k][0]) for k in keys},
                d["alpha_trim"],
            )
        )
    roll_yaw = config.get("roll_yaw", False)
    measured = config.get("aileron_yaw")
    wing_bad = set()
    if roll_yaw or measured:
        wing, wing_options = fin_off(aircraft, options, wing_only=True)
        isolated = execute(
            AvlAdapter(),
            {**view, "aircraft": wing},
            {**settings, "options": wing_options, "controls": {}},
        )
        iso = isolated.settings["lattice_study"]
        if assess and not iso["enabled"]:
            raise RuntimeError(f"Wing lattice study failed for {grid}")
        wing_bad = set(iso.get("unconverged", []))
        converged = converged and bool(isolated["lattice_converged"][0])
        raw["CY_delta_aileron"] = float(out["CY_delta_aileron"][0])
        data = AileronYawData.model_validate(measured) if measured else None
        raw.update(
            yaw_updates(
                aircraft,
                cg[0],
                cg[2],
                d["alpha_trim"],
                d["mach"],
                raw,
                {k: float(isolated[k][0]) for k in ("CL", "Cl_p", "Cn_p", "Cl_r", "Cn_r")},
                roll_yaw_enabled=roll_yaw,
                aileron=data,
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
        if key == "Cn_p" and roll_yaw:
            flagged.extend(
                "wing:" + k for k in sorted(wing_bad.intersection(("CL", *_inputs(key))))
            )
        if key == "Cn_delta_aileron" and measured:
            if "CL" in wing_bad:
                flagged.append("wing:CL")
            if "CY_delta_aileron" in bad:
                flagged.append("CY_delta_aileron")
        if not assess:
            flagged.append("not assessed")
        values[label] = {
            "value": x,
            "units": "1" if key.endswith(("_p", "_q", "_r")) else "1/rad",
            "in_band": ok,
            "flagged_inputs": flagged,
        }
    return {
        "grid": grid,
        "wing_CL": float(isolated["CL"][0]) if roll_yaw or measured else None,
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


def _directional(summary: dict[str, Any], meshes: list[dict[str, Any]]) -> bool:
    """Check each axis at two scales and sum changes without cancellation."""
    import numpy as np

    from aeroforge.solvers.aero.avl import CONVERGENCE_DEFAULTS as cfg
    from aeroforge.solvers.aero.avl import lattice_error

    base, intermediate_c, intermediate_s, double_c, double_s = meshes
    labels = list(base["values"])

    def values(mesh: dict[str, Any]) -> np.ndarray:
        return np.array([mesh["values"][key]["value"] for key in labels])

    x = values(base)
    tol = np.maximum(cfg["rel_tol"] * abs(x), cfg["abs_floor"])
    # Each call changes only chord count or all span counts together.
    quarter = (values(_run(summary, 4, 44)), values(_run(summary, 16, 11)))
    half = (values(_run(summary, 8, 44)), values(_run(summary, 16, 22)))
    double = (values(double_c), values(double_s))
    middle = abs(values(intermediate_c) - x) + abs(values(intermediate_s) - x)
    change = sum(abs(v - x) for v in double)
    coarse = sum(lattice_error(q, h, x, tol)[0] for q, h in zip(quarter, half, strict=True))
    # The second indicator is for the *doubled* grid. Transfer it back
    # to the reported grid by adding the observed change on each axis.
    finer = change + sum(lattice_error(h, x, d, tol)[0] for h, d in zip(half, double, strict=True))
    passed = True
    for name, error in (
        ("1.5x change", middle),
        ("2x change", change),
        ("quarter/half/base", coarse),
        ("half/base/double", finer),
    ):
        ok = np.isfinite(error) & (error <= tol)
        failed = [label for label, good in zip(labels, ok, strict=True) if not good]
        passed &= not failed
        finite = (error / tol)[np.isfinite(error)]
        maximum = f"{finite.max():.5g}" if finite.size else "none"
        print(
            f"{name}: {ok.sum()}/{len(labels)}, max finite fraction {maximum}, "
            f"unresolved or over limit: {', '.join(failed) or 'none'}"
        )
    return passed


def main() -> int:
    """Report fixed-trim sensitivity of stability-axis derivatives, SI units."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="Navion summary.json")
    parser.add_argument("--json", type=Path, help="write all results and body-axis flags")
    parser.add_argument("--directional", action="store_true", help="require separate axis checks")
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text())
    grids = GRIDS
    if summary["steps"]["2_configuration"].get("roll_yaw"):
        # Two half-wings plus three tail halves. At 2× in either
        # direction this is 2*16*(2*44 + 3*20) = 4736 vortices.
        grids = ((16, 44), (24, 44), (16, 66), (32, 44), (16, 88))
    elif args.directional:
        parser.error("--directional requires the revised roll-yaw configuration")
    base = _run(summary, *grids[0])
    error = _verify(summary, base)
    print(
        f"Base replay max absolute difference {error:.4g}, tolerance {REPLAY_TOL:.4g}", flush=True
    )
    meshes = [base] + [_run(summary, *grid) for grid in grids[1:]]
    for mesh in meshes:
        vals = mesh["values"]
        print(
            f"{mesh['grid']}: {mesh['vortices']} vortices, converged={mesh['converged']}, "
            f"{sum(item['in_band'] for item in vals.values())}/{len(vals)} in band, "
            f"{sum(bool(item['flagged_inputs']) for item in vals.values())} with flagged inputs"
        )
    print("Stability axes. * = unconverged input, ! = outside the original band or wrong sign.")
    print("quantity   units ", " ".join(f"{m['grid']:>14s}" for m in meshes), "max |Δ|/tol")
    from aeroforge.solvers.aero.avl import CONVERGENCE_DEFAULTS as cfg

    within = 0
    for label, item in base["values"].items():
        entries = [m["values"][label] for m in meshes]
        fields = "".join(
            f"{v['value']:+12.7f}{'*' if v['flagged_inputs'] else ' '}{' ' if v['in_band'] else '!'}"
            for v in entries
        )
        delta = [v["value"] - item["value"] for v in entries[1:]]
        tol = max(cfg["rel_tol"] * abs(item["value"]), cfg["abs_floor"])
        ratio = max(map(abs, delta)) / tol
        within += int(ratio <= 1)
        print(f"{label:10s} {item['units']:5s} {fields} {ratio:8.4f}")
    print(f"Direct changes within tolerance for {within}/{len(base['values'])} derivatives")
    if args.json:
        args.json.write_text(
            json.dumps(meshes, allow_nan=False, indent=2, ensure_ascii=False) + "\n"
        )
    if args.directional and not _directional(summary, meshes):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
