"""Verifier's independent implementation of the NASA TP 1538 Appendix B coefficient build-up.

Written for the independent verification (validation/reports/f16-verification.md, V2) from the
equations as printed in TP 1538 Appendix B (PDF pp.43-46), without reference to the repository's
build-up code. Only the Table III *data* are taken from the repository's benchmark case
(validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json); V1 checks those separately.

Conventions (TP 1538 symbols, PDF pp.8-13): angles and surface deflections in degrees,
alpha = atan(w/u), beta = asin(v/V); delta_h > 0 nose down, delta_a > 0 left roll,
delta_r > 0 left yaw; nondimensional rates p_hat = p b / 2V, q_hat = q cbar / 2V,
r_hat = r b / 2V. Moments are about 0.35 cbar (x_cg,ref); x_cg is a fraction of cbar.

Interpolation: TP 1538 does not state it. Multilinear interpolation in the tabulated variables,
holding the end value outside a table's range (an assumption, see the report, Part 1 V2).
"""

from __future__ import annotations

import bisect
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json"
XCG_REF = 0.35
B_FT, CBAR_FT = 30.0, 11.32  # Table I


def _seg(bp: list[float], x: float) -> tuple[int, float]:
    if x <= bp[0]:
        return 0, 0.0
    if x >= bp[-1]:
        return len(bp) - 2, 1.0
    i = bisect.bisect_right(bp, x) - 1
    return i, (x - bp[i]) / (bp[i + 1] - bp[i])


class T1:
    """Table of one variable."""

    def __init__(self, x: list[float], y: list[float]) -> None:
        self.x, self.y = x, y

    def __call__(self, a: float) -> float:
        i, t = _seg(self.x, a)
        return self.y[i] * (1.0 - t) + self.y[i + 1] * t


class T2:
    """Table of two variables, z[i][j] at (x[i], y[j])."""

    def __init__(self, x: list[float], y: list[float], z: list[list[float]]) -> None:
        self.x, self.y, self.z = x, y, z

    def __call__(self, a: float, b: float) -> float:
        i, s = _seg(self.x, a)
        j, t = _seg(self.y, b)
        z = self.z
        return ((1 - s) * ((1 - t) * z[i][j] + t * z[i][j + 1])
                + s * ((1 - t) * z[i + 1][j] + t * z[i + 1][j + 1]))  # fmt: skip


class T3:
    """C(alpha, beta, delta_h) from one alpha x beta table per tabulated delta_h."""

    def __init__(self, dh: list[float], tabs: list[T2]) -> None:
        self.dh, self.tabs = dh, tabs

    def __call__(self, a: float, b: float, d: float) -> float:
        k, u = _seg(self.dh, d)
        return (1 - u) * self.tabs[k](a, b) + u * self.tabs[k + 1](a, b)


@lru_cache(maxsize=1)
def tables() -> dict[str, object]:
    case = json.loads(CASE.read_text())
    m = {x["id"]: x for x in case["measurements"]}

    def t2(i: str) -> T2:
        rows = m[i]["rows"]
        hdr = [c["name"] for c in m[i]["columns"]][1:]
        y = [float(h.split()[-1]) for h in hdr]
        return T2([float(r[0]) for r in rows], y, [[float(v) for v in r[1:]] for r in rows])

    def t1(i: str) -> T1:
        rows = m[i]["rows"]
        return T1([float(r[0]) for r in rows], [float(r[1]) for r in rows])

    t: dict[str, object] = {}
    for c in ("CX", "CZ", "Cm"):
        t[c] = T3(
            [-25.0, -10.0, 0.0, 10.0, 25.0], [t2(f"{c}.dh={d}") for d in (-25, -10, 0, 10, 25)]
        )
    for c in ("Cn", "Cl"):
        t[c] = T3([-25.0, 0.0, 25.0], [t2(f"{c}.dh={d}") for d in (-25, 0, 25)])
    t["CY"] = t2("CY")
    for c in ("CX", "CZ", "Cm", "CY", "Cn", "Cl"):
        t[c + ".lef"] = t2(c + ".lef")
    for c in ("CY", "Cn", "Cl"):
        t[c + ".da"] = t2(c + ".da=20")
        t[c + ".da.lef"] = t2(c + ".da=20.lef")
        t[c + ".dr"] = t2(c + ".dr=30")
    for i in ("dCX.sb", "CXq", "dCXq.lef", "dCZ.sb", "CZq", "dCZq.lef", "dCm.sb", "dCm", "Cmq",
              "dCmq.lef", "CYr", "dCYr.lef", "CYp", "dCYp.lef", "Cnr", "dCnr.lef", "Cnp",
              "dCnp.lef", "dCnbeta", "Clr", "dClr.lef", "Clp", "dClp.lef", "dClbeta"):  # fmt: skip
        t[i] = t1(i)
    t["eta"] = t1("eta.dh")
    t["dCm.ds"] = t2("dCm.ds")
    return t


