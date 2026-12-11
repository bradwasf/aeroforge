"""Measured rates of the backwards-section heuristic (fix round 2, VB-4; re-run for fix round 3, VC-2).

Imports every section of a corpus forwards (as written, rotated 8°, and as an LE-start loop) and
backwards (mirrored in x; rotated 165°, 180° and 195°; mirrored and rotated LE-start loops)
through ``import_airfoil`` with default settings, and counts the outcome of each file:
accepted, warned (``backwards_suspected``) or refused (with its code).

Usage, from the repository root::

    uv run python validation/cross_checks/airfoil_backwards_rates.py [families.npz]

``families.npz`` (optional) holds extra Selig loops keyed ``<family>:<section>/<stations>``
(families ``n6``, ``mod``, others counted as CST / PARSEC); the fix-round-2 measurement used 99 sections written by the families code of
``feat/airfoil-families`` (NACA 6-series, modified 4-digit, CST and PARSEC), which is not on
this branch. Without it the families rows are absent and the totals smaller.
"""

from __future__ import annotations

import collections
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import verify_airfoil_import_r2 as V
from airfoil_import_corpus import CASES

from aeroforge.airfoil import AirfoilImportError, import_airfoil
from aeroforge.airfoil.checks import ROUND_END_DEG, WEDGE_END_DEG, backwards_verdict
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge
from aeroforge.geometry.airfoil import naca4, naca5, naca_thickness_closed


def _loop(up: np.ndarray, lo: np.ndarray) -> np.ndarray:  # both LE -> TE
    return np.vstack([up[::-1], lo[1:]])


def _plate(t: float, bevel_up: float, bevel_lo: float, nose: str = "round", n: int = 120,
           nn: int = 25) -> np.ndarray:
    """Plate of thickness t; a positive bevel closes that surface to the other one over the
    bevel length, a negative one closes it to the camber line; nose round, 4:1 elliptic or a
    sharp symmetric wedge over 4t."""
    r = t / 2
    if nose == "round":
        a = np.linspace(math.pi, math.pi / 2, nn)
        nup, x0 = np.column_stack([r + r * np.cos(a), r * np.sin(a)]), r
    elif nose == "ellipse":
        a = np.linspace(math.pi, math.pi / 2, nn)
        nup, x0 = np.column_stack([4 * r + 4 * r * np.cos(a), r * np.sin(a)]), 4 * r
    else:
        x0 = 4 * t
        nup = np.column_stack([np.linspace(0, x0, nn), np.linspace(0, r, nn)])
    x = np.linspace(x0, 1, n)[1:]

    def surf(b: float, s: float) -> np.ndarray:
        if b == 0:
            return np.full_like(x, s * r)
        drop = 2 * r if b > 0 else r
        return np.where(x > 1 - abs(b), s * r - s * drop * (x - (1 - abs(b))) / abs(b), s * r)

    up = np.vstack([nup, np.column_stack([x, surf(bevel_up, 1)])])
    lo = np.vstack([nup * [1, -1], np.column_stack([x, surf(bevel_lo, -1)])])
    return _loop(up, lo)


