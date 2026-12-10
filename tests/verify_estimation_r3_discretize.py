# ruff: noqa: RUF001, RUF002
"""Round-3 re-check of ba3866f: BoundedDiscretization and the cheap Fréchet bound (report §15,
item 2a/2b). Expectations were committed before these tests were run (report §15.1).

Oracle: exact rational arithmetic (``fractions.Fraction``) of the computed float blocks, and
the Fréchet derivative norm computed as the 2-norm of its Kronecker matrix
(``scipy.linalg.expm_frechet`` on the basis), cross-checked with ``scipy.linalg.expm_cond``.
"""

from __future__ import annotations

from fractions import Fraction as Fr

import numpy as np
import pytest
import scipy.linalg as sla
from aeroforge.estimation import (
    InsNoise,
    NavState,
    first_order_bounded,
    van_loan_bounded,
)
from aeroforge.estimation._linalg import congruence
from aeroforge.estimation.discretize import _frechet_norm_bound
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler

ETA = 2.0**-1074


def _md(f, w, dt):
    n = f.shape[0]
    m = np.zeros((2 * n, 2 * n))
    m[:n, :n] = -f
    m[:n, n:] = w
    m[n:, n:] = f.T
    return m * dt


def _l_norm_kron(a):
    """‖L(A, ·)‖ induced by the Frobenius norm = 2-norm of the Kronecker matrix of L."""
    n = a.shape[0]
    k = np.empty((n * n, n * n))
    for j in range(n * n):
        e = np.zeros(n * n)
        e[j] = 1.0
        k[:, j] = sla.expm_frechet(a, e.reshape(n, n), compute_expm=False).ravel()
    return float(np.linalg.norm(k, 2))


def _l_norm_cond(a):
    """The same norm from expm_cond's relative condition number: κ‖e^A‖_F/‖A‖_F."""
    return float(sla.expm_cond(a)) * float(np.linalg.norm(sla.expm(a))) / float(np.linalg.norm(a))


def _frechet_cases():
    rng = np.random.default_rng(11)
    for i in range(40):  # random Gaussian, ‖FΔt‖₂ in [1e-3, 20]
        n = int(rng.integers(1, 5))
        f = rng.standard_normal((n, n))
        g = rng.standard_normal((n, n))
        w = g @ g.T
        f *= 10 ** rng.uniform(-3, 1.3) / np.linalg.norm(f, 2)
        w *= 10 ** rng.uniform(-3, 3) / np.linalg.norm(w, 2)
        yield f"random-{i}", f, w, 1.0
    for s in (1.0, 10.0, 100.0, 300.0):  # nilpotent Jordan blocks
        for n in (2, 3, 4):
            f = np.diag(np.full(n - 1, s), 1)
            yield f"nilpotent-s{s}-n{n}", f, 0.1 * np.eye(n), 1.0
            yield f"nilpotent-s{s}-n{n}-W0", f, np.zeros((n, n)), 1.0
    for c in (1e-3, 0.5, 3.0, 10.0, 30.0):  # F = ±cI: the bound is attained (W = 0)
        for n in (1, 2, 4):
            yield f"cI-{c}-{n}", c * np.eye(n), np.zeros((n, n)), 1.0
            yield f"-cI-{c}-{n}", -c * np.eye(n), np.zeros((n, n)), 1.0
    for i in range(20):  # highly non-normal triangular
        n = int(rng.integers(2, 5))
        f = np.diag(rng.uniform(-2, 2, n)) + np.triu(
            rng.standard_normal((n, n)) * 10 ** rng.uniform(1, 3), 1
        )
        yield (
            f"nonnormal-{i}",
            f,
            np.diag(rng.uniform(0, 1, n)) * 10 ** rng.uniform(-2, 3),
            10 ** rng.uniform(-2, 0),
        )
    for i in range(10):  # skew-symmetric (normal, unit-modulus spectrum of e^A blocks)
        n = int(rng.integers(2, 5))
        a = rng.standard_normal((n, n)) * rng.uniform(0.1, 20)
        yield f"skew-{i}", a - a.T, np.eye(n) * rng.uniform(0, 10), 1.0
    for om in (1e-3, 1.0, 10.0, 100.0, 1e3):  # large ω
        f = np.array([[0.3, 1.0], [0.0, -0.2]])
        yield f"omega-{om}", f, om * np.array([[1.0, 0.5], [0.5, 1.0]]) / 1.5, 1.0


