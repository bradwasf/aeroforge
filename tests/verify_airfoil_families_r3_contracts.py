"""Round-3 re-check of VD-13, VD-14 and VD-15, the R3_6 retarget, and a TN 1546 regression check
(report, Part D).

Expectations and tolerances were committed before these tests were run (Part D.A, commit
9e4f8f6). Two groups were added afterwards and are labelled as additions in D.B:
* the [NACA-TN1546] Table II checks (the table was found while looking for 16-series data for
  D.A.6);
* the json-writer allowlist (M5).

Defects are strict xfails that name the defect ID.
"""

from __future__ import annotations

import copy
import math
import re
import warnings
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
import verify_airfoil_families_contracts as vc

from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import naca_modified as nm
from aeroforge.airfoil.families import parsec
from aeroforge.airfoil.types import MAX_STATIONS

ROOT = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------------------------------
# R13 only ValueError (VD-13)
# ------------------------------------------------------------------------------------------
# Leaks measured at 6300372. Each is a public callable in aeroforge.airfoil that takes a number.
# The causes:
# * require_finite skips None;
# * finite_cache exempts strings from require_finite;
# * scalar parameters accept iterables in require_finite;
# * the mean-line helpers convert x before checking it.
VD16_LEAKS = {
    "naca16_section t=None": lambda: nm.naca16_section(None, 0.2),
    "naca16_section c_li=[0.2]": lambda: nm.naca16_section(0.12, [0.2]),
    "naca16_section t='0.12'": lambda: nm.naca16_section("0.12", 0.2),
    "naca4_modified_section x_max=None": lambda: nm.naca4_modified_section(0.12, 6, None),
    "naca6_section t=None": lambda: n6.naca6_section("64", None, [(1.0, 0.2)]),
    "naca6_section c_li=2-D array": lambda: n6.naca6_section("64", 0.12, [(1.0, np.ones((2, 2)))]),
    "naca6a_section c_li='0.12'": lambda: n6.naca6a_section("64A", 0.12, "0.12"),
    "four_digit_modified t='0.12'": lambda: nm.four_digit_modified("0.12", 4.0, 0.5),
    "sixteen_te_blend_length c_li='nan'": lambda: nm.sixteen_te_blend_length(0.12, "nan"),
    "thickness_form rtol='nan'": lambda: n6.thickness_form("64", 0.1, rtol="nan"),
    "mean_line_a x=10**400": lambda: n6.mean_line_a(10**400, 1.0, 0.2),
    "mean_line_a a='0.5'": lambda: n6.mean_line_a(0.5, "0.5", 0.2),
    "ParsecSurface z_crest=None": lambda: parsec.ParsecSurface(0.3, None, -0.4, 0.0, -0.1, 0.01)(
        np.array([0.5])
    ),
}


# strict xfail (VD-16) removed in round 3: one shared check (types.finite_array) behind
# require_finite, require_scalar and finite_cache
@pytest.mark.parametrize("case", sorted(VD16_LEAKS))
def test_R13_1_only_value_error_escapes(case: str) -> None:
    try:
        VD16_LEAKS[case]()
    except ValueError:
        return
    except Exception as exc:
        pytest.fail(f"{type(exc).__name__}: {exc}")


BAD = {"str nan": "nan", "str 0.12": "0.12", "str inf": "inf", "sNaN": Decimal("sNaN"),
       "int 1e400": 10**400, "None": None, "list": [0.1], "2d": np.ones((2, 2)), "complex": 1j,
       "object": object(), "True": True}  # fmt: skip
