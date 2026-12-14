"""Estimation benchmarks against independent implementations and published values.

References (tolerances fixed before the comparison was run; reasons in each test):

* filterpy 1.4.5 (``KalmanFilter``, ``ExtendedKalmanFilter``, ``UnscentedKalmanFilter``,
  ``MerweScaledSigmaPoints``, ``unscented_transform``), mpmath 1.4.1 at 50 digits (matrix
  exponential and Gauss-Legendre quadrature of the Van Loan integral), sympy 1.12 (exact PSD
  decisions) and allantools 2024.6 (Allan deviation), all run by
  ``validation/scripts/control_est_oracles.py`` (which never imports AeroForge) into
  ``validation/reference/control_est/``.
* SciPy ``Rotation`` (live; an independent rotation implementation).
* NIST/SEMATECH e-Handbook of Statistical Methods, section 1.3.6.7.4, "Critical values of the
  chi-square distribution" (public domain).
* R. G. Brown, P. Y. C. Hwang, *Introduction to Random Signals and Applied Kalman Filtering*,
  4th ed., Wiley 2012, pp. 126-127 (one worked example: the values as quoted in filterpy's
  ``van_loan_discretization`` documentation).
"""

from __future__ import annotations

import hashlib
import json
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from aeroforge.estimation import (
    CovarianceError,
    ExtendedKalmanFilter,
    KalmanFilter,
    MerweScaledSigmaPoints,
    UnscentedKalmanFilter,
    allan_deviation,
    bonferroni_check,
    check_noise_covariance,
    chi2_interval,
    congruence,
    first_order_bounded,
    nees,
    noise_cov_rtol,
    van_loan,
    van_loan_bounded,
)
from aeroforge.estimation.quaternion import (
    euler_from_quat,
    quat_exp,
    quat_from_euler,
    quat_log,
    quat_mul,
    quat_to_dcm,
    wrap_angle,
)
from aeroforge.estimation.ukf import unscented_transform

REF = Path(__file__).resolve().parents[1] / "validation" / "reference" / "control_est"
U = 2.0**-53


def _load(name: str) -> dict:
    return json.loads((REF / name).read_text())


def _rel(a, b) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    return float(np.linalg.norm(a - b) / np.linalg.norm(b))


# ---------------------------------------------------------------------------------------
# EK1: linear KF vs filterpy
# ---------------------------------------------------------------------------------------
def test_kf_matches_filterpy():
    """x and P after each of 50 updates, 3 random problems: 1e-10 rel. Both use the Joseph
    form; filterpy inverts S, AeroForge uses Cholesky (per-step difference O(cond(S) u),
    contracted by the filter)."""
    for c in _load("kf_filterpy.json")["cases"]:
        F, Q, H, R = (np.array(c[k]) for k in ("F", "Q", "H", "R"))
        kf = KalmanFilter(np.array(c["x0"]), np.array(c["P0"]))
        for z, xr, pr in zip(c["z"], c["x"], c["P"], strict=True):
            kf.predict(F, Q)
            kf.update(np.array(z), H, R)
            assert np.linalg.norm(kf.x - xr) / max(np.linalg.norm(xr), 1.0) <= 1e-10
            assert _rel(kf.P, pr) <= 1e-10


# ---------------------------------------------------------------------------------------
# EK2-EK4: EKF / UKF on the strong range-bearing problem of verify_estimation_nonlinear.py
# ---------------------------------------------------------------------------------------
DT, QPSD = 1.0, 0.05
F_RB = np.block([[np.eye(2), DT * np.eye(2)], [np.zeros((2, 2)), np.eye(2)]])
Q_RB = QPSD * np.block(
    [[DT**3 / 3 * np.eye(2), DT**2 / 2 * np.eye(2)], [DT**2 / 2 * np.eye(2), DT * np.eye(2)]]
)
R_RB = np.diag([1.0, 0.01**2])
X0_RB = np.array([200.0, 0.0, 0.0, 10.0])
P0_RB = np.diag([50.0**2, 50.0**2, 5.0**2, 5.0**2])


def h_rb(x):
    return np.array([np.hypot(x[0], x[1]), np.arctan2(x[1], x[0])])