@pytest.mark.parametrize(("name", "f", "w", "dt"), list(_frechet_cases()))
def test_cheap_frechet_bound_is_an_upper_bound(name, f, w, dt):
    """2b: ‖L‖ ≤ e^φ(1 + ω + ω²/6) (derivation: report §15.2). A counterexample beyond the
    rounding of the two computations (relative 1e-10, fixed before the run) is a defect."""
    a = _md(f, w, dt)
    bound = _frechet_norm_bound(f * dt, w * dt)
    l_kron, l_cond = _l_norm_kron(a), _l_norm_cond(a)
    assert l_kron == pytest.approx(l_cond, rel=1e-6)
    assert bound >= l_kron * (1.0 - 1e-10), (name, bound, l_kron)


def test_cheap_frechet_bound_refuses_phi_above_700():
    with pytest.raises(ValueError, match="too large"):
        _frechet_norm_bound(np.array([[0.0, 1e3], [0.0, 0.0]]), np.zeros((2, 2)))


@pytest.mark.parametrize("dt", [0.01, 1.0])
def test_cheap_frechet_bound_on_eskf_jacobians(dt):
    """2b on the 30 × 30 Van Loan matrix the ESKF actually exponentiates (expm_cond oracle)."""
    s = NavState(np.zeros(3), np.array([60.0, 2.0, -1.0]), quat_from_euler(0.3, -0.2, 2.0))
    noise = InsNoise(1e-3, 1e-4, 1e-6, 1e-5, 100.0, 300.0)
    f, g, qc = error_dynamics(s, np.array([0.3, -0.2, 0.5]), np.array([1.0, 2.0, -9.0]), noise)
    w, _ = congruence(g, qc)
    a = _md(f, w, dt)
    assert _frechet_norm_bound(f * dt, w * dt) >= _l_norm_cond(a) * (1.0 - 1e-10)


def test_labels_separate_estimate_from_bound():
    """2a: Van Loan carries a labelled estimate; first order is rigorous (for rounding)."""
    f = np.array([[0.0, 1.0], [-2.0, -0.3]])
    vl = van_loan_bounded(f, np.eye(2) * 0.1, 0.1)
    fo = first_order_bounded(f, np.eye(2) * 0.1, 0.1)
    assert not vl.is_rigorous and "estimate" in vl.estimate and "not a bound" in vl.estimate
    assert np.all(vl.atol_estimated > 0)
    np.testing.assert_array_equal(vl.atol, vl.atol_rigorous + vl.atol_estimated)
    assert fo.is_rigorous and fo.estimate == "" and not np.any(fo.atol_estimated)
    assert "truncation" in fo.excludes
    exact = van_loan_bounded(f, np.eye(2) * 0.1, 0.1, expm_conditioning="exact")
    assert "expm_cond" in exact.estimate and "upper bound" in vl.estimate
    np.testing.assert_array_equal(exact.atol_rigorous, vl.atol_rigorous)
    assert np.all(vl.atol_estimated >= exact.atol_estimated * (1 - 1e-12))  # bound ≥ exact κ


def _exact_sym_product(phi, e12):
    n = phi.shape[0]
    p = [[sum(Fr(phi[i, k]) * Fr(e12[k, j]) for k in range(n)) for j in range(n)] for i in range(n)]
    return [[(p[i][j] + p[j][i]) / 2 for j in range(n)] for i in range(n)]


