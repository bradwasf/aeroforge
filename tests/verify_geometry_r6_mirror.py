"""Round-6 verifier (§17): the R5-G1 mirror-plane criterion (M1–M5).

Oracle: ``verify_geometry_r6_oracle.halfspace_volumes`` (exact V⁻, V⁺ of the starboard
half). For a half whose interior is connected, the halves overlap with positive volume iff
V⁻ > 0 and V⁺ > 0 (§17.2). The loft's verdict is the ``mirror_plane_overlap`` tag.
Criteria fixed in §17.1 before running.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
import verify_geometry_r6_oracle as O

from aeroforge.geometry import MeshSettings, build_mesh
from aeroforge.geometry.loft import mirror_tolerance

FOILS = {f"n{c}": {"naca": c} for c in O.NACA} | {"flat": {"coordinates": O.flat_bottom()}}


def _level(k: int) -> MeshSettings:
    return MeshSettings(airfoil_intervals=int(40 * 2.0**k), spanwise_subdivisions=int(4 * 2.0**k))


def _verdict(secs, settings=None, symmetric=True):
    m = build_mesh(O.wing_doc(secs, symmetric, FOILS), settings or MeshSettings())
    return m, m.components[0]


def _oracle(m, secs):
    les = np.array([s["le"] for s in secs], float)
    merged = abs(les[0][1]) <= 1e-9 and les[1][1] - les[0][1] > 0.0
    half = O.starboard_triangles(m, merged_root=merged)
    vm, vp = O.halfspace_volumes(m.vertices, half)
    ys = m.vertices[np.unique(half)][:, 1]
    ss = next(s for s in m.sections if s.component == "w")
    eps = mirror_tolerance(max(1.0, float(np.abs(ss.rings).max())))
    return vm, vp, float(ys.min()), float(ys.max()), eps


def _family_judged(first: int, n: int, levels=(0,)):
    """(seed, level, flag, V⁻, V⁺, ymin, ymax, ε) of family wings with valid mitres whose
    starboard half does not cross itself (exact)."""
    out = []
    for seed in range(first, first + n):
        secs, foils = O.mirror_family(seed)
        try:
            ac = O.wing_doc(secs, True, foils)
        except ValueError:
            continue  # model validation: a section LE below y = 0
        for lv in levels:
            m = build_mesh(ac, _level(lv))
            c = m.components[0]
            if "mitre_invalid" in c.tags:
                continue
            les = np.array([s["le"] for s in secs], float)
            merged = abs(les[0][1]) <= 1e-9 and les[1][1] - les[0][1] > 0.0
            half = O.starboard_triangles(m, merged_root=merged)
            if O.crossing_pairs(m.vertices, half):
                continue
            vm, vp, ymin, ymax, eps = _oracle(m, secs)
            out.append((seed, lv, "mirror_plane_overlap" in c.tags, vm, vp, ymin, ymax, eps))
    return out


# ============================================================================ M1 / M2 / M5
@pytest.mark.parametrize("first", [720000, 720100])
def test_m1_m2_family_flag_iff_exact_overlap(first):
    """My seeded family (§17.2), 40/4: no miss, no false flag; the flag also equals
    'lowest starboard mesh vertex below −ε' (the tested vertex set is complete)."""
    judged = _family_judged(first, 100)
    assert len(judged) >= 30
    assert any(j[2] for j in judged) and not all(j[2] for j in judged)
    for seed, lv, flag, vm, vp, ymin, ymax, eps in judged:
        overlap = vm > 0 and vp > 0 and ymin < -eps and ymax > eps
        assert flag == overlap, (seed, lv, flag, float(vm), float(vp), ymin, ymax)
        assert flag == (ymin < -eps), (seed, ymin, eps)


@pytest.mark.slow
def test_m5_family_level_1():
    judged = _family_judged(720200, 150, levels=(1,))
    assert len(judged) >= 40
    for seed, lv, flag, vm, vp, ymin, ymax, eps in judged:
        assert flag == (vm > 0 and vp > 0 and ymin < -eps and ymax > eps), (seed, lv)


def test_m2_reproducer_overlap_is_real():
    """§15's reproducer (root LE y = 0.02 m, dihedral 30°, 0012): V⁻ > 0 and V⁺ > 0."""
    secs = O.panels([0.0, 0.02, 0.0], [(30.0, 3.0)], foil="n0012")
    m, c = _verdict(secs)
    vm, vp, ymin, _ymax, _eps = _oracle(m, secs)
    assert c.tags["mirror_plane_overlap"] == pytest.approx(-ymin, rel=1e-12)
    assert vm > 0 and vp > 0