ROUTES = {
    "four_digit_modified.t": lambda v: nm.four_digit_modified(v, 4.0, 0.5),
    "four_digit_modified.I": lambda v: nm.four_digit_modified(0.12, v, 0.5),
    "four_digit_modified.m": lambda v: nm.four_digit_modified(0.12, 4.0, v),
    "sixteen_te_blend_length.t": lambda v: nm.sixteen_te_blend_length(v, 0.2),
    "sixteen_te_blend_length.cl": lambda v: nm.sixteen_te_blend_length(0.12, v),
    "thickness_form.t": lambda v: n6.thickness_form("64", v),
    "thickness_form.rtol": lambda v: n6.thickness_form("64", 0.1, rtol=v),
    "naca16_section.t": lambda v: nm.naca16_section(v, 0.2),
    "naca16_section.cl": lambda v: nm.naca16_section(0.12, v),
    "naca4_modified_section.t": lambda v: nm.naca4_modified_section(v),
    "naca4_modified_section.I": lambda v: nm.naca4_modified_section(0.12, v),
    "naca4_modified_section.m": lambda v: nm.naca4_modified_section(0.12, 6, v),
    "naca6_section.t": lambda v: n6.naca6_section("64", v, [(1.0, 0.2)]),
    "naca6_section.a": lambda v: n6.naca6_section("64", 0.12, [(v, 0.2)]),
    "naca6_section.cl": lambda v: n6.naca6_section("64", 0.12, [(1.0, v)]),
    "naca6a_section.t": lambda v: n6.naca6a_section("64A", v, 0.2),
    "naca6a_section.cl": lambda v: n6.naca6a_section("64A", 0.12, v),
    "mean_line_a.x": lambda v: n6.mean_line_a(v, 1.0, 0.2),
    "mean_line_a.a": lambda v: n6.mean_line_a(0.5, v, 0.2),
    "mean_line_a.cl": lambda v: n6.mean_line_a(0.5, 1.0, v),
    "mean_line_6a_modified.x": lambda v: n6.mean_line_6a_modified(v, 0.2),
    "mean_line_6a_modified.cl": lambda v: n6.mean_line_6a_modified(0.5, v),
}
# (route, value) pairs that raise something other than ValueError: 65 at 6300372 (VD-16);
# 0 after the round-3 fix
LEAK_COUNT = 0


def test_R13_1_leak_matrix_measured() -> None:
    leaks, nonfinite = [], []
    for rn, f in ROUTES.items():
        for bn, v in BAD.items():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                try:
                    out = f(v)
                except ValueError:
                    continue
                except Exception as exc:
                    leaks.append((rn, bn, type(exc).__name__))
                    continue
            arrays = [getattr(out, k) for k in ("upper", "lower") if hasattr(out, k)]
            if isinstance(
                out, tuple
            ):  # mean lines: ordinates only (end slopes are +-inf by design)
                arrays.append(out[0])
            if any(not np.all(np.isfinite(np.asarray(a, dtype=float))) for a in arrays):
                nonfinite.append((rn, bn))
    assert len(leaks) == LEAK_COUNT, leaks
    # every leak is a loud exception: nothing returns non-finite coordinates silently
    assert nonfinite == []


def test_R13_3_station_count_limits() -> None:
    for bad in (1, MAX_STATIONS + 1, True, 2.0):
        with pytest.raises(ValueError):
            nm.naca16_section(0.12, 0.2, stations=bad)
    assert nm.naca4_modified_section(0.12, stations=2).upper.shape == (3, 2)
    assert nm.naca4_modified_section(0.12, stations=np.int64(40)).upper.shape == (41, 2)
    # MAX_STATIONS itself is accepted by the station resolver (the memory guard is the bound)
    from aeroforge.airfoil.types import resolve_stations

    assert resolve_stations(MAX_STATIONS).size == MAX_STATIONS + 1


# ------------------------------------------------------------------------------------------
# R14 PARSEC bounds (VD-14)
# ------------------------------------------------------------------------------------------
_E = np.arange(1, 7) - 0.5
_B = np.array([1.0, 1.0, 0.0, 10.0, 1000.0, 1.0])  # schema box; s'(x_crest) = 0 fixed; a1 <= 1


def _row(x: float, k: int) -> np.ndarray:
    c, e = np.ones(6), _E.copy()
    for _ in range(k):
        c, e = c * e, e - 1.0
    return c * x**e


def _ginv(xc: float) -> np.ndarray:
    m = np.vstack([_row(xc, 0), _row(1.0, 0), _row(xc, 1), _row(1.0, 1), _row(xc, 2), np.eye(6)[0]])
    return np.linalg.inv(m)


