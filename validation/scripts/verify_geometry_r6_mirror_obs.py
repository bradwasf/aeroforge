"""§17 M1/M2/M4/M5: the mirror-plane criterion against the exact half-space oracle (observation).

For each symmetric wing: the starboard half's mesh triangles (flood fill,
``verify_geometry_r6_oracle.starboard_triangles``), its exact V⁻ / V⁺, its own exact
crossing pairs (a half that crosses itself has no connected interior, so the V± criterion
is not judged there), the lowest starboard mesh vertex, and the loft's verdict
(``mirror_plane_overlap``).

Run: ``bash .local-tools/cpu-slot.sh uv run python validation/scripts/verify_geometry_r6_mirror_obs.py
[first_seed n_seeds levels]``
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import verify_geometry_r6_oracle as O  # noqa: E402

from aeroforge.geometry import MeshSettings, build_mesh  # noqa: E402
from aeroforge.geometry.loft import mirror_tolerance  # noqa: E402


def level(k: int) -> MeshSettings:
    d = MeshSettings().model_dump()
    d["airfoil_intervals"] *= 2**k
    d["spanwise_subdivisions"] *= 2**k
    return MeshSettings.model_construct(**d)


def judge(secs, foils, settings, crossings: bool = True) -> dict:
    """One symmetric wing: loft verdict vs the exact oracle."""
    m = build_mesh(O.wing_doc(secs, True, foils), settings)
    c = m.components[0]
    out = {"invalid_mitre": "mitre_invalid" in c.tags, "flag": "mirror_plane_overlap" in c.tags,
           "si": c.tags.get("self_intersecting", 0)}  # fmt: skip
    if out["invalid_mitre"]:
        return out
    les = np.array([s["le"] for s in secs], float)
    d0 = les[1] - les[0]
    merged = abs(les[0][1]) <= 1e-9 and d0[1] > 0.0
    half = O.starboard_triangles(m, merged_root=merged)
    ys = m.vertices[np.unique(half)][:, 1]
    ss = next(s for s in m.sections if s.component == "w")
    scale = max(1.0, float(np.abs(ss.rings).max()))
    eps = mirror_tolerance(scale)
    vm, vp = O.halfspace_volumes(m.vertices, half)
    out |= {"merged": merged, "ymin": float(ys.min()), "ymax": float(ys.max()), "eps": eps,
            "vm": vm, "vp": vp, "depth": c.tags.get("mirror_plane_overlap", 0.0)}  # fmt: skip
    if crossings:
        out["half_pairs"] = len(O.crossing_pairs(m.vertices, half))
    return out


def classify(r: dict) -> str:
    if r["invalid_mitre"]:
        return "skip:mitre_invalid"
    if r.get("half_pairs"):
        return "skip:half_crosses_itself"
    overlap = r["vm"] > 0 and r["vp"] > 0
    degenerate = r["ymax"] <= r["eps"] or r["ymin"] >= -r["eps"]
    if r["flag"] and overlap and not degenerate:
        return "true_flag"
    if r["flag"]:
        return "FALSE_FLAG(eps-contact)" if overlap else "FALSE_FLAG"
    if overlap and not degenerate:
        return "MISS"
    return "true_clear" if not overlap else "clear(eps-contact)"


def main() -> None:
    first = int(sys.argv[1]) if len(sys.argv) > 1 else 720000
    nseed = int(sys.argv[2]) if len(sys.argv) > 2 else 100
    levels = [int(x) for x in (sys.argv[3] if len(sys.argv) > 3 else "0,1").split(",")]
    counts: dict[str, int] = {}
    for seed in range(first, first + nseed):
        try:
            secs, foils = O.mirror_family(seed)
            O.wing_doc(secs, True, foils)
        except Exception as exc:  # model validation (a section LE with y < 0)
            counts["rejected"] = counts.get("rejected", 0) + 1
            print(seed, "rejected:", str(exc).splitlines()[0][:80])
            continue
        for lv in levels:
            r = judge(secs, foils, level(lv))
            k = classify(r)
            counts[k] = counts.get(k, 0) + 1
            info = {x: r[x] for x in ("merged", "ymin", "ymax", "depth", "si", "half_pairs")
                    if x in r}  # fmt: skip
            if "vm" in r:
                info |= {"vm": float(r["vm"]), "vp": float(r["vp"])}
            print(seed, lv, k, info, flush=True)
    print("COUNTS", counts)


if __name__ == "__main__":
    main()
