# SPDX-License-Identifier: CC0-1.0
"""M2 vertical slice: the Ryan/North American Navion end to end through the AeroForge Python API.

The twelve steps, each a call to the service API (the same calls the HTTP API, the MCP tools
and the web IDE make):

 1. mission requirements       the model's requirements and their constraint traceability
 2. parametric configuration   project from the public-data model, fixed-wing graph template
 3. geometry and 3-D view      lofted viewport mesh (the web IDE draws the same payload)
 4. aerodynamics               AeroBuildup α sweep, drag polar, AVL derivatives at trim
 5. mass and propulsion        mass build-up, propeller thrust table
 6. performance                flight envelope, mission (range with reserve), constraints
 7. stability                  static margin (AVL α sweep), derivatives, 6-DOF trim and modes
 8. 6-DOF flight simulation    elevator doublet from trim
 9. parameter change           horizontal-tail chord edited with a unit ("ft")
10. incremental recompute      only the analyses that depend on the edit run again
11. revision comparison        model diff, result deltas, constraint deltas
12. report with provenance     HTML/Markdown/JSON evidence with a content hash

It then compares the derivatives, trim and modes with the published Navion data using the
tolerances in ``validation()`` below. The example configures experimental section slopes,
a sealed flap response, joined tail and a fuselage pitch correction on both AVL nodes.
It also iterates the derivative trim, enables trailing-leg forces and combines full
and fin-off AVL with an experimental DATCOM lateral buildup. See docs/modules/navion-lateral.md.
The current example uses DATCOM wing yaw due to roll and Shivers' measured
aileron response. Use ``--unassisted`` to omit the tunnel transfer, ``--previous``
to reproduce the earlier hybrid or ``--lattice-only`` for the previous corrected example and ``--baseline``
for the unmodified fixed-wing template. See docs/modules/avl-corrections.md.

Usage (from a clean checkout)::

    uv sync --all-extras --all-groups
    JOBS=4 bash scripts/build_avl.sh          # project-local AVL 3.52 (.tools/bin/avl)
    uv run python examples/navion_slice.py --out runs/navion-slice

Writes into ``--out``: ``summary.json`` (every result, deterministic: two runs give identical
files), ``provenance.json`` (revision ids and report hashes, which carry commit times),
``validation.md`` (the comparison table), ``timing.json`` (wall times), and the project with
its report under ``home/``.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
NAVION = ROOT / "data" / "reference" / "navion"
#: Step-9 edit: horizontal-tail root chord, written with a unit (Fig. X-1 scale: 3.93 ft).
HTAIL_CHORD = "/geometry/wings/htail/sections/0/chord"
HTAIL_CHORD_NEW = "4.3 ft"


# =============================================================================================
# the slice
# =============================================================================================
def _results(svc: Any, pid: str, rev: str) -> dict[str, dict[str, Any]]:
    return {r["node"]: r for r in svc.get_results(pid, rev)["results"]}


def _out(res: dict[str, dict[str, Any]], node: str) -> dict[str, Any]:
    r = res[node]
    if r["state"] != "fresh" or r["outputs"] is None:
        raise RuntimeError(f"node {node!r} is {r['state']}: {r.get('error')}")
    return r["outputs"]


def shivers_aileron() -> dict[str, Any]:
    """Convert Shivers' clean-wing chart readings to L/q [m²] and slopes [/rad]."""
    from aeroforge.analyses.nodes._yaw import AileronYawData, wing_identity
    from aeroforge.model import load_aircraft

    data = json.loads((NAVION / "shivers-aileron.json").read_text())
    lift, controls = data["fig12a"], data["fig26"]
    w = data["thrust_coefficient"] / lift["thrust_upper"]
    area = data["area_ft2"] * 0.3048**2
    scale = math.degrees(0.001 / controls["pixels_per_milli_per_degree"])
    loading = [
        area * (lift["zero_y"] - ((1 - w) * low + w * high)) / lift["pixels_per_cl"]
        for low, high in zip(lift["zero_thrust_y"], lift["upper_thrust_y"], strict=True)
    ]
    return AileronYawData(
        wing_sha256=wing_identity(load_aircraft(json.loads((NAVION / "navion.aircraft.json").read_text()))),
        moment_z=data["moment_z_ft"] * 0.3048,
        source=data["source"], moment_fraction=data["moment_fraction"], lift_area=tuple(loading),
        roll=tuple(scale * p for p in controls["roll_px"]),
        yaw=tuple(scale * p for p in controls["yaw_px"]),
    ).model_dump(mode="json")