def coefficients(alpha: float, beta: float, dh: float = 0.0, da: float = 0.0, dr: float = 0.0,
                 lef: float = 0.0, sb: float = 0.0, p_hat: float = 0.0, q_hat: float = 0.0,
                 r_hat: float = 0.0, xcg: float = XCG_REF) -> dict[str, float]:  # fmt: skip
    """Total body-axis coefficients CX,t, CY,t, CZ,t, Cl,t, Cm,t, Cn,t (Appendix B).

    Angles in degrees. Moments about the CG at ``xcg`` (fraction of cbar).
    """
    t = tables()
    a, b = alpha, beta
    w = 1.0 - lef / 25.0  # (1 - delta_lef/25)

    # X-axis force (PDF p.43)
    cx0 = t["CX"](a, b, 0.0)
    cx = (t["CX"](a, b, dh) + (t["CX.lef"](a, b) - cx0) * w + t["dCX.sb"](a) * (sb / 60.0)
          + q_hat * (t["CXq"](a) + t["dCXq.lef"](a) * w))  # fmt: skip
    # Z-axis force (PDF p.43)
    cz0 = t["CZ"](a, b, 0.0)
    cz = (t["CZ"](a, b, dh) + (t["CZ.lef"](a, b) - cz0) * w + t["dCZ.sb"](a) * (sb / 60.0)
          + q_hat * (t["CZq"](a) + t["dCZq.lef"](a) * w))  # fmt: skip
    # pitching moment (PDF p.44)
    cm0 = t["Cm"](a, b, 0.0)
    cm = (t["Cm"](a, b, dh) * t["eta"](dh) + cz * (XCG_REF - xcg) + (t["Cm.lef"](a, b) - cm0) * w
          + t["dCm.sb"](a) * (sb / 60.0) + q_hat * (t["Cmq"](a) + t["dCmq.lef"](a) * w)
          + t["dCm"](a) + t["dCm.ds"](a, dh))  # fmt: skip
    # Y-axis force (PDF p.44); the CY tables have no delta_h dependence
    cyb = t["CY"](a, b)
    cyl = t["CY.lef"](a, b)
    d_cy_da = t["CY.da"](a, b) - cyb
    d_cy_da_lef = t["CY.da.lef"](a, b) - cyl - d_cy_da
    cy = (cyb + (cyl - cyb) * w + (d_cy_da + d_cy_da_lef * w) * (da / 20.0)
          + (t["CY.dr"](a, b) - cyb) * (dr / 30.0)
          + r_hat * (t["CYr"](a) + t["dCYr.lef"](a) * w)
          + p_hat * (t["CYp"](a) + t["dCYp.lef"](a) * w))  # fmt: skip
    # yawing moment (PDF p.45)
    cn0 = t["Cn"](a, b, 0.0)
    cnl = t["Cn.lef"](a, b)
    d_cn_da = t["Cn.da"](a, b) - cn0
    d_cn_da_lef = t["Cn.da.lef"](a, b) - cnl - d_cn_da
    cn = (t["Cn"](a, b, dh) + (cnl - cn0) * w - cy * (XCG_REF - xcg) * CBAR_FT / B_FT
          + (d_cn_da + d_cn_da_lef * w) * (da / 20.0) + (t["Cn.dr"](a, b) - cn0) * (dr / 30.0)
          + r_hat * (t["Cnr"](a) + t["dCnr.lef"](a) * w)
          + p_hat * (t["Cnp"](a) + t["dCnp.lef"](a) * w) + t["dCnbeta"](a) * b)  # fmt: skip
    # rolling moment (PDF pp.45-46)
    cl0 = t["Cl"](a, b, 0.0)
    cll = t["Cl.lef"](a, b)
    d_cl_da = t["Cl.da"](a, b) - cl0
    d_cl_da_lef = t["Cl.da.lef"](a, b) - cll - d_cl_da
    cl = (t["Cl"](a, b, dh) + (cll - cl0) * w
          + (d_cl_da + d_cl_da_lef * w) * (da / 20.0) + (t["Cl.dr"](a, b) - cl0) * (dr / 30.0)
          + r_hat * (t["Clr"](a) + t["dClr.lef"](a) * w)
          + p_hat * (t["Clp"](a) + t["dClp.lef"](a) * w) + t["dClbeta"](a) * b)  # fmt: skip
    return {"CX": cx, "CY": cy, "CZ": cz, "Cl": cl, "Cm": cm, "Cn": cn}
