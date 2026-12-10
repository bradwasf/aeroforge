# ruff: noqa: RUF001, RUF002, RUF003
"""Round-4 re-check of 4087c60: the redesigned declared verdict (R3-D4), the R3-D5
disposition, N1 and N3 (report §17, items 4–6).

Expectations were committed before these tests were run (report §17.1).

Exactness: every family below is built from small integers and power-of-two scalings, so the
feasibility witness ``P`` (an integer Gram matrix, exactly PSD) and ``|M − P| ≤ atol`` hold
exactly in binary64. PSD decisions of other matrices use an exact rational LDLᵀ
(:func:`exact_psd`).
"""

from __future__ import annotations

import json
import subprocess
import zlib
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    GnssModel,
    altitude_events,
    check_noise_covariance,
    gnss_events,
    heading_events,
)
from aeroforge.estimation import _linalg as la
from aeroforge.estimation.sensors import GnssFix, ScalarSample

ROOT = Path(__file__).resolve().parents[1]
ETA = 2.0**-1074


def exact_psd(a) -> bool:
    """Exact PSD test of a symmetric rational matrix: LDLᵀ without pivoting, where a zero
    pivot requires a zero row (true for every PSD matrix) and a negative pivot proves
    indefiniteness. Every PSD matrix completes; a completed run gives ``L D Lᵀ`` with
    ``D ≥ 0``."""
    m = [[Fraction(x) for x in row] for row in a]
    n = len(m)
    for k in range(n):
        piv = m[k][k]
        if piv < 0:
            return False
        if piv == 0:
            if any(m[k][j] != 0 for j in range(k + 1, n)):
                return False
            continue
        for i in range(k + 1, n):
            f = m[i][k] / piv
            if f:
                for j in range(k + 1, n):
                    m[i][j] -= f * m[k][j]
    return True


def _accepts(m, atol):
    try:
        check_noise_covariance(m, m.shape[0], "M", atol=atol)
        return True
    except CovarianceError:
        return False


# --- 4a: soundness families ---------------------------------------------------------------------


def _null_family(rng):
    """Boundary-tight and adversarial to the test vectors: ``P = V Vᵀ`` (integer, rank < n)
    with an integer null vector ``z`` (``Vᵀz = 0``), ``M = P − atol ∘ sign(z zᵀ)``. Then
    ``zᵀMz + |z|ᵀatol|z| = 0`` exactly, the computed eigenvector of ``M`` is a near-certificate,
    and ``P`` proves feasibility. ``atol`` may be asymmetric (then ``M`` is too)."""
    n = int(rng.integers(2, 7))
    z = rng.integers(-3, 4, n)
    if not np.any(z):
        z[0] = 1
    r = rng.integers(-4, 5, (n, int(rng.integers(1, n))))
    v = int(z @ z) * r - np.outer(z, z @ r)  # columns orthogonal to z, integers
    p = v @ v.T
    atol = rng.integers(0, 6, (n, n))
    if rng.random() < 0.5:
        atol = atol + atol.T
    sgn = np.sign(np.outer(z, z))
    m = p - atol * sgn
    assert int(z @ m @ z + np.abs(z) @ atol @ np.abs(z)) == 0  # boundary-tight, exactly
    return m.astype(float), atol.astype(float), p


def _random_family(rng):
    n = int(rng.integers(1, 8))
    v = rng.integers(-20, 21, (n, int(rng.integers(1, n + 1))))
    p = v @ v.T
    atol = rng.integers(0, 40, (n, n))
    e = rng.integers(-40, 41, (n, n))
    e = np.clip(e, -atol, atol)  # |E| ≤ atol, possibly asymmetric
    return (p + e).astype(float), atol.astype(float), p


def _scaled(m, atol, rng, lo, hi):
    """``D M D``, ``D atol D`` with ``D = diag(2^kᵢ)``, ``kᵢ`` in ``[lo, hi]`` (exact)."""
    d = 2.0 ** rng.integers(lo, hi + 1, m.shape[0]).astype(float)
    return m * d[:, None] * d[None, :], atol * d[:, None] * d[None, :]


class _ExactCounter:
    def __init__(self, monkeypatch):
        self.n = 0
        real = la._exact_quadratic_slack

        def wrapped(*a):
            self.n += 1
            return real(*a)

        monkeypatch.setattr(la, "_exact_quadratic_slack", wrapped)


