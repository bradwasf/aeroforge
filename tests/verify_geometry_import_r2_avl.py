"""Round-2 verification of the AVL export and import fixes (verify/geometry-import-r2, PR #42).

Expectations E1, E2, E4 and E6 were committed before running
(validation/reports/geometry-import-verification.md §R2.1, d59c5e5). The oracle is AVL 3.52
(built with the project recipe into ``.tools/bin/avl``) run on the verifier's original file:
an export must reproduce AVL's printed output for the original. Fixtures:
``tests/data/geometry_import_verify/r2/avl/`` (written by the verifier from the AVL doc).
Campaign scripts (full E1 fuzz, E2 table, camber-note measurement):
``tests/data/geometry_import_verify/r2/tools/avl_*.py``.

"Without hints" (E2) means the import's hints with the structural entries removed
(YDUPLICATE pairing, COMPONENT, inverted-NACA bookkeeping); the vortex-lattice hints are kept,
so that a difference in AVL's output can only come from the structure of the written file.
"""

from __future__ import annotations

import functools
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

TOOLS = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "tools"
sys.path.insert(0, str(TOOLS))

from _verify_gi_avl import avl_binary  # noqa: E402
from avl_r2_lib import compare, max_total_rel, runs, strip_structural_hints  # noqa: E402

from aeroforge.io import export_avl, import_geometry  # noqa: E402

R2 = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "avl"
D1 = Path(__file__).parent / "data" / "geometry_import_verify" / "avl"

needs_avl = pytest.mark.skipif(avl_binary() is None, reason="AVL 3.52 not built (.tools/bin/avl)")
oracle = [pytest.mark.oracle, needs_avl]


@functools.cache
def _e2(config: str) -> dict:
    """AVL on the original file and on its exports (with hints; without structural hints).
    Cached: each configuration is run once per session."""
    work = Path(tempfile.mkdtemp(prefix=f"r2avl_{config}_"))
    shutil.copy(R2 / f"{config}.avl", work / f"{config}.avl")
    r = import_geometry(work / f"{config}.avl", units="m")
    h = r.solver_hints["avl"]
    o = runs(work, f"{config}.avl")
    out = {"report": r.report}
    for tag, hh in (("hints", h), ("nohints", strip_structural_hints(h))):
        ex = export_avl(r.model, hints=hh)
        (work / f"{tag}.avl").write_text(ex.avl_text)
        e = runs(work, f"{tag}.avl", deflect=(tag == "hints"))
        out[tag] = {
            "bad": compare(o, e, controls=(tag == "hints")),
            "total_rel": max_total_rel(o, e),
            "losses": ex.losses,
            "text": ex.avl_text,
        }
    return out


# ------------------------------------------------------------------------------------------
# E2 (GI-V2): with hints, every printed ST value within 2 units of its last digit
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "config",
    [
        "c1_ydup_dihedral",  # YDUPLICATE 0.5, dihedral, aileron SgnDup −1 + flap SgnDup +1
        "c2_ydup_neg_port",  # YDUPLICATE −0.4, surface toward −y, NACA 4412
        "c3_ydup_gap",  # YDUPLICATE 1.0, halves do not touch
        "c4_components",  # explicit COMPONENT grouping incl. an abutting winglet
        "c6_abut_twocomp",  # abutting surfaces, different explicit COMPONENTs
        "c7x_ydup_transforms_sx1",  # YDUPLICATE + SCALE (x = 1) + TRANSLATE + ANGLE
        "c1_ydup_dihedral_sym",
        "c2_ydup_neg_port_sym",
        "c3_ydup_gap_sym",
    ],
)
@pytest.mark.oracle
@needs_avl
def test_e2_export_with_hints_reproduces_avl(config):
    r = _e2(config)["hints"]
    assert not r["bad"], r["bad"][:10]


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-A1 (major): an original file with two abutting SURFACEs and no COMPONENT "
    "keyword (AVL default: one component per surface) is exported WITH hints as one AVL "
    "COMPONENT: _abutting_components groups every wing whose component hint is None. AVL 3.52 "
    "CLtot 0.41103 → 0.52066 (+26.7 %), Cmtot −0.10926 → −0.13514, CDind 0.0111362 → "
    "0.0088991; no loss entry. Introduced by fix round 1 (GI-V2 fix).",
)
def test_e2_c5_abutting_surfaces_without_component_keyword_with_hints():
    r = _e2("c5_abut_nocomp")["hints"]
    assert not r["bad"], (r["total_rel"], r["bad"][:6])


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-A3 (minor): SCALE with Xscale ≠ 1 and a default hinge vector (0 0 0): AVL "
    "3.52 multiplies the chord·Xhinge term of the default hinge vector by Xscale twice "
    "(amake.f: CHORDL/CHORDR are already scaled, then VHX·XYZSCAL(1)), so AVL's hinge axis is "
    "not the geometric hinge line the canonical control carries. The export with hints writes "
    "absolute geometry with hinge vector 0 0 0 and the aileron behaves differently: "
    "CLd[aileron] −5.9e-05 → −4.6e-05, CLb with the aileron at 3° −0.044652 → −0.043584 "
    "(−2.4 %); undeflected values identical. With Xscale = 1 (c7x) the export is identical.",
)
def test_e2_c7_scale_x_default_hinge_with_hints():
    r = _e2("c7_ydup_transforms")["hints"]
    assert not r["bad"], r["bad"][:6]