def _weighted(x: np.ndarray, xc: float) -> np.ndarray:
    return np.abs(np.power.outer(x, _E) @ _ginv(xc)) @ _B


SUP_OWN = 42462.725057  # own derivation; mpmath 40 digits at x* = 0.26365668315 (D.B)


def test_R14_1_documented_bound_is_the_supremum() -> None:
    xg = np.linspace(0, 1, 2001)
    per_xc = [float(_weighted(xg, xc).max()) for xc in np.linspace(0.05, 0.95, 361)]
    assert int(np.argmax(per_xc)) == 360  # attained at x_crest = 0.95
    from scipy.optimize import minimize_scalar

    r = minimize_scalar(lambda x: -_weighted(np.array([x]), 0.95)[0], bounds=(0.26, 0.27),
                        method="bounded", options={"xatol": 1e-13})  # fmt: skip
    assert -r.fun == pytest.approx(SUP_OWN, rel=1e-9)
    assert -r.fun <= 42462.72 * (1 + 1e-6)


def _unit_sensitivity(xc: float) -> np.ndarray:
    """max over x in [0, 1] of |ds/dp_i| for a unit change of each parameter, code's own basis."""
    x = np.unique(np.concatenate([np.linspace(0, 1, 4001), np.logspace(-10, 0, 2000)]))
    m = np.vstack([parsec.basis(xc)[0], parsec.basis(1.0)[0], parsec.basis(xc, 1)[0],
                   parsec.basis(1.0, 1)[0], parsec.basis(xc, 2)[0], np.eye(6)[0]])  # fmt: skip
    return np.abs(parsec.basis(x) @ np.linalg.inv(m)).max(axis=0)


def test_R14_2_sensitivity_at_the_crest_bounds() -> None:
    assert _unit_sensitivity(0.95).max() == pytest.approx(1.6e4, rel=0.05)  # doc "1.6e4 c"
    # measured at x_crest = 0.01: 4.895e5 c (z_crest)
    assert _unit_sensitivity(0.01).max() == pytest.approx(4.8953e5, rel=1e-3)
    # the code agrees: a unit change of z_crest at x_crest = 0.01
    a = parsec.ParsecSurface(0.01, 0.0, -0.4, 0.0, -0.1, 0.01)
    b = parsec.ParsecSurface(0.01, 1.0, -0.4, 0.0, -0.1, 0.01)
    x = np.linspace(0, 1, 4001)
    assert float(np.max(np.abs(b(x) - a(x)))) == pytest.approx(4.8953e5, rel=1e-3)


# The documented figure was 1.2e7 c (VD-17, strict xfail); round 3 corrected module doc §5 and the
# schema's x_crest description to the measured 4.895e5 c. Same tolerance as before.
DOC_SENSITIVITY_0_01 = 4.895e5


def test_R14_2_documented_sensitivity_at_x_crest_0_01() -> None:
    assert _unit_sensitivity(0.01).max() == pytest.approx(DOC_SENSITIVITY_0_01, rel=0.05)
    doc = (ROOT / "docs" / "modules" / "airfoil-geometry.md").read_text()
    schema = (
        ROOT / "docs" / "contracts" / "schemas" / "airfoil_definition-1.schema.json"
    ).read_text()
    for text in (doc, schema):
        assert "4.895" in text and "1.2e7" not in text and "1.2\u00d710\u2077" not in text


def _surface_validator():
    from jsonschema import Draft202012Validator

    schema = {"$ref": vc.ALL[vc.DEF]["$id"] + "#/$defs/parsecSurface"}
    return Draft202012Validator(schema, registry=vc.REGISTRY)


LIMITS = {"x_crest": (0.05, 0.95), "z_crest": (-1.0, 1.0), "curvature_crest": (-1000.0, 1000.0),
          "z_te": (-1.0, 1.0), "slope_te": (-10.0, 10.0), "le_radius": (0.0, 0.5)}  # fmt: skip