# ============================================================================ R6-G1
@pytest.mark.xfail(strict=True, reason="R6-G1: a starboard half lying in y ≤ ε that only touches "
                   "the plane is flagged as overlapping by its full thickness")  # fmt: skip
def test_r6_g1_half_touching_the_plane_from_the_port_side_is_not_an_overlap():
    """Minimal input: a symmetric fin whose section is plano-convex (lower surface y/c = 0
    exactly), first panel vertical from y = 0, tip LE at y = cos(π/2) = 6.1e-17 m (so model
    validation accepts it). The starboard half lies in y ≤ 6.1e-17 m < ε: the halves touch
    face to face (exact V⁺ ≤ 1.1e-17 m³, i.e. a sliver at most ε thick), each half is a
    closed, embedded shell, and the pair is the solid a user would expect. The loft flags
    'the two halves overlap ... by up to 0.1 m' and drops the volume. §16.2's proof assumes
    the half has interior points with y > 0 (here only within ε)."""
    secs = [dict(le=[0, 0, 0], chord=1.0, foil="flat"),
            dict(le=[0.1, 0, 1.0], chord=0.8, foil="flat"),
            dict(le=[0.3, math.cos(math.pi / 2), 1.5], chord=0.6, foil="flat")]  # fmt: skip
    m, c = _verdict(secs)
    vm, vp, ymin, ymax, eps = _oracle(m, secs)
    assert ymax <= eps and ymin < -0.09 and 0 < vp < 1e-16 and vm > 0.07  # the setting
    assert O.crossing_pairs(m.vertices, O.starboard_triangles(m)) == []  # embedded half
    assert "mirror_plane_overlap" not in c.tags  # fails: flagged with depth 0.1 m


def test_m2_same_fin_with_a_symmetric_section_is_a_real_overlap():
    """The same layout with NACA 0012: the half straddles the plane (V⁻ = V⁺): flagged,
    correctly (a fin given with symmetric=true by mistake doubles itself)."""
    secs = [dict(le=[0, 0, 0], chord=1.0, foil="n0012"),
            dict(le=[0.1, 0, 1.0], chord=0.8, foil="n0012"),
            dict(le=[0.3, math.cos(math.pi / 2), 1.5], chord=0.6, foil="n0012")]  # fmt: skip
    m, c = _verdict(secs)
    vm, vp, *_ = _oracle(m, secs)
    assert vm > 0.04 and vp > 0.04 and "mirror_plane_overlap" in c.tags


# ============================================================================ M3
@pytest.mark.parametrize("k", [1e-3, 1e3])
@pytest.mark.parametrize(("offset", "flagged"), [(-2.0, True), (-0.5, False), (0.5, False),
                                                  (2.0, False)])  # fmt: skip
