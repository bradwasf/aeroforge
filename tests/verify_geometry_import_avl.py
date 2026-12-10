"""Independent verification of the AVL importer/exporter (verify/geometry-import, PR #42).

Expectations and tolerances were committed before running
(validation/reports/geometry-import-verification.md §1, IDs A1–A7). All fixtures are the
verifier's own (tests/data/geometry_import_verify/avl/). The expected values come from the
AVL 3.52 documentation (avl_doc-AVL350-04242025.txt) and source (amake.f, amass.f, ainput.f)
in the tarball fetched by the project's recipe, not from the implementer's code.
"""

from __future__ import annotations

import itertools
import math
import shutil
from pathlib import Path

import numpy as np
import pytest
from _verify_gi_avl import avl_binary, run_st, write_canonical_avl

from aeroforge.io import GeometryImportError, export_avl, import_geometry

D = Path(__file__).parent / "data" / "geometry_import_verify" / "avl"
IN = 0.0254  # m per inch (exact by definition)
G = 1e-3  # kg per gram
LB = 0.45359237  # kg per avoirdupois pound (exact by definition)

needs_avl = pytest.mark.skipif(avl_binary() is None, reason="AVL 3.52 not built (.tools/bin/avl)")


def _close(a, b, tol):
    return all(abs(x - y) <= tol * max(1.0, abs(y)) for x, y in zip(a, b, strict=True))


# ------------------------------------------------------------------------------------------
# A1 / A2: SCALE before TRANSLATE, chord × Xscale, ANGLE + Ainc, YDUPLICATE about Ydupl
# ------------------------------------------------------------------------------------------
def test_a1_a2_surface_transforms_and_ydupl_mirror():
    r = import_geometry(D / "stress.avl")
    w = r.model.geometry.wings
    s, t, da, ydupl = (1.1, 1.2, 0.9), (2.0, 2.5, 1.0), 2.5, 2.5
    raw = [
        ((0.0, 0.0, 0.0), 14.0, 1.5),
        ((1.0, 20.0, 1.5), 12.0, 0.5),
        ((3.0, 45.0, 4.0), 8.0, -2.0),
    ]
    for k, (p, c, ainc) in enumerate(raw):
        le = [(s[i] * p[i] + t[i]) * IN for i in range(3)]
        got = w["Wing"].sections[k]
        assert _close(got.leading_edge, le, 1e-12)
        assert abs(got.chord - s[0] * c * IN) <= 1e-12
        assert abs(got.twist - math.radians(ainc + da)) <= 1e-12
        # duplicate: reflected about the x-z plane at y = Ydupl (final coordinates; ainput.f
        # calls SDUPL after the section transforms, amake.f YOFF = 2*YDUPL)
        dup = w["Wing_dup"].sections[k]
        le_d = [le[0], 2.0 * ydupl * IN - le[1], le[2]]
        assert _close(dup.leading_edge, le_d, 1e-12)
        assert abs(dup.chord - got.chord) <= 1e-15 and abs(dup.twist - got.twist) <= 1e-15
    assert not w["Wing"].symmetric and not w["Wing_dup"].symmetric
    assert w["Stab"].symmetric  # YDUPLICATE 0.0 → canonical x-z symmetry


# ------------------------------------------------------------------------------------------
# A5: .mass units, multiplier/adder lines, column order (amass.f)
# ------------------------------------------------------------------------------------------
def test_a5_mass_file_units_factors_and_columns():
    r = import_geometry(D / "stress.avl")
    items = r.model.mass.items
    # '*' line: FAC = (2, 1, ...), '+' line: ADD x = 0.5; value = FAC*v + ADD (amass.f)
    w = items["wing"]
    assert abs(w.mass - 2 * 500.0 * G) <= 1e-15
    assert _close(w.cg, [(4.0 + 0.5) * IN, 0.0, 0.5 * IN], 1e-14)
    kI = G * IN**2
    ref = (9000 * kI, 800 * kI, 9700 * kI, 10 * kI, -20 * kI, 5 * kI)  # Ixy = ∫xy dm (amass.f)
    got = (w.inertia.ixx, w.inertia.iyy, w.inertia.izz, w.inertia.ixy, w.inertia.ixz, w.inertia.iyz)
    assert all(abs(a - b) <= 1e-14 * abs(b) for a, b in zip(got, ref, strict=True))
    b = items["battery"]  # optional inertia columns absent
    assert abs(b.mass - 300 * G) <= 1e-15 and _close(b.cg, [-8.5 * IN, IN, -0.5 * IN], 1e-14)


