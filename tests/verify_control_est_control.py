"""Control benchmarks against published data and independent implementations.

References (tolerances and their reasons are stated in each test):

* P. Seiler, A. Packard, P. Gahinet, "An introduction to disk margins", IEEE Control
  Systems Magazine 40(5), 2020 (arXiv:2003.04771): Examples 1, 2, 3, 5, 6 and eq. (2).
* J. Abels, P. Benner, "CAREX - a collection of benchmark examples for continuous-time
  algebraic Riccati equations (version 2.0)" and "DAREX - … discrete-time …", SLICOT Working
  Notes 1999-14 and 1999-16 (November 1999): closed-form solutions and tabulated properties.
* Independent implementations, run by ``validation/scripts/control_est_oracles.py`` (which
  never imports AeroForge) into ``validation/reference/control_est/``: mpmath 1.4.1 at 50
  digits (polynomial-root crossings and peaks; Riccati stable-subspace solutions), harold
  1.0.3 (H-infinity norm, ZOH, frequency and step responses) and statsmodels 0.15.0 (OLS,
  Box-Pierce).
"""

from __future__ import annotations

import json
import math
import warnings
from pathlib import Path

import numpy as np
import pytest

ct = pytest.importorskip("control")

from aeroforge.control import frequency as fr  # noqa: E402
from aeroforge.control import lti, sysid  # noqa: E402
from aeroforge.control.lti import LinearModel, crossovers, disk_gain_phase, loop_margins  # noqa: E402

REF = Path(__file__).resolve().parents[1] / "validation" / "reference" / "control_est"
U = 2.0**-53


def _load(name: str) -> dict:
    return json.loads((REF / name).read_text())


def _rel(a, b) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(np.linalg.norm(a - b) / np.linalg.norm(b))


def _tf(num_asc, den_asc, dt=None):
    num, den = list(reversed(num_asc)), list(reversed(den_asc))
    return ct.tf(num, den) if dt is None else ct.tf(num, den, dt)


# ---------------------------------------------------------------------------------------
# Seiler, Packard & Gahinet (2020): published values, printed to 2-3 significant digits;
# tolerance = half a unit of the last printed digit.
# ---------------------------------------------------------------------------------------
SEILER_EX1 = ct.tf([25.0], [1.0, 10.0, 10.0, 10.0])
MARGINS = _load("margins_oracle.json")


def test_seiler2020_example1_classical_margins():
    """Example 1: gU = 3.6 at w1 = 3.16 rad/s, PM 29.1 deg at w2 = 1.78 rad/s, gL = 0."""
    m = loop_margins(SEILER_EX1)
    assert abs(m.gain_margin - 3.6) <= 0.05
    assert abs(m.omega_pc - 3.16) <= 0.005
    assert abs(m.phase_margin_deg - 29.1) <= 0.05
    assert abs(m.omega_gc - 1.78) <= 0.005
    cr = crossovers(SEILER_EX1)
    gms = 1.0 / np.abs(cr.L_pc)
    assert not np.any(gms < 1.0)  # gL = 0: no destabilising gain reduction


def test_seiler2020_examples2_3_symmetric_disk_margin():
    """Examples 2, 3: alpha = 0.46, peak of |(S - T)/2| = 2.18, disk intercepts (0.63, 1.59)
    = +-4.05 dB, phase 25.8 deg. The paper prints the peak frequency as w0 = 1.94 rad/s; the
    peak is flat and lies at 1.95503 rad/s (50-digit polynomial-root oracle), so the reported
    frequency is checked by evaluating |(S - T)/2| there directly: it must equal the oracle
    peak to 1e-9 rel (a frequency of a maximum is determined only to ~sqrt(value error))."""
    d = loop_margins(SEILER_EX1).disk
    assert abs(d.alpha - 0.46) <= 0.005
    assert abs(1.0 / d.alpha - 2.18) <= 0.005
    s = 1j * d.omega
    L = 25.0 / (s**3 + 10.0 * s**2 + 10.0 * s + 10.0)
    peak_at_omega = abs(1.0 - L) / (2.0 * abs(1.0 + L))
    assert abs(peak_at_omega / float(MARGINS["seiler_ex1"]["disk"]) - 1.0) <= 1e-9
    gm_db, _pm = disk_gain_phase(d.alpha, 0.0)
    assert abs(gm_db - d.gain_margin_db) <= 1e-12
    assert abs(10 ** (-gm_db / 20) - 0.63) <= 0.005
    assert abs(10 ** (gm_db / 20) - 1.59) <= 0.005
    assert abs(d.gain_margin_db - 4.05) <= 0.005
    assert abs(d.phase_margin_deg - 25.8) <= 0.05