def run_slice(
    out_dir: Path, *, baseline: bool = False, trailing_leg_forces: bool = False,
    lattice_only: bool = False, previous: bool = False, unassisted: bool = False,
) -> dict[str, Any]:
    """Run the twelve steps; return the summary (deterministic) and the timings."""
    hybrid = not (baseline or trailing_leg_forces or lattice_only)
    roll_yaw = hybrid and not previous
    aileron = shivers_aileron() if roll_yaw and not unassisted else None
    if sum((baseline, trailing_leg_forces, lattice_only, previous, unassisted)) > 1:
        raise ValueError("Navion variants are mutually exclusive")
    from aeroforge.service import AeroForgeService

    sys.path.insert(0, str(NAVION))
    import build_model  # data/reference/navion/build_model.py

    home = out_dir / "home"
    if home.exists():
        shutil.rmtree(home)
    svc = AeroForgeService(home=home)
    if svc.plugins.problems:
        raise RuntimeError(f"plugin discovery problems: {svc.plugins.problems}")
    me = svc.local_session()
    t: dict[str, float] = {}
    s: dict[str, Any] = {"steps": {}}
    prov: dict[str, Any] = {}  # run-specific: revision ids carry commit times
    t0 = time.perf_counter()

    # 2. configuration: the model is rebuilt from the transcribed public data and must equal
    #    the committed file (no hand edits)
    model = build_model.build()
    committed = json.loads((NAVION / "navion.aircraft.json").read_text())
    if json.loads(json.dumps(model)) != committed:
        raise RuntimeError("navion.aircraft.json differs from build_model.build(): regenerate it")
    proj = svc.create_project("navion-slice", model=model, template="auto", by=me,
                              message="Navion from public data (Suit, Teper, Fig. X-1)")
    pid, rev_a = proj["id"], proj["head"]
    graph = svc.get_graph_definition(pid)
    options: dict[str, Any] = {}
    if not baseline:
        # Resolve slope factors from the current airfoils on every edit.
        # The 6410 substitute at the tip exceeds R824's 4% camber evidence.
        options = {
            "claf_by_airfoil": "smooth_naca",
            "sealed_plain_flaps": "section_force",
            "slender_body_pitch": True,
            "join_partial_tails": True,
        }
        if trailing_leg_forces or hybrid:
            options["trailing_leg_forces"] = True
        if roll_yaw:
            options.update(
                sealed_plain_flaps="lattice_section_force",
                nchord=16, nspan=44, nspan_by_surface={"htail": 20, "fin": 20},
                cspace=0.0, sspace=-2.0, vortex_core=[0.0, 0.0001],
            )
        for node in graph["definition"]["nodes"]:
            if node["solver"] == "avl":
                node["settings"]["options"].update(options)
                if node["type"] == "aero.derivatives":
                    node["settings"]["refine_trim"] = True
                    node["settings"]["lateral_buildup"] = hybrid
                    if roll_yaw:
                        node["settings"]["roll_yaw"] = True
                        node["settings"]["aileron_yaw"] = aileron
        graph = svc.set_graph_definition(pid, graph["definition"], by=me)
    prov.update(project=pid, revision_a=rev_a)
    s["steps"]["2_configuration"] = {
        "template": svc.open_project(pid)["graph"]["template"],
        "nodes": graph["order"],
        "avl_corrections": options,
        "lateral_buildup": hybrid,
        "roll_yaw": roll_yaw,
        "aileron_yaw": aileron,
        "unavailable": graph["unavailable"],
    }

    # 1. requirements (with their constraint traceability)
    s["steps"]["1_requirements"] = svc.get_requirements(pid, rev_a)["requirements"]
    t["setup"] = time.perf_counter() - t0

    # 3. geometry and viewport mesh
    t1 = time.perf_counter()
    mesh = svc.get_mesh(pid, rev_a)
    s["steps"]["3_geometry"] = {
        "mesh_sha256": mesh["mesh_sha256"],
        "frame": mesh["frame"]["name"],
        "units": mesh["units"],
        "components": {c["name"]: c["n_triangles"] for c in mesh["components"]},
    }
    t["mesh"] = time.perf_counter() - t1

    # 4–8: run the whole graph
    t1 = time.perf_counter()
    run_a = svc.run_analyses(pid, rev_a, by=me, wait=True, timeout=1800)
    t["run_all"] = time.perf_counter() - t1
    if run_a["state"] != "completed" or not run_a["result"]["ok"]:
        raise RuntimeError(f"analysis run failed: {run_a}")
    res = _results(svc, pid, rev_a)
    s["steps"]["4_aerodynamics"] = {
        "polar": {k: _out(res, "polar")[k] for k in ("cd0", "k", "cl_min_drag",
                                                    "max_lift_to_drag", "cl_fit_min",
                                                    "cl_fit_max")},
        "derivatives": _out(res, "derivatives"),
        "solvers": {n: res[n]["solver"] for n in ("aero", "derivatives")},
    }
    mass = _out(res, "mass")["cases"][0]
    s["steps"]["5_mass_propulsion"] = {
        "mass": mass["mass"]["value"],
        "cg": [mass["cg_x"]["value"], mass["cg_y"]["value"], mass["cg_z"]["value"]],
        "inertia": {k: mass[k]["value"] for k in ("ixx", "iyy", "izz", "ixz")},
        "propulsion_engines": _out(res, "propulsion")["n_engines"],
    }
    env, mis = _out(res, "envelope"), _out(res, "mission")
    s["steps"]["6_performance"] = {
        "envelope_rows": env["rows"],
        "service_ceiling": env["service_ceiling"],
        "mission_range": mis["range"],
        "mission_fuel_used": mis["fuel_used"],
        "mission_time": mis["time"],
        "requirement_checks": mis["requirement_checks"],
        "constraints": {k: v for k, v in svc.check_constraints(pid, rev_a).items()
                        if k != "revision"},
    }
    st, dyn = _out(res, "static_stability"), _out(res, "dynamics")
    s["steps"]["7_stability"] = {
        "static_margin": st["cases"][0]["static_margin"]["value"],
        "neutral_point_x": st["neutral_point_x"],
        "dynamics": {k: v for k, v in dyn.items() if k != "modes"},
        "modes": dyn["modes"],
    }
    sim = _out(res, "simulation")
    s["steps"]["8_simulation"] = {
        k: sim[k]
        for k in ("input_control", "max_alpha_change", "max_nz_change", "final_airspeed_change",
                  "final_altitude_change", "steps", "flagged_samples", "max_quaternion_norm_error")
    }
    s["steps"]["8_simulation"]["samples"] = len(sim["t"])

    # 9. parameter change (a human edit moves the head)
    t1 = time.perf_counter()
    edit = [{"op": "replace", "path": HTAIL_CHORD, "value": HTAIL_CHORD_NEW}]
    impact = svc.impact_preview(pid, edit)
    rev_b = svc.propose_change(pid, edit, message="htail root chord 4.3 ft", by=me)["revision"]["id"]
    status = svc.graph_status(pid, rev_b)
    prov["revision_b"] = rev_b
    s["steps"]["9_change"] = {
        "edit": edit,
        "stored_value_m": svc.get_model(pid, rev_b, path=HTAIL_CHORD)["model"],
        "impact": {k: v for k, v in impact.items() if k != "base"},
        "stale": sorted(n["node"] for n in status["nodes"] if n["state"] != "fresh"),
    }

    # 10. incremental recompute
    run_b = svc.run_analyses(pid, rev_b, by=me, wait=True, timeout=1800)
    t["rerun"] = time.perf_counter() - t1
    if run_b["state"] != "completed" or not run_b["result"]["ok"]:
        raise RuntimeError(f"re-run failed: {run_b}")
    s["steps"]["10_recompute"] = {
        "executed": sorted(run_b["result"]["executed"]),
        "cached": sorted(run_b["result"]["cached"]),
    }

    # 11. comparison
    cmp_ = svc.compare_revisions(pid, rev_a, rev_b)
    s["steps"]["11_compare"] = {k: v for k, v in cmp_.items() if k not in ("a", "b")}

    # 12. report with provenance, generated twice: identical content hash
    t1 = time.perf_counter()
    rep = svc.generate_report(pid, rev_b, compare_to=rev_a, by=me)
    rep2 = svc.generate_report(pid, rev_b, compare_to=rev_a, by=me)
    t["report"] = time.perf_counter() - t1
    prov.update(report_content_sha256=rep["content_sha256"],
                report_content_sha256_regenerated=rep2["content_sha256"], report_path=rep["path"])
    s["steps"]["12_report"] = {
        "content_hash_reproducible": rep["content_sha256"] == rep2["content_sha256"],
        "files": rep["files"],
        "compliance_counts": rep["compliance_counts"],
    }
    s["validation"] = validation(s, res)
    t["total"] = time.perf_counter() - t0
    return {"home": home, "summary": s, "provenance": prov, "timing": t, "results": res,
            "model": svc.get_model(pid, rev_a)["model"]}


