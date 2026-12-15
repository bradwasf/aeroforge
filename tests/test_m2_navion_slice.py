"""M2 vertical slice on the Navion: the model, the fixed-wing template, the twelve steps through
the Python API, the HTTP API and the MCP tools, and the pre-registered pipeline checks N1–N4.

The published comparisons are plausibility checks. Compare the corrected run with a live
baseline under the original bands, alongside the N1–N4 pipeline checks. See
``docs/modules/avl-corrections.md``.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from _avl_oracle import avl_binary

ROOT = Path(__file__).resolve().parents[1]
NAVION = ROOT / "data" / "reference" / "navion"

needs_avl = pytest.mark.skipif(avl_binary() is None, reason="AVL 3.52 not built (.tools/bin/avl)")


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def build_model() -> Any:
    return _load("navion_build_model", NAVION / "build_model.py")


@pytest.fixture(scope="module")
def slice_mod() -> Any:
    return _load("navion_slice_example", ROOT / "examples" / "navion_slice.py")


@pytest.fixture(scope="module")
def navion(build_model: Any) -> dict[str, Any]:
    return json.loads((NAVION / "navion.aircraft.json").read_text())


# =============================================================================================
# model and template (no solver needed)
# =============================================================================================
def test_committed_model_is_the_builder_output(build_model: Any, navion: dict[str, Any]) -> None:
    from aeroforge.model import load_aircraft

    assert json.loads(json.dumps(build_model.build())) == navion
    m = load_aircraft(navion)
    assert m.meta.data_status == "public_reference"
    assert m.meta.vehicle_class == "fixed_wing"
    # Teper Table X-A mass case, exact unit conversion (85.4 slug, 1048/3000/3530 slug ft²)
    slug, ft = 14.593902937206364, 0.3048
    item = m.mass.items["airplane"]
    assert item.mass == pytest.approx(85.4 * slug, rel=1e-12)
    assert item.inertia is not None
    assert item.inertia.ixx == pytest.approx(1048 * slug * ft * ft, rel=1e-12)
    assert item.inertia.iyy == pytest.approx(3000 * slug * ft * ft, rel=1e-12)
    assert item.inertia.izz == pytest.approx(3530 * slug * ft * ft, rel=1e-12)
    # reference values S = 184 ft², b = 33.4 ft, c̄ = 5.7 ft (Teper Fig. X-1, Table X-A)
    ref = m.geometry.reference
    assert ref is not None
    assert ref.area == pytest.approx(184 * ft * ft, rel=1e-12)
    assert ref.span == pytest.approx(33.4 * ft, rel=1e-12)
    assert ref.chord == pytest.approx(5.7 * ft, rel=1e-12)
    # every labelled assumption travels with the model (meta.sources), with its basis
    notes = next(s.notes for s in m.meta.sources if "assumptions" in s.citation)
    for key, text in build_model.ASSUMPTIONS.items():
        assert f"{key}: {text}" in notes, key


def test_fixed_wing_template_for_the_navion(navion: dict[str, Any]) -> None:
    from aeroforge.analyses.nodes.templates import (
        AVL_LATTICE,
        CL_MAX,
        LATTICE_ALPHA_DEG,
        fixed_wing_template,
    )

    nodes = {n["name"]: n for n in fixed_wing_template(navion)}
    assert list(nodes) == [
        "geometry", "mass", "propulsion", "aero", "polar", "aero_lattice", "static_stability",
        "derivatives", "dynamics", "simulation", "envelope", "mission",
    ]
    assert nodes["aero"]["solver"] == "asb.aerobuildup"
    # issue #174: the static stability comes from the AVL lattice (wing downwash at the tail),
    # not from the AeroBuildup sweep (each surface in isolation)
    assert nodes["aero_lattice"]["solver"] == "avl"
    assert nodes["aero_lattice"]["settings"] == {
        "condition": "nominal", "alpha_deg": LATTICE_ALPHA_DEG, "options": AVL_LATTICE}
    assert nodes["static_stability"]["inputs"] == {"aero_sweep": "aero_lattice", "mass": "mass"}
    assert nodes["derivatives"]["solver"] == "avl"
    assert nodes["derivatives"]["settings"] == {"condition": "nominal", "options": AVL_LATTICE}
    assert nodes["envelope"]["settings"]["cl_max"] == CL_MAX
    segs = nodes["mission"]["settings"]["segments"]
    # sea-level condition: no climb or descent; 30 min reserve at cruise speed
    assert [s["kind"] for s in segs] == ["takeoff", "cruise", "loiter", "landing"]
    assert segs[2] == {"kind": "loiter", "name": "reserve", "duration": 1800.0, "altitude": 0.0,
                       "airspeed": navion["operating_conditions"]["nominal"]["true_airspeed"],
                       "reserve": True}


def test_fixed_wing_template_builds_a_valid_graph_for_both_fixtures(
    navion: dict[str, Any], tmp_path: Path
) -> None:
    """The template auto-selected for both the Navion and the e2e test fixture (no reference
    values, a ``cruise`` condition) builds a graph whose every node type is registered."""
    from aeroforge.service import AeroForgeService
    from aeroforge.testing import example_aircraft_dict

    svc = AeroForgeService(tmp_path / "home")
    assert svc.plugins.problems == []
    me = svc.local_session("alice")
    for name, model in (("navion", navion), ("fixture", example_aircraft_dict())):
        svc.create_project(name, model=model, template="auto", by=me)
        g = svc.get_graph_definition(name)
        assert g["definition"]["template"] == "fixed_wing"
        assert g["unavailable"] == {}, g["unavailable"]
        assert {"geometry", "mass", "propulsion", "aero", "derivatives", "dynamics",
                "simulation", "mission"} <= set(g["order"])


# =============================================================================================
# the twelve steps through the Python API (examples/navion_slice.py), N2–N4
# =============================================================================================
@pytest.fixture(scope="module")
def slice_run(slice_mod: Any, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    if avl_binary() is None:
        pytest.skip("AVL 3.52 not built (.tools/bin/avl)")
    return slice_mod.run_slice(tmp_path_factory.mktemp("slice"))


@needs_avl
def test_twelve_steps_through_the_python_api(slice_run: dict[str, Any]) -> None:
    st = slice_run["summary"]["steps"]
    assert [r["id"] for r in st["1_requirements"]] == ["REQ-HQ", "REQ-RANGE"]
    assert st["1_requirements"][0]["constraints"] == ["C-DR-ZETA", "C-SP-ZETA"]
    assert st["2_configuration"]["template"] == "fixed_wing"
    assert st["2_configuration"]["unavailable"] == {}
    assert st["3_geometry"]["frame"] == "structural" and st["3_geometry"]["units"] == "m"
    assert {"wing", "htail", "fin", "fuselage", "propeller"} <= set(st["3_geometry"]["components"])
    der = st["4_aerodynamics"]["derivatives"]
    assert st["4_aerodynamics"]["solvers"]["derivatives"]["id"] == "avl"
    assert st["4_aerodynamics"]["solvers"]["aero"]["id"] == "asb.aerobuildup"
    # Iterated algebraic residual target, four decades below the AVL study
    # floor. This tests the selected mesh, not discretisation or model error.
    assert abs(der["CL_trim"] - der["cl_required"]) <= 1e-8
    assert abs(der["Cm_trim"]) <= 1e-8
    assert st["5_mass_propulsion"]["mass"] == pytest.approx(1246.319310837, rel=1e-12)
    perf = st["6_performance"]
    assert perf["mission_range"] > 0 and perf["service_ceiling"] > 0
    assert [c["requirement_id"] for c in perf["requirement_checks"]] == ["REQ-RANGE"]
    assert {c["id"]: c["status"] for c in perf["constraints"]["constraints"]} == {
        "C-DR-ZETA": "met", "C-SP-ZETA": "met"}
    dy = st["7_stability"]["dynamics"]
    assert dy["trim_residual"] < 1e-10 and dy["trim_saturated"] == []
    assert {m["label"] for m in st["7_stability"]["modes"]} >= {
        "short_period", "phugoid", "dutch_roll", "roll_subsidence", "spiral"}
    sim = st["8_simulation"]
    assert sim["flagged_samples"] == 0 and sim["max_alpha_change"] > math.radians(0.5)
    assert sim["max_quaternion_norm_error"] < 1e-9


@needs_avl
def test_n3_incremental_recompute_after_the_tail_chord_edit(slice_run: dict[str, Any]) -> None:
    """N3: the htail chord edit re-runs only the nodes that read the wings and their
    dependants; ``mass.buildup`` and ``propulsion.table`` are served from the cache."""
    st = slice_run["summary"]["steps"]
    assert st["9_change"]["stored_value_m"] == 4.3 * 0.3048  # "4.3 ft", exact conversion
    dependants = ["aero", "aero_lattice", "derivatives", "dynamics", "envelope", "geometry",
                  "mission", "polar", "simulation", "static_stability"]
    assert st["9_change"]["stale"] == dependants
    assert st["10_recompute"] == {"executed": dependants, "cached": ["mass", "propulsion"]}
    cmp_ = st["11_compare"]
    assert [c["path"] for c in cmp_["changes"]] == ["/geometry/wings/htail/sections/0/chord"]
    assert sorted(cmp_["invalidated"]) == dependants
    deltas = {d["node"]: d for d in cmp_["result_deltas"]}
    for n in ("mass", "propulsion"):  # same cache key, every output unchanged
        assert deltas[n]["same_key"] is True
        assert all(o["delta"] == 0 for o in deltas[n]["outputs"])
    assert deltas["dynamics"]["same_key"] is False


@needs_avl
def test_trim_and_simulation_deltas_retain_raw_values(slice_run: dict[str, Any]) -> None:
    """Use the same residual limits as the trim contracts and half of 52 norm fraction bits."""
    steps = slice_run["summary"]["steps"]
    rows = {
        (n["node"], o["path"]): o
        for n in steps["11_compare"]["result_deltas"]
        for o in n["outputs"]
    }
    for node, key, floor in [
        ("derivatives", "Cm_trim", 1e-8),
        ("dynamics", "trim_residual", 1e-10),
        ("simulation", "max_quaternion_norm_error", 2.0**-26),
    ]:
        row = rows[node, "/" + key]
        assert row["unit"] == "1"
        assert row["a"] == slice_run["results"][node]["outputs"][key]
        assert row["delta"] == row["b"] - row["a"]
        assert abs(row["a"]) <= row["rel_delta_floor"] == floor
        assert row["rel_delta"] is None and row["rel_delta_reason"] == "within_resolution"


@needs_avl
@pytest.mark.slow
def test_n3_edited_outputs_match_empty_cache(slice_run: dict[str, Any], tmp_path: Path) -> None:
    """Compare every output with an independent project containing only revision B."""
    from aeroforge.service import AeroForgeService

    prov = slice_run["provenance"]
    warm = AeroForgeService(home=slice_run["home"])
    pid, rev = prov["project"], prov["revision_b"]
    model = warm.get_model(pid, rev)["model"]
    cold = AeroForgeService(home=tmp_path / "cold")
    me = cold.local_session()
    new = cold.create_project("edited", model=model, template="auto", by=me)
    cold.set_graph_definition(new["id"], warm.get_graph_definition(pid)["definition"], by=me)
    run = cold.run_analyses(new["id"], new["head"], by=me, wait=True, timeout=1800)
    assert run["result"]["ok"] and not run["result"]["cached"]
    expected = {r["node"]: r for r in warm.get_results(pid, rev)["results"]}
    actual = {r["node"]: r for r in cold.get_results(new["id"], new["head"])["results"]}
    assert set(run["result"]["executed"]) == actual.keys() == expected.keys()
    # Same machine, seed, model and graph. As in N4 only provenance and
    # timings may differ. Compare complete outputs, including arrays, exactly.
    for node, record in actual.items():
        assert record["state"] == expected[node]["state"] == "fresh"
        assert record["outputs"] is not None
        assert record["outputs"] == expected[node]["outputs"], node
    print(f"N3: {len(actual)} edited outputs match a cold run exactly")


@needs_avl
def test_navion_corrected_neutral_points(slice_run: dict[str, Any]) -> None:
    """A3 and A3-S on the corrected run, retaining the campaign's 2% MAC band."""
    from aeroforge.model import load_aircraft, mac_leading_edge, mean_aerodynamic_chord

    wing = load_aircraft(slice_run["model"]).geometry.wings["wing"]
    le, mac = mac_leading_edge(wing)[0], mean_aerodynamic_chord(wing)
    for node in ("static_stability", "derivatives"):
        x = (slice_run["results"][node]["outputs"]["neutral_point_x"] - le) / mac
        print(f"{node} x_np = {x:.6f} MAC")
        # Suit TN D-6643 Table VII(a) and Teper CR-96008 Table X-B, as in
        # verify_analyses_campaign_navion._near_published (different loading).
        assert min(abs(x - 0.428), abs(x - 0.449)) <= 0.02


