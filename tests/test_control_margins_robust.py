"""Regression tests for the robust margin algorithms (defects D1-D3, D8, D9 and D2).

References are analytic (derived in each test), the re-check reviewer's exact-arithmetic
oracle in tests/control_recheck_oracle.py (rational Faddeev-LeVerrier transfer function and
Sturm-sequence root isolation; it shares no method with aeroforge.control.frequency), and the
first reviewer's grid-free oracle in tests/control_verify_oracle.py (pencil eigenvalues +
Brent). The implementation adopted the pencil oracle's method, so agreement with it is a
consistency check only, **not independent evidence** (re-check nit N9); the independent
reference for the adversarial and random loops is the exact oracle. The pencil oracle can
return the same root twice when two pencil eigenvalues converge to it, so its output is
de-duplicated at 1e-10 relative here.

Tolerances (fixed before running):
* crossing count: exact. Crossing frequency: 1e-9 relative (both sides Brent-refine a simple
  root to ~1e-15 relative; 1e-9 leaves margin for the root's conditioning).
* analytic PM: 1e-7 deg; analytic GM: 1e-9 relative (frequency tolerance times |dL/dw|).
* H-infinity peak: the reported value must be attained (|G(w)| equals it to 1e-12 relative,
  one dense LU solve); the oracle must find no verified |G| = gamma crossing at
  gamma = (1 + 1e-8) peak, and a dense scan around the peak and every pole (spacing 1e-3 of
  the smallest pole decay rate) must not exceed (1 + 1e-9) peak. 1e-8 / 1e-9 are well above
  the iteration tolerance (2e-10) and well below any physically meaningful change.
"""

import math
import warnings

import control as ct
import numpy as np
import pytest
from control_recheck_oracle import ExactLoop, classical
from control_verify_oracle import crossings, evaluate

from aeroforge.control import frequency as fr
from aeroforge.control.lti import crossovers, disk_gain_phase, disk_margin, loop_margins

s = ct.tf("s")
REL_W = 1e-9


def _abcd(L):
    return (np.asarray(L.A, float), np.asarray(L.B, float), np.asarray(L.C, float),
            np.asarray(L.D, float))


def _dt(L):
    return None if L.dt in (0, None) else float(L.dt)


def _uniq(x):
    out = []
    for v in np.sort(np.asarray(x, float)):
        if not out or (math.isinf(v) and v != out[-1]) or abs(v - out[-1]) > 1e-10 * max(
                abs(v), 1e-300):
            out.append(v)
    return np.array(out)


def _same_as_exact_oracle(L, cr):
    """Independent check: crossing counts exact, frequencies 1e-9 relative (REL_W)."""
    lp = ExactLoop.from_ss(*_abcd(L), _dt(L))
    o = classical(lp)
    assert cr.omega_gc.size == o["w_gc"].size, (cr.omega_gc, o["w_gc"])
    np.testing.assert_allclose(np.sort(cr.omega_gc), np.sort(o["w_gc"]), rtol=REL_W, atol=0)
    assert cr.omega_pc.size == len(o["w_pc"]), (cr.omega_pc, o["w_pc"])
    np.testing.assert_allclose(np.sort(cr.omega_pc), np.sort(o["w_pc"]), rtol=REL_W, atol=0)


def _same_as_oracle(L):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cr = crossovers(L)
    _same_as_exact_oracle(L, cr)
    o = crossings(*_abcd(L), _dt(L))
    ogc, opc = _uniq(o["gc"]), _uniq(o["pc"])
    assert cr.omega_gc.size == ogc.size, (cr.omega_gc, ogc)
    np.testing.assert_allclose(np.sort(cr.omega_gc), ogc, rtol=REL_W)
    assert cr.omega_pc.size == opc.size, (cr.omega_pc, opc)
    np.testing.assert_allclose(np.sort(cr.omega_pc), opc, rtol=REL_W, atol=0)
    return cr


