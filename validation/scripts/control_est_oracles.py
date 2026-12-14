"""Independent reference values for the control and estimation benchmark tests.

Writes ``validation/reference/control_est/*.json``, read by
``tests/verify_control_est_control.py`` and ``tests/verify_control_est_estimation.py``.
This script never imports ``aeroforge``. It runs in its own environment, with the oracle
libraries pinned (they are not dependencies of AeroForge)::

    uv run --no-project --python 3.13 \\
        --with numpy==1.26.4 --with scipy==1.14.1 --with mpmath==1.4.1 \\
        --with harold==1.0.3 --with filterpy==1.4.5 --with allantools==2024.6 \\
        --with statsmodels==0.15.0 --with sympy==1.12 \\
        python -I validation/scripts/control_est_oracles.py

Oracles (licences): mpmath (BSD-3), harold (MIT), filterpy (MIT), allantools (LGPL-3.0;
used only here to produce numbers, never bundled), statsmodels (BSD-3), sympy (BSD).
Published data: CAREX / DAREX benchmark collections (J. Abels, P. Benner, SLICOT Working
Notes 1999-14 and 1999-16, version 2.0, November 1999) and P. Seiler, A. Packard,
P. Gahinet, "An introduction to disk margins", IEEE Control Systems Magazine 40(5), 2020
(arXiv:2003.04771). Their values are entered in the test files, not here.

Floats are written with ``repr`` (round-trips exactly); high-precision references are
written as decimal strings.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import mpmath as mp
import numpy as np

OUT = Path(__file__).resolve().parents[1] / "reference" / "control_est"
mp.mp.dps = 50


def _f(x) -> float:
    return float(x)


def _s(x) -> str:
    return (
        mp.nstr(mp.mpf(x), 40, min_fixed=-mp.inf, max_fixed=mp.inf) if not isinstance(x, str) else x
    )


def _mat_s(m) -> list[list[str]]:
    return [[mp.nstr(m[i, j], 40) for j in range(m.cols)] for i in range(m.rows)]


def _dump(name: str, obj: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")
    print(f"wrote {name}", file=sys.stderr)


# ======================================================================================
# polynomial helpers (ascending coefficient lists of mpmath numbers)
# ======================================================================================
def padd(a, b):
    n = max(len(a), len(b))
    return [(a[i] if i < len(a) else 0) + (b[i] if i < len(b) else 0) for i in range(n)]


def psub(a, b):
    return padd(a, [-x for x in b])


def pmul(a, b):
    out = [mp.mpf(0)] * (len(a) + len(b) - 1)
    for i, x in enumerate(a):
        for j, y in enumerate(b):
            out[i + j] += x * y
    return out


def pscale(a, c):
    return [c * x for x in a]


_TRIM_REL = mp.mpf(10) ** -45


def ptrim(a, rel=_TRIM_REL):
    a = list(a)
    big = max((abs(x) for x in a), default=0)
    while len(a) > 1 and abs(a[-1]) <= rel * big:
        a.pop()
    return a


def pderiv(a):
    return [i * a[i] for i in range(1, len(a))] or [mp.mpf(0)]


def peval(a, x):
    return mp.polyval(list(reversed(a)), x)


def real_roots(a, positive=True):
    """Real roots (simple) of a real ascending polynomial, by mpmath.polyroots."""
    a = ptrim([mp.re(x) for x in a])
    if len(a) <= 1:
        return []
    roots = mp.polyroots(list(reversed(a)), maxsteps=2000, extraprec=2000)
    out = []
    for r in roots:
        r = mp.mpc(r)
        if abs(r.imag) <= mp.mpf(10) ** -30 * (1 + abs(r.real)):
            x = r.real
            if (not positive) or x > 0:
                out.append(x)
    return sorted(out)


# ======================================================================================
# CM4/CM5: margins and peaks of SISO loops
# ======================================================================================
def even_odd(c):
    """N(jw) = E(x) + j w O(x), x = w^2, for ascending real coefficients c."""
    e, o = [], []
    for k, ck in enumerate(c):
        m, r = divmod(k, 2)
        sgn = -1 if m % 2 else 1
        (e if r == 0 else o).append((m, sgn * ck))
    E = [mp.mpf(0)] * (max((m for m, _ in e), default=0) + 1)
    Odd = [mp.mpf(0)] * (max((m for m, _ in o), default=0) + 1)
    for m, v in e:
        E[m] += v
    for m, v in o:
        Odd[m] += v
    return E, Odd


def cont_parts(num, den):
    """Real polynomials in x = w^2: |N|^2, |D|^2, |D+N|^2, |D-N|^2, Re(N conj D), H."""
    En, On = even_odd(num)
    Ed, Od = even_odd(den)
    X = [mp.mpf(0), mp.mpf(1)]

    def mag2(E, Odd):
        return padd(pmul(E, E), pmul(X, pmul(Odd, Odd)))

    Es, Os = even_odd(padd(den, num))
    Ef, Of = even_odd(psub(den, num))
    re_nd = padd(pmul(En, Ed), pmul(X, pmul(On, Od)))
    h = psub(pmul(On, Ed), pmul(En, Od))  # Im(N conj D) = w h(x)
    return dict(n2=mag2(En, On), d2=mag2(Ed, Od), s2=mag2(Es, Os), f2=mag2(Ef, Of), re=re_nd, im=h)


def disc_poly(c, d):
    """N((1 + jv)/(1 - jv)) (1 - jv)^d as an ascending complex polynomial in v."""
    one_p = [mp.mpc(1), mp.mpc(0, 1)]
    one_m = [mp.mpc(1), mp.mpc(0, -1)]
    out = [mp.mpc(0)]
    for k, ck in enumerate(c):
        t = [mp.mpc(ck)]
        for _ in range(k):
            t = pmul(t, one_p)
        for _ in range(d - k):
            t = pmul(t, one_m)
        out = padd(out, t)
    return out


def pconj(a):
    return [mp.conj(x) for x in a]


def disc_parts(num, den):
    d = max(len(num), len(den)) - 1
    Nt, Dt = disc_poly(num, d), disc_poly(den, d)
    St, Ft = padd(Dt, Nt), psub(Dt, Nt)

    def mag2(P):
        return [mp.re(x) for x in pmul(P, pconj(P))]

    nd = pmul(Nt, pconj(Dt))  # N conj D on the real v axis
    return dict(
        n2=mag2(Nt),
        d2=mag2(Dt),
        s2=mag2(St),
        f2=mag2(Ft),
        re=[mp.re(x) for x in nd],
        im=[mp.im(x) for x in nd],
    )


def routh_stable(p_asc):
    """Continuous closed-loop stability by the Routh array (all first-column entries > 0)."""
    a = ptrim(list(p_asc))
    a = list(reversed(a))  # descending
    if a[0] < 0:
        a = [-x for x in a]
    n = len(a) - 1
    r0 = a[0::2]
    r1 = a[1::2] + [mp.mpf(0)] * (len(r0) - len(a[1::2]))
    rows = [r0, r1]
    for _ in range(n - 1):
        p, q = rows[-2], rows[-1]
        if q[0] == 0:
            return False
        new = [
            (q[0] * p[i + 1] - p[0] * q[i + 1]) / q[0]
            if i + 1 < len(p) and i + 1 < len(q)
            else (q[0] * p[i + 1]) / q[0]
            if i + 1 < len(p)
            else mp.mpf(0)
            for i in range(len(p) - 1)
        ]
        new += [mp.mpf(0)] * (len(p) - len(new))
        rows.append(new)
    return all(r[0] > 0 for r in rows[: n + 1])


def disc_stable(p_asc):
    roots = mp.polyroots(list(reversed(ptrim(list(p_asc)))), maxsteps=2000, extraprec=1000)
    return all(abs(r) < 1 for r in roots)


def peak(P, Q, lim0, liminf):
    """sup over x >= 0 of P(x)/Q(x) with endpoint values lim0 (x = 0) and liminf (x -> inf)."""
    num = psub(pmul(pderiv(P), Q), pmul(P, pderiv(Q)))
    best, arg = lim0, mp.mpf(0)
    if liminf > best:
        best, arg = liminf, mp.inf
    for x in real_roots(num):
        v = peval(P, x) / peval(Q, x)
        if v > best:
            best, arg = v, x
    return best, arg


def loop_oracle(num, den, dt):
    """Crossings, margins and peaks of L = num/den (ascending float coefficients)."""
    num = [mp.mpf(x) for x in num]
    den = [mp.mpf(x) for x in den]
    disc = dt is not None
    parts = disc_parts(num, den) if disc else cont_parts(num, den)

    def w_of(x):
        if disc:
            return 2 * mp.atan(x) / dt  # x is v here
        return mp.sqrt(x)

    def L_at(w):
        s = mp.exp(mp.mpc(0, w * dt)) if disc else mp.mpc(0, w)
        return peval(num, s) / peval(den, s)

    gx = real_roots(psub(parts["n2"], parts["d2"]))
    if disc:
        gains = [w_of(v) for v in gx]
    else:
        gains = [w_of(x) for x in gx]
    # phase crossings: Im(N conj D) = 0 with Re < 0 (continuous: H(x) = 0, x = w^2)
    px = real_roots(parts["im"])
    phases = []
    for x in px:
        if peval(parts["re"], x) < 0:
            phases.append(w_of(x))
    # endpoints: w = 0, and Nyquist for discrete loops, when L is finite, real and negative
    endpoints = []
    z0 = 1 if disc else 0
    if peval(den, z0) != 0:
        l0 = peval(num, z0) / peval(den, z0)
        if l0 < 0:
            endpoints.append(("zero", mp.mpf(0), l0))
    if disc and peval(den, -1) != 0:
        ln = peval(num, -1) / peval(den, -1)
        if ln < 0:
            endpoints.append(("nyquist", mp.pi / dt, ln))
    pm = []
    for w in gains:
        lv = L_at(w)
        ang = mp.degrees(mp.arg(lv)) + 180
        while ang > 180:
            ang -= 360
        while ang <= -180:
            ang += 360
        pm.append(ang)
    gm = [1 / abs(L_at(w)) for w in phases]
    for _kind, w, lv in endpoints:
        phases.append(w)
        gm.append(1 / abs(lv))
    order = sorted(range(len(phases)), key=lambda i: phases[i])
    phases = [phases[i] for i in order]
    gm = [gm[i] for i in order]
    cl = padd(den, num)
    stable = disc_stable(cl) if disc else routh_stable(cl)
    out = dict(
        num=[float(x) for x in num],
        den=[float(x) for x in den],
        dt=dt,
        omega_gc=[_s(w) for w in gains],
        pm_deg=[_s(p) for p in pm],
        omega_pc=[_s(w) for w in phases],
        gm=[_s(g) for g in gm],
        stable=bool(stable),
    )
    if stable:

        def endpoint_vals(P, Q):
            # x = w^2 (continuous) or v (discrete: v = 0 is z = 1, v -> inf is z = -1)
            if not disc:
                v0 = peval(P, 0) / peval(Q, 0)
                p, q = ptrim(P), ptrim(Q)
                if len(p) < len(q):
                    vinf = mp.mpf(0)
                elif len(p) == len(q):
                    vinf = p[-1] / q[-1]
                else:
                    vinf = mp.inf
                return v0, vinf
            return peval(P, 0) / peval(Q, 0), _lim_inf(P, Q)

        for key, (P, Q) in dict(
            ms=(parts["d2"], parts["s2"]),
            mt=(parts["n2"], parts["s2"]),
            disk=(parts["f2"], pscale(parts["s2"], 4)),
        ).items():
            v0, vinf = endpoint_vals(P, Q)
            pk, xarg = peak(P, Q, v0, vinf)
            out[key] = _s(mp.sqrt(pk))
            out[key + "_omega"] = "inf" if xarg == mp.inf else _s(w_of(xarg))
    return out


def _lim_inf(P, Q):
    p, q = ptrim(P), ptrim(Q)
    if len(p) < len(q):
        return mp.mpf(0)
    if len(p) == len(q):
        return p[-1] / q[-1]
    return mp.inf


def harold_hinf(num, den):
    """Ms, Mt, ||S - 1/2|| by harold.system_norm (continuous loops only)."""
    import harold

    n = np.array(num[::-1], float)
    d = np.array(den[::-1], float)
    k = max(len(n), len(d))
    n = np.concatenate([np.zeros(k - len(n)), n])
    d = np.concatenate([np.zeros(k - len(d)), d])
    s = d + n
    res = {}
    for key, top, bot in (("ms", d, s), ("mt", n, s), ("disk", 0.5 * (d - n), s)):
        res[key] = float(harold.system_norm(harold.Transfer(top.tolist(), bot.tolist()), np.inf))
    return res


def margins_corpus() -> dict:
    from scipy import signal

    cases = {}
    # published loops (Seiler, Packard & Gahinet 2020)
    cases["seiler_ex1"] = ([25.0], [10.0, 10.0, 10.0, 1.0], None)
    cases["seiler_eq2"] = (
        [1.888, 59.1451, 600.0611, 804.6454, 61.6166, -135.4086, -20.234, -47.252],
        [1.0, 12.1448, -49.2268, 553.1742, 890.5109, 673.7378, 175.5045, 99.8696],
        None,
    )
    ex5_num = np.polynomial.polynomial.polymul([3.0, 1.0], [5.0, 1.0]) * 6.25
    ex5_den = np.polynomial.polynomial.polymul(
        np.polynomial.polynomial.polymul([0.0, 1.0], [1.0, 2.0, 1.0]), [100.0, 0.18, 1.0]
    )
    cases["seiler_ex5"] = (ex5_num.tolist(), ex5_den.tolist(), None)

    rng = np.random.default_rng(20261214)

    def draw_cont(nmin, nmax):
        n = int(rng.integers(nmin, nmax + 1))
        npairs = int(rng.integers(0, n // 2 + 1))
        poles = []
        for _ in range(npairs):
            re = -(10 ** rng.uniform(np.log10(0.05), np.log10(5)))
            im = 10 ** rng.uniform(-1, 1)
            poles += [complex(re, im), complex(re, -im)]
        while len(poles) < n:
            poles.append(complex(-(10 ** rng.uniform(np.log10(0.05), np.log10(5))), 0))
        nz = int(rng.integers(0, min(2, n - 1) + 1))
        zeros = [-(10 ** rng.uniform(-1, 1)) for _ in range(nz)]
        den = np.real(np.poly(poles))[::-1]  # ascending
        num0 = np.real(np.poly(zeros))[::-1] if zeros else np.array([1.0])
        k = 10 ** rng.uniform(-1, 2) * abs(den[0]) / abs(num0[0])
        return num0, den, k

    i = 0
    while i < 30:
        num0, den, k = draw_cont(2, 8)
        for _ in range(60):
            num = (k * num0).tolist()
            if routh_stable(padd([mp.mpf(x) for x in den], [mp.mpf(x) for x in num])):
                break
            k *= 0.5
        else:
            continue
        cases[f"cont_{i:02d}"] = (num, den.tolist(), None)
        i += 1
    i = 0
    while i < 20:
        num0, den, k = draw_cont(2, 6)
        h = float(rng.choice([0.01, 0.05, 0.2]))
        for _ in range(60):
            numd, dend, _ = signal.cont2discrete(((k * num0)[::-1], den[::-1]), h, "zoh")
            numd = np.trim_zeros(np.ravel(numd), "f")[::-1].tolist()  # ascending
            dend = np.ravel(dend)[::-1].tolist()
            if disc_stable(padd([mp.mpf(x) for x in dend], [mp.mpf(x) for x in numd])):
                break
            k *= 0.5
        else:
            continue
        cases[f"disc_{i:02d}"] = (numd, dend, h)
        i += 1

    out = {}
    for name, (num, den, dt) in cases.items():
        r = loop_oracle(num, den, dt)
        if dt is None and r["stable"]:
            r["harold"] = harold_hinf(num, den)
        out[name] = r
        print(
            name,
            "gc",
            len(r["omega_gc"]),
            "pc",
            len(r["omega_pc"]),
            "stable",
            r["stable"],
            file=sys.stderr,
        )
    return out


# ======================================================================================
# CR1-CR3: Riccati equations
# ======================================================================================
def M(rows):
    return mp.matrix([[mp.mpf(x) if not isinstance(x, mp.mpf) else x for x in r] for r in rows])


def care_res(A, B, Q, R, X):
    G = B * mp.inverse(R) * B.T
    res = Q + A.T * X + X * A - X * G * X
    return mp.mnorm(res, "f") / (
        mp.mnorm(Q, "f") + 2 * mp.mnorm(A.T * X, "f") + mp.mnorm(X * G * X, "f")
    )


def dare_res(A, B, Q, R, X):
    G = R + B.T * X * B
    res = A.T * X * A - X - A.T * X * B * mp.inverse(G) * B.T * X * A + Q
    return mp.mnorm(res, "f") / (mp.mnorm(Q, "f") + mp.mnorm(A.T * X * A, "f") + mp.mnorm(X, "f"))


def V3():
    v = mp.matrix([[1], [1], [1]])
    return mp.eye(3) - mp.mpf(2) / 3 * v * v.T


def riccati_closed_forms() -> dict:
    out = {}

    def add(name, kind, A, B, Q, R, X, K_tab):
        rr = care_res(A, B, Q, R, X) if kind == "care" else dare_res(A, B, Q, R, X)
        assert rr < mp.mpf(10) ** -30, (name, rr)
        out[name] = dict(
            kind=kind,
            A=_fl(A),
            B=_fl(B),
            Q=_fl(Q),
            R=_fl(R),
            X=_mat_s(X),
            K_tab=K_tab,
            residual=mp.nstr(rr, 3),
        )

    # --- CAREX v2.0 (SLWN 1999-14) ---
    add(
        "carex_1_1",
        "care",
        M([[0, 1], [0, 0]]),
        M([[0], [1]]),
        M([[1, 0], [0, 2]]),
        M([[1]]),
        M([[2, 1], [1, 2]]),
        5.0,
    )
    s2 = mp.sqrt(2)
    add(
        "carex_1_2",
        "care",
        M([[4, 3], [-4.5, -3.5]]),
        M([[1], [-1]]),
        M([[9, 6], [6, 4]]),
        M([[1]]),
        (1 + s2) * M([[9, 6], [6, 4]]),
        52.6,
    )
    for eps, kt in ((1.0, 2.57), (1e-6, 3.0)):
        e = mp.mpf(eps)  # exact binary value of the double
        r = mp.sqrt(1 + e**2)
        X = M([[(1 + r) / e**2, 1 / (2 + r)], [1 / (2 + r), (1 - e**2 / (2 + r) ** 2) / 4]])
        add(
            f"carex_2_1_eps{eps:g}",
            "care",
            M([[1, 0], [0, -2]]),
            M([[e], [0]]),
            M([[1, 1], [1, 1]]),
            M([[1]]),
            X,
            kt,
        )
    for eps, kt in ((1.0, 4.2), (1e6, 8.7e5)):
        e = mp.mpf(eps)
        c = mp.sqrt(1 + 2 * e)
        add(
            f"carex_2_3_eps{eps:g}",
            "care",
            M([[0, e], [0, 0]]),
            M([[0], [1]]),
            mp.eye(2),
            M([[1]]),
            M([[c / e, 1], [1, c]]),
            kt,
        )
    for eps, kt in ((1.0, 2.5), (1e-7, 3.8e3)):
        e = mp.mpf(eps)
        x1 = e + 2 + mp.sqrt((e + 2) ** 2 + e**2)
        x2 = e + mp.sqrt(2) * e
        X = M([[(x1 + x2) / 2, (x1 - x2) / 2], [(x1 - x2) / 2, (x1 + x2) / 2]])
        add(
            f"carex_2_4_eps{eps:g}",
            "care",
            M([[e + 1, 1], [1, e + 1]]),
            mp.eye(2),
            e**2 * mp.eye(2),
            mp.eye(2),
            X,
            kt,
        )
    e = mp.mpf(1)
    add(
        "carex_2_5_eps1",
        "care",
        M([[3 - e, 1], [4, 2 - e]]),
        M([[1], [1]]),
        M([[4 * e - 11, 2 * e - 5], [2 * e - 5, 2 * e - 2]]),
        M([[1]]),
        M([[2, 1], [1, 1]]),
        8.1,
    )
    for eps, kt in ((1.0, 2.5), (1e6, 2.7)):
        e = mp.mpf(eps)
        V = V3()
        A = V * mp.diag([e, 2 * e, 3 * e]) * V
        Q = V * mp.diag([1 / e, 1, e]) * V
        X = (
            V
            * mp.diag(
                [
                    e**2 + mp.sqrt(e**4 + 1),
                    2 * e**2 + mp.sqrt(4 * e**4 + e),
                    3 * e**2 + mp.sqrt(9 * e**4 + e**2),
                ]
            )
            * V
        )
        add(f"carex_2_6_eps{eps:g}", "care", A, mp.eye(3), Q, e * mp.eye(3), X, kt)
    # --- DAREX v2.0 (SLWN 1999-16) ---
    add(
        "darex_1_3",
        "dare",
        M([[0, 1], [0, 0]]),
        M([[0], [1]]),
        M([[1, 2], [2, 4]]),
        M([[1]]),
        M([[1, 2], [2, 2 + mp.sqrt(5)]]),
        1.9,
    )
    d = mp.mpf(1)
    add(
        "darex_2_1_delta1",
        "dare",
        M([[4, 3], [-4.5, -3.5]]),
        M([[1], [-1]]),
        M([[9, 6], [6, 4]]),
        M([[d]]),
        (1 + mp.sqrt(1 + 4 * d)) / 2 * M([[9, 6], [6, 4]]),
        18.9,
    )
    for dl in (100.0, 1e6):
        d = mp.mpf(dl)
        add(
            f"darex_2_3_delta{dl:g}",
            "dare",
            M([[0, d], [0, 0]]),
            M([[0], [1]]),
            mp.eye(2),
            M([[1]]),
            mp.diag([1, 1 + d**2]),
            2.7,
        )
    for dl in (1.0, 1e6):
        d = mp.mpf(dl)
        V = V3()
        A = V * mp.diag([0, 1, 3]) * V
        X = V * mp.diag([d, d * (1 + mp.sqrt(5)) / 2, d * (9 + mp.sqrt(85)) / 2]) * V
        add(f"darex_2_4_delta{dl:g}", "dare", A, mp.eye(3), d * mp.eye(3), d * mp.eye(3), X, 2.5)
    n = 10
    A = mp.zeros(n, n)
    for i in range(n - 1):
        A[i, i + 1] = 1
    B = mp.zeros(n, 1)
    B[n - 1, 0] = 1
    add("darex_4_1_n10", "dare", A, B, mp.eye(n), M([[1]]), mp.diag(list(range(1, n + 1))), 11.0)
    return out


def _fl(m):
    return [[float(m[i, j]) for j in range(m.cols)] for i in range(m.rows)]


def _stable_subspace_X(Z, n, discrete):
    ev, V = mp.eig(Z)
    idx = [i for i, lam in enumerate(ev) if (abs(lam) < 1 if discrete else mp.re(lam) < 0)]
    assert len(idx) == n, (len(idx), n)
    U = mp.matrix(2 * n, n)
    for c, i in enumerate(idx):
        for r in range(2 * n):
            U[r, c] = V[r, i]
    U1 = U[0:n, 0:n]
    U2 = U[n : 2 * n, 0:n]
    X = U2 * mp.inverse(U1)
    im = max(abs(mp.im(X[i, j])) for i in range(n) for j in range(n))
    X = mp.matrix([[mp.re(X[i, j]) for j in range(n)] for i in range(n)])
    X = (X + X.T) / 2
    return X, im


def _newton(A, B, Q, R, X, discrete, steps=3):
    """Kleinman / Hewer Newton steps in mpmath (Lyapunov/Stein solved by vectorisation)."""
    n = A.rows
    for _ in range(steps):
        if discrete:
            K = mp.inverse(R + B.T * X * B) * B.T * X * A
        else:
            K = mp.inverse(R) * B.T * X
        Ac = A - B * K
        rhs = Q + K.T * R * K
        big = mp.matrix(n * n, n * n)
        for i in range(n):
            for j in range(n):
                for k in range(n):
                    for m in range(n):
                        # vec(X) column-major: row index i + n j
                        if discrete:  # Ac' X Ac - X = -rhs
                            v = Ac[k, i] * Ac[m, j] - (1 if (i == k and j == m) else 0)
                        else:  # Ac' X + X Ac = -rhs
                            v = (Ac[k, i] if j == m else 0) + (Ac[m, j] if i == k else 0)
                        big[i + n * j, k + n * m] += v
        b = mp.matrix(n * n, 1)
        for i in range(n):
            for j in range(n):
                b[i + n * j] = -rhs[i, j]
        x = mp.lu_solve(big, b)
        X = mp.matrix([[x[i + n * j] for j in range(n)] for i in range(n)])
        X = (X + X.T) / 2
    return X


def riccati_real_world() -> dict:
    carex15_A = [
        [-4.019, 5.12, 0, 0, -2.082, 0, 0, 0, 0.87],
        [-0.346, 0.986, 0, 0, -2.34, 0, 0, 0, 0.97],
        [-7.909, 15.407, -4.069, 0, -6.45, 0, 0, 0, 2.68],
        [-21.816, 35.606, -0.339, -3.87, -17.8, 0, 0, 0, 7.39],
        [-60.196, 98.188, -7.907, 0.34, -53.008, 0, 0, 0, 20.4],
        [0, 0, 0, 0, 94.0, -147.2, 0, 53.2, 0],
        [0, 0, 0, 0, 0, 94.0, -147.2, 0, 0],
        [0, 0, 0, 0, 0, 12.8, 0, -31.6, 0],
        [0, 0, 0, 0, 12.8, 0, 0, 18.8, -31.6],
    ]
    carex15_BT = [
        [0.010, 0.003, 0.009, 0.024, 0.068, 0, 0, 0, 0],
        [-0.011, -0.021, -0.059, -0.162, -0.445, 0, 0, 0, 0],
        [-0.151, 0, 0, 0, 0, 0, 0, 0, 0],
    ]
    darex15 = dict(
        A=[
            [0.998, 0.067, 0, 0],
            [-0.067, 0.998, 0, 0],
            [0, 0, 0.998, 0.153],
            [0, 0, -0.153, 0.998],
        ],
        B=[[0.0033, 0.02], [0.1, -0.0007], [0.04, 0.0073], [-0.0028, 0.1]],
        Q=[[1.87, 0, 0, -0.244], [0, 0.744, 0.205, 0], [0, 0.205, 0.589, 0], [-0.244, 0, 0, 1.048]],
    )
    darex16 = dict(
        A=[
            [x * 1e-3 for x in r]
            for r in [
                [984.75, -79.903, 0.9054, -1.0765],
                [41.588, 998.99, -35.855, 12.684],
                [-546.62, 44.916, -329.91, 193.18],
                [2662.4, -100.45, -924.55, -263.25],
            ]
        ],
        B=[
            [x * 1e-4 for x in r]
            for r in [[37.112, 7.361], [-870.51, 0.093411], [-11984.0, -4.1378], [-31927.0, 9.2535]]
        ],
        Q=(0.01 * np.eye(4)).tolist(),
    )
    cases = {
        "carex_1_5": dict(
            kind="care",
            A=carex15_A,
            B=np.array(carex15_BT).T.tolist(),
            Q=np.eye(9).tolist(),
            R=np.eye(3).tolist(),
            table=dict(normX=2.7, condX=1.1e3, K=8.5e2),
        ),
        "darex_1_5": dict(
            kind="dare",
            A=darex15["A"],
            B=darex15["B"],
            Q=darex15["Q"],
            R=np.eye(2).tolist(),
            table=dict(normX=35.4, condX=3.3, K=30.6),
        ),
        "darex_1_6": dict(
            kind="dare",
            A=darex16["A"],
            B=darex16["B"],
            Q=darex16["Q"],
            R=np.eye(2).tolist(),
            table=dict(normX=2.1, condX=1.8e2, K=7.9e2),
        ),
    }
    out = {}
    for name, c in cases.items():
        # the binary data handed to AeroForge (floats); mpmath works on the same doubles
        A, B, Q, R = (
            mp.matrix([[mp.mpf(float(x)) for x in r] for r in c[k]]) for k in ("A", "B", "Q", "R")
        )
        n = A.rows
        G = B * mp.inverse(R) * B.T
        disc = c["kind"] == "dare"
        if disc:
            L = mp.matrix(2 * n, 2 * n)
            Mm = mp.matrix(2 * n, 2 * n)
            for i in range(n):
                for j in range(n):
                    L[i, j] = A[i, j]
                    L[n + i, j] = -Q[i, j]
                    Mm[i, n + j] = G[i, j]
                    Mm[n + i, n + j] = A[j, i]
                L[n + i, n + i] = 1
                Mm[i, i] = 1
            Z = mp.inverse(Mm) * L
        else:
            Z = mp.matrix(2 * n, 2 * n)
            for i in range(n):
                for j in range(n):
                    Z[i, j] = A[i, j]
                    Z[i, n + j] = -G[i, j]
                    Z[n + i, j] = -Q[i, j]
                    Z[n + i, n + j] = -A[j, i]
        X, im = _stable_subspace_X(Z, n, disc)
        X = _newton(A, B, Q, R, X, disc, steps=2)
        rr = dare_res(A, B, Q, R, X) if disc else care_res(A, B, Q, R, X)
        sv = mp.svd_r(X, compute_uv=False)
        normX = max(sv)
        condX = max(sv) / min(sv)
        out[name] = dict(
            kind=c["kind"],
            A=_fl(A),
            B=_fl(B),
            Q=_fl(Q),
            R=_fl(R),
            X=_mat_s(X),
            residual=mp.nstr(rr, 3),
            imag_part=mp.nstr(im, 3),
            normX=mp.nstr(normX, 10),
            condX=mp.nstr(condX, 10),
            table=c["table"],
        )
        print(
            name,
            "res",
            mp.nstr(rr, 3),
            "||X||",
            mp.nstr(normX, 6),
            "cond",
            mp.nstr(condX, 6),
            "table",
            c["table"],
            file=sys.stderr,
        )
    return out


# ======================================================================================
# CL1: LTI layer vs harold
# ======================================================================================
G0, V0 = 9.80665, 50.0
LONG_A = [
    [-0.04, 4.0, 0.0, -G0, 0.0],
    [-0.0078, -1.2, 1.0, 0.0, 0.0],
    [0.0, -8.0, -1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0, 0.0],
    [0.0, -V0, 0.0, V0, 0.0],
]
LONG_B = [[0.0, 4.0], [-0.15, 0.0], [-12.0, 0.0], [0.0, 0.0], [0.0, 0.0]]
LAT_A = [
    [-0.15, 0.0, -1.0, G0 / V0, 0.0],
    [-8.0, -6.0, 1.5, 0.0, 0.0],
    [3.0, -0.3, -0.6, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0, 0.0],
]
LAT_B = [[0.0, 0.04], [-15.0, 1.0], [-0.5, -4.0], [0.0, 0.0], [0.0, 0.0]]


def lti_harold() -> dict:
    import harold

    rng = np.random.default_rng(404)
    models = {
        "long": (np.array(LONG_A), np.array(LONG_B)),
        "lat": (np.array(LAT_A), np.array(LAT_B)),
    }
    for i in range(3):
        while True:
            a = rng.standard_normal((4, 4))
            a -= (max(np.linalg.eigvals(a).real) + rng.uniform(0.2, 1.0)) * np.eye(4)
            if np.all(np.linalg.eigvals(a).real < 0):
                break
        models[f"rand{i}"] = (a, rng.standard_normal((4, 2)))
    pairs = {
        "long": [(3, 0), (0, 1)],
        "lat": [(3, 0), (2, 1)],
        "rand0": [(0, 0)],
        "rand1": [(1, 1)],
        "rand2": [(2, 0)],
    }
    omega = np.logspace(-2, 2, 40)
    t = np.round(np.arange(0, 1001) * 0.01, 10)
    out = {"omega": omega.tolist(), "t": t.tolist(), "models": {}}
    for name, (a, b) in models.items():
        n, m = b.shape
        rec = {"A": a.tolist(), "B": b.tolist(), "zoh": {}, "freq": {}, "step": {}}
        sysc = harold.State(a, b, np.eye(n), np.zeros((n, m)))
        for h in (0.01, 0.05, 0.5):
            sd = harold.discretize(sysc, h, method="zoh")
            rec["zoh"][repr(h)] = {"Ad": sd.a.tolist(), "Bd": sd.b.tolist()}
        for o, i in pairs[name]:
            g = harold.State(a, b[:, [i]], np.eye(n)[[o], :], np.zeros((1, 1)))
            f, _ = harold.frequency_response(g, w=omega, w_unit="rad/s", output_unit="rad/s")
            f = np.ravel(f)
            y, _tt = harold.simulate_step_response(g, t)
            rec["freq"][f"{o},{i}"] = {"re": f.real.tolist(), "im": f.imag.tolist()}
            rec["step"][f"{o},{i}"] = np.ravel(y).tolist()
        out["models"][name] = rec
    return out


# ======================================================================================
# CS1: ARX and Box-Pierce vs statsmodels
# ======================================================================================
def sysid_statsmodels() -> dict:
    import statsmodels.api as sm
    from scipy import signal
    from statsmodels.stats.diagnostic import acorr_ljungbox

    rng = np.random.default_rng(77)
    N = 2000
    u = rng.standard_normal(N)
    e = 0.1 * rng.standard_normal(N)
    a = [1.0, -1.5, 0.7]
    b = [0.0, 1.0, 0.5]  # nk = 1, nb = 2
    y = signal.lfilter(b, a, u) + signal.lfilter([1.0], a, e)
    na, nb, nk = 2, 2, 1
    t0 = max(na, nk + nb - 1)
    rows = np.arange(t0, N)
    Phi = np.column_stack([-y[rows - 1], -y[rows - 2], u[rows - 1], u[rows - 2]])
    res = sm.OLS(y[rows], Phi).fit()
    eps = res.resid - res.resid.mean()
    lb = acorr_ljungbox(eps, lags=[20], boxpierce=True)
    return dict(
        u=u.tolist(),
        y=y.tolist(),
        na=na,
        nb=nb,
        nk=nk,
        params=res.params.tolist(),
        cov=res.cov_params().tolist(),
        resid_centered=eps.tolist(),
        bp_stat=float(lb["bp_stat"].iloc[0]),
        bp_pvalue=float(lb["bp_pvalue"].iloc[0]),
    )


# ======================================================================================
# EK1-EK4: filters vs filterpy
# ======================================================================================
def _spd(rng, n, cond):
    qm, _ = np.linalg.qr(rng.standard_normal((n, n)))
    ev = np.exp(rng.uniform(0, np.log(cond), n))
    return qm @ np.diag(ev) @ qm.T


def kf_filterpy() -> dict:
    from filterpy.kalman import KalmanFilter

    out = []
    for i in range(3):
        rng = np.random.default_rng(101 + i)
        n, m = 4, 2
        F = rng.standard_normal((n, n))
        F *= 0.98 / max(abs(np.linalg.eigvals(F)))
        Q = _spd(rng, n, 1e3) * 0.1
        R = _spd(rng, m, 1e3) * 0.5
        P0 = _spd(rng, n, 1e3)
        H = rng.standard_normal((m, n))
        x0 = rng.standard_normal(n)
        kf = KalmanFilter(dim_x=n, dim_z=m)
        kf.F, kf.Q, kf.H, kf.R, kf.P, kf.x = F, Q, H, R, P0.copy(), x0.copy()
        x = x0 + np.linalg.cholesky(P0) @ rng.standard_normal(n)
        zs, xs, Ps = [], [], []
        for _k in range(50):
            x = F @ x + np.linalg.cholesky(Q) @ rng.standard_normal(n)
            z = H @ x + np.linalg.cholesky(R) @ rng.standard_normal(m)
            kf.predict()
            kf.update(z)
            zs.append(z.tolist())
            xs.append(kf.x.ravel().tolist())
            Ps.append(kf.P.tolist())
        out.append(
            dict(
                F=F.tolist(),
                Q=Q.tolist(),
                R=R.tolist(),
                H=H.tolist(),
                P0=P0.tolist(),
                x0=x0.tolist(),
                z=zs,
                x=xs,
                P=Ps,
            )
        )
    return {"cases": out}


# strong range-bearing problem of tests/verify_estimation_nonlinear.py
RB_DT, RB_Q = 1.0, 0.05
RB_F = np.block([[np.eye(2), RB_DT * np.eye(2)], [np.zeros((2, 2)), np.eye(2)]])
RB_QD = RB_Q * np.block(
    [
        [RB_DT**3 / 3 * np.eye(2), RB_DT**2 / 2 * np.eye(2)],
        [RB_DT**2 / 2 * np.eye(2), RB_DT * np.eye(2)],
    ]
)
RB_R = np.diag([1.0, 0.01**2])
RB_X0 = np.array([200.0, 0.0, 0.0, 10.0])
RB_P0 = np.diag([50.0**2, 50.0**2, 5.0**2, 5.0**2])


def h_rb(x):
    return np.array([np.hypot(x[0], x[1]), np.arctan2(x[1], x[0])])


def jac_rb(x):
    r2 = x[0] ** 2 + x[1] ** 2
    r = np.sqrt(r2)
    return np.array([[x[0] / r, x[1] / r, 0, 0], [-x[1] / r2, x[0] / r2, 0, 0]])


def wrap(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


def resid_rb(a, b):
    d = np.asarray(a, float) - np.asarray(b, float)
    d[1] = wrap(d[1])
    return d


def rb_draw(rng, n_steps):
    """Draw order of verify_estimation_nonlinear.py: x̂0, then per epoch (process, measurement)."""
    lq, lr, lp = (np.linalg.cholesky(RB_QD), np.linalg.cholesky(RB_R), np.linalg.cholesky(RB_P0))
    x = RB_X0.copy()
    xh0 = RB_X0 + lp @ rng.standard_normal(4)
    truth, zs = [], []
    for k in range(1, n_steps + 1):
        if k > 1:
            x = RB_F @ x + lq @ rng.standard_normal(4)
        zs.append(h_rb(x) + lr @ rng.standard_normal(2))
        truth.append(x.copy())
    return xh0, np.array(truth), np.array(zs)


def _fp_ukf(alpha, xh0):
    from filterpy.kalman import MerweScaledSigmaPoints, UnscentedKalmanFilter

    pts = MerweScaledSigmaPoints(4, alpha=alpha, beta=2.0, kappa=0.0)
    ukf = UnscentedKalmanFilter(
        dim_x=4,
        dim_z=2,
        dt=RB_DT,
        hx=h_rb,
        fx=lambda x, dt: RB_F @ x,
        points=pts,
        residual_z=resid_rb,
    )
    ukf.x, ukf.P, ukf.Q, ukf.R = xh0.copy(), RB_P0.copy(), RB_QD.copy(), RB_R.copy()
    return ukf


def _fp_ukf_step(ukf, z, first):
    if not first:
        ukf.predict()
    # AeroForge redraws sigma points from (x, P) at every update; make filterpy do the same
    ukf.sigmas_f = ukf.points_fn.sigma_points(ukf.x, ukf.P)
    ukf.update(z)


def ekf_ukf_filterpy() -> dict:
    from filterpy.kalman import ExtendedKalmanFilter

    n_runs, n_steps = 20, 30
    rng = np.random.default_rng(202)
    runs = []
    for _j in range(n_runs):
        xh0, _truth, zs = rb_draw(rng, n_steps)
        rec = dict(xh0=xh0.tolist(), z=zs.tolist())
        ekf = ExtendedKalmanFilter(dim_x=4, dim_z=2)
        ekf.x, ekf.P, ekf.F, ekf.Q, ekf.R = xh0.copy(), RB_P0.copy(), RB_F, RB_QD, RB_R
        ex, ep = [], []
        for k in range(n_steps):
            if k > 0:
                ekf.predict()  # x = F x, P = F P F' + Q (linear motion model)
            ekf.update(zs[k], jac_rb, h_rb, residual=resid_rb)
            ex.append(ekf.x.ravel().tolist())
            ep.append(ekf.P.tolist())
        rec["ekf"] = dict(x=ex, P=ep)
        for alpha in (1e-3, 0.1, 1.0):
            ukf = _fp_ukf(alpha, xh0)
            ux, up = [], []
            for k in range(n_steps):
                _fp_ukf_step(ukf, zs[k], k == 0)
                ux.append(ukf.x.tolist())
                up.append(ukf.P.tolist())
            rec[f"ukf_{alpha:g}"] = dict(x=ux, P=up)
        runs.append(rec)
    # unscented transform alone, range-bearing map at the prior mean
    from filterpy.kalman import MerweScaledSigmaPoints, unscented_transform

    ut = {}
    for alpha in (1e-3, 0.1, 1.0):
        pts = MerweScaledSigmaPoints(4, alpha=alpha, beta=2.0, kappa=0.0)
        sig = pts.sigma_points(RB_X0, RB_P0)
        ys = np.array([h_rb(s) for s in sig])
        mean, cov = unscented_transform(ys, pts.Wm, pts.Wc, RB_R)
        ut[f"{alpha:g}"] = dict(mean=mean.tolist(), cov=cov.tolist())
    return dict(runs=runs, ut=ut)


def run_rng(seed, run_index):
    """Re-implementation of the documented seeding rule (SeedSequence(seed, spawn_key=(j,)))."""
    return np.random.Generator(
        np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(run_index,)))
    )


def h2_filterpy() -> dict:
    n_runs, n_steps, epochs = 200, 30, [1, 5, 30]
    out = {"epochs": epochs}
    for alpha in (1e-3, 1.0):
        ne = np.empty((n_runs, len(epochs)))
        for j in range(n_runs):
            rng = run_rng(4242, j)
            xh0, truth, zs = rb_draw(rng, n_steps)
            ukf = _fp_ukf(alpha, xh0)
            row = []
            for k in range(n_steps):
                _fp_ukf_step(ukf, zs[k], k == 0)
                if k + 1 in epochs:
                    e = truth[k] - ukf.x
                    row.append(float(e @ np.linalg.solve(ukf.P, e)))
            ne[j] = row
        out[f"{alpha:g}"] = ne.tolist()
    return out


# ======================================================================================
# EV1/EV2: Van Loan, declared bounds, exact PSD decisions
# ======================================================================================
def _mpm(a):
    a = np.atleast_2d(np.asarray(a, float))
    return mp.matrix([[mp.mpf(float(x)) for x in r] for r in a])


def van_loan_mp(F, G, Qc, dt):
    F, G, Qc = _mpm(F), _mpm(G), _mpm(Qc)
    n = F.rows
    W = G * Qc * G.T
    Mx = mp.matrix(2 * n, 2 * n)
    for i in range(n):
        for j in range(n):
            Mx[i, j] = -F[i, j] * dt
            Mx[i, n + j] = W[i, j] * dt
            Mx[n + i, n + j] = F[j, i] * dt
    E = mp.expm(Mx)
    Phi = E[n : 2 * n, n : 2 * n].T
    Qd = Phi * E[0:n, n : 2 * n]
    return Phi, (Qd + Qd.T) / 2, W


def qd_by_quadrature(F, W, dt):
    """Q_d = int_0^dt e^{Fs} W e^{F's} ds by mpmath Gauss-Legendre (entrywise)."""
    n = F.rows
    cache = {}

    def eF(s):
        key = mp.nstr(s, 45)
        if key not in cache:
            cache[key] = mp.expm(F * s)
        return cache[key]

    Q = mp.matrix(n, n)
    for i in range(n):
        for j in range(i, n):
            v = mp.quad(
                lambda s, i=i, j=j: (eF(s) * W * eF(s).T)[i, j], [0, dt], method="gauss-legendre"
            )
            Q[i, j] = Q[j, i] = v
    return Q


def van_loan_cases() -> dict:
    from scipy.spatial.transform import Rotation

    rng = np.random.default_rng(505)
    cases = []
    for _i in range(10):
        n = int(rng.integers(2, 7))
        mg = int(rng.integers(1, n + 1))
        F = rng.standard_normal((n, n))
        dt = float(rng.choice([0.01, 0.1, 1.0]))
        scale = rng.uniform(0.2, 5.0) / max(np.linalg.norm(F * dt, 2), 1e-300)
        F = F * scale
        G = rng.standard_normal((n, mg))
        Qc = _spd(rng, mg, 1e2)
        cases.append(dict(F=F.tolist(), G=G.tolist(), Qc=Qc.tolist(), dt=dt, kind="random"))
    # ESKF-like 15-state error dynamics (docs/modules/estimation.md §3.2), seeded nominal states
    for _i in range(3):
        C = Rotation.random(random_state=int(rng.integers(1 << 30))).as_matrix()
        fm = rng.normal([0, 0, -9.81], 2.0)
        wm = rng.normal(0, 0.3, 3)
        tau_g, tau_a = 300.0, 600.0

        def sk(v):
            return np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])

        F = np.zeros((15, 15))
        F[0:3, 3:6] = np.eye(3)
        F[3:6, 6:9] = -C @ sk(fm)
        F[3:6, 12:15] = -C
        F[6:9, 6:9] = -sk(wm)
        F[6:9, 9:12] = -np.eye(3)
        F[9:12, 9:12] = -np.eye(3) / tau_g
        F[12:15, 12:15] = -np.eye(3) / tau_a
        G = np.zeros((15, 12))
        G[3:6, 0:3] = -C
        G[6:9, 3:6] = -np.eye(3)
        G[9:12, 6:9] = np.eye(3)
        G[12:15, 9:12] = np.eye(3)
        Qc = np.diag(np.repeat([0.05**2, 0.003**2, 1e-5**2, 1e-4**2], 3))
        cases.append(dict(F=F.tolist(), G=G.tolist(), Qc=Qc.tolist(), dt=0.01, kind="eskf"))
    for c in cases:
        Phi, Qd, W = van_loan_mp(c["F"], c["G"], c["Qc"], mp.mpf(c["dt"]))
        c["Phi"] = _mat_s(Phi)
        c["Qd"] = _mat_s(Qd)
        c["Wdt"] = _mat_s(W * mp.mpf(c["dt"]))  # exact G Qc G' dt (first-order Q_d truth)
        if c["kind"] == "random" and len(c["F"]) <= 4:
            Qq = qd_by_quadrature(_mpm(c["F"]), W, mp.mpf(c["dt"]))
            c["quad_vs_expm"] = mp.nstr(mp.mnorm(Qq - Qd, "f") / mp.mnorm(Qd, "f"), 3)
        print("van loan", c["kind"], len(c["F"]), c.get("quad_vs_expm"), file=sys.stderr)
    return {"cases": cases}


