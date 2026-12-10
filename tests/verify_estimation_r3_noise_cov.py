# ruff: noqa: RUF002
"""Round-3 re-check of ba3866f: lazy candidates, the slack factor, diagonal Qc/R (report §15,
items 3, 4c, 5). Expectations were committed before these tests were run (report §15.1).
"""

from __future__ import annotations

from fractions import Fraction as Fr
from pathlib import Path

import numpy as np
import pytest
from aeroforge.estimation import (
    CovarianceError,
    GnssModel,
    InsNoise,
    NavState,
    as_noise_covariance,
    check_noise_covariance,
    congruence_bound,
)
from aeroforge.estimation import _linalg as L
from aeroforge.estimation.gnss_ins import altitude_events, gnss_events, heading_events
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler
from aeroforge.estimation.sensors import GnssFix, ScalarSample


# --- 4c: the eager loop of 57c18e6, verbatim (helpers are unchanged between the commits) -------
def _declared_57c18e6(a, atol, name):
    s = L._sym_safe(a)
    ad = np.diag(atol)
    da = np.sqrt(np.abs(np.diag(s)) + ad)
    if not np.all(np.isfinite(da)):
        raise CovarianceError(f"{name}: |variance| + atol overflows")
    pos = da > 0.0
    min_eig = 0.0
    if np.any(pos):
        c = L._scaled_form(s[np.ix_(pos, pos)], da[pos], name)
        min_eig = float(L._eigh_checked(c, name)[0][0])
    best = None
    try:
        out, projected, _ = L._strict(s, name)
    except CovarianceError:
        out, projected = None, True
    candidates = [(out, projected)]
    for theta, scaling in L._DECLARED_CANDIDATES:
        candidates.append((None, True))
        try:
            cand = L._declared_candidate(s, atol, theta, scaling, name)
            L._strict(cand, name)
        except CovarianceError:
            continue
        candidates[-1] = (cand, True)
    for k, (cand, projected) in enumerate(candidates):
        if cand is None:
            continue
        with np.errstate(over="ignore", invalid="ignore"):
            change = np.abs(cand - a)
        if not np.all(np.isfinite(change)):
            continue
        if np.all(change <= atol):
            return cand, projected or k > 0, min_eig
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(change > atol, change / atol, 0.0)
        worst = int(np.argmax(ratio))
        i, j = np.unravel_index(worst, ratio.shape)
        if best is None or float(ratio[i, j]) < best[0]:
            best = (float(ratio[i, j]), int(i), int(j), float(change[i, j]))
    if best is None:
        raise CovarianceError(f"{name}: no PSD candidate could be formed (overflow)")
    r, i, j, ch = best
    raise CovarianceError(
        f"{name} is not within the declared error of a PSD matrix: the best PSD candidate "
        f"changes entry [{i},{j}] by {ch:.3e} > atol {float(atol[i, j]):.3e} (ratio {r:.3g}). "
        "This check is sufficient, not necessary: another PSD matrix within atol may exist"
    )


def _lazy_cases():
    rng = np.random.default_rng(2026_43)
    for k in range(2400):
        n = int(rng.integers(1, 6))
        q, _ = np.linalg.qr(rng.standard_normal((n, n)))
        kind = k % 8
        lam = 10.0 ** rng.uniform(-6, 3, n)
        if kind in (1, 2):  # slightly / strongly indefinite
            lam[0] = -(10.0 ** rng.uniform(-16, -12 if kind == 1 else 0))
        m = (q * lam) @ q.T
        if kind == 3:  # exactly PSD diagonal: M and every projection coincide (ties)
            m = np.diag(np.abs(lam))
        if kind == 4 and n > 1:  # zero-variance row and column
            m[0, :] = m[:, 0] = 0.0
        if kind == 5:  # unit change
            d = 10.0 ** rng.uniform(-8, 8, n)
            m = m * np.outer(d, d)
        scale = np.max(np.abs(m)) or 1.0
        atol = (
            np.full((n, n), scale * 10.0 ** rng.uniform(-17, -6))
            if kind % 2
            else np.abs(rng.standard_normal((n, n))) * scale * 10.0 ** rng.uniform(-17, -6)
        )
        if kind == 6:
            atol = np.zeros((n, n))
        if kind == 7:
            m = m + rng.standard_normal((n, n)) * scale * 1e-14  # asymmetric
        yield m, (atol + atol.T) / 2 if kind != 7 else atol


