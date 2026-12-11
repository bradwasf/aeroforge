"""Independent high-precision oracle for the re-check of the Dryden discretisation (D1 fix).

Run from the repository root (mpmath only; not a project dependency):

    uv run --no-project --with mpmath==1.3.0 python validation/scripts/recheck_dryden_oracle.py

Writes ``crates/aeroforge-atmos/tests/data/recheck_dryden_reference.rs`` (Rust literals consumed
by ``tests/verify_recheck_discretisation.rs`` and ``tests/verify_recheck_statistics.rs``) and
prints a summary. Exit status 0 on success, 1 if any internal oracle cross-check fails.

Method (deliberately different from the implementation's Taylor series + doubling):

* ``Phi = expm(A dt)`` with mpmath at 150 and 200 significant digits (results must agree to
  1e-30 relative).
* ``Qd = P - Phi P Phi^T`` at that precision, where the cancellation (at most ~100 digits for the
  smallest entries at dt/T = 1e-12) is absorbed; cross-checked against Van Loan's block
  exponential ``expm([[-A, Q], [0, A^T]] dt) = [[., F12], [0, F22]]``, ``Qd = F22^T F12``, wherever
  its own cancellation (e^{+A dt} times e^{-A dt}) is affordable (max |A_ii dt| <= 100).
* ``P`` (stationary covariance) by solving ``A P + P A^T + Q = 0`` with a Kronecker-product LU.
* u channel additionally against the closed forms ``expm1(-r)``, ``-expm1(-2r)``, ``1``.
* The documented realisation (turbulence.rs ``first_order``/``second_order``) is checked against
  the MIL-F-8785C spectra by evaluating ``|C (i w I - A)^-1 B|^2 / pi`` at several frequencies.
* Physical stationary sigmas by quadrature of the specification's spatial PSDs, and reference
  autocovariances R(xi) = int_0^inf Phi(Omega) cos(Omega xi) dOmega by mpmath ``quadosc``; both
  cross-checked against the state-space value ``C expm(A tau) P C^T``.
* Rigorous Taylor-truncation bounds (normwise, analytic; entrywise, by an absolute-value
  majorant propagated through the doublings), see ``truncation_bound``.

The state-space matrices below are built with the same IEEE double operations as the documented
realisation (turbulence.rs module docs), so the Rust test can feed the identical f64 matrices to
the implementation; every reference value is computed from those exact binary values.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import mpmath as mp

S3 = math.sqrt(3.0)
OUT = Path("crates/aeroforge-atmos/tests/data/recheck_dryden_reference.rs")
FAILURES: list[str] = []


def check(ok: bool, msg: str) -> None:
    if not ok:
        FAILURES.append(msg)
        print("FAIL:", msg)


# ---------------------------------------------------------------- realisation (f64 matrices)
def channel(kind: str, r: float, r_r: float = 0.0):
    """(A*dt, Q*dt, C) as f64 nested lists, sigma = 1 and rate gain = 1."""
    c1, c2 = 1.0 - S3, S3
    if kind == "u":
        return [[-r]], [[2.0 * r]], [[1.0]]
    if kind == "vw":
        return [[-r, r], [0.0, -r]], [[0.0, 0.0], [0.0, r]], [[c1, c2]]
    if kind == "rate":
        if r_r <= r:  # zeta regime
            a = [[-r, r, 0.0], [0.0, -r, 0.0], [(1.0 - S3) * r_r, S3 * r_r, -r_r]]
            q = [[0.0, 0.0, 0.0], [0.0, r, 0.0], [0.0, 0.0, 0.0]]
            c = [[c1, c2, 0.0], [c1, c2, -1.0]]
        else:  # e = y - zeta regime
            a = [[-r, r, 0.0], [0.0, -r, 0.0], [(S3 - 1.0) * r, (1.0 - 2.0 * S3) * r, -r_r]]
            q = [[0.0, 0.0, 0.0], [0.0, r, S3 * r], [0.0, S3 * r, 3.0 * r]]
            c = [[c1, c2, 0.0], [0.0, 0.0, 1.0]]
        return a, q, c
    raise ValueError(kind)


def M(rows) -> mp.matrix:
    return mp.matrix([[mp.mpf(x) for x in row] for row in rows])


def lyap(a: mp.matrix, q: mp.matrix) -> mp.matrix:
    n = a.rows
    k = mp.zeros(n * n, n * n)
    for i in range(n):
        for j in range(n):
            for m in range(n):
                # (A P + P A^T)_{ij} = sum_m A_im P_mj + P_im A_jm
                k[i * n + j, m * n + j] += a[i, m]
                k[i * n + j, i * n + m] += a[j, m]
    rhs = mp.matrix([-q[i, j] for i in range(n) for j in range(n)])
    sol = mp.lu_solve(k, rhs)
    p = mp.zeros(n, n)
    for i in range(n):
        for j in range(n):
            p[i, j] = sol[i * n + j]
    return (p + p.T) / 2


def van_loan(a: mp.matrix, q: mp.matrix) -> tuple[mp.matrix, mp.matrix]:
    n = a.rows
    big = mp.zeros(2 * n, 2 * n)
    for i in range(n):
        for j in range(n):
            big[i, j] = -a[i, j]
            big[i, n + j] = q[i, j]
            big[n + i, n + j] = a[j, i]
    e = mp.expm(big)
    f12 = mp.matrix([[e[i, n + j] for j in range(n)] for i in range(n)])
    f22 = mp.matrix([[e[n + i, n + j] for j in range(n)] for i in range(n)])
    phi = f22.T
    qd = f22.T * f12
    return phi, (qd + qd.T) / 2


def lyap_diff(a: mp.matrix, q: mp.matrix) -> tuple[mp.matrix, mp.matrix, mp.matrix]:
    """(D, Qd, P) with Phi = expm(A), P from the continuous Lyapunov equation, Qd = P - Phi P Phi^T.

    Exact identity; the subtraction cancels about log10(||P|| / Qd_ii) digits, which the working
    precision (150 / 200 digits) absorbs with a wide margin (checked by comparing the two).
    """
    n = a.rows
    phi = mp.expm(a)
    p = lyap(a, q)
    qd = p - phi * p * phi.T
    return phi - mp.eye(n), (qd + qd.T) / 2, p


def reference(a_f, q_f, c_f, lags_r: list[float]):
    """Reference D, Qd, P, output variances and output autocovariances at lag k (k*r ~ lags_r)."""
    res = {}
    for dps in (150, 200):
        mp.mp.dps = dps
        a, q, c = M(a_f), M(q_f), M(c_f)
        res[dps] = (*lyap_diff(a, q), a, c)
    mp.mp.dps = 150
    d1, qd1, p1, a, c = res[150]
    d2, qd2, p2, _, _ = res[200]
    n = a.rows
    # 150 vs 200 digits: the references must be stable far below f64 resolution.
    for name, x1, x2 in (("D", d1, d2), ("Qd", qd1, qd2), ("P", p1, p2)):
        for i in range(n):
            for j in range(n):
                scale = abs(x2[i, j]) if name == "D" else mp.sqrt(abs(x2[i, i] * x2[j, j]))
                if scale == 0:
                    check(x1[i, j] == 0, f"{name} structural zero differs")
                    continue
                err = abs(x1[i, j] - x2[i, j]) / scale
                check(
                    err < mp.mpf("1e-30"), f"{name}[{i},{j}] 150 vs 200 digits: {mp.nstr(err, 3)}"
                )
    # Second, independent method for Qd: Van Loan's block exponential. It cancels about
    # 2*max|A_ii|/ln(10) digits (e^{+A} times e^{-A}), so it is used only where that loss is
    # below 90 digits at 200-digit precision; beyond, Phi < e^{-100} and Qd = P to < 1e-80.
    mp.mp.dps = 200
    big = max(abs(a_f[i][i]) for i in range(n))
    if big <= 100:
        _, qd_vl = van_loan(M(a_f), M(q_f))
        for i in range(n):
            for j in range(n):
                scale = mp.sqrt(abs(qd2[i, i] * qd2[j, j]))
                if scale == 0:
                    continue
                err = abs(qd_vl[i, j] - qd2[i, j]) / scale
                check(
                    err < mp.mpf("1e-30"),
                    f"Qd Van Loan vs Lyapunov difference [{i},{j}]: {mp.nstr(err, 3)}",
                )
    mp.mp.dps = 150
    var = [(c[k, :] * p1 * c[k, :].T)[0] for k in range(c.rows)]
    lags = []
    for lr in lags_r:
        r0 = abs(a_f[0][0])
        k = max(1, round(lr / r0))
        ek = mp.expm(a * k)
        lags.append((k, [(c[o, :] * ek * p1 * c[o, :].T)[0] for o in range(c.rows)]))
    return d1, qd1, p1, var, lags


# ---------------------------------------------------------------- truncation bound (rigorous)
def truncation_bound(a_f, q_f, terms: int = 18, theta: float = 0.125):
    """Entrywise bound on the Taylor truncation error of D(dt) and Qd(dt).

    At the sub-step h = dt/2^s (||A h||_1 <= theta) the omitted tails are bounded entrywise by
    the absolute-value majorants  sum_{k>terms} |Ah|^k/k!  and  sum_{k>=terms} L+^k(|Qh|)/(k+1)!,
    L+(X) = |Ah| X + X |Ah|^T, evaluated to k = 80 plus a geometric remainder (ratio <= 2 theta/
    (terms+1)). The doubling recursions are exact linear maps of the sub-step quantities, so
      |Qd error(dt)| <= sum_{m < 2^s} |Phi_h|^m E_Q (|Phi_h|^m)^T   (E_Q the Qd tail bound),
      |D error(dt)|  <= (|Phi_h| + E_D)^(2^s) - |Phi_h|^(2^s)        (E_D the D tail bound),
    where |Phi_h| is replaced by its entrywise upper bound |I + D_h| + E_D. Returns the maxima of
    the bounds relative to sqrt(Qd_ii Qd_jj) and to the row scale of D.
    """
    mp.mp.dps = 80
    a, q = M(a_f), M(q_f)
    n = a.rows
    norm1 = max(sum(abs(a[i, j]) for i in range(n)) for j in range(n))
    s = 0
    while norm1 * mp.mpf(2) ** (-s) > theta:
        s += 1
    ah = a * mp.mpf(2) ** (-s)
    qh = q * mp.mpf(2) ** (-s)
    abs_ah = mp.matrix([[abs(ah[i, j]) for j in range(n)] for i in range(n)])
    # D tail
    term = mp.eye(n)
    d_tail = mp.zeros(n, n)
    for k in range(1, 81):
        term = term * abs_ah / k
        if k > terms:
            d_tail += term
    # Qd tail
    tq = mp.matrix([[abs(qh[i, j]) for j in range(n)] for i in range(n)])
    q_tail = mp.zeros(n, n)
    for k in range(1, 81):
        tq = (abs_ah * tq + tq * abs_ah.T) / (k + 1)
        if k >= terms:
            q_tail += tq
    # geometric remainder beyond k = 80 (ratio of successive terms <= 2*theta/81 < 1/300)
    d_tail += term * mp.mpf(2)
    q_tail += tq * mp.mpf(2)
    phi_h = mp.expm(ah)
    abs_phi = mp.matrix([[abs(phi_h[i, j]) + d_tail[i, j] for j in range(n)] for i in range(n)])
    # Qd: sum_{m<2^s} |Phi|^m E |Phi|^mT by doubling: B <- B + P B P^T, P <- P^2.
    b = q_tail.copy()
    pw = abs_phi.copy()
    for _ in range(s):
        b = b + pw * b * pw.T
        pw = pw * pw
    # D: (|Phi|+E)^(2^s) - |Phi|^(2^s), |Phi| here without the tail.
    abs_phi0 = mp.matrix([[abs(phi_h[i, j]) for j in range(n)] for i in range(n)])
    x, y = abs_phi.copy(), abs_phi0.copy()
    for _ in range(s):
        x, y = x * x, y * y
    # with s = 0 there is no doubling and the tail bound applies directly (the difference above
    # would cancel below the 80-digit working precision)
    d_err = d_tail if s == 0 else x - y
    mp.mp.dps = 150
    d_ref, qd, _ = lyap_diff(M(a_f), M(q_f))
    rel_q = max(
        b[i, j] / mp.sqrt(qd[i, i] * qd[j, j])
        for i in range(n)
        for j in range(n)
        if qd[i, i] * qd[j, j] > 0
    )
    rel_d = mp.mpf(0)
    for i in range(n):
        row = max(abs(d_ref[i, j]) for j in range(n))
        for j in range(n):
            if row > 0:
                rel_d = max(rel_d, d_err[i, j] / row)
    # normwise analytic bound at the sub-step (module docs of the re-check):
    # ||L(X)||_1 <= (||Ah||_1 + ||Ah^T||_1) ||X||_1 = (th1 + thinf) ||X||_1; note thinf may exceed
    # theta (the implementation only bounds th1), so the Qd series ratio is th1 + thinf, not 2 theta.
    th1 = max(sum(abs(ah[i, j]) for i in range(n)) for j in range(n))
    thinf = max(sum(abs(ah[i, j]) for j in range(n)) for i in range(n))
    lq = th1 + thinf
    norm_d = (
        th1**terms
        / mp.factorial(terms + 1)
        / (1 - th1 / (terms + 2))
        / (1 - (mp.e**th1 - 1 - th1) / th1)
    )
    norm_q = (
        lq**terms
        / mp.factorial(terms + 1)
        / (1 - lq / (terms + 2))
        / (1 - (mp.e**lq - 1 - lq) / lq)
    )
    return s, rel_q, rel_d, norm_d, norm_q, lq / (2 * th1)


# ---------------------------------------------------------------- realisation vs MIL-F-8785C PSD
def check_realisation() -> None:
    mp.mp.dps = 40
    for rho in (mp.mpf("1e-6"), mp.mpf("0.3"), mp.mpf(1), mp.mpf("3.7"), mp.mpf("1e6")):
        rr = float(1 / rho)
        for kind in ("vw", "rate"):
            a_f, q_f, c_f = channel(kind, 1.0, rr)
            a, q, c = M(a_f), M(q_f), M(c_f)
            n = a.rows
            # continuous-time with T = 1: Q = B B^T; take B from the documented B (rank 1).
            if kind == "vw" or rr <= 1.0:
                b = mp.matrix([0, 1] + ([0] if n == 3 else []))
            else:
                b = mp.matrix([0, 1, mp.sqrt(3)])
            # B B^T must equal the Q used (up to the f64 rounding of sqrt(3))
            bb = b * b.T
            for i in range(n):
                for j in range(n):
                    check(abs(bb[i, j] - q[i, j]) < 1e-15, f"B B^T != Q ({kind}, rho={rho})")
            for w in (mp.mpf("0.01"), mp.mpf("0.3"), mp.mpf(1), mp.mpf(3), mp.mpf(100)):
                h = c * mp.inverse(1j * w * mp.eye(n) - a) * b
                spec_y = abs(h[0]) ** 2 / mp.pi
                ref_y = (1 + 3 * w**2) / (1 + w**2) ** 2 / mp.pi
                check(abs(spec_y / ref_y - 1) < 1e-14, f"y PSD at w={w}: {spec_y} vs {ref_y}")
                if kind == "rate":
                    # rate (scaled) = T_r s/(1 + T_r s) y with T_r = rho (T = 1)
                    spec_r = abs(h[1]) ** 2 / mp.pi
                    ref_r = rho**2 * w**2 / (1 + rho**2 * w**2) * ref_y
                    check(abs(spec_r / ref_r - 1) < 1e-14, f"rate PSD rho={rho} w={w}")
    print("realisation vs MIL-F-8785C spectral shapes: checked at 5 x 5 (rho, w) points")


# ---------------------------------------------------------------- physical spectra
def spectra(sig, length, b):
    su, sv, sw = (mp.mpf(x) for x in sig)
    lu, lv, lw = (mp.mpf(x) for x in length)
    b = mp.mpf(b)
    pi = mp.pi

    def phi_u(om):
        return su**2 * 2 * lu / pi / (1 + (lu * om) ** 2)

    def phi_v(om):
        return sv**2 * lv / pi * (1 + 3 * (lv * om) ** 2) / (1 + (lv * om) ** 2) ** 2

    def phi_w(om):
        return sw**2 * lw / pi * (1 + 3 * (lw * om) ** 2) / (1 + (lw * om) ** 2) ** 2

    def phi_p(om):
        return (
            sw**2 / lw * mp.mpf("0.8") * mp.cbrt(pi * lw / (4 * b)) / (1 + (4 * b * om / pi) ** 2)
        )

    def phi_q(om):
        return om**2 / (1 + (4 * b * om / pi) ** 2) * phi_w(om)

    def phi_r(om):
        return om**2 / (1 + (3 * b * om / pi) ** 2) * phi_v(om)

    corners = sorted({1 / lu, 1 / lv, 1 / lw, pi / (4 * b), pi / (3 * b)})
    return [phi_u, phi_v, phi_w, phi_p, phi_q, phi_r], corners


def integrate(f, corners):
    pts = [mp.mpf(0)]
    for c in corners:
        pts += [c / 1000, c / 30, c, c * 30, c * 1000]
    pts = [*sorted(set(pts)), mp.inf]
    return mp.quad(f, pts, maxdegree=10)


def sigmas(sig, length, b):
    mp.mp.dps = 30
    fs, corners = spectra(sig, length, b)
    out = []
    for f in fs:
        v1 = integrate(f, corners)
        # second route: substitution Omega = e^t over the real line
        v2 = mp.quad(
            lambda t, f=f: f(mp.e**t) * mp.e**t, [-mp.inf] + [mp.log(c) for c in corners] + [mp.inf]
        )
        check(abs(v1 / v2 - 1) < 1e-15, f"sigma quadrature routes disagree: {v1} vs {v2}")
        out.append(mp.sqrt(v1))
    return out


def autocov(sig, length, b, xis):
    """R(xi) by the Fourier cosine transform of the one-sided spatial PSD (quadosc)."""
    mp.mp.dps = 25
    fs, corners = spectra(sig, length, b)
    res = []
    for f in fs:
        row = []
        for xi in xis:
            xi = mp.mpf(xi)
            if xi == 0:
                row.append(integrate(f, corners))
            else:
                row.append(
                    mp.quadosc(
                        lambda om, f=f, xi=xi: f(om) * mp.cos(om * xi), [0, mp.inf], omega=xi
                    )
                )
        res.append(row)
    return res


def autocov_state_space(sig, length, b, xis):
    """Same R(xi) from the documented realisation (continuous, spatial units), for cross-check."""
    mp.mp.dps = 30
    pi = mp.pi
    su, sv, sw = (mp.mpf(x) for x in sig)
    lu, lv, lw = (mp.mpf(x) for x in length)
    b = mp.mpf(b)
    out = []

    def acov(a, q, cvec, xi):
        p = lyap(a, q)
        return (cvec * mp.expm(a * xi) * p * cvec.T)[0]

    c1, c2 = 1 - mp.sqrt(3), mp.sqrt(3)
    # u: dx = -x/L dxi + sqrt(2/L) dW (spatial "time"), y = su x
    out.append(
        [acov(mp.matrix([[-1 / lu]]), mp.matrix([[2 / lu]]), mp.matrix([[su]]), xi) for xi in xis]
    )
    for s, ll in ((sv, lv), (sw, lw)):
        a = mp.matrix([[-1 / ll, 1 / ll], [0, -1 / ll]])
        q = mp.matrix([[0, 0], [0, 1 / ll]])
        out.append([acov(a, q, mp.matrix([[s * c1, s * c2]]), xi) for xi in xis])
    lp = 4 * b / pi
    sp2 = sw**2 / lw * mp.mpf("0.8") * mp.cbrt(pi * lw / (4 * b)) * pi**2 / (8 * b)
    out.append(
        [
            acov(mp.matrix([[-1 / lp]]), mp.matrix([[2 / lp]]), mp.matrix([[mp.sqrt(sp2)]]), xi)
            for xi in xis
        ]
    )
    # q = d/dxi of (w low-passed by lq):  zeta-form state space, spatial units
    for s, ll, lr, sign in ((sw, lw, 4 * b / pi, 1), (sv, lv, 3 * b / pi, -1)):
        a = mp.matrix([[-1 / ll, 1 / ll, 0], [0, -1 / ll, 0], [c1 / lr, c2 / lr, -1 / lr]])
        q = mp.matrix([[0, 0, 0], [0, 1 / ll, 0], [0, 0, 0]])
        cvec = mp.matrix([[s * c1 / lr * sign, s * c2 / lr * sign, -s / lr * sign]])
        out.append([acov(a, q, cvec, xi) for xi in xis])
    return out


# ---------------------------------------------------------------- emit Rust
def lit(x) -> str:
    f = float(x)
    if f == 0.0:
        return "0.0"
    s = repr(f)
    if "e" not in s and "." not in s:
        s += ".0"
    return s


def flat(m, n) -> str:
    return "&[" + ", ".join(lit(m[i, j]) for i in range(n) for j in range(n)) + "]"


def flat_rows(rows) -> str:
    return "&[" + ", ".join(lit(x) for row in rows for x in row) + "]"


def main() -> int:
    check_realisation()
    cases = []
    r_list = [1e-12, 1e-8, 1e-5, 1e-3, 0.1, 1.0, 10.0, 100.0, 1e6]
    for kind in ("u", "vw"):
        for r in r_list:
            cases.append((kind, r, 0.0))
    rho_list = [
        1.3e-10,
        1e-6,
        1e-2,
        0.5,
        1.0 - 2.0**-40,
        1.0,
        1.0 + 2.0**-40,
        2.0,
        1e2,
        1e6,
        1.3e10,
    ]
    for r in [1e-12, 1e-8, 1e-4, 1e-2, 1.0, 1e2, 1e6]:
        for rho in rho_list:
            r_r = r / rho
            # domain: r_r = (pi/4 or pi/3) * V dt / b with V dt / b in [1e-12, 1e6]
            if not (math.pi / 4 * 1e-12 <= r_r <= math.pi / 3 * 1e6):
                continue
            cases.append(("rate", r, r_r))
    lines = [
        "// @generated by validation/scripts/recheck_dryden_oracle.py — do not edit.",
        "// Reference values: mpmath 1.3.0, 150 digits (stable to < 1e-30 against 200 digits).",
        "#[allow(dead_code)]",
        "pub struct RefCase {",
        "    pub kind: &'static str,",
        "    pub r: f64,",
        "    pub r_r: f64,",
        "    pub n: usize,",
        "    pub a_dt: &'static [f64],",
        "    pub q_dt: &'static [f64],",
        "    pub c: &'static [f64],",
        "    pub d: &'static [f64],",
        "    pub qd: &'static [f64],",
        "    pub p: &'static [f64],",
        "    pub var: &'static [f64],",
        "    pub lags: &'static [(u64, &'static [f64])],",
        "    pub trunc_rel_q: f64,",
        "    pub trunc_rel_d: f64,",
        "}",
        "",
        "pub const CASES: &[RefCase] = &[",
    ]
    worst_q = worst_d = mp.mpf(0)
    worst_norm = mp.mpf(0)
    worst_ratio = mp.mpf(0)
    for kind, r, r_r in cases:
        a_f, q_f, c_f = channel(kind, r, r_r)
        n = len(a_f)
        d, qd, p, var, lags = reference(a_f, q_f, c_f, [0.5, 2.0])
        if kind == "u":  # closed forms
            mp.mp.dps = 150
            check(abs(d[0, 0] / mp.expm1(-mp.mpf(r)) - 1) < 1e-40, f"u D closed form r={r}")
            check(abs(qd[0, 0] / -mp.expm1(-2 * mp.mpf(r)) - 1) < 1e-40, f"u Qd closed form r={r}")
            check(abs(p[0, 0] - 1) < 1e-40, f"u P closed form r={r}")
        s, tq, td, nd, nq, ratio = truncation_bound(a_f, q_f)
        worst_q, worst_d = max(worst_q, tq), max(worst_d, td)
        worst_norm = max(worst_norm, nd, nq)
        worst_ratio = max(worst_ratio, ratio)
        lag_s = ", ".join(f"({k}, &[{', '.join(lit(x) for x in v)}])" for k, v in lags)
        lines += [
            "    RefCase {",
            f'        kind: "{kind}",',
            f"        r: {lit(r)},",
            f"        r_r: {lit(r_r)},",
            f"        n: {n},",
            f"        a_dt: {flat_rows(a_f)},",
            f"        q_dt: {flat_rows(q_f)},",
            f"        c: {flat_rows(c_f)},",
            f"        d: {flat(d, n)},",
            f"        qd: {flat(qd, n)},",
            f"        p: {flat(p, n)},",
            f"        var: &[{', '.join(lit(v) for v in var)}],",
            f"        lags: &[{lag_s}],",
            f"        trunc_rel_q: {lit(tq)},",
            f"        trunc_rel_d: {lit(td)},",
            "    },",
        ]
        print(
            f"{kind:4s} r={r:<9.3g} r_r={r_r:<10.3g} s={s:2d} trunc(Qd)={mp.nstr(tq, 3):>9s} trunc(D)={mp.nstr(td, 3):>9s}"
        )
    lines.append("];")
    print(
        f"{len(cases)} cases; worst entrywise truncation bound: Qd {mp.nstr(worst_q, 3)}, D {mp.nstr(worst_d, 3)}; "
        f"worst normwise sub-step bound {mp.nstr(worst_norm, 3)}; "
        f"max (||Ah||_1 + ||Ah||_inf) / (2 ||Ah||_1) = {mp.nstr(worst_ratio, 4)}"
    )

    # ---------------- physical sigmas (E4) and autocovariances (E5)
    b_q = math.pi * 100.0 / 4.0
    b_r = math.pi * 100.0 / 3.0
    sig_cfgs = [
        ("iso1750_b10", (1.0, 1.0, 1.0), (533.4, 533.4, 533.4), 10.0),
        ("aniso", (1.5, 2.0, 0.7), (300.0, 150.0, 60.0), 12.0),
        ("switch_q_lo", (1.0, 1.0, 1.0), (100.0, 100.0, 100.0), math.nextafter(b_q, 0.0)),
        ("switch_q_eq", (1.0, 1.0, 1.0), (100.0, 100.0, 100.0), b_q),
        ("switch_q_hi", (1.0, 1.0, 1.0), (100.0, 100.0, 100.0), math.nextafter(b_q, 1e9)),
        ("switch_r_lo", (1.0, 1.0, 1.0), (100.0, 100.0, 100.0), math.nextafter(b_r, 0.0)),
        ("switch_r_hi", (1.0, 1.0, 1.0), (100.0, 100.0, 100.0), math.nextafter(b_r, 1e9)),
        ("stiff_zeta", (1.0, 1.0, 1.0), (1e-3, 1e-3, 1e-3), 1e7),
        ("stiff_e", (1.0, 1.0, 1.0), (1e7, 1e7, 1e7), 1e-3),
    ]
    lines += ["", "pub const SIGMAS: &[(&str, [f64; 3], [f64; 3], f64, [f64; 6])] = &["]
    for name, sig, length, b in sig_cfgs:
        s6 = sigmas(sig, length, b)
        lines.append(
            f'    ("{name}", [{", ".join(lit(x) for x in sig)}], [{", ".join(lit(x) for x in length)}], '
            f"{lit(b)}, [{', '.join(lit(x) for x in s6)}]),"
        )
        print(f"sigma {name}: " + ", ".join(mp.nstr(x, 10) for x in s6))
    lines.append("];")

    acf_cfgs = [
        # name, sigma, L, b, V, dt, spatial lags (m)
        (
            "former_d1",
            (1.0, 1.0, 1.0),
            (533.4, 533.4, 533.4),
            10.0,
            12.0,
            1e-3,
            [0.0, 6.0, 12.0, 24.0],
        ),
        (
            "zeta_regime",
            (1.5, 2.0, 0.7),
            (10.0, 10.0, 10.0),
            40.0,
            50.0,
            0.01,
            [0.0, 5.0, 25.0, 50.0, 100.0],
        ),
        (
            "switch_lo",
            (1.0, 1.0, 1.0),
            (100.0, 100.0, 100.0),
            b_q * (1 - 1e-9),
            50.0,
            0.01,
            [0.0, 50.0, 100.0, 200.0],
        ),
        (
            "switch_hi",
            (1.0, 1.0, 1.0),
            (100.0, 100.0, 100.0),
            b_q * (1 + 1e-9),
            50.0,
            0.01,
            [0.0, 50.0, 100.0, 200.0],
        ),
    ]
    lines += [
        "",
        "#[allow(clippy::type_complexity)]",
        "pub const ACF: &[(&str, [f64; 3], [f64; 3], f64, f64, f64, &[f64], [&[f64]; 6])] = &[",
    ]
    for name, sig, length, b, v, dt, xis in acf_cfgs:
        r1 = autocov(sig, length, b, xis)
        r2 = autocov_state_space(sig, length, b, xis)
        for ch in range(6):
            for j in range(len(xis)):
                scale = abs(r1[ch][0])
                check(
                    abs(r1[ch][j] - r2[ch][j]) < mp.mpf("1e-12") * scale,
                    f"ACF {name} ch{ch} xi={xis[j]}: PSD {r1[ch][j]} vs state space {r2[ch][j]}",
                )
        rows = ", ".join("&[" + ", ".join(lit(x) for x in r1[ch]) + "]" for ch in range(6))
        lines.append(
            f'    ("{name}", [{", ".join(lit(x) for x in sig)}], [{", ".join(lit(x) for x in length)}], '
            f"{lit(b)}, {lit(v)}, {lit(dt)}, &[{', '.join(lit(x) for x in xis)}], [{rows}]),"
        )
        print(f"acf {name}: R(0) = " + ", ".join(mp.nstr(r1[ch][0], 8) for ch in range(6)))
    lines.append("];")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n")
    print(f"wrote {OUT}")
    if FAILURES:
        print(f"{len(FAILURES)} oracle cross-check failures")
        return 1
    print("all oracle cross-checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
