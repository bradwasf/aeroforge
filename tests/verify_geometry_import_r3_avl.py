"""Round-3 verification of the AVL COMPONENT, hinge and role fixes (verify/geometry-import-r3,
PR #42 fix round 2 at 290c43c).

Expectations R3-A1 to R3-A6 were committed before running
(validation/reports/geometry-import-verification.md §R3.1, cf99ca5). The oracle is AVL 3.52,
built with the project recipe into ``.tools/bin/avl``. It runs the verifier's original files
in ``tests/data/geometry_import_verify/r3/avl/``.

The effective component partition of a written AVL file follows AVL's own rules, which
:mod:`avl_r3_lib` implements from the source:
- the default component index is ``LNCOMP = ISURF`` (ainput.f:305);
- ``COMPONENT`` overrides it;
- a YDUPLICATE image is surface NSURF + 1 and shares its parent's index (amake.f:736, 886).

"Without hints" means the round-2 ``strip_structural_hints`` (V-R2-1).
"""

from __future__ import annotations

import functools
import json
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "data" / "geometry_import_verify" / "r2" / "tools"))
sys.path.insert(0, str(HERE / "data" / "geometry_import_verify" / "r3" / "tools"))

from _verify_gi_avl import avl_binary  # noqa: E402
from avl_r2_lib import compare, max_total_rel, runs, strip_structural_hints  # noqa: E402
from avl_r3_lib import partition, stray_members, surfaces  # noqa: E402

from aeroforge.io import export_avl, import_geometry  # noqa: E402

R3 = HERE / "data" / "geometry_import_verify" / "r3" / "avl"
needs_avl = pytest.mark.skipif(avl_binary() is None, reason="AVL 3.52 not built (.tools/bin/avl)")

WITH_HINTS = [
    "a_mixed_collide",  # mixed COMPONENT; Fin's default index 5 = Htail's explicit 5 (merged by AVL)
    "c_abut_three_nocomp",  # inner/outer/winglet abutting, no COMPONENT
    "d_aircraft_nocomp",  # fin first, abutting wing panels, tail; no COMPONENT anywhere
    "e_ydup_gap",  # YDUPLICATE 0.8 (halves apart) and −0.3 toward −y, with dihedral/twist
    "f_hinges",  # SCALE Xscale 1.6 / 0.7 with default hinges; explicit hinge with SCALE
]


@functools.cache
def _rt(config: str) -> dict:
    work = Path(tempfile.mkdtemp(prefix=f"r3avl_{config}_"))
    shutil.copy(R3 / f"{config}.avl", work / f"{config}.avl")
    r = import_geometry(work / f"{config}.avl", units="m")
    h = r.solver_hints["avl"]
    o = runs(work, f"{config}.avl")
    out = {"report": r.report, "model": r.model, "src": (work / f"{config}.avl").read_text()}
    for tag, hh in (("hints", h), ("nohints", strip_structural_hints(h))):
        ex = export_avl(r.model, hints=hh)
        (work / f"{tag}.avl").write_text(ex.avl_text)
        e = runs(work, f"{tag}.avl", deflect=(tag == "hints"))
        out[tag] = {"bad": compare(o, e, controls=(tag == "hints")), "total_rel": max_total_rel(o, e),
                    "losses": ex.losses, "text": ex.avl_text}  # fmt: skip
    return out


# ------------------------------------------------------------------------------ R3-A1
@pytest.mark.oracle
@needs_avl
@pytest.mark.parametrize("config", WITH_HINTS)
def test_r3_a1_with_hints_reproduces_avl(config):
    """Every printed ST value (alpha 3°, β 2°, each control deflected in turn) within 2 printed
    units, and the written file's component partition equals the source's (by surface name)."""
    r = _rt(config)
    assert not r["hints"]["bad"], r["hints"]["bad"][:8]

    def names(text: str) -> list[list[str]]:
        return sorted(sorted({n.rstrip("'") for n in s}) for s in partition(text))

    assert names(r["hints"]["text"]) == names(r["src"])


# ------------------------------------------------------------------------------ R3-A2
_COLLISION = (
    "GI-R3-A1 (major): inferred COMPONENT numbers start at max(hinted) + 1 (= 1 without "
    "hints) and ignore the default index LNCOMP = ISURF (ainput.f:305) of every surface "
    "export_avl writes WITHOUT a COMPONENT keyword; such a surface whose position equals an "
    "inferred number silently joins that group, and the loss line names only the inferred "
    "members. "
)


