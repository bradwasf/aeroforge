"""Re-check of the margin fixes (D1-D3, D8, D9) against an exact-arithmetic oracle.

Reviewer: independent re-check agent (not the implementer), branch ``verify/control-fixes``.
Oracle: ``tests/control_recheck_oracle.py``. It works in exact rational arithmetic on the
binary64 realisation handed to the implementation: Faddeev-LeVerrier transfer function, then
Sturm-sequence root isolation of ``|N|^2 - |Dn|^2`` and ``Im(N conj Dn)`` on the boundary.
It shares no method with ``aeroforge.control.frequency``, which uses pencils, a Cayley state-space
map, a float grid and Brent's method. It also shares none with the first verifier's pencil oracle,
whose method the implementer adopted.

Expectations and tolerances (fixed before running)
--------------------------------------------------
* Crossing counts: **exact**. Tangencies (even-multiplicity roots) are not crossings, as the module
  documents.
* Crossing frequencies: relative ``1e-9``. This is about 1e7 ulp. The crossings tested here have
  ``|d(|L|)/dw| w`` of order 1, so float evaluation error moves them by about 1e-15.
* PM: absolute ``1e-6`` deg. GM: relative ``1e-9``. When two crossovers have equal ``|PM|`` to
  1e-9 deg, either sign is accepted, because the documented rule ("smallest |PM|") has no tie-break.
* Stability verdict (``isfinite(ms)``) must equal the Nyquist count ``Z = P + N_cw == 0`` from
  the exact crossings. That count is checked against ``eig(A - B C/(1 + D))``.
* Ms, Mt and disk alpha must agree with the exact peak to the claimed ``2e-10`` relative.
  The documented certificate ``value <= true <= upper`` must hold (slack 1e-12 for the final
  rounding of the oracle's value).
* Bound: every oracle gain crossing of a continuous loop with ``|D| != 1`` must lie at or below
  ``gain_crossover_bound``.

Derivation of the bound, done independently. For ``w > ||A||``,
``(jwI - A)^-1 = (jw)^-1 sum_k (A/jw)^k``, so ``||(jwI - A)^-1|| <= 1/(w - ||A||)`` and
``|L - D| <= ||B|| ||C|| / (w - ||A||)``. ``|L| = 1`` requires ``| |D| - 1 | <= |L - D|``, hence
``w <= ||A|| + ||B|| ||C|| / |1 - |D||``. This is valid on both sides of ``|D| = 1`` and is
not tight. As ``|D| -> 1`` the bound and the actual crossover both diverge, roughly like
``(1 - |D|)^(-1/2)`` for a biproper first-order loop (derived in
``test_biproper_crossover_location_analytic``). ``|L| - 1`` there has slope ``O(w^-3)``, so the
crossing becomes ill-conditioned in binary64. Expected behaviour: **one** crossover, located
within its conditioning, or a flagged warning. A cluster of spurious ones is not acceptable.
"""

from __future__ import annotations

import math
import warnings

import control as ct
import numpy as np
import pytest
from aeroforge.control import frequency as fr
from aeroforge.control import lti
from control_recheck_oracle import ExactLoop, classical, nyquist_unstable_count
from scipy.linalg import block_diag

s = ct.tf("s")
REL_W = 1e-9
ABS_PM = 1e-6
REL_GM = 1e-9
REL_PEAK = 2e-10


def _ss(L):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ct.ss(L)


def _dt(S) -> float | None:
    return None if S.dt in (0, None) else float(S.dt)