def jac_rb(x):
    r2 = x[0] ** 2 + x[1] ** 2
    r = np.sqrt(r2)
    return np.array([[x[0] / r, x[1] / r, 0, 0], [-x[1] / r2, x[0] / r2, 0, 0]])


def resid(a, b):
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    d[1] = wrap_angle(d[1])
    return d


EKF_UKF = _load("ekf_ukf_filterpy.json")


def _ukf_tol(alpha: float) -> float:
    """filterpy's direct weighted sums carry W0 ~ -1/alpha^2: rounding O(u/alpha^2) relative;
    AeroForge's stable form does not. 1e4 u/alpha^2 allows for 30 steps of accumulation."""
    return max(1e-9, 1e4 * U / alpha**2)


def test_ekf_matches_filterpy():
    """x and P after each of 30 updates, 20 runs: 1e-9 rel (cond(S) up to ~1e4)."""
    for run in EKF_UKF["runs"]:
        f = ExtendedKalmanFilter(np.array(run["xh0"]), P0_RB)
        for k, z in enumerate(run["z"]):
            if k:
                f.predict(lambda s: F_RB @ s, Q_RB, jac=lambda s: F_RB)
            f.update(np.array(z), h_rb, R_RB, jac=jac_rb, residual=resid)
            assert _rel(f.x, run["ekf"]["x"][k]) <= 1e-9
            assert _rel(f.P, run["ekf"]["P"][k]) <= 1e-9


@pytest.mark.parametrize("alpha", [1e-3, 0.1, 1.0])
def test_ukf_matches_filterpy(alpha):
    """x and P after each of 30 updates, 20 runs; filterpy redraws sigma points before each
    update as AeroForge does. Tolerance max(1e-9, 1e4 u / alpha^2)."""
    tol = _ukf_tol(alpha)
    worst = 0.0
    for run in EKF_UKF["runs"]:
        f = UnscentedKalmanFilter(
            np.array(run["xh0"]), P0_RB, MerweScaledSigmaPoints(4, alpha=alpha)
        )
        ref = run[f"ukf_{alpha:g}"]
        for k, z in enumerate(run["z"]):
            if k:
                f.predict(lambda s: F_RB @ s, Q_RB)
            f.update(np.array(z), h_rb, R_RB, residual=resid)
            worst = max(worst, _rel(f.x, ref["x"][k]), _rel(f.P, ref["P"][k]))
    print(f"\nalpha {alpha}: worst rel difference {worst:.3g} (tol {tol:.3g})")
    assert worst <= tol


@pytest.mark.parametrize("alpha", [1e-3, 0.1, 1.0])
def test_unscented_transform_matches_filterpy(alpha):
    pts = MerweScaledSigmaPoints(4, alpha=alpha)
    sig = pts.sigma_points(X0_RB, P0_RB)
    ys = np.array([h_rb(s) for s in sig])
    wm, wc = pts.weights()
    mean, cov, _ = unscented_transform(ys, wm, wc, R_RB, wc_sum=pts.wc_sum)
    ref = EKF_UKF["ut"][f"{alpha:g}"]
    assert _rel(mean, ref["mean"]) <= _ukf_tol(alpha)
    assert _rel(cov, ref["cov"]) <= _ukf_tol(alpha)


def _run_rng(seed: int, j: int) -> np.random.Generator:
    """The documented per-run seeding rule (SeedSequence(seed, spawn_key=(j,)))."""
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(j,))))


