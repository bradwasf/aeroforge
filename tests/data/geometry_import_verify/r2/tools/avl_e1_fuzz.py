"""E1 campaign (verify/geometry-import-r2, GI-V1): every file export_avl writes loads in AVL 3.52.

Seeded generator of AVL files (the verifier's own, written from the AVL doc) and of canonical
model mutations. For each case the importer reads the file (units "m"); the model (optionally
mutated: NACA 5-digit sections, cambered 4-digit NACA on a surface defined toward −y,
coordinate airfoils with up to 60 001 points) is exported three ways: with the import's
hints, with structural hints stripped (lattice kept), and with no hints. Each export must:

* have AIRFOIL blocks of ≤ 299 points with no repeated consecutive point;
* LOAD in AVL with no "overflow", "Error", "STOP", "SEGSPL", "LEFIND" or "SINVRT";
* give a finite CLtot from OPER/X within 60 s;
* list a ``losses`` entry for every airfoil not written as AVL's own NACA keyword or as the
  identical coordinates (5-digit NACA, > 299 points, repeated points, cambered 4-digit NACA on
  a surface whose AVL top is the canonical lower side).

Usage: python avl_e1_fuzz.py <workdir> <out.json> <first_seed> <n_cases> [workers]
"""

from __future__ import annotations

import itertools
import json
import math
import random
import re
import sys
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # tests/: round-1 helpers
from _verify_gi_avl import run_st
from avl_r2_lib import BAD_LOAD, airfoil_blocks, load_messages, strip_structural_hints

NACA4 = ["0012", "0008", "2412", "4412", "6409", "2415", "4415", "1408", "0015", "3612"]
NACA5 = ["23012", "23015", "21012", "24012", "25015", "44012", "33018"]
NPTS = [10, 40, 120, 149, 150, 200, 1000, 5000, 30000]


def _naca4_coords(code: str, n: int, te: str) -> list[tuple[float, float]]:
    """Analytic NACA 4-digit (NACA TR-460 equations), n cosine intervals per side, Selig
    order. te: 'open' (NACA), 'closed' (last thickness coefficient −0.1036), 'blunt' (2×)."""
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    a4 = {"open": -0.1015, "closed": -0.1036, "blunt": -0.06}[te]
    pts_u, pts_l = [], []
    for i in range(n + 1):
        x = 0.5 * (1 - math.cos(math.pi * i / n))
        yt = (
            5 * t * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 + a4 * x**4)
        )
        if m > 0:
            yc = (
                m / p**2 * (2 * p * x - x * x)
                if x < p
                else m / (1 - p) ** 2 * (1 - 2 * p + 2 * p * x - x * x)
            )
            dy = 2 * m / p**2 * (p - x) if x < p else 2 * m / (1 - p) ** 2 * (p - x)
        else:
            yc = dy = 0.0
        th = math.atan(dy)
        pts_u.append((x - yt * math.sin(th), yc + yt * math.cos(th)))
        pts_l.append((x + yt * math.sin(th), yc - yt * math.cos(th)))
    return pts_u[::-1] + pts_l[1:]


def gen_case(seed: int) -> dict:
    rnd = random.Random(seed)
    lines = [f"E1 fuzz case {seed}", "0.0", "0 0 0.0", "10.0 1.0 10.0", "0.25 0.0 0.0", "0.0"]
    meta = {"seed": seed, "surfaces": []}
    for si in range(rnd.randint(1, 3)):
        d = rnd.choice([1, -1])
        nsec = rnd.randint(2, 6)
        y0 = d * rnd.choice([0.0, 0.0, 0.3, 1.0])
        ydup = rnd.choice([None, 0.0, "abut", "gap"])
        if ydup == "abut":
            ydup = y0
        elif ydup == "gap":
            ydup = y0 - d * rnd.uniform(0.05, 0.5)
        if ydup == 0.0 and y0 * d < 0:  # keep the image from overlapping
            ydup = None
        x0 = 4.0 * si
        # ≥ 4 spanwise vortices per section interval (AVL refuses fewer: "Cannot adjust
        # spanwise spacing"; verifier generator error in the first run, which used 8 in all)
        lines += ["#", "SURFACE", f"S{si}", f"6 1.0 {4 * nsec} 1.0"]
        if ydup is not None:
            lines += ["YDUPLICATE", repr(float(ydup))]
        y, z, x = y0, 0.0, x0
        secs = []
        for k in range(nsec):
            if k:
                y += d * rnd.uniform(0.4, 1.5)
                z += rnd.uniform(-0.1, 0.4)
                x += rnd.uniform(0.0, 0.4)
            chord = rnd.uniform(0.3, 1.2)
            ainc = rnd.uniform(-3, 3)
            lines += ["SECTION", f"{x!r} {y!r} {z!r} {chord!r} {ainc!r}"]
            kind = rnd.choice(["naca", "naca", "coords"])
            if kind == "naca":
                code = rnd.choice(NACA4)
                lines += ["NACA", code]
                secs.append(("naca", code))
            else:
                n = rnd.choice(NPTS)
                te = rnd.choice(["open", "closed", "blunt"])
                c = _naca4_coords(rnd.choice(NACA4), n, te)
                if (
                    rnd.random() < 0.08
                ):  # a repeated consecutive point (the importer refuses it, typed)
                    j = rnd.randrange(1, len(c) - 1)
                    c.insert(j, c[j])
                lines.append("AIRFOIL")
                lines += [f"{px!r} {py!r}" for px, py in c]
                secs.append(("coords", len(c)))
        meta["surfaces"].append({"dir": d, "ydup": ydup, "sections": secs})
    mut = []
    if rnd.random() < 0.35:
        mut.append(("naca5", rnd.choice(NACA5)))
    if rnd.random() < 0.25:
        mut.append(("naca4_on_port", rnd.choice(["2412", "4412", "6409"])))
    if rnd.random() < 0.2:
        mut.append(("dense", rnd.choice([300, 401, 2001, 60001])))
    if rnd.random() < 0.2:
        mut.append(("dup_point", rnd.choice([41, 201, 401])))
    meta["mutations"] = mut
    return {"text": "\n".join(lines) + "\n", "meta": meta, "rnd": rnd.random()}