def _compare(S, check_stability: bool = True, check_peaks: bool = True) -> dict:
    """Assert the implementation matches the exact oracle on realisation ``S``."""
    dt = _dt(S)
    lp = ExactLoop.from_ss(S.A, S.B, S.C, S.D, dt)
    o = classical(lp)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        cr = lti.crossovers(S)
        m = lti.loop_margins(S)
    pc = np.sort(o["w_pc"])
    assert cr.omega_gc.size == o["w_gc"].size, (cr.omega_gc, o["w_gc"])
    np.testing.assert_allclose(cr.omega_gc, o["w_gc"], rtol=REL_W, atol=0)
    assert cr.omega_pc.size == pc.size, (cr.omega_pc, pc)
    np.testing.assert_allclose(cr.omega_pc, pc, rtol=REL_W, atol=0)
    if math.isfinite(o["pm"]):
        pms = o["pms"]
        ties = pms[np.abs(np.abs(pms) - abs(o["pm"])) <= 1e-9]
        assert any(abs(m.phase_margin_deg - p) <= ABS_PM for p in ties), (m.phase_margin_deg, pms)
    else:
        assert m.phase_margin_deg == math.inf
    if math.isfinite(o["gm"]):
        assert m.gain_margin == pytest.approx(o["gm"], rel=REL_GM)
    else:
        assert m.gain_margin == math.inf
    out = {"oracle": o, "margins": m, "loop": lp}
    boundary = lp.boundary_poles() or lp.L_zero() is None or (dt and lp.L_nyquist() is None)
    if check_stability and not boundary:
        Z = nyquist_unstable_count(lp, S.A)
        d = float(np.asarray(S.D).ravel()[0])
        ev = np.linalg.eigvals(S.A - S.B @ S.C / (1.0 + d)) if S.nstates else np.array([])
        ev_stable = bool(np.all(np.abs(ev) < 1)) if dt else bool(np.all(ev.real < 0))
        assert (Z == 0) == ev_stable, (Z, ev)          # oracle self-consistency
        assert math.isfinite(m.ms) == (Z == 0), (Z, m.ms)
        out["Z"] = Z
        if Z == 0 and check_peaks:
            assert m.ms == pytest.approx(lp.ms()[0], rel=REL_PEAK)
            assert m.mt == pytest.approx(lp.mt()[0], rel=REL_PEAK)
            assert m.disk.alpha == pytest.approx(1.0 / lp.s_minus_half()[0], rel=REL_PEAK)
    return out


def pade(tau: float, n: int):
    num, den = ct.pade(tau, n)
    return ct.tf(num, den)


# --------------------------------------------------------------------------------------
# adversarial loops that must match the exact oracle
# --------------------------------------------------------------------------------------
ADVERSARIAL = {
    "high_gain_1e8_unstable": 1e8 / ((s + 1) * (s + 2) * (s + 3)),
    "high_gain_2e4_integrator": 2e4 / (s * (s + 1)),           # D1
    "low_gain_1e-9": 1e-9 / (s * (s + 1)),
    "low_gain_integrator_1e-6": 1e-6 / s,                      # D3
    "nmp_one_zero": 2 * (1 - s) / ((s + 1) * (s + 3)),
    "nmp_two_zeros": 0.5 * (s - 2) * (s - 5) / ((s + 1) * (s + 3) * (s + 4)),
    "pade3_delay": 3 * pade(0.5, 3) / (s + 1),
    "pade8_delay": 3 * pade(0.5, 8) / (s + 1),
    "pade12_delay_integrator": 0.8 * pade(1.0, 12) / s,
    "unstable_open_loop": 10 * (s + 2) / ((s - 1) * (s + 5)),
    "two_unstable_poles": 50 * (s + 1) * (s + 2) / ((s - 1) * (s - 2) * (s + 10)),
    "conditionally_stable_triple_integrator": 30 * (s + 1) ** 2 / (s**3 * (0.1 * s + 1) ** 2),
    "conditionally_unstable": 3000 * (s + 1) ** 2 / ((s + 0.01) ** 3 * (0.1 * s + 1) ** 2),
    "zeta_1e-8_band": 3e-6 * 100 / (s**2 + 2e-8 * 10 * s + 100),        # D8
    "zeta_1e-8_notch_peak": (s**2 + 2e-8 * 5 * s + 25) / (s**2 + 2e-8 * 5.01 * s + 5.01**2) * 1.0001,
    "axis_double_integrator": 0.1 * (s + 0.5) / (s**2 * (s + 3)),        # D9
    "axis_resonance": 2 * (s + 2) / ((s**2 + 4) * (s + 3)),               # D9
    "axis_double_resonance": 3 * (s + 1) / ((s**2 + 4) ** 2 * (s + 2)),
    "discrete_integrator_low_gain": ct.tf([1e-9 * 0.01], [1, -1], 0.01),
    "discrete_pole_near_plus_one": ct.tf([2e-7], [1, -0.9999999], 0.01),
    "discrete_pole_at_minus_one": ct.tf([0.3], [1, 1], 0.02),             # D9
    "discrete_poles_at_plus_minus_one": ct.tf([0.3], [1, 0, -1], 0.02),   # D9, PM tie
    "discrete_resonance_near_nyquist": (ct.tf([0.02, 0], [1, 2 * 0.995 * math.cos(0.97 * math.pi),
                                                           0.995**2], 0.02)
                                        * ct.tf([0.02], [1, -1], 0.02)),
}