# =============================================================================================
# comparison with the published data
# =============================================================================================
def _ref() -> dict[str, float]:
    data = json.loads((NAVION / "source-data.json").read_text())
    return {v["id"]: v["value"] for v in data["values"] if isinstance(v["value"], int | float)}


def _stability_axes(d: dict[str, Any], alpha: float) -> dict[str, float]:
    """The AVL body-axis lateral derivatives rotated to stability axes at ``alpha``
    (rotation about y by α: L_s = L c + N s, N_s = N c − L s, p_s = p c + r s, r_s = r c − p s;
    p̂ and r̂ share b/2V). Longitudinal derivatives are axis-independent here."""
    c, s_ = math.cos(alpha), math.sin(alpha)
    lb, nb = d["Cl_beta"], d["Cn_beta"]
    lp, lr, np_, nr = d["Cl_p"], d["Cl_r"], d["Cn_p"], d["Cn_r"]
    out = {
        "Cl_beta": lb * c + nb * s_,
        "Cn_beta": nb * c - lb * s_,
        "Cl_p": lp * c * c + (lr + np_) * c * s_ + nr * s_ * s_,
        "Cl_r": lr * c * c + (nr - lp) * c * s_ - np_ * s_ * s_,
        "Cn_p": np_ * c * c + (nr - lp) * c * s_ - lr * s_ * s_,
        "Cn_r": nr * c * c - (lr + np_) * c * s_ + lp * s_ * s_,
        "CY_beta": d["CY_beta"],
    }
    for ctl in ("aileron", "rudder"):
        ll, nn = d[f"Cl_delta_{ctl}"], d[f"Cn_delta_{ctl}"]
        out[f"Cl_delta_{ctl}"] = ll * c + nn * s_
        out[f"Cn_delta_{ctl}"] = nn * c - ll * s_
    out["CY_delta_rudder"] = d["CY_delta_rudder"]
    return out


