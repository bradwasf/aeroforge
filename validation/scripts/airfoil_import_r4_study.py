"""Round-4 verifier (PR #41, c172c9a): own section generators, file builders and an own brute-force
point-to-polygon distance. No aeroforge code is used to build the sections or the reference rows.

Sweeps (run from the repository root, through .local-tools/cpu-slot.sh):
  python validation/scripts/airfoil_import_r4_study.py dup  OUT.json   # R4.1 duplicate rows
  python validation/scripts/airfoil_import_r4_study.py back OUT.json   # R4.2 backward set
"""
from __future__ import annotations

import math

import numpy as np


def cos_x(n: int) -> np.ndarray:
    b = np.linspace(0.0, math.pi, n + 1)
    return 0.5 * (1.0 - np.cos(b))


def loop_from(xu, yu, xl, yl) -> tuple[np.ndarray, int]:
    """Selig loop TE_u -> LE -> TE_l from surfaces given LE -> TE (shared LE). Returns (loop, le)."""
    up = np.column_stack([xu, yu])[::-1]
    lo = np.column_stack([xl, yl])[1:]
    return np.vstack([up, lo]), len(xu) - 1


def naca4(m: float, p: float, t: float, n: int, closed: bool = False, gap: float = 0.0):
    """NACA 4-digit, R460 equations; ``gap`` adds a linear thickness x*gap/2 per side."""
    x = cos_x(n)
    a4 = -0.1036 if closed else -0.1015
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 + a4 * x**4)
    yt = yt + 0.5 * gap * x
    if m == 0:
        yc = np.zeros_like(x)
        th = np.zeros_like(x)
    else:
        yc = np.where(x < p, m / p**2 * (2 * p * x - x**2), m / (1 - p) ** 2 * (1 - 2 * p + 2 * p * x - x**2))
        dy = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
        th = np.arctan(dy)
    xu, yu = x - yt * np.sin(th), yc + yt * np.cos(th)
    xl, yl = x + yt * np.sin(th), yc - yt * np.cos(th)
    return loop_from(xu, yu, xl, yl)


def ellipse(t: float, n: int):
    b = np.linspace(0, math.pi, n + 1)
    x = 0.5 * (1 - np.cos(b))
    y = 0.5 * t * np.sin(b)
    return loop_from(x, y, x, -y)


def biconvex(t: float, h: float, n: int):
    """Parabolic-arc biconvex, thickness t, camber h (fore-aft symmetric), sharp both ends."""
    x = cos_x(n)
    yt = 2 * t * x * (1 - x)
    yc = 4 * h * x * (1 - x)
    return loop_from(x, yc + yt, x, yc - yt)


def close_base(loop: np.ndarray, le: int, k: int):
    """Close an open (cut) TE through the base with k points per half plus the mid point:
    loop starts at the base mid point, runs up the base, over the upper surface, and back
    up the base from the lower TE to the mid point."""
    if not k:
        return loop, le
    tu, tl = loop[0], loop[-1]
    mid = 0.5 * (tu + tl)
    f = np.linspace(0, 1, k + 2)[1:-1]
    up = mid + f[:, None] * (tu - mid)
    lo = tl + f[:, None] * (mid - tl)
    return np.vstack([mid, up, loop, lo, mid]), le + 1 + k


def wedge_base(t: float, n: int, base_pts: int = 0, nose: str = "sharp"):
    """Sharp-nosed wedge (linear thickness to a cut base t at x=1): supersonic blunt base."""
    x = cos_x(n)
    yt = 0.5 * t * x
    if nose == "round":
        yt = 0.5 * t * (0.6 * np.sqrt(x) + 0.4 * x)
    loop, le = loop_from(x, yt, x, -yt)
    return close_base(loop, le, base_pts)


def flatback(t: float, tb: float, n: int, base_pts: int = 0):
    loop, le = naca4(0, 0, t, n, closed=True, gap=tb)
    return close_base(loop, le, base_pts)


def joukowski(eps: float, beta: float, n: int):
    """Own Joukowski section (cusped TE): circle through z=1 centred -eps+i*mu."""
    mu = beta
    c0 = complex(-eps, mu)
    r = abs(1 - c0)
    th0 = math.atan2(-c0.imag, 1 - c0.real)
    th = th0 + np.linspace(0, 2 * math.pi, 2 * n + 1)
    z = c0 + r * np.exp(1j * th)
    w = z + 1 / z
    p = np.column_stack([w.real, w.imag])
    p[0] = p[-1] = [2.0, 0.0]
    # normalise chord to [0,1]
    xle = p[:, 0].min()
    p = (p - [xle, 0]) / (2.0 - xle)
    le = int(np.argmin(p[:, 0]))
    # orientation: Selig CCW = upper first. Ensure points after start go over the top.
    if p[1, 1] < p[-2, 1]:
        p = p[::-1]
        le = len(p) - 1 - le
    return p, le


