"""Round-2 verification of the CPACS importer against TiGL 3.5.0 (verify/geometry-import-r2).

Expectations E7 (GI-V6, exact component-segment η) and E8 (GI-V7, orientation bound covers the
whole section) were committed before running (validation/reports/
geometry-import-verification.md §R2.1). Fixtures are the verifier's own
(`data/geometry_import_verify/r2/cpacs/make_fixtures.py`); the oracle JSON files were written by
TiGL 3.5.0 (reports "3.5.0-rc1"; Apache-2.0; osx-64 micromamba environment in a scratch
directory, run under Rosetta) with `tigl_oracle_r2.py`. Set AEROFORGE_TIGL_PYTHON to a Python
with tigl3/tixi3 to regenerate and compare them.

* r2_a: 4 sections / 3 segments, strong sweep/dihedral/taper changes, section rolls 3°, 10°,
  −8°; devices with different inner/outer xsiLE, borders at CS η 0 and 1, and a device whose
  borders reference a segment.
* r2_b: wing rotated (yaw 15°, roll 2°); a component segment starting at a middle element and
  one defined tip → root.
* r2_c: alternating sweep and dihedral, chord and twist jumps, element x offsets: the LE,
  mid-chord and TE polylines have different relative arc lengths.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.io import import_geometry

D = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "cpacs"
FILES = ("r2_a", "r2_b", "r2_c")
# r2_b's WBCS2 is defined tip → root (fromElementUID = the tip element). TiGL 3.5.0 still
# measures component-segment η from the root-most element (measured: the importer's own
# arc-length formula taken root-first reproduces TiGL's borders exactly), so the inner border
# (smaller CS η) is the canonical inboard end there too.
_TIP_TO_ROOT = (
    "GI-R2-C3: component segment defined tip → root (r2_b WBCS2, fromElementUID = WBS5_E, "
    "toElementUID = WBS3_E). The importer measures component-segment η from the tip "
    "(cpacs._cs_eta_exact: 'η = 0 at the outer element'); TiGL 3.5.0 measures it from the "
    "root-most element. aileronB is placed at canonical η 0.630–0.921 where TiGL puts it at "
    "0.551–0.843 (both ends ≈ 0.50 m spanwise off on a 6.30 m LE arc), and the span entry says "
    "'mapped'."
)
_CACHE: dict[str, tuple] = {}


def _load(f: str):
    if f not in _CACHE:
        r = import_geometry(D / f"{f}.xml")
        _CACHE[f] = (r, build_mesh(r.model), json.loads((D / f"{f}.tigl.json").read_text()))
    return _CACHE[f]


def _wing(r):
    (w,) = r.model.geometry.wings.values()
    return w


def _le_arc(wing):
    les = np.array([s.leading_edge for s in wing.sections])
    seg = np.hypot(np.diff(les[:, 1]), np.diff(les[:, 2]))
    return les, seg, np.r_[0.0, np.cumsum(seg)]


def _canonical_to_segment(wing, eta):
    """Canonical (LE y–z arc) η → (1-based segment, segment η), the segment η being linear
    along the segment's LE (as TiGL's segment η is)."""
    _, seg, cum = _le_arc(wing)
    s = eta * cum[-1]
    k = min(int(np.searchsorted(cum, s, side="right")) - 1, len(seg) - 1)
    return k + 1, (s - cum[k]) / seg[k]


def _arc_eta_of_point(wing, p):
    """(distance to the canonical LE line, canonical η) of the point p."""
    les, seg, cum = _le_arc(wing)
    best = None
    for i in range(len(les) - 1):
        d = les[i + 1] - les[i]
        t = float(np.clip((p - les[i]) @ d / (d @ d), 0, 1))
        off = float(np.linalg.norm(les[i] + t * d - p))
        if best is None or off < best[0]:
            best = (off, (cum[i] + t * seg[i]) / cum[-1])
    return best


BORDERS = [
    pytest.param(f, tid, b, marks=pytest.mark.xfail(strict=True, reason=_TIP_TO_ROOT))
    if tid == "aileronB"
    else (f, tid, b)
    for f in FILES
    for tid in json.loads((D / f"{f}.tigl.json").read_text())["teds"]
    for b in ("innerBorder", "outerBorder")
]  # fmt: skip


@pytest.mark.parametrize(("f", "tid", "border"), BORDERS)
def test_e7_border_eta_exact_against_tigl(f, tid, border):
    """E7: TiGL's segment (index, η) of the border at its xsiLE equals the importer's; the
    border's LE spanwise position error ≤ 1e-9 m; segment η ≤ 1e-12 (pre-registered)."""
    r, _, o = _load(f)
    w = _wing(r)
    c = w.control_surfaces[tid]
    eta = c.eta_start if border == "innerBorder" else c.eta_end
    bd = o["teds"][tid][border]
    k, seta = _canonical_to_segment(w, eta)
    if abs(seta - 1.0) < 1e-12 and bd["segment"] == k + 1:  # same point, next segment's η = 0
        k, seta = k + 1, 0.0
    assert k == bd["segment"], (k, bd["segment"])
    assert abs(seta - bd["seg_eta"]) <= 1e-12, (seta, bd["seg_eta"])
    off, arc = _arc_eta_of_point(w, np.array(bd["le"]))
    span = _le_arc(w)[2][-1]
    assert off <= 1e-9  # TiGL's border LE lies on the canonical LE line
    assert abs(arc - eta) * span <= 1e-9, ((arc - eta) * span,)


