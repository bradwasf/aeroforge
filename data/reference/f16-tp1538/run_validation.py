"""Run the pre-registered TP 1538 comparisons (validation-plan.json) and print the results.

Run: ``uv run python data/reference/f16-tp1538/run_validation.py [--json OUT]``.
tests/test_f16_tp1538.py asserts the same comparisons with the same tolerances.

Diagnostics marked POST HOC are not part of the plan. They are computed after the
pre-registered result to find the root cause of a disagreement, and they change no verdict.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.reference import f16_tp1538 as f16

HERE = Path(__file__).resolve().parent
ALPHAS = [5.0, 10.0, 15.0, 20.0, 25.0, 30.0]
H = 9144.0
QUANTITY = {
    "dutch_roll.period": ("dutch_roll", "period"),
    "dutch_roll.inv_t_half": ("dutch_roll", "inv_t_half"),
    "roll.inv_t_half": ("roll_subsidence", "inv_t_half"),
    "spiral.inv_t_half": ("spiral", "inv_t_half"),
}


def plan() -> dict:
    return json.loads((HERE / "validation-plan.json").read_text(encoding="utf-8"))


def digitised() -> dict:
    return json.loads((HERE / "fig15-sas-off.digitised.json").read_text(encoding="utf-8"))


def fig15_point(dig: dict, quantity: str, alpha_deg: float) -> dict:
    """The digitised Fig. 15 point of ``quantity`` at ``alpha_deg``, matched by its α (never by
    position, so a subset of rows is compared with its own points)."""
    pts = [pt for pt in dig[quantity]["points"] if pt["alpha_deg"] == alpha_deg]
    if len(pts) != 1:
        raise KeyError(f"Fig. 15 {quantity} has no single point at alpha = {alpha_deg} deg")
    return pts[0]


def fig15(model: dict) -> list[dict]:
    """Model lateral modes at the Fig. 15 conditions (1g, h = 9144 m, scheduled flap)."""
    out = []
    for a in ALPHAS:
        st = f16.trim_1g_at_alpha(model, math.radians(a), H)
        lm = f16.lateral_modes(model, st)
        out.append({"alpha_deg": a, "airspeed": st.trim.airspeed, "mach": st.mach,
                    "lef_deg": st.lef_deg,
                    "stabilator_deg": math.degrees(st.trim.controls["stabilator"]),
                    "flags": st.trim.raw.get("flags", 0), "modes": lm})  # fmt: skip
    return out


def compare_fig15(rows: list[dict]) -> list[dict]:
    p = plan()["comparisons"]["fig15_lateral_modes_sas_off"]["tolerances"]
    dig = digitised()["panels"]
    res = []
    for r in rows:
        for q, (label, field) in QUANTITY.items():
            ref = fig15_point(dig, q, r["alpha_deg"])["value"]
            tol = max(p[q]["rel"] * abs(ref), p[q]["abs_floor"]) + dig[q]["reading_uncertainty"]
            got = r["modes"]["labels"].get(label, {}).get(field)
            ok = got is not None and abs(got - ref) <= tol
            res.append({"alpha_deg": r["alpha_deg"], "quantity": q, "model": got,
                        "fig15": ref, "tolerance": tol, "pass": ok,
                        "note": None if got is not None else
                        f"model has no '{label}' root: labels {sorted(r['modes']['labels'])}"})  # fmt: skip
    return res


def roll_spiral_pair(rows: list[dict]) -> list[dict]:
    """POST HOC: sum and product of the roll and spiral roots, model vs Fig. 15.

    For Fig. 15 the roots are λ = −ln2·(1/t½). A real pair λ1, λ2 and a complex pair λ, λ̄ are
    compared through s = λ1 + λ2 (trace) and P = λ1·λ2. The pair is real iff s² ≥ 4P.

    Also given: the relative reading uncertainty of Fig. 15's s and P (from the roll and spiral
    panels' ``reading_uncertainty``), and the normalised discriminant of each mixed pair (the
    model's s with Fig. 15's P, and Fig. 15's s with the model's P).
    """
    dig = digitised()["panels"]
    out = []
    for r in rows:
        vr = fig15_point(dig, "roll.inv_t_half", r["alpha_deg"])["value"]
        vs = fig15_point(dig, "spiral.inv_t_half", r["alpha_deg"])["value"]
        ur = dig["roll.inv_t_half"]["reading_uncertainty"]
        us = dig["spiral.inv_t_half"]["reading_uncertainty"]
        lr, ls = -math.log(2.0) * vr, -math.log(2.0) * vs
        eig = [complex(*e) for e in r["modes"]["eigenvalues"]]
        lat = sorted((e for e in eig if abs(e.imag) < 1.0), key=lambda e: e.real)  # not the DR
        s_m = sum(lat).real
        p_m = (lat[0] * lat[1]).real
        out.append({"alpha_deg": r["alpha_deg"], "fig15_sum": lr + ls, "fig15_product": lr * ls,
                    "fig15_disc_over_s2": ((lr + ls) ** 2 - 4 * lr * ls) / (lr + ls) ** 2,
                    "model_sum": s_m, "model_product": p_m,
                    "model_disc_over_s2": (s_m**2 - 4 * p_m) / s_m**2,
                    "fig15_sum_rel_reading_unc": (ur + us) / (vr + vs),
                    "fig15_product_rel_reading_unc": ur / vr + us / vs,
                    "disc_model_sum_fig15_product": (s_m**2 - 4 * lr * ls) / s_m**2,
                    "disc_fig15_sum_model_product": ((lr + ls) ** 2 - 4 * p_m) / (lr + ls) ** 2,
                    "model_roots": [[e.real, e.imag] for e in lat]})  # fmt: skip
    return out


def _lateral_variants(model: dict, a_deg: float) -> tuple[Any, dict[str, np.ndarray]]:
    """The pre-registered lateral 4×4 ``[β, p, r, φ]`` at the Fig. 15 trim for α = ``a_deg`` and
    variants of it for details TP 1538 leaves open (POST HOC, issue #95).

    TP 1538 says only that Fig. 15 comes from "three degree-of-freedom linearized
    lateral-directional equations and the aerodynamic data of appendix B" (PDF p.19, printed
    p.13), at 1g level flight, h = 9144 m (Fig. 15 caption). For Fig. 12 it states that Cnβ and
    Clβ "were computed by sloping Cn and Cl between β = ±4°" (PDF p.18, printed p.12). The
    pre-registered linearisation takes central differences of a few 1e-6 rad at β = 0, a table
    breakpoint (β = 0, ±2°, ±4° …), which equals the ±2° secant there. Variants:

    * ``beta_pm<d>``: the β slopes of CY, Cl and Cn (whole build-up at the trim controls)
      replaced by the secant over ±d° (d = 2 must reproduce the base);
    * ``ixz_dropped``: the roll and yaw equations without the product of inertia;
    * ``phidot_p``: the bank-angle kinematics simplified to φ̇ = p (the exact linearisation at
      a level trim is φ̇ = p + r tan θ0, with θ0 = α0);
    * ``beta_pm4_phidot_p``: both ``beta_pm4`` and ``phidot_p``.
    """
    from aeroforge import dynamics

    doc = model["elements"][0]["table"]
    rf, ms = model["reference"], model["mass"]
    s_ref, span, mass, i = rf["S"], rf["b"], ms["mass"], ms["inertia"]
    jm = np.array([[i["ixx"], -i["ixz"]], [-i["ixz"], i["izz"]]])
    j0 = np.diag([i["ixx"], i["izz"]])
    st = f16.trim_1g_at_alpha(model, math.radians(a_deg), H)
    tr = st.trim
    lat = dynamics.linearize(model, st.spec, {"velocity": "wind"},
                             lat_inputs=["aileron", "rudder"]).lateral  # fmt: skip
    assert lat is not None and lat.state_names[:4] == ["beta", "p", "r", "phi"]
    a0 = np.asarray(lat.A, dtype=float)

    def coef(beta: float) -> np.ndarray:
        c = f16.evaluate_buildup(doc, alpha=tr.alpha, beta=beta, controls=tr.controls, mach=st.mach)
        return np.array([c["CY"], c["Cl"], c["Cn"]])

    h = 1e-7
    slope0 = (coef(h) - coef(-h)) / (2 * h)
    qs = st.qbar * s_ref
    out = {"base": a0}
    for d in (2.0, 4.0, 5.0):
        db = math.radians(d)
        dd = (coef(db) - coef(-db)) / (2 * db) - slope0
        a = a0.copy()
        a[0, 0] += qs * dd[0] / (mass * tr.airspeed)
        a[1:3, 0] += np.linalg.solve(jm, qs * span * dd[1:])
        out[f"beta_pm{d:g}"] = a
    a = a0.copy()
    a[1:3, :] = np.linalg.solve(j0, jm @ a0[1:3, :])
    out["ixz_dropped"] = a
    a = a0.copy()
    a[3, 2] = 0.0
    out["phidot_p"] = a
    a = out["beta_pm4"].copy()
    a[3, 2] = 0.0
    out["beta_pm4_phidot_p"] = a
    return st, out


def _pair(a: np.ndarray) -> list[list[float]]:
    """The roll/spiral pair: the two eigenvalues with |Im| < 1 rad/s (the Dutch roll's is > 1.5)."""
    ev = sorted((e for e in np.linalg.eigvals(a) if abs(e.imag) < 1.0), key=lambda e: (e.real, e.imag))
    return [[float(e.real), float(e.imag)] for e in ev]


def roll_spiral_sensitivity(model: dict, alphas: tuple[float, ...] = (25.0, 30.0)) -> list[dict]:
    """POST HOC (issue #95): do the 3-DOF details TP 1538 leaves open separate the roll and
    spiral roots at α 25° and 30°? Each entry gives the roll/spiral pair of the pre-registered
    matrix (``base``) and of each variant of :func:`_lateral_variants`.
    """
    out = []
    for a_deg in alphas:
        st, var = _lateral_variants(model, a_deg)
        row: dict[str, Any] = {"alpha_deg": a_deg, "airspeed": st.trim.airspeed, "lef_deg": st.lef_deg}
        row.update({k: _pair(a) for k, a in var.items()})
        out.append(row)
    return out


def fig15_roots(alpha_deg: float) -> tuple[float, float]:
    """Fig. 15's SAS-off roll and spiral roots (1/s) at ``alpha_deg``: λ = −ln 2 · (1/t½)."""
    dig = digitised()["panels"]
    return (-math.log(2.0) * fig15_point(dig, "roll.inv_t_half", alpha_deg)["value"],
            -math.log(2.0) * fig15_point(dig, "spiral.inv_t_half", alpha_deg)["value"])  # fmt: skip


def compare_roll_spiral_invariants(rows: list[dict]) -> list[dict]:
    """POST HOC (issue #95), changes no verdict: the roll/spiral pair compared through its sum
    and product, in 1/t½ units, with bands propagated from the pre-registered per-root rule.

    With Fig. 15's values u_r, u_s (matched to each row by α) and the plan's per-root
    tolerances t_r, t_s (each including the panel's reading uncertainty), the model's pair
    λ1, λ2 gives S = −(λ1 + λ2)/ln 2 and P = λ1·λ2/ln²2. The bands are the exact ranges of
    S − (u_r + u_s) and P − u_r·u_s over the box |δr| ≤ t_r, |δs| ≤ t_s: ±(t_r + t_s) for S,
    and for P the minimum and maximum of u_s·δr + u_r·δs + δr·δs over the four corners of the
    box (the expression is bilinear). So any real pair that passes the per-root rule passes
    both checks: they are a **necessary, not sufficient** condition of that rule. They do not
    check whether the roots are real, which root is which (swapped roots give the same S and
    P), or the trade-off between them (one root outside its tolerance can be offset by the
    other; see tests/test_f16_tp1538.py).

    Why these quantities: S and P are the coefficients of the pair's quadratic factor of the
    characteristic polynomial. They are smooth functions of the matrix as long as the pair stays
    apart from the Dutch roll, whereas the individual roots of a near-double pair are not
    (see :func:`roll_spiral_conditioning`).
    """
    p = plan()["comparisons"]["fig15_lateral_modes_sas_off"]["tolerances"]
    dig = digitised()["panels"]
    ln2 = math.log(2.0)
    out = []
    for r in rows:
        tol = {}
        val = {}
        for q in ("roll.inv_t_half", "spiral.inv_t_half"):
            v = fig15_point(dig, q, r["alpha_deg"])["value"]
            val[q] = v
            tol[q] = max(p[q]["rel"] * abs(v), p[q]["abs_floor"]) + dig[q]["reading_uncertainty"]
        ur, us = val["roll.inv_t_half"], val["spiral.inv_t_half"]
        tr_, ts = tol["roll.inv_t_half"], tol["spiral.inv_t_half"]
        eig = [complex(*e) for e in r["modes"]["eigenvalues"]]
        lat = [e for e in eig if abs(e.imag) < 1.0]
        assert len(lat) == 2, lat
        s_m = -sum(lat).real / ln2
        p_m = (lat[0] * lat[1]).real / ln2**2
        corners = [us * dr + ur * ds + dr * ds for dr in (-tr_, tr_) for ds in (-ts, ts)]
        p_lo, p_hi = min(corners), max(corners)
        t_s = tr_ + ts
        out.append({"alpha_deg": r["alpha_deg"], "complex_pair": abs(lat[0].imag) > 0.0,
                    "sum_model": s_m, "sum_fig15": ur + us, "sum_tolerance": t_s,
                    "sum_pass": abs(s_m - (ur + us)) <= t_s,
                    "product_model": p_m, "product_fig15": ur * us,
                    "product_band": [p_lo, p_hi],
                    "product_pass": p_lo <= p_m - ur * us <= p_hi})  # fmt: skip
    return out


def _eig_condition(a: np.ndarray) -> list[tuple[complex, float]]:
    """Each eigenvalue with its condition number κ = ‖x‖‖y‖/|yᴴx| (x right, y left eigenvector)."""
    import scipy.linalg as sl

    w, vl, vr = sl.eig(a, left=True, right=True)
    return [(complex(w[k]), float(np.linalg.norm(vl[:, k]) * np.linalg.norm(vr[:, k])
                                  / abs(np.vdot(vl[:, k], vr[:, k]))))
            for k in range(len(w))]  # fmt: skip


def _nearest_with_roots(a: np.ndarray, z1: float, z2: float) -> np.ndarray:
    """A perturbation E, confined to the roll/spiral invariant subspace, for which A + E has the
    eigenvalues z1 and z2 (and keeps the Dutch roll). With the real Schur form
    A = Q T Qᵀ ordered so that the pair's 2×2 block M0 comes first and Q1 its two columns,
    E = Q1 (M − M0) Q1ᵀ gives (A + E) Q1 = Q1 M, so ‖E‖₂ = ‖M − M0‖₂. M is the 2×2 matrix
    nearest to M0 (Frobenius) with trace z1 + z2 and determinant z1·z2. ‖E‖₂ is therefore an
    upper bound on the 2-norm distance from A to the matrices having both eigenvalues.
    """
    import scipy.linalg as sl
    from scipy.optimize import minimize

    t, q, sdim = sl.schur(a, output="real", sort=lambda re, im: abs(im) < 1.0)
    assert sdim == 2, sdim
    m0, q1 = t[:2, :2], q[:, :2]

    def cons(d: np.ndarray) -> list[float]:
        m = m0 + d.reshape(2, 2)
        return [np.trace(m) - (z1 + z2), np.linalg.det(m) - z1 * z2]

    r = minimize(lambda d: float(d @ d), np.zeros(4), constraints=[{"type": "eq", "fun": cons}],
                 method="SLSQP", options={"maxiter": 500, "ftol": 1e-16})  # fmt: skip
    e = q1 @ r.x.reshape(2, 2) @ q1.T
    ev = np.linalg.eigvals(a + e)
    assert min(abs(ev - z1)) < 1e-7 and min(abs(ev - z2)) < 1e-7, (ev, z1, z2)
    return e


def _structured_fit(a: np.ndarray, z1: float, z2: float, seeds: int = 24) -> np.ndarray:
    """The smallest relative changes (2-norm of the vector of relative changes) of the seven
    aerodynamic entries of the lateral matrix, Yβ/V, L'β, N'β, L'p, N'p, L'r and N'r (primed:
    with the product of inertia), that give A the eigenvalues z1 and z2. Kinematic and gravity
    entries are held. Multi-start SLSQP from a fixed seed; returns the relative changes."""
    from scipy.optimize import minimize

    ent = [(0, 0), (1, 0), (2, 0), (1, 1), (2, 1), (1, 2), (2, 2)]

    def mat(d: np.ndarray) -> np.ndarray:
        b = a.copy()
        for (i, j), x in zip(ent, d, strict=True):
            b[i, j] *= 1.0 + x
        return b

    cons = [{"type": "eq", "fun": lambda d, z=z: float(np.linalg.det(mat(d) - z * np.eye(4)))}
            for z in (z1, z2)]  # fmt: skip
    rng = np.random.default_rng(1538)
    best = None
    for _ in range(seeds):
        r = minimize(lambda d: float(d @ d), rng.normal(scale=0.1, size=7), constraints=cons,
                     method="SLSQP", options={"maxiter": 1000, "ftol": 1e-15})  # fmt: skip
        if not r.success:
            continue
        ev = np.linalg.eigvals(mat(r.x))
        if min(abs(ev - z1)) < 1e-6 and min(abs(ev - z2)) < 1e-6 and (best is None or r.fun < best.fun):
            best = r
    assert best is not None
    return np.asarray(best.x)


STRUCTURED_ENTRIES = ("Ybeta/V", "L'beta", "N'beta", "L'p", "N'p", "L'r", "N'r")


def roll_spiral_conditioning(model: dict, alphas: tuple[float, ...] = (20.0, 25.0, 30.0)) -> list[dict]:
    """POST HOC (issue #95), changes no verdict: how well-posed is the comparison of the
    individual roll and spiral roots with Fig. 15 at each α?

    For the pre-registered lateral matrix A and Fig. 15's roots z1 (roll) and z2 (spiral):

    * ``kappa_model``: condition numbers of the model's two roll/spiral eigenvalues;
    * ``dist_lower``: max_i σmin(A − z_i I), the smallest 2-norm perturbation that gives A even
      one of the two roots (the ε-pseudospectrum of A first contains z_i at ε = σmin(A − z_i I));
    * ``dist_upper``: ‖E‖₂ of :func:`_nearest_with_roots`, a perturbation that gives A both,
      restricted to the pair's invariant subspace, so an upper bound on the distance: an
      unrestricted search can find closer matrices;
    * ``kappa_at_fig15``: condition numbers of z1 and z2 as eigenvalues of that nearby matrix
      A + E (not of the nearest one);
    * ``open_detail_norms``: ‖ΔA‖₂ of each :func:`_lateral_variants` variant, the size of the
      changes that details TP 1538 leaves open make to A;
    * the same distances after diagonal balancing of A (``balanced``: A → D⁻¹AD, applied to
      every perturbation too), because a 2-norm in mixed units (rad, rad/s) depends on the
      scaling of the states;
    * ``structured``: the relative changes of :func:`_structured_fit`, and their rms and max.
    """
    import scipy.linalg as sl

    out = []
    for a_deg in alphas:
        z1, z2 = fig15_roots(a_deg)
        _, var = _lateral_variants(model, a_deg)
        a = var["base"]
        eye = np.eye(4)
        pair = [(w, k) for w, k in _eig_condition(a) if abs(w.imag) < 1.0]
        e = _nearest_with_roots(a, z1, z2)
        at = [(w, k) for w, k in _eig_condition(a + e) if abs(w.imag) < 1.0]
        smin = lambda m: float(np.linalg.svd(m, compute_uv=False)[-1])  # noqa: E731
        _, (sc, _) = sl.matrix_balance(a, permute=False, separate=True)
        dinv, d = np.diag(1.0 / sc), np.diag(sc)
        ab = dinv @ a @ d
        details = {k: v for k, v in var.items() if k not in ("base", "beta_pm2")}
        fit = _structured_fit(a, z1, z2)
        out.append({
            "alpha_deg": a_deg, "fig15_roots": [z1, z2], "norm_a": float(np.linalg.norm(a, 2)),
            "kappa_model": [k for _, k in pair],
            "model_pair": [[w.real, w.imag] for w, _ in pair],
            "dist_lower": max(smin(a - z1 * eye), smin(a - z2 * eye)),
            "dist_upper": float(np.linalg.norm(e, 2)),
            "kappa_at_fig15": [k for _, k in at],
            "open_detail_norms": {k: float(np.linalg.norm(v - a, 2)) for k, v in details.items()},
            "balanced": {
                "norm_a": float(np.linalg.norm(ab, 2)),
                "dist_lower": max(smin(ab - z1 * eye), smin(ab - z2 * eye)),
                "dist_upper": float(np.linalg.norm(dinv @ e @ d, 2)),
                "open_detail_norms": {k: float(np.linalg.norm(dinv @ (v - a) @ d, 2))
                                      for k, v in details.items()},
            },
            "structured": {"relative_change": dict(zip(STRUCTURED_ENTRIES, fit.tolist(), strict=True)),
                           "rms": float(np.sqrt(np.mean(fit**2))), "max": float(np.max(np.abs(fit)))},
        })  # fmt: skip
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    model = f16.dynamics_model()
    doc = model["elements"][0]["table"]
    pl = plan()["comparisons"]
    result: dict = {}

    rows = fig15(model)
    cmp = compare_fig15(rows)
    result["fig15_trims"] = [{k: v for k, v in r.items() if k != "modes"} for r in rows]
    result["fig15"] = cmp
    print("Fig. 15 SAS-off, 1g at h = 9144 m (flap on schedule)")
    print(" alpha   V m/s   Mach  lef deg  dh deg")
    for r in rows:
        print(f" {r['alpha_deg']:5.0f} {r['airspeed']:7.2f} {r['mach']:6.3f} {r['lef_deg']:8.3f}"
              f" {r['stabilator_deg']:7.3f}  flags {r['flags']}")  # fmt: skip
    print(" alpha quantity                model     Fig.15    diff      tol    verdict")
    for c in cmp:
        m = "   --   " if c["model"] is None else f"{c['model']:8.4f}"
        d = "   --   " if c["model"] is None else f"{c['model'] - c['fig15']:+8.4f}"
        print(f" {c['alpha_deg']:5.0f} {c['quantity']:22s} {m}  {c['fig15']:8.4f} {d} {c['tolerance']:7.4f}"
              f"  {'PASS' if c['pass'] else 'FAIL'}{'  (' + c['note'] + ')' if c['note'] else ''}")  # fmt: skip
    print(f" pass {sum(c['pass'] for c in cmp)} of {len(cmp)}")
    stable = all(e[0] < 0.0 for r in rows for e in r["modes"]["eigenvalues"])
    result["fig15_text_all_stable"] = stable
    print(f"text: all SAS-off lateral roots stable for alpha 5-30: {'PASS' if stable else 'FAIL'}")

    sm = f16.static_margin(doc)
    p = pl["static_margin"]
    result["static_margin"] = {"model": sm, "reference": p["value"], "tolerance": p["tolerance"],
                               "pass": abs(sm - p["value"]) <= p["tolerance"]}  # fmt: skip
    print(f"static margin: model {100 * sm:+.2f} %  TP 1538 {100 * p['value']:+.1f} %  "
          f"tol {100 * p['tolerance']:.1f}  {'PASS' if result['static_margin']['pass'] else 'FAIL'}")  # fmt: skip

    ds = pl["deep_stall_trim"]
    result["deep_stall"] = {}
    for key, c in ds["cases"].items():
        zs = f16.pitch_trim_alphas(doc, math.radians(c["delta_h_deg"]))
        stable = [z for z in zs if z["stable"]]
        near = min(stable, key=lambda z: abs(z["alpha_deg"] - c["alpha_deg"])) if stable else None
        ok = near is not None and abs(near["alpha_deg"] - c["alpha_deg"]) <= ds["tolerance_deg"]
        result["deep_stall"][key] = {"zeros": zs, "model": near, "reference": c["alpha_deg"], "pass": ok}
        print(f"deep stall {key}: zeros {[(round(z['alpha_deg'], 2), z['stable']) for z in zs]}  "
              f"stable trim {near['alpha_deg'] if near else None:.2f} deg vs {c['alpha_deg']} "
              f"+- {ds['tolerance_deg']}  {'PASS' if ok else 'FAIL'}")  # fmt: skip

    st = f16.trim_1g_at_alpha(model, math.radians(10.0), H)
    lon = f16.longitudinal_modes(model, st)
    tel = f16.stabilator_doublet(model, st)
    result["doublet"] = {"trim_airspeed": st.trim.airspeed, "lef_deg": st.lef_deg,
                         "longitudinal_modes": lon,
                         "alpha_deg_at": {str(t): math.degrees(float(tel["alpha"][round(t / 0.005)]))
                                          for t in (0, 1, 2, 3, 4, 6, 8, 10)},
                         "flags": int(max(tel.flags))}  # fmt: skip
    print("open-loop stabilator doublet (+-1 deg, 1 s each, from t = 1 s) at alpha 10 deg, h 9144 m:")
    for md in lon:
        print(f"  {md['label']:18s} re {md['re']:+.4f} im {md['im']:+.4f} "
              f"{'t_double' if md['re'] > 0 else 't_half'} {md['t_half_or_double']:.3f} s")  # fmt: skip
    print("  alpha(t):", {k: round(v, 3) for k, v in result["doublet"]["alpha_deg_at"].items()})

    smf = {f"{lef:g}": f16.static_margin_flap_fixed(doc, lef) for lef in (0.0, 25.0)}
    result["static_margin_flap_fixed"] = {
        "values": smf, "alpha_deg": [0.0, 10.0],
        "note": "extra output, not the pre-registered comparison: the plan's secant with the "
                "flap held at the given angle (deg). TP 1538 does not state the flap position "
                "of its -4 percent."}  # fmt: skip
    print("static margin, flap fixed (extra output, not compared): "
          + ", ".join(f"{k} deg {100 * v:+.2f} %" for k, v in smf.items()))  # fmt: skip

    print("POST HOC diagnostics (not part of the plan):")
    pairs = roll_spiral_pair(rows)
    result.setdefault("post_hoc", {})["roll_spiral_pair"] = pairs
    for q in pairs:
        print(f"  alpha {q['alpha_deg']:4.0f}: roll+spiral sum model {q['model_sum']:+.4f} Fig.15 {q['fig15_sum']:+.4f};"
              f" product model {q['model_product']:.5f} Fig.15 {q['fig15_product']:.5f};"
              f" disc/s^2 model {q['model_disc_over_s2']:+.3f} Fig.15 {q['fig15_disc_over_s2']:+.3f}")  # fmt: skip
        print(f"      model/Fig.15 - 1: sum {q['model_sum'] / q['fig15_sum'] - 1:+.3f}"
              f" (reading unc {q['fig15_sum_rel_reading_unc']:.3f}), product"
              f" {q['model_product'] / q['fig15_product'] - 1:+.3f}"
              f" (reading unc {q['fig15_product_rel_reading_unc']:.3f}); disc/s^2 of model s with"
              f" Fig.15 P {q['disc_model_sum_fig15_product']:+.3f}, of Fig.15 s with model P"
              f" {q['disc_fig15_sum_model_product']:+.3f}")  # fmt: skip
    sens = roll_spiral_sensitivity(model)
    result["post_hoc"]["roll_spiral_sensitivity"] = sens
    for q in sens:
        print(f"  alpha {q['alpha_deg']:4.0f} roll/spiral pair (re, im): base {q['base']}")
        for k in ("beta_pm2", "beta_pm4", "beta_pm5", "ixz_dropped", "phidot_p", "beta_pm4_phidot_p"):
            print(f"      {k:12s} {[[round(x, 5) for x in e] for e in q[k]]}")
    inv = compare_roll_spiral_invariants(rows)
    result["post_hoc"]["roll_spiral_invariants"] = inv
    print("  roll/spiral pair through its sum S and product P (1/t_half units; tolerances propagated"
          " from the per-root rule; necessary, not sufficient):")  # fmt: skip
    for q in inv:
        print(f"    alpha {q['alpha_deg']:4.0f} {'complex' if q['complex_pair'] else 'real   '}"
              f" S model {q['sum_model']:.4f} Fig.15 {q['sum_fig15']:.4f} tol {q['sum_tolerance']:.4f}"
              f" {'PASS' if q['sum_pass'] else 'FAIL'};  P model {q['product_model']:.5f}"
              f" Fig.15 {q['product_fig15']:.5f} band [{q['product_band'][0]:+.5f}, {q['product_band'][1]:+.5f}]"
              f" {'PASS' if q['product_pass'] else 'FAIL'}")  # fmt: skip
    cond = roll_spiral_conditioning(model)
    result["post_hoc"]["roll_spiral_conditioning"] = cond
    print("  conditioning of the roll/spiral roots (2-norm, states rad and rad/s; [balanced]):")
    for q in cond:
        b = q["balanced"]
        print(f"    alpha {q['alpha_deg']:4.0f}: kappa model {[round(k, 1) for k in q['kappa_model']]},"
              f" at Fig.15's roots {[round(k, 1) for k in q['kappa_at_fig15']]}; distance to Fig.15's"
              f" roots {q['dist_lower']:.4f}..{q['dist_upper']:.4f} of ||A|| {q['norm_a']:.3f}"
              f" [{b['dist_lower']:.4f}..{b['dist_upper']:.4f} of {b['norm_a']:.3f}]")  # fmt: skip
        print("      open details ||dA||: " + ", ".join(
            f"{k} {v:.3f} [{b['open_detail_norms'][k]:.3f}]" for k, v in q["open_detail_norms"].items()))  # fmt: skip
        st_ = q["structured"]
        print(f"      structured fit to Fig.15's roots: rms {100 * st_['rms']:.1f} %, max {100 * st_['max']:.1f} %: "
              + ", ".join(f"{k} {100 * v:+.1f} %" for k, v in st_["relative_change"].items()))  # fmt: skip
    if a.json:
        a.json.write_text(json.dumps(result, indent=1, default=float) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