def corpus(families: str | None = None) -> dict[str, np.ndarray]:
    s: dict[str, np.ndarray] = {}
    for code in ["0006", "0009", "0012", "0015", "0018", "0021", "0024", "0030", "0035", "1408",
                 "2412", "2415", "4412", "4415", "4418", "6409", "6412", "9412", "8318", "2424",
                 "4424", "6424", "9409", "9424", "0004"]:
        for cl in (False, True):
            for n in (12, 40, 120):
                s[f"naca{code}{'c' if cl else ''}/{n}"] = naca4(code, n, closed_te=cl).selig()
    for code in ["23012", "23015", "23021", "24112", "25012", "44012", "23112"]:
        for n in (12, 40):
            try:
                s[f"naca{code}/{n}"] = naca5(code, n).selig()
            except Exception:  # codes the 5-digit generator does not define are skipped
                pass
    for eps in (0.02, 0.05, 0.1, 0.15, 0.25):
        for mu in (0.0, 0.03, 0.08):
            for kn in (1.7, 1.78, 1.82, 1.9, 1.95, 1.98):
                for n in (40, 160):
                    s[f"kt e{eps} m{mu} k{kn}/{n}"] = V._karman_trefftz(eps, mu, kn, n)
    for t in (0.01, 0.02, 0.03, 0.05, 0.08):
        for bu, bl in ((0.1, 0), (0.05, 0), (0.2, 0), (-0.05, -0.05), (-0.1, -0.1), (0, 0)):
            for nose in ("round", "ellipse", "sharp"):
                s[f"plate t{t} b{bu},{bl} {nose}"] = _plate(t, bu, bl, nose)
    for k, f in V.FORWARD.items():
        s["fwd:" + k] = f()
    for g in (0.0, 0.02, 0.05, 0.1, 0.15, 0.24, 0.35):
        s[f"flatback{g}"] = V._flatback(g)
    for k, (au, al, dz) in {
        "cst_a": ([0.13, 0.12, 0.17, 0.15, 0.20], [-0.13, -0.15, -0.20, -0.05, 0.25], 0.005),
        "cst_thin": ([0.05] * 4, [-0.05] * 4, 0.0),
        "cst_sym": ([0.17] * 6, [-0.17] * 6, 0.0),
        "cst_fb": ([0.2] * 5, [-0.2] * 5, 0.04),
    }.items():
        for n in (20, 80, 160):
            s[f"{k}/{n}"] = V._cst(au, al, n, dz)
    th = np.linspace(0, math.pi, 81)
    x = 0.5 * (1 - np.cos(th))
    for t in (0.06, 0.12, 0.2, 0.3):
        y = t / 2 * np.sin(th)
        s[f"ellipse t{t}"] = _loop(np.column_stack([x, y]), np.column_stack([x, -y]))
        y = y * (1 - 0.6 * x)
        s[f"egg t{t}"] = _loop(np.column_stack([x, y]), np.column_stack([x, -y]))
    for rte in (0.002, 0.005):  # NACA 0012 (closed TE) ending in a quarter circle of radius rte
        xc = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 101)))
        yt = naca_thickness_closed(xc, 0.12)
        k = int(np.nonzero(yt >= rte)[0][-1])
        ph = np.linspace(0, math.pi / 2, 13)[1:]
        up = np.vstack([np.column_stack([xc[: k + 1], yt[: k + 1]]),
                        np.column_stack([xc[k] + yt[k] * np.sin(ph), yt[k] * np.cos(ph)])])
        s[f"naca0012 roundte{rte}"] = _loop(up, up * [1, -1])
    for c in CASES:
        if c.file == "diamond_sharp_le.dat":
            s["diamond"] = c.reference()
    if families:
        fam = np.load(families)
        for k in fam.files:
            s["fam:" + k] = fam[k]
    return s


def _le_start(p: np.ndarray) -> np.ndarray:
    n = int(np.argmin(p[:, 0]))
    return np.vstack([p[n:], p[:n]])


VARIANTS = {
    "fwd": (False, lambda p: p),
    "fwd_rot8": (False, lambda p: V._rot(p, 8)),
    "fwd_lestart": (False, _le_start),
    "mirror": (True, V._mirror),
    "rot180": (True, lambda p: V._rot(p, 180)),
    "rot165": (True, lambda p: V._rot(p, 165)),
    "rot195": (True, lambda p: V._rot(p, 195)),
    "mirror_lestart": (True, lambda p: V._mirror(_le_start(p))),
    "rot180_lestart": (True, lambda p: V._rot(_le_start(p), 180)),
}


def group(name: str) -> str:
    if name.startswith("fam:"):
        fam = name.split(":")[1]  # keys are fam:<family>:<section>/<stations>
        return {"mod": "families: modified 4-digit", "n6": "families: NACA 6-series"}.get(
            fam, "families: CST / PARSEC")
    if name.startswith("fwd:"):
        return "verifier FORWARD set"
    if name.startswith("plate"):
        return "plates, sharp nose" if name.endswith("sharp") else "plates, round/elliptic nose"
    for k, g in (("naca", "NACA 4/5-digit"), ("kt", "Kármán–Trefftz"), ("cst", "CST"),
                 ("flatback", "flatback"), ("ellipse", "ellipse"), ("egg", "egg"),
                 ("diamond", "diamond")):
        if name.startswith(k):
            return g
    return name


