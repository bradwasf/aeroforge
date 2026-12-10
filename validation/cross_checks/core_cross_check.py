"""Independent high-precision cross-checks for ``aeroforge-core`` (verification of PR #15).

Run (no project install needed; ephemeral environment in the uv cache)::

    uv run --no-project --with mpmath==1.3.0 python validation/cross_checks/core_cross_check.py

What it does
------------
1. Dormand-Prince 5(4): checks the Butcher order conditions with *exact rational arithmetic*
   (``fractions.Fraction``) for the coefficients as typed in ``integrate.rs`` (parsed from the
   source file, so the check is against what is compiled, not a re-typed copy).  The order
   conditions are generated independently from rooted trees up to order 5 (17 trees), using
   the elementary-weight / density recursion (Hairer, Norsett & Wanner, *Solving ODEs I*,
   Sec. II.2).  The dense-output polynomials are checked for the continuous order-4 conditions
   ``sum_i b_i(theta) Phi_i(t) = theta^rho(t) / gamma(t)`` for every tree with ``rho <= 4``,
   identically in theta (as polynomials), and ``b(1) = b``.
2. Gauss-Legendre: nodes/weights for several n at 40 significant digits (Newton on P_n in
   mpmath, independent of the Rust Newton because the precision is 40 digits).
3. Gauss-Kronrod 7/15: solves the 12 symmetric moment equations (exactness to degree 22) for
   the 4 extra positive abscissae and 8 weights at 40 digits with ``mpmath.findroot``, and the
   7-point Gauss weights; the QUADPACK values are used only as the starting guess.
4. WGS 84 inverse: for a grid of geodetic points, computes the ECEF position at 40 digits,
   rounds it to IEEE double (the exact input the Rust code will see), then solves the inverse
   problem *from those doubles* at 40 digits by bisection on the parametric latitude.

Outputs ``crates/aeroforge-core/tests/data/core_reference.json`` consumed by
``crates/aeroforge-core/tests/verify_*.rs``; prints a summary of the exact-arithmetic checks.
"""

from __future__ import annotations

import itertools
import json
import re
from fractions import Fraction
from pathlib import Path

import mpmath as mp

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "crates" / "aeroforge-core" / "src" / "integrate.rs"
OUT = ROOT / "crates" / "aeroforge-core" / "tests" / "data" / "core_reference.json"

mp.mp.dps = 40


# ---------------------------------------------------------------------------------------------
# 1. Dormand-Prince tableau, parsed from the Rust source
# ---------------------------------------------------------------------------------------------
def _parse_frac(tok: str) -> Fraction:
    tok = tok.strip().replace("_", "")
    if tok.startswith("[") or not tok:
        raise ValueError(tok)
    if "/" in tok:
        num, den = tok.split("/")
        return Fraction(num.strip()) / Fraction(den.strip())
    return Fraction(tok)


def _const_block(name: str) -> str:
    src = SRC.read_text()
    m = re.search(rf"pub const {name}: [^=]+= (.*?);\n", src, re.S)
    if m is None:
        raise RuntimeError(f"constant {name} not found")
    return m.group(1)


def _parse_vec(block: str) -> list[Fraction]:
    body = block.strip()
    assert body[0] == "[" and body[-1] == "]"
    return [_parse_frac(t) for t in body[1:-1].split(",") if t.strip()]


def _parse_mat(block: str) -> list[list[Fraction]]:
    rows = []
    for m in re.finditer(r"\[([^\[\]]*)\]", block):
        inner = m.group(1)
        if ";" in inner:  # [0.0; 6]
            val, cnt = inner.split(";")
            rows.append([_parse_frac(val)] * int(cnt))
        else:
            rows.append([_parse_frac(t) for t in inner.split(",") if t.strip()])
    return rows


def trees(max_order: int):
    """All rooted trees up to ``max_order`` as nested sorted tuples of children."""
    by_order: dict[int, set] = {1: {()}}
    for n in range(2, max_order + 1):
        found = set()

        # children multiset with total order n-1
        def partitions(rem, min_key):
            if rem == 0:
                yield ()
                return
            for k in range(1, rem + 1):
                for t in sorted(by_order[k]):
                    key = (k, t)
                    if min_key is not None and key < min_key:
                        continue
                    for rest in partitions(rem - k, key):
                        yield (t, *rest)

        for ch in partitions(n - 1, None):
            found.add(tuple(sorted(ch)))
        by_order[n] = found
    return by_order