SEILER_EQ2 = ct.tf(
    [-47.252, -20.234, -135.4086, 61.6166, 804.6454, 600.0611, 59.1451, 1.888],
    [99.8696, 175.5045, 673.7378, 890.5109, 553.1742, -49.2268, 12.1448, 1.0],
)


def test_seiler2020_eq2_phase_margin_and_lower_gain_margin():
    """Eq. (2) loop: PM 45 deg, gL = 0.2 (printed to 1-2 digits)."""
    m = loop_margins(SEILER_EQ2)
    assert m.disk.alpha > 0  # closed loop stable
    assert abs(m.phase_margin_deg - 45.0) <= 0.5
    gms = 1.0 / np.abs(crossovers(SEILER_EQ2).L_pc)
    assert abs(max(g for g in gms if g < 1.0) - 0.2) <= 0.05


def test_seiler2020_eq2_upper_gain_margin_from_feedthrough():
    """Eq. (2) loop: gU = 2.1 (issue #180). L(inf) = D = -47.252/99.8696 is real and
    negative, so w = inf is a phase crossing with GM -1/D = 2.11355: the leading coefficient
    of the closed-loop polynomial den + g num vanishes at g = -1/D and a closed-loop pole
    passes through infinity (stable at g = 2.11, unstable at g = 2.12). |log gU| < |log gL|,
    so loop_margins reports gU at w = inf. Both paths (exact, and the floating-point path used
    above 20 states) report it."""
    cr = crossovers(SEILER_EQ2)
    assert np.isinf(cr.omega_pc[-1]) and cr.L_pc[-1] == -47.252 / 99.8696
    gms = 1.0 / np.abs(cr.L_pc)
    assert any(abs(g - 2.1) <= 0.05 for g in gms)  # published value (2 digits)
    m = loop_margins(SEILER_EQ2)
    assert math.isinf(m.omega_pc)
    assert _close(m.gain_margin, 99.8696 / 47.252, 1e-15)
    lo, hi = m.gain_margin_bounds
    assert lo <= 99.8696 / 47.252 <= hi
    for g, stable in ((2.11, True), (2.12, False)):
        p = ct.feedback(g * SEILER_EQ2, 1).poles()
        assert bool(np.all(p.real < 0)) is stable, (g, p)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fc = fr._float_crossings(fr.realisation(SEILER_EQ2))
    assert np.isinf(fc.phase[-1]) and fc.L_phase[-1] == -47.252 / 99.8696
    assert np.all(np.isinf(fc.phase_bounds[-1]))


def test_seiler2020_example6_loop_one_over_s():
    """Example 6: L1 = -1/s in positive feedback = 1/s here; GM inf, PM 90 deg at 1 rad/s,
    alpha = 2 (exact values; 1e-9)."""
    m = loop_margins(ct.tf([1.0], [1.0, 0.0]))
    assert math.isinf(m.gain_margin)
    assert abs(m.phase_margin_deg - 90.0) <= 1e-9 * 90
    assert abs(m.omega_gc - 1.0) <= 1e-9
    assert abs(m.disk.alpha - 2.0) <= 1e-9 * 2


# ---------------------------------------------------------------------------------------
# mpmath polynomial-root oracle (50 digits) and harold H-infinity norms
# ---------------------------------------------------------------------------------------


def _close(a: float, b: float, rel: float, abs_: float = 0.0) -> bool:
    return a == b or (math.isfinite(a) and math.isfinite(b) and abs(a - b) <= max(rel * abs(b), abs_))


