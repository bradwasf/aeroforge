"""Shared harness for the AVL ↔ AeroSandbox-VLM and XFOIL ↔ NeuralFoil cross-validation.

Used by ``tests/test_cross_*.py`` and ``validation/scripts/cross_validation_aero.py``. Nothing
here tunes either code: both receive the same canonical geometry and flight condition, each at
its own documented defaults except for the lattice / panel density being studied.

AeroSandbox's VLM does not model control deflections (asb.vlm rejects them). To compare
control derivatives, the deflection is applied the way a thin-surface VLM sees it — as a
change of the mean camber line aft of the hinge — with ``asb.Airfoil.add_control_surface``
on the cross-sections that bound the deflected strips. A deflection δ about a hinge axis
``h`` (docs/conventions.md) is a streamwise camber rotation of atan(√(1 − h_x²)·sin δ)
(:func:`streamwise_deflection_deg`; until #62 the harness rotated the streamwise camber by δ
itself, which on a swept hinge is a larger deflection than AVL's). The wing is first
subdivided into
strips with AeroSandbox's own ``Wing.subdivide_sections`` (cosine spacing, exactly what its
VLM does internally) and then solved with ``spanwise_resolution=1``, so the strips are the
ones the undeflected run uses. AeroSandbox blends camber linearly between cross-sections; to
keep neighbouring strips undeflected, a sliver strip of width ``SLIVER`` × the adjacent strip
is inserted inside the deflected part at every change of deflection (the control edge is
smeared over that sliver, an error that shrinks with the strip width). A fixed fraction keeps
the lattice well conditioned: slivers ≲ 1e-3 of a strip made AeroSandbox's influence matrix
singular in trials. Antisymmetric deflections (aileron) need the two halves of a mirrored
wing to differ, so such a wing is split into a right wing and a left wing with its
cross-sections ordered tip → root (reproduces the mirrored wing to round-off; checked in
``test_cross_avl_asb.py``). The control derivative is the central difference over
±``DELTA_DEG`` on one mesh topology.
"""

from __future__ import annotations

import copy
import math
from collections.abc import Mapping
from typing import Any

import numpy as np

from aeroforge.solvers import execute
from aeroforge.solvers.aero._asb import FlightCondition, infer_binding
from aeroforge.solvers.aero.avl import AvlAdapter
from aeroforge.solvers.registry import default_registry

R = math.radians
SLIVER = 0.1
DELTA_DEG = 1.0
#: Operating point of the comparison: small α (linear range of both methods), β = 0,
#: incompressible (AVL at Mach 0; AeroSandbox's VLM has no Mach correction).
ALPHA_DEG = 2.0
VELOCITY = 30.0
DERIVS = ("CL_alpha", "Cm_alpha", "Cl_beta", "Cn_beta", "Cl_p", "Cm_q", "Cn_r", "CY_beta")
CTRL_COEFFS = ("CL", "Cm", "Cl", "Cn")


def avl_mesh(level: int) -> dict[str, Any]:
    """AVL lattice for refinement level 1, 2, 4 … (cosine spacing both ways, AVL defaults)."""
    return {"nchord": 4 * level, "nspan": 12 * level}


def asb_mesh(level: int) -> dict[str, Any]:
    """AeroSandbox VLM lattice: per cross-section panel, cosine spacing (its defaults)."""
    return {"chordwise_resolution": 4 * level, "spanwise_resolution": 4 * level}


# ---------------------------------------------------------------------------------------------
# AVL
# ---------------------------------------------------------------------------------------------
def avl_results(aircraft: Any, level: int, controls: Mapping[str, str]) -> dict[str, Any]:
    """Stability and control derivatives from AVL (analytic), per radian / per p̂, q̂, r̂."""
    out = execute(AvlAdapter(), aircraft, {
        "conditions": [FlightCondition(velocity=VELOCITY, alpha=R(ALPHA_DEG))], "mach": 0.0,
        "derivatives": True, "strips": False, "hinge_moments": False,
        # this harness runs its own refinement study (LEVELS); the adapter's built-in lattice
        # study (D-015) would only re-solve coarser lattices here
        "convergence": False, "options": avl_mesh(level)})
    res = {k: float(out[k][0]) for k in DERIVS}
    res["x_np_struct"] = float(out["x_np_struct"][0])
    res["CL"] = float(out["CL"][0])
    res["controls"] = {role: {c: float(out[f"{c}_delta_{role}"][0]) for c in CTRL_COEFFS}
                       for role in controls}
    res["n_vortex"] = int(out.settings["n_vortex"]) if "n_vortex" in out.settings else None
    res["wall_time_s"] = out.wall_time_s
    return res