@needs_avl
def test_n4_report_and_rerun_reproducible(slice_mod: Any, slice_run: dict[str, Any],
                                          tmp_path: Path) -> None:
    """N4: regenerating the report gives the same content hash; a second clean run of the
    example gives the same numbers (summary) as the first."""
    st = slice_run["summary"]["steps"]
    assert st["12_report"]["content_hash_reproducible"] is True
    assert {"report.html", "report.md", "evidence.json"} <= set(st["12_report"]["files"])
    again = slice_mod.run_slice(tmp_path)
    assert json.dumps(again["summary"], sort_keys=True) == json.dumps(
        slice_run["summary"], sort_keys=True)


@needs_avl
def test_report_carries_provenance(slice_run: dict[str, Any]) -> None:
    path = Path(slice_run["provenance"]["report_path"])
    ev = json.loads((path / "evidence.json").read_text())
    nodes = {r["node"]: r for r in ev["results"]} if isinstance(ev.get("results"), list) else None
    text = (path / "report.md").read_text()
    # solver identity (AVL with its executable digest) and model provenance in the report
    assert "avl" in text and "asb.aerobuildup" in text
    assert "public_reference" in json.dumps(ev)
    if nodes is not None:
        assert nodes["derivatives"]["solver"]["id"] == "avl"