# ------------------------------------------------------------------------------------------
# E2 without structural hints: identical non-control values, or a loss naming the difference
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "config",
    ["c1_ydup_dihedral_sym", "c2_ydup_neg_port_sym", "c4_components", "c7_ydup_transforms_sym"],
)
@pytest.mark.oracle
@needs_avl
def test_e2_without_hints_abutting_pair_is_identical(config):
    """A YDUPLICATE pair whose halves touch is written as two surfaces in one COMPONENT:
    identical undeflected (non-control) values. Symmetric sections isolate the structure."""
    r = _e2(config)["nohints"]
    assert not r["bad"], r["bad"][:6]


@pytest.mark.parametrize(
    "config", ["c1_ydup_dihedral", "c2_ydup_neg_port", "c3_ydup_gap", "c7_ydup_transforms"]
)
@pytest.mark.oracle
@needs_avl
def test_e2_without_hints_cambered_image_difference_is_listed(config):
    """Cambered image half written as coordinates (AVL's GETCAM camber differs from its NACA
    keyword): the difference is real and listed. The _sym variants (above) show that the
    structure alone causes no difference for touching halves."""
    r = _e2(config)["nohints"]
    assert r["bad"]
    assert any("written as 201 coordinates" in x or "reduced to 201" in x for x in r["losses"])


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-A2 (major by the pre-registered E2 rule: a total changes by > 1 % with no "
    "loss entry): without hints, abutting wings are grouped into one AVL COMPONENT by "
    "inference, and the inference is never listed in losses. C6 (explicit COMPONENT 1 and 2): "
    "CLtot 0.41103 → 0.52066 (+26.7 %). A loss line naming the inferred grouping would satisfy E2.",
)
def test_e2_inferred_component_grouping_is_listed():
    r = _e2("c6_abut_twocomp")["nohints"]
    assert not r["bad"] or any("COMPONENT" in x.upper() for x in r["losses"]), r["bad"][:6]


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-A4 (minor): without hints, a YDUPLICATE pair whose halves do not touch "
    "(C3, Ydupl 1.0, panel y 1.2–2.0, NACA 0012) is written as two surfaces in different AVL "
    "components; AVL's image shares the parent's component (amake.f SDUPL: LNCOMP(NNI) = "
    "LNCOMP(NN)). Totals identical to the printed digits except CDind 0.0004121 → 0.0004118; "
    "Cma 0.022428 → 0.022461, Xnp 0.156656 → 0.156508. No loss entry.",
)
def test_e2_without_hints_gap_pair():
    r = _e2("c3_ydup_gap_sym")["nohints"]
    assert not r["bad"] or any("COMPONENT" in x.upper() for x in r["losses"]), r["bad"][:6]