# ---------------------------------------------------------------------------------------------
# AeroSandbox VLM
# ---------------------------------------------------------------------------------------------
def _lerp_xsec(asb: Any, a: Any, b: Any, t: float, airfoil: Any) -> Any:
    return asb.WingXSec(
        xyz_le=(1 - t) * np.asarray(a.xyz_le, float) + t * np.asarray(b.xyz_le, float),
        chord=(1 - t) * a.chord + t * b.chord, twist=(1 - t) * a.twist + t * b.twist,
        airfoil=airfoil)


def _rebuild(asb: Any, xsecs: list[Any], panel_defl: list[float], hinge: list[float | None]):
    """Cross-sections for one wing with per-panel camber deflections (degrees, AeroSandbox
    'downwards-positive') and control surfaces removed. Where the deflection changes between
    panels, the camber blend is confined to a sliver of width SLIVER (fraction of the adjacent
    panel's span) inside the deflected panel."""
    n = len(xsecs) - 1
    if any(xs.airfoil != xsecs[0].airfoil for xs in xsecs):
        raise ValueError("harness assumes one airfoil per wing")

    def af(i_panel: int) -> Any:
        d = panel_defl[i_panel]
        base = xsecs[0].airfoil
        return base if d == 0.0 else base.add_control_surface(deflection=d,
                                                               hinge_point_x=hinge[i_panel])

    out = [_lerp_xsec(asb, xsecs[0], xsecs[1], 0.0, af(0))]
    for i in range(n):
        a, b = xsecs[i], xsecs[i + 1]
        if i == n - 1 or panel_defl[i] == panel_defl[i + 1]:
            out.append(_lerp_xsec(asb, a, b, 1.0, af(i)))
        elif panel_defl[i + 1] != 0.0:  # sliver at the start of the deflected panel i + 1
            out.append(_lerp_xsec(asb, a, b, 1.0, af(i)))
            out.append(_lerp_xsec(asb, b, xsecs[i + 2], SLIVER, af(i + 1)))
        else:  # sliver at the end of the deflected panel i
            out.append(_lerp_xsec(asb, a, b, 1.0 - SLIVER, af(i)))
            out.append(_lerp_xsec(asb, a, b, 1.0, af(i + 1)))
    return out


def streamwise_deflection_deg(xs0: Any, xs1: Any, hinge_x: float | None,
                              delta_deg: float) -> float:
    """Camber rotation in the streamwise section [deg] equivalent to a rotation of
    ``delta_deg`` about the panel's hinge axis (#62 item 4, cross-validation root cause).

    docs/conventions.md (D-020) defines a deflection as a rotation about the hinge axis ``h``;
    AVL applies it so (its default hinge vector is the hinge line, avl_doc ``CONTROL``). A
    point at streamwise distance Δx aft of the hinge lies Δx·√(1 − h_x²) from the axis in the
    surface plane, so the rotation moves it normal to the surface by Δx·√(1 − h_x²)·sin δ: the
    streamwise camber slope changes by atan(√(1 − h_x²)·sin δ), not by δ. The hinge points are
    the leading edge + x/c_h·c along x, exactly as the AVL adapter places them
    (``aircraft_to_avl``), so both codes see the same hinge axis. Checked against AVL itself:
    AVL's CL_δf on the tapered wing with the hinge vector set perpendicular to x in the wing
    plane over its default (hinge line) is 1.0591 at all three lattices; 1/√(1 − h_x²) = 1.0580
    (validation/reports/cross-validation-aero.md §1.2a)."""
    if hinge_x is None:
        return float(delta_deg)
    p0 = np.asarray(xs0.xyz_le, float) + np.array([hinge_x * xs0.chord, 0.0, 0.0])
    p1 = np.asarray(xs1.xyz_le, float) + np.array([hinge_x * xs1.chord, 0.0, 0.0])
    h = p1 - p0
    h = h / np.linalg.norm(h)
    return math.degrees(math.atan(math.sqrt(max(1.0 - h[0] ** 2, 0.0))
                                  * math.sin(math.radians(delta_deg))))