@pytest.mark.slow
@pytest.mark.parametrize("alpha", [1e-3, 1.0])
def test_h2_ukf_inconsistency_is_reproduced_by_filterpy(alpha):
    """Re-judging H2 (tests/verify_estimation_nonlinear.py): per-run NEES at k = 1, 5, 30 of the
    package UKF equals filterpy's (tolerance as above), so the Bonferroni verdict is the same
    for an independent implementation: the first-update inconsistency is a property of the
    scaled unscented transform on this problem, not an implementation defect (the epoch
    averages are printed for the record)."""
    d = _load("h2_filterpy.json")
    epochs = d["epochs"]
    ref = np.array(d[f"{alpha:g}"])
    lq, lr, lp = np.linalg.cholesky(Q_RB), np.linalg.cholesky(R_RB), np.linalg.cholesky(P0_RB)
    ne = np.empty_like(ref)
    for j in range(ref.shape[0]):
        rng = _run_rng(4242, j)
        x = X0_RB.copy()
        xh = X0_RB + lp @ rng.standard_normal(4)
        f = UnscentedKalmanFilter(xh, P0_RB, MerweScaledSigmaPoints(4, alpha=alpha))
        row = []
        for k in range(1, 31):
            if k > 1:
                x = F_RB @ x + lq @ rng.standard_normal(4)
                f.predict(lambda s: F_RB @ s, Q_RB)
            z = h_rb(x) + lr @ rng.standard_normal(2)
            f.update(z, h_rb, R_RB, residual=resid)
            if k in epochs:
                row.append(nees(x - f.x, f.P))
        ne[j] = row
    assert np.max(np.abs(ne - ref) / ref) <= _ukf_tol(alpha)
    # same verdict at the same family-wise level as the H2 test (both data sets)
    full = np.zeros((ref.shape[0], 31))
    for col, k in enumerate(epochs):
        full[:, k] = ne[:, col]
    ok_af, avg_af, (lo, hi) = bonferroni_check(full, 4, epochs, family_confidence=0.95)
    full[:, epochs] = ref
    ok_fp, avg_fp, _ = bonferroni_check(full, 4, epochs, family_confidence=0.95)
    print(
        f"\nalpha {alpha}: ANEES AeroForge {np.round(avg_af, 3)}, filterpy {np.round(avg_fp, 3)}, "
        f"band [{lo:.3f}, {hi:.3f}]"
    )
    assert ok_af == ok_fp


# ---------------------------------------------------------------------------------------
# EV1: Van Loan discretisation
# ---------------------------------------------------------------------------------------
def test_van_loan_brown_hwang_worked_example():
    """F = [[0, 1], [-1, 0]], G = [[0], [2]], unit PSD, dt = 0.1 (Brown & Hwang 2012,
    pp. 126-127): Phi and Q printed to 8 decimals; tolerance 5e-9."""
    phi, qd = van_loan(
        np.array([[0.0, 1.0], [-1.0, 0.0]]), np.array([[1.0]]), 0.1, g=np.array([[0.0], [2.0]])
    )
    np.testing.assert_allclose(
        phi, [[0.99500417, 0.09983342], [-0.09983342, 0.99500417]], rtol=0, atol=5e-9
    )
    np.testing.assert_allclose(
        qd, [[0.00133067, 0.01993342], [0.01993342, 0.39866933]], rtol=0, atol=5e-9
    )


VL = _load("van_loan_mpmath.json")


def _fr_mat(rows):
    return [[Fraction(x) for x in r] for r in rows]


@pytest.mark.parametrize("i", range(len(VL["cases"])))
def test_van_loan_and_declared_bounds_against_mpmath(i):
    """(b) Phi, Q_d rel 1e-12 vs a 50-digit mpmath expm (cross-checked by Gauss-Legendre
    quadrature for n <= 4); (c) |Q_d - Q_d*| <= atol of van_loan_bounded, and
    |Q_d - G Qc G' dt| <= atol of first_order_bounded, entrywise and exactly."""
    c = VL["cases"][i]
    F, G, Qc, dt = np.array(c["F"]), np.array(c["G"]), np.array(c["Qc"]), c["dt"]
    phi_ref = np.array([[float(x) for x in r] for r in c["Phi"]])
    qd_ref = np.array([[float(x) for x in r] for r in c["Qd"]])
    phi, qd = van_loan(F, Qc, dt, g=G)
    assert _rel(phi, phi_ref) <= 1e-12
    assert _rel(qd, qd_ref) <= 1e-12
    exact_qd = _fr_mat(c["Qd"])
    b = van_loan_bounded(F, Qc, dt, g=G)
    n = F.shape[0]
    for r in range(n):
        for s in range(n):
            assert abs(Fraction(float(b.qd[r, s])) - exact_qd[r][s]) <= Fraction(
                float(b.atol[r, s])
            )
    exact_w = _fr_mat(c["Wdt"])
    fo = first_order_bounded(F, Qc, dt, g=G)
    for r in range(n):
        for s in range(n):
            assert abs(Fraction(float(fo.qd[r, s])) - exact_w[r][s]) <= Fraction(
                float(fo.atol[r, s])
            )
    if "quad_vs_expm" in c:
        assert float(c["quad_vs_expm"]) <= 1e-15  # the two oracle methods agree


