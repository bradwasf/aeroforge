"""Aerodynamic impact of the residual section-shape differences between the AeroSandbox
translation and the geometry module (feat/geometry 3ea0146), round-3 re-check of RC1.

Residual classes against 3ea0146 (derived and verified to 1e-15 m in
tests/verify_aero_r3_orientation.py on a local merge):

* T (twist at a kink, angle κ, twist θ): the mitre section stretches every û₀ offset by
  s = 1/cos(κ/2), AeroSandbox only the camber/thickness offsets, so the TE differs by
  c sin θ (s − 1). Emulated in AeroSandbox by giving the kink xsec twist θ' = atan(s tan θ) and
  chord c' = c √(cos²θ + s² sin²θ) (exact for LE and TE; the camber offsets are then rotated by
  θ' instead of θ, a second-order difference).
* M (y = 0 root of a mirrored surface with dihedral Γ): the geometry cuts the two halves at
  y = 0 (mitre), AeroSandbox ends each half normal to its panel; points move along the span by
  b tan Γ (b: the point's û₀ offset). Emulated by entering the surface tip to tip, so the root
  xsec takes the bisector frame ŷ with the normal stretched by 1/cos Γ — the mitre section for
  zero root twist — plus T at the root for its twist.

Configurations (synthetic, round numbers): V = mirrored V-tail Γ 35°, root on y = 0, root chord
1.0 m, tip 0.6 m, span 1.5 m (LE sweep 0.3 m), NACA 0012, incidence θ (−2° realistic, −10° the
geometry re-check's) behind a reference point 4 m ahead; K = mirrored wing, inner panel 2°
dihedral to y = 3 m, outer panel 10° to y = 6 m (κ = 8°), NACA 2412, chord 1.6 → 1.2 → 0.8 m,
twist 0 / −1° / −3°; W = mirrored flat wing to y = 5 m (chord 1.2 → 0.8, NACA 2412, twist 0 →
−2°) with a 75° winglet 0.8 m long (chord 0.8 → 0.4, twist −2° → −2°), κ = 75°.

Quantities: CL, Cm at α = 4°, β = 0; Cl at α = 4°, β = 4° (dihedral effect). Solvers with
their adapter defaults (VLM 10 × 10, LiftingLine 8; AeroBuildup) plus VLM 20 × 10 to show
resolution sensitivity. Criterion (report, written before running): must be flagged if
|ΔCL| > 0.5 % CL, |ΔCm| > 0.002 or |ΔCl| > 1 % Cl.

Usage: ``uv run python validation/scripts/verify_aero_r3_residuals.py``.
"""

from __future__ import annotations

import copy
import itertools
import math

import numpy as np

DEG = math.pi / 180.0


def _ac(wings, ref):
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "r3 residuals", "vehicle_class": "other",
                 "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": ref},
        "airfoils": {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}})


def _sec(le, c, tw_deg, af):
    return {"leading_edge": [float(v) for v in le], "chord": c, "twist": tw_deg * DEG,
            "airfoil": af}


def config(name, theta=-2.0):
    if name == "V":
        g = 35 * DEG
        w = {"role": "other", "sections": [
            _sec((4, 0, 0), 1.0, theta, "n0012"),
            _sec((4.3, 1.5 * math.cos(g), 1.5 * math.sin(g)), 0.6, theta, "n0012")]}
        return _ac({"v": w}, {"area": 1.6, "span": 2.46, "chord": 0.8,
                              "moment_reference": [0.0, 0.0, 0.0]})
    if name == "K":
        z1 = 3 * math.tan(2 * DEG)
        w = {"role": "main_wing", "sections": [
            _sec((0, 0, 0), 1.6, 0.0, "n2412"), _sec((0.2, 3, z1), 1.2, -1.0, "n2412"),
            _sec((0.4, 6, z1 + 3 * math.tan(10 * DEG)), 0.8, -3.0, "n2412")]}
        return _ac({"w": w}, {"area": 14.4, "span": 12.0, "chord": 1.25,
                              "moment_reference": [0.35, 0.0, 0.0]})
    if name == "W":
        g = 75 * DEG
        w = {"role": "main_wing", "sections": [
            _sec((0, 0, 0), 1.2, 0.0, "n2412"), _sec((0.3, 5, 0), 0.8, -2.0, "n2412"),
            _sec((0.6, 5 + 0.8 * math.cos(g), 0.8 * math.sin(g)), 0.4, -2.0, "n2412")]}
        return _ac({"w": w}, {"area": 10.0, "span": 10.4, "chord": 1.0,
                              "moment_reference": [0.3, 0.0, 0.0]})
    raise KeyError(name)


