# ruff: noqa: RUF002, RUF003
"""Round-4 re-check of 4087c60: the rigorous parts of ``van_loan_bounded`` and
``first_order_bounded`` (R3-D1, R3-D2; report §17, items 1–2).

Expectations were committed before these tests were run (report §17.1).

Oracle: exact integer arithmetic. Every binary64 number is an integer multiple of
``η = 2⁻¹⁰⁷⁴``, so ``x = X·η`` with ``X`` a Python int; a product is ``XY·η²`` and a sum of
products is exact in Python ints. ``sym(Φ̂ Ê₁₂)ᵢⱼ`` is therefore exactly
``(Σₖ Φ̂ᵢₖÊₖⱼ + Σₖ Φ̂ⱼₖÊₖᵢ)·η²/2``. The claim under test is about the computed blocks
(``atol_rigorous`` bounds ``|Q̂_d − sym(Φ̂Ê₁₂)|``), so this is the exact reference.
"""

from __future__ import annotations

import numpy as np
import pytest
import scipy.linalg as sla
from aeroforge.estimation import first_order_bounded, van_loan_bounded
from aeroforge.estimation._linalg import congruence
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

ETA = 2.0**-1074
_SHIFT = 1074


def _ints(a: np.ndarray) -> np.ndarray:
    """``a / η`` as exact Python ints (object array)."""
    out = np.empty(a.shape, dtype=object)
    for idx, x in np.ndenumerate(a):
        p, q = float(x).as_integer_ratio()
        out[idx] = p * ((1 << _SHIFT) // q)
    return out


def _md(f, w, dt):
    n = f.shape[0]
    m = np.zeros((2 * n, 2 * n))
    m[:n, :n] = -f
    m[:n, n:] = w
    m[n:, n:] = f.T
    return m * dt


def van_loan_violations(f, qc, dt, g=None):
    """Entries where ``|Q̂_d − sym(Φ̂Ê₁₂)| > atol_rigorous`` exactly, and ``lopsided`` (some
    ``Bⱼᵢ > 3Bᵢⱼ``). Recomputes ``expm`` exactly as ``van_loan_bounded`` does (deterministic)."""
    r = van_loan_bounded(f, qc, dt, g)
    n = r.qd.shape[0]
    if g is None:
        q = np.asarray(qc, dtype=float)
        w = 0.5 * (q + q.T)
    else:
        w, _ = congruence(np.asarray(g, float), np.asarray(qc, float))
    e = sla.expm(_md(np.asarray(f, float), w, dt))
    phi, e12 = e[n:, n:].T, e[:n, n:]
    assert np.array_equal(phi, r.phi)  # the recomputation is the same computation
    pi, ei = _ints(phi), _ints(e12)
    prod = pi.dot(ei)  # exact: Σ Φ̂ᵢₖ Ê₁₂ₖⱼ in units of η²
    s2 = prod + prod.T  # 2·sym in units of η²
    qi, ai = _ints(r.qd), _ints(r.atol_rigorous)
    bad = []
    for i in range(n):
        for j in range(n):
            # |Q̂ − s2/2| ≤ atol  ⇔  |2·Q̂·η − s2·η²| ≤ 2·atol·η, everything times 2^2148
            lhs = abs((qi[i, j] << (_SHIFT + 1)) - s2[i, j])
            rhs = ai[i, j] << (_SHIFT + 1)
            if lhs > rhs:
                bad.append((i, j, lhs / rhs if rhs else float("inf")))
    b = np.abs(phi) @ np.abs(e12)
    lopsided = bool(np.any(b.T > 3.0 * b))
    return bad, lopsided


def first_order_violations(qc, dt, g=None):
    """Entries where ``|Q̂_d − W*Δt| > atol`` exactly, ``W* = sym(Qc)`` (no ``G``) or
    ``G Qc Gᵀ`` (``G`` given, ``Qc`` symmetric)."""
    r_n = np.shape(qc)[0] if g is None else np.shape(g)[0]
    r = first_order_bounded(np.zeros((r_n, r_n)), qc, dt, g)
    qc = np.asarray(qc, float)
    qci = _ints(qc)
    dti = _ints(np.array(dt))[()]
    if g is None:
        w2 = qci + qci.T  # 2·W* in units of η
        exact2 = w2 * dti  # 2·W*Δt in units of η²
    else:
        gi = _ints(np.asarray(g, float))
        w = gi.dot(qci).dot(gi.T)  # W* in units of η³
        exact2 = None
        qi, ai = _ints(r.qd), _ints(r.atol)
        bad = []
        for i in range(r_n):
            for j in range(r_n):
                # |Q̂ − W*Δt| in units of η⁴
                lhs = abs((qi[i, j] << (3 * _SHIFT)) - w[i, j] * dti)
                rhs = ai[i, j] << (3 * _SHIFT)
                if lhs > rhs:
                    bad.append((i, j))
        return bad
    qi, ai = _ints(r.qd), _ints(r.atol)
    bad = []
    for i in range(r_n):
        for j in range(r_n):
            lhs = abs((qi[i, j] << (_SHIFT + 1)) - exact2[i, j])
            rhs = ai[i, j] << (_SHIFT + 1)
            if lhs > rhs:
                bad.append((i, j))
    return bad


# --- generators (report §17.1, item 1b) --------------------------------------------------------


def _ill_conditioned(rng, n):
    v = np.eye(n) + np.triu(rng.standard_normal((n, n)) * 10 ** rng.uniform(1, 4), 1)
    lam = -(10.0 ** rng.uniform(-3, 3, n))
    f = (v * lam) @ np.linalg.inv(v)
    # Δt capped so that ‖FΔt‖_F ≤ 500 (the cheap estimate refuses ‖FΔt‖ > 700; the first
    # version did not cap it and lost a fifth of the family to that refusal)
    dt = min(float(10 ** rng.uniform(-3, -0.5)), 500.0 / max(float(np.linalg.norm(f)), 1e-300))
    return f, dt


def _stiff(rng, n):
    q, _ = np.linalg.qr(rng.standard_normal((n, n)))
    lam = -(10.0 ** rng.uniform(-2, 2.7, n))  # ‖FΔt‖ up to ≈ 500
    return (q * lam) @ q.T, 1.0


def _nilpotent(rng, n):
    f = (
        np.diag(rng.standard_normal(n - 1) * 10 ** rng.uniform(0, 2.5), 1)
        if n > 1
        else np.zeros((1, 1))
    )
    return f, float(10 ** rng.uniform(-2, 0))


def _lopsided(rng, n):
    f = np.triu(rng.standard_normal((n, n)) * 10 ** rng.uniform(-2, 1))
    f = f + np.triu(rng.standard_normal((n, n)) * 10 ** rng.uniform(0, 3), 1)
    return f, float(10 ** rng.uniform(-2, 0.3))


def _dyn_range(rng, n):
    """``D F D⁻¹`` with ``F`` upper triangular and ``D = diag(2^kᵢ)``, ``k`` ascending in
    [−400, 400]: entries span up to 2^±800 (down to subnormal) while ``‖FΔt‖`` stays O(1).
    (First version scaled a full ``F``; its entries overflowed and one ``expm`` took 160 s.)"""
    f = np.triu(rng.standard_normal((n, n)))
    d = 2.0 ** np.sort(rng.integers(-400, 401, n)).astype(float)
    return (f * d[:, None]) / d[None, :], 0.1


FAMILIES = {
    "ill": _ill_conditioned,
    "stiff": _stiff,
    "nilpotent": _nilpotent,
    "lopsided": _lopsided,
    "dyn_range": _dyn_range,
}


def _noise(rng, n, kind):
    m = int(rng.integers(1, n + 1))
    if kind == "g":
        g = rng.standard_normal((n, m)) * 2.0 ** rng.integers(-300, 300, (n, 1)).astype(float)
        return np.eye(m), g
    if kind == "subnormal":
        return np.diag(
            rng.integers(0, 64, n).astype(float) * ETA * 2.0 ** rng.integers(0, 40)
        ), None
    if kind == "near_underflow":
        a = rng.standard_normal((n, n)) * 2.0**-1020
        return a @ a.T * 2.0**1020, None  # entries ≈ 2⁻¹⁰²⁰, some subnormal after Δt
    if kind == "asym":
        a = rng.standard_normal((n, n))
        q = a @ a.T
        q = q + np.triu(rng.standard_normal((n, n)) * 1e-9, 1)
        return q * 10 ** rng.uniform(-6, 6), None
    a = rng.standard_normal((n, n))
    return a @ a.T * 10 ** rng.uniform(-8, 8), None


def van_loan_cases(n_cases, seed):
    rng = np.random.default_rng(seed)
    kinds = ("g", "subnormal", "near_underflow", "asym", "plain")
    for t in range(n_cases):
        fam = list(FAMILIES)[t % len(FAMILIES)]
        n = int(rng.integers(1, 16)) if t % 7 == 0 else int(rng.integers(1, 7))
        f, dt = FAMILIES[fam](rng, n)
        qc, g = _noise(rng, n, kinds[(t // len(FAMILIES)) % len(kinds)])
        yield fam, f, qc, dt, g


def _run_van_loan(n_cases, seed):
    stats = {"cases": 0, "skipped": 0, "lopsided": 0, "violations": [], "subnormal_qd": 0}
    for fam, f, qc, dt, g in van_loan_cases(n_cases, seed):
        try:
            with np.errstate(all="ignore"):
                bad, lop = van_loan_violations(f, qc, dt, g)
                qd = van_loan_bounded(f, qc, dt, g).qd
        except ValueError:  # φ > 700, overflow of the estimate, or a non-finite product
            stats["skipped"] += 1
            continue
        stats["cases"] += 1
        stats["lopsided"] += lop
        stats["subnormal_qd"] += bool(np.any((qd != 0) & (np.abs(qd) < 2.0**-1022)))
        if bad:
            stats["violations"].append((fam, bad[:3]))
    return stats


def test_van_loan_atol_rigorous_holds_on_adversarial_families():
    """1b: ill-conditioned, stiff, nilpotent, lopsided, 2^±400 dynamic range; G with rows
    scaled 2^±300, subnormal, near-underflow and asymmetric Qc; n = 1 … 15. Pass: 0 exact
    violations; the lopsided and subnormal regimes are exercised."""
    st = _run_van_loan(1500, 2026_4)
    assert st["violations"] == []
    assert st["cases"] >= 1200
    assert st["lopsided"] >= 100
    assert st["subnormal_qd"] >= 50


def _eskf_jacobian_cases(n_states, seed):
    rng = np.random.default_rng(seed)
    from aeroforge.estimation import InsNoise, NavState

    for _ in range(n_states):
        s = NavState(
            rng.standard_normal(3) * 100,
            rng.standard_normal(3) * 30,
            quat_from_euler(*rng.uniform(-1, 1, 3)),
            rng.standard_normal(3) * 1e-4,
            rng.standard_normal(3) * 1e-2,
        )
        noise = InsNoise(
            10 ** rng.uniform(-5, -2),
            10 ** rng.uniform(-6, -3),
            float(rng.choice([0.0, 10 ** rng.uniform(-9, -5)])),
            float(rng.choice([0.0, 10 ** rng.uniform(-7, -3)])),
            float(rng.choice([np.inf, 10 ** rng.uniform(1, 4)])),
            float(rng.choice([np.inf, 10 ** rng.uniform(1, 4)])),
        )
        f, g, qc = error_dynamics(
            s, rng.standard_normal(3) * 0.2, rng.standard_normal(3) * 3, noise
        )
        yield f, qc, float(rng.choice([0.005, 0.01, 0.1, 1.0])), g


def test_van_loan_atol_rigorous_holds_on_eskf_jacobians():
    """1b, the use that matters: 15-state ESKF error dynamics with zero and non-zero bias
    densities, Δt up to 1 s (where the bias block is exactly zero in exact arithmetic)."""
    viol = []
    for f, qc, dt, g in _eskf_jacobian_cases(60, 2026_41):
        bad, _ = van_loan_violations(f, qc, dt, g)
        viol += bad
    assert viol == []


@pytest.mark.parametrize("dt", [1 / 3, 0.3, 0.01, 2.0**-7, 3.0, 1e5, 0.5])
def test_first_order_rigorous_bound_with_subnormal_and_asymmetric_qc(dt):
    """2b: subnormal, boundary (≈ 2⁻¹⁰²²) and asymmetric Qc, with and without G."""
    rng = np.random.default_rng(int(dt * 1e6) % 2**32)
    bad = []
    for t in range(120):
        n = int(rng.integers(1, 5))
        kind = t % 4
        if kind == 0:  # subnormal, symmetric
            a = rng.integers(0, 2000, (n, n)).astype(float) * ETA
            qc = a + a.T
        elif kind == 1:  # boundary of the normal range, asymmetric
            qc = rng.standard_normal((n, n)) * 2.0**-1020
        elif kind == 2:  # normal range, asymmetric by a few ulps
            a = rng.standard_normal((n, n))
            qc = a @ a.T
            qc[0, -1] = np.nextafter(qc[0, -1], np.inf)
        else:  # tiny normal entries times Δt → subnormal
            qc = np.abs(rng.standard_normal((n, n))) * 2.0 ** -int(rng.integers(1000, 1030))
        with np.errstate(all="ignore"):
            bad += first_order_violations(qc, dt)
            if kind in (1, 3):
                g = rng.standard_normal((n, n)) * 2.0 ** -int(rng.integers(0, 30))
                qs = 0.5 * (qc + qc.T)
                bad += first_order_violations(qs, dt, g)
    assert bad == []


def test_first_order_verifier_example_and_boundary():
    """2b: the round-3 example and a sum that lands exactly on 2⁻¹⁰²²."""
    assert first_order_violations(np.array([[3 * ETA]]), 0.5) == []
    assert (
        first_order_violations(np.array([[2.0**-1022, 2.0**-1022], [0.0, 2.0**-1022]]), 1 / 3) == []
    )
    assert first_order_violations(np.array([[ETA, ETA], [0.0, ETA]]), 0.75) == []


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-D3: first_order_bounded (and first_order) do not validate Δt; with Δt < 0 and an "
    "asymmetric Qc or a G the returned 'rigorous' atol is negative, and with Δt = NaN it is "
    "NaN, while is_rigorous is True (van_loan_bounded raises ValueError for both)",
)
def test_first_order_bounded_rejects_invalid_dt():
    for dt in (-1.0, float("nan"), float("inf")):
        try:
            r = first_order_bounded(
                [[0.0, 0.0], [0.0, 0.0]], [[1.0, 0.3], [0.3, 1.0]], dt, g=[[1.0, 0.1], [0.7, 1 / 3]]
            )
        except ValueError:
            continue
        assert np.all(np.isfinite(r.atol)) and np.all(r.atol >= 0.0), (dt, r.atol)