@pytest.mark.parametrize(
    "config",
    [
        "c_abut_three_nocomp",
        pytest.param(
            "d_aircraft_nocomp",
            marks=pytest.mark.xfail(
                strict=True,
                reason=_COLLISION
                + (
                    "d_aircraft (no hints): the fin is written first, with no COMPONENT (index 1); "
                    "WingIn/WingOut get 'COMPONENT 1 inferred'. So AVL merges the fin into the wing: "
                    "CYtot −0.977 %, Cntot −1.18 %, Cnb −1.05 % against the same file with the fin "
                    "in its own component."
                ),
            ),
        ),
        pytest.param(
            "e_ydup_gap",
            marks=pytest.mark.xfail(
                strict=True,
                reason=_COLLISION
                + (
                    "e_ydup_gap (no hints): Wing is written first, with no COMPONENT; the Boomtail "
                    "mirror pair gets 'COMPONENT 1 inferred'. So the wing joins the tails: Cltot "
                    "−8.76 %, CYtot −7.0 %, Cmtot −1.22 %, Cma −0.85 % against the wing in its own "
                    "component."
                ),
            ),
        ),
    ],
)
def test_r3_a2_inferred_groups_are_what_the_loss_lines_say(config):
    """Without hints: every surface that shares an inferred COMPONENT number is named in that
    group's loss line (no surface joins a group by number collision)."""
    r = import_geometry(R3 / f"{config}.avl", units="m")
    ex = export_avl(r.model, hints=strip_structural_hints(r.solver_hints["avl"]))
    assert any("inferred" in x for x in ex.losses)
    assert stray_members(ex.avl_text, ex.losses) == []


_XFLR5 = HERE / "data" / "geometry_import_verify"


@pytest.mark.xfail(
    strict=True,
    reason=_COLLISION
    + (
        "Cross-format path (export_avl(model) with no hints): every XFLR5 plane with a double "
        "fin or a symmetric (cruciform) fin in the verifier fixtures (8 files) writes Main_Wing "
        "first with no COMPONENT, and the fin pair as 'COMPONENT 1 inferred'. AVL 3.52, alpha 3°, "
        "β 2°: double_fin3 Cma +26.4 % (0.0375 vs 0.02967), Cmtot −1.06 %, CDind +0.63 %; "
        "sym_fin Clb +4.2 %, Cntot +1.0 %, against the main wing in its own component."
    ),
)
@pytest.mark.parametrize("rel", ["r2/xflr5/double_fin3.xml", "xflr5/sym_fin.xml"])
def test_r3_a2_cross_format_export_fin_pair_does_not_capture_the_wing(rel):
    r = import_geometry(_XFLR5 / rel, units="m")
    ex = export_avl(r.model)
    assert stray_members(ex.avl_text, ex.losses) == []


@pytest.mark.xfail(
    strict=True,
    reason=_COLLISION
    + (
        "Mixed model: a_mixed_collide imported with hints (Wing has COMPONENT 1), plus a new wing "
        "with no hint that comes first in the model. It is written with no COMPONENT, so it gets "
        "index 1 and AVL merges it with Wing. No loss line."
    ),
)
def test_r3_a2_unhinted_wing_in_hinted_model_keeps_its_own_component():
    r = import_geometry(R3 / "a_mixed_collide.avl", units="m")
    g = r.model.geometry
    w = g.wings["Canard"]
    new = w.model_copy(update={"sections": [
        s.model_copy(update={"leading_edge": (s.leading_edge[0] + 6.0, *s.leading_edge[1:])})
        for s in w.sections]})  # fmt: skip
    m = r.model.model_copy(
        update={"geometry": g.model_copy(update={"wings": {"Tail2": new, **g.wings}})}
    )
    ex = export_avl(m, hints=r.solver_hints["avl"])
    comps = dict(surfaces(ex.avl_text))
    assert comps["Tail2"] != comps["Wing"] or any("COMPONENT" in x for x in ex.losses), comps


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason=(
        "GI-R3-A2 (minor, E2 rule 'without hints: within 2 units or a loss naming the structural "
        "difference'): with no component hints, export_avl writes the surfaces it does not group "
        "with AVL's default indices and says nothing. A source whose grouping was not the default "
        "(a_mixed_collide: Fin merged with Htail by number) changes silently: 41 printed values "
        "outside 2 units, CYtot −25 % (−0.01291 → −0.00966). Inherent without the hint; a single loss line "
        "('no COMPONENT hints: AVL default components') would satisfy the rule."
    ),
)
def test_r3_a2_nohints_default_components_are_stated():
    r = _rt("a_mixed_collide")["nohints"]
    assert not r["bad"] or any("COMPONENT" in x.upper() for x in r["losses"]), r["bad"][:6]