def _frame_dirs(xs):
    le = [np.asarray(x.xyz_le, float) for x in xs]
    d = []
    for a, b in itertools.pairwise(le):
        v = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        d.append(v / np.linalg.norm(v))
    return d


def _apply_T(wing, k, s):
    """Kink xsec k: twist' = atan(s tan θ), chord' = c √(cos²θ + s² sin²θ)."""
    x = wing.xsecs[k]
    th = x.twist * DEG
    x.chord = float(x.chord * math.sqrt(math.cos(th) ** 2 + (s * math.sin(th)) ** 2))
    x.twist = float(math.degrees(math.atan(s * math.tan(th))))


def variants(ap):
    """(label, airplane): as translated; T emulated at kinks; M (tip to tip) + T at the root."""
    import aerosandbox as asb

    out = [("as translated", ap)]
    w = ap.wings[0]
    d = _frame_dirs(w.xsecs)
    kinks = [k for k in range(1, len(w.xsecs) - 1) if float(np.dot(d[k - 1], d[k])) < 1 - 1e-12]
    if kinks:
        a2 = copy.deepcopy(ap)
        for k in kinks:
            _apply_T(a2.wings[0], k, math.sqrt(2 / (1 + float(np.dot(d[k - 1], d[k])))))
        out.append(("T at kinks", a2))
    root = np.asarray(w.xsecs[0].xyz_le, float)
    if w.symmetric and abs(root[1]) < 1e-12 and abs(d[0][2]) > 1e-12:
        a3 = copy.deepcopy(out[-1][1])
        w3 = a3.wings[0]
        left = []
        for x in reversed(w3.xsecs[1:]):
            y = copy.deepcopy(x)
            y.xyz_le = np.asarray(x.xyz_le, float) * np.array([1.0, -1.0, 1.0])
            y.control_surfaces = []
            left.append(y)
        xs = left + list(w3.xsecs)
        kk = len(left)
        tip2tip = asb.Wing(name=w3.name, symmetric=False, xsecs=xs)
        dd = _frame_dirs(xs)
        _apply_T(tip2tip, kk, math.sqrt(2 / (1 + float(np.dot(dd[kk - 1], dd[kk])))))
        a3.wings = [tip2tip]
        out.append(("+ M at root (tip to tip)", a3))
    return out


SOLVERS = (("asb.vlm", {}), ("asb.vlm", {"spanwise_resolution": 20, "chordwise_resolution": 10}),
           ("asb.liftingline", {}), ("asb.aerobuildup", {}))


def main() -> None:
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.aero.translate import aircraft_to_asb
    from aeroforge.solvers.registry import default_registry, execute

    reg = default_registry()
    for name, theta in (("V", -2.0), ("V", -10.0), ("K", None), ("W", None)):
        ac = config(name, theta) if theta is not None else config(name)
        tr = aircraft_to_asb(ac)
        mref = list(tr.reference.moment_ref_struct)
        print(f"\n== {name}" + (f" θ = {theta}°" if theta is not None else ""))
        for sid, opts in SOLVERS:
            rows = []
            for label, ap in variants(tr.airplane):
                if sid == "asb.aerobuildup" and label.startswith("+ M"):
                    continue  # AeroBuildup re-mirrors tip-to-tip wings (R3): not representable
                r = execute(reg.get(sid), {"airplane": copy.deepcopy(ap), "moment_ref_struct": mref},
                            {"conditions": [FlightCondition(velocity=40.0, alpha=4 * DEG),
                                            FlightCondition(velocity=40.0, alpha=4 * DEG,
                                                            beta=4 * DEG)],
                             "options": opts})
                v = r.values
                rows.append((label, float(v["CL"][0]), float(v["Cm"][0]), float(v["Cl"][1])))
            b = rows[0]
            tag = sid + (f" {opts}" if opts else " (default)")
            for label, cl, cm, cll in rows:
                print(f"  {tag:58s} {label:26s} CL {cl:+.5f} ({(cl / b[1] - 1) * 100:+.2f} %)  "
                      f"Cm {cm:+.5f} (Δ {cm - b[2]:+.5f})  Cl(β4) {cll:+.6f} "
                      f"({(cll / b[3] - 1) * 100 if b[3] else float('nan'):+.2f} %)")


if __name__ == "__main__":
    main()