# =============================================================================================
# N2: trim holds; N1: independent small-perturbation model
# =============================================================================================
@needs_avl
def test_n2_trim_holds_without_input(slice_run: dict[str, Any]) -> None:
    """N2: 20 s from the trim with no input: |Δh| ≤ 0.05 m, |ΔV| ≤ 1e-3 m/s."""
    from aeroforge.analyses.nodes import flight_dynamics as fd
    from aeroforge.dynamics import simulate

    model = _dynamics_model(slice_run)
    d = slice_run["summary"]["steps"]["4_aerodynamics"]["derivatives"]
    tel = simulate(model, {"initial": {"type": "trim", "spec": {"airspeed": d["airspeed"],
                                                                "altitude": d["altitude"]}},
                           "inputs": {}, "dt": 0.01, "duration": 20.0})
    h, v = np.asarray(tel["altitude"]), np.asarray(tel["airspeed"])
    print(f"N2: max |dh| = {np.max(np.abs(h - h[0])):.3e} m, max |dV| = {np.max(np.abs(v - v[0])):.3e} m/s")
    assert np.max(np.abs(h - h[0])) <= 0.05
    assert np.max(np.abs(v - v[0])) <= 1e-3
    assert fd.CONTROL_ROLES == ("elevator", "aileron", "rudder")


