"""Round-2 verification of the OpenVSP symmetric-root TE bound (GI-V4; verify/geometry-import-r2).

Expectation E5 was committed before running (validation/reports/
geometry-import-verification.md §R2.1): the round-1 tail (span 2.5, chords 1.4/0.9, sweep 15°,
twist −2° about c/4, dihedral 6°, RotateAirfoilMatchDideralFlag = 0, NACA 0010) at every
combination of yaw ∈ {−8°, 4°, 12°}, pitch ∈ {−5°, 3°} and roll ∈ {−10°, 5°, 20°}, built and
sampled by OpenVSP 3.51.2 (`data/geometry_import_verify/r2/vsp3/build_dump_tails.vspscript`).
Criterion: measured root TE deviation ≤ reported bound ≤ 10 × measured + 1e-6 m. Lengths are
imported with units="m" (the model is unit-less).

The bound is computed (aeroforge.io.vsp3._symmetric_root_te_deviation: the TE generator of the
first panel cut by y = 0 with Newton's method, × (1 + 1e-6) + 1e-9, printed rounded up to three
significant digits), not tuned; across the 18 variants bound/measured is 1.0001…1.0052.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.io import import_geometry

D = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "vsp3"
VSPSCRIPT = Path("/Applications/OpenVSP.app/Contents/Resources/vspscript")
VARIANTS = [
    f"tail_{y}_{p}_{r}" for y in (-8, 4, 12) for p in (-5, 3) for r in (-10, 5, 20)
]  # fmt: skip
_CACHE: dict[str, tuple] = {}


def _load(name):
    if name not in _CACHE:
        r = import_geometry(D / f"{name}.vsp3", units="m")
        _CACHE[name] = (r, build_mesh(r.model), json.loads((D / f"{name}.json").read_text()))
    return _CACHE[name]


def _bound(report, k):
    for e in report.by_status("approximated"):
        if e.item == f"wing 'Tail' section {k} orientation":
            return float(re.search(r"up to ([0-9.eE+-]+) m", e.message).group(1))
    return None


def _measure(name, k):
    """(|ΔLE|, max |ΔTE| over every loft ring at section k) against OpenVSP: LE = w 0.5 point,
    TE = midpoint of w 0 and w 1 (round-1 V1/V2 measure)."""
    r, mesh, dump = _load(name)
    w = r.model.geometry.wings["Tail"]
    s = w.sections[k]
    vr = np.array(dump["Tail"]["pts"])[k * 121 : (k + 1) * 121]
    allr = np.concatenate([x.rings for x in mesh.sections if x.component == "Tail"])
    d = np.linalg.norm(allr - np.array(s.leading_edge), axis=2).min(axis=1)
    idx = np.where(d < 1e-9)[0]
    assert len(idx) >= 1
    te = 0.5 * (vr[0] + vr[-1])
    dte = max(float(np.linalg.norm(te - 0.5 * (allr[j][0] + allr[j][-1]))) for j in idx)
    return float(np.linalg.norm(vr[60] - np.array(s.leading_edge))), dte


@pytest.mark.parametrize("name", VARIANTS)
def test_e5_symmetric_root_te_within_computed_bound(name):
    r = _load(name)[0]
    assert r.model.geometry.wings["Tail"].symmetric
    le, te = _measure(name, 0)
    b = _bound(r.report, 0)
    assert le <= 1e-12
    assert b is not None and te <= b <= 10 * te + 1e-6, (te, b)


_TIP_EXCEEDED = {
    n: "GI-R2-C2: tip section of a twisted panel with RotateAirfoilMatchDideralFlag = 0. The "
    "importer twists the section in the x–z plane, OpenVSP about the dihedral-rotated normal: "
    "the canonical tip LE is c·0.25·sin 2°·sin 6° = 8.2e-4 m off OpenVSP's LE (unreported), and "
    "with yaw −8° the TE deviation exceeds the reported bound (pitch −5°: 0.1111 m vs 0.109 m; "
    "pitch 3°: 0.1288 m vs 0.127 m)."
    for n in VARIANTS
    if n.startswith("tail_-8_")
}


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(n, marks=pytest.mark.xfail(strict=True, reason=_TIP_EXCEEDED[n]))
        if n in _TIP_EXCEEDED
        else n
        for n in VARIANTS
    ],
)  # fmt: skip
def test_e5_tip_te_within_bound(name):
    """V2 rule (round 1) applied to the tip of the same variants: measured ≤ reported bound."""
    r = _load(name)[0]
    _, te = _measure(name, 1)
    b = _bound(r.report, 1)
    assert b is not None and te <= b, (te, b)


@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-C2: with RotateAirfoilMatchDideralFlag = 0 the importer applies twist in the "
    "x–z plane (vsp3._wing_local: zp = (0, 0, 1) when the flag is 0), but OpenVSP 3.51.2 twists "
    "about the dihedral-rotated section normal: the tip LE of the round-1 tail (yaw 4°, pitch 3°, "
    "roll 5°) is 8.2e-4 m from OpenVSP's (round-1 ft fixture: 2.5e-4 m). The section's report "
    "entry bounds only the trailing edge.",
)
def test_e5_twisted_tip_le_exact_or_bounded():
    r = _load("tail_4_3_5")[0]
    le, _ = _measure("tail_4_3_5", 1)
    msgs = [e.message for e in r.report.entries if "section 1" in e.item]
    assert le <= 1e-8 or any("leading edge" in m for m in msgs), (le, msgs)


@pytest.mark.oracle
@pytest.mark.skipif(not VSPSCRIPT.is_file(), reason="OpenVSP 3.51.2 vspscript not installed")
def test_e5_oracle_regenerates_identically(tmp_path):
    shutil.copy(D / "build_dump_tails.vspscript", tmp_path)
    subprocess.run(
        [str(VSPSCRIPT), "-script", "build_dump_tails.vspscript"],
        check=True, capture_output=True, timeout=600, cwd=tmp_path,
    )  # fmt: skip
    for n in VARIANTS:
        a = np.array(json.loads((tmp_path / f"{n}.json").read_text())["Tail"]["pts"])
        b = np.array(json.loads((D / f"{n}.json").read_text())["Tail"]["pts"])
        assert np.abs(a - b).max() <= 1e-12, n