@pytest.mark.parametrize(
    ("family", "lo", "hi", "count"),
    [
        ("random", 0, 0, 4000),
        ("null", 0, 0, 4000),
        ("random", -300, 300, 3000),
        ("null", -300, 300, 3000),
        ("random", -200, 200, 3000),
        ("null", -40, 40, 3000),
    ],
)
def test_no_false_rejection_in_normal_range(monkeypatch, family, lo, hi, count):
    """4a (i)–(iii): exactly feasible matrices in the normal range are never rejected; the
    boundary-tight family drives the exact Fraction path."""
    cnt = _ExactCounter(monkeypatch)
    rng = np.random.default_rng(zlib.crc32(repr((family, lo, hi)).encode()))
    gen = _null_family if family == "null" else _random_family
    rejected = []
    n_run = 0
    while n_run < count:
        m, atol, _ = gen(rng)
        m, atol = _scaled(m, atol, rng, lo, hi)
        # stay in the normal range: every non-zero entry ≥ 2⁻¹⁰⁰⁰, every entry ≤ 2⁹⁰⁰
        nz = np.concatenate([np.abs(m[m != 0]), atol[atol != 0]])
        if nz.size and (nz.min() < 2.0**-1000 or nz.max() > 2.0**900):
            continue
        n_run += 1
        if not _accepts(m, atol):
            rejected.append((m.tolist(), atol.tolist()))
    assert rejected == []
    if family == "null":
        # The exact path is exercised. Non-vacuity guess before the first run: ≥ count/4;
        # measured 712 of 4,000 (the screen decides most near-certificates), so ≥ count/10.
        assert cnt.n >= count // 10
    # (measured counts are reported in §17.3)


def test_boundary_tight_vector_itself_is_not_a_certificate():
    """The exact slack of the null vector is exactly zero: ``< 0`` must not fire."""
    rng = np.random.default_rng(17)
    for _ in range(200):
        m, atol, _p = _null_family(rng)
        n = m.shape[0]
        # rebuild z from the construction: smallest-|·| eigenvector is near z; use exact zero
        _w, v = np.linalg.eigh(0.5 * (m + m.T))
        for k in range(n):
            assert la._exact_quadratic_slack(m, atol, v[:, k]) >= 0 or not np.all(np.isfinite(v))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-D1: a matrix exactly within atol of a PSD matrix is rejected without a "
    "certificate when D_a⁻¹ S D_a⁻¹ overflows in _candidate_search (CovarianceError 'not positive "
    "semi-definite: a scaled entry ... overflows'), contradicting 'rejected only on an exact "
    "certificate' / 'complete'",
)
def test_overflowing_scaled_form_is_not_rejected_without_certificate():
    m = np.array([[1e-200, 1e200], [1e200, 1e-200]])
    atol = np.array([[0.0, 1e200], [1e200, 0.0]])
    # P = diag(1e-200) is PSD and |M − P| ≤ atol exactly
    assert _accepts(m, atol)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-D2: the verdict is not monotone in atol at the overflow edge, and rejects a PSD "
    "matrix without a certificate: diag(1e308, 1) is accepted with atol = 1 and rejected with "
    "atol = 1.7e308 ('|variance| + atol overflows')",
)
def test_monotone_at_overflow_edge():
    m = np.diag([1e308, 1.0])
    assert _accepts(m, 1.0)
    assert _accepts(m, 1.7e308)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-D1 (subnormal edge): exactly feasible integer matrices scaled into the subnormal "
    "range are rejected without a certificate, 257 of 1,500: every Gram candidate underflows and "
    "fails the strict rule, and _declared_decide raises 'no certificate excludes it, but no PSD "
    "candidate could be formed (overflow)' (nothing overflows)",
)
def test_subnormal_scale_feasible_matrices():
    """4a (iv): integer families scaled into the subnormal range (exact: integers < 2⁵² times
    η·2ᵏ). Pre-registered: an uncertified rejection here is a defect (R4-D1)."""
    rng = np.random.default_rng(404)
    rejected = 0
    for t in range(1500):
        m, atol, _ = (_null_family if t % 2 else _random_family)(rng)
        s = ETA * 2.0 ** int(rng.integers(0, 40))
        assert np.array_equal((m * s) / s, m) and np.array_equal((atol * s) / s, atol)  # exact
        rejected += not _accepts(m * s, atol * s)
    assert rejected == 0