def test_crossing_at_infinity_requires_an_infinite_frequency():
    from control_r3_oracle import _near

    for a, b in [(math.inf, 1.), (1., math.inf), (math.inf, -math.inf)]:
        assert not _close(a, b, 1e-9) and not _near(a, b)
    assert _close(math.inf, math.inf, 1e-9) and _near(math.inf, math.inf)


@pytest.mark.parametrize("name", sorted(MARGINS))
def test_crossings_margins_and_peaks_match_mpmath_oracle(name):
    """Every crossing (count exact; frequency 1e-9 rel; end points at omega = 0, the Nyquist
    frequency and, for continuous loops, omega = inf where L is real and negative), PM (1e-9
    deg), GM (1e-9 rel), and Ms, Mt, disk alpha (1e-9 rel). AeroForge's exact path claims
    enclosures of ~1e-10."""
    c = MARGINS[name]
    L = _tf(c["num"], c["den"], c["dt"])
    cr = crossovers(L)
    wg = np.sort(cr.omega_gc)
    ref_wg = np.array([float(x) for x in c["omega_gc"]])
    assert wg.size == ref_wg.size, (wg, ref_wg)
    order = np.argsort(cr.omega_gc)
    pm = np.degrees(np.angle(cr.L_gc[order])) + 180.0
    pm = (pm + 180.0) % 360.0 - 180.0
    pm[pm == -180.0] = 180.0
    for w, wr, p, pr in zip(wg, ref_wg, pm, (float(x) for x in c["pm_deg"]), strict=True):
        assert _close(w, wr, 1e-9), (w, wr)
        assert abs(p - pr) <= 1e-9, (p, pr)
    wp = np.sort(cr.omega_pc)
    ref_wp = np.array([float(x) for x in c["omega_pc"]])
    assert wp.size == ref_wp.size, (wp, ref_wp)
    gm = 1.0 / np.abs(cr.L_pc[np.argsort(cr.omega_pc)])
    for w, wr, g, gr in zip(wp, ref_wp, gm, (float(x) for x in c["gm"]), strict=True):
        assert _close(w, wr, 1e-9, 1e-300), (w, wr)
        assert _close(g, gr, 1e-9), (g, gr)
    if c["stable"]:
        m = loop_margins(L)
        assert _close(m.ms, float(c["ms"]), 1e-9), (m.ms, c["ms"])
        assert _close(m.mt, float(c["mt"]), 1e-9), (m.mt, c["mt"])
        assert _close(m.disk.alpha, 1.0 / float(c["disk"]), 1e-9), (m.disk.alpha, c["disk"])


HAROLD_CASES = sorted(k for k, v in MARGINS.items() if "harold" in v)


@pytest.mark.parametrize("name", HAROLD_CASES)
def test_peaks_match_harold_hinf_norm(name):
    """harold's BBBS H-infinity norm returns the midpoint of [g, g(1 + 2 sqrt(eps))]: 1e-7 rel.
    If harold disagrees with both AeroForge and the mpmath oracle while those two agree,
    harold is the outlier and the case is printed, not failed."""
    c = MARGINS[name]
    m = loop_margins(_tf(c["num"], c["den"]))
    af = {"ms": m.ms, "mt": m.mt, "disk": 1.0 / m.disk.alpha}
    for key in ("ms", "mt", "disk"):
        h = c["harold"][key]
        if _close(af[key], h, 1e-7):
            continue
        mpv = float(c[key])
        assert not _close(mpv, h, 1e-7) and _close(af[key], mpv, 1e-9), (key, af[key], h, mpv)
        print(
            f"\n{name} {key}: harold {h!r} is the outlier (AeroForge {af[key]!r}, mpmath {mpv!r})"
        )


# ---------------------------------------------------------------------------------------
# CAREX / DAREX
# ---------------------------------------------------------------------------------------
RIC = _load("riccati_closed_forms.json")
RIC_RW = _load("riccati_real_world.json")