@pytest.mark.parametrize("f", FILES)
def test_e7_span_entries_mapped(f):
    """E7: the 'span' entry of every device is 'mapped' (no approximated span entry), which
    test_e7_border_eta_exact_against_tigl shows to be true except for aileronB (GI-R2-C3)."""
    r, _, o = _load(f)
    for tid in o["teds"]:
        st = [e.status for e in r.report.entries if e.item == f"trailingEdgeDevice '{tid}' span"]
        assert st == ["mapped"], (tid, st)


@pytest.mark.parametrize("f", FILES)
def test_e7_tigl_iso_cs_eta_is_iso_segment_eta(f):
    """Oracle property behind the importer's xsi-independent conversion: TiGL's segment η of a
    component-segment border is the same at xsi 0, 0.25, 0.5, 0.75, 1 (≤ 1e-12), and TiGL's
    segment xsi equals the component-segment xsi (≤ 1e-12)."""
    _, _, o = _load(f)
    n = 0
    for t in o["teds"].values():
        for b in ("innerBorder", "outerBorder"):
            bd = t[b]
            if bd["kind"] != "componentSegment":
                continue
            n += 1
            assert abs(bd["seg_xsi"] - bd["xsi"]) <= 1e-12
            for _xq, sidx, seta, _ in bd["xsi_scan"]:
                assert sidx == bd["segment"] and abs(seta - bd["seg_eta"]) <= 1e-12
    assert n >= 4


# ----------------------------------------------------------------------------- E8
def _bounds(report) -> dict[str, float]:
    out = {}
    for e in report.by_status("approximated"):
        m = re.match(r"wing '.+' element '(.+)' orientation", e.item)
        if m:
            out[m.group(1)] = float(re.search(r"up to ([0-9.eE+-]+) m", e.message).group(1))
    return out