def _frac(x):
    from fractions import Fraction

    return Fraction(float(x))


def psd_decisions() -> dict:
    """EV2(b): matrices near the PSD boundary with declared atol, and sympy exact verdicts of
    sym(M) + r I (r = largest row sum of (atol + atol')/2) and of a validation set."""
    import sympy

    rng = np.random.default_rng(606)
    cases = []
    for _i in range(200):
        n = int(rng.integers(2, 9))
        g = rng.standard_normal((n, n - 1)) * 10 ** rng.uniform(-3, 3, (1, n - 1))
        P = g @ g.T  # rank n-1 (PSD, singular)
        a = float(np.max(np.abs(P))) * 10 ** rng.uniform(-14, -8)
        k = float(rng.choice([0.5, 2.0, 8.0]))
        v = rng.standard_normal(n)
        v /= np.linalg.norm(v)
        # push along the null direction of P by -k*a*n (crosses the boundary for k >= 1)
        null = np.linalg.svd(P)[2][-1]
        Mx = P - k * a * n * np.outer(null, null) + a * 0.25 * rng.uniform(-1, 1, (n, n))
        atol = a
        # exact r and the verdict of sym(M) + r I
        Mf = [[_frac(Mx[i, j]) for j in range(n)] for i in range(n)]
        S = sympy.Matrix(n, n, lambda i, j, Mf=Mf: sympy.Rational((Mf[i][j] + Mf[j][i]) / 2))
        r = sympy.Rational(_frac(atol)) * n
        spec_psd = bool((S + r * sympy.eye(n)).is_positive_semidefinite)
        cases.append(dict(M=Mx.tolist(), atol=atol, n=n, k=k, shifted_psd=spec_psd))
    # validation set for the test's own exact PSD routine: random symmetric rational matrices
    val = []
    for _i in range(150):
        n = int(rng.integers(1, 7))
        g = rng.integers(-5, 6, (n, n))
        S = g @ g.T + int(rng.integers(-3, 3)) * np.eye(n, dtype=int)
        if rng.uniform() < 0.3:
            S[:, 0] = 0
            S[0, :] = 0
        verdict = bool(sympy.Matrix(S.tolist()).is_positive_semidefinite)
        val.append(dict(S=S.tolist(), psd=verdict))
    return dict(cases=cases, validation=val)