def reflexed(t: float, n: int):
    x = cos_x(n)
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
    yc = 0.06 * x * (1 - x) * (1 - 1.6 * x)  # own cubic, reflexed near the TE
    return loop_from(x, yc + yt, x, yc - yt)


# ---------------------------------------------------------------- file kinds and transforms
def rot(p: np.ndarray, deg: float) -> np.ndarray:
    a = math.radians(deg)
    R = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return p @ R.T


def fmt(p: np.ndarray, f: str) -> tuple[str, np.ndarray]:
    """Text with a header, and the printed rows parsed back."""
    if f == "repr":
        rows = [f"{float(a)!r} {float(b)!r}" for a, b in p]
    else:
        rows = [f"{float(a):{f}} {float(b):{f}}" for a, b in p]
    back = np.array([[float(s) for s in r.split()] for r in rows])
    return "R4 probe\n" + "\n".join(rows) + "\n", back


def polydist_bruteforce(a: np.ndarray, b: np.ndarray) -> float:
    """Max over vertices+midpoints of closed polygon a of the distance to closed polygon b,
    every sample against every segment (own oracle)."""
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    s = np.vstack([a, 0.5 * (a + np.roll(a, -1, axis=0))])
    p0 = b
    d = np.roll(b, -1, axis=0) - b
    dd = np.maximum(np.einsum("ij,ij->i", d, d), 1e-300)
    best = np.full(len(s), np.inf)
    for i in range(0, len(s), 256):
        q = s[i:i + 256, None, :]
        t = np.clip(np.einsum("kij,ij->ki", q - p0[None], d) / dd[None], 0, 1)
        dist = np.hypot(*(p0[None] + t[..., None] * d[None] - q).transpose(2, 0, 1))
        best[i:i + 256] = dist.min(axis=1)
    return float(best.max())


def sym_dist(a, b) -> float:
    return max(polydist_bruteforce(a, b), polydist_bruteforce(b, a))


# ======================================================================================
# sweeps (import the PR code only here)
# ======================================================================================
import collections  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402

from aeroforge.airfoil import AirfoilImportError, import_airfoil  # noqa: E402

# ---- R4.1 duplicate rows

DUP_SECTIONS = {
    "0012o40": lambda: naca4(0, 0, .12, 40),
    "0012o200": lambda: naca4(0, 0, .12, 200),
    "2412c100": lambda: naca4(.02, .4, .12, 100, closed=True),
    "4415thin": lambda: naca4(.04, .4, .15, 120, closed=True, gap=2e-5),
    "0006o400": lambda: naca4(0, 0, .06, 400),
    "6412gap1pct": lambda: naca4(.06, .4, .12, 80, closed=True, gap=0.01),
}
DUP_FORMATS = ["repr", ".6f", ".5f", ".6e", ".8f"]
DUP_TRANSFORMS = {  # (scale, rotation deg, offset)
    "id": (1.0, 0.0, (0.0, 0.0)),
    "rot": (1.0, 23.7, (0.3, -0.2)),
    "rot180": (1.0, 180.0, (0.0, 0.0)),
    "far": (1e-3, -11.3, (1e4, -5e3)),
    "tiny4": (1e-4, 7.0, (0.0, 0.0)),
    "tiny6": (1e-6, 0.0, (0.0, 0.0)),
}


def DUP_kinds(loop: np.ndarray, le: int):
    """(name, rows, canonical index order of the Selig CCW loop) — indices into loop."""
    n = len(loop)
    idx = np.arange(n)
    closed = np.array_equal(loop[0], loop[-1])
    yield "te_ccw", idx
    yield "te_cw", idx[::-1]
    # LE-start: L -> lower -> T(l) [T(u) if open or closed-duplicated] -> upper -> L
    lo, up = idx[le:], idx[:le]  # L..T_l ; T_u..(before L)
    yield "le_ccw", np.concatenate([lo, up])
    yield "le_ccw_bothL", np.concatenate([lo, up, [le]])
    yield "le_cw", np.concatenate([lo, up])[::-1]
    if closed:  # LE-start listing the closed TE once
        yield "le_ccw_teonce", np.concatenate([lo, up[1:]])