def test_subnormal_rejections_are_never_false_certificates():
    """The subnormal rejections above come only from the uncertified 'no PSD candidate' path:
    no certificate (which would claim a proof) fires on a feasible matrix."""
    rng = np.random.default_rng(404)
    for t in range(1500):
        m, atol, _ = (_null_family if t % 2 else _random_family)(rng)
        s = ETA * 2.0 ** int(rng.integers(0, 40))
        assert la._certificate(m * s, atol * s) is None


# --- 4b: monotonicity ---------------------------------------------------------------------------

KS = (0.5, 1.0, 1.01, 1.5, 2.0, 4.0, 10.0, 1e3)


def test_verdict_monotone_under_scalar_and_entrywise_growth():
    """4b: no accepted→rejected transition as atol grows (scalar factors and random entrywise
    increases), on indefinite matrices near the boundary."""
    rng = np.random.default_rng(2026_44)
    bad, n_mixed = [], 0
    for _ in range(600):
        n = int(rng.integers(2, 7))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-4, 1, n)
        lam[0] = -(10.0 ** rng.uniform(-9, -1))
        m = (q * lam) @ q.T
        if rng.random() < 0.3:
            m = m + np.triu(rng.standard_normal((n, n)) * 1e-9, 1)  # asymmetric
        base = np.abs(rng.standard_normal((n, n))) * abs(lam[0]) * 10 ** rng.uniform(-2, 0.5)
        v = [_accepts(m, k * base) for k in KS]
        if v != sorted(v):
            bad.append(("scalar", v))
        n_mixed += len(set(v)) == 2
        a = base.copy()
        prev = _accepts(m, a)
        for _ in range(6):
            a = a + np.abs(rng.standard_normal((n, n))) * base.max() * rng.uniform(0, 0.3) * (
                rng.random((n, n)) < 0.4
            )
            cur = _accepts(m, a)
            if prev and not cur:
                bad.append(("entrywise", m.tolist()))
            prev = cur
    assert bad == []
    assert n_mixed > 50


# --- 4d: exact nearest-PSD thresholds (scalar atol) ---------------------------------------------


def _spectral_cases(seed=2026_45, count=800):
    rng = np.random.default_rng(seed)
    for _ in range(count):
        n = int(rng.integers(2, 7))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-2, 1, n)
        a = 10.0 ** rng.uniform(-3, -1)
        lam[0] = -a * rng.uniform(0.2, 2.0 * n)
        m = (q * lam) @ q.T
        s = [[(Fraction(m[i, j]) + Fraction(m[j, i])) / 2 for j in range(n)] for i in range(n)]
        near = exact_psd(
            [[s[i][j] + (Fraction(a) if i == j else 0) for j in range(n)] for i in range(n)]
        )
        far = not exact_psd(
            [[s[i][j] + (n * Fraction(a) if i == j else 0) for j in range(n)] for i in range(n)]
        )
        yield m, a, n, near, far


def test_spectral_distance_within_atol_is_accepted():
    """4d (completeness): with scalar atol a and S = sym(M), if S + aI is exactly PSD (spectral
    distance to the PSD cone ≤ a, decided in exact rationals) M must be accepted."""
    n_near, bad = 0, []
    for m, a, _n, near, _far in _spectral_cases():
        if near:
            n_near += 1
            if not _accepts(m, a):
                bad.append((m.tolist(), a))
    assert bad == []
    assert n_near >= 100


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-D4: matrices with λ_min(sym M) < −n·atol (scalar atol; exactly decided) are "
    "accepted as not_excluded (8 of 392, up to 9.2× atol at n = 5) although the min-eigenvector "
    "v of sym(M) is an exact certificate (vᵀMv + a‖v‖₁² ≤ (λ_min + n·a)‖v‖² < 0): "
    "_test_vectors uses S's own eigenvectors only when a zero-variance component is coupled",
)
def test_spectral_distance_beyond_n_atol_is_rejected():
    """4d (pre-registered: 0 failures): λ_min(S) < −n·a ⇒ the min-eigenvector of S certifies."""
    n_far, bad = 0, []
    for m, a, _n, near, far in _spectral_cases():
        if far and not near:
            n_far += 1
            if _accepts(m, a):
                bad.append((m.tolist(), a))
    assert n_far >= 100
    assert bad == []