# ---------------------------------------------------------------------------------------
# EV2: declared-error bounds and the exact certificate
# ---------------------------------------------------------------------------------------
def _exact_psd(S: list[list[Fraction]]) -> bool:
    """Exact PSD test: symmetric elimination on the largest remaining diagonal pivot."""
    S = [row[:] for row in S]
    idx = list(range(len(S)))
    while idx:
        p = max(idx, key=lambda i: S[i][i])
        d = S[p][p]
        if d < 0:
            return False
        idx.remove(p)
        if d == 0:
            if any(S[p][j] != 0 for j in idx):
                return False
            continue
        for i in idx:
            f = S[i][p] / d
            for j in idx:
                S[i][j] -= f * S[p][j]
    return True


PSD = _load("psd_sympy.json")


def test_exact_psd_helper_agrees_with_sympy():
    """The test's own exact PSD routine against sympy 1.12 on 150 integer matrices."""
    for v in PSD["validation"]:
        assert _exact_psd([[Fraction(x) for x in r] for r in v["S"]]) == v["psd"]


def test_congruence_bound_holds_exactly():
    """|fl(A B A') - A B A'| <= congruence bound, entrywise, in exact rational arithmetic, for
    300 seeded (A, B), n = 2-8, entries spanning 2^+-20, including cancelling products
    (exact reference: fractions.Fraction)."""
    rng = np.random.default_rng(707)
    worst = 0.0
    for t in range(300):
        k = int(rng.integers(2, 9))
        m = int(rng.integers(2, 9))
        A = rng.standard_normal((m, k)) * 2.0 ** rng.integers(-20, 21, (m, k))
        C = rng.standard_normal((k, k)) * 2.0 ** rng.integers(-20, 21, (k, k))
        B = C @ C.T
        if t % 2:  # cancellation: two nearly equal rows and a sign-mixed B
            A[1] = A[0] * (1 + 2.0**-30)
            B = B - np.diag(np.full(k, np.max(np.abs(B))))
        Y, bound = congruence(A, B)
        Af = [[Fraction(float(x)) for x in r] for r in A]
        Bf = [[Fraction(float(x)) for x in r] for r in B]
        AB = [[sum(Af[i][q] * Bf[q][j] for q in range(k)) for j in range(k)] for i in range(m)]
        for i in range(m):
            for j in range(m):
                ex = sum(AB[i][q] * Af[j][q] for q in range(k))
                err = abs(Fraction(float(Y[i, j])) - ex)
                bd = Fraction(float(bound[i, j]))
                assert err <= bd
                if bd:
                    worst = max(worst, float(err / bd))
    print(f"\nlargest error / bound: {worst:.3g}")


def _pair_feasible(M, i, j, a) -> bool:
    """Is there a PSD 2x2 matrix within a (entrywise) of M restricted to {i, j}? (exact)."""
    pii, pjj = M[i][i] + a, M[j][j] + a
    if pii < 0 or pjj < 0:
        return False
    lo, hi = max(M[i][j], M[j][i]) - a, min(M[i][j], M[j][i]) + a
    if lo > hi:
        return False
    mmin = Fraction(0) if lo <= 0 <= hi else min(abs(lo), abs(hi))
    return pii * pjj >= mmin * mmin


