"""Mass properties and structures against established independent implementations.

* A1  ``mass_properties.combine`` against AeroSandbox 4.2.10 ``MassProperties`` addition on 200
      random item sets (seed 20261214). AeroSandbox stores the tensor elements −∫xy dm, AeroForge
      the integrals +∫xy dm. Tolerance 1e-12 of max(|I|, m L²): both are exact sums.
* A2  the aeromatic++ radius-of-gyration constants and formula against JSBSim's source
      (``utils/aeromatic++/Aero*.cpp`` ``_roskam_t`` and ``Aircraft.cpp`` lines 463-472, commit
      f6565f4262ea81e3eead0c8327aeb1332bd82ba5, 2026-12-13), and the method against the two
      published Navion roll inertias (acceptance |error| ≤ 25 %).
* S1  ``CellSection`` against OpenAeroStruct 2.12.2 ``SectionPropertiesWingbox`` on 30 random
      rectangular boxes and ``SectionPropertiesTube`` on 10 random tubes (thin- vs thick-wall
      bounds as in tests/test_structures_oas_oracle.py).
* S2  ``solve_cantilever`` against the OpenAeroStruct spatial-beam FEM on tapered beams
      (per-element stiffness varying 10× root to tip, non-uniform nodes), three nodal load
      cases, 8 and 20 elements per half span: every node within 1e-8 of the maximum.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pytest

from aeroforge.analyses.mass_properties import (
    ROSKAM_RADII_AEROMATIC,
    MassItemData,
    combine,
    estimate_inertia_radii_of_gyration,
)

SEED = 20261214


# ============================================================================== A1
def _random_spd(rng: np.random.Generator, scale: float) -> np.ndarray:
    """A physically realisable inertia tensor (principal moments obey the triangle rule)."""
    a, b = rng.uniform(0.1, 1.0, 2) * scale
    c = rng.uniform(abs(a - b), a + b) if a != b else a
    q, _ = np.linalg.qr(rng.normal(size=(3, 3)))
    return q @ np.diag([a, b, c]) @ q.T


@pytest.mark.oracle
def test_a1_combine_matches_aerosandbox_mass_properties() -> None:
    asb = pytest.importorskip("aerosandbox")
    rng = np.random.default_rng(SEED)
    worst = 0.0
    for _ in range(200):
        n = int(rng.integers(1, 13))
        items, parts = [], []
        for k in range(n):
            m = float(rng.uniform(0.1, 500.0))
            r = rng.uniform(-10.0, 10.0, 3)
            tensor = _random_spd(rng, m * float(rng.uniform(0.01, 4.0)))
            # AeroForge: products as +∫ (tensor off-diagonals are their negatives)
            ixx, iyy, izz = tensor[0, 0], tensor[1, 1], tensor[2, 2]
            ixy, ixz, iyz = -tensor[0, 1], -tensor[0, 2], -tensor[1, 2]
            items.append(MassItemData(f"i{k}", m, tuple(r), (ixx, iyy, izz, ixy, ixz, iyz)))
            parts.append(asb.MassProperties(
                mass=m, x_cg=r[0], y_cg=r[1], z_cg=r[2], Ixx=ixx, Iyy=iyy, Izz=izz,
                Ixy=tensor[0, 1], Iyz=tensor[1, 2], Ixz=tensor[0, 2]))
        ours = combine(items).as_dict()
        ref = parts[0]
        for p in parts[1:]:
            ref = ref + p
        m_tot = ours["mass"]
        scale = max(max(abs(float(getattr(ref, k))) for k in ("Ixx", "Iyy", "Izz")),
                    m_tot * 100.0)
        assert ours["mass"] == pytest.approx(float(ref.mass), rel=1e-14)
        for i, k in enumerate(("x_cg", "y_cg", "z_cg")):
            assert abs(ours["cg"][i] - float(getattr(ref, k))) <= 1e-12 * 10.0
        pairs = (("ixx", "Ixx", 1), ("iyy", "Iyy", 1), ("izz", "Izz", 1), ("ixy", "Ixy", -1),
                 ("ixz", "Ixz", -1), ("iyz", "Iyz", -1))
        for a, b, sgn in pairs:
            d = abs(ours[a] - sgn * float(getattr(ref, b))) / scale
            worst = max(worst, d)
            assert d <= 1e-12, (a, ours[a], sgn * float(getattr(ref, b)))
    print(f"A1 worst |Δ|/max(|I|, m L²) over 200 sets: {worst:.3e}")


# ============================================================================== A2
#: JSBSim aeromatic++ ``_roskam_t[0][engines]`` (R̄x, R̄y, R̄z), commit f6565f42 (2026-12-13).
_AEROMATIC = {
    "light_ga": ((0.34, 0.33, 0.47), (0.27, 0.36, 0.42), (0.27, 0.35, 0.45), (0.27, 0.35, 0.45),
                 (0.27, 0.35, 0.45)),
    "high_performance": ((0.27, 0.36, 0.42),) * 5,
    "fighter_jet": ((0.27, 0.35, 0.40), (0.27, 0.35, 0.40), (0.29, 0.34, 0.41),
                    (0.29, 0.34, 0.41), (0.29, 0.34, 0.41)),
    "jet_transport": ((0.25, 0.38, 0.46), (0.25, 0.38, 0.46), (0.25, 0.38, 0.46),
                      (0.25, 0.36, 0.47), (0.32, 0.34, 0.47)),
    "prop_transport": ((0.32, 0.35, 0.47),) * 5,
}


def test_a2_radii_and_formula_match_aeromatic_source() -> None:
    assert {k: tuple(map(tuple, v)) for k, v in ROSKAM_RADII_AEROMATIC.items()} == _AEROMATIC
    m, b, length = 1000.0, 10.0, 8.0
    for cls, rows in _AEROMATIC.items():
        for n, (rx, ry, rz) in enumerate(rows):
            e = estimate_inertia_radii_of_gyration(m, b, length, cls, n)
            # Aircraft.cpp: I_x = m (R_x b/2)², I_y = m (R_y L/2)², I_z = m (R_z ((b+L)/2)/2)²
            assert e["ixx"] == pytest.approx(m * (rx * b / 2) ** 2, rel=1e-15)
            assert e["iyy"] == pytest.approx(m * (ry * length / 2) ** 2, rel=1e-15)
            assert e["izz"] == pytest.approx(m * (rz * ((b + length) / 2) / 2) ** 2, rel=1e-15)


@pytest.mark.xfail(strict=True, reason=(
    "method benchmark fails (model form): aeromatic light-GA R̄x = 0.27 applied at the stated "
    "gross mass overpredicts the Navion roll inertia by +44.4 % (Suit TN D-6643 Table I) and "
    "+65.7 % (Teper CR-96008 Table X-A), beyond the 25 % acceptance; aeromatic applies its "
    "radii to the empty aircraft, so the published loaded inertias are not like-for-like"))
def test_a2_radius_of_gyration_method_against_navion_roll_inertia() -> None:
    slug, ft = 14.593902937206364, 0.3048
    cases = {  # (mass kg, span m, Ixx kg m²)
        "Suit Table I": (1335.76, math.sqrt(6.04 * 17.112), 1742.33),
        "Teper Table X-A": (85.4 * slug, 33.4 * ft, 1048 * slug * ft * ft),
    }
    errs = {}
    for name, (m, b, ixx) in cases.items():
        rx = 0.27  # light GA, one engine
        errs[name] = m * (rx * b / 2) ** 2 / ixx - 1
        print(f"A2 {name}: Ixx estimate {m * (rx * b / 2) ** 2:.0f} vs {ixx:.0f} kg m² "
              f"({errs[name]:+.1%})")
    assert all(abs(e) <= 0.25 for e in errs.values())


# ============================================================================== S1 / S2
E, G = 71.0e9, 26.9e9


def _om():
    pytest.importorskip("openaerostruct")
    return pytest.importorskip("openmdao.api")


@pytest.fixture(autouse=True)
def _cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # OpenMDAO must not write into the repository


def _problem(build):
    om = _om()
    p = om.Problem(reports=False)
    build(p.model)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        p.setup()
        p.run_model()
    return p


def _mesh(y_half: np.ndarray, chord: float = 1.0) -> np.ndarray:
    y = np.concatenate([-y_half[::-1], y_half[1:]])
    mesh = np.zeros((2, len(y), 3))
    mesh[:, :, 1] = y
    mesh[1, :, 0] = chord
    return mesh


def _oas_box(x_fs: float, x_rs: float, h: float, t_s: float, t_w: float) -> dict[str, float]:
    from openaerostruct.structures.section_properties_wingbox import SectionPropertiesWingbox

    yh = np.linspace(0.0, 1.0, 3)
    surf = dict(
        name="wing", mesh=_mesh(yh), fem_model_type="wingbox", symmetry=False,
        original_wingbox_airfoil_t_over_c=h,
        data_x_upper=np.array([x_fs, x_rs]), data_x_lower=np.array([x_fs, x_rs]),
        data_y_upper=np.array([h / 2, h / 2]), data_y_lower=np.array([-h / 2, -h / 2]),
        E=E, G=G, struct_weight_relief=False, distributed_fuel_weight=False)
    n = 4

    def build(m):
        iv = _om().IndepVarComp()
        for k, v, u in (("streamwise_chords", 1.0, "m"), ("fem_chords", 1.0, "m"),
                        ("fem_twists", 0.0, "deg"), ("spar_thickness", t_w, "m"),
                        ("skin_thickness", t_s, "m"), ("t_over_c", h, None)):
            iv.add_output(k, val=np.full(n, v), units=u)
        m.add_subsystem("iv", iv, promotes=["*"])
        m.add_subsystem("sec", SectionPropertiesWingbox(surface=surf), promotes=["*"])

    p = _problem(build)
    return {k: float(p[k][0]) for k in ("A", "Iz", "Iy", "J")}


@pytest.mark.oracle
def test_s1_wingbox_and_tube_sections_against_oas() -> None:
    _om()
    from aeroforge.analyses.structures import CellSection

    rng = np.random.default_rng(SEED)
    worst = []
    n_done = 0
    while n_done < 30:
        w = float(rng.uniform(0.2, 0.9))
        h = float(w * rng.uniform(0.08, 0.5))
        if h > 0.3:
            continue
        t_s, t_w = (float(x) for x in rng.uniform(0.5e-3, 8e-3, 2))
        if max(t_s, t_w) / min(w, h) > 0.05:
            continue
        x_fs = float(rng.uniform(0.02, 0.98 - w))
        o = _oas_box(x_fs, x_fs + w, h, t_s, t_w)
        wm, hm = w - t_w, h - t_s
        nodes = np.array([[0.0, 0.0], [wm, 0.0], [wm, hm], [0.0, hm]]) + np.array(
            [x_fs + t_w / 2, -hm / 2])
        sec = CellSection(nodes, np.array([t_s, t_w, t_s, t_w]))
        izz, ixx, _ = sec.second_moments
        assert sec.material_area == pytest.approx(o["A"], rel=1e-12)
        bound = 3 * max(t_s, t_w) / min(w, h)
        for name, ours, theirs in (("Iz", izz, o["Iz"]), ("Iy", ixx, o["Iy"]),
                                   ("J", sec.torsion_constant, o["J"])):
            rel = abs(ours / theirs - 1)
            worst.append(rel / bound)
            assert rel <= bound, (name, w, h, t_s, t_w, ours, theirs)
        n_done += 1
    print(f"S1 box: worst |Δ|/bound over 30 boxes × 3 properties = {max(worst):.3f}")

    from openaerostruct.structures.section_properties_tube import SectionPropertiesTube

    worst_t = []
    for _ in range(10):
        r_o = float(rng.uniform(0.02, 0.5))
        t = float(r_o * rng.uniform(0.005, 0.1))

        def build(m, r_o=r_o, t=t):
            iv = _om().IndepVarComp()
            iv.add_output("radius", val=np.full(4, r_o), units="m")
            iv.add_output("thickness", val=np.full(4, t), units="m")
            m.add_subsystem("iv", iv, promotes=["*"])
            m.add_subsystem("sec", SectionPropertiesTube(surface={"mesh": _mesh(
                np.linspace(0.0, 1.0, 3))}), promotes=["*"])

        p = _problem(build)
        n, big_r = 256, r_o - t / 2
        ang = 2 * np.pi * np.arange(n) / n
        sec = CellSection(np.column_stack([big_r * np.cos(ang), big_r * np.sin(ang)]),
                          np.full(n, t))
        izz, ixx, _ = sec.second_moments
        bound = 2 * (math.pi / n) ** 2 + (t / (2 * big_r)) ** 2
        for ours, key in ((sec.material_area, "A"), (izz, "Iz"), (ixx, "Iy"),
                          (sec.torsion_constant, "J")):
            rel = abs(ours / float(p[key][0]) - 1)
            worst_t.append(rel / bound)
            assert rel <= bound, (key, r_o, t)
    print(f"S1 tube: worst |Δ|/bound over 10 tubes × 4 properties = {max(worst_t):.3f}")


def _oas_fem_tapered(y_half: np.ndarray, props_half: dict[str, np.ndarray],
                     loads_half: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    from openaerostruct.structures.assemble_k_group import AssembleKGroup
    from openaerostruct.structures.compute_nodes import ComputeNodes
    from openaerostruct.structures.spatial_beam_states import SpatialBeamStates

    mesh = _mesh(y_half)
    ny = mesh.shape[1]
    mid = ny // 2
    surf = dict(name="wing", mesh=mesh, fem_model_type="tube", fem_origin=0.375,
                symmetry=False, E=E, G=G, struct_weight_relief=False,
                distributed_fuel_weight=False)
    full = {k: np.concatenate([v[::-1], v]) for k, v in props_half.items()}
    loads = np.zeros((ny, 6))
    loads[mid:, 2] = loads_half[:, 0]
    loads[mid:, 4] = loads_half[:, 1]
    loads[:mid, 2] = loads_half[1:, 0][::-1]
    loads[:mid, 4] = loads_half[1:, 1][::-1]

    def build(m):
        iv = _om().IndepVarComp()
        iv.add_output("mesh", val=mesh, units="m")
        for k, u in (("A", "m**2"), ("Iy", "m**4"), ("Iz", "m**4"), ("J", "m**4")):
            iv.add_output(k, val=full[k], units=u)
        iv.add_output("loads", val=loads, units="N")
        m.add_subsystem("iv", iv, promotes=["*"])
        m.add_subsystem("nodes", ComputeNodes(surface=surf), promotes=["*"])
        m.add_subsystem("asm", AssembleKGroup(surface=surf), promotes=["*"])
        m.add_subsystem("states", SpatialBeamStates(surface=surf), promotes=["*"])

    d = _problem(build)["disp"]
    return d[mid:, 2].copy(), d[mid:, 4].copy()


@pytest.mark.oracle
@pytest.mark.parametrize("n_el", [8, 20])
@pytest.mark.parametrize("case", ["elliptic+torque", "uniform", "tip"])
def test_s2_tapered_beam_against_oas_fem(n_el: int, case: str) -> None:
    _om()
    from aeroforge.analyses.structures.beam import ElementStiffness, PointLoad, solve_cantilever

    half = 6.0
    y = half * (1 - np.cos(np.linspace(0.0, math.pi / 2, n_el + 1)))  # finer toward the tip
    mid_y = 0.5 * (y[:-1] + y[1:])
    taper = 1.0 - 0.9 * mid_y / half  # 10× root to tip
    iz = 4.0e-5 * taper**3
    jj = 6.0e-5 * taper**3
    props = {"A": 3.0e-3 * taper, "Iy": 2.0e-4 * taper**3, "Iz": iz, "J": jj}
    if case == "elliptic+torque":
        f = 1200.0 * np.sqrt(np.clip(1 - (y / half) ** 2, 0.0, None)) + 40.0
        t = -60.0 + 25.0 * y / half
    elif case == "uniform":
        f, t = np.full_like(y, 500.0), np.zeros_like(y)
    else:
        f, t = np.zeros_like(y), np.zeros_like(y)
        f[-1], t[-1] = 2000.0, -150.0
    ld = np.column_stack([f, t])
    ld[0] = 0.0
    uz, th = _oas_fem_tapered(y, props, ld)
    pls = [PointLoad(float(yk), force=float(a), torque=float(b))
           for yk, (a, b) in zip(y[1:], ld[1:], strict=True)]
    st = ElementStiffness(E * iz, G * jj, np.zeros(n_el), np.zeros(n_el))

    def zero(s, j):
        return np.zeros_like(s)

    r = solve_cantilever(y, zero, zero, pls, st, 0.0)
    dw = np.max(np.abs(r.deflection - uz)) / np.max(np.abs(uz))
    dt = np.max(np.abs(r.twist - th)) / max(np.max(np.abs(th)), 1e-300)
    print(f"S2 {case:16s} n={n_el:2d}: tip w {r.deflection[-1]:.9g} (OAS {uz[-1]:.9g}), "
          f"max|Δw|/max|w| {dw:.2e}, max|Δθ|/max|θ| {dt:.2e}")
    assert dw <= 1e-8
    if np.max(np.abs(th)) > 0:
        assert dt <= 1e-8
