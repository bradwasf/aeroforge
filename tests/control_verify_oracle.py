"""Independent oracles for the control verification tests (tests/verify_control_*.py).

Written by the verification reviewer from first principles; nothing here calls
``aeroforge.control`` or python-control's frequency evaluation / margin code.

Crossover oracle (grid-free)
----------------------------
For a SISO continuous loop ``L(s) = C (sI - A)^-1 B + D``:

* **Gain crossings** ``|L(jw)| = 1`` are the imaginary-axis zeros of
  ``Phi(s) = 1 - L(-s) L(s)`` (for real-coefficient ``L``, ``L(-jw) = conj L(jw)``).
  ``L(-s)`` has realisation ``(-A, B, -C, D)``; the series product ``L(-s) L(s)`` has
  ``Ap = [[A, 0], [B C, -A]]``, ``Bp = [B; B D]``, ``Cp = [D C, -C]``, ``Dp = D^2``; the zeros of
  ``Phi = (Ap, Bp, -Cp, 1 - D^2)`` are ``eig(Ap + Bp Cp / (1 - D^2))`` (needs ``|D| != 1``).
  This is the Hamiltonian test of Boyd, Balakrishnan & Kabamba (1989) written for SISO.
* **Real-axis crossings** ``Im L(jw) = 0`` are the imaginary-axis invariant zeros of
  ``Psi(s) = L(s) - L(-s)`` (realisation ``blkdiag(A, -A)``, ``[B; B]``, ``[C, C]``, ``0``),
  computed as finite generalised eigenvalues of the Rosenbrock pencil.

Every candidate is then *verified* and refined by a sign change of ``|L| - 1`` (or ``Im L``)
in a small bracket around it, so spurious pencil eigenvalues (e.g. from an imaginary-axis
pole of ``L``, which ``Psi`` sees as a pole/zero pair) are discarded.

Discrete loops are mapped exactly to continuous ones by the Cayley (bilinear, no
pre-warping) transform ``z = (1 + s)/(1 - s)``:  ``Ac = (A + I)^-1 (A - I)``,
``Bc = sqrt(2) (A + I)^-1 B``, ``Cc = sqrt(2) C (A + I)^-1``, ``Dc = D - C (A + I)^-1 B``.
The unit circle ``z = e^{j theta}`` maps to ``s = j tan(theta/2)``, so
``w = 2 atan(nu) / dt``. ``z = -1`` (Nyquist) maps to ``s = inf`` and is checked directly.
(The realisation identity is checked numerically in the tests, not assumed.)
"""

from __future__ import annotations

import numpy as np
import scipy.linalg as sla
import scipy.optimize as sopt


def evaluate(A, B, C, D, pts: np.ndarray) -> np.ndarray:
    """``C (pI - A)^-1 B + D`` at each complex point (dense LU solve, NumPy)."""
    A, B, C, D = (np.atleast_2d(np.asarray(x, float)) for x in (A, B, C, D))
    n = A.shape[0]
    out = np.empty(np.size(pts), complex)
    for k, p in enumerate(np.ravel(pts)):
        if n == 0:
            out[k] = D[0, 0]
            continue
        out[k] = (C @ np.linalg.solve(p * np.eye(n) - A, B))[0, 0] + D[0, 0]
    return out


def cayley(A, B, C, D):
    """Exact discrete -> continuous map ``z = (1 + s)/(1 - s)`` (see module docstring)."""
    A, B, C, D = (np.atleast_2d(np.asarray(x, float)) for x in (A, B, C, D))
    n = A.shape[0]
    M = np.linalg.inv(A + np.eye(n))
    return M @ (A - np.eye(n)), np.sqrt(2.0) * M @ B, np.sqrt(2.0) * C @ M, D - C @ M @ B


def _imag_axis(vals: np.ndarray, rel: float) -> np.ndarray:
    vals = vals[np.isfinite(vals)]
    keep = np.abs(vals.real) <= rel * np.maximum(np.abs(vals), 1e-300)
    nu = np.abs(vals[keep].imag)
    return np.unique(np.round(nu[nu > 0], 14))


def _gain_candidates(A, B, C, D) -> np.ndarray:
    d = float(D[0, 0])
    if abs(abs(d) - 1.0) < 1e-12:
        raise ValueError("|D| = 1: Phi has no proper inverse")
    n = A.shape[0]
    Ap = np.block([[A, np.zeros((n, n))], [B @ C, -A]])
    Bp = np.vstack([B, B * d])
    Cp = np.hstack([d * C, -C])
    return _imag_axis(np.linalg.eigvals(Ap + Bp @ Cp / (1.0 - d * d)), 1e-5)


def _real_candidates(A, B, C) -> np.ndarray:
    n = A.shape[0]
    Az = sla.block_diag(A, -A)
    Bz = np.vstack([B, B])
    Cz = np.hstack([C, C])
    M = np.block([[Az, Bz], [Cz, np.zeros((1, 1))]])
    N = sla.block_diag(np.eye(2 * n), np.zeros((1, 1)))
    vals = sla.eigvals(M, N)
    return _imag_axis(vals, 1e-5)