# --------------------------------------------------------------------------------------
# adversarial loops vs the exact oracle (independent) and the pencil oracle (consistency)
# --------------------------------------------------------------------------------------
_ADVERSARIAL = {
    # D1: crossover two decades above the largest pole
    "high_gain_2e4": ct.ss(2e4 / (s * (s + 1))),
    "high_gain_1e8": ct.ss(1e8 / (s * (s + 1) * (s / 10 + 1))),
    # D3: integrators with crossovers far from 1 rad/s
    "integrator_1e-4": ct.ss(1e-4 / s),
    "integrator_1e5": ct.ss(1e5 / s),
    "double_integrator_lead": ct.ss(1e-6 * (s / 1e-4 + 1) / s**2),
    # D8: resonances far narrower than any fixed grid (|L| > 1 band ~1e-4 and ~1e-6 wide)
    "zeta_1e-5": ct.ss(1e-4 * 100 / (s**2 + 2e-5 * 10 * s + 100)),
    "zeta_1e-7": ct.ss(1e-6 * 1e4 / (s**2 + 2e-7 * 100 * s + 1e4)),
    "notch_and_peak": ct.ss(5 * (s**2 + 2e-4 * 3 * s + 9) / ((s + 1) * (s**2 + 2e-5 * 7 * s + 49))),
    # D9: poles on the imaginary axis
    "axis_pole": ct.ss((s + 2) / ((s**2 + 1) * (s + 3))),
    "axis_pole_high_gain": ct.ss(50 * (s + 2) / ((s**2 + 4) * (s + 3))),
    # |D| close to 1 (weak gain bound) and |D| > 1
    "feedthrough_0.999": ct.ss(0.999 * (s + 2) / (s + 1)),
    "feedthrough_3": ct.ss(3 * (s + 1) / (s + 4)),
    # unstable open loop
    "two_rhp": ct.ss(ct.tf([10, 4], [1, -1, 6])),
}


@pytest.mark.parametrize("name", list(_ADVERSARIAL))
def test_adversarial_crossovers_match_grid_free_oracle(name):
    _same_as_oracle(_ADVERSARIAL[name])


def test_random_loops_match_grid_free_oracle():
    # 120 seeded random loops (orders 1-7, continuous and discrete, gains over 6 decades,
    # some with feedthrough). Deterministic per seed. Each is compared with the exact oracle
    # (independent) and with the pencil oracle (consistency only, N9).
    rng = np.random.default_rng(7)
    for k in range(120):
        n = int(rng.integers(1, 8))
        disc = k % 2 == 1
        A = rng.normal(size=(n, n)) * rng.choice([0.1, 1.0, 10.0])
        if disc:
            A = A / (max(abs(np.linalg.eigvals(A))) * rng.uniform(0.5, 1.3))
        B = rng.normal(size=(n, 1))
        C = rng.normal(size=(1, n)) * 10 ** rng.uniform(-3, 3)
        D = np.array([[0.0 if rng.random() < 0.6 else 0.5 * rng.normal()]])
        _same_as_oracle(ct.ss(A, B, C, D, dt=0.02 if disc else 0))


# --------------------------------------------------------------------------------------
# analytic cases
# --------------------------------------------------------------------------------------
def test_feedthrough_near_one_crossover_analytic():
    # L = d (s+2)/(s+1), d = 0.999: |L|^2 = d^2 (w^2+4)/(w^2+1) = 1 -> w^2 = (4 - c)/(c - 1),
    # c = 1/d^2. Crossover ~38.7 rad/s, far above the pole; found via the gain bound.
    d = 0.999
    c = 1 / d**2
    w = math.sqrt((4 - c) / (c - 1))
    m = loop_margins(ct.ss(d * (s + 2) / (s + 1)))
    assert m.omega_gc == pytest.approx(w, rel=1e-9)
    # arg L = atan(w/2) - atan(w) (in (-90, 0) deg) -> PM = 180 + arg L, already in (-180, 180]
    assert m.phase_margin_deg == pytest.approx(
        180 + math.degrees(math.atan(w / 2) - math.atan(w)), abs=1e-7)


def test_integrator_gain_sweep_pm_is_90():
    # L = k/s: |L| = 1 at w = k, arg L = -90 deg -> PM = 90 deg for every k > 0.
    for k in (1e-6, 1e-3, 1.0, 1e3, 1e6):
        m = loop_margins(ct.ss(k / s))
        assert m.omega_gc == pytest.approx(k, rel=1e-9)
        assert m.phase_margin_deg == pytest.approx(90.0, abs=1e-7)