def _dynamics_model(slice_run: dict[str, Any]) -> dict[str, Any]:
    """The ``stability.dynamic`` node's model, rebuilt from the slice's results (revision A)
    through the node's own assembly function (``dynamics_model``) with a stand-in context."""
    from aeroforge.analyses.nodes.flight_dynamics import DynamicsSettings, dynamics_model

    res, model = slice_run["results"], slice_run["model"]

    class _NS:
        def __init__(self, d: dict[str, Any]) -> None:
            for k, v in d.items():
                setattr(self, k, _ns(v))

    def _ns(v: Any) -> Any:
        if isinstance(v, dict):
            return _NS(v)
        if isinstance(v, list):
            return [_ns(x) for x in v]
        return v

    class _Ctx:
        name = "dynamics"

        def input(self, role: str) -> Any:
            node = {"derivatives": "derivatives", "polar": "polar", "propulsion": "propulsion",
                    "mass": "mass"}[role]
            return _ns(res[node]["outputs"])

        def match(self, pattern: str) -> dict[str, Any]:
            assert pattern == "/geometry/wings/*/control_surfaces/*"
            return {f"/geometry/wings/{w}/control_surfaces/{c}": cs
                    for w, wing in model["geometry"]["wings"].items()
                    for c, cs in wing.get("control_surfaces", {}).items()}

        def warn(self, _msg: str) -> None:
            pass

    doc, _ = dynamics_model(_Ctx(), DynamicsSettings())  # type: ignore[arg-type]
    return doc


def _interp(axes: list[list[float]], values: list[float], x: list[Any]) -> Any:
    """Multilinear interpolation on a rectilinear grid, row-major, last axis fastest; points
    are not outside the grid here. Works on complex arguments (complex-step derivatives)."""
    shape = [len(a) for a in axes]
    arr = np.asarray(values, dtype=float).reshape(shape)
    idx, wts = [], []
    for a, xi in zip(axes, x, strict=True):
        a = np.asarray(a, dtype=float)
        if len(a) == 1:
            idx.append((0, 0))
            wts.append(0.0)
            continue
        i = int(np.clip(np.searchsorted(a, np.real(xi), side="right") - 1, 0, len(a) - 2))
        idx.append((i, i + 1))
        wts.append((xi - a[i]) / (a[i + 1] - a[i]))
    out: Any = 0.0
    for corner in range(2 ** len(axes)):
        w: Any = 1.0
        ii = []
        for k in range(len(axes)):
            bit = (corner >> k) & 1
            ii.append(idx[k][bit])
            w = w * (wts[k] if bit else 1.0 - wts[k])
        out = out + w * arr[tuple(ii)]
    return out