def _outcome(fn, m, atol):
    try:
        out, projected, min_eig = fn(m, atol, "M")
        return ("ok", out, projected, min_eig)
    except CovarianceError as e:
        return ("raise", type(e).__name__, str(e))


def test_lazy_candidate_loop_returns_exactly_what_the_eager_loop_returned():
    """4c: same matrix (bitwise), flags, min_eig; same exception and message on rejection."""
    n_ok = n_rej = 0
    for m, atol in _lazy_cases():
        new, old = _outcome(L._declared, m, atol), _outcome(_declared_57c18e6, m, atol)
        assert new[0] == old[0]
        if new[0] == "ok":
            n_ok += 1
            assert np.array_equal(new[1], old[1])
            assert new[2:] == old[2:]
        else:
            n_rej += 1
            assert new[1:] == old[1:]
    assert n_ok > 500 and n_rej > 100  # both branches exercised


# --- 3: slack factor ---------------------------------------------------------------------------
def _accepts(m, atol):
    try:
        as_noise_covariance(m, m.shape[0], "M", atol=atol)
        return True
    except CovarianceError:
        return False


def _eig_family(n_cases, seed, lam_neg=-1e-13):
    """The implementer's eig-1e-13 family (validation/scripts/noise_cov_candidates.py), own seed."""
    rng = np.random.default_rng(seed)
    for _ in range(n_cases):
        q, _ = np.linalg.qr(rng.standard_normal((3, 3)))
        m = (q * np.array([1.0, 0.3, lam_neg])) @ q.T
        atol = congruence_bound(q, np.diag([1.0, 0.3, -1e-13]), b_atol=np.diag([0.0, 0.0, 1e-13]))
        yield q, m, atol


def test_recommended_two_times_slack_covers_its_own_family():
    rejected_at_2 = sum(not _accepts(m, 2.0 * atol) for _, m, atol in _eig_family(10_000, 2026_33))
    assert rejected_at_2 == 0


def test_declared_verdict_is_monotone_in_atol():
    m = np.array([[1.0, 1.0], [1.0, 1.0 - 1e-6]])
    atol = np.array([[1e-20, 1e-20], [1e-20, 1e-6]])
    verdicts = [_accepts(m, k * atol) for k in (1.25, 1.5, 2.0, 4.0, 10.0, 1e3)]
    assert verdicts == sorted(verdicts)  # once accepted, accepted for every larger slack


def _certified_beyond_atol(m, atol, v) -> bool:
    """Exact certificate that no PSD X satisfies |M − X| ≤ atol: vᵀMv + |v|ᵀ atol |v| < 0."""
    vf = [Fr(x) for x in v]
    n = len(vf)
    quad = sum(vf[i] * Fr(m[i, j]) * vf[j] for i in range(n) for j in range(n))
    slack = sum(abs(vf[i]) * Fr(atol[i, j]) * abs(vf[j]) for i in range(n) for j in range(n))
    return quad + slack < 0


@pytest.mark.parametrize("lam_neg", [-1.2e-13, -1.6e-13, -1.9e-13])
def test_two_times_slack_accepts_real_indefiniteness_beyond_atol(lam_neg):
    """3c (finding, documented price of slack): matrices certified exactly to be farther than
    atol from every PSD matrix are rejected at 1× and accepted at 2×."""
    cert = acc1 = acc2 = 0
    for q, m, atol in _eig_family(200, 3, lam_neg):
        if not _certified_beyond_atol(m, atol, q[:, 2]):
            continue
        cert += 1
        acc1 += _accepts(m, atol)
        acc2 += _accepts(m, 2.0 * atol)
    assert cert == 200
    assert acc1 == 0
    assert acc2 == 200


def _first_commit(pattern, *paths):
    import subprocess

    out = subprocess.run(
        ["git", "log", "--format=%H", "-S", pattern, "--", *paths],
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
    ).stdout.split()
    return out[-1] if out else None  # oldest


def _is_strict_ancestor(a, b):
    import subprocess

    if a == b:
        return False
    r = subprocess.run(
        ["git", "merge-base", "--is-ancestor", a, b],
        cwd=Path(__file__).resolve().parents[1],
        check=False,
    )
    return r.returncode == 0


