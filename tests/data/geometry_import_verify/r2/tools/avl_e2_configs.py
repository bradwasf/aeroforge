"""E2 campaign (verify/geometry-import-r2): C1–C7 exported with and without structural hints,
compared with AVL 3.52 on the original file. Usage: python avl_e2_configs.py <workdir> <out.json>"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from avl_r2_lib import compare, max_total_rel, runs, strip_structural_hints

from aeroforge.io import export_avl, import_geometry

FIX = Path(__file__).resolve().parents[1] / "avl"
CONFIGS = ["c1_ydup_dihedral", "c2_ydup_neg_port", "c3_ydup_gap", "c4_components",
           "c5_abut_nocomp", "c6_abut_twocomp", "c7_ydup_transforms", "c1_ydup_dihedral_sym",
           "c2_ydup_neg_port_sym", "c3_ydup_gap_sym", "c7_ydup_transforms_sym",
           "c7x_ydup_transforms_sx1"]  # fmt: skip


def main() -> None:
    work, out = Path(sys.argv[1]), Path(sys.argv[2])
    work.mkdir(parents=True, exist_ok=True)
    res = {}
    for c in CONFIGS:
        shutil.copy(FIX / f"{c}.avl", work / f"{c}.avl")
        r = import_geometry(work / f"{c}.avl", units="m")
        h = r.solver_hints["avl"]
        o = runs(work, f"{c}.avl")
        d = {}
        for tag, hh in (("hints", h), ("nohints", strip_structural_hints(h))):
            ex = export_avl(r.model, hints=hh)
            (work / f"{c}_{tag}.avl").write_text(ex.avl_text)
            e = runs(work, f"{c}_{tag}.avl")
            bad = compare(o, e, controls=(tag == "hints"))
            d[tag] = {
                "mismatches": len(bad), "first": [list(map(str, b)) for b in bad[:12]],
                "max_total_rel": max_total_rel(o, e), "losses": ex.losses,
                "CLtot": [o["base"]["tot:CLtot"][0], e["base"]["tot:CLtot"][0]],
                "n_surface": ex.avl_text.count("\nSURFACE\n"),
                "components": [ln for ln in ex.avl_text.split("COMPONENT\n")[1:] and [
                    s.split("\n", 1)[0] for s in ex.avl_text.split("COMPONENT\n")[1:]]],
            }  # fmt: skip
        res[c] = d
        print(c, {t: (d[t]["mismatches"], round(d[t]["max_total_rel"], 6)) for t in d}, flush=True)
    out.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
