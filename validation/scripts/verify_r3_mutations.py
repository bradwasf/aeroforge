"""Round-3 verification R11.8: are the VD-11 tests able to fail?

Observation script. Each mutation replaces one function of
``aeroforge.airfoil.families.naca_modified`` in-process (no file is changed), runs the given test
files with pytest, and records which tests fail. A mutation that no test detects is a test gap.

    uv run python validation/scripts/verify_r3_mutations.py tests/test_airfoil_verification_fixes.py ...
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pytest

from aeroforge.airfoil.families import naca_modified as nm

ORIG_W = nm.te_blend_weight
ORIG_L = nm.sixteen_te_blend_length


def linear(s):
    s = np.atleast_1d(np.asarray(s, dtype=float))
    return np.where(s < 1.0, np.clip(s, 0.0, 1.0), 1.0), np.where(s < 1.0, 1.0, 0.0)


def smoothstep(s):
    s = np.atleast_1d(np.asarray(s, dtype=float))
    c = np.clip(s, 0.0, 1.0)
    return np.where(s < 1.0, c * c * (3.0 - 2.0 * c), 1.0), np.where(
        s < 1.0, 6.0 * c * (1 - c), 0.0
    )


def ladder(t, cl):
    """Round-1 rule: the smallest y_t(1)*1.1^k passing the code's own criterion."""
    if cl == 0.0:
        raise ValueError("no TE blend is used for c_li = 0")
    form = nm.four_digit_modified(t, 4.0, 0.5)
    length = form.te_half_thickness
    while nm._te_blend_min_slope(form, cl, length) < nm.TE_BLEND_MARGIN:
        length *= 1.1
        if length > 0.5:
            raise ValueError("no monotone 16-series TE blend")
    return length


MUTATIONS = {
    "m1_linear_weight": ("te_blend_weight", linear),
    "m2_c1_smoothstep": ("te_blend_weight", smoothstep),
    "m3_L_times_2": ("sixteen_te_blend_length", lambda t, cl: 2.0 * ORIG_L(t, cl)),
    "m4_L_times_half": ("sixteen_te_blend_length", lambda t, cl: 0.5 * ORIG_L(t, cl)),
    "m5_round1_ladder": ("sixteen_te_blend_length", ladder),
}


class Recorder:
    def __init__(self) -> None:
        self.failed: list[str] = []

    def pytest_runtest_logreport(self, report) -> None:
        if report.failed:
            self.failed.append(report.nodeid)


def main() -> None:
    files = sys.argv[1:]
    out = {}
    for name, (attr, fn) in MUTATIONS.items():
        orig = getattr(nm, attr)
        setattr(nm, attr, fn)
        try:
            rec = Recorder()
            pytest.main(["-q", "-p", "no:cacheprovider", *files], plugins=[rec])
        finally:
            setattr(nm, attr, orig)
        out[name] = rec.failed
        print(f"{name}: {len(rec.failed)} failing tests", flush=True)
        for nid in rec.failed[:12]:
            print("   ", nid)
    print(json.dumps({k: len(v) for k, v in out.items()}))


if __name__ == "__main__":
    main()