def _numpy_rates(model: dict[str, Any], x: np.ndarray, ctrl: dict[str, float],
                 rho: float) -> np.ndarray:
    """Independent 12-state rigid-body model (Euler angles, flat Earth, body axes FRD) with the
    classical derivative model and the propulsion table, written from the equations in
    docs/modules/dynamics.md §3–§5 and Stevens, Lewis & Johnson ch. 1–2. Returns dx/dt for
    x = [pN, pE, pD, u, v, w, φ, θ, ψ, p, q, r] (complex-step safe)."""
    g0 = 9.80665
    _, _, pd, u, v, w, phi, th, _psi, p, q, r = x
    ref, mass = model["reference"], model["mass"]
    s, b, c = ref["S"], ref["b"], ref["cbar"]
    m = mass["mass"]
    ine = mass["inertia"]
    ix, iy, iz, ixz = ine["ixx"], ine["iyy"], ine["izz"], ine.get("ixz", 0.0)
    d = next(e for e in model["elements"] if e["type"] == "derivatives")["derivatives"]
    vt = np.sqrt(u * u + v * v + w * w)
    al = np.arctan(w / u)
    be = np.arcsin(v / vt)
    qb = 0.5 * rho * vt * vt
    ph, qh, rh = p * b / (2 * vt), q * c / (2 * vt), r * b / (2 * vt)
    ctl = d["controls"]

    def dc(coef: str) -> Any:  # Σ C_δ δ over the model's controls
        return sum(ctl[k].get(coef, 0.0) * ctrl.get(k, 0.0) for k in ctl)

    cls = d["CL0"] + d["CL_alpha"] * al + dc("CL")
    cl = cls + d.get("CL_q", 0.0) * qh
    cdg = d["CD0"] + d["CD_alpha"] * al + d["CD_k"] * cls * cls + dc("CD")
    cy = d["CY_beta"] * be + d["CY_p"] * ph + d["CY_r"] * rh + dc("CY")
    cll = d["Cl_beta"] * be + d["Cl_p"] * ph + d["Cl_r"] * rh + dc("Cl")
    cm = d["Cm0"] + d["Cm_alpha"] * al + d["Cm_q"] * qh + dc("Cm")
    cn = d["Cn_beta"] * be + d["Cn_p"] * ph + d["Cn_r"] * rh + dc("Cn")
    fx = qb * s * (-cdg * np.cos(al) + cl * np.sin(al))
    fy = qb * s * cy
    fz = qb * s * (-cdg * np.sin(al) - cl * np.cos(al))
    mom = np.array([qb * s * b * cll, qb * s * c * cm, qb * s * b * cn], dtype=complex)
    # moment reference → CG (here the same point; kept general)
    cg = np.asarray(mass["cg_struct"], dtype=float)
    mrp = np.asarray(ref["moment_ref_struct"], dtype=float)
    r_m = np.array([-(mrp[0] - cg[0]), mrp[1] - cg[1], -(mrp[2] - cg[2])])
    f_a = np.array([fx, fy, fz], dtype=complex)
    mom = mom + np.cross(r_m, f_a)
    force = f_a.copy()
    tab = next(e for e in model["elements"] if e["type"] == "propulsion_table")["table"]
    for eng in tab["engines"]:
        ax = eng["axes"]
        pt = [ctrl["throttle"], vt, -pd]
        axes = [ax["throttle"], ax["airspeed"], ax["altitude"]]
        thrust = _interp(axes, eng["thrust"], pt)
        torque = _interp(axes, eng["torque"], pt) if "torque" in eng else 0.0
        a_s = np.asarray(eng["thrust_axis_struct"], dtype=float)
        ub = np.array([-a_s[0], a_s[1], -a_s[2]])
        pos = np.asarray(eng["position_struct"], dtype=float)
        rr = np.array([-(pos[0] - cg[0]), pos[1] - cg[1], -(pos[2] - cg[2])])
        ft = thrust * ub
        force = force + ft
        mom = mom + np.cross(rr, ft) + torque * ub
    sphi, cphi, sth, cth = np.sin(phi), np.cos(phi), np.sin(th), np.cos(th)
    du = force[0] / m + r * v - q * w - g0 * sth
    dv = force[1] / m + p * w - r * u + g0 * sphi * cth
    dw = force[2] / m + q * u - p * v + g0 * cphi * cth
    jm = np.array([[ix, 0.0, -ixz], [0.0, iy, 0.0], [-ixz, 0.0, iz]])
    om = np.array([p, q, r])
    domega = np.linalg.solve(jm, mom - np.cross(om, jm @ om))
    dphi = p + (q * sphi + r * cphi) * np.tan(th)
    dth = q * cphi - r * sphi
    return np.array([0, 0, 0, du, dv, dw, dphi, dth, 0, *domega], dtype=complex)