def deflected_airplane(airplane: Any, deflections: Mapping[str, float], subdivide: int) -> Any:
    """Copy of ``airplane`` with control deflections {AeroSandbox surface name: degrees,
    AeroSandbox sign} applied as camber changes, every wing pre-subdivided into ``subdivide``
    cosine-spaced strips per section (solve it with ``spanwise_resolution=1``); mirrored wings
    with an antisymmetric deflection are split into right and left (tip → root) wings."""
    import aerosandbox as asb
    import aerosandbox.numpy as anp

    wings = []
    for w0 in airplane.wings:
        w = w0.subdivide_sections(ratio=subdivide, spacing_function=anp.cosspace) if (
            subdivide >= 2) else w0
        n = len(w.xsecs) - 1
        defl = [0.0] * n
        anti = [False] * n
        hinge: list[float | None] = [None] * n
        for i in range(n):
            for cs in w.xsecs[i].control_surfaces:
                if cs.name in deflections:
                    defl[i] = float(deflections[cs.name])
                    anti[i] = not cs.symmetric
                    hinge[i] = float(cs.hinge_point)
        for i in range(n):
            if defl[i] != 0.0:
                defl[i] = streamwise_deflection_deg(w.xsecs[i], w.xsecs[i + 1], hinge[i],
                                                    defl[i])
        if not any(defl):
            w2 = copy.deepcopy(w)
            for xs in w2.xsecs:
                xs.control_surfaces = []
            wings.append(w2)
            continue
        right = asb.Wing(name=w.name, symmetric=w.symmetric and not any(anti),
                         xsecs=_rebuild(asb, w.xsecs, defl, hinge))
        wings.append(right)
        if w.symmetric and any(anti):
            ldefl = [-d if a else d for d, a in zip(defl, anti, strict=True)]
            lx = _rebuild(asb, w.xsecs, ldefl, hinge)
            for xs in lx:
                xs.xyz_le = np.array([xs.xyz_le[0], -xs.xyz_le[1], xs.xyz_le[2]])
            wings.append(asb.Wing(name=w.name + "_left", symmetric=False, xsecs=lx[::-1]))
    return asb.Airplane(name=airplane.name, xyz_ref=airplane.xyz_ref, wings=wings,
                        s_ref=airplane.s_ref, b_ref=airplane.b_ref, c_ref=airplane.c_ref)