def test_discrete_pole_at_nyquist_analytic():
    # L = K/(z + 1), K = 1: |L| = K/(2 cos(t/2)) = 1 at t = 2 acos(K/2) = 2 pi/3;
    # arg L = -t/2 -> PM = 180 - 60 = 120 deg. L is real only at t = 0 (L = 1/2 > 0) and at
    # the Nyquist pole (excluded), so there is no phase crossover. Exercises the flipped
    # Cayley map (pole at z = -1).
    h = 0.02
    L = ct.ss(ct.tf([1.0], [1.0, 1.0], h))
    m = loop_margins(L)
    assert m.omega_gc == pytest.approx(2 * math.pi / 3 / h, rel=1e-9)
    assert m.phase_margin_deg == pytest.approx(120.0, abs=1e-7)
    assert math.isinf(m.gain_margin)


def test_discrete_poles_at_both_unit_circle_ends_analytic():
    # L = K/(z^2 - 1) = K/(2j sin t e^{jt}): |L| = K/(2|sin t|) -> crossings at
    # t1 = asin(K/2), t2 = pi - t1; arg L = -(t + 90 deg) -> PM = 90 deg - t.
    # Real axis at t = 90 deg: L = -K/2 -> GM = 2/K. No real Cayley centre exists (poles at
    # z = +-1), so this exercises the grid-only path with both endpoints excluded.
    h, K = 0.02, 1.0
    L = ct.ss(ct.tf([K], [1.0, 0.0, -1.0], h))
    cr = crossovers(L)
    t1 = math.asin(K / 2)
    np.testing.assert_allclose(np.sort(cr.omega_gc), [t1 / h, (math.pi - t1) / h], rtol=1e-9)
    np.testing.assert_allclose(cr.omega_pc, [math.pi / 2 / h], rtol=1e-9)
    m = loop_margins(L)
    assert abs(m.phase_margin_deg) == pytest.approx(90 - math.degrees(t1), abs=1e-7)
    assert m.gain_margin == pytest.approx(2 / K, rel=1e-9)
    assert sorted(cr.axis_poles.tolist()) == pytest.approx([0.0, math.pi / h])


def test_axis_pole_excluded_and_reported():
    L = ct.ss((s + 2) / ((s**2 + 1) * (s + 3)))
    cr = crossovers(L)
    assert cr.axis_poles == pytest.approx([1.0])
    m = loop_margins(L)
    assert m.gain_margin > 1e-6  # was 2e-12 (D9): no "crossing" on the pole


def test_gain_bound_contains_every_oracle_crossover():
    rng = np.random.default_rng(11)
    for _ in range(60):
        n = int(rng.integers(1, 7))
        A = rng.normal(size=(n, n)) * rng.choice([0.1, 1.0, 10.0])
        B, C = rng.normal(size=(n, 1)), rng.normal(size=(1, n)) * 10 ** rng.uniform(-2, 4)
        D = np.array([[0.4 * rng.normal()]])
        bound = fr.gain_crossover_bound(fr.realisation((A, B, C, D, None)))
        gc = crossings(A, B, C, D, None)["gc"]
        assert np.all(gc <= bound)


# --------------------------------------------------------------------------------------
# H-infinity peaks (Ms, Mt, disk margin)
# --------------------------------------------------------------------------------------
def _modal_eval(A, B, C, D, pts):
    """Vectorised evaluation through the eigendecomposition (random A is diagonalisable)."""
    lam, V = np.linalg.eig(A)
    cb, vb = (C @ V)[0], np.linalg.solve(V, B)[:, 0]
    return (cb[None, :] * vb[None, :] / (pts[:, None] - lam[None, :])).sum(1) + D[0, 0]