def test_R14_3_schema_valid_parsec_is_finite_and_bounded() -> None:
    v = _surface_validator()
    rng = np.random.default_rng(20261215)
    x = np.linspace(0, 1, 401)
    draws = [{k: float(rng.uniform(*lim)) for k, lim in LIMITS.items()} for _ in range(3000)]
    keys = [k for k in LIMITS if k != "x_crest"]
    for mask in range(2 ** len(keys)):
        for xc in (0.05, 0.95):
            draws.append(
                {"x_crest": xc, **{k: LIMITS[k][(mask >> i) & 1] for i, k in enumerate(keys)}}
            )
    worst = 0.0
    for p in draws:
        assert v.is_valid(p), p
        for upper in (True, False):
            s = parsec.ParsecSurface(**p, upper=upper)(x)
            assert np.all(np.isfinite(s))
            worst = max(worst, float(np.abs(s).max()))
    assert worst <= SUP_OWN * (1 + 1e-9)


def test_R14_4_schema_edges() -> None:
    v = _surface_validator()
    base = {"x_crest": 0.3, "z_crest": 0.06, "curvature_crest": -0.4, "z_te": 0.0,
            "slope_te": -0.1, "le_radius": 0.01}  # fmt: skip
    assert v.is_valid(base)
    for k, (lo, hi) in LIMITS.items():
        for edge, out in ((lo, math.nextafter(lo, -math.inf)), (hi, math.nextafter(hi, math.inf))):
            assert v.is_valid({**base, k: edge}), (k, edge)
            assert not v.is_valid({**base, k: out}), (k, out)


# ------------------------------------------------------------------------------------------
# R15.1 naca16 c_li schema edges (VD-15)
# ------------------------------------------------------------------------------------------
def test_R15_1_naca16_cl_i_schema_edges() -> None:
    doc = vc.load(vc.FIXTURES[vc.PROJECT])
    v = vc.validator(vc.PROJECT)
    for val, ok in ((1.5, True), (-1.5, True), (math.nextafter(1.5, 2), False),
                    (math.nextafter(-1.5, -2), False), (0.0, True)):  # fmt: skip
        d = copy.deepcopy(doc)
        d["airfoils"]["n16_212"]["generator"]["params"]["cl_i"] = val
        assert v.is_valid(d) is ok, val