def test_a5_lunit_with_named_unit_is_not_read_as_metres():
    # "Lunit = 1.0 in" declares 1 Lunit = 1 inch; "Munit = 1.0 lb" 1 Munit = 1 lb.
    r = import_geometry(D / "features.avl")
    assert abs(r.report.units.length_factor - IN) <= 1e-16
    assert abs(r.report.units.mass_factor - LB) <= 1e-16
    w = r.model.mass.items["wing"]
    assert abs(w.mass - 2.0 * LB) <= 1e-15
    assert abs(w.inertia.ixx - 10 * LB * IN**2) <= 1e-15
    sec0 = r.model.geometry.wings["Wing"].sections[0]
    assert _close(sec0.leading_edge, [1.0 * IN, 0.0, 0.5 * IN], 1e-14)


def test_a7_units_required_and_conflicts_refused(tmp_path):
    shutil.copy(D / "port_only.avl", tmp_path / "p.avl")
    with pytest.raises(GeometryImportError, match="units"):
        import_geometry(tmp_path / "p.avl")
    with pytest.raises(GeometryImportError):
        import_geometry(D / "stress.avl", units="m")  # .mass says 0.0254 m


# ------------------------------------------------------------------------------------------
# A3: controls
# ------------------------------------------------------------------------------------------
def test_a3_controls_chord_fraction_eta_mirror():
    r = import_geometry(D / "stress.avl")
    w = r.model.geometry.wings
    les = [np.array(s.leading_edge) for s in w["Wing"].sections]
    arc = [0.0]
    for a, b in itertools.pairwise(les):
        arc.append(arc[-1] + math.hypot(b[1] - a[1], b[2] - a[2]))
    eta1 = arc[1] / arc[2]
    f, a = w["Wing"].control_surfaces["flap"], w["Wing"].control_surfaces["aileron"]
    assert abs(f.chord_fraction - 0.25) <= 1e-12 and abs(a.chord_fraction - 0.30) <= 1e-12
    assert f.eta_start == 0.0 and abs(f.eta_end - eta1) <= 1e-12
    assert abs(a.eta_start - eta1) <= 1e-12 and a.eta_end == 1.0
    e = w["Stab"].control_surfaces["elevator"]
    assert e.mirror == "symmetric" and abs(e.chord_fraction - 0.35) <= 1e-12
    rd = w["Fin"].control_surfaces["rudder"]
    assert rd.kind == "rudder" and abs(rd.chord_fraction - 0.40) <= 1e-12


def test_a3_a6_unrepresentable_items_are_reported():
    r = import_geometry(D / "features.avl")
    ent = r.report.entries

    def status(pred):
        return {e.status for e in ent if pred(e)}

    assert status(lambda e: "'slat'" in e.item) == {"unsupported"}  # Xhinge < 0 (LE device)
    assert "approximated" in status(lambda e: "'aileron'" in e.item and "SgnDup" in e.message)
    assert "approximated" in status(lambda e: "'aileron'" in e.item and "hinge vector" in e.message)
    assert status(lambda e: "x/c range" in e.item) == {"unsupported"}
    assert status(lambda e: e.item.endswith("CLAF")) == {"dropped"}
    assert status(lambda e: "DESIGN" in e.item) == {"dropped"}
    assert status(lambda e: e.item.endswith("NOWAKE")) == {"dropped"}
    assert status(lambda e: e.item.endswith("COMPONENT")) == {"dropped"}
    assert status(lambda e: e.item.startswith("BODY 'Pod'")) == {"unsupported"}
    assert "approximated" in status(lambda e: e.item.startswith("BODY 'Fuse' BFILE"))
    # CONTROL gain 0.5: recorded as the canonical/AVL factor (not silently lost)
    conv = r.model.meta.sources[0].sign_conversions
    assert any("flap" in c and "0.5" in c for c in conv)


@pytest.mark.xfail(
    strict=True,
    reason="GI-V5: surface-level CDCL (before the first SECTION) gets no report entry; only "
    "section-level CDCL is reported (avl.py ~l.863). Kept in solver_hints only.",
)
def test_a6_surface_level_cdcl_is_reported():
    r = import_geometry(D / "features.avl")
    assert any("CDCL" in e.item for e in r.report.entries)