def _quadratic_certificate(M, Mf, af) -> bool:
    """Exact v'Mv + |v|' atol |v| < 0 for a v chosen here: coordinate vectors and the
    eigenvectors of every principal submatrix of sym(M) and of its correlation form, embedded
    in R^n (n <= 8, so at most 255 submatrices)."""
    n = M.shape[0]
    S = 0.5 * (M + M.T)
    vs = list(np.eye(n))
    for mask in range(1, 1 << n):
        idx = [i for i in range(n) if mask >> i & 1]
        sub = S[np.ix_(idx, idx)]
        d = np.sqrt(np.abs(np.diag(sub)))
        bases = [np.linalg.eigh(sub)[1]]
        if np.all(d > 0):
            bases.append(np.linalg.eigh(sub / np.outer(d, d))[1] / d[:, None])
        for V in bases:
            for col in V.T:
                v = np.zeros(n)
                v[idx] = col
                vs.append(v)
    for v in vs:
        vf = [Fraction(float(x)) for x in v]
        q = sum(vf[i] * Mf[i][j] * vf[j] for i in range(n) for j in range(n))
        if q + af * sum(abs(x) for x in vf) ** 2 < 0:
            return True
    return False


def _strict_rule_eig_ok(P: np.ndarray) -> bool:
    d = np.sqrt(np.diag(P))
    pos = d > 0
    if not pos.any():
        return True
    c = P[np.ix_(pos, pos)] / np.outer(d[pos], d[pos])
    return bool(np.linalg.eigvalsh(c).min() >= -noise_cov_rtol(P.shape[0]))


def test_declared_check_rejections_are_certified():
    """200 matrices near the PSD boundary with a declared atol: every rejection is backed by
    an independent exact certificate (asymmetric pair, an infeasible 2x2 principal block,
    an exact v'Mv + |v|'atol|v| < 0 for a v chosen here, or sym(M) + r I not PSD by sympy).
    Zero uncertified rejections."""
    uncertified = []
    n_rej = 0
    for idx, c in enumerate(PSD["cases"]):
        M = np.array(c["M"])
        n, a = c["n"], c["atol"]
        try:
            check_noise_covariance(M, n, "M", atol=a)
        except CovarianceError:
            n_rej += 1
            Mf = [[Fraction(float(x)) for x in r] for r in M]
            af = Fraction(float(a))
            asym = any(abs(Mf[i][j] - Mf[j][i]) > 2 * af for i in range(n) for j in range(n))
            pair = any(not _pair_feasible(Mf, i, j, af) for i in range(n) for j in range(i + 1, n))
            if not (asym or pair or not c["shifted_psd"] or _quadratic_certificate(M, Mf, af)):
                uncertified.append(idx)
    print(f"\nrejected {n_rej} of {len(PSD['cases'])}; uncertified {uncertified}")
    assert not uncertified


def test_declared_check_acceptances_follow_documented_decision():
    """Every acceptance: the returned matrix passes the strict rule (correlation-form
    eigenvalue >= -noise_cov_rtol(n)); decision "within_atol" iff the returned matrix is within
    atol of M, checked exactly; "not_excluded" otherwise, with max_change_ratio > 1."""
    counts = {"within_atol": 0, "not_excluded": 0, "exact_psd": 0}
    for c in PSD["cases"]:
        M = np.array(c["M"])
        n, a = c["n"], c["atol"]
        try:
            P, info = check_noise_covariance(M, n, "M", atol=a)
        except CovarianceError:
            continue
        Mf = [[Fraction(float(x)) for x in r] for r in M]
        Pf = [[Fraction(float(x)) for x in r] for r in P]
        af = Fraction(float(a))
        within = all(abs(Pf[i][j] - Mf[i][j]) <= af for i in range(n) for j in range(n))
        assert _strict_rule_eig_ok(P)
        assert np.array_equal(P, P.T)
        assert (info.decision == "within_atol") == within
        if not within:
            assert info.decision == "not_excluded" and info.max_change_ratio > 1.0
        counts[info.decision] += 1
        counts["exact_psd"] += _exact_psd(Pf)
    print(f"\naccepted: {counts}")


# ---------------------------------------------------------------------------------------
# EC1: chi-square intervals vs the NIST/SEMATECH e-Handbook table 1.3.6.7.4
# ---------------------------------------------------------------------------------------
NIST = {  # dof: (0.025 quantile, 0.975 quantile)
    4: (0.484, 11.143),
    10: (3.247, 20.483),
    20: (9.591, 34.170),
    100: (74.222, 129.561),
}