@needs_avl
def test_n1_modes_equal_an_independent_numpy_model(slice_run: dict[str, Any]) -> None:
    """N1: the node's longitudinal and lateral eigenvalues equal those of an independent NumPy
    small-perturbation model built from the node's own derivatives, polar and thrust table,
    linearised by complex-step differentiation at the node's trim. Tolerance 1e-4 relative per
    eigenvalue (pre-registered)."""
    from aeroforge.analyses._atmosphere import isa

    model = _dynamics_model(slice_run)
    dy = slice_run["summary"]["steps"]["7_stability"]["dynamics"]
    vt, al, be = dy["airspeed"], dy["trim_alpha"], dy["trim_beta"]
    x0 = np.zeros(12)
    x0[3:6] = [vt * math.cos(al) * math.cos(be), vt * math.sin(be),
               vt * math.sin(al) * math.cos(be)]
    x0[6], x0[7] = dy["trim_phi"], dy["trim_theta"]
    x0[2] = -dy["altitude"]
    ctrl = {"elevator": dy["trim_elevator"], "aileron": dy["trim_aileron"] or 0.0,
            "rudder": dy["trim_rudder"] or 0.0, "throttle": dy["trim_throttle"]}
    rho = isa(dy["altitude"]).density
    f0 = _numpy_rates(model, x0.astype(complex), ctrl, rho).real
    # the node's trim is an equilibrium of the independent model as well
    assert np.max(np.abs(f0[3:6])) < 1e-6 and np.max(np.abs(f0[9:12])) < 1e-6
    h = 1e-20
    a_full = np.zeros((12, 12))
    for j in range(12):
        xc = x0.astype(complex)
        xc[j] += 1j * h
        a_full[:, j] = _numpy_rates(model, xc, ctrl, rho).imag / h
    lon, lat = [3, 5, 10, 7], [4, 9, 11, 6]  # [u, w, q, θ], [v, p, r, φ]
    for idx, key in ((lon, "longitudinal"), (lat, "lateral")):
        ev = np.linalg.eigvals(a_full[np.ix_(idx, idx)])
        ev = sorted(ev, key=lambda z: (z.real, z.imag))
        node = [complex(r, i) for r, i in zip(dy[f"{key}_eigenvalues_re"],
                                              dy[f"{key}_eigenvalues_im"], strict=True)]
        assert len(ev) == len(node) == 4
        worst = max(abs(a - b) / abs(b) for a, b in zip(ev, node, strict=True))
        print(f"N1 {key}: max relative eigenvalue difference {worst:.3e}")
        for a, b in zip(ev, node, strict=True):
            assert abs(a - b) <= 1e-4 * abs(b), (key, a, b)


# =============================================================================================
# HTTP API and MCP tools
# =============================================================================================
def _wait_http(client: Any, run_id: str, timeout: float = 600.0) -> dict[str, Any]:
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        r = client.get(f"/api/runs/{run_id}").json()
        if r["state"] not in ("queued", "running"):
            return r
        time.sleep(0.1)
    raise AssertionError(f"run {run_id} did not finish")


@needs_avl
def test_slice_through_the_http_api(navion: dict[str, Any], tmp_path: Path) -> None:
    from api_client import api_client

    from aeroforge.server.app import create_app
    from aeroforge.service import AeroForgeService

    svc = AeroForgeService(tmp_path / "home")
    client = api_client(create_app(svc, session=svc.local_session("alice")))
    r = client.post("/api/projects", json={"name": "Navion HTTP", "model": navion,
                                           "template": "auto"})
    assert r.status_code == 201, r.text
    pid, rev_a = r.json()["id"], r.json()["head"]
    req = client.get(f"/api/projects/{pid}/requirements").json()
    assert {q["id"] for q in req["requirements"]} == {"REQ-HQ", "REQ-RANGE"}
    mesh = client.get(f"/api/projects/{pid}/mesh", params={"revision": rev_a})
    assert mesh.status_code == 200, mesh.text
    assert mesh.json()["frame"]["name"] == "structural" and mesh.json()["units"] == "m"
    run = client.post(f"/api/projects/{pid}/runs", json={})
    assert run.status_code == 202, run.text
    done = _wait_http(client, run.json()["id"])
    assert done["state"] == "completed" and done["result"]["ok"], done
    res = client.get(f"/api/projects/{pid}/results").json()
    states = {r["node"]: r["state"] for r in res["results"]}
    assert set(states.values()) == {"fresh"}, states
    q = {x["path"]: x for r in res["results"] if r["node"] == "dynamics" for x in r["quantities"]}
    assert q["/short_period_zeta"]["unit"] == "1"
    assert q["/short_period_zeta"]["provenance"] == "solver_output"
    ch = client.post(f"/api/projects/{pid}/changes", json={
        "edits": [{"op": "replace", "path": "/geometry/wings/htail/sections/0/chord",
                   "value": "4.3 ft"}], "message": "htail chord"})
    assert ch.status_code == 201, ch.text
    rev_b = ch.json()["revision"]["id"]
    done = _wait_http(client, client.post(f"/api/projects/{pid}/runs",
                                          json={"revision": rev_b}).json()["id"])
    assert sorted(done["result"]["cached"]) == ["mass", "propulsion"]
    cmp_ = client.get(f"/api/projects/{pid}/compare", params={"a": rev_a, "b": rev_b}).json()
    assert "dynamics" in cmp_["invalidated"]
    rows = {(n["node"], o["path"]): o for n in cmp_["result_deltas"] for o in n["outputs"]}
    assert rows["dynamics", "/trim_residual"]["rel_delta_reason"] == "within_resolution"
    # This HTTP run uses the unmodified template and a single linear step.
    assert rows["derivatives", "/Cm_trim"].get("rel_delta_floor") is None
    rep = client.post(f"/api/projects/{pid}/reports", json={"revision": rev_b,
                                                            "compare_to": rev_a})
    assert rep.status_code == 202, rep.text
    job = _wait_http(client, rep.json()["id"])
    assert job["state"] == "completed", job
    assert len(job["result"]["content_sha256"]) == 64