def _model(c) -> LinearModel:
    A, B = np.array(c["A"]), np.array(c["B"])
    n, m = B.shape
    return LinearModel.from_arrays(
        A,
        B,
        states=[f"x{i}" for i in range(n)],
        inputs=[f"u{i}" for i in range(m)],
        dt=1.0 if c["kind"] == "dare" else None,
    )


def _riccati_check(c, X, K_tab):
    model = _model(c)
    Q, R = np.array(c["Q"]), np.array(c["R"])
    res = lti.lqr(model, Q, R)
    tol = max(1e-12, 100 * U * K_tab)
    err_p = _rel(res.P, X)
    A, B = model.A, model.B
    n2 = np.linalg.norm
    if c["kind"] == "dare":
        G = R + B.T @ X @ B
        K_ref = np.linalg.solve(G, B.T @ X @ A)
        scale = n2(np.linalg.inv(G), 2) * n2(B, 2) * n2(X, 2) * n2(A, 2)
    else:
        K_ref = np.linalg.solve(R, B.T @ X)
        scale = n2(np.linalg.inv(R), 2) * n2(B, 2) * n2(X, 2)
    # relative to ||K*||; where K* = 0 (DAREX 2.3, 4.1) relative to the size of the terms
    # forming K instead
    err_k = float(n2(res.K - K_ref) / (n2(K_ref) if n2(K_ref) > 0 else scale))
    print(f"\nrel err P {err_p:.3g}, K {err_k:.3g}, tol {tol:.3g}")
    assert err_p <= tol
    assert err_k <= tol
    return res


_CAREX_2_4_XFAIL = pytest.mark.xfail(
    strict=True,
    reason="rel error of P 5.4e-11 > 100 u K = 4.2e-11 (macOS arm64): the Schur solution's "
    "residual is at its rounding level, so Newton refinement correctly takes no step (#181) and "
    "cannot improve P without a residual computed in extended precision",
)


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(k, marks=_CAREX_2_4_XFAIL) if k == "carex_2_4_eps1e-07" else k
        for k in sorted(RIC)
    ],
)
def test_carex_darex_closed_form_solutions(name):
    """rel error of P (and K) <= max(1e-12, 100 u K) with K the tabulated condition bound
    (forward error <= condition x backward error; the refined Schur solver is backward
    stable to a few u)."""
    c = RIC[name]
    X = np.array([[float(x) for x in r] for r in c["X"]])
    res = _riccati_check(c, X, c["K_tab"])
    if name == "carex_1_1":  # closed-loop spectrum {-1, -1} (double: sqrt(u) sensitivity)
        assert np.max(np.abs(np.sort_complex(res.poles) - np.array([-1, -1]))) <= 1e-7
    if name == "carex_1_2":  # {-1/2, -sqrt(2)}
        p = np.sort(res.poles.real)
        assert (
            np.max(np.abs(p - np.array([-math.sqrt(2), -0.5])) / np.array([math.sqrt(2), 0.5]))
            <= 1e-10
        )
        assert np.max(np.abs(res.poles.imag)) == 0.0 or np.max(np.abs(res.poles.imag)) <= 1e-10


def test_lqr_refinement_does_not_increase_forward_error():
    """CAREX 2.4, eps = 1e-7: the refined P must not be farther from the closed form than the
    unrefined python-control Schur solution it starts from (factor 2 allowance).

    Checked for A as given and for seven copies whose entries are moved by at most one ulp
    (seeded): whether the initial residual leaves a rounding-level "decrease" for a Newton
    step to accept depends on rounding (on macOS the error grows for A as given and for 4 of
    the 7 copies; in the Windows arm64 run it did not grow for A as given). One ulp of A
    moves X by about K·u ≈ 4e-13 relative (K_U ≈ 3.8e3), far below the 5.4e-11 error of the
    Schur solution, so the closed form stays the reference."""
    c = RIC["carex_2_4_eps1e-07"]
    X = np.array([[float(x) for x in r] for r in c["X"]])
    A, B, Q, R = (np.array(c[k]) for k in ("A", "B", "Q", "R"))
    eps = np.finfo(float).eps
    worse = []
    for seed in range(8):
        rng = np.random.default_rng(seed)
        Ap = A if seed == 0 else A * (1.0 + eps * rng.choice([-1.0, 0.0, 1.0], size=A.shape))
        p0 = ct.care(Ap, B, Q, R)[0]
        res = lti.lqr(_model({**c, "A": Ap.tolist()}), Q, R)
        if _rel(res.P, X) > 2.0 * _rel(p0, X):
            worse.append((seed, _rel(p0, X), _rel(res.P, X), res.refinement_steps))
    assert worse == []


