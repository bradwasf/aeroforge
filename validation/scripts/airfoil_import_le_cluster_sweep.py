"""Adversarial sweep of LE-start airfoil files against their TE-start twins (issue #244).

Every section below is written with its rows rounded to 4, 5 and 6 decimals, rotated by 0°, 31°
and -17°, plain and with one TE row (upper or lower) repeated 1, 2, 3 or 5 printed units away
in each of 8 directions, in six orders: TE-start (``te_ccw``, ``te_cw``) and LE-start
(``le_ccw``, ``le_cw`` and both with the LE row repeated at the end).

Each LE-start file is labelled against the TE-start file of the same rows (``te_ccw``, same
variant, decimals and angle):

- ``refused``: an error diagnostic or exception;
- ``flagged``: imported, but with ``backwards_suspected``;
- ``noref``: imported, but the TE-start twin is refused or flagged;
- ``correct``: both imported, contours within 1e-4 c (normalised chord), symmetric distance
  over vertices and segment midpoints;
- ``mis-split``: both imported, contours more than 1e-4 c apart.

Run from the repository root (CPU-heavy: ~280k imports):

  python validation/scripts/airfoil_import_le_cluster_sweep.py run OUT.json [--procs 4]
  python validation/scripts/airfoil_import_le_cluster_sweep.py compare BASE.json NEW.json

``run`` uses the aeroforge importer that is importable; to sweep another version, check that
version's ``python/aeroforge/airfoil/importer.py`` out in place first. ``compare`` prints the
label totals, the transitions BASE → NEW, the number of TE-start files whose outcome changed
and the remaining mis-splits grouped by case.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import multiprocessing as mp
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import airfoil_import_r4_study as S

DECIMALS = (4, 5, 6)
ANGLES = (0.0, 31.0, -17.0)
MULTS = (1, 2, 3, 5)
DIRECTIONS = ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1))
SHAPE_TOL = 1e-4  # contour distance, normalised chord


def _cos_x(n: int) -> np.ndarray:
    return 0.5 * (1 - np.cos(np.linspace(0, math.pi, n + 1)))


def _custom(yc_f: Callable, yt_f: Callable, n: int):
    x = _cos_x(n)
    yc, yt = yc_f(x), yt_f(x)
    th = np.arctan(np.gradient(yc, x))
    return S.loop_from(
        x - yt * np.sin(th), yc + yt * np.cos(th), x + yt * np.sin(th), yc - yt * np.cos(th)
    )


def _lowre(n: int):
    """S1223-like: 8.5 % camber at 0.3, 12 % thick, concave lower aft."""

    def yt(x):
        return (
            5 * 0.12 * (0.2969 * np.sqrt(x) - 0.126 * x - 0.3516 * x**2 + 0.2843 * x**3)
            - 5 * 0.12 * 0.1036 * x**4
        )

    def yc(x):
        return np.where(
            x < 0.3, 0.085 / 0.09 * (0.6 * x - x**2), 0.085 / 0.49 * (0.4 + 0.6 * x - x**2)
        )

    return _custom(yc, yt, n)


def _thinplate(n: int, gap: float = 0.0):
    """Cambered thin plate, 3 % thick, 6 % camber, optional blunt TE."""

    def yt(x):
        return 0.015 * np.sqrt(np.clip(x, 0, 1)) * (1 - 0.6 * x) + 0.5 * gap * x

    def yc(x):
        return 0.24 * x * (1 - x)

    return _custom(yc, yt, n)


def _base_uneven(loop: np.ndarray, le: int, fr: list[float]):
    """An open TE closed through base points at fractions ``fr`` (0 lower, 1 upper corner)."""
    tu, tl = loop[0], loop[-1]
    f = np.asarray(sorted(fr))
    base = tl + f[:, None] * (tu - tl)
    hi = f > 0.5
    return np.vstack([base[hi], loop, base[~hi]]), le + int(hi.sum())


def sections() -> dict[str, Callable]:
    out: dict[str, Callable] = {}
    for n in (12, 24, 40, 80, 160):
        out[f"0012o{n}"] = lambda n=n: S.naca4(0, 0, 0.12, n)
        out[f"0012c{n}"] = lambda n=n: S.naca4(0, 0, 0.12, n, closed=True)
    four = {
        "0024": (0, 0, 0.24),
        "4430": (0.04, 0.4, 0.30),
        "6412": (0.06, 0.4, 0.12),
        "9412": (0.09, 0.4, 0.12),
        "8304": (0.08, 0.3, 0.04),
        "2412": (0.02, 0.4, 0.12),
        "6409": (0.06, 0.4, 0.09),
    }
    for name, (m, p, t) in four.items():
        for n in (30, 80):
            out[f"{name}o{n}"] = lambda m=m, p=p, t=t, n=n: S.naca4(m, p, t, n)
            out[f"{name}c{n}"] = lambda m=m, p=p, t=t, n=n: S.naca4(m, p, t, n, closed=True)
    for g in (2e-5, 1e-4, 5e-4, 0.005, 0.02, 0.05, 0.1):
        out[f"0018gap{g}"] = lambda g=g: S.naca4(0, 0, 0.18, 60, closed=True, gap=g)
        out[f"6418gap{g}"] = lambda g=g: S.naca4(0.06, 0.4, 0.18, 60, closed=True, gap=g)
    for k in (1, 2, 3, 5):
        out[f"flat25b{k}"] = lambda k=k: S.flatback(0.25, 0.05, 60, k)
        out[f"flat35b{k}"] = lambda k=k: S.flatback(0.35, 0.10, 60, k)
        out[f"camflat_b{k}"] = lambda k=k: S.close_base(
            *S.naca4(0.04, 0.4, 0.25, 60, closed=True, gap=0.05), k
        )
    uneven = {"unevenA": [0.1, 0.3, 0.8], "unevenB": [0.05, 0.9], "unevenC": [0.2, 0.4, 0.6, 0.95]}
    for nm, fr in uneven.items():
        out[f"flat_{nm}"] = lambda fr=fr: _base_uneven(
            *S.naca4(0, 0, 0.25, 60, closed=True, gap=0.05), fr
        )
        out[f"camflat_{nm}"] = lambda fr=fr: _base_uneven(
            *S.naca4(0.05, 0.4, 0.2, 60, closed=True, gap=0.03), fr
        )
    out["lowre80"] = lambda: _lowre(80)
    out["lowre40"] = lambda: _lowre(40)
    out["plate60"] = lambda: _thinplate(60)
    out["plate60gap"] = lambda: _thinplate(60, 0.004)
    out["reflexed"] = lambda: S.reflexed(0.12, 60)
    out["joukowski"] = lambda: S.joukowski(0.1, 0.05, 60)
    out["wedgeb3"] = lambda: S.wedge_base(0.06, 40, 3)
    out["roundnose_base"] = lambda: S.wedge_base(0.10, 60, 0, "round")
    return out


def te_variants(loop: np.ndarray, le: int, dec: int) -> Iterator[tuple[str, np.ndarray, int]]:
    """The section, and the section with one TE row repeated near itself."""
    u = 10.0**-dec
    yield "plain", loop, le
    for mult in MULTS:
        for d in DIRECTIONS:
            dv = np.array(d, float) * mult * u
            yield f"repL{mult}({d[0]},{d[1]})", np.vstack([loop, loop[-1] + dv]), le
            yield f"repU{mult}({d[0]},{d[1]})", np.vstack([loop[0] + dv, loop]), le + 1
    if np.allclose(loop[0], loop[-1]):  # a sharp TE written as two rows one unit apart
        yield "splitTE", np.vstack([loop[0] + [0, u], loop[1:-1], loop[-1] - [0, u]]), le


def orders(loop: np.ndarray, le: int) -> Iterator[tuple[str, np.ndarray]]:
    closed = np.allclose(loop[0], loop[-1])
    yield "te_ccw", loop
    yield "te_cw", loop[::-1]
    body = loop[:-1] if closed else loop
    idx = np.arange(len(body))
    le_ccw = body[np.concatenate([idx[le:], idx[:le]])]
    yield "le_ccw", le_ccw
    yield "le_cw", le_ccw[::-1]
    yield "le_ccw_dupLE", np.vstack([le_ccw, le_ccw[:1]])
    yield "le_cw_dupLE", np.vstack([le_ccw[::-1], le_ccw[-1:]])


def _import(txt: str):
    """(status, coordinates, te_gap, codes); status 'ok', 'flagged' or 'refused:<code>'."""
    from aeroforge.airfoil import AirfoilImportError, import_airfoil

    try:
        r = import_airfoil(txt, raise_on_error=False)
    except AirfoilImportError as e:
        return "refused:" + e.code, None, None, ()
    codes = tuple(r.codes())
    errs = [d.code for d in r.diagnostics if d.severity == "error"]
    if errs:
        return "refused:" + errs[0], None, None, codes
    status = "flagged" if "backwards_suspected" in codes else "ok"
    return status, np.asarray(r.coordinates), float(r.te_gap), codes


def _digest(res) -> str:
    status, xy, gap, codes = res
    h = hashlib.sha256(f"{status}|{','.join(codes)}|{gap!r}".encode())
    if xy is not None:
        h.update(np.ascontiguousarray(xy).tobytes())
    return h.hexdigest()[:16]


def _section_records(sname: str) -> dict[str, list]:
    out: dict[str, list] = {}
    loop0, le0 = sections()[sname]()
    for dec in DECIMALS:
        for vname, loop, le in te_variants(loop0, le0, dec):
            ords = dict(orders(loop, le))
            for ang in ANGLES:
                res = {
                    o: _import(S.fmt(S.rot(rows, ang), f".{dec}f")[0]) for o, rows in ords.items()
                }
                twin = res["te_ccw"]
                for o, r in res.items():
                    if r[0].startswith("refused"):
                        label = "refused"
                    elif r[0] == "flagged":
                        label = "flagged"
                    elif not o.startswith("le"):
                        label = "te"
                    elif twin[0] != "ok":
                        label = "noref"
                    else:
                        far = S.sym_dist(r[1], twin[1]) > SHAPE_TOL
                        label = "mis-split" if far else "correct"
                    gap = None if r[2] is None else round(r[2], 9)
                    out[f"{sname}|{dec}|{vname}|{o}|{ang:g}"] = [r[0], label, gap, _digest(r)]
    return out


def run(out_path: str, procs: int) -> None:
    names = list(sections())
    recs: dict[str, list] = {}
    with mp.Pool(procs) as pool:
        for part in pool.imap_unordered(_section_records, names):
            recs.update(part)
    Path(out_path).write_text(json.dumps(recs, sort_keys=True))
    labels = collections.Counter(v[1] for k, v in recs.items() if "|le" in k)
    print(len(recs), "files;", "LE-start labels:", dict(sorted(labels.items())))


def compare(base_path: str, new_path: str) -> None:
    base = json.loads(Path(base_path).read_text())
    new = json.loads(Path(new_path).read_text())
    if set(base) != set(new):
        raise SystemExit("the two sweeps cover different files")
    le = [k for k in new if k.split("|")[3].startswith("le")]
    te = [k for k in new if not k.split("|")[3].startswith("le")]
    te_changed = [k for k in te if base[k][3] != new[k][3]]
    print(f"files: {len(new)} ({len(le)} LE-start, {len(te)} TE-start)")
    print(f"TE-start files with any change: {len(te_changed)}")
    print("LE-start labels (base → new):")
    tb = collections.Counter(base[k][1] for k in le)
    tn = collections.Counter(new[k][1] for k in le)
    for lab in ("correct", "mis-split", "noref", "flagged", "refused"):
        print(f"  {lab:10s} {tb[lab]:7d} {tn[lab]:7d}")
    trans = collections.Counter((base[k][1], new[k][1]) for k in le if base[k][1] != new[k][1])
    print("transitions:")
    for (a, b), n in sorted(trans.items()):
        print(f"  {a:10s} → {b:10s} {n:6d}")
    accepted = ("correct", "mis-split", "noref")
    unsafe = {
        "correct → mis-split": sum(
            base[k][1] == "correct" and new[k][1] == "mis-split" for k in le
        ),
        "not accepted → accepted": sum(
            base[k][1] in ("refused", "flagged") and new[k][1] in accepted for k in le
        ),
    }
    print("safety:", unsafe)
    same_label = sum(base[k][1] == new[k][1] and base[k][3] != new[k][3] for k in le)
    print(
        f"LE-start files with the same label but another outcome (code or diagnostics): {same_label}"
    )
    cases = collections.defaultdict(list)
    for k in le:
        if new[k][1] == "mis-split":
            s, dec, v, o, ang = k.split("|")
            cases[(s, dec, v, ang)].append(o)
    print(f"remaining mis-splits: {sum(map(len, cases.values()))} files in {len(cases)} cases")
    for c in sorted(cases):
        print("  ", "|".join(c), ",".join(sorted(cases[c])))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("out")
    r.add_argument("--procs", type=int, default=4)
    c = sub.add_parser("compare")
    c.add_argument("base")
    c.add_argument("new")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.out, a.procs)
    else:
        compare(a.base, a.new)


if __name__ == "__main__":
    main()
