"""Independent recomputation of the stored benchmark scores (validation campaign, bench-mc).

Every statistic in ``validation/benchmarks/results/<solver>.json`` is recomputed here from the
stored per-point ``predicted``/``measured``/``u_measured`` with this module's own arithmetic
(no import of ``score.py``/``benchlib``), every point is linked back to its case-file value, the
regime tags are recomputed from the definitions in docs/modules/benchmarks.md, and every numeric
cell of the statistics tables in ``results/summary.md`` is checked against the JSON.

Definitions used (docs/modules/benchmarks.md "Statistics"; summary.md header):
error = predicted − measured; n = points with a finite prediction (``n_non_finite`` counts the
others); bias = mean(error); RMS = sqrt(mean(error²)); max |error| and its point; bias/RMS/max over
finite predictions only; "within u" = |error| ≤ u over the points whose
measurement uncertainty is known, a non-finite prediction counting as outside; the key is absent
when no point has a known u.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "validation/benchmarks/results"
CASES = ROOT / "validation/benchmarks/cases"
SOLVERS = sorted(p.stem for p in RES.glob("*.json") if p.stem != "run")
REL = 1e-12


def _load(name: str) -> dict[str, Any]:
    return json.loads((RES / f"{name}.json").read_text(encoding="utf-8"))


def _cases() -> dict[str, dict[str, Any]]:
    out = {}
    for p in sorted(CASES.glob("*.json")):
        c = json.loads(p.read_text(encoding="utf-8"))
        out[c["id"]] = c
    return out


RESULTS = {s: _load(s) for s in SOLVERS}
CASE = _cases()
BLOCKS = (("points", "statistics"), ("reference_points", "reference_statistics"))


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def _same(a: float, b: float) -> bool:
    """Exact float equality, NaN equal to NaN (a failed prediction stores a NaN error)."""
    return a == b or (math.isnan(a) and math.isnan(b))


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= REL * max(1.0, abs(b))


def _stats(points: list[dict[str, Any]]) -> dict[str, Any]:
    fin = [p for p in points if _finite(p["predicted"])]
    errs = [p["predicted"] - p["measured"] for p in fin]
    known = [p for p in points if p["u_measured"] is not None]
    out: dict[str, Any] = {
        "n": len(fin),  # summary.md: n = compared points with a finite prediction
        "n_all": len(points),
        "n_non_finite": len(points) - len(fin),
        "n_meas_uncertainty_unknown": len(points) - len(known),
    }
    if known:
        inside = sum(1 for p in known if _finite(p["predicted"])
                     and abs(p["predicted"] - p["measured"]) <= p["u_measured"])
        out["frac_within_meas_uncertainty"] = inside / len(known)
    if errs:
        out["bias"] = math.fsum(errs) / len(errs)
        out["rms"] = math.sqrt(math.fsum(e * e for e in errs) / len(errs))
        out["max_abs"] = max(abs(e) for e in errs)
        out["argmax"] = [p for p, e in zip(fin, errs, strict=True) if abs(e) == out["max_abs"]]
    return out


def _groups(points: list[dict[str, Any]]) -> dict[tuple[str, str, str | None], list[dict]]:
    g: dict[tuple[str, str, str | None], list[dict]] = defaultdict(list)
    for p in points:
        g[(p["quantity"], "all", None)].append(p)
        for k, v in p["tags"].items():
            g[(p["quantity"], k, v)].append(p)
    return g


def _stored(stats: dict[str, Any], q: str, k: str, v: str | None) -> dict[str, Any]:
    return stats[q]["all"] if k == "all" else stats[q][k][v]


# ---------------------------------------------------------------- B6 statistics recomputation


@pytest.mark.parametrize("solver", SOLVERS)
def test_b6_statistics_recomputed_independently(solver: str) -> None:
    """B6: n, n_non_finite, n_meas_uncertainty_unknown, frac_within_meas_uncertainty, bias, RMS,
    max_abs and max_at of every group in both blocks equal an independent recomputation
    (counts exact; floats within 1e-12·max(1, |stored|))."""
    r = RESULTS[solver]
    checked = 0
    for pkey, skey in BLOCKS:
        groups = _groups(r[pkey])
        stored = r[skey]
        want_keys = {(q, "all", None) for q in stored} | {
            (q, k, v) for q, g in stored.items() for k, sub in g.items() if k != "all"
            for v in sub}
        assert set(groups) == want_keys, (solver, skey, set(groups) ^ want_keys)
        for (q, k, v), pts in groups.items():
            s, mine = _stored(stored, q, k, v), _stats(pts)
            where = (solver, skey, q, k, v)
            for c in ("n", "n_non_finite", "n_meas_uncertainty_unknown"):
                assert s[c] == mine[c], (where, c, s[c], mine[c])
            assert ("frac_within_meas_uncertainty" in s) == (
                "frac_within_meas_uncertainty" in mine), where
            for c in ("frac_within_meas_uncertainty", "bias", "rms", "max_abs"):
                if c in mine:
                    assert _close(mine[c], s[c]), (where, c, s[c], mine[c])
            if mine["n"] == 0:
                # No finite prediction means no error distribution or extremum.
                assert {"bias", "rms", "max_abs", "max_at"}.isdisjoint(s), where
                checked += 1
                continue
            ma = s["max_at"]
            hit = [p for p in mine["argmax"] if p["case"] == ma["case"]
                   and p["dataset"] == ma["dataset"] and p["measured"] == ma["measured"]
                   and p["predicted"] == ma["predicted"]
                   and p.get("alpha_deg") == ma.get("alpha_deg")]
            assert hit, (where, "max_at is not a point attaining max |error|", ma)
            checked += 1
    assert checked > 0


# ---------------------------------------------------------------- B7 point linkage

RE_BANDS = ((1e6, "Re<1e6"), (3e6, "1e6<=Re<3e6"), (1e7, "3e6<=Re<1e7"),
            (math.inf, "Re>=1e7"))


def _re_band(re_: float) -> str:
    for edge, label in RE_BANDS:
        if re_ < edge:
            return label
    raise AssertionError(re_)


def _alpha_band(a: float) -> str:
    x = abs(a)
    if x <= 4:
        return "|a|<=4"
    if x <= 8:
        return "4<|a|<=8"
    if x <= 12:
        return "8<|a|<=12"
    return "|a|>12"


REGIME = {"cl_max": "stall", "CL_max": "stall", "cd_min": "drag", "CD_min": "drag",
          "LD_max": "drag", "cl_opt": "drag"}


def _dataset(p: dict[str, Any]) -> dict[str, Any]:
    hits = [d for d in CASE[p["case"]]["measurements"] if d["id"] == p["dataset"]]
    assert len(hits) == 1, (p["case"], p["dataset"])
    return hits[0]


def _all_points() -> list[tuple[str, str, dict[str, Any]]]:
    return [(s, pkey, p) for s in SOLVERS for pkey, _ in BLOCKS for p in RESULTS[s][pkey]]


def test_b7_scalar_points_link_to_case_values() -> None:
    """B7: each scalar point's measured value, use and measurement uncertainty equal the case
    file entry of that quantity exactly; error == predicted − measured exactly; scored values
    only in ``points``, reference-only values only in ``reference_points``."""
    n = 0
    for solver, pkey, p in _all_points():
        if "alpha_deg" in p:
            continue
        d = _dataset(p)
        hits = [v for v in d["values"] if v["quantity"] == p["quantity"]]
        assert len(hits) == 1, (solver, p["case"], p["dataset"], p["quantity"])
        v = hits[0]
        assert p["measured"] == v["value"], (solver, p["case"], p["quantity"])
        assert _same(p["error"], p["predicted"] - p["measured"]), (solver, p["case"], p["quantity"])
        assert p["use"] == v["use"] == ("scored" if pkey == "points" else "reference_only")
        u = v["uncertainty"]
        assert p["u_kind"] == u["kind"], (solver, p["case"], p["quantity"])
        assert p["u_measured"] == u.get("value"), (solver, p["case"], p["quantity"])
        n += 1
    assert n > 0


def test_b7_polar_points_link_to_case_cells() -> None:
    """B7e: the multiset of (case, dataset, α, quantity, measured) of every solver's polar points
    is contained in the case-file cells; u_measured/u_kind equal the column's uncertainty;
    error == predicted − measured exactly; polar points sit in ``points`` with no ``use``."""
    for solver in SOLVERS:
        have: Counter = Counter()
        for pkey, _ in BLOCKS:
            for p in RESULTS[solver][pkey]:
                if "alpha_deg" not in p:
                    continue
                assert pkey == "points" and "use" not in p, (solver, p["dataset"])
                assert _same(p["error"], p["predicted"] - p["measured"]), (solver, p["dataset"])
                d = _dataset(p)
                col = [c for c in d.get("columns") or CASE[p["case"]]["measurements"][0]["columns"]
                       if c["quantity"] == p["quantity"]]
                assert len(col) == 1, (p["case"], p["quantity"])
                u = col[0]["uncertainty"]
                assert (p["u_kind"], p["u_measured"]) == (u["kind"], u.get("value"))
                have[(p["case"], p["dataset"], p["alpha_deg"], p["quantity"], p["measured"])] += 1
        cells: Counter = Counter()
        for c in (CASE[cid] for cid in sorted({k[0] for k in have})):
            for d in c["measurements"]:
                if d.get("kind") != "polar":
                    continue
                cols = d.get("columns") or next(m["columns"] for m in c["measurements"]
                                                if m.get("columns"))
                qs = [col["quantity"] for col in cols]
                ia = qs.index("alpha")
                for row in d["rows"]:
                    for q, x in zip(qs, row, strict=True):
                        if q != "alpha" and x is not None:
                            cells[(c["id"], d["id"], row[ia], q, x)] += 1
        missing = have - cells
        assert not missing, (solver, list(missing.items())[:5])


def test_b7_tags_recomputed() -> None:
    """B7, B7b, B7c, B7d, B7f: re_band from the point's Reynolds number (<1e6, 1–3e6, 3–10e6,
    ≥1e7), the point's Reynolds number equal to its dataset's ``conditions.reynolds``,
    alpha_band from |α| (≤4, 4–8, 8–12, >12°), stall = pre_stall iff α ≤ the α of the maximum
    measured c_l in that dataset, scalar regime fixed per quantity (stall: c_lmax; drag: c_dmin,
    (L/D)max, c_lopt; linear otherwise)."""
    regime_seen: dict[str, set[str]] = defaultdict(set)
    for solver, _, p in _all_points():
        d = _dataset(p)
        assert p["reynolds"] == d["conditions"]["reynolds"], (solver, p["case"], p["dataset"])
        assert p["tags"]["re_band"] == _re_band(p["reynolds"]), (solver, p["case"])
        if "alpha_deg" in p:
            a = p["alpha_deg"]
            assert p["tags"]["alpha_band"] == _alpha_band(a), (solver, p["dataset"], a)
            cols = d.get("columns") or next(m["columns"] for m in CASE[p["case"]]["measurements"]
                                            if m.get("columns"))
            qs = [c["quantity"] for c in cols]
            ia, il = qs.index("alpha"), qs.index("cl")
            rows = [r for r in d["rows"] if r[il] is not None]
            clmax = max(r[il] for r in rows)
            a_stall = [r[ia] for r in rows if r[il] == clmax]
            assert len(set(a_stall)) == 1, (p["dataset"], a_stall)
            want = "pre_stall" if a <= a_stall[0] else "post_stall"
            assert p["tags"]["stall"] == want, (solver, p["dataset"], a)
        else:
            regime_seen[p["quantity"]].add(p["tags"]["regime"])
            assert p["tags"]["regime"] == REGIME.get(p["quantity"], "linear"), (
                solver, p["quantity"], p["tags"]["regime"])
    assert all(len(v) == 1 for v in regime_seen.values()), regime_seen


# ---------------------------------------------------------------- B8 summary.md cells

_NUM = re.compile(r"^-?\d+(\.\d+)?(e[+-]\d+)?$")
# group labels such as "alpha_band: |a|<=4" contain "|", so the row is matched as a whole
_ROW = re.compile(r"^\| (\S+) \| (.+?) \| (\d+) \| (\d+) \| (\S+) \| (\S+) \| (\S+) \| (.+) \|$")


def _half_unit(cell: str) -> float:
    mant, _, exp = cell.partition("e")
    dec = len(mant.split(".")[1]) if "." in mant else 0
    return 0.5 * 10.0 ** (-dec + (int(exp) if exp else 0))


def _summary_rows() -> list[tuple[str, str, list[str]]]:
    out = []
    solver = block = None
    for line in (RES / "summary.md").read_text(encoding="utf-8").splitlines():
        if m := re.match(r"^## (\S+) \(", line):
            solver, block = m.group(1), None
        elif line.startswith("### "):
            block = {"### Scored": "statistics",
                     "### Reference only (not for validated domains)": "reference_statistics"
                     }.get(line.strip())
        elif block and (m := _ROW.match(line)):
            out.append((solver, block, list(m.groups())))
    return out


def test_b8_summary_cells_equal_json() -> None:
    """B8: every numeric cell of the per-solver Scored / Reference-only statistics tables equals
    the JSON statistic within half a unit of the cell's last printed digit (+1e-12); n/failed
    exact; ``indeterminate`` exactly where the JSON has no within-u fraction; every JSON group
    appears exactly once."""
    rows = _summary_rows()
    seen: Counter = Counter()
    for solver, block, (q, grp, n, failed, bias, rms, mx, within) in rows:
        stats = RESULTS[solver][block]
        if grp == "all":
            k, v = "all", None
        else:
            k, v = grp.split(": ", 1)
        s = _stored(stats, q, k, v)
        seen[(solver, block, q, k, v)] += 1
        assert int(n) == s["n"] and int(failed) == s["n_non_finite"], (solver, q, grp)
        for cell, key in ((bias, "bias"), (rms, "rms"), (mx, "max_abs")):
            if s["n"] == 0:
                assert cell == "—" and key not in s, (solver, q, grp, key, cell)
                continue
            val = s[key]
            assert _NUM.match(cell), cell
            assert abs(float(cell) - val) <= _half_unit(cell) + 1e-12, (solver, q, grp, cell, val)
        if "frac_within_meas_uncertainty" not in s:
            assert within == "indeterminate", (solver, q, grp, within)
        else:
            head = within.split()[0]
            assert _NUM.match(head), within
            fr = s["frac_within_meas_uncertainty"]
            assert abs(float(head) - fr) <= _half_unit(head) + 1e-12, (solver, q, grp, within, fr)
    want = Counter()
    for solver in SOLVERS:
        for _, skey in BLOCKS:
            for q, g in RESULTS[solver][skey].items():
                want[(solver, skey, q, "all", None)] += 1
                for k, sub in g.items():
                    if k != "all":
                        for v in sub:
                            want[(solver, skey, q, k, v)] += 1
    assert seen == want, (seen - want, want - seen)
