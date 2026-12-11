"""Round-5 re-check (verifier): analyse validation/reports/aero-r5-recheck.json against the
criteria fixed in the report ("Round-5 re-check", E1–E4). Prints the tables used in the report.

uv run python validation/scripts/verify_aero_r5_analyse.py
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
TOL, LO, HI = 0.25, 0.23, 0.27
FLAG_LL = "asb.liftingline_low_aspect_ratio"
FLAG_J = "asb.aerobuildup_surface_junction"
FLAG_V = {"asb.aerobuildup": "asb.aerobuildup_vtail_cy", "asb.liftingline": "asb.liftingline_vtail_cy",
          "asb.vlm": "asb.vlm_vtail_cy"}
FLAG_Q4 = {"asb.aerobuildup": "asb.aerobuildup_mirrored_pair_interference",
           "asb.liftingline": "asb.liftingline_mirrored_pair_interference",
           "asb.vlm": "asb.vlm_mirrored_pair_interference"}
#: Side force of the FUS fuselage alone at α 4°, β 4° in AeroBuildup and LiftingLine (measured
#: by the verifier: model with fuselage minus fin alone, −0.01813 in both; VLM ignores bodies).
FUS_CY = -0.01813
E1 = {"F", "W", "D", "FUS", "CAN", "TB", "TBN", "JR", "JT", "JX", "JH", "JTW", "CFO", "CFT", "CONV",
      "WL"}
E3 = {"JR", "JT", "JX", "JH", "JTW", "TB", "FUS", "WL", "CAN", "CONV", "CFT", "CFO"}
EV = {"V", "VU", "VA", "VG", "NPV", "DW", "CONV"}


def judged(fam: str) -> tuple[str, ...]:
    return {"F": ("CY",), "FUS": ("CY",), "TBN": ("CY",), "CFO": ("CY", "Cn"),
            "W": ("CL",), "D": ("CL",), "CAN": ("CL",), "TB": ("CY", "CL"),
            "JR": ("CY", "CL"), "JT": ("CY", "CL"), "JX": ("CY", "CL"), "JH": ("CY", "CL"),
            "JTW": ("CY", "CL"), "WL": ("CL", "CY", "Cn"), "CONV": ("CY", "CL", "Cn", "Cl"),
            "CFT": ("CY", "Cn"), "V": ("CY", "CL"), "VU": ("CY", "CL"), "VA": ("CY", "CL"),
            "VG": ("CY", "CL"), "NPV": ("CY", "CL"), "DW": ("CY", "CL", "Cl", "Cn")}[fam]


def key(c: dict) -> str:
    return json.dumps(c, sort_keys=True)


def load(ref_scale: dict | None = None):
    data = json.loads((ROOT / "validation/reports/aero-r5-recheck.json").read_text())
    by: dict[str, dict] = {}
    for r in data["main"]:
        d = by.setdefault(key(r["case"]), {"case": r["case"]})
        if r["opts"] is None:
            d[r["solver"]] = r
        else:
            d[f"ref{r['opts']['spanwise_resolution']}"] = r
    need = ("ref80", "ref40", "asb.aerobuildup", "asb.liftingline", "asb.vlm")
    partial = [k for k, d in by.items() if not all(n in d for n in need)]
    if partial:
        print(f"skipping {len(partial)} incomplete cases")
    # JTW: the VLM reference itself does not converge there (round-5 re-check R5-6)
    return data, {k: d for k, d in by.items() if k not in partial and d["case"]["fam"] != "JTW"}


def errors(d: dict, s: str, scale: float = 1.0) -> dict[str, float | None]:
    ref, out = d["ref80"], {}
    for k in judged(d["case"]["fam"]):
        rv = ref[k] * scale
        v = d[s][k]
        if d["case"]["fam"] == "FUS" and k == "CY" and s != "asb.vlm":
            v -= FUS_CY  # the body's own (Jorgensen) side force: absent from the VLM reference
        out[k] = None if abs(rv) < 1e-7 else v / rv - 1
    return out


def unval(r: dict) -> list[dict]:
    return [f for f in r["flags"] if f["status"] == "unvalidated"]


def est(msg: str, pat: str) -> list[float]:
    return [float(x.replace("−", "-")) for x in re.findall(pat, msg)]


def main() -> None:
    _data, by = load()
    rows = list(by.values())
    print(f"{len(rows)} cases")
    # ---------------------------------------------------------------- reference rule
    miss = []
    for d in rows:
        for k in judged(d["case"]["fam"]):
            if abs(d["ref80"][k]) > 1e-7:
                rel = d["ref40"][k] / d["ref80"][k] - 1
                if abs(rel) > 0.01:
                    miss.append((d["case"], k, rel))
    print(f"reference rule (40 vs 80 within 1 %): {len(miss)} misses; worst "
          + (f"{max(abs(m[2]) for m in miss) * 100:.2f} %" if miss else "-"))
    for m in sorted(miss, key=lambda m: -abs(m[2]))[:8]:
        print("   ", m[0], m[1], f"{m[2] * 100:+.2f} %")
    # ---------------------------------------------------------------- coverage
    counts: dict[str, dict[str, int]] = {}
    print("\n== results with |error| > 27 %: covering flags")
    misses = []
    for d in rows:
        fam = d["case"]["fam"]
        for s in ("asb.aerobuildup", "asb.liftingline", "asb.vlm"):
            e = errors(d, s)
            fl = unval(d[s])
            codes = {f["code"] for f in fl}
            for k, v in e.items():
                if v is None or abs(v) <= HI:
                    continue
                cover = sorted(f["code"] for f in fl if k in f["quantities"])
                spec = []
                if s == "asb.liftingline" and fam in E1:
                    spec.append(FLAG_LL)
                if s == "asb.aerobuildup" and fam in E3:
                    spec.append(FLAG_J)
                if fam in EV and k in ("CY", "Cl", "Cn"):
                    spec += [FLAG_V[s], FLAG_Q4[s]]
                has_spec = any(x in codes for x in spec)
                tag = "ok" if has_spec else ("COVERED-MISS" if cover else "UNCOVERED-MISS")
                if tag != "ok":
                    misses.append((tag, d["case"], s, k, v, cover))
                print(f"  {tag:15s} {key(d['case']):60s} {s:16s} {k:3s} {v * 100:+8.1f} %  {cover}")
    print("\n== misses")
    for m in misses:
        print("  ", m[0], key(m[1]), m[2], m[3], f"{m[4] * 100:+.1f} %", m[5])
    # ---------------------------------------------------------------- over-flags
    print("\n== over-flags (flag carried, every judged error < 23 %) and boundary cases")
    for code in [FLAG_LL, FLAG_J, *FLAG_V.values()]:
        s = {FLAG_LL: "asb.liftingline", FLAG_J: "asb.aerobuildup"}.get(code) or next(
            k for k, v in FLAG_V.items() if v == code)
        need = over = band = 0
        lst = []
        for d in rows:
            if code not in {f["code"] for f in unval(d[s])}:
                continue
            e = [abs(v) for v in errors(d, s).values() if v is not None]
            if any(v > HI for v in e):
                need += 1
            elif all(v < LO for v in e):
                over += 1
                lst.append((key(d["case"]), [round(v * 100, 1) for v in e]))
            else:
                band += 1
        counts[code] = {"needed": need, "over": over, "band": band}
        print(f"  {code}: carried & needed {need}, over-flag {over}, boundary band {band}")
        for x in lst:
            print("      over:", *x)
    # ---------------------------------------------------------------- estimates (single surface)
    print("\n== LL low-AR estimates vs measured (free unswept single surfaces)")
    for d in rows:
        c = d["case"]
        if c["fam"] in ("F", "W", "D", "FUS", "TBN", "CFO"):
            f = next((f for f in unval(d["asb.liftingline"]) if f["code"] == FLAG_LL), None)
            m = errors(d, "asb.liftingline")
            mv = next(iter(m.values()))
            ev = est(f["message"], r"estimated error ([+\-−]?\d+) %") if f else []
            print(f"  {key(c):55s} measured {mv * 100:+6.1f} %  est {ev}  "
                  f"{'' if not ev else f'diff {ev[0] - mv * 100:+.1f} pp'}")
    print("\n== junction estimates vs measured (AeroBuildup)")
    for d in rows:
        c = d["case"]
        if c["fam"] in E3:
            f = next((f for f in unval(d["asb.aerobuildup"]) if f["code"] == FLAG_J), None)
            ev = est(f["message"], r"estimated error (?:≤ )?([+\-−]?\d+) %") if f else []
            e = errors(d, "asb.aerobuildup")
            el = errors(d, "asb.liftingline")
            print(f"  {key(c):58s} AB " + " ".join(f"{k} {v * 100:+6.1f}" for k, v in e.items()
                                                    if v is not None)
                  + f" | est {ev} | LL " + " ".join(f"{k} {v * 100:+6.1f}" for k, v in el.items()
                                                    if v is not None)
                  + f" | LL flags {[x['code'].split('.')[1] for x in unval(d['asb.liftingline'])]}")
    print("\n== V-surfaces: measured CY error vs flag cell")
    sys.path.insert(0, str(ROOT / "python"))
    from aeroforge.solvers.aero import asb3d

    for d in rows:
        c = d["case"]
        if c["fam"] not in EV:
            continue
        line = f"  {key(c):58s}"
        for s in ("asb.aerobuildup", "asb.liftingline", "asb.vlm"):
            e = errors(d, s)
            f = next((f for f in unval(d[s]) if f["code"] in (FLAG_V[s], FLAG_Q4[s])), None)
            cell = ""
            if c["fam"] == "V":
                v, lo, hi = asb3d.vtail_cy_cell(s, c["ar"], c["gam"])
                cell = f"[{lo * 100:+.0f}…{hi * 100:+.0f}]"
            cy = e.get("CY")
            line += (f" | {s.split('.')[1][:5]} CY {'—' if cy is None else f'{cy * 100:+7.1f}'}"
                     f"{cell} {'F' if f else '-'}")
        print(line)
    (ROOT / "validation/reports/aero-r5-recheck-counts.json").write_text(json.dumps(
        {"counts": counts, "misses": [[m[0], m[1], m[2], m[3], m[4], m[5]] for m in misses]},
        indent=1))


if __name__ == "__main__":
    main()