@pytest.mark.parametrize("name", list(ADVERSARIAL))
def test_adversarial_loop_matches_exact_oracle(name):
    _compare(_ss(ADVERSARIAL[name]))


def test_discrete_zeta_1e8_resonance_crossings():
    # Pole radius 1 - 1e-9 at 0.5 rad/sample (zeta ~ 2e-9): crossings and margins must match.
    # The H-infinity part of this loop is R5 (separate test). Peaks are not compared here.
    L = ct.tf([1e-6, 0], [1, -2 * (1 - 1e-9) * math.cos(0.5), (1 - 1e-9) ** 2], 0.01)
    _compare(_ss(L), check_peaks=False)


def test_improper_loop_is_rejected_clearly():
    with pytest.raises(ValueError, match="proper"):
        lti.loop_margins(ct.tf([1, 0, 1], [1, 1]))


def test_axis_poles_reported():
    S = _ss(2 * (s + 2) / ((s**2 + 4) * (s + 3)))
    np.testing.assert_allclose(lti.crossovers(S).axis_poles, [2.0], rtol=1e-12)
    S = _ss(ct.tf([0.3], [1, 0, -1], 0.02))
    np.testing.assert_allclose(lti.crossovers(S).axis_poles, [0.0, math.pi / 0.02], rtol=1e-12)


# --------------------------------------------------------------------------------------
# gain-crossover bound
# --------------------------------------------------------------------------------------
def test_biproper_crossover_location_analytic():
    # L = k (s + 2)/(s + 1): |L|^2 = k^2 (w^2 + 4)/(w^2 + 1) = 1  <=>  w^2 = (4k^2 - 1)/(1 - k^2).
    # For k = 1 - 1e-9: w = 38729.83... (diverges like (1 - k)^(-1/2)).
    k = 1 - 1e-9
    lp = ExactLoop.from_ss(*(lambda S: (S.A, S.B, S.C, S.D))(_ss(k * (s + 2) / (s + 1))))
    w = [lp.omega(r.mid) for r in lp.gain_crossings()]
    kk = float(k)
    assert w == pytest.approx([math.sqrt((4 * kk * kk - 1) / (1 - kk * kk))], rel=1e-6)


def test_gain_crossover_bound_holds_on_random_loops():
    rng = np.random.default_rng(3)
    checked = 0
    for _ in range(40):
        n = int(rng.integers(1, 6))
        A = rng.normal(size=(n, n)) * 10 ** rng.uniform(-1, 2)
        B, C = rng.normal(size=(n, 1)), rng.normal(size=(1, n)) * 10 ** rng.uniform(-1, 3)
        D = np.array([[rng.choice([0.0, rng.uniform(-3, 3)])]])
        if abs(abs(D[0, 0]) - 1) < 1e-3:
            continue
        lp = ExactLoop.from_ss(A, B, C, D)
        bound = fr.gain_crossover_bound(fr.realisation((A, B, C, D, None)))
        for r in lp.gain_crossings():
            assert float(r.mid) <= bound
            checked += 1
    assert checked > 10