@pytest.mark.xfail(
    strict=True,
    reason="GI-V3: YDUPLICATE with Ydupl != 0: the duplicate's controls become independent "
    "canonical controls (aileron_2, flap_2); the AVL coupling (one control variable, "
    "SgnDup) is lost, yet every entry for them is 'mapped'.",
)
def test_a3_ydupl_control_coupling_loss_is_reported():
    r = import_geometry(D / "stress.avl")
    dup_ctl = [e for e in r.report.entries if "Wing_dup/control_surfaces" in (e.target or "")]
    assert dup_ctl
    assert any(e.status != "mapped" and e.status != "assumed" for e in dup_ctl)


# ------------------------------------------------------------------------------------------
# A4: AVL oracle
# ------------------------------------------------------------------------------------------
def _copy(tmp: Path) -> Path:
    for f in D.iterdir():
        shutil.copy(f, tmp / f.name)
    return tmp


def _within(a, b, k=2.0, rel=0.0):
    return abs(a[0] - b[0]) <= k * max(a[1], b[1]) + rel * abs(a[0])


@pytest.mark.oracle
@needs_avl
def test_a4_canonical_model_equals_avl_semantics(tmp_path):
    """AVL on my minimal writer of the canonical model vs AVL on (i) my original file and
    (ii) a file hand-written from the AVL doc semantics with the duplicate as an explicit
    surface. (ii) has the same surface structure as the writer: every printed value within
    2 units of its last digit. (i) differs in structure (YDUPLICATE vs an explicit surface):
    rel 1e-4 + 2 printed units (pre-registered), with one named AVL-internal exception."""
    w = _copy(tmp_path)
    r = import_geometry(w / "stress.avl")
    lat = {"Wing": (10, 1.0, 28, 1.0), "Wing_dup": (10, 1.0, 28, 1.0), "Stab": (8, 1.0, 12, 1.0),
           "Fin": (8, 1.0, 10, 1.0)}  # fmt: skip
    (w / "mine.avl").write_text(
        write_canonical_avl(r.model, unit_m=IN, lattice=lat, mach=0.15, cdp=0.012)
    )
    (w / "explicit.avl").write_text(_explicit_from_avl_doc((w / "stress.avl").read_text()))
    o = run_st(w, "stress.avl")
    m = run_st(w, "mine.avl")
    e = run_st(w, "explicit.avl")
    # (ii) hand-derived semantics: identical except the rudder sign (the canonical rudder is
    # positive TE left, the AVL file's rudder positive TE right: docs/conventions.md)
    bad = []
    for k, v in e.items():
        if k.startswith("tot:Surf") or k.startswith("tot:rudder"):
            continue
        mv = m[k]
        if "d[rudder]" in k:
            mv = (-mv[0], mv[1])
        if not _within(v, mv):
            bad.append((k, v[0], mv[0]))
    assert not bad, bad
    # (i) original with YDUPLICATE: non-control values and combined control derivatives.
    comb = {"flap": [("flap", 1), ("flap_2", 1)], "aileron": [("aileron", 1), ("aileron_2", -1)],
            "elevator": [("elevator", 1)], "rudder": [("rudder", -1)]}  # fmt: skip
    bad = []
    for k, v in o.items():
        if k.startswith("tot:Surf") or k in (
            "tot:flap",
            "tot:aileron",
            "tot:elevator",
            "tot:rudder",
        ):
            continue
        if "d[" in k:
            pre, nm = k.split("d[")[0], k.split("d[")[1].rstrip("]")
            s = sum(sg * m[f"{pre}d[{n}]"][0] for n, sg in comb[nm])
            u = sum(m[f"{pre}d[{n}]"][1] for n, _ in comb[nm])
            mv = (s, u)
        else:
            mv = m[k]
        if not _within(v, mv, rel=1e-4):
            bad.append((k, v[0], mv[0]))
    # Known AVL-internal difference (not the importer): CLd of the antisymmetric aileron is a
    # near-cancellation (+0.0122 − 0.0123); AVL gives −9.1e-5 with YDUPLICATE and −8.2e-5
    # for the hand-written explicit duplicate (ii), which equals the canonical writer.
    assert [b[0] for b in bad] in ([], ["CLd[aileron]"]), bad