def main() -> None:
    tab: dict[tuple[str, bool], collections.Counter[str]] = collections.defaultdict(
        collections.Counter)
    odd: list[tuple[str, str, str]] = []
    # margins of the rules on the loop the importer checked: (value, file) extremes
    fwd_ratio: dict[str, tuple[float, str]] = {}  # forward, not a plate: largest w_TE/w_far
    fwd_angle: dict[str, tuple[float, str]] = {}  # forward: largest local angle at the ends
    back_ratio: dict[str, tuple[float, str]] = {}  # backward, not a plate, not rule A: smallest
    warned_fwd: list[str] = []
    silent_fwd: collections.Counter[str] = collections.Counter()  # why a forward file was silent
    for name, p in corpus(sys.argv[1] if len(sys.argv) > 1 else None).items():
        for vn, (back, f) in VARIANTS.items():
            q = f(np.asarray(p, float))
            try:
                r = import_airfoil(V._text(q), raise_on_error=False)
            except AirfoilImportError as e:  # refused before the checks
                o, d = "refused:" + e.code, None
            else:
                errs = [x for x in r.diagnostics if x.severity == "error"]
                o = ("refused:" + errs[0].code if errs else
                     "warned" if "backwards_suspected" in r.codes() else "accepted")
                c = np.asarray(r.coordinates, float)
                d = backwards_verdict(c, find_leading_edge(c, LoopSpline(c)).index)[1]
            for g in (group(name), "ALL"):
                tab[(g, back)][o] += 1
            if d is None:
                if not back and o.startswith("refused"):
                    odd.append((name, vn, o))
                continue
            if (back and o == "accepted") or (not back and o.startswith("refused")):
                why = (f"orientation-invariant, distance {d['orientation_distance']:.1e}"
                       if d.get("orientation_invariant") else "")
                odd.append((name, vn, o, why))
            if o == "accepted" and not back:
                silent_fwd[("invariant" if d.get("orientation_invariant") else
                            "clearly forward by rule " + d["clearly_forward"])] += 1
            tag, g = f"{name} [{vn}]", group(name)
            if not back:
                if o == "warned":
                    warned_fwd.append(tag)
                fwd_angle[g] = max(fwd_angle.get(g, (-math.inf, "")), (d["te_end_angle_deg"], tag))
                if not d["plate"]:
                    fwd_ratio[g] = max(fwd_ratio.get(g, (-math.inf, "")), (d["ratio"], tag))
            elif not d["plate"] and not (d["te_end_angle_deg"] >= ROUND_END_DEG
                                         and d["far_end_angle_deg"] <= WEDGE_END_DEG):
                back_ratio[g] = min(back_ratio.get(g, (math.inf, "")), (d["ratio"], tag))
    for (g, back), c in sorted(tab.items()):
        print(f"{g:30s} {'backward' if back else 'forward ':8s} n={sum(c.values()):5d}  "
              + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
    print("\nforward files refused, backward files accepted silently:")
    for o in odd:
        print("  ", *o)
    print("\nforward files accepted silently, by reason:", dict(silent_fwd))
    print("\nforward files warned:")
    for t in warned_fwd:
        print("  ", t)
    print("\nmargins per group, on the loop the importer checked (value, file):")
    print("  forward, not a plate: largest end-wedge ratio w_TE/w_far")
    for g, v in sorted(fwd_ratio.items()):
        print(f"    {g:30s} {v[0]:8.3f}  {v[1]}")
    print("  forward: largest local angle at the loop's ends (deg)")
    for g, v in sorted(fwd_angle.items()):
        print(f"    {g:30s} {v[0]:8.1f}  {v[1]}")
    print("  backward, not a plate, not caught by rule A: smallest end-wedge ratio")
    for g, v in sorted(back_ratio.items()):
        print(f"    {g:30s} {v[0]:8.3f}  {v[1]}")

if __name__ == "__main__":
    main()