def test_chi2_interval_matches_nist_table():
    """Table values to 3 decimals: tolerance 0.0005 on the chi-square value."""
    for dof, (lo_t, hi_t) in NIST.items():
        lo, hi = chi2_interval(dof, 1, 0.95)
        assert abs(lo - lo_t) <= 0.0005 and abs(hi - hi_t) <= 0.0005
    for dof, (lo_t, hi_t) in {10: (2.558, 23.209), 100: (70.065, 135.807)}.items():
        lo, hi = chi2_interval(dof, 1, 0.98)  # 0.01 / 0.99 quantile columns
        assert abs(lo - lo_t) <= 0.0005 and abs(hi - hi_t) <= 0.0005
    lo, hi = chi2_interval(2, 50, 0.95)  # run average: chi2(100)/50
    assert abs(lo - 74.222 / 50) <= 0.0005 / 50 and abs(hi - 129.561 / 50) <= 0.0005 / 50


# ---------------------------------------------------------------------------------------
# ES1: Allan deviation vs allantools
# ---------------------------------------------------------------------------------------
def test_allan_deviation_matches_allantools():
    """Same (non-overlapping) estimator: 1e-10 rel at m = 1, 10, 100, 1000."""
    d = _load("allan_allantools.json")
    rng = np.random.default_rng(303)
    dt, n = d["dt"], 200_000
    white = 1e-3 / np.sqrt(dt) * rng.standard_normal(n)
    rw = np.cumsum(1e-5 * np.sqrt(dt) * rng.standard_normal(n)) + 1e-3 / np.sqrt(
        dt
    ) * rng.standard_normal(n)
    for name, y in (("white", white), ("rw_plus_white", rw)):
        ref = d[name]
        assert hashlib.sha256(np.ascontiguousarray(y).tobytes()).hexdigest() == ref["y_sha256"]
        tau, adev, _ = allan_deviation(y, dt, d["m"])
        np.testing.assert_allclose(tau, ref["taus"], rtol=1e-12)
        np.testing.assert_allclose(adev, ref["adev"], rtol=1e-10)


# ---------------------------------------------------------------------------------------
# EQ1: quaternion utilities vs SciPy Rotation
# ---------------------------------------------------------------------------------------
def _sf(q_xyzw):
    return np.array([q_xyzw[3], q_xyzw[0], q_xyzw[1], q_xyzw[2]])


def _same_rot(p, q, tol):
    return min(np.max(np.abs(p - q)), np.max(np.abs(p + q))) <= tol


def test_quaternions_match_scipy_rotation():
    """2000 random rotations: DCM 1e-14 abs; product, exp up to sign 1e-14; log 1e-12 for
    angles < pi - 1e-6; 3-2-1 Euler both ways 1e-12 for |pitch| <= 1.5 rad."""
    rots = Rotation.random(2000, random_state=11)
    qs = rots.as_quat()
    for k in range(2000):
        r, q = rots[k], _sf(qs[k])
        assert np.max(np.abs(quat_to_dcm(q) - r.as_matrix())) <= 1e-14
        r2 = rots[(k + 1) % 2000]
        assert _same_rot(quat_mul(q, _sf(r2.as_quat())), _sf((r * r2).as_quat()), 1e-14)
        rv = r.as_rotvec()
        assert _same_rot(quat_exp(rv), q, 1e-14)
        if np.linalg.norm(rv) < np.pi - 1e-6:
            assert np.max(np.abs(quat_log(q) - rv)) <= 1e-12
    rng = np.random.default_rng(12)
    for _ in range(2000):
        roll, yaw = rng.uniform(-np.pi, np.pi, 2)
        pitch = rng.uniform(-1.5, 1.5)
        r = Rotation.from_euler("ZYX", [yaw, pitch, roll])
        assert _same_rot(quat_from_euler(roll, pitch, yaw), _sf(r.as_quat()), 1e-12)
        e = euler_from_quat(_sf(r.as_quat()))
        y, p, rl = r.as_euler("ZYX")
        assert np.max(np.abs(wrap_angle(e - np.array([rl, p, y])))) <= 1e-12