# ------------------------------------------------------------------------------------------
# M5 the R3_6 retarget: who writes JSON in python/aeroforge (addition, see D.B)
# ------------------------------------------------------------------------------------------
JSON_WRITERS = {
    "python/aeroforge/dynamics.py",  # _to_json: dynamics model mapping -> Rust core
    # Added when PR #18 (model/project/graph) merged; none of them names an airfoil contract id
    # (checked by the second assertion below).
    "python/aeroforge/graph/node.py",  # cache-key canonical JSON
    "python/aeroforge/model/canonical.py",  # canonical model serialisation
    "python/aeroforge/model/schema.py",  # JSON schema export
    "python/aeroforge/project/__main__.py",  # CLI output
    "python/aeroforge/project/store.py",  # project files, revisions, log
    # Added when PR #27 (geometry) merged.
    "python/aeroforge/geometry/export.py",  # glTF JSON chunk / mesh metadata
    # Added when PR #38 merged; none names an airfoil contract id (second assertion).
    "python/aeroforge/components/bundle.py",
    "python/aeroforge/components/cli.py",
    "python/aeroforge/components/keysets.py",
    "python/aeroforge/components/manager.py",
    "python/aeroforge/components/publish.py",
    "python/aeroforge/components/service_api.py",
    "python/aeroforge/components/store.py",
    # Added when PR #31 merged; none names an airfoil contract id (second assertion).
    # python/aeroforge/ai/client.py was listed here; feat/web's PR #47 (AI agents, 4bfbaea)
    # deleted it, so it left this set when #28 merged.
    "python/aeroforge/cli.py",
    "python/aeroforge/mcp/server.py",
    "python/aeroforge/server/openapi.py",
    "python/aeroforge/server/security.py",
    "python/aeroforge/service/experiments.py",
    "python/aeroforge/service/export.py",
    # M3 mc-optimisation: optimisations.define writes definition.json (no airfoil contract id)
    "python/aeroforge/service/optimisations.py",
    "python/aeroforge/service/report.py",
    "python/aeroforge/service/service.py",
    # Added when PR #20 (aero adapters) merged (found ahead by V-AVL r7, P34-M).
    "python/aeroforge/solvers/aero/_asb.py",  # AeroSandbox adapter result tables
    "python/aeroforge/solvers/aero/database.py",  # aero database files
    "python/aeroforge/solvers/registry.py",  # solver registry listing
    # Added when PR #42 (geometry import) merged; none names an airfoil contract id.
    "python/aeroforge/io/_cad_worker.py",  # CAD worker result metadata file
    "python/aeroforge/io/cli.py",  # `aeroforge import --json` and -o model output
    "python/aeroforge/io/project_import.py",  # import report stored with the revision
    "python/aeroforge/io/report.py",  # ImportReport.to_json
    # Added when PR #41 (airfoil import) merged. Inside the airfoil package, so the second
    # assertion does not apply; NaN handling is pinned by verify_airfoil_families_r2_contracts
    # (test_R3_6_*).
    "python/aeroforge/airfoil/cli.py",  # `aeroforge airfoil import --json/--definition-out`
    "python/aeroforge/airfoil/definition.py",  # in-memory round trip into the importer
    # Added when PR #33 (benchmarks-perf) merged; it names no airfoil contract id.
    "python/aeroforge/resources/costmodels.py",  # fitted cost-model file
    # Added when PR #29 (analyses) merged; it names no airfoil contract id.
    "python/aeroforge/analyses/nodes/propulsion.py",  # propeller table node output (table_json)
    # Added when PR #36 (desktop) merged main after #28; it names no airfoil contract id
    # (second assertion).
    "python/aeroforge/project/datastore.py",  # home manifest, backup manifest, migration journal, CLI output
    # Added when PR #28 (web UI, with PR #47's AI agents) merged; none names an airfoil
    # contract id (second assertion).
    "python/aeroforge/server/app.py",  # the chat stream (JSON lines)
    "python/aeroforge/ai/assistant.py",  # the bridge connection file (URL, token)
    "python/aeroforge/ai/bridge.py",  # bridge HTTP response bodies
    "python/aeroforge/ai/probe.py",  # cached CLI version-probe results
    "python/aeroforge/ai/session.py",  # tool-call values shown in the chat
    "python/aeroforge/ai/providers/acp.py",  # ACP JSON-RPC messages
    "python/aeroforge/ai/providers/base.py",  # tool-call values in provider events
    "python/aeroforge/ai/providers/claude.py",  # Claude CLI MCP config and stream input
    "python/aeroforge/ai/providers/codex.py",  # Codex CLI MCP config overrides
    "python/aeroforge/ai/providers/custom.py",  # tool results sent to a custom provider
    "python/aeroforge/ai/providers/opencode.py",  # OpenCode CLI config (environment)
    # The settings backend: every config.json write now goes through ConfigFile (which
    # replaced the writers in service/settings.py and ai/config.py), plus the settings audit
    # log and the saved custom-endpoint key. None names an airfoil contract id.
    "python/aeroforge/service/config_file.py",  # config.json
    "python/aeroforge/service/settings_manager.py",  # settings audit log (JSON lines)
    "python/aeroforge/service/secret_store.py",  # saved API key file (0600)
}


def test_M5_json_writers_are_known_and_none_serialises_airfoil_contracts() -> None:
    pkg = ROOT / "python" / "aeroforge"
    writers = {str(p.relative_to(ROOT)) for p in pkg.rglob("*.py")
               if re.search(r"json\.dumps?\(", p.read_text())}  # fmt: skip
    assert writers == JSON_WRITERS
    ids = ("airfoil_project", "section_polar", "airfoil_definition", "AirfoilDefinition")
    outside = [str(p.relative_to(ROOT)) for p in pkg.rglob("*.py")
               if "airfoil" not in p.parts and any(i in p.read_text() for i in ids)]  # fmt: skip
    assert outside == []