def order(t) -> int:
    return 1 + sum(order(c) for c in t)


def gamma(t) -> int:
    g = order(t)
    for c in t:
        g *= gamma(c)
    return g


def stage_weights(t, A, c):
    """Phi_i(t) for each stage i (internal elementary weight; Phi(bullet) = 1)."""
    s = len(c)
    out = [Fraction(1)] * s
    for child in t:
        w = stage_weights(child, A, c)
        aw = [sum(A[i][j] * w[j] for j in range(s)) for i in range(s)]
        out = [out[i] * aw[i] for i in range(s)]
    return out


def dp_checks() -> dict:
    c = _parse_vec(_const_block("DP_C"))
    A6 = _parse_mat(_const_block("DP_A"))
    A = [row + [Fraction(0)] * (7 - len(row)) for row in A6]
    b = _parse_vec(_const_block("DP_B"))
    e = _parse_vec(_const_block("DP_E"))
    P = _parse_mat(_const_block("DP_P"))
    bhat = [b[i] - e[i] for i in range(7)]
    tr = trees(6)
    res = {"row_sum_max": float(max(abs(sum(A[i]) - c[i]) for i in range(7)))}
    worst5, worst4hat = Fraction(0), Fraction(0)
    hat5 = []
    for n in range(1, 6):
        for t in sorted(tr[n]):
            phi = stage_weights(t, A, c)
            r = sum(b[i] * phi[i] for i in range(7)) - Fraction(1, gamma(t))
            worst5 = max(worst5, abs(r))
            rh = sum(bhat[i] * phi[i] for i in range(7)) - Fraction(1, gamma(t))
            if n <= 4:
                worst4hat = max(worst4hat, abs(rh))
            else:
                hat5.append(abs(rh))
    # Order 6 trees: the 5th-order method must *fail* at least one (it is not order 6).
    six = [
        abs(sum(b[i] * stage_weights(t, A, c)[i] for i in range(7)) - Fraction(1, gamma(t)))
        for t in sorted(tr[6])
    ]
    res.update(
        n_trees_le5=sum(len(tr[k]) for k in range(1, 6)),
        b_order5_max_residual=float(worst5),
        b_order5_exact=worst5 == 0,
        bhat_order4_max_residual=float(worst4hat),
        bhat_order4_exact=worst4hat == 0,
        bhat_fails_order5=max(hat5) > 0,
        b_fails_order6=max(six) > 0,
        fsal_row7_equals_b=all(A[6][j] == b[j] for j in range(7)),
        c7_is_1=c[6] == 1,
    )

    # Dense output: b_i(theta) = sum_j P[i][j] theta^(j+1); conditions identically in theta.
    # Polynomial coefficient vectors (index = power of theta).
    def bpoly(i):
        return [Fraction(0)] + [P[i][j] for j in range(4)]

    worst_dense = Fraction(0)
    for n in range(1, 5):
        for t in sorted(tr[n]):
            phi = stage_weights(t, A, c)
            poly = [sum(bpoly(i)[k] * phi[i] for i in range(7)) for k in range(5)]
            # Exact solution y(t0 + theta h): the elementary differential of tree t carries
            # (theta h)^rho / gamma-weighting, so the condition is sum_i b_i(theta) Phi_i(t) =
            # theta^rho(t) / gamma(t), identically in theta.
            target = [Fraction(0)] * 5
            target[n] = Fraction(1, gamma(t))
            worst_dense = max(worst_dense, max(abs(poly[k] - target[k]) for k in range(5)))
    b_at_1 = max(abs(sum(P[i]) - b[i]) for i in range(7))
    res.update(
        dense_order4_max_residual=float(worst_dense),
        dense_order4_exact=worst_dense == 0,
        dense_b_at_1_max_residual=float(b_at_1),
    )
    return res


