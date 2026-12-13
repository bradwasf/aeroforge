"""Round-4 verification (Part E.A.1, B10): XFOIL 6.99 re-run of the 16-series TE study on the
code's own output under the adopted 16-series TE blend (option B, L = max(L_min, y_t(1))).

Observation script, not a test. Run from the repository root:

    uv run python validation/scripts/verify_r4_te16_xfoil.py --xfoil X --work DIR --out RUN.json

``DIR`` must be a scratch directory outside the repository. The XFOIL driver (``run_case``) and
the case matrix are those of ``verify_r3_te16_xfoil.py`` (round 3), unchanged.

Treatments:

* ``B``  the code's own ``naca16_section`` output (option B, L = max(L_min, y_t(1))), not modified;
* ``A``  control: the code with ``sixteen_te_blend_length`` replaced in-process by
         ``sixteen_te_min_monotone_length`` (round-2 option A);
* ``U0`` uncambered 16-012 at the same stations.

Summarise with ``verify_r3_te16_xfoil_summary.py RUN.json`` (same key format).
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from aeroforge.airfoil.families import naca_modified as nm

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_r3_te16_xfoil import COUNTS, RAW_COUNTS, SECTIONS, run_case


@contextlib.contextmanager
def option_a():
    orig = nm.sixteen_te_blend_length
    nm.sixteen_te_blend_length = nm.sixteen_te_min_monotone_length
    try:
        yield
    finally:
        nm.sixteen_te_blend_length = orig


def geometry(treatment: str, t: float, cl: float, n: int) -> np.ndarray:
    if treatment == "B":
        return nm.naca16_section(t, cl, stations=n).selig()
    if treatment == "A":
        with option_a():
            return nm.naca16_section(t, cl, stations=n).selig()
    if treatment == "U0":
        return nm.naca16_section(t, 0.0, stations=n).selig()
    raise ValueError(treatment)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xfoil", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--jobs", type=int, default=1)
    a = ap.parse_args()
    sha = hashlib.sha256(Path(a.xfoil).read_bytes()).hexdigest()
    cases = [(sec, tr, t, cl) for sec, (t, cl) in SECTIONS.items() for tr in ("B", "A")]
    cases.append(("16-012", "U0", 0.12, 0.0))
    jobs = []
    for sec, tr, t, cl in cases:
        for n in COUNTS:
            xy = geometry(tr, t, cl, n)
            for visc in (True, False):
                vi = "v" if visc else "i"
                jobs.append((a.xfoil, a.work, f"{sec}_{tr}_n{n}_{vi}_pane", xy, visc, True))
                if n in RAW_COUNTS:
                    jobs.append((a.xfoil, a.work, f"{sec}_{tr}_n{n}_{vi}_raw", xy, visc, False))
    with ProcessPoolExecutor(a.jobs) as ex:
        res = list(ex.map(run_case, jobs))
    lengths = {
        sec: {
            "B": nm.sixteen_te_blend_length(t, cl),
            "A": nm.sixteen_te_min_monotone_length(t, cl),
        }
        for sec, (t, cl) in SECTIONS.items()
    }
    out = {"xfoil_sha256": sha, "lengths": lengths, "runs": res, "numpy": np.__version__}
    Path(a.out).write_text(json.dumps(out, indent=1, allow_nan=False))
    bad = [r["key"] for r in res if len(r["rows"]) < 3]
    print(f"{len(res)} runs, {len(bad)} incomplete: {bad}")
    print(f"lengths {lengths}  xfoil sha256 {sha}")


if __name__ == "__main__":
    main()