# ======================================================================================
# ES1: Allan deviation vs allantools
# ======================================================================================
def allan_allantools() -> dict:
    import allantools

    rng = np.random.default_rng(303)
    dt, n = 0.01, 200_000
    white = 1e-3 / np.sqrt(dt) * rng.standard_normal(n)
    rw = np.cumsum(1e-5 * np.sqrt(dt) * rng.standard_normal(n)) + 1e-3 / np.sqrt(
        dt
    ) * rng.standard_normal(n)
    ms = [1, 10, 100, 1000]
    out = {"dt": dt, "m": ms}
    for name, y in (("white", white), ("rw_plus_white", rw)):
        taus = np.array(ms) * dt
        t2, ad, _ade, ns = allantools.adev(y, rate=1 / dt, data_type="freq", taus=taus)
        # the series is regenerated in the test from the same seed; its hash proves identity
        out[name] = dict(
            y_sha256=hashlib.sha256(np.ascontiguousarray(y).tobytes()).hexdigest(),
            taus=np.asarray(t2).tolist(),
            adev=np.asarray(ad).tolist(),
            n=np.asarray(ns).tolist(),
        )
    return out


def main(which: list[str]) -> None:
    jobs = {
        "margins": lambda: _dump("margins_oracle.json", margins_corpus()),
        "riccati": lambda: _dump("riccati_closed_forms.json", riccati_closed_forms()),
        "riccati_rw": lambda: _dump("riccati_real_world.json", riccati_real_world()),
        "lti": lambda: _dump("lti_harold.json", lti_harold()),
        "sysid": lambda: _dump("sysid_statsmodels.json", sysid_statsmodels()),
        "kf": lambda: _dump("kf_filterpy.json", kf_filterpy()),
        "ekf_ukf": lambda: _dump("ekf_ukf_filterpy.json", ekf_ukf_filterpy()),
        "h2": lambda: _dump("h2_filterpy.json", h2_filterpy()),
        "vanloan": lambda: _dump("van_loan_mpmath.json", van_loan_cases()),
        "psd": lambda: _dump("psd_sympy.json", psd_decisions()),
        "allan": lambda: _dump("allan_allantools.json", allan_allantools()),
    }
    for k in which or list(jobs):
        jobs[k]()


if __name__ == "__main__":
    main(sys.argv[1:])
