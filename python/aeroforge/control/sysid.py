"""System identification from sampled input/output data.

* :func:`arx` — linear least squares for the ARX model
  ``A(q) y = q^-nk B(q) u + e`` with parameter covariance ``sigma^2 (Phi^T Phi)^-1``
  (Ljung 1999, ch. 7 and 9).
* :func:`oe` — output-error model ``y = q^-nk B(q)/F(q) u + e`` by nonlinear least squares
  (SciPy ``least_squares``) started from an ARX fit; covariance ``sigma^2 (J^T J)^-1`` from
  the analytic prediction-error Jacobian (Ljung 1999, ch. 9).
* :func:`whiteness_test` — Box-Pierce portmanteau statistic of the residual autocorrelation
  (Box & Pierce 1970; Ljung 1999, §16.6).
* :func:`independence_test` — residual/input cross-correlation chi-square test.
* :func:`frf_estimate` — nonparametric frequency response ``H1 = S_uy / S_uu`` with Welch
  averaged periodograms (Welch 1967; Bendat & Piersol) and the coherence.

Polynomials are in the backward shift ``q^-1``; ``A = 1 + a1 q^-1 + ... + a_na q^-na``,
``B = b0 + b1 q^-1 + ... + b_{nb-1} q^-(nb-1)``, ``F = 1 + f1 q^-1 + ...``. Derivations are
in docs/modules/control.md.
"""

from __future__ import annotations

from dataclasses import dataclass

import control as ct
import numpy as np
import scipy.optimize as sopt
import scipy.signal as ssig
import scipy.stats as sst