def _van_loan_violations(n_cases=300, seed=7):
    """Exact check of Q_d = sym(Φ̂·Ê₁₂) against atol_rigorous on normal-range inputs."""
    rng = np.random.default_rng(seed)
    out = []
    for t in range(n_cases):
        n = int(rng.integers(2, 5))
        f = rng.standard_normal((n, n)) * 10 ** rng.uniform(-2, 1)
        if t % 2:
            f = np.triu(f) + np.triu(rng.standard_normal((n, n)) * 10 ** rng.uniform(0, 3), 1)
        g = rng.standard_normal((n, int(rng.integers(1, n + 1)))) * 10 ** rng.uniform(-3, 3, (n, 1))
        dt = 10 ** rng.uniform(-2, 0.5)
        try:
            r = van_loan_bounded(f, np.eye(g.shape[1]), dt, g)
        except ValueError:
            continue
        w, _ = congruence(g, np.eye(g.shape[1]))
        e = sla.expm(_md(f, w, dt))
        phi, e12 = e[n:, n:].T, e[:n, n:]
        assert np.array_equal(phi, r.phi)  # the same blocks as the function used
        ex = _exact_sym_product(phi, e12)
        for i in range(n):
            for j in range(n):
                err = abs(Fr(r.qd[i, j]) - ex[i][j])
                if err > Fr(r.atol_rigorous[i, j]):
                    rig = float(err / Fr(r.atol_rigorous[i, j]))
                    out.append((t, i, j, rig, float(err / Fr(r.atol[i, j]))))
    return out


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R3-D1: van_loan_bounded's atol_rigorous bounds the unsymmetrised product "
    "fl(Φ·E₁₂); after Q_d = sym(·) the (i, j) error carries ½γ_n(|Φ||E₁₂|)ⱼᵢ, which the "
    "unsymmetrised term does not cover when (|Φ||E₁₂|)ⱼᵢ > 3(|Φ||E₁₂|)ᵢⱼ — measured: 7 entries in "
    "5 of 300 normal-range cases, up to 77× (report §15.3)",
)
def test_van_loan_atol_rigorous_bounds_the_symmetrised_qd():
    assert _van_loan_violations() == []


def test_van_loan_total_atol_still_covers_those_cases():
    """R3-D1 is a labelling defect: the violated entries stay inside the total declared atol
    (the expm estimate dominates), so the ESKF's acceptance decisions are not affected."""
    viol = _van_loan_violations()
    assert len(viol) >= 1  # the defect is exercised (7 entries in 5 cases with this seed)
    assert max(v[3] for v in viol) > 1.0
    assert max(v[4] for v in viol) < 1e-12


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R3-D2: first_order_bounded (is_rigorous=True) and van_loan_bounded's atol_rigorous "
    "omit an underflow term (congruence_bound has 2η(…)): with subnormal products the "
    "'rigorous' atol is violated, e.g. first_order_bounded([[0]], [[3η]], 0.5) returns "
    "Q_d = 2η against exact 1.5η with atol = 0",
)
def test_rigorous_terms_cover_gradual_underflow():
    bad = []
    r = first_order_bounded([[0.0]], [[3 * ETA]], 0.5)
    if abs(Fr(r.qd[0, 0]) - Fr(3 * ETA) * Fr(0.5)) > Fr(r.atol[0, 0]):
        bad.append("first_order atol")
    for k in (1000, 12345):
        r = van_loan_bounded([[0.1]], [[k * ETA]], 1.0)
        e = sla.expm(_md(np.array([[0.1]]), np.array([[k * ETA]]), 1.0))
        if abs(Fr(r.qd[0, 0]) - Fr(e[1, 1]) * Fr(e[0, 1])) > Fr(r.atol_rigorous[0, 0]):
            bad.append(f"van_loan atol_rigorous k={k}")
    assert bad == []