def test_slack_rule_was_committed_before_its_results():
    """3a, retargeted in round 4 (report §17.1 item 5, §17.3). Originally a strict xfail
    asserting ``_is_strict_ancestor(rule, results)``, which tests git history and could never
    flip; the defect (an unsupported pre-registration claim) was fixed by correcting the wording
    (round 3). The test now asserts the fact the corrected wording states: the rule and its
    results first appear in the **same** commit (``ba3866f``), so neither is a strict ancestor
    of the other. ``verify_estimation_r4_noise_cov.py`` checks that no tracked text repeats the
    claim without the correction."""
    rule = _first_commit("smallest power of two")
    results = _first_commit(
        "required_slack_max", "validation/scripts/noise_cov_candidates_results.json"
    )
    assert rule is not None and results is not None
    assert rule == results and rule.startswith("ba3866f")
    assert not _is_strict_ancestor(rule, results)


# --- 5: diagonal Qc and R ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "noise",
    [
        InsNoise(1e-3, 1e-4),
        InsNoise(1e-300, 1e-170, 1e-160, 0.0),  # squares underflow to 0 or subnormal
        InsNoise(1e150, 1e-3, 1e100, 1.0),  # large but finite squares
        InsNoise(0.05 / 60, 0.1 * np.pi / 180 / 60, 1e-7, 1e-5, 3600.0, 3600.0),
    ],
)
def test_qc_is_exactly_psd_and_passes_the_strict_rule_unchanged(noise):
    s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
    _, _, qc = error_dynamics(s, np.zeros(3), np.array([0, 0, -9.8]), noise)
    assert np.array_equal(qc, np.diag(np.diag(qc))) and np.all(np.diag(qc) >= 0)
    out, info = check_noise_covariance(qc, 12, "Qc")
    assert not info.projected and np.array_equal(out, qc)


@pytest.mark.parametrize("bad", [np.nan, -1e-3, np.inf])
def test_insnoise_rejects_nan_negative_and_infinite_densities(bad):
    with pytest.raises(ValueError, match="finite and >= 0"):
        InsNoise(bad, 1e-3)


def _fix():
    return [GnssFix(1.0, 1.0, np.zeros(3), np.zeros(3))]


def test_gnss_r_is_psd_or_rejected():
    """5: NaN σ is rejected by the strict rule at gnss_events. A negative σ was squared and
    accepted silently (nit N1); adapted by the implementer in round 3 (report §16): it is now
    rejected with a ValueError, consistent with InsNoise."""
    with pytest.raises(CovarianceError):
        gnss_events(_fix(), GnssModel(position_sigma=(np.nan, 1.0, 1.0)))
    with np.errstate(over="ignore"), pytest.raises(CovarianceError):
        gnss_events(_fix(), GnssModel(position_sigma=(1e200, 1.0, 1.0)))  # σ² = inf
    with pytest.raises(ValueError, match="must be >= 0"):
        gnss_events(_fix(), GnssModel(position_sigma=(-2.0, 1.0, 1.0)))
    with pytest.raises(ValueError, match="must be >= 0"):
        gnss_events(_fix(), GnssModel(velocity_sigma=(0.1, -0.1, 0.1)))
    ev = gnss_events(_fix(), GnssModel(position_sigma=(2.0, 1.0, 1.0)))
    np.testing.assert_array_equal(ev[0].measurement.r, np.diag([4.0, 1.0, 1.0]))
    for e in ev:
        out, info = check_noise_covariance(e.measurement.r, 3, "R")
        assert not info.projected and np.array_equal(out, e.measurement.r)


def test_scalar_aiding_variances_from_sigma():
    smp = [ScalarSample(1.0, 100.0, 0)]
    with pytest.raises(ValueError, match="non-finite"):
        altitude_events(smp, np.nan)
    with pytest.raises(ValueError, match="non-finite"):
        heading_events(smp, np.nan)
    # nit N1 (fixed in round 3, report §16): a negative sigma is rejected, not squared silently
    with pytest.raises(ValueError, match="must be >= 0"):
        altitude_events(smp, -3.0)
    with pytest.raises(ValueError, match="must be >= 0"):
        heading_events(smp, -0.1)
    assert altitude_events(smp, 3.0)[0].measurement.r == 9.0
    assert heading_events(smp, 0.1)[0].measurement.r == pytest.approx(0.01)
