"""Exact coefficient checks of `aeroforge-core` against two published Fortran codes.

* E. Hairer, ``dopri5.f`` (subroutine CDOPRI: "Runge-Kutta coefficients of Dormand and Prince
  (1980)", "dense output of Shampine (1986)"; dense output assembled in the main loop and
  evaluated by CONTD5). Literals typed from the published source as exact rationals.
* R. Piessens, E. de Doncker, QUADPACK ``qk15.f`` (netlib): DATA statements XGK, WGK, WG.

The crate's values are parsed from the Rust source (``integrate.rs``, ``quadrature.rs``) as
exact rationals / decimal literals, so no floating-point rounding enters the comparison.
"""

from __future__ import annotations

import re
from fractions import Fraction as Fr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "crates/aeroforge-core/src"

# ---------------------------------------------------------------- Hairer dopri5.f, CDOPRI
H_C = [Fr(0), Fr(1, 5), Fr(3, 10), Fr(4, 5), Fr(8, 9), Fr(1), Fr(1)]  # C6 = C7 = 1 (XPH = X + H)
H_A = [
    [],
    [Fr(1, 5)],
    [Fr(3, 40), Fr(9, 40)],
    [Fr(44, 45), Fr(-56, 15), Fr(32, 9)],
    [Fr(19372, 6561), Fr(-25360, 2187), Fr(64448, 6561), Fr(-212, 729)],
    [Fr(9017, 3168), Fr(-355, 33), Fr(46732, 5247), Fr(49, 176), Fr(-5103, 18656)],
    [Fr(35, 384), Fr(0), Fr(500, 1113), Fr(125, 192), Fr(-2187, 6784), Fr(11, 84)],
]
H_E = [
    Fr(71, 57600),
    Fr(0),
    Fr(-71, 16695),
    Fr(71, 1920),
    Fr(-17253, 339200),
    Fr(22, 525),
    Fr(-1, 40),
]
H_D = [
    Fr(-12715105075, 11282082432),
    Fr(0),
    Fr(87487479700, 32700410799),
    Fr(-10690763975, 1880347072),
    Fr(701980252875, 199316789632),
    Fr(-1453857185, 822651844),
    Fr(69997945, 29380423),
]

# ---------------------------------------------------------------- QUADPACK qk15.f DATA
Q_XGK = [
    "0.9914553711208126e+00",
    "0.9491079123427585e+00",
    "0.8648644233597691e+00",
    "0.7415311855993944e+00",
    "0.5860872354676911e+00",
    "0.4058451513773972e+00",
    "0.2077849550078985e+00",
    "0.0e+00",
]
Q_WGK = [
    "0.2293532201052922e-01",
    "0.6309209262997855e-01",
    "0.1047900103222502e+00",
    "0.1406532597155259e+00",
    "0.1690047266392679e+00",
    "0.1903505780647854e+00",
    "0.2044329400752989e+00",
    "0.2094821410847278e+00",
]
Q_WG = [
    "0.1294849661688697e+00",
    "0.2797053914892767e+00",
    "0.3818300505051189e+00",
    "0.4179591836734694e+00",
]


def _const_block(text: str, name: str) -> str:
    m = re.search(rf"pub const {name}:[^=]*=\s*(\[.*?\]);\n", text, re.S)
    if m is None:
        m = re.search(rf"const {name}:[^=]*=\s*(\[.*?\]);\n", text, re.S)
    assert m is not None, name
    return m.group(1)


def _num(tok: str) -> Fr:
    tok = tok.replace("_", "").strip()
    if "/" in tok:
        a, b = tok.split("/")
        return Fr(a.strip()) / Fr(b.strip())
    return Fr(tok)