def _section_measures(f, k):
    """(max TE deviation, max out-of-plane deviation) between TiGL's section k and every ring
    of the canonical loft at that section's LE (a kink has one ring per adjacent panel, each
    trimmed at the mitre plane). Out of plane: TiGL's 82 upper/lower points against the ring's
    best-fit plane (round-1 C2 measure)."""
    r, mesh, o = _load(f)
    w = _wing(r)
    name = next(iter(r.model.geometry.wings))
    ((uid, segs),) = o["wings"].items()
    seg, e = (segs[0], 0) if k == 0 else (segs[k - 1], 1)
    s = w.sections[k]
    allr = np.concatenate([x.rings for x in mesh.sections if x.component == name])
    d = np.linalg.norm(allr - np.array(s.leading_edge), axis=2).min(axis=1)
    idx = np.where(d < 1e-9)[0]
    assert len(idx) >= 1
    te = np.array(seg[f"te{e}"])
    pts = np.array(seg[f"up{e}"] + seg[f"lo{e}"])
    tes, outs = [], []
    for j in idx:
        ring = allr[j]
        tes.append(float(np.linalg.norm(0.5 * (ring[0] + ring[-1]) - te)))
        c0 = ring.mean(axis=0)
        n = np.linalg.svd(ring - c0)[2][2]
        outs.append(float(np.abs((pts - c0) @ n).max()))
    return uid, max(tes), max(outs)


_KINK_TRIM = {
    ("r2_c", 1): "GI-R2-C1: at a kink the CPACS TE bound is the nominal section's TE in the two "
    "adjacent panel planes (6.14e-3 and 7.93e-3 m against TiGL), but the canonical loft trims "
    "each panel at the mitre plane, which moves the TE along the TE generator: the panel-1 ring's "
    "TE is 8.41e-3 m from TiGL's, above the reported 'up to 0.00793 m' (r2_c element WCS2_E).",
}


@pytest.mark.parametrize(
    ("f", "k"),
    [
        pytest.param(f, k, marks=pytest.mark.xfail(strict=True, reason=_KINK_TRIM[(f, k)]))
        if (f, k) in _KINK_TRIM
        else (f, k)
        for f, n in (("r2_a", 4), ("r2_b", 5), ("r2_c", 4))
        for k in range(n)
    ],
)  # fmt: skip
def test_e8_orientation_bound_covers_whole_section(f, k):
    """E8: TiGL's section (TE and every profile point out of the plane) lies within the reported
    orientation bound, for every loft ring at the section (pre-registered: measured ≤ bound)."""
    r = _load(f)[0]
    uid, te, out = _section_measures(f, k)
    b = _bounds(r.report)[f"{uid}S{k + 1}_E"]
    assert max(te, out) <= b, (te, out, b)


def test_e8_rolls_present():
    """The section rolls of the pre-registration (3°, 10°, −8°) are in r2_a."""
    txt = (D / "r2_a.xml").read_text()
    for r_ in ("<x>3.0</x>", "<x>10.0</x>", "<x>-8.0</x>"):
        assert r_ in txt


@pytest.mark.oracle
@pytest.mark.skipif(
    not os.environ.get("AEROFORGE_TIGL_PYTHON"),
    reason="set AEROFORGE_TIGL_PYTHON to a TiGL 3 Python",
)
@pytest.mark.parametrize("f", FILES)
def test_e7_oracle_regenerates_identically(tmp_path, f):
    out = tmp_path / "o.json"
    cmd = [*os.environ["AEROFORGE_TIGL_PYTHON"].split(), "-I", str(D / "tigl_oracle_r2.py"),
           str(D / f"{f}.xml"), str(out)]  # fmt: skip
    subprocess.run(cmd, check=True, capture_output=True, timeout=300, cwd=tmp_path)
    new, old = json.loads(out.read_text()), json.loads((D / f"{f}.tigl.json").read_text())
    for tid, t in old["teds"].items():
        for b in ("innerBorder", "outerBorder"):
            assert abs(new["teds"][tid][b]["seg_eta"] - t[b]["seg_eta"]) <= 1e-14
    a = np.array([x for w in new["wings"].values() for s in w for x in s["le0"] + s["te1"]])
    c = np.array([x for w in old["wings"].values() for s in w for x in s["le0"] + s["te1"]])
    assert np.abs(a - c).max() < 1e-12