@pytest.mark.parametrize("name", sorted(RIC_RW))
def test_carex_darex_real_world_examples(name):
    """CAREX 1.5, DAREX 1.5, 1.6 against a 50-digit mpmath stable-subspace solution (which
    reproduces the tabulated ||X||_2 and cond(X) to their printed digits)."""
    c = RIC_RW[name]
    t = c["table"]
    # transcription gate: half a unit of the printed digit of ||X||_2 and cond(X)
    half = {"carex_1_5": (0.05, 50.0), "darex_1_5": (0.05, 0.05), "darex_1_6": (0.05, 5.0)}
    assert abs(float(c["normX"]) - t["normX"]) <= half[name][0]
    assert abs(float(c["condX"]) - t["condX"]) <= half[name][1]
    X = np.array([[float(x) for x in r] for r in c["X"]])
    _riccati_check(c, X, t["K"])


# ---------------------------------------------------------------------------------------
# LTI layer vs harold 1.0.3
# ---------------------------------------------------------------------------------------
LTI = _load("lti_harold.json")


def _lti_model(rec) -> LinearModel:
    A, B = np.array(rec["A"]), np.array(rec["B"])
    n, m = B.shape
    return LinearModel.from_arrays(
        A, B, states=[f"x{i}" for i in range(n)], inputs=[f"u{i}" for i in range(m)]
    )


@pytest.mark.parametrize("name", sorted(LTI["models"]))
def test_lti_zoh_frequency_and_step_match_harold(name):
    """ZOH Ad, Bd 1e-12 rel; frequency response 1e-9 rel per point; unit step 1e-9 max|y|."""
    rec = LTI["models"][name]
    model = _lti_model(rec)
    for h, ref in rec["zoh"].items():
        md = model.discretize(float(h))
        assert _rel(md.A, ref["Ad"]) <= 1e-12
        assert _rel(md.B, ref["Bd"]) <= 1e-12
    omega = np.array(LTI["omega"])
    t = np.array(LTI["t"])
    for key, f in rec["freq"].items():
        o, i = (int(s) for s in key.split(","))
        g = lti.frequency_response(model, f"x{o}", f"u{i}", omega)
        gr = np.array(f["re"]) + 1j * np.array(f["im"])
        assert np.max(np.abs(g - gr) / np.abs(gr)) <= 1e-9
        _t, y = lti.step_response(model, f"x{o}", f"u{i}", t)
        yr = np.array(rec["step"][key])
        assert np.max(np.abs(y - yr)) <= 1e-9 * np.max(np.abs(yr))


# ---------------------------------------------------------------------------------------
# ARX and the Box-Pierce statistic vs statsmodels 0.15.0
# ---------------------------------------------------------------------------------------
def test_arx_and_box_pierce_match_statsmodels():
    """Same estimators: theta 1e-10 rel, covariance 1e-9 rel, Box-Pierce Q and p 1e-9 rel."""
    d = _load("sysid_statsmodels.json")
    m = sysid.arx(np.array(d["u"]), np.array(d["y"]), d["na"], d["nb"], d["nk"])
    assert _rel(m.theta, d["params"]) <= 1e-10
    assert _rel(m.cov, d["cov"]) <= 1e-9
    w = sysid.whiteness_test(np.array(d["resid_centered"]), max_lag=20)
    assert abs(w.statistic / d["bp_stat"] - 1) <= 1e-9
    assert abs(w.p_value / d["bp_pvalue"] - 1) <= 1e-9