#: (label, slice key, TEPER value or id, SUIT value or id or None, sign applied to references)
_DERIVS = (
    ("CL_α", "CL_alpha", "deriv.teper.CL_alpha", ("-", "deriv.suit.I.CZ_alpha")),
    ("Cm_α", "Cm_alpha", "deriv.teper.Cm_alpha", None),
    ("Cm_q", "Cm_q", "deriv.teper.Cm_q", ("+", "deriv.suit.I.Cm_q")),
    ("CL_δe", "CL_delta_elevator", "deriv.teper.CL_de", ("-", "deriv.suit.I.CZ_de")),
    ("Cm_δe", "Cm_delta_elevator", "teper:Cm_de", ("+", "deriv.suit.I.Cm_de")),
    ("CY_β", "CY_beta", "deriv.teper.CY_beta", ("+", "deriv.suit.I.CY_beta")),
    ("Cl_β", "Cl_beta", "deriv.teper.Cl_beta", ("+", "deriv.suit.I.Cl_beta")),
    ("Cn_β", "Cn_beta", "deriv.teper.Cn_beta", ("+", "deriv.suit.I.Cn_beta")),
    ("Cl_p", "Cl_p", "deriv.teper.Cl_p", ("+", "deriv.suit.I.Cl_p")),
    ("Cn_p", "Cn_p", "deriv.teper.Cn_p", ("+", "deriv.suit.I.Cn_p")),
    ("Cl_r", "Cl_r", "deriv.teper.Cl_r", ("+", "deriv.suit.I.Cl_r")),
    ("Cn_r", "Cn_r", "deriv.teper.Cn_r", ("+", "deriv.suit.I.Cn_r")),
    ("Cl_δa", "Cl_delta_aileron", "-deriv.teper.Cl_da", ("-", "deriv.suit.I.Cl_da")),
    ("Cn_δa", "Cn_delta_aileron", "-deriv.teper.Cn_da", ("-", "deriv.suit.I.Cn_da")),
    ("CY_δr", "CY_delta_rudder", "deriv.teper.CY_dr", ("+", "deriv.suit.I.CY_dr")),
    ("Cl_δr", "Cl_delta_rudder", "deriv.teper.Cl_dr", ("+", "deriv.suit.I.Cl_dr")),
    ("Cn_δr", "Cn_delta_rudder", "deriv.teper.Cn_dr", ("+", "deriv.suit.I.Cn_dr")),
)