def test_m3_plus_minus_epsilon_at_extreme_scales(k, offset, flagged):
    """Lowest starboard vertex placed at offset × ε on a wing scaled by k (spans 3e-3 m and
    3e3 m): flagged iff below −ε. Placement: shift the root LE (vertical-panel y is exact)."""
    def wing(y0):
        return O.panels([0.0, y0, 0.0], [(30.0, 3.0 * k)], chord=k, foil="n0012")

    m0, _ = _verdict(wing(0.05 * k))
    ymin0 = _oracle(m0, wing(0.05 * k))[2]
    y0 = 0.05 * k - ymin0
    m1, _ = _verdict(wing(y0))
    *_, eps = _oracle(m1, wing(y0))
    m, c = _verdict(wing(y0 + offset * eps))
    _, _, ymin, _, eps2 = _oracle(m, wing(y0 + offset * eps))
    assert eps2 == pytest.approx(eps, rel=1e-12)  # the scale moves with the root by ~1 ulp
    assert abs(ymin - offset * eps) <= 0.1 * eps  # placed to 10 % of ε
    assert ("mirror_plane_overlap" in c.tags) is flagged


# ============================================================================ M4
@pytest.mark.parametrize("dihedral", [0.0, 15.0, 45.0, 75.0])
@pytest.mark.parametrize("lv", [-1, 0, 1, 2])
def test_m4_merged_roots_are_not_flagged(dihedral, lv):
    """Root LE on y = 0 (one shell, mitred in y = 0), thick section, short panel: the half
    never reaches y < 0 (exact V⁻ = 0) and is not flagged, at 20/2 … 160/16."""
    secs = O.panels([0, 0, 0], [(dihedral, 0.6)], chord=0.8, foil="n0018")
    m, c = _verdict(secs, _level(lv))
    if "mitre_invalid" in c.tags:
        pytest.skip("mitre invalid at this dihedral/level (not this check's business)")
    vm, vp, ymin, *_ = _oracle(m, secs)
    assert vm == 0 and vp > 0 and ymin >= 0.0
    assert "mirror_plane_overlap" not in c.tags


@pytest.mark.parametrize("y0", [2e-9, 1e-6, 1e-3])
def test_m4_root_just_off_the_plane_with_dihedral_is_a_real_overlap(y0):
    """Root LE at y0 > 1e-9 m (two shells with root caps in the panel frame), dihedral 10°:
    the tilted root cap reaches y < 0; exact V⁻ > 0 and V⁺ > 0; flagged. (At y0 ≤ 1e-9 m the
    root is mitred in y = 0 and nothing is flagged: a cliff by design, §17.3 M4.)"""
    secs = O.panels([0, y0, 0], [(10.0, 3.0)], foil="n0012")
    m, c = _verdict(secs)
    vm, vp, *_ = _oracle(m, secs)
    assert vm > 0 and vp > 0 and "mirror_plane_overlap" in c.tags
    _m2, c2 = _verdict(O.panels([0, 1e-9, 0], [(10.0, 3.0)], foil="n0012"))
    assert "mirror_plane_overlap" not in c2.tags and c2.closed


@pytest.mark.parametrize("y0", [0.3, 1.0])
@pytest.mark.parametrize("dihedral", [0.0, 30.0])
def test_m4_centre_section_gap_is_not_flagged(y0, dihedral):
    secs = O.panels([0, y0, 0], [(dihedral, 2.0), (dihedral + 20, 0.8)], foil="n2412")
    m, c = _verdict(secs)
    vm, *_ = _oracle(m, secs)
    assert vm == 0 and "mirror_plane_overlap" not in c.tags and c.closed


@pytest.mark.parametrize("secs", [
    O.panels([0, -1.5, 0], [(0.0, 3.0)], foil="n0012"),  # straight through y = 0
    O.panels([0, -1.0, 0.2], [(20.0, 2.0), (-20.0, 1.0)], foil="n2412"),  # oblique, kinked
    O.panels([0, 0, 0], [(90.0, 1.2)], foil="n0012"),  # fin on y = 0
    O.panels([0, 0.0, 0], [(-90.0, 0.8)], foil="n0012"),  # ventral fin
])  # fmt: skip
def test_m4_non_symmetric_wings_never_get_the_mirror_tag(secs):
    _m, c = _verdict(secs, symmetric=False)
    assert "mirror_plane_overlap" not in c.tags
    assert c.closed and not c.tags.get("self_intersecting")