def DUP_dup_positions(order: np.ndarray, loop: np.ndarray, le: int):
    """Positions (in the file) of rows to repeat, by role."""
    n = len(order)
    pos_le = [int(i) for i in np.nonzero(order == le)[0]]
    ends = set(np.nonzero((order == 0) | (order == len(loop) - 1))[0].tolist())
    yield "none", []
    yield "le", pos_le[:1]
    yield "int_a", [n // 4]
    yield "int_b", [3 * n // 4]
    for e in sorted(ends):
        yield f"te@{e}", [e]
        yield f"te3@{e}", [e, e]
    if len(ends) >= 2:
        yield "te_both", sorted(ends)


def DUP_build(loop, le, order, dups, near=None):
    rows = [loop[i] for i in order]
    tags = list(order)
    for pos in sorted(dups, reverse=True):
        r = rows[pos].copy()
        if near is not None:
            r = r * (1 + near)
        rows.insert(pos + 1, r)
        tags.insert(pos + 1, tags[pos])
    return np.array(rows), tags


def DUP_expected(printed: np.ndarray, tags, loop_len: int):
    """Canonical Selig CCW loop of printed rows by index identity: first printed copy of
    each loop index (dups are copies of the same index)."""
    first = {}
    for k, t in enumerate(tags):
        first.setdefault(int(t), printed[k])
    return np.array([first[i] for i in range(loop_len) if i in first])


def dup_main(out_path: str):
    stats = collections.Counter()
    global stats2
    stats2 = collections.defaultdict(collections.Counter)
    bad = []
    for sname, mk in DUP_SECTIONS.items():
        loop, le = mk()
        for kname, order in DUP_kinds(loop, le):
            for dname, dups in DUP_dup_positions(order, loop, le):
                for near in (None, 1e-15, 1e-9):
                    if near is not None and not dname.startswith("te"):
                        continue
                    rows, tags = DUP_build(loop, le, order, dups, near)
                    for tname, (sc, deg, off) in DUP_TRANSFORMS.items():
                        if near is not None and tname == "far":
                            continue  # 1e-9 x |coord| at 1e4 is 1e-2 c: not a near duplicate
                        q = rot(rows * sc, deg) + np.array(off)
                        for f in DUP_FORMATS:
                            if near is not None and f != "repr":
                                continue
                            if tname in ("far", "tiny6") and f in (".5f", ".6f"):
                                continue  # the print cannot resolve the section
                            txt, printed = fmt(q, f)
                            exp = DUP_expected(printed, tags, len(loop))
                            # a printed row identical to its neighbour (print collision) is one point
                            keep = np.ones(len(exp), bool)
                            keep[1:] = np.any(exp[1:] != exp[:-1], axis=1)
                            exp = exp[keep]
                            key = (sname, kname, dname, near, tname, f)
                            try:
                                r = import_airfoil(txt, normalise=False, raise_on_error=False)
                            except AirfoilImportError as e:
                                stats["refused:" + e.code] += 1
                                continue
                            errs = [d.code for d in r.diagnostics if d.severity == "error"]
                            if errs:
                                stats["refused:" + errs[0]] += 1
                                continue
                            c = np.asarray(r.coordinates)
                            warned = "backwards_suspected" in r.codes()
                            mag = float(np.max(np.abs(printed)))
                            tol = 64 * np.finfo(float).eps * mag + 1e-300
                            if near == 1e-9:  # a distinct point 1e-9 c away: kept or merged
                                gt = float(np.hypot(*(exp[0] - exp[-1])))
                                gg = float(np.hypot(*(c[0] - c[-1])))
                                ok = (len(c) in (len(exp), len(exp) + 1, len(exp) + len(dups))
                                      and abs(gg - gt) <= 3e-9 * sc
                                      and sym_dist(c, exp) <= 3e-9 * sc)
                            else:
                                ok = c.shape == exp.shape and float(np.max(np.abs(c - exp))) <= tol
                            stats2[(sname, tname, f, kname[:2])][ok] += 1
                            if ok:
                                stats["correct"] += 1
                            else:
                                stats["misread_warned" if warned else "misread_silent"] += 1
                                gap_true = float(np.hypot(*(exp[0] - exp[-1])))
                                gap_got = float(np.hypot(*(c[0] - c[-1])))
                                bad.append(dict(key=list(map(str, key)), n_exp=len(exp), n_got=len(c),
                                                gap_true=gap_true, gap_got=gap_got, warned=warned,
                                                codes=sorted(set(r.codes()))))
    print(json.dumps(dict(stats), indent=1))
    print("bad", len(bad))
    for k in sorted(stats2):
        print("ACCEPTED", k, dict(stats2[k]))
    for b in bad[:40]:
        print(b)
    json.dump(dict(stats=dict(stats), bad=bad), open(out_path, "w"), indent=1)



# ---- R4.2 backward set

BACK_SECTIONS = {
    "naca0012o40": lambda: naca4(0, 0, .12, 40),
    "naca0012o160": lambda: naca4(0, 0, .12, 160),
    "naca0012o12": lambda: naca4(0, 0, .12, 12),
    "naca2412c100": lambda: naca4(.02, .4, .12, 100, closed=True),
    "naca4415o80": lambda: naca4(.04, .4, .15, 80),
    "naca0006o120": lambda: naca4(0, 0, .06, 120),
    "naca0004o60": lambda: naca4(0, 0, .04, 60),
    "naca6409c60": lambda: naca4(.06, .4, .09, 60, closed=True),
    "reflexed12": lambda: reflexed(.12, 60),
    "joukowski": lambda: joukowski(.1, .05, 60),
    "ellipse12": lambda: ellipse(.12, 60),
    "biconvex6": lambda: biconvex(.06, 0, 40),
    "biconvex6cam2": lambda: biconvex(.06, .02, 40),
    "wedgebase6": lambda: wedge_base(.06, 40),
    "wedgebase6b3": lambda: wedge_base(.06, 40, 3),
    "roundnose_base10": lambda: wedge_base(.10, 60, 0, "round"),
    "flatback25_5": lambda: flatback(.25, .05, 60),
    "flatback25_5b3": lambda: flatback(.25, .05, 60, 3),
    "flatback30_10": lambda: flatback(.30, .10, 60),
}
BACK_ANGLES = [0.0, 31.0, -64.0]


def BACK_forward_kinds(loop, le):
    n = len(loop)
    idx = np.arange(n)
    closed = np.array_equal(loop[0], loop[-1])
    yield "te_ccw", loop
    yield "te_cw", loop[::-1]
    lo, up = idx[le:], idx[:le]
    yield "le_ccw", loop[np.concatenate([lo, up])]
    yield "le_cw", loop[np.concatenate([lo, up])][::-1]
    if closed:
        yield "le_teonce", loop[np.concatenate([lo, up[1:]])]


def BACK_outcome(txt):
    try:
        r = import_airfoil(txt, raise_on_error=False)
    except AirfoilImportError as e:
        return "refused:" + e.code, None
    errs = [d.code for d in r.diagnostics if d.severity == "error"]
    if errs:
        return "refused:" + errs[0], r
    return ("warned" if "backwards_suspected" in r.codes() else "silent"), r


def back_main(out):
    rows = []
    summary = collections.Counter()
    for sname, mk in BACK_SECTIONS.items():
        loop, le = mk()
        o_ref, r_ref = BACK_outcome(fmt(loop, ".6f")[0])
        ref = np.asarray(r_ref.coordinates) if r_ref is not None and not o_ref.startswith("refused") else None
        if ref is None:  # reference by truth: the generator loop normalised by its own LE/TE
            te = 0.5 * (loop[0] + loop[-1])
            lep = loop[le]
            ch = te - lep
            c = float(np.hypot(*ch))
            u = ch / c
            R = np.array([[u[0], u[1]], [-u[1], u[0]]])
            ref = ((loop - lep) @ R.T) / c
        for fk, p in BACK_forward_kinds(loop, le):
            for sense, q0 in (("fwd", p), ("mirror", p * [-1, 1]), ("rot180", -p)):
                for ang in BACK_ANGLES:
                    q = rot(q0, ang)
                    o, r = BACK_outcome(fmt(q, ".6f")[0])
                    d = None
                    if r is not None and not o.startswith("refused"):
                        d = sym_dist(np.asarray(r.coordinates), ref)
                    same = d is not None and d <= 1e-4
                    tag = o if o.startswith("refused") else f"{o}:{'same' if same else 'DIFF'}"
                    summary[(sname, "fwd" if sense == "fwd" else "back", tag)] += 1
                    rows.append(dict(s=sname, kind=fk, sense=sense, ang=ang, o=o, d=d, ref=o_ref))
    by = collections.defaultdict(collections.Counter)
    for (s, fb, tag), n in summary.items():
        by[(s, fb)][tag] += n
    print(f"{'section':18s} ref-BACK_outcome   | forward | backward")
    refo = {r["s"]: r["ref"] for r in rows}
    for s in BACK_SECTIONS:
        print(f"{s:18s} {refo[s]:22s} F {dict(by[(s, 'fwd')])}\n{'':41s} B {dict(by[(s, 'back')])}")
    silent_diff = [r for r in rows if r["o"] == "silent" and (r["d"] is None or r["d"] > 1e-4)]
    print("SILENT DIFFERENT:", len(silent_diff))
    for r in silent_diff:
        print(r)
    json.dump(rows, open(out, "w"), indent=1, default=str)




if __name__ == "__main__":
    {"dup": dup_main, "back": back_main}[sys.argv[1]](sys.argv[2])