# ------------------------------------------------------------------------------ R3-A3
@pytest.mark.oracle
@needs_avl
def test_r3_a3_hinge_quirk_reported():
    """f_hinges: SCALE 1.6 (aileron, 3 sections with Xhinge 0.70/0.75/0.80) and 0.7 (elevator)
    with default hinge vectors: each has an approximated 'hinge axis' entry with the angle. The
    fin's explicit hinge vector with SCALE has none. (The exact reproduction is in test_r3_a1.)"""
    es = [e for e in _rt("f_hinges")["report"].entries if e.item.endswith("hinge axis")]
    items = sorted(e.item.split(" CONTROL ")[0] for e in es)
    assert items == ["SURFACE 'Htail'", "SURFACE 'Wing'"], items
    assert all(e.status == "approximated" and " deg from " in e.message for e in es)


# ------------------------------------------------------------------------------ R3-A4/A5
def test_r3_a4_gap_pairs_grouped_and_listed():
    """e_ydup_gap without hints: each non-touching mirror pair (Ydupl 0.8 and −0.3) is in one
    component of its own and a loss line names it."""
    r = import_geometry(R3 / "e_ydup_gap.avl", units="m")
    ex = export_avl(r.model, hints=strip_structural_hints(r.solver_hints["avl"]))
    for a in ("Boomtail", "Ventral"):
        loss = [x for x in ex.losses if f"{a}, {a}_dup: COMPONENT" in x]
        assert len(loss) == 1 and "mirror images" in loss[0], ex.losses


@pytest.mark.parametrize("config", ["a_mixed_collide", "e_ydup_gap", "f_hinges"])
def test_r3_a5_pair_roles_equal(config):
    r = import_geometry(R3 / f"{config}.avl", units="m")
    w = r.model.geometry.wings
    for wid in w:
        if wid.endswith("_dup"):
            assert w[wid].role == w[wid[:-4]].role, (wid, w[wid].role, w[wid[:-4]].role)


# ------------------------------------------------------------------------------ R3-A6
@functools.cache
def _camber() -> dict:
    import avl_camber_r3

    return avl_camber_r3.measure(Path(tempfile.mkdtemp(prefix="r3avl_camber_")))


@pytest.mark.oracle
@needs_avl
def test_r3_a6_camber_measured_on_r3_wings():
    """The measured values (report §R3), recorded with their printed precision."""
    m = _camber()
    want = json.loads((R3 / "camber_r3.json").read_text())
    for k, v in want.items():
        assert m[k]["dCL"] == pytest.approx(v["dCL"], abs=2e-5), (k, m[k])
        assert m[k]["dCm"] == pytest.approx(v["dCm"], abs=2e-5), (k, m[k])


@pytest.mark.oracle
@needs_avl
@pytest.mark.xfail(
    strict=True,
    reason=(
        "GI-R2-A6 still open (minor, H2): the rewritten note gives 'four wings: ΔCL +0.0050 to "
        "+0.0064 (+0.77 % to +1.09 %), ΔCm −0.0002 to +0.0007'. On the verifier's 6 new wings "
        "(NACA 4412, alpha 3°, same 201 points) 5 of 6 fall outside: ΔCL +0.0029 (delta AR 2) to "
        "+0.0068 (AR 16); ΔCL/CL +0.64 % (incidence 4°); ΔCm −0.0020 (swept 25°) and +0.00077 "
        "(AR 3). The range describes the 4 measured wings, not wings in general."
    ),
)
def test_r3_a6_camber_note_range_holds_on_r3_wings():
    for k, v in _camber().items():
        assert 0.00495 <= v["dCL"] <= 0.00645, (k, v)
        assert 0.00765 <= v["dCL_rel"] <= 0.01095, (k, v)
        assert -0.00025 <= v["dCm"] <= 0.00075, (k, v)