def _check(u: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    u, y = np.asarray(u, float).ravel(), np.asarray(y, float).ravel()
    if u.shape != y.shape:
        raise ValueError("u and y must have the same length")
    if not (np.all(np.isfinite(u)) and np.all(np.isfinite(y))):
        raise ValueError("u and y must be finite")
    return u, y


def _tf_from_poly(num_q: np.ndarray, den_q: np.ndarray, dt: float) -> ct.TransferFunction:
    """Convert polynomials in ``q^-1`` (coefficient lists from ``q^0``) to ``z`` powers."""
    n = max(len(num_q), len(den_q))
    num = np.concatenate([num_q, np.zeros(n - len(num_q))])
    den = np.concatenate([den_q, np.zeros(n - len(den_q))])
    return ct.tf(num, den, dt)


@dataclass
class ParametricModel:
    """Identified polynomial model with asymptotic parameter covariance.

    Attributes
    ----------
    kind : str
        ``"arx"`` or ``"oe"``.
    theta : numpy.ndarray
        Parameters: ARX ``[a1..a_na, b0..b_{nb-1}]``; OE ``[b0..b_{nb-1}, f1..f_nf]``.
    cov : numpy.ndarray
        Covariance estimate of ``theta``.
    sigma2 : float
        Residual variance ``RSS / (M - d)`` (``M`` residuals, ``d`` parameters).
    residuals : numpy.ndarray
        Equation (ARX) or output (OE) residuals used in the fit.
    na_or_nf, nb, nk : int
        Orders and input delay (samples).
    dt : float
        Sample time, s.
    """

    kind: str
    theta: np.ndarray
    cov: np.ndarray
    sigma2: float
    residuals: np.ndarray
    na_or_nf: int
    nb: int
    nk: int
    dt: float

    @property
    def std(self) -> np.ndarray:
        return np.sqrt(np.diag(self.cov))

    def confidence_intervals(self, level: float = 0.95) -> tuple[np.ndarray, np.ndarray]:
        """Two-sided asymptotic (normal) intervals ``theta +- z_{(1+level)/2} std``."""
        z = sst.norm.ppf(0.5 + level / 2.0)
        return self.theta - z * self.std, self.theta + z * self.std

    @property
    def denominator(self) -> np.ndarray:
        """``A(q)`` (ARX) or ``F(q)`` (OE) coefficients from ``q^0``."""
        n = self.na_or_nf
        part = self.theta[:n] if self.kind == "arx" else self.theta[self.nb:]
        return np.concatenate([[1.0], part])

    @property
    def numerator(self) -> np.ndarray:
        """``q^-nk B(q)`` coefficients from ``q^0``."""
        b = self.theta[self.na_or_nf:] if self.kind == "arx" else self.theta[:self.nb]
        return np.concatenate([np.zeros(self.nk), b])

    def to_tf(self) -> ct.TransferFunction:
        """Deterministic part ``q^-nk B/A`` (or ``B/F``) as a discrete transfer function."""
        return _tf_from_poly(self.numerator, self.denominator, self.dt)

    def simulate(self, u: np.ndarray) -> np.ndarray:
        """Noise-free output from rest."""
        return ssig.lfilter(self.numerator, self.denominator, np.asarray(u, float))


def arx(u: np.ndarray, y: np.ndarray, na: int, nb: int, nk: int = 1,
        dt: float = 1.0) -> ParametricModel:
    """Least-squares ARX fit.

    Regressor for ``t = t0 .. N-1`` (``t0 = max(na, nk + nb - 1)``)::

        phi_t = [-y_{t-1}, ..., -y_{t-na}, u_{t-nk}, ..., u_{t-nk-nb+1}]

    Solved with ``numpy.linalg.lstsq``; ``cov = sigma^2 (Phi^T Phi)^-1``.
    """
    u, y = _check(u, y)
    if na < 0 or nb < 1 or nk < 0:
        raise ValueError("need na >= 0, nb >= 1, nk >= 0")
    t0 = max(na, nk + nb - 1)
    N = y.size
    d = na + nb
    if N - t0 <= d:
        raise ValueError("not enough data for the requested orders")
    rows = np.arange(t0, N)
    cols = [-y[rows - i] for i in range(1, na + 1)] + [u[rows - nk - j] for j in range(nb)]
    Phi = np.column_stack(cols)
    theta, *_ = np.linalg.lstsq(Phi, y[rows], rcond=None)
    eps = y[rows] - Phi @ theta
    sigma2 = float(eps @ eps / (rows.size - d))
    cov = sigma2 * np.linalg.inv(Phi.T @ Phi)
    return ParametricModel("arx", theta, cov, sigma2, eps, na, nb, nk, dt)


def _oe_predict(theta: np.ndarray, u: np.ndarray, nb: int, nk: int) -> tuple[np.ndarray, np.ndarray,
                                                                           np.ndarray]:
    b = np.concatenate([np.zeros(nk), theta[:nb]])
    f = np.concatenate([[1.0], theta[nb:]])
    return ssig.lfilter(b, f, u), b, f


def oe(u: np.ndarray, y: np.ndarray, nb: int, nf: int, nk: int = 1, dt: float = 1.0,
       theta0: np.ndarray | None = None, max_nfev: int = 2000) -> ParametricModel:
    """Output-error fit by Levenberg-Marquardt on the simulation error (zero initial state).

    Jacobian of the prediction ``yhat = q^-nk B/F u``::

        d yhat / d b_i = q^-(nk+i) / F  u,     d yhat / d f_j = -q^-j / F  yhat

    Start: ARX(nf, nb, nk) estimate unless ``theta0`` is given. The returned covariance is
    the asymptotic ``sigma^2 (J^T J)^-1`` at the optimum (white output noise assumption).
    """
    u, y = _check(u, y)
    if nb < 1 or nf < 1 or nk < 0:
        raise ValueError("need nb >= 1, nf >= 1, nk >= 0")
    if theta0 is None:
        a = arx(u, y, nf, nb, nk, dt)
        theta0 = np.concatenate([a.theta[nf:], a.theta[:nf]])

    def resid(th: np.ndarray) -> np.ndarray:
        return y - _oe_predict(th, u, nb, nk)[0]

    def jac(th: np.ndarray) -> np.ndarray:
        yh, _, f = _oe_predict(th, u, nb, nk)
        cols = [ssig.lfilter(np.concatenate([np.zeros(nk + i), [1.0]]), f, u) for i in range(nb)]
        cols += [-ssig.lfilter(np.concatenate([np.zeros(j), [1.0]]), f, yh)
                 for j in range(1, nf + 1)]
        return -np.column_stack(cols)

    res = sopt.least_squares(resid, np.asarray(theta0, float), jac=jac, method="lm",
                             xtol=1e-15, ftol=1e-15, gtol=1e-15, max_nfev=max_nfev)
    J = jac(res.x)
    eps = resid(res.x)
    d = nb + nf
    sigma2 = float(eps @ eps / (y.size - d))
    cov = sigma2 * np.linalg.inv(J.T @ J)
    return ParametricModel("oe", res.x, cov, sigma2, eps, nf, nb, nk, dt)


@dataclass(frozen=True)
class ResidualTest:
    """Chi-square residual test: reject when ``p_value < alpha``."""

    statistic: float
    dof: int
    p_value: float
    alpha: float

    @property
    def reject(self) -> bool:
        return self.p_value < self.alpha


def _xcorr(a: np.ndarray, b: np.ndarray, lags: np.ndarray) -> np.ndarray:
    """``r_ab(tau) = (1/N) sum_t a_t b_{t-tau}`` for ``tau >= 0``."""
    N = a.size
    return np.array([a[k:] @ b[:N - k] / N for k in lags])


def whiteness_test(residuals: np.ndarray, max_lag: int = 20, alpha: float = 0.05) -> ResidualTest:
    """Box-Pierce test: ``Q = N sum_{tau=1}^{M} (r(tau)/r(0))^2 ~ chi^2(M)`` under whiteness."""
    e = np.asarray(residuals, float).ravel()
    r = _xcorr(e, e, np.arange(max_lag + 1))
    q = float(e.size * np.sum((r[1:] / r[0]) ** 2))
    return ResidualTest(q, max_lag, float(sst.chi2.sf(q, max_lag)), alpha)


def independence_test(residuals: np.ndarray, u: np.ndarray, max_lag: int = 20,
                      alpha: float = 0.05) -> ResidualTest:
    """Cross-correlation test of residuals against past inputs.

    ``r = [r_eu(0), ..., r_eu(M-1)]``. If ``e`` is white with variance ``r_e(0)`` and
    independent of the stationary input, ``sqrt(N) r ~ N(0, r_e(0) R_u)`` with ``R_u`` the
    Toeplitz input autocovariance, so ``N r^T (r_e(0) R_u)^-1 r ~ chi^2(M)``.
    The residuals must align with the last ``len(residuals)`` input samples.
    """
    e = np.asarray(residuals, float).ravel()
    uu = np.asarray(u, float).ravel()[-e.size:]
    N = e.size
    lags = np.arange(max_lag)
    r = _xcorr(e, uu, lags)
    ru = _xcorr(uu, uu, lags)
    Ru = ru[np.abs(lags[:, None] - lags[None, :])]
    re0 = e @ e / N
    stat = float(N * r @ np.linalg.solve(re0 * Ru, r))
    return ResidualTest(stat, max_lag, float(sst.chi2.sf(stat, max_lag)), alpha)


@dataclass(frozen=True)
class FRFEstimate:
    """Nonparametric frequency response: ``omega`` rad/s, complex ``H``, coherence ``0..1``."""

    omega: np.ndarray
    H: np.ndarray
    coherence: np.ndarray


def frf_estimate(u: np.ndarray, y: np.ndarray, dt: float, nperseg: int,
                 window: str = "hann", noverlap: int | None = None) -> FRFEstimate:
    """H1 estimate ``S_uy / S_uu`` from Welch-averaged cross/auto spectra (SciPy).

    No detrending (the caller removes trim values). ``scipy.signal.csd(u, y)`` averages
    ``conj(U) Y``, so the ratio is the input-to-output response. Bins where ``S_uu`` is
    below ``1e-12 max(S_uu)`` (not excited) are returned as ``nan``.
    """
    u, y = _check(u, y)
    kw = dict(fs=1.0 / dt, window=window, nperseg=nperseg, noverlap=noverlap, detrend=False)
    f, Suu = ssig.welch(u, **kw)
    _, Syy = ssig.welch(y, **kw)
    _, Suy = ssig.csd(u, y, **kw)
    excited = Suu > 1e-12 * np.max(Suu)
    H = np.full(Suu.shape, np.nan + 0j)
    H[excited] = Suy[excited] / Suu[excited]
    coh = np.full(Suu.shape, np.nan)
    good = excited & (Syy > 0)
    coh[good] = np.abs(Suy[good]) ** 2 / (Suu[good] * Syy[good])
    return FRFEstimate(2.0 * np.pi * f, H, coh)