@needs_avl
def test_slice_through_the_mcp_tools(navion: dict[str, Any], tmp_path: Path) -> None:
    from aeroforge.service import AeroForgeService
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    svc = AeroForgeService(tmp_path / "home")
    gw = AgentGateway(svc, svc.agent("slice-agent"),
                      AgentPermissions(tier="agent", run_allowlist=["*"]))
    names = {t["name"] for t in gw.call("list_templates", {})}
    assert "fixed_wing" in names
    p = gw.call("create_project", {"name": "Navion MCP", "model": navion, "template": "auto"})
    pid, rev_a = p["id"], p["head"]
    run = gw.call("run_analyses", {"project": pid, "wait_s": 600})
    assert run["state"] == "completed" and run["result"]["ok"], run
    res = gw.call("get_results", {"project": pid, "nodes": ["derivatives", "dynamics"]})
    assert {r["node"] for r in res["results"]} == {"derivatives", "dynamics"}
    cons = gw.call("check_constraints", {"project": pid})
    assert {c["id"] for c in cons["constraints"]} == {"C-DR-ZETA", "C-SP-ZETA"}
    edit = [{"op": "replace", "path": "/geometry/wings/htail/sections/0/chord",
             "value": "4.3 ft"}]
    imp = gw.call("impact_preview", {"project": pid, "edits": edit})
    assert "mass" not in imp["invalidated"] and "dynamics" in imp["invalidated"]
    draft = gw.call("propose_change", {"project": pid, "edits": edit, "message": "tail"})
    rev_b = draft["revision"]["id"]
    assert draft["revision"]["status"] == "draft"
    assert gw.call("get_project", {"project": pid})["head"] == rev_a  # agents never move it
    run_b = gw.call("run_analyses", {"project": pid, "revision": rev_b, "wait_s": 600})
    assert sorted(run_b["result"]["cached"]) == ["mass", "propulsion"]
    cmp_ = gw.call("compare_revisions", {"project": pid, "a": rev_a, "b": rev_b})
    assert cmp_["changes"][0]["new"] == pytest.approx(4.3 * 0.3048, rel=1e-15)
    rep = gw.call("generate_report", {"project": pid, "revision": rev_b, "compare_to": rev_a})
    assert len(rep["content_sha256"]) == 64


@needs_avl
@pytest.mark.slow
@pytest.mark.oracle
def test_navion_corrections_vs_same_run_baseline(
    slice_mod: Any, slice_run: dict[str, Any], tmp_path: Path,
) -> None:
    """Preserve every baseline agreement and gain new ones under the same Teper/Suit bands."""
    base = slice_mod.run_slice(tmp_path, baseline=True)
    raw = base["summary"]["validation"]["rows"]
    adjusted = slice_run["summary"]["validation"]["rows"]
    gains = []
    for old, new in zip(raw, adjusted, strict=True):
        for key in ("quantity", "kind", "teper", "suit", "rule", "band"):
            assert new.get(key) == old.get(key), (key, old, new)
        if old["status"] != "disagree":
            assert new["status"] == old["status"], new["quantity"]
        elif new["status"] == "agree":
            gains.append(new["quantity"])
    print("Additional agreements:", gains)
    # Compare both lattice configurations under the same published reference bands.
    assert {"Cm_α", "CL_δe", "Cm_δe", "Cl_δa", "Cn_r", "short-period ζ"} <= set(gains)
    previous = slice_mod.run_slice(tmp_path / "previous", lattice_only=True)
    old_rows = previous["summary"]["validation"]["rows"]
    for old, new in zip(old_rows, adjusted, strict=True):
        for key in ("quantity", "kind", "teper", "suit", "rule", "band"):
            assert new.get(key) == old.get(key)
        if old["status"] == "agree" or new["quantity"] in {"CY_β", "spiral 1/T (−root)"}:
            assert new["status"] == "agree", new
    for run in (base, previous, slice_run):
        v = run["summary"]["validation"]
        passes = [r for r in v["rows"] if r["status"] == "agree"]
        # Teper-only diagnostic removes Suit's extra allowance, retaining
        # the same signs, modes and trim test and the registered primary score.
        dependent = [r["quantity"] for r in passes if r["kind"] == "derivative"
                     and abs(r["slice"] / r["teper"] - 1) > 0.25]
        assert v["suit_dependent"] == dependent
        assert v["teper_only_agreements"] == len(passes) - len(dependent)
        assert "At ±25%" in slice_mod.validation_markdown(v)