def _teper(ref: dict[str, float], key: str) -> float:
    if key == "teper:Cm_de":  # Mδe Iy / (q̄ S c̄), S = 184 ft²
        return ref["dimderiv.teper.Mde"] * ref["teper.Iy"] / (
            ref["teper.flight.qbar"] * ref["teper.S_fig"] * ref["teper.c"]
        )
    if key.startswith("-"):
        return -ref[key[1:]]
    return ref[key]


def validation(s: dict[str, Any], res: dict[str, dict[str, Any]]) -> dict[str, Any]:
    ref = _ref()
    d = _out(res, "derivatives")
    dyn = _out(res, "dynamics")
    stab = {**d, **_stability_axes(d, d["alpha_trim"])}
    rows = []
    for label, key, tkey, skey in _DERIVS:
        tv = _teper(ref, tkey)
        sv = None
        if skey is not None:
            sv = ref[skey[1]] * (-1.0 if skey[0] == "-" else 1.0)
        teper_band = 0.25 * abs(tv)
        band = max(teper_band, abs(tv - sv) if sv is not None else 0.0)
        val = float(stab[key])
        ok = abs(val - tv) <= band and math.copysign(1, val) == math.copysign(1, tv)
        rows.append({"kind": "derivative", "quantity": label, "slice": val, "teper": tv,
                     "suit": sv, "band": band, "teper_band": teper_band,
                     "status": "agree" if ok else "disagree"})
    rows.append({"kind": "derivative", "quantity": "Cm_α̇", "slice": 0.0,
                 "teper": ref["deriv.teper.Cm_alphadot"], "suit": None, "band": None,
                 "status": "not comparable",
                 "note": "quasi-steady vortex lattice: no α̇ term (named in advance)"})

    def mode(label: str, val: float | None, tv: float, rule: str, tol: float) -> dict[str, Any]:
        if val is None:
            return {"kind": "mode", "quantity": label, "slice": None, "teper": tv,
                    "status": "disagree", "note": "mode not identified"}
        if rule == "rel":
            ok, band = abs(val - tv) <= tol * abs(tv), tol * abs(tv)
        elif rule == "abs":
            ok, band = abs(val - tv) <= tol, tol
        else:  # same sign and within a factor tol
            ok = val * tv > 0 and max(abs(val), abs(tv)) <= tol * min(abs(val), abs(tv))
            band = None
        return {"kind": "mode", "quantity": label, "slice": val, "teper": tv, "band": band,
                "rule": rule, "status": "agree" if ok else "disagree"}

    tau = dyn["roll_time_constant"]
    spiral = dyn["spiral_eigenvalue"]
    rows += [
        mode("short-period ωn", dyn["short_period_wn"], ref["modes.teper.short_period.omega_n"],
             "rel", 0.25),
        mode("short-period ζ", dyn["short_period_zeta"], ref["modes.teper.short_period.zeta"],
             "abs", 0.10),
        mode("phugoid ωn", dyn["phugoid_wn"], ref["modes.teper.phugoid.omega_n"], "rel", 0.25),
        mode("phugoid ζ", dyn["phugoid_zeta"], ref["modes.teper.phugoid.zeta"], "abs", 0.05),
        mode("Dutch-roll ωn", dyn["dutch_roll_wn"], ref["modes.teper.dutch_roll.omega_n"],
             "rel", 0.25),
        mode("Dutch-roll ζ", dyn["dutch_roll_zeta"], ref["modes.teper.dutch_roll.zeta"],
             "abs", 0.10),
        mode("roll 1/T", None if tau is None else 1.0 / tau, ref["modes.teper.roll.inv_T"],
             "rel", 0.25),
        # Teper's 1/T_s > 0 is the stable root s = −1/T_s; the slice reports the root itself
        mode("spiral 1/T (−root)", None if spiral is None else -spiral,
             ref["modes.teper.spiral.inv_T"], "factor", 3.0),
    ]
    a0 = math.radians(ref["teper.flight.alpha0"])
    cl_ident = abs(d["cl_required"] - d["mass"] * 9.80665 / (d["q_dyn"] * d["reference_area"]))
    rows += [
        {"kind": "trim", "quantity": "α_trim (rad)", "slice": dyn["trim_alpha"], "teper": a0,
         "band": math.radians(1.0),
         "status": "agree" if abs(dyn["trim_alpha"] - a0) <= math.radians(1.0) else "disagree"},
        {"kind": "trim", "quantity": "CL_trim = W/(q̄S) identity", "slice": d["cl_required"],
         "teper": None, "band": 1e-6, "status": "check passed" if cl_ident <= 1e-6 * d[
             "cl_required"] else "check failed"},
    ]
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    # A sensitivity diagnostic. Never substitute it for the registered rule.
    suit_dependent = [r["quantity"] for r in rows if r["status"] == "agree"
                      and r["kind"] == "derivative"
                      and abs(r["slice"] - r["teper"]) > r["teper_band"]]
    return {"rows": rows, "counts": counts,
            "suit_dependent": suit_dependent,
            "teper_only_agreements": counts.get("agree", 0) - len(suit_dependent),
            "trim_residuals": {"CL": d["CL_trim"] - d["cl_required"], "Cm": d["Cm_trim"]},
            "lateral_buildup": s["steps"]["2_configuration"]["lateral_buildup"],
            "roll_yaw": s["steps"]["2_configuration"]["roll_yaw"],
            "aileron_yaw": s["steps"]["2_configuration"]["aileron_yaw"],
            "corrections": s["steps"]["2_configuration"]["avl_corrections"],
            "lattice_converged": d["lattice_converged"],
            "axes_note": "slice lateral derivatives rotated from AVL body axes to stability "
                         f"axes at α_trim = {math.degrees(d['alpha_trim']):.3f}°"}