def _refine(f, x: float, rel: float = 1e-4) -> float | None:
    """Brent root of ``f`` in ``[x(1-rel), x(1+rel)]`` if it changes sign there, else None."""
    for r in (rel, 1e-6, 1e-8):
        a, b = x * (1 - r), x * (1 + r)
        fa, fb = f(a), f(b)
        if np.isfinite(fa) and np.isfinite(fb) and fa * fb < 0:
            return float(sopt.brentq(f, a, b, xtol=1e-15 * x, rtol=4 * np.finfo(float).eps))
    return None


def crossings(A, B, C, D, dt: float | None = None) -> dict[str, np.ndarray]:
    """Gain crossings and negative-real-axis crossings of a SISO loop, rad/s.

    Returns ``{"gc": w_gc, "pc": w_pc}`` (sorted). For ``dt`` set, ``(A, B, C, D)`` is a
    discrete realisation and ``w`` is in ``(0, pi/dt]``.
    """
    A, B, C, D = (np.atleast_2d(np.asarray(x, float)) for x in (A, B, C, D))
    Ac, Bc, Cc, Dc = cayley(A, B, C, D) if dt else (A, B, C, D)

    def to_w(nu):
        return 2.0 * np.arctan(nu) / dt if dt else nu

    def Lnu(nu):
        return evaluate(Ac, Bc, Cc, Dc, np.array([1j * nu]))[0]

    gc = []
    for nu in _gain_candidates(Ac, Bc, Cc, Dc):
        r = _refine(lambda x: abs(Lnu(x)) - 1.0, nu)
        if r is not None:
            gc.append(to_w(r))
    pc = []
    for nu in _real_candidates(Ac, Bc, Cc):
        r = _refine(lambda x: Lnu(x).imag, nu)
        if r is not None and np.isfinite(Lnu(r)) and Lnu(r).real < 0 and abs(Lnu(r)) < 1e12:
            pc.append(to_w(r))
    # Endpoints: w = 0 (L(0) or L(1)) and, for discrete loops, Nyquist (z = -1).
    ends = [(0.0, 1.0 + 0j if dt else 0j)] + ([(np.pi / dt, -1.0 + 0j)] if dt else [])
    for w_end, p in ends:
        with np.errstate(all="ignore"):
            try:
                v = evaluate(A, B, C, D, np.array([p]))[0]
            except np.linalg.LinAlgError:  # pole exactly at the endpoint
                continue
        if np.isfinite(v) and abs(v) < 1e12 and abs(v.imag) <= 1e-12 * max(abs(v), 1.0) \
                and v.real < 0:
            pc.append(w_end)
    # Continuous loops: w -> inf, where L -> D; D < 0 is a phase crossing (GM -1/D: a
    # closed-loop pole passes through infinity at that gain).
    if not dt and D[0, 0] < 0:
        pc.append(np.inf)
    return {"gc": np.sort(np.array(gc)), "pc": np.sort(np.array(pc))}


def loop_value(A, B, C, D, w: np.ndarray, dt: float | None = None) -> np.ndarray:
    w = np.asarray(w, float)
    out = np.empty(w.shape, complex)
    inf = np.isinf(w)
    out[~inf] = evaluate(A, B, C, D, np.exp(1j * w[~inf] * dt) if dt else 1j * w[~inf])
    out[inf] = complex(np.atleast_2d(np.asarray(D, float))[0, 0])  # L(inf) = D
    return out


def classical_margins(A, B, C, D, dt: float | None = None) -> dict[str, float]:
    """Smallest-|PM| crossover and closest-to-1 GM, same reporting rule as documented."""
    cr = crossings(A, B, C, D, dt)
    out = {"pm_deg": np.inf, "w_gc": np.nan, "gm": np.inf, "w_pc": np.nan}
    if cr["gc"].size:
        pms = np.degrees(np.angle(loop_value(A, B, C, D, cr["gc"], dt))) + 180.0
        pms = (pms + 180.0) % 360.0 - 180.0
        j = int(np.argmin(np.abs(pms)))
        out["pm_deg"], out["w_gc"] = float(pms[j]), float(cr["gc"][j])
    if cr["pc"].size:
        gms = 1.0 / np.abs(loop_value(A, B, C, D, cr["pc"], dt))
        i = int(np.argmin(np.abs(np.log(gms))))
        out["gm"], out["w_pc"] = float(gms[i]), float(cr["pc"][i])
    return out


def zoh(A, B, h: float):
    """Zero-order-hold discretisation by the Van Loan block exponential (SciPy expm)."""
    A, B = np.atleast_2d(A), np.atleast_2d(B)
    n, m = B.shape
    M = np.zeros((n + m, n + m))
    M[:n, :n], M[:n, n:] = A, B
    E = sla.expm(M * h)
    return E[:n, :n], E[:n, n:]