@needs_avl
@pytest.mark.slow
@pytest.mark.oracle
def test_yaw_derivatives_from_surface_forces(
    slice_mod: Any, navion: dict[str, Any], tmp_path: Path,
) -> None:
    """Independently difference AVL FN surface moments at the slice trim.

    FN gives body moments in the global normalization. The AVL R constraint
    uses stability-axis pb/2V. Positive command is right trailing edge down.
    See [AVL-3.52], FN header and validation/reports/navion-lateral.md.
    """
    import re
    import subprocess

    from aeroforge.model import load_aircraft
    from aeroforge.solvers.aero.avl import aircraft_to_avl

    # The previous configuration uses AVL for both yaw derivatives.
    # Compare pure AVL surface forces with that configuration only.
    summary = slice_mod.run_slice(tmp_path / "previous", previous=True)["summary"]
    steps = summary["steps"]
    d = steps["4_aerodynamics"]["derivatives"]
    alpha = d["alpha_trim"]
    options = dict(steps["2_configuration"]["avl_corrections"], nchord=16, nspan=32)
    assert options["trailing_leg_forces"]
    geom = aircraft_to_avl(load_aircraft(navion), [d["cg_x"], d["cg_y"], d["cg_z"]],
                           options, mach=d["mach"])
    geom.write(tmp_path)
    deck = (tmp_path / "model.avl").read_text()
    controls = list(dict.fromkeys(re.findall(r"(?m)^CONTROL\n(\S+)", deck)))
    a, e = controls.index("aileron") + 1, controls.index("elevator") + 1
    commands = ["LOAD model.avl", "OPER", "MRF", "O", "T", "",
                f"A A {math.degrees(alpha)}", f"D{e} D{e} {math.degrees(d['elevator_trim'])}"]
    h = 0.001
    for i, (rate, delta) in enumerate(((h, 0), (-h, 0), (0, h), (0, -h))):
        commands.extend([f"R R {rate}", f"D{a} D{a} {math.degrees(delta)}", "X", f"FN fn{i}"])
    subprocess.run([str(avl_binary())], cwd=tmp_path, check=True, text=True, timeout=120,
                   input="\n".join([*commands, "", "QUIT", ""]), capture_output=True)

    def moments(i: int) -> dict[str, float]:
        sums: dict[str, float] = {}
        lines = (tmp_path / f"fn{i}").read_text().splitlines()
        for j, line in enumerate(lines):
            if "Sref,Cref,Bref," in line:
                name = lines[j - 1].split()[0]
                cn, cl = map(float, line.split()[6:8])
                sums[name] = sums.get(name, 0.0) + cn * math.cos(alpha) - cl * math.sin(alpha)
        assert set(sums) == {"wing", "htail", "fin"}
        return sums

    by_name = {r["quantity"]: r["slice"] for r in summary["validation"]["rows"]}
    for i, key in [(0, "Cn_p"), (2, "Cn_δa")]:
        plus, minus = moments(i), moments(i + 1)
        parts = {k: (plus[k] - minus[k]) / (2 * h) for k in plus}
        print(key, parts, "sum", sum(parts.values()))
        # O(h²) central difference allowance for order-one trigonometric terms.
        assert sum(parts.values()) == pytest.approx(by_name[key], abs=h**2)


@needs_avl
@pytest.mark.slow
@pytest.mark.oracle
def test_matched_loading_against_unassisted_yaw(
    slice_mod: Any, slice_run: dict[str, Any], tmp_path: Path,
) -> None:
    """Pair with and without measured yaw, preserving each original band."""
    raw = slice_mod.run_slice(tmp_path, unassisted=True)["summary"]["validation"]
    measured = slice_run["summary"]["validation"]
    assert raw["roll_yaw"] and raw["aileron_yaw"] is None
    assert raw["corrections"] == measured["corrections"]
    assert "Shivers" in measured["aileron_yaw"]["source"]
    assert "Data-assisted" in slice_mod.validation_markdown(measured)
    for a, b in zip(raw["rows"], measured["rows"], strict=True):
        for key in ("quantity", "kind", "teper", "suit", "band", "teper_band", "rule"):
            assert a.get(key) == b.get(key)
        if a["kind"] == "derivative" and a["quantity"] != "Cn_δa":
            # The round trip rotates both moments. Allow binary64 roundoff.
            assert a["slice"] == pytest.approx(b["slice"], abs=1e-13, rel=0)
        if a["quantity"] == "Cn_p":
            assert a["status"] == "agree"
        if b["quantity"] == "Cn_δa" or a["status"] == "agree":
            assert b["status"] == "agree"