def validation_markdown(v: dict[str, Any]) -> str:
    def f(x: Any) -> str:
        if x is None:
            return "—"
        return f"{x:.4g}" if isinstance(x, float) else str(x)

    model = ("Experimental AVL with NACA R824 section slopes, R721 sealed plain flaps "
             "with measured section response, R184 fuselage pitch and joined tail" if v["corrections"] else "Baseline AVL")
    if v.get("lateral_buildup"):
        model += " with trailing-leg forces and experimental DATCOM lateral buildup"
    elif v["corrections"].get("trailing_leg_forces"):
        model += " (trailing-leg force sensitivity enabled)"
    if v.get("roll_yaw"):
        model += " and DATCOM wing yaw due to roll"
    if v.get("aileron_yaw"):
        model += (". Data-assisted aileron yaw from Shivers TN D-5857 at matched wing loading. "
                  "Chart-reading uncertainty can change the verdict. Run --unassisted to omit it")
    counts = v["counts"]
    good = counts.get("agree", 0)
    total = good + counts.get("disagree", 0)
    residuals = v["trim_residuals"]
    lines = [f"{model}. {good}/{total} comparisons in band "
             "(17 derivatives, 8 modes, 1 trim angle).",
             f"At ±25% on derivatives alone, {v['teper_only_agreements']}/{total} agree. "
             f"Agreements relying on the Suit allowance include {', '.join(v['suit_dependent']) or 'none'}.",
             f"Derivative trim residuals ΔCL = {residuals['CL']:+.3e}, Cm = {residuals['Cm']:+.3e}.",
             f"Lattice study converged = {v['lattice_converged']}.", "",
             "Teper Cm_δe derives from Table X-D. Aileron signs are reversed for "
             "right trailing edge down, assuming per-side travel. The trim angle "
             "assumes a shared datum. The quasi-steady model omits pitch damping "
             "from α̇, which Teper includes in his modes.", "",
             "| Quantity | Slice | TEPER | SUIT | Band | Status |", "|---|---|---|---|---|---|"]
    for r in v["rows"]:
        lines.append(f"| {r['quantity']} | {f(r['slice'])} | {f(r.get('teper'))} | "
                     f"{f(r.get('suit'))} | {f(r.get('band'))} | {r['status']} |")
    lines.append("")
    lines.append(f"Counts: {v['counts']}. {v['axes_note']}.")
    return "\n".join(lines) + "\n"