def _rational_rows(block: str) -> list[list[Fr]]:
    """Parse a Rust array of rationals: nested `[..]` rows or a flat row; `[0.0; 6]` allowed."""
    inner = block.strip()[1:-1]
    rows = re.findall(r"\[([^\[\]]*)\]", inner)
    if not rows:
        rows = [inner]
    out = []
    for r in rows:
        rep = re.fullmatch(r"\s*([-\d.]+)\s*;\s*(\d+)\s*", r)
        if rep:
            out.append([_num(rep.group(1))] * int(rep.group(2)))
        else:
            out.append([_num(t) for t in r.split(",") if t.strip()])
    return out


def _crate_tableau():
    text = (SRC / "integrate.rs").read_text()
    c = _rational_rows(_const_block(text, "DP_C"))[0]
    a = _rational_rows(_const_block(text, "DP_A"))
    b = _rational_rows(_const_block(text, "DP_B"))[0]
    e = _rational_rows(_const_block(text, "DP_E"))[0]
    p = _rational_rows(_const_block(text, "DP_P"))
    return c, a, b, e, p


def test_dopri5_coefficients_equal_hairer_dopri5_exactly():
    """Prereg C6a: nodes, coupling coefficients, b (row 7 of A, FSAL) and error weights."""
    c, a, b, e, _ = _crate_tableau()
    assert c == H_C
    for i, row in enumerate(H_A):
        assert a[i][: len(row)] == row, f"A row {i}"
        assert all(v == 0 for v in a[i][len(row) :]), f"A row {i} tail"
    assert b[:6] == H_A[6] and b[6] == 0
    # Hairer's K4 = (E1*K1 + ... + E7*K7)*H is b − b̂ (the 5th-order solution minus the embedded
    # 4th-order one); the crate stores e = b − b̂ as well.
    assert e == H_E


def _poly_mul(p: list[Fr], q: list[Fr]) -> list[Fr]:
    out = [Fr(0)] * (len(p) + len(q) - 1)
    for i, x in enumerate(p):
        for j, y in enumerate(q):
            out[i + j] += x * y
    return out


def _poly_add(*ps: list[Fr]) -> list[Fr]:
    n = max(len(p) for p in ps)
    return [sum((p[i] if i < len(p) else Fr(0)) for p in ps) for i in range(n)]


def test_dopri5_dense_output_equals_hairer_contd5_exactly():
    """Prereg C6b: y(θ) = y0 + θ(Δ + (1−θ)(B + θ(C + (1−θ)R5))) with Δ = hΣb_i k_i,
    B = h k1 − Δ, C = Δ − h k7 − B, R5 = hΣd_i k_i, expanded per stage k_i, equals the crate's
    Σ_j P[i][j] θ^(j+1)."""
    _, _, b, _, p = _crate_tableau()
    th = [Fr(0), Fr(1)]
    one_minus = [Fr(1), Fr(-1)]
    for i in range(7):
        delta = b[i]
        bspl = (1 if i == 0 else 0) - delta
        cc = delta - (1 if i == 6 else 0) - bspl
        inner = _poly_add([cc], _poly_mul(one_minus, [H_D[i]]))  # C + (1−θ)R5
        inner = _poly_add([bspl], _poly_mul(th, inner))  # B + θ(...)
        inner = _poly_add([delta], _poly_mul(one_minus, inner))  # Δ + (1−θ)(...)
        hairer = _poly_mul(th, inner)  # θ(...)
        crate = [Fr(0)] + p[i]
        hairer += [Fr(0)] * (len(crate) - len(hairer))
        crate += [Fr(0)] * (len(hairer) - len(crate))
        assert hairer == crate, f"stage {i + 1}: {hairer} != {crate}"


def test_gauss_kronrod_constants_equal_quadpack_qk15():
    """Prereg C7c: the f64 parse of the crate literals equals the f64 parse of qk15.f DATA."""
    text = (SRC / "quadrature.rs").read_text()
    for name, ref in (("XGK", Q_XGK), ("WGK", Q_WGK), ("WG", Q_WG)):
        block = _const_block(text, name).strip()[1:-1]
        crate = [float(t.replace("_", "")) for t in block.split(",") if t.strip()]
        assert crate == [float(x) for x in ref], name