def asb_results(aircraft: Any, level: int, controls: Mapping[str, str]) -> dict[str, Any]:
    """Stability derivatives (adapter central differences) and camber-emulated control
    derivatives from AeroSandbox's VLM, same units as :func:`avl_results`."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    reg = default_registry()
    vlm = reg.get("asb.vlm")
    tr = aircraft_to_asb(aircraft)
    mref = list(tr.reference.moment_ref_struct)
    fc = FlightCondition(velocity=VELOCITY, alpha=R(ALPHA_DEG))
    opts = asb_mesh(level)
    base = execute(vlm, aircraft, {"conditions": [fc], "derivatives": True, "options": opts})
    res = {k: float(base[k][0]) for k in DERIVS}
    res["x_np_struct"] = float(base["x_np_struct"][0])
    res["CL"] = float(base["CL"][0])
    res["wall_time_s"] = base.wall_time_s
    res["controls"] = {}
    for role, surf_key in controls.items():
        names = tr.control_surfaces[surf_key]
        bnd = infer_binding(tr.airplane, role, names)
        sgn = math.copysign(1.0, bnd.gain_deg_per_rad)
        vals = []
        for d in (+DELTA_DEG, -DELTA_DEG):
            ap = deflected_airplane(tr.airplane, {nm: sgn * d for nm in names},
                                    opts["spanwise_resolution"])
            o = execute(vlm, {"airplane": ap, "moment_ref_struct": mref},
                        {"conditions": [fc], "options": {**opts, "spanwise_resolution": 1}})
            vals.append({c: float(o[c][0]) for c in CTRL_COEFFS})
        res["controls"][role] = {c: (vals[0][c] - vals[1][c]) / (2 * R(DELTA_DEG))
                                 for c in CTRL_COEFFS}
    return res


# ---------------------------------------------------------------------------------------------
# Richardson extrapolation
# ---------------------------------------------------------------------------------------------
def richardson(f1: float, f2: float, f4: float, r: float = 2.0) -> dict[str, float]:
    """Observed order and error estimate from three uniformly refined solutions.

    ``f1`` coarse, ``f2`` medium, ``f4`` fine (refinement ratio ``r``). Observed order
    p = ln((f1 − f2)/(f2 − f4))/ln r; error of the fine solution ≈ (f2 − f4)/(r^p − 1);
    extrapolated value f4 − that error (standard Richardson extrapolation, the same formula as
    ``aero_checks.richardson``). When the differences change sign or
    vanish the order is undefined (NaN) and the fine-grid change |f2 − f4| is reported
    as the error estimate instead.
    """
    d1, d2 = f1 - f2, f2 - f4
    if d1 == 0 or d2 == 0 or d1 * d2 < 0:
        return {"p": float("nan"), "err_fine": abs(d2), "extrapolated": float("nan")}
    p = math.log(d1 / d2) / math.log(r)
    if r**p == 1.0:  # equal changes (p = 0, e.g. round-off halving to 0): no extrapolation
        return {"p": p, "err_fine": abs(d2), "extrapolated": float("nan")}
    err = d2 / (r**p - 1)
    return {"p": p, "err_fine": abs(err), "extrapolated": f4 - err}


# ---------------------------------------------------------------------------------------------
# AVL ↔ AeroSandbox comparison protocol
# ---------------------------------------------------------------------------------------------
#: Mesh levels of the study (refinement ratio 2 in both directions).
LEVELS = (1, 2, 4)

#: Configurations: (fixture name, {role: canonical control key}).
CASES = {
    "rectangular": ("rectangular_wing", {"aileron": "aileron"}),
    "tapered_swept": ("tapered_swept_wing", {"flap": "flap"}),
    "wing_tail": ("conventional", {"elevator": "elevator", "aileron": "aileron",
                                   "rudder": "rudder"}),
}

#: Relative tolerances fixed before the first comparison run. Both codes are vortex-lattice
#: methods of the same potential-flow model, so the continuum answers differ only through how
#: camber, incidence and control deflection enter (AVL: rotated normals on a flat lattice;
#: AeroSandbox: displaced camber surface) and how trailing legs and finite cores are treated.
#: Those are O(angle²) for lift-curve quantities (2 %), larger for pitch damping and roll
#: damping that depend on chordwise/spanwise load placement (Cm_q 5 %, Cl_p 3 %), and largest
#: for the lateral-directional sideslip/yaw derivatives that come from small differences of
#: fin and dihedral loads (10 %). Control derivatives: AeroSandbox has no deflection model, the
#: camber emulation (see module docstring) differs from AVL's normal rotation → 10 %.
#: x_np is compared in absolute terms, 2 % of c̄ (Cm_α itself passes through zero near the
#: MAC quarter chord, so a relative tolerance on it is meaningless).
STAB_TOL = {"CL_alpha": 0.02, "Cl_p": 0.03, "Cm_q": 0.05, "Cl_beta": 0.10, "Cn_beta": 0.10,
            "Cn_r": 0.10, "CY_beta": 0.10}
XNP_TOL_CBAR = 0.02
CTRL_TOL = 0.10
#: Control derivatives asserted (primary effect of each control); the others (adverse yaw,
#: rudder roll) are tabulated only.
PRIMARY = {"elevator": ("CL", "Cm"), "flap": ("CL", "Cm"), "aileron": ("Cl",),
           "rudder": ("Cn",)}
#: Quantities smaller than this in AVL's fine solution are tabulated only (relative
#: comparison of round-off-sized numbers is meaningless; typical derivatives are O(0.1–10)).
FLOOR = 1e-3


def numerical_uncertainty(vals: list[float]) -> dict[str, float]:
    """Richardson estimate of the fine-level error; when the observed order is outside
    [0.5, 4] (not in the asymptotic range) the fine-level change |f2 − f4| is reported. Used
    for reporting only: it is not added to the comparison tolerance (verification defect D5)."""
    r = richardson(*vals)
    if math.isfinite(r["p"]) and 0.5 <= r["p"] <= 4.0:
        return {"u": r["err_fine"], "p": r["p"], "extrapolated": r["extrapolated"]}
    return {"u": abs(vals[1] - vals[2]), "p": r["p"], "extrapolated": float("nan")}


def fine_level_converged(vals: list[float], tol_abs: float) -> bool:
    """Convergence of the finest level relative to the comparison tolerance (the verifier's
    pre-registered criterion E-XV, validation/reports/avl-xfoil-verification.md §1.2): the last
    change is at most tol/4, or the sequence is in the asymptotic range (0.5 ≤ p ≤ 4) and its
    Richardson error is at most tol/2, so discretisation cannot consume the tolerance."""
    if not math.isfinite(tol_abs):
        return False
    r = richardson(*vals)
    return abs(vals[1] - vals[2]) <= tol_abs / 4 or (
        math.isfinite(r["p"]) and 0.5 <= r["p"] <= 4.0 and r["err_fine"] <= tol_abs / 2)


def compare(avl_vals: list[float], asb_vals: list[float], tol_abs: float) -> dict[str, Any]:
    """Pre-registered rule (tolerances fixed before the first run): the finest-level difference
    E = ASB − AVL must satisfy |E| ≤ tol. Nothing is added to the tolerance (the numerical-
    uncertainty allowance used before verification defect D5 was decided after a first look at
    the results and has been removed).

    Verdict: ``fail`` if |E| > tol; ``inconclusive`` if |E| ≤ tol but either code's finest
    level is not converged (:func:`fine_level_converged`); otherwise ``pass``. Each code's
    Richardson data and, when both are in the asymptotic range, the difference of the
    extrapolated values are reported as supplementary information only.
    """
    ua, ub = numerical_uncertainty(avl_vals), numerical_uncertainty(asb_vals)
    e = asb_vals[-1] - avl_vals[-1]
    ok = bool(abs(e) <= tol_abs)
    ca, cb = fine_level_converged(avl_vals, tol_abs), fine_level_converged(asb_vals, tol_abs)
    e_x = (ub["extrapolated"] - ua["extrapolated"]
           if math.isfinite(ua["extrapolated"]) and math.isfinite(ub["extrapolated"])
           else float("nan"))
    return {"avl": avl_vals, "asb": asb_vals, "E": e, "tol": tol_abs, "u_avl": ua["u"],
            "u_asb": ub["u"], "p_avl": ua["p"], "p_asb": ub["p"],
            "avl_extrapolated": ua["extrapolated"], "asb_extrapolated": ub["extrapolated"],
            "E_extrapolated": e_x, "avl_converged": ca, "asb_converged": cb, "ok": ok,
            "verdict": "fail" if not ok else ("pass" if ca and cb else "inconclusive")}


def fixture(name: str) -> Any:
    import aero_canonical

    return getattr(aero_canonical, name)(**({"aileron": True} if name == "rectangular_wing"
                                            else {}))


def run_study(case: str) -> dict[str, Any]:
    """AVL and AeroSandbox results at every level for one configuration, and comparisons."""
    from aeroforge.solvers.aero.avl import aircraft_to_avl

    fname, ctrl = CASES[case]
    ac = fixture(fname)
    cbar = aircraft_to_avl(ac).reference.cbar
    avl = [avl_results(ac, lv, ctrl) for lv in LEVELS]
    asb = [asb_results(ac, lv, ctrl) for lv in LEVELS]
    rows: dict[str, Any] = {}
    for k in (*STAB_TOL, "x_np_struct", "CL", "Cm_alpha"):
        a = [r[k] for r in avl]
        b = [r[k] for r in asb]
        if k == "x_np_struct":
            rows[k] = compare(a, b, XNP_TOL_CBAR * cbar) | {"asserted": True}
        elif k in STAB_TOL:
            rows[k] = compare(a, b, STAB_TOL[k] * abs(a[-1])) | {
                "asserted": abs(a[-1]) >= FLOOR}
        else:
            rows[k] = compare(a, b, float("nan")) | {"asserted": False}
    for role in ctrl:
        for c in CTRL_COEFFS:
            a = [r["controls"][role][c] for r in avl]
            b = [r["controls"][role][c] for r in asb]
            rows[f"{c}_delta_{role}"] = compare(a, b, CTRL_TOL * abs(a[-1])) | {
                "asserted": c in PRIMARY[role] and abs(a[-1]) >= FLOOR}
    for r in rows.values():
        if not r["asserted"]:  # tabulated only: no tolerance, so no verdict
            r["verdict"] = "not_asserted"
    return {"case": case, "cbar": cbar, "rows": rows,
            "n_vortex_avl": [r["n_vortex"] for r in avl],
            "wall_time_avl_s": [r["wall_time_s"] for r in avl],
            "wall_time_asb_s": [r["wall_time_s"] for r in asb]}


# ---------------------------------------------------------------------------------------------
# XFOIL ↔ NeuralFoil
# ---------------------------------------------------------------------------------------------
AIRFOILS = ("0012", "2412", "4412", "23012")
REYNOLDS = (1e6, 3e6, 6e6)
#: α sweep [deg]; NCRIT 9 (both defaults), free transition, Mach 0.
ALPHA_SWEEP_DEG = np.round(np.arange(-6.0, 20.001, 0.5), 3)
#: Linear-fit range for cl_α, α_L0 and the mean cm_c/4 (attached flow for these sections).
LIN_RANGE_DEG = (-2.0, 4.0)
CL_TARGETS = (0.2, 0.4, 0.6)
#: NeuralFoil 0.3.3 README test-set mean absolute errors vs XFoil (model ``xlarge``):
#: cl 0.013, ln cd 0.024, cm 0.002 (docs/modules/aero-adapters.md). Tolerances = 3 × MAE,
#: propagated: α_L0 = 3·0.013/(2π) rad; cl_α over the 6° fit range = 2·3·0.013/Δα;
#: cd at fixed cl = exp(3·0.024) − 1. Fixed before the first comparison run.
NF_MAE = {"cl": 0.013, "ln_cd": 0.024, "cm": 0.002}
NF_TOL = {
    "alpha_L0_deg": math.degrees(3 * NF_MAE["cl"] / (2 * math.pi)),
    "cl_alpha": 2 * 3 * NF_MAE["cl"] / math.radians(LIN_RANGE_DEG[1] - LIN_RANGE_DEG[0]),
    "cm_c4": 3 * NF_MAE["cm"],
    "cd_rel": math.exp(3 * NF_MAE["ln_cd"]) - 1.0,
}


def xfoil_coordinates(designation: str, npan: int = 160) -> np.ndarray:
    """Ordinates generated by XFOIL's NACA routine (same geometry for both codes; avoids the
    UIUC-database copy AeroSandbox would load for 5-digit names)."""
    from aeroforge.solvers.aero.xfoil import naca_coordinates

    return naca_coordinates(designation, npan=npan)


def polar_metrics(alpha_deg: np.ndarray, cl: np.ndarray, cd: np.ndarray, cm: np.ndarray
                  ) -> dict[str, Any]:
    """cl_α [1/rad], α_L0 [deg], mean cm_c/4 over LIN_RANGE; cd at CL_TARGETS on the attached
    branch; cl_max and whether the peak is resolved (a converged point after it)."""
    ok = np.isfinite(cl) & np.isfinite(cd) & np.isfinite(cm)
    a, cl, cd, cm = alpha_deg[ok], cl[ok], cd[ok], cm[ok]
    lin = (a >= LIN_RANGE_DEG[0] - 1e-9) & (a <= LIN_RANGE_DEG[1] + 1e-9)
    slope, icpt = np.polyfit(np.radians(a[lin]), cl[lin], 1)
    i_max = int(np.argmax(cl))
    # attached branch: monotonic cl from the lowest α up to the maximum
    j0 = i_max
    while j0 > 0 and cl[j0 - 1] < cl[j0]:
        j0 -= 1
    br = slice(j0, i_max + 1)
    cd_at = {f"{t:.1f}": float(np.interp(t, cl[br], cd[br])) if cl[br][0] <= t <= cl[br][-1]
             else float("nan") for t in CL_TARGETS}
    return {"cl_alpha": float(slope), "alpha_L0_deg": float(np.degrees(-icpt / slope)),
            "cm_c4": float(np.mean(cm[lin])), "cd_at_cl": cd_at,
            "cl_max": float(cl[i_max]), "alpha_cl_max_deg": float(a[i_max]),
            "cl_max_resolved": bool(i_max < a.size - 1),
            "n_points": int(ok.sum()), "n_requested": int(alpha_deg.size)}


def xfoil_polar(xy: np.ndarray, re: float, npan: int = 160) -> dict[str, Any]:
    from aeroforge.solvers.aero.xfoil import polar

    out = polar({"coordinates": xy}, np.radians(ALPHA_SWEEP_DEG), reynolds=re, npan=npan)
    return {"alpha_deg": np.degrees(out["alpha"]), "cl": out["cl"], "cd": out["cd"],
            "cm": out["cm"], "converged": out["converged"], "wall_time_s": out.wall_time_s}


def neuralfoil_polar(xy: np.ndarray, re: float) -> dict[str, Any]:
    nf = default_registry().get("neuralfoil")
    out = execute(nf, {"coordinates": xy, "name": "xfoil-naca"},
                  {"alpha": np.radians(ALPHA_SWEEP_DEG), "reynolds": re})
    return {"alpha_deg": np.degrees(out["alpha"]), "cl": out["cl"], "cd": out["cd"],
            "cm": out["cm"], "confidence": out["analysis_confidence"],
            "wall_time_s": out.wall_time_s}


def compare_polars(des: str, re: float) -> dict[str, Any]:
    xy = xfoil_coordinates(des)
    xf = xfoil_polar(xy, re)
    nf = neuralfoil_polar(xy, re)
    mx = polar_metrics(xf["alpha_deg"], xf["cl"], xf["cd"], xf["cm"])
    mn = polar_metrics(nf["alpha_deg"], nf["cl"], nf["cd"], nf["cm"])
    checks = {
        "cl_alpha": abs(mn["cl_alpha"] - mx["cl_alpha"]) <= NF_TOL["cl_alpha"],
        "alpha_L0_deg": abs(mn["alpha_L0_deg"] - mx["alpha_L0_deg"]) <= NF_TOL["alpha_L0_deg"],
        "cm_c4": abs(mn["cm_c4"] - mx["cm_c4"]) <= NF_TOL["cm_c4"],
    }
    for t, v in mx["cd_at_cl"].items():
        w = mn["cd_at_cl"][t]
        if math.isfinite(v) and math.isfinite(w):
            checks[f"cd@cl={t}"] = abs(w / v - 1.0) <= NF_TOL["cd_rel"]
    return {"airfoil": des, "reynolds": re, "xfoil": mx, "neuralfoil": mn, "checks": checks,
            "nf_min_confidence": float(np.nanmin(nf["confidence"])),
            "xfoil_unconverged_deg": [float(v) for v in
                                      xf["alpha_deg"][~np.asarray(xf["converged"])]],
            "wall_time_xfoil_s": xf["wall_time_s"], "wall_time_nf_s": nf["wall_time_s"]}


#: XFOIL paneling study: PPAR node counts (ratio 2) and the operating point.
NPAN_LEVELS = (80, 160, 320)
CONV_ALPHA_DEG = 4.0


def xfoil_panel_study(des: str, re: float = 3e6) -> dict[str, Any]:
    from aeroforge.solvers.aero.xfoil import polar

    xy = xfoil_coordinates(des, npan=320)
    vals: dict[str, list[float]] = {"cl": [], "cd": [], "cm": []}
    for n in NPAN_LEVELS:
        o = polar({"coordinates": xy}, [math.radians(CONV_ALPHA_DEG)], reynolds=re, npan=n)
        for k in vals:
            vals[k].append(float(o[k][0]))
    return {"airfoil": des, "reynolds": re, "npan": list(NPAN_LEVELS),
            **{k: {"values": v, **numerical_uncertainty(v)} for k, v in vals.items()}}