# --------------------------------------------------------------------------------------
# 120 random loops (well-conditioned modal realisations, continuous and discrete)
# --------------------------------------------------------------------------------------
def modal_loop(rng):
    """Random SISO loop in real modal form; 15 % of modes unstable; D != 0 in 30 %."""
    dt = None if rng.random() < 0.5 else float(rng.choice([0.01, 0.02, 0.1]))
    n = int(rng.integers(1, 9))
    blocks: list[np.ndarray] = []
    while sum(b.shape[0] for b in blocks) < n:
        unstable = rng.random() < 0.15
        if n - sum(b.shape[0] for b in blocks) >= 2 and rng.random() < 0.5:
            wn = 10 ** rng.uniform(-1.5, 1.5)
            z = 10 ** rng.uniform(-4, -0.05) * (-1 if unstable else 1)
            sr, si = -z * wn, wn * math.sqrt(1 - z * z)
            if dt:
                rr, th = math.exp(sr * dt), si * dt
                a, b = rr * math.cos(th), rr * math.sin(th)
            else:
                a, b = sr, si
            blocks.append(np.array([[a, b], [-b, a]]))
        else:
            p = -10 ** rng.uniform(-1.5, 1.5) * (-1 if unstable else 1)
            blocks.append(np.array([[math.exp(p * dt) if dt else p]]))
    A = block_diag(*blocks)
    n = A.shape[0]
    B = rng.normal(size=(n, 1))
    C = rng.normal(size=(1, n)) * 10 ** rng.uniform(-1.5, 2.5) * (1 if not dt else 0.2)
    D = np.array([[0.0 if rng.random() < 0.7 else rng.normal() * 0.5]])
    return A, B, C, D, dt


# Loop 98 of seed 7 hits defect R1 (phase crossover dropped because Im L evaluates to exactly
# 0.0 at two adjacent grid points); it is pinned in test_r1_phase_crossover_on_exact_zero.
KNOWN_R1 = {98}


def test_120_random_loops_match_exact_oracle():
    rng = np.random.default_rng(7)
    failures = {}
    n_stable = 0
    for i in range(120):
        A, B, C, D, dt = modal_loop(rng)
        S = ct.ss(A, B, C, D, dt) if dt else ct.ss(A, B, C, D)
        try:
            out = _compare(S, check_peaks=False)
            n_stable += out.get("Z", 1) == 0
        except AssertionError as exc:
            failures[i] = str(exc)[:200]
    assert set(failures) <= KNOWN_R1, failures
    assert n_stable >= 15  # both verdicts exercised (measured: 26 stable)


def test_random_stable_peaks_match_exact_oracle():
    # Ms, Mt and disk alpha on 30 random stable loops: rel 2e-10 (the claimed certificate).
    rng = np.random.default_rng(11)
    done = 0
    while done < 30:
        A, B, C, D, dt = modal_loop(rng)
        C = C * 0.05
        lp = ExactLoop.from_ss(A, B, C, D, dt)
        if nyquist_unstable_count(lp, A) != 0:
            continue
        done += 1
        S = ct.ss(A, B, C, D, dt) if dt else ct.ss(A, B, C, D)
        m = lti.loop_margins(S)
        assert m.ms == pytest.approx(lp.ms()[0], rel=REL_PEAK)
        assert m.mt == pytest.approx(lp.mt()[0], rel=REL_PEAK)
        assert m.disk.alpha == pytest.approx(1.0 / lp.s_minus_half()[0], rel=REL_PEAK)


# --------------------------------------------------------------------------------------
# confirmed defects
# --------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="defect R1: frequency.py:440-446 brackets phase "
                   "crossings only on strict sign changes of Im L; a grid point where Im L "
                   "evaluates to exactly 0.0 (a pencil seed placed exactly on the crossing, or "
                   "underflow) is dropped, so the phase crossover is lost and GM reads inf "
                   "(gain crossings handle g == 0 at line 437; phase crossings do not)")
@pytest.mark.parametrize("case", ["axis_zero", "random_seed7_loop98"])
def test_r1_phase_crossover_on_exact_zero(case):
    if case == "axis_zero":
        # L = 5 (s^2 + 4)/(s + 1)^3: L(j sqrt 3) = 5/(2 e^{j pi/3})^3 = -5/8 -> GM = 1.6 exactly.
        S = _ss(5 * (s**2 + 4) / ((s + 1) ** 3))
        assert lti.loop_margins(S).gain_margin == pytest.approx(1.6, rel=1e-12)
    else:
        rng = np.random.default_rng(7)
        for _ in range(99):
            A, B, C, D, dt = modal_loop(rng)
        assert dt is None  # loop 98 is continuous
        _compare(ct.ss(A, B, C, D))


@pytest.mark.xfail(strict=True, reason="defect R2: the Nyquist endpoint is evaluated at "
                   "exp(1j*pi) = -1 + 1.2e-16j, not at z = -1 (frequency.py:104, 453-457); "
                   "near a pole at z = -1 + delta the imaginary part is amplified by 1/delta and "
                   "the 1e-12 realness test rejects the crossover (any delta < ~1e-4). "
                   "L = 0.5/(z + 0.999999): GM 2e-6 at Nyquist is reported as inf")