# ------------------------------------------------------------------------------------------
# E4 (GI-V3), E6 (GI-V5)
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("path", "units"), [(D1 / "stress.avl", None), (R2 / "c1_ydup_dihedral.avl", "m")]
)
def test_e4_ydupl_coupling_reported_for_every_duplicate_control(path, units):
    r = import_geometry(path, **({"units": units} if units else {}))
    pairs = [(w, sh["ydup_pair"]["dup"]) for w, sh in r.solver_hints["avl"]["surfaces"].items() if sh.get("ydup_pair")]  # fmt: skip
    assert pairs
    for _, dup in pairs:
        ctl = r.model.geometry.wings[dup].control_surfaces
        assert ctl
        for cid in ctl:
            es = [e for e in r.report.entries if (e.target or "").endswith(f"/wings/{dup}/control_surfaces/{cid}")]  # fmt: skip
            assert any(e.status == "approximated" and "coupling" in e.item for e in es), cid


@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-A5 (minor): the halves of a Ydupl ≠ 0 pair get different roles (defined half "
    "'main_wing', image 'other'), reported as 'one main wing per model'. The canonical model "
    "accepts two main_wing wings (Aircraft.model_validate) and no such rule is documented; "
    "pre-registered E4 asks for equal roles.",
)
def test_e4_ydupl_pair_roles_equal():
    r = import_geometry(R2 / "c1_ydup_dihedral.avl", units="m")
    w = r.model.geometry.wings
    assert w["Wing"].role == w["Wing_dup"].role


def test_e6_surface_level_cdcl_reported():
    r = import_geometry(R2 / "e6_surface_cdcl.avl", units="m")
    es = [e for e in r.report.entries if "CDCL" in e.item]
    # one entry, located at the SURFACE (line 7); there is no section-level CDCL in the file
    assert len(es) == 1 and es[0].location.endswith(":7") and es[0].status != "mapped"


# ------------------------------------------------------------------------------------------
# E1 (GI-V1): seeded subset of the load fuzz (the full campaign: avl_e1_fuzz.py, 240 seeds)
# ------------------------------------------------------------------------------------------
E1_SEEDS = list(range(1000, 1015))


@pytest.mark.parametrize("seed", E1_SEEDS)
@pytest.mark.oracle
@needs_avl
def test_e1_every_export_loads_in_avl(tmp_path, seed):
    import avl_e1_fuzz

    r = avl_e1_fuzz.run_case(tmp_path, seed)
    if r["import"] != "ok":
        assert r["import"].startswith("refused"), r["import"]  # typed refusal only
        return
    assert not r.get("mutate"), r["mutate"]
    assert set(r["exports"]) == {"hints", "stripped", "none"}
    assert not any(r["exports"].values()), r["exports"]


# ------------------------------------------------------------------------------------------
# H2 (coordinator item): export_avl's _AVL_CAMBER_NOTE
# ------------------------------------------------------------------------------------------
@functools.cache
def _camber() -> dict:
    import avl_camber_note

    return avl_camber_note.measure(Path(tempfile.mkdtemp(prefix="r2avl_camber_")))


@pytest.mark.oracle
@needs_avl
def test_h2_camber_note_measured():
    """Coordinates (the exporter's 201 points) vs AVL's NACA 4412 keyword, AVL 3.52, alpha 3°, on
    three wings (avl_camber_note.WINGS). The measured values (report §R2): ΔCL +0.0053 to
    +0.0064 (+0.98 % to +1.09 %), ΔCm −0.0002 to +0.0007."""
    m = _camber()
    for v in m.values():
        assert 0.005 <= v["dCL"] <= 0.0065 and 0.009 <= v["dCL_rel"] <= 0.0115, v
        assert -0.0003 <= v["dCm"] <= 0.0008, v


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason="GI-R2-A6 (minor, H2): the loss text claims 'CL changes by +0.005 (+0.8 %) and Cm by "
    "+0.0007' with no geometry; on three wings AVL 3.52 gives +0.0053/+0.0061/+0.0064 "
    "(+0.98/+0.99/+1.09 %) and ΔCm +0.0007/+0.0007/−0.0002 (sign depends on the wing).",
)
def test_h2_camber_note_claim_holds():
    for v in _camber().values():
        assert 0.0075 <= v["dCL_rel"] <= 0.0085, v  # "+0.8 %" as printed (one digit)