def _certify_peak(A, B, C, D, dt, value, omega):
    pts = np.array([np.exp(1j * omega * dt)]) if dt else np.array([1j * omega])
    if math.isfinite(omega):
        got = abs(evaluate(A, B, C, D, pts)[0])
        assert got == pytest.approx(value, rel=1e-12)
    above = crossings(A, B / (value * (1 + 1e-8)), C, D / (value * (1 + 1e-8)), dt)["gc"]
    assert above.size == 0
    # The oracle cannot separate the two crossings of a level set just below a very sharp
    # peak (both fall inside its smallest bracket), so "above" alone is not a certificate
    # for lightly damped peaks. Add a targeted dense scan: around the reported frequency and
    # around every pole, with spacing 1e-3 of the pole's |Re| (its half-power bandwidth).
    lam = np.linalg.eigvals(A) if A.size else np.array([])
    if dt:
        lam = np.log(lam[lam != 0]) / dt
    centres = [omega] if math.isfinite(omega) else []
    scans = []
    for c in centres + list(np.abs(lam.imag)):
        width = max(min(abs(lv.real) for lv in lam) if lam.size else 1.0, 1e-12 * max(c, 1.0))
        scans.append(c + width * np.linspace(-50, 50, 100001))
    if scans:
        w = np.concatenate(scans)
        w = w[w > 0]
        if dt:
            w = w[w < math.pi / dt]
        pts = np.exp(1j * w * dt) if dt else 1j * w
        vals = np.abs(_modal_eval(A, B, C, D, pts))
        assert np.max(vals) <= value * (1 + 1e-9)


@pytest.mark.parametrize("name", ["high_gain_2e4", "zeta_1e-5", "zeta_1e-7", "notch_and_peak",
                                  "two_rhp", "integrator_1e5"])
def test_sensitivity_peaks_certified_by_oracle(name):
    L = _ADVERSARIAL[name]
    A, B, C, D = _abcd(L)
    S = ct.feedback(ct.ss([], [], [], [[1.0]]), L)
    if not np.all(np.linalg.eigvals(np.asarray(S.A)).real < 0):
        pytest.skip("closed loop unstable for this loop (margins are 0/inf by definition)")
    m = loop_margins(L)
    pk = fr.hinf_norm(fr.realisation(S))
    assert m.ms == pytest.approx(pk.value, rel=1e-9)  # different realisations of S
    _certify_peak(*_abcd(S), None, pk.value, pk.omega)
    # disk margin is 1/||S - 1/2||; check its certificate too
    Sh = ct.ss(np.asarray(S.A), np.asarray(S.B), np.asarray(S.C), np.asarray(S.D) - 0.5)
    pd = fr.hinf_norm(fr.realisation(Sh))
    assert m.disk.alpha == pytest.approx(1 / pd.value, rel=1e-12)
    _certify_peak(*_abcd(Sh), None, pd.value, pd.omega)
    del A, B, C, D


def test_high_gain_loop_disk_margin_value():
    # D2: L = 2e4/(s(s+1)). alpha <= 1/(Ms - 1/2) by the triangle inequality, and here the
    # peak of |S - 1/2| is at the same near-crossover frequency (~141 rad/s).
    m = loop_margins(_ADVERSARIAL["high_gain_2e4"])
    assert m.disk.alpha <= 1.0 / (m.ms - 0.5)
    assert m.disk.omega == pytest.approx(141.4, rel=5e-3)
    assert m.ms > 100  # PM 0.405 deg: |1 + L| ~ 2 sin(PM/2) ~ 7e-3 at crossover


def test_random_stable_peaks_certified():
    rng = np.random.default_rng(3)
    for k in range(60):
        n = int(rng.integers(1, 8))
        disc = k % 2 == 1
        A = rng.normal(size=(n, n)) * rng.choice([0.1, 1.0, 10.0])
        if disc:
            A = A / (max(abs(np.linalg.eigvals(A))) * rng.uniform(1.0001, 1.5))
        else:
            A = A - (max(np.linalg.eigvals(A).real) + rng.choice([1e-3, 0.1, 1.0])) * np.eye(n)
        B, C = rng.normal(size=(n, 1)), rng.normal(size=(1, n))
        D = np.array([[rng.normal() * rng.choice([0.0, 0.3])]])
        dt = 0.02 if disc else None
        pk = fr.hinf_norm(fr.realisation((A, B, C, D, dt)))
        assert pk.upper <= pk.value * (1 + 1e-6)  # the level-set test certified the bound
        _certify_peak(A, B, C, D, dt, pk.value, pk.omega)


def test_peak_gain_rejects_boundary_pole():
    with pytest.raises(ValueError, match="stability boundary"):
        fr.hinf_norm(fr.realisation(ct.ss(1 / (s**2 + 1))))