# =============================================================================================
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=Path("navion-slice-out"))
    selection = ap.add_mutually_exclusive_group()
    selection.add_argument("--baseline", action="store_true", help="use the unmodified AVL template")
    selection.add_argument("--lattice-only", action="store_true",
                           help="previous corrected example without the lateral buildup")
    selection.add_argument("--trailing-leg-forces", action="store_true",
                           help="sensitivity run with AVL 3.52 trailing-leg forces enabled")
    selection.add_argument("--previous", action="store_true",
                           help="earlier hybrid using AVL roll rate and control derivatives")
    selection.add_argument("--unassisted", action="store_true",
                           help="omit the Shivers measured aileron yaw transfer")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    r = run_slice(a.out.resolve(), baseline=a.baseline, trailing_leg_forces=a.trailing_leg_forces,
                  lattice_only=a.lattice_only, previous=a.previous, unassisted=a.unassisted)
    s = r["summary"]
    (a.out / "summary.json").write_text(json.dumps(s, indent=1, sort_keys=True) + "\n")
    (a.out / "provenance.json").write_text(json.dumps(r["provenance"], indent=1, sort_keys=True) + "\n")
    (a.out / "timing.json").write_text(json.dumps(r["timing"], indent=1, sort_keys=True) + "\n")
    (a.out / "validation.md").write_text(validation_markdown(s["validation"]))
    st = s["steps"]
    print("M2 slice — Navion")
    print(f"  2  template {st['2_configuration']['template']!r}, nodes {st['2_configuration']['nodes']}")
    print(f"  1  requirements: {[r['id'] for r in st['1_requirements']]}")
    print(f"  3  mesh {st['3_geometry']['mesh_sha256'][:12]}…, components {st['3_geometry']['components']}")
    der = st["4_aerodynamics"]["derivatives"]
    print(f"  4  CD0 {st['4_aerodynamics']['polar']['cd0']:.4f}, CL_α {der['CL_alpha']:.3f}/rad,"
          f" Cm_α {der['Cm_alpha']:.3f}/rad (AVL at α_trim {math.degrees(der['alpha_trim']):.2f}°)")
    print(f"  5  mass {st['5_mass_propulsion']['mass']:.1f} kg")
    print(f"  6  range {st['6_performance']['mission_range'] / 1852:.0f} nmi,"
          f" ceiling {st['6_performance']['service_ceiling']:.0f} m")
    dy = st["7_stability"]["dynamics"]
    print(f"  7  SM {st['7_stability']['static_margin']:.3f} c̄; short period ωn {dy['short_period_wn']:.3f}"
          f" ζ {dy['short_period_zeta']:.3f}; Dutch roll ωn {dy['dutch_roll_wn']:.3f} ζ {dy['dutch_roll_zeta']:.3f}")
    print(f"  8  doublet: max Δα {math.degrees(st['8_simulation']['max_alpha_change']):.2f}°,"
          f" flagged samples {st['8_simulation']['flagged_samples']}")
    print(f"  9  {HTAIL_CHORD} = {HTAIL_CHORD_NEW} → {st['9_change']['stored_value_m']} m; stale {st['9_change']['stale']}")
    print(f" 10  re-ran {st['10_recompute']['executed']}; cached {st['10_recompute']['cached']}")
    print(f" 11  compare: {len(st['11_compare']['changes'])} model change(s), "
          f"{len(st['11_compare']['invalidated'])} invalidated analyses")
    pv = r["provenance"]
    print(f" 12  report {pv['report_content_sha256'][:12]}… (regenerated: "
          f"{pv['report_content_sha256_regenerated'][:12]}…) at {pv['report_path']}")
    print()
    print(validation_markdown(s["validation"]))
    print(f"wall time {r['timing']['total']:.1f} s; outputs in {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