def _sigma(w) -> float:
    les = [np.array(s.leading_edge) for s in w.sections]
    for a, b in itertools.pairwise(les):
        dd = b - a
        if abs(dd[1]) > 1e-12 * max(1.0, float(np.abs(dd).max())):
            return math.copysign(1.0, dd[1])
    return math.copysign(1.0, (les[1] - les[0])[2])


def mutate(model, mut, seed, pair_members: set[str]):
    from aeroforge.geometry.airfoil import naca
    from aeroforge.model import Airfoil

    rnd = random.Random(seed * 7 + 1)
    m = model.model_copy(deep=True)
    # only wings that are not YDUPLICATE-pair members, so the pair stays an exact image
    wings = [w for wid, w in m.geometry.wings.items() if wid not in pair_members]
    if not wings:
        return m
    for kind, arg in mut:
        if kind == "naca5":
            m.airfoils["v_f5"] = Airfoil(naca=arg)
            w = rnd.choice(wings)
            for s in w.sections:
                s.airfoil = "v_f5"
        elif kind == "naca4_on_port":
            port = [w for w in wings if _sigma(w) < 0]
            if port:
                m.airfoils["v_n4"] = Airfoil(naca=arg)
                for s in rnd.choice(port).sections:
                    s.airfoil = "v_n4"
        elif kind == "dense":
            n = (arg - 1) // 2
            c = naca("4415", n).selig()
            m.airfoils["v_dense"] = Airfoil(coordinates=[(float(x), float(y)) for x, y in c])
            w = rnd.choice(wings)
            s = rnd.choice(w.sections)
            s.airfoil = "v_dense"
        elif kind == "dup_point":
            c = [tuple(map(float, p)) for p in naca("2412", (arg - 1) // 2).selig()]
            j = rnd.randrange(1, len(c) - 1)
            c.insert(j, c[j])
            m.airfoils["v_dup"] = Airfoil(coordinates=c)
            for s in rnd.choice(wings).sections:
                s.airfoil = "v_dup"
    return m


_INV = re.compile(r"NACA (\d{4}) inverted")


def naca_writable(af, flip: bool) -> bool:
    """AVL's own NACA keyword reproduces the section on this surface: a 4-digit NACA where
    AVL's top is the canonical top (or a symmetric one), or the importer's stored "NACA xxxx
    inverted" coordinates on a surface whose AVL top is the canonical lower side."""
    if af.naca is not None:
        return len(af.naca) == 4 and (not flip or af.naca[0] == "0")
    return flip and bool(_INV.match(af.source or ""))


def expected_naca_count(model, skip: set[str] = frozenset()) -> int:
    return sum(
        naca_writable(model.airfoils[s.airfoil], _sigma(w) < 0)
        for wid, w in model.geometry.wings.items()
        if wid not in skip
        for s in w.sections
    )


def needs_loss(model, skip: set[str] = frozenset()) -> dict[str, str]:
    """Airfoil ids that cannot be written as AVL's NACA keyword or identical coordinates
    (wings in ``skip`` are not written: YDUPLICATE images re-joined from hints)."""
    out = {}
    for wid, w in model.geometry.wings.items():
        if wid in skip:
            continue
        flip = _sigma(w) < 0
        for s in w.sections:
            af = model.airfoils[s.airfoil]
            if naca_writable(af, flip):
                continue
            if af.naca is not None:
                if len(af.naca) == 5:
                    out[s.airfoil] = "5-digit NACA"
                elif flip and af.naca[0] != "0":
                    out[s.airfoil] = "cambered 4-digit NACA on a surface toward -y"
            else:
                c = np.asarray(af.coordinates)
                if len(c) > 299:
                    out[s.airfoil] = f"{len(c)} points"
                elif np.any(np.all(np.diff(c, axis=0) == 0, axis=1)):
                    out[s.airfoil] = "repeated consecutive point"
    return out


def check_export(work: Path, name: str, ex, need: dict[str, str], n_naca: int) -> list[str]:
    fails = []
    got = sum(1 for ln in ex.avl_text.splitlines() if ln.strip() == "NACA")
    if got != n_naca:
        fails.append(f"{got} NACA keyword sections, expected {n_naca}")
    for b in airfoil_blocks(ex.avl_text):
        if len(b) > 299:
            fails.append(f"AIRFOIL block of {len(b)} points")
        if any(b[i] == b[i + 1] for i in range(len(b) - 1)):
            fails.append("repeated consecutive point in AIRFOIL block")
    for aid, why in need.items():
        if not any(f"airfoil {aid}" in x for x in ex.losses):
            fails.append(f"no loss entry for airfoil {aid} ({why})")
    (work / name).write_text(ex.avl_text)
    msg = load_messages(work, name)
    bad = sorted(set(m.group(0) for m in BAD_LOAD.finditer(msg)))
    if bad:
        fails.append(f"LOAD messages {bad}")
    try:
        v = run_st(work, name, timeout=60.0)
        cl = v["tot:CLtot"][0]
        if not math.isfinite(cl):
            fails.append(f"CLtot {cl}")
    except Exception as e:
        fails.append(f"OPER/X: {type(e).__name__}: {str(e)[:200]}")
    return fails


def run_case(work: Path, seed: int) -> dict:
    from aeroforge.io import GeometryImportError, export_avl, import_geometry

    t0 = time.time()
    c = gen_case(seed)
    d = work / f"case{seed}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "src.avl").write_text(c["text"])
    res = {"seed": seed, "meta": c["meta"], "exports": {}}
    try:
        r = import_geometry(d / "src.avl", units="m")
    except GeometryImportError as e:
        res["import"] = f"refused: {e}"[:300]
        return res
    except Exception as e:
        res["import"] = f"UNTYPED {type(e).__name__}: {e}"[:300]
        return res
    res["import"] = "ok"
    h = r.solver_hints["avl"]
    try:
        pm = {w for w, sh in h["surfaces"].items() if sh.get("ydup_pair") or sh.get("ydup_of")}
        m = mutate(r.model, c["meta"]["mutations"], seed, pm)
    except Exception as e:
        res["mutate"] = f"{type(e).__name__}: {e}"[:300]
        m = r.model
    joined = {sh["ydup_pair"]["dup"] for sh in h["surfaces"].values() if sh.get("ydup_pair")}
    res["need_loss"] = needs_loss(m)
    for tag, hh in (("hints", h), ("stripped", strip_structural_hints(h)), ("none", None)):
        try:
            ex = export_avl(m, hints=hh)
        except Exception as e:
            res["exports"][tag] = [f"export raised {type(e).__name__}: {str(e)[:200]}"]
            continue
        sk = joined if tag == "hints" else set()
        res["exports"][tag] = check_export(
            d, f"{tag}.avl", ex, needs_loss(m, sk), expected_naca_count(m, sk)
        )
    res["s"] = round(time.time() - t0, 2)
    return res


def main() -> None:
    work, out = Path(sys.argv[1]), Path(sys.argv[2])
    s0, n = int(sys.argv[3]), int(sys.argv[4])
    workers = int(sys.argv[5]) if len(sys.argv) > 5 else 4
    work.mkdir(parents=True, exist_ok=True)

    def one(seed):
        try:
            return run_case(work, seed)
        except Exception:
            return {"seed": seed, "crash": traceback.format_exc()[-1500:]}

    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(one, range(s0, s0 + n)))
    out.write_text(json.dumps(results, indent=1))
    ok = [r for r in results if r.get("import") == "ok"]
    failed = [r for r in ok if any(v for v in r["exports"].values())]
    print(
        f"cases {len(results)}, imported {len(ok)}, exports {3 * len(ok)}, failing cases {len(failed)}"
    )
    for r in failed[:40]:
        print(r["seed"], {k: v for k, v in r["exports"].items() if v})
    for r in results:
        if r.get("import") != "ok":
            print("import:", r["seed"], r.get("import") or r.get("crash", "")[-300:])


if __name__ == "__main__":
    main()