def _explicit_from_avl_doc(src: str) -> str:
    """stress.avl with the Wing's SCALE/TRANSLATE/ANGLE/YDUPLICATE expanded by hand from the
    AVL doc (independent of aeroforge): LE' = s⊙p + t, chord' = s_x c, Ainc' = Ainc + dAinc,
    duplicate y' = 2 Ydupl − y written tip → root so that AVL's top side is up."""
    sx, sy, sz, tx, ty, tz, da, yd = 1.1, 1.2, 0.9, 2.0, 2.5, 1.0, 2.5, 2.5
    secs = [((0, 0, 0), 14, 1.5, "NACA\n2412", ["flap"]),
            ((1, 20, 1.5), 12, 0.5, "NACA\n4415", ["flap", "aileron"]),
            ((3, 45, 4), 8, -2.0, "AFILE\nvfoil.dat", ["aileron"])]  # fmt: skip
    hinge = {"flap": 0.75, "aileron": 0.70}

    def sec(p, c, a, af, ctl, mirror):
        x, y, z = sx * p[0] + tx, sy * p[1] + ty, sz * p[2] + tz
        if mirror:
            y = 2 * yd - y
        out = f"SECTION\n{x!r} {y!r} {z!r} {sx * c!r} {a + da!r}\n{af}\n"
        for n in ctl:
            out += f"CONTROL\n{n}{'_2' if mirror else ''} 1.0 {hinge[n]!r} 0. 0. 0. 1.0\n"
        return out

    sep = "#==========================================================\n"
    parts = src.split(sep)
    right = "SURFACE\nWing\n10 1.0 28 1.0\nCOMPONENT\n1\n" + "".join(sec(*s, False) for s in secs)
    left = "SURFACE\nWing_dup\n10 1.0 28 1.0\nCOMPONENT\n1\n" + "".join(
        sec(*s, True) for s in reversed(secs)
    )
    return parts[0] + sep + right + left + sep + sep.join(parts[2:])


@pytest.mark.oracle
@needs_avl
def test_a4_export_with_hints_round_trip_identical(tmp_path):
    w = _copy(tmp_path)
    r = import_geometry(w / "roundtrip.avl")
    ex = export_avl(r.model, hints=r.solver_hints["avl"], units="in")
    (w / "rt_exp.avl").write_text(ex.avl_text)
    o = run_st(w, "roundtrip.avl", deflections={"flap": 3.0, "aileron": 2.0, "elevator": -2.0})
    e = run_st(w, "rt_exp.avl", deflections={"flap": 3.0, "aileron": 2.0, "elevator": -2.0})
    bad = [(k, o[k][0], e.get(k)) for k in o if k not in e or not _within(o[k], e[k])]
    assert not bad, bad
    assert any("body Fuse" in s for s in ex.losses)  # the BODY loss is reported


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-V1: export_avl writes NACA sections on a surface defined toward -y (and any "
    "5-digit NACA) as 321-point inline AIRFOIL blocks; AVL 3.52 aborts the LOAD "
    "('Airfoil array overflow. Increase IBX to 322', ainput.f IBX=300).",
)
def test_a4_export_of_port_side_cambered_surface_loads_in_avl(tmp_path):
    w = _copy(tmp_path)
    r = import_geometry(w / "port_only.avl", units="m")
    (w / "p_exp.avl").write_text(export_avl(r.model, hints=r.solver_hints["avl"]).avl_text)
    o = run_st(w, "port_only.avl")
    e = run_st(w, "p_exp.avl")  # raises RuntimeError: AVL produced no ST output
    assert all(_within(o[k], e[k]) for k in o if not k.startswith("tot:Surf"))


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-V2: export_avl writes a YDUPLICATE (Ydupl != 0) pair as two surfaces in "
    "different AVL components and two control variables; AVL CLtot changes 0.274 -> 0.231 "
    "(-16 %) while the export reports no loss.",
)
def test_a4_export_of_ydupl_nonzero_preserves_avl_results(tmp_path):
    w = _copy(tmp_path)
    r = import_geometry(w / "ydup_sym.avl", units="m")
    ex = export_avl(r.model, hints=r.solver_hints["avl"])
    (w / "y_exp.avl").write_text(ex.avl_text)
    o = run_st(w, "ydup_sym.avl")
    e = run_st(w, "y_exp.avl")
    same = all(_within(o[k], e[k], rel=1e-4) for k in o if k.startswith("tot:C"))
    assert same or ex.losses