def test_r2_nyquist_crossover_near_minus_one():
    S = _ss(ct.tf([0.5], [1, 0.999999], 0.02))
    # analytic: L(-1) = 0.5/(-1 + 0.999999) = -5e5 (exact rational arithmetic in the oracle)
    m = lti.loop_margins(S)
    assert m.gain_margin == pytest.approx(2e-6, rel=1e-6)


@pytest.mark.xfail(strict=True, reason="defect R3: as |D| -> 1 the gain crossing is "
                   "ill-conditioned (|L| - 1 has slope O(w^-3)) and float noise in |L| creates "
                   "many sign changes; each is Brent-polished and reported as a distinct "
                   "crossover (13 for D = 1 - 1e-9, 10 for D = 1, 29 for D = 1 + 1e-13); no "
                   "clustering or ill-conditioning flag")
@pytest.mark.parametrize("case", ["D=1-1e-9", "D=-(1-1e-9)", "D=1+1e-13", "D=1 exactly"])
def test_r3_biproper_near_unit_feedthrough_single_crossover(case):
    L = {"D=1-1e-9": (1 - 1e-9) * (s + 2) / (s + 1),
         "D=-(1-1e-9)": -(1 - 1e-9) * (s + 2) / (s + 1),
         "D=1+1e-13": (1 + 1e-13) * (s + 1) / (s + 2),
         "D=1 exactly": ct.tf([1, 3.0, 0.0], [1, math.sqrt(9 + 2 - 1e-10), 1.0])}[case]
    S = _ss(L)
    lp = ExactLoop.from_ss(S.A, S.B, S.C, S.D)
    assert len(lp.gain_crossings()) == 1
    assert lti.crossovers(S).omega_gc.size == 1


@pytest.mark.xfail(strict=True, reason="defect R4: no detection of an ill-conditioned "
                   "realisation. A discrete TF with poles clustered within 4e-3 of z = 1 "
                   "(companion form via ct.ss) is evaluated with relative error up to ~1; the "
                   "module reports 202 spurious gain crossovers (the exact loop has none) and "
                   "misses 2 of 3 phase crossovers, with no warning (D-015: flag, don't hide)")
def test_r4_ill_conditioned_realisation_is_flagged():
    # Loop 17 of the reviewer's random companion-form generator (seed 20261210), printed
    # with repr (exact binary64 values).
    num = [4.822679925613544, -23.90746147672677, 47.403694476271, -46.993113232973364,
           23.291589316183053, -4.617389008367435]
    den = [1.0, -5.997451305154103, 14.987582225765774, -19.97581580907634,
           14.976467129624982, -5.988559209313424, 0.997776968153128]
    S = _ss(ct.tf(num, den, 0.01))
    lp = ExactLoop.from_ss(S.A, S.B, S.C, S.D, 0.01)
    o = classical(lp)
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        cr = lti.crossovers(S)
    agrees = cr.omega_gc.size == o["w_gc"].size and cr.omega_pc.size == len(o["w_pc"])
    assert agrees or any("condition" in str(w.message) for w in rec)


@pytest.mark.xfail(strict=True, reason="defect R5: hinf_norm's 'value' is documented as a "
                   "lower bound ('never exceeds the true peak') certified by 'upper'; on a "
                   "loop with closed-loop poles 1e-9 from the unit circle the float evaluation "
                   "error (~eps/1e-9) makes value exceed the exact peak by 2.0e-8 relative, so "
                   "the certificate interval [value, upper] excludes the true Ms")
def test_r5_peak_certificate_contains_true_value():
    L = _ss(ct.tf([1e-6, 0], [1, -2 * (1 - 1e-9) * math.cos(0.5), (1 - 1e-9) ** 2], 0.01))
    lp = ExactLoop.from_ss(L.A, L.B, L.C, L.D, 0.01)
    true = lp.ms()[0]
    pk = fr.hinf_norm(lti._sensitivity(fr.realisation(L)))
    assert pk.value <= true * (1 + 1e-12) and true <= pk.upper * (1 + 1e-12)
