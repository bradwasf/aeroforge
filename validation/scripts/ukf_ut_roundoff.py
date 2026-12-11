# ruff: noqa: RUF002
"""Round-off of the unscented transform's covariance, before and after the stable form (§14.4).

For a fixed set of float sigma points 𝒴ᵢ (already evaluated through the nonlinearity), the UT
covariance ``P = Σᵢ Wᶜᵢ (𝒴ᵢ − ȳ)(𝒴ᵢ − ȳ)ᵀ`` with ``ȳ = Σ Wᵐᵢ 𝒴ᵢ`` is evaluated

* exactly, in rational arithmetic (``fractions.Fraction``) from the same float points and the
  exact rational weights of the same float α, β, κ: the reference (``*_rel_err``); and, as a
  second reference, from the float weights as given (``*_rel_err_float_weights``: round-off
  of the combination alone, without the representation error of W₀ ≈ −1/α²);
* by the **legacy** formula (pre-§14 code, copied verbatim below: deviations about the computed
  mean, weighted by Wᶜ including the large central weight W₀ᶜ ≈ −1/α²);
* by the **package** (:func:`aeroforge.estimation.ukf.unscented_transform`).

The figure reported is ``max|P̂ − P| / max|P|``: the round-off of the UT combination only (the
rounding of h(χ) is common to all three and excluded). A second figure, the §11.4 protocol,
measures the total floor ``max|P̂ − J P_x Jᵀ| / max|J P_x Jᵀ|`` for range–bearing as σ → 0.

Before the stable form was implemented the package and legacy columns were checked to be
bit-identical (the script asserts it when run with ``--legacy-is-package``).

Usage::

    uv run python validation/scripts/ukf_ut_roundoff.py > validation/scripts/ukf_ut_roundoff_results.json
"""

from __future__ import annotations

import json
import sys
from fractions import Fraction

import numpy as np
from aeroforge.estimation import MerweScaledSigmaPoints
from aeroforge.estimation.ukf import unscented_transform


def legacy_ut(points, wm, wc):
    """Pre-§14 ukf.unscented_transform (default mean, no residual), verbatim."""
    mean = points[0] + wm[1:] @ (points[1:] - points[0])
    dev = points - mean
    cov = (dev.T * wc) @ dev
    return mean, 0.5 * (cov + cov.T)


def exact_ut(points, alpha, beta, kappa):
    n_pts, m = points.shape
    n = (n_pts - 1) // 2
    a = Fraction(alpha)
    c = a * a * (n + Fraction(kappa))
    w = 1 / (2 * c)
    w0m = 1 - n / c
    w0c = w0m + 1 - a * a + Fraction(beta)
    wm = [w0m] + [w] * (2 * n)
    wc = [w0c] + [w] * (2 * n)
    y = [[Fraction(float(v)) for v in row] for row in points]
    mean = [sum(wm[i] * y[i][j] for i in range(n_pts)) for j in range(m)]
    cov = [
        [
            sum(wc[i] * (y[i][j] - mean[j]) * (y[i][k] - mean[k]) for i in range(n_pts))
            for k in range(m)
        ]
        for j in range(m)
    ]
    return np.array([[float(x) for x in row] for row in cov])


def exact_ut_float_weights(points, wm, wc):
    """Exact textbook UT from the float points AND the float weights as given (round-off of the
    combination only, excluding the representation error of the weights themselves)."""
    n_pts, m = points.shape
    wmf = [Fraction(float(w)) for w in wm]
    wcf = [Fraction(float(w)) for w in wc]
    y = [[Fraction(float(v)) for v in row] for row in points]
    mean = [sum(wmf[i] * y[i][j] for i in range(n_pts)) for j in range(m)]
    cov = [
        [
            sum(wcf[i] * (y[i][j] - mean[j]) * (y[i][k] - mean[k]) for i in range(n_pts))
            for k in range(m)
        ]
        for j in range(m)
    ]
    return np.array([[float(x) for x in row] for row in cov])


def rel(p, ref):
    return float(np.max(np.abs(p - ref)) / np.max(np.abs(ref)))


def rb(x):
    return np.array([np.hypot(x[0], x[1]), np.arctan2(x[1], x[0])])


def cases():
    """(name, n, x̄, P, h). Range–bearing as in §11.4 (target at (200, 0) m, NCV state)."""
    x_rb = np.array([200.0, 0.0, 0.0, 10.0])
    for sig in (10.0, 1e-2, 1e-6):
        yield (
            f"range-bearing sigma={sig:g}",
            x_rb,
            np.diag([sig**2, sig**2, 0.01 * sig**2, 0.01 * sig**2]),
            rb,
        )
    yield "x^2 at mean 0 (n=4)", np.zeros(4), np.eye(4), lambda x: x**2
    yield "x^2 at mean 1e3 (n=4)", np.full(4, 1e3), np.eye(4), lambda x: x**2
    yield "linear + offset 1e6 (n=4)", np.zeros(4), np.eye(4), lambda x: x + 1e6


def run(check_legacy_is_package: bool):
    out = []
    for alpha in (1e-3, 1.0):
        for name, xbar, p, h in cases():
            sp = MerweScaledSigmaPoints(xbar.size, alpha=alpha, beta=2.0, kappa=0.0)
            wm, wc = sp.weights()
            chi = sp.sigma_points(xbar, p)
            ys = np.array([h(c) for c in chi])
            ref = exact_ut(ys, alpha, 2.0, 0.0)
            _, p_leg = legacy_ut(ys, wm, wc)
            _, p_pkg, _ = unscented_transform(ys, wm, wc, wc_sum=getattr(sp, "wc_sum", None))
            ref_fw = exact_ut_float_weights(ys, wm, wc)
            if check_legacy_is_package:
                assert np.array_equal(p_leg, p_pkg), name
            row = {
                "alpha": alpha,
                "case": name,
                "legacy_rel_err": rel(p_leg, ref),
                "package_rel_err": rel(p_pkg, ref),
                "legacy_rel_err_float_weights": rel(p_leg, ref_fw),
                "package_rel_err_float_weights": rel(p_pkg, ref_fw),
            }
            if name.startswith("range-bearing"):
                jac = np.zeros((2, 4))
                r = np.hypot(*xbar[:2])
                jac[0, :2] = xbar[:2] / r
                jac[1, :2] = np.array([-xbar[1], xbar[0]]) / r**2
                lin = jac @ p @ jac.T
                row["legacy_vs_JPJt"] = rel(p_leg, lin)
                row["package_vs_JPJt"] = rel(p_pkg, lin)
            out.append(row)
    return out


if __name__ == "__main__":
    print(json.dumps(run("--legacy-is-package" in sys.argv), indent=1))