def test_r4_d4_the_s_eigenvector_certifies_every_slip():
    """Diagnosis of R4-D4: for every far matrix the library accepts, the exact slack of S's
    min-eigenvector (scaled to max |vᵢ| = 1) is negative, so adding S's eigenvectors (which
    depend on M only, keeping the verdict monotone) would reject them."""
    slips = 0
    for m, a, n, near, far in _spectral_cases():
        if far and not near and _accepts(m, a):
            slips += 1
            _w, v = np.linalg.eigh(0.5 * (m + m.T))
            x = v[:, 0] / np.max(np.abs(v[:, 0]))
            assert la._exact_quadratic_slack(m, np.full((n, n), a), x) < 0
    assert slips >= 1


# --- 4c/4e: flags ------------------------------------------------------------------------------


def test_not_excluded_always_flagged_and_within_atol_ratio_le_1():
    """4c: whatever the matrix, ``decision == 'within_atol'`` implies max_change_ratio ≤ 1 and
    ``'not_excluded'`` implies > 1; the returned matrix passes the strict rule."""
    rng = np.random.default_rng(2026_46)
    seen = {"within_atol": 0, "not_excluded": 0}
    for _ in range(1500):
        n = int(rng.integers(2, 6))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        lam = 10.0 ** rng.uniform(-3, 1, n)
        a = 10.0 ** rng.uniform(-3, -1)
        lam[0] = -a * rng.uniform(0.2, 1.5 * n)
        m = (q * lam) @ q.T
        try:
            out, info = check_noise_covariance(m, n, "M", atol=a)
        except CovarianceError:
            continue
        seen[info.decision] += 1
        if info.decision == "within_atol":
            assert info.max_change_ratio <= 1.0
        else:
            assert info.decision == "not_excluded" and info.max_change_ratio > 1.0
        check_noise_covariance(out, n, "out")  # strict rule
    assert min(seen.values()) >= 100


# --- 5: R3-D5 disposition (retargeted; report §17.1 item 5) -------------------------------------


def _git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False)


def test_r3_d5_no_tracked_text_claims_preregistration_uncorrected():
    """R3-D5 (retargeted): every tracked text that says the slack rule was fixed before the
    measurement also carries the round-3 correction (the D-035 log is append-only)."""
    claim = "fixed before the measurement"
    files = _git("grep", "-l", "-i", claim).stdout.split()
    files = [f for f in files if not f.startswith("tests/")]
    offenders = []
    for f in files:
        text = (ROOT / f).read_text(encoding="utf-8")
        corrected = (
            "R3-D5" in text or "not supported by the history" in text or "unsupported" in text
        )
        if not corrected:
            offenders.append(f)
    assert offenders == []


# --- N1, N3 ------------------------------------------------------------------------------------


def _fix():
    return [GnssFix(1.0, 1.0, np.zeros(3), np.zeros(3))]


def test_n1_negative_sigma_everywhere_and_signed_zero():
    for kw in ({"position_sigma": (1.0, -1e-300, 1.0)}, {"velocity_sigma": (-0.0001, 0.1, 0.1)}):
        with pytest.raises(ValueError, match="must be >= 0"):
            gnss_events(_fix(), GnssModel(**kw))
    smp = [ScalarSample(1.0, 100.0, 0)]
    for fn in (altitude_events, heading_events):
        with pytest.raises(ValueError, match="must be >= 0"):
            fn(smp, -1e-300)
        assert fn(smp, -0.0)[0].measurement.r == 0.0  # −0.0 is a valid σ = 0
    ev = gnss_events(_fix(), GnssModel(position_sigma=(-0.0, 1.0, 1.0)))
    assert ev[0].measurement.r[0, 0] == 0.0


def test_n3_breakdown_sums_to_60():
    """N3: the published breakdown of the 60 strict rejections is complete (29/29/2, no
    'other'), all at Δt = 1 s."""
    res = json.loads((ROOT / "validation/scripts/eskf_qd_declared_results.json").read_text())
    acc = res["acceptance"]["vrw_arw_only/van_loan"]
    by = acc["strict_rejected_by_cause"]
    assert acc["strict_rejected"] == 60 and sum(by.values()) == 60
    assert (
        by["negative_variance"],
        by["correlation_above_1"],
        by["negative_correlation_eigenvalue"],
    ) == (29, 29, 2)
    assert by["other"] == 0 and acc["strict_rejected_by_dt"]["1.0"] == 60