# --------------------------------------------------------------------------------------
# disk-margin gain/phase conversion (Seiler, Packard & Gahinet 2020)
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize("alpha", [0.1, 0.5, 1.0, 1.9])
def test_balanced_disk_conversion_closed_form(alpha):
    # skew 0: gain range [(2-a)/(2+a), (2+a)/(2-a)], phase 2 atan(a/2).
    gm_db, pm = disk_gain_phase(alpha, 0.0)
    assert gm_db == pytest.approx(20 * math.log10((2 + alpha) / (2 - alpha)), rel=1e-12)
    assert pm == pytest.approx(math.degrees(2 * math.atan(alpha / 2)), rel=1e-12)


def test_disk_conversion_against_brute_force_disk():
    # Sample the boundary of D(alpha, sigma) = {(1 + (1-s)d/2)/(1 - (1+s)d/2): |d| <= alpha}
    # and read off the largest phase on the unit circle and the real-axis intercepts.
    for alpha, sigma in [(0.4, 0.0), (0.8, 0.5), (0.6, -0.7), (1.2, 0.3)]:
        th = np.linspace(-math.pi, math.pi, 400001)
        d = alpha * np.exp(1j * th)
        f = (1 + (1 - sigma) * d / 2) / (1 - (1 + sigma) * d / 2)
        gmin, gmax = f.real.min(), f.real.max()
        gm_db, pm = disk_gain_phase(alpha, sigma)
        assert gm_db == pytest.approx(20 * math.log10(min(1 / gmin, gmax)), rel=1e-6)
        # largest |arg f| for points of the disk on the unit circle: the circle meets the
        # disk boundary where |f| = 1; take the boundary point with |f| closest to 1 per side
        near = np.abs(np.abs(f) - 1) < 1e-4
        assert np.max(np.abs(np.degrees(np.angle(f[near])))) == pytest.approx(pm, abs=0.05)


def test_disk_margin_unstable_closed_loop_is_zero():
    dm = disk_margin(ct.ss(12 / (s + 1) ** 3))  # third-order lag beyond its critical gain 8
    assert dm.alpha == 0.0


# --------------------------------------------------------------------------------------
# python-control 0.10.2 stability_margins: standalone reproducer (docs/modules/control.md)
# --------------------------------------------------------------------------------------
# Pitch-attitude-hold loop of the synthetic model, as a transfer function printed with 17
# significant digits (rounding further changes the poles of this ill-conditioned
# polynomial and hence the system).
_REPRO_NUM = [0.0540363832141546, -0.2108406153285607, 0.30842609262775333,
              -0.2004751020435842, 0.04885324238480149]
_REPRO_DEN = [1.0, -4.952542830756819, 9.81382041094739, -9.726200934355944,
              4.821112054616064, -0.9561887004506904]


def test_python_control_margin_reproducer():
    h = 0.02
    L = ct.tf(_REPRO_NUM, _REPRO_DEN, h)
    m = loop_margins(L)
    # AeroForge: one gain crossover, PM 71.9073 deg at 4.6021 rad/s; GM 38.012 at Nyquist
    # (same values as the oracle on the state-space loop in verify_control_margins.py).
    assert m.omega_gc == pytest.approx(4.602106606, rel=1e-8)
    assert m.phase_margin_deg == pytest.approx(71.907342, abs=1e-5)
    assert m.omega_pc == pytest.approx(math.pi / h, rel=1e-12)
    assert m.gain_margin == pytest.approx(38.012, rel=1e-4)
    if ct.__version__ != "0.10.2":
        pytest.skip("pins the python-control 0.10.2 behaviour only")
    # KNOWN-FAULTY upstream: "gain crossovers" with |L| far from 1 (Accelerate: 4, of them 3
    # spurious; the Windows runners: 5). They are rounding images of the
    # ten-fold root cluster near z = 1, so their number depends on the LAPACK build (#131);
    # only their existence is asserted. The deterministic case is
    # verify_control_margins.py::test_python_control_poly_accepts_roots_off_the_circle.
    _gm, _pm, _sm, _wpc, wgc, _wsm = ct.stability_margins(L, returnall=True)
    z = np.exp(1j * np.asarray(wgc) * h)
    mags = np.abs(np.polyval(_REPRO_NUM, z) / np.polyval(_REPRO_DEN, z))
    assert np.sum(np.abs(mags - 1) > 1e-2) >= 1