# ------------------------------------------------------------------------------------------
# Regression addition: [NACA-TN1546] Table II (PDF p. 18, printed p. 16), all values in percent
# chord. PDF SHA-256 7c8439ab42d4ccaa4e744b1bb23dc80a6a539c796dda02b7bc67374493f5ee55 (NTRS
# 19930082349), read on the page image rendered at 4x.
# ------------------------------------------------------------------------------------------
TN1546_STATIONS = (0, 0.6, 1.25, 2.5, 5, 7.5, 10, 15, 20, 25, 30, 40, 50, 60, 70, 80, 90, 95, 100)
TN1546_16_009 = (0, 0.676, 0.969, 1.354, 1.882, 2.274, 2.593, 3.101, 3.498, 3.812, 4.063, 4.391,
                 4.500, 4.376, 3.952, 3.149, 1.888, 1.061, 0.090)  # fmt: skip
TN1546_A1_Y = (0, 0.295, 0.535, 0.930, 1.580, 2.120, 2.587, 3.364, 3.982, 4.475, 4.861, 5.356,
               5.516, 5.356, 4.861, 3.982, 2.587, 1.580, 0)  # fmt: skip
TN1546_A1_SLOPE = (0.62234, 0.40665, 0.34771, 0.29155, 0.23432, 0.19993, 0.17486, 0.13804, 0.11032,
                   0.08743, 0.06743, 0.03227, 0, -0.03227, -0.06743, -0.11032, -0.17486,
                   -0.23432, -0.62234)  # fmt: skip
HALF = 5e-6  # half a unit of the printed last digit (0.001 % chord; 0.00001 in slope)
# Stations where code and print differ by more than HALF, as code - printed (measured; the code's
# 16-series thickness and a = 1 line are confirmed elsewhere to 1e-6 c / 1e-8 c, A3.5, A2.1, so
# these are source observations S-5: 1948 four- to five-digit hand computation)
TN1546_THK_EXCEEDANCE = {0.6: 9.99e-6, 25: 14.59e-6}
TN1546_Y_EXCEEDANCE = {0.6: -31.26e-6}  # printed .295, formula .2919: a print or copy error
TN1546_SLOPE_EXCEEDANCE = {0.6: -10.89e-6, 2.5: -13.03e-6, 5: -8.99e-6, 7.5: -7.07e-6,
                           10: -10.42e-6, 25: -5.21e-6, 90: 10.42e-6, 95: 8.99e-6}  # fmt: skip


def _exceed(code, printed, scale):
    return {st: float(c - p / scale) for st, c, p in zip(TN1546_STATIONS, code, printed, strict=True)
            if abs(c - p / scale) > HALF + 1e-9}  # fmt: skip


def test_TN1546_16_009_thickness() -> None:
    x = np.array(TN1546_STATIONS) / 100
    yt, _ = nm.four_digit_modified(0.09, 4.0, 0.5).half_thickness(x)
    got = _exceed(yt, TN1546_16_009, 100)
    assert got.keys() == TN1546_THK_EXCEEDANCE.keys()
    for k, v in TN1546_THK_EXCEEDANCE.items():
        assert got[k] == pytest.approx(v, abs=1e-8)


def test_TN1546_a1_mean_line_ordinates_and_interior_slopes() -> None:
    x = np.array(TN1546_STATIONS) / 100
    y, s = n6.mean_line_a(x, 1.0, 1.0)
    for got, want in ((_exceed(y, TN1546_A1_Y, 100), TN1546_Y_EXCEEDANCE),
                      (_exceed(np.r_[0.62234, s[1:-1], -0.62234], TN1546_A1_SLOPE, 1),
                       TN1546_SLOPE_EXCEEDANCE)):  # fmt: skip
        assert got.keys() == want.keys()
        for k, v in want.items():
            assert got[k] == pytest.approx(v, abs=1e-8)
    assert max(abs(v) for v in TN1546_SLOPE_EXCEEDANCE.values()) < 1.4e-5  # < 1.4 printed units
    # the printed end slopes are finite (+-0.62234): the formula's slope at x0 = 4.0124e-4
    x0 = 1.0 / (1.0 + math.exp(0.62234 * 4 * math.pi))
    assert n6.mean_line_a(np.array([x0]), 1.0, 1.0)[1][0] == pytest.approx(0.62234, abs=1e-12)
    assert x0 == pytest.approx(4.0124e-4, rel=1e-4)