# ---------------------------------------------------------------------------------------------
# 2. Gauss-Legendre at 40 digits
# ---------------------------------------------------------------------------------------------
def legendre_pair(n: int, x):
    p0, p1 = mp.mpf(1), x
    for k in range(1, n):
        p0, p1 = p1, ((2 * k + 1) * x * p1 - k * p0) / (k + 1)
    return p1, p0


def gauss_legendre(n: int):
    xs, ws = [], []
    for i in range(1, n // 2 + 1):
        x = mp.cos(mp.pi * (i - mp.mpf(1) / 4) / (n + mp.mpf(1) / 2))
        for _ in range(100):
            p, pm1 = legendre_pair(n, x)
            dp = n * (x * p - pm1) / (x * x - 1)
            dx = p / dp
            x -= dx
            if abs(dx) < mp.mpf(10) ** (-38):
                break
        else:
            raise RuntimeError("GL Newton failed")
        p, pm1 = legendre_pair(n, x)
        dp = n * (x * p - pm1) / (x * x - 1)
        xs.append(x)
        ws.append(2 / ((1 - x * x) * dp * dp))
    if n % 2 == 1:
        p, pm1 = legendre_pair(n, mp.mpf(0))
        dp = n * (0 - pm1) / (0 - 1)
        xs.append(mp.mpf(0))
        ws.append(2 / dp**2)
    # positive half, descending (plus 0 if odd)
    return xs, ws


def kronrod15():
    g7x, g7w = gauss_legendre(7)  # x: 3 positive descending + 0
    # QUADPACK starting values for the 4 extra positive abscissae and the 8 distinct weights
    x0 = [0.9914553711208126, 0.8648644233597691, 0.5860872354676911, 0.2077849550078985]
    w0 = [
        0.02293532201052922,
        0.06309209262997855,
        0.1047900103222502,
        0.1406532597155259,
        0.1690047266392679,
        0.1903505780647854,
        0.2044329400752989,
        0.2094821410847278,
    ]
    gx = [g7x[0], g7x[1], g7x[2]]

    def eqs(*v):
        kx = v[:4]
        w = v[4:]
        nodes = [kx[0], gx[0], kx[1], gx[1], kx[2], gx[2], kx[3]]  # descending positive
        out = []
        for k in range(0, 23, 2):  # even moments 0..22
            s = w[7] * (1 if k == 0 else 0)
            for j in range(7):
                s += 2 * w[j] * nodes[j] ** k
            out.append(s - mp.mpf(2) / (k + 1))
        return out

    sol = mp.findroot(eqs, [mp.mpf(v) for v in x0 + w0], tol=mp.mpf(10) ** (-36), maxsteps=50)
    sol = [sol[i] for i in range(12)]
    kx = sol[:4]
    w = sol[4:]
    xgk = [kx[0], gx[0], kx[1], gx[1], kx[2], gx[2], kx[3], mp.mpf(0)]
    resid = max(abs(r) for r in eqs(*sol))
    return xgk, w, [g7w[0], g7w[1], g7w[2], g7w[3]], resid


# ---------------------------------------------------------------------------------------------
# 4. WGS 84 inverse at 40 digits from f64 ECEF inputs
# ---------------------------------------------------------------------------------------------
A = mp.mpf(6378137)
INV_F = mp.mpf("298.257223563")
F = 1 / INV_F
B = A * (1 - F)
E2 = F * (2 - F)


def geo_to_ecef(lat, lon, h):
    n = A / mp.sqrt(1 - E2 * mp.sin(lat) ** 2)
    return (
        (n + h) * mp.cos(lat) * mp.cos(lon),
        (n + h) * mp.cos(lat) * mp.sin(lon),
        (n * (1 - E2) + h) * mp.sin(lat),
    )


def ecef_to_geo(x, y, z):
    p = mp.sqrt(x * x + y * y)
    lon = mp.atan2(y, x)
    zz = abs(z)
    c = A * A - B * B

    def fb(beta):
        return A * p * mp.sin(beta) - B * zz * mp.cos(beta) - c * mp.sin(beta) * mp.cos(beta)

    lo, hi = mp.mpf(0), mp.pi / 2
    if fb(lo) == 0:
        beta = lo
    elif fb(hi) == 0:
        beta = hi
    else:
        assert fb(lo) < 0 < fb(hi)
        for _ in range(200):
            mid = (lo + hi) / 2
            if fb(mid) < 0:
                lo = mid
            else:
                hi = mid
        beta = (lo + hi) / 2
    lat = mp.atan2(A * mp.sin(beta), B * mp.cos(beta))
    h = (p - A * mp.cos(beta)) * mp.cos(lat) + (zz - B * mp.sin(beta)) * mp.sin(lat)
    if z < 0:
        lat = -lat
    return lat, lon, h


def wgs84_cases():
    cases = []
    lats_deg = [
        -90,
        -89.999999,
        -75,
        -45,
        -30,
        -10,
        -1e-7,
        0,
        1e-9,
        5,
        30,
        45,
        60,
        80,
        89.9,
        89.9999999,
        90,
    ]
    lons_deg = [-179.5, -90, 0, 37.5, 135]
    hs = [-6.2e6, -5.0e6, -1.0e6, -1.0e5, -500.0, 0.0, 0.001, 8848.0, 1.0e5, 1.0e6, 3.6e7, 1.0e8]
    for lat_d, lon_d, h in itertools.product(lats_deg, lons_deg, hs):
        lat = mp.mpf(lat_d) * mp.pi / 180
        lon = mp.mpf(lon_d) * mp.pi / 180
        x, y, z = geo_to_ecef(lat, lon, mp.mpf(h))
        xf, yf, zf = float(x), float(y), float(z)  # what Rust sees
        if mp.sqrt(mp.mpf(xf) ** 2 + mp.mpf(yf) ** 2 + mp.mpf(zf) ** 2) < 60_000:
            continue
        la, lo, hh = ecef_to_geo(mp.mpf(xf), mp.mpf(yf), mp.mpf(zf))
        cases.append(
            {
                "ecef": [xf, yf, zf],
                "lat": mp.nstr(la, 22),
                "lon": mp.nstr(lo, 22),
                "h": mp.nstr(hh, 22),
                # also the forward map from exactly-representable f64 geodetic inputs
                "geo_in": [float(lat), float(lon), float(h)],
            }
        )
    # Forward reference from the f64 geodetic inputs (exact evaluation of the closed form).
    for cse in cases:
        la, lo, hh = (mp.mpf(v) for v in cse["geo_in"])
        x, y, z = geo_to_ecef(la, lo, hh)
        cse["ecef_from_geo_in"] = [mp.nstr(x, 22), mp.nstr(y, 22), mp.nstr(z, 22)]
    return cases


def main() -> None:
    dp = dp_checks()
    print("Dormand-Prince exact-arithmetic checks:")
    for k, v in dp.items():
        print(f"  {k}: {v}")
    gl = {}
    for n in [1, 2, 3, 4, 5, 7, 8, 10, 16, 20, 33, 64, 100, 128, 257, 500, 1000]:
        xs, ws = gauss_legendre(n)
        gl[str(n)] = {"x": [mp.nstr(v, 22) for v in xs], "w": [mp.nstr(v, 22) for v in ws]}
    xgk, wgk, wg, resid = kronrod15()
    print(f"Kronrod moment-equation residual: {mp.nstr(resid, 3)}")
    print("Kronrod XGK:", [mp.nstr(v, 20) for v in xgk])
    print("Kronrod WGK:", [mp.nstr(v, 20) for v in wgk])
    cases = wgs84_cases()
    print(f"WGS84 cases: {len(cases)}")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps(
            {
                "generator": "validation/cross_checks/core_cross_check.py (mpmath, 40 digits)",
                "dormand_prince_exact": dp,
                "gauss_legendre": gl,
                "kronrod15": {
                    "xgk": [mp.nstr(v, 22) for v in xgk],
                    "wgk": [mp.nstr(v, 22) for v in wgk],
                    "wg": [mp.nstr(v, 22) for v in wg],
                    "moment_residual": mp.nstr(resid, 3),
                },
                "wgs84": cases,
            },
            separators=(",", ":"),
        )
    )
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
