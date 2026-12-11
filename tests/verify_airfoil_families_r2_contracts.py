"""Round-2 re-check of VD-03 (schema guard), VD-04/05/06/08 (domains and warnings), the
rewritten round-1 contract tests, and VD-10 (independent ψ/ε data) (report, Part C).

Expectations and tolerances were committed before these tests were run (C.A.3, C.A.5-C.A.7).
"""

from __future__ import annotations

import collections
import copy
import json
import math
import re
from pathlib import Path

import numpy as np
import pytest
import verify_airfoil_families_contracts as vc
import verify_airfoil_families_properties as vp
from scipy.interpolate import CubicSpline

from aeroforge.airfoil import _naca6_data as data
from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import naca_modified as nm

ROOT = Path(__file__).resolve().parents[1]


# ============================================================================================
# R3.4 / R3.5 the $defs/finite guard
# ============================================================================================
def _number_paths(o, p=()):
    if isinstance(o, bool):
        return
    if isinstance(o, (int, float)):
        yield p
    elif isinstance(o, dict):
        for k, v in o.items():
            yield from _number_paths(v, (*p, k))
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _number_paths(v, (*p, i))


def _set(o, p, v):
    for k in p[:-1]:
        o = o[k]
    o[p[-1]] = v


FREE = {vc.PROJECT: ("studies", "polar1", "settings"), vc.POLAR: ("provenance", "settings")}
NUMBERS = {vc.PROJECT: 114, vc.POLAR: 59}  # measured (C.B.3)


@pytest.mark.parametrize("schema", sorted(vc.FIXTURES))
def test_R3_4_no_nonfinite_number_accepted_anywhere(schema: str) -> None:
    doc = vc.load(vc.FIXTURES[schema])
    v = vc.validator(schema)
    paths = list(_number_paths(doc))
    assert len(paths) == NUMBERS[schema]
    accepted = 0
    for p in paths:
        for bad in (math.nan, math.inf, -math.inf):
            d = copy.deepcopy(doc)
            _set(d, p, bad)
            accepted += v.is_valid(d)
    assert accepted == 0
    for bad in (math.nan, math.inf, -math.inf):
        nest = bad
        for i in range(20):
            nest = {f"k{i}": [nest]}
        d = copy.deepcopy(doc)
        _set(d, FREE[schema], {"deep": nest})
        assert not v.is_valid(d)
    # a valid RFC 8259 literal that Python reads as inf
    d = copy.deepcopy(doc)
    _set(d, FREE[schema], {"x": "__P__"})
    assert not v.is_valid(json.loads(json.dumps(d).replace('"__P__"', "1e400")))


def test_R3_4_coordinates_data_arrays_of_arrays() -> None:
    doc = vc.load(vc.FIXTURES[vc.PROJECT])
    for bad in (math.nan, math.inf):
        d = copy.deepcopy(doc)
        d["airfoils"]["coords"]["generator"]["params"]["data"][2][1] = bad
        assert not vc.validator(vc.PROJECT).is_valid(d)


@pytest.mark.parametrize("schema", sorted(vc.FIXTURES))
def test_R3_5_guard_accepts_every_finite_value(schema: str) -> None:
    doc = vc.load(vc.FIXTURES[schema])
    v = vc.validator(schema)
    for good in (-0.0, 5e-324, 1.7976931348623157e308, -1.7976931348623157e308, True, None,
                 "NaN", 2**1023, -(2**1023), [], {}):  # fmt: skip
        d = copy.deepcopy(doc)
        _set(d, FREE[schema], {"x": good})
        assert v.is_valid(d), good
    # Note: an integer literal beyond the largest double has no finite double value
    d = copy.deepcopy(doc)
    _set(d, FREE[schema], {"x": 10**309})
    assert not v.is_valid(d)


def test_R3_5_which_clause_rejects() -> None:
    g = vc.ALL[vc.PROJECT]["$defs"]["finite"]
    gv = vc.Draft202012Validator(g)
    assert [e.validator for e in gv.iter_errors(math.nan)] == ["not"]
    assert [e.validator for e in gv.iter_errors(math.inf)] == ["maximum"]
    assert [e.validator for e in gv.iter_errors(-math.inf)] == ["minimum"]
    # bounds alone do not reject NaN in this validator; the 'not' clause is what does
    assert (
        list(vc.Draft202012Validator({"minimum": -1e308, "maximum": 1e308}).iter_errors(math.nan))
        == []
    )
    for name in (vc.PROJECT, vc.POLAR, vc.DEF):
        assert {"$ref": "#/$defs/finite"} in vc.ALL[name]["allOf"]
        assert vc.ALL[name]["$defs"]["finite"] == g


def test_R3_6_no_production_json_writer_on_this_branch() -> None:
    """Every serialisation of these contracts on the branch is in tests; the canonical helper of
    the implementer's suite refuses NaN (test_contract_schemas.canonical_hash).

    Scoped to the airfoil package (orchestrator, merge of main 37f6ad0): the original scan
    covered all of python/aeroforge, which on this branch held only the airfoil package. After
    main (with #30) was merged in, aeroforge/dynamics.py's JSON bridge to the Rust core is also
    present; it does not serialise the airfoil contracts, so it is outside this check's intent.
    The assertion itself is unchanged.

    Merge of PR #41 (airfoil import; orchestrator): the import CLI and the definition evaluator
    are production writers of these contracts. The intent (no non-finite number reaches contract
    JSON) is kept by pinning each one: the CLI's contract outputs pass ``allow_nan=False``, and
    the evaluator's in-memory round trip goes through the importer, which refuses NaN/Infinity
    (test_R3_6_definition_round_trip_refuses_non_finite)."""
    hits = sorted(
        str(p.relative_to(ROOT))
        for p in (ROOT / "python" / "aeroforge" / "airfoil").rglob("*.py")
        if re.search(r"json\.dumps?\(", p.read_text())
    )
    assert hits == ["python/aeroforge/airfoil/cli.py", "python/aeroforge/airfoil/definition.py"]
    cli = (ROOT / "python" / "aeroforge" / "airfoil" / "cli.py").read_text()
    contract_calls = [c for c in re.findall(r"json\.dumps\((.*?)\)\n", cli, re.S)
                      if "definition" in c or c.startswith("resp,")]  # fmt: skip
    assert len(contract_calls) == 2
    assert all("allow_nan=False" in c for c in contract_calls)
    src = (ROOT / "tests" / "test_contract_schemas.py").read_text()
    assert "allow_nan=False" in src.split("def canonical_hash")[1].split("def ")[0]



def test_R3_6_definition_round_trip_refuses_non_finite() -> None:
    """airfoil/definition.py serialises a definition for the importer; a NaN or Infinity in the
    coordinate data must be refused there, never evaluated (added at the #41 merge)."""
    import copy

    import numpy as np

    from aeroforge.airfoil import AirfoilImportError, evaluate_definition, import_airfoil

    x = (1 - np.cos(np.linspace(0, np.pi, 21))) / 2
    yt = 0.6 * (0.2969 * np.sqrt(x) - 0.126 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
    pts = [*zip(x[::-1], yt[::-1], strict=True), *zip(x[1:], -yt[1:], strict=True)]
    d = import_airfoil("t\n" + "\n".join(f"{a:.6f} {b:.6f}" for a, b in pts) + "\n").to_definition()
    for bad in (float("nan"), float("inf"), float("-inf")):
        dd = copy.deepcopy(d)
        dd["generator"]["params"]["data"][5][1] = bad
        with pytest.raises(AirfoilImportError, match="non-finite"):
            evaluate_definition(dd)

# ============================================================================================
# R5.1 reflexed designations, exhaustive
# ============================================================================================
def test_R5_1_reflexed_schema_equals_code_on_all_10000_designations() -> None:
    v = vc.validator(vc.DEF)
    disagree = []
    valid = 0
    for n in range(10000):
        d = f"{n // 1000}{(n // 100) % 10}1{n % 100:02d}"
        sv = v.is_valid(vc.definition("naca5_reflexed", {"designation": d}))
        try:
            with np.errstate(all="ignore"):
                ok = bool(np.all(np.isfinite(nm.naca5_reflexed_section(d, stations=12).selig())))
        except ValueError:
            ok = False
        valid += sv
        if sv != ok:
            disagree.append(d)
    assert disagree == []
    assert valid == 10 * 4 * 39


# ============================================================================================
# R5.2 property-based schema vs code
# ============================================================================================
def _outcome(fam: str, p: dict) -> tuple[str, str]:
    try:
        with np.errstate(all="ignore"):
            xy = vc.generate(fam, p)
    except ValueError as exc:
        return "value_error", str(exc)
    except Exception as exc:
        return "other:" + type(exc).__name__, str(exc)
    return ("ok" if np.all(np.isfinite(xy)) else "nonfinite"), ""


def _draw(fam: str, rng: np.random.Generator, inside: bool) -> dict:
    """Half the draws inside the round-2 schema domain, half far outside it."""
    u = rng.uniform
    if fam == "naca4_modified":
        if inside:
            p = {"t": u(1e-3, 0.399), "le_index": float(rng.choice([u(0, 8), 9.0])),
                 "x_max": float(rng.choice([0.2, 0.3, 0.4, 0.5, 0.6]))}  # fmt: skip
            if rng.random() < 0.5:
                p["x_max"], p["d1"] = u(0.02, 0.98), u(0.02, 3)
            if rng.random() < 0.2:
                p["a0"] = u(0, 1)
        else:
            p = {"t": u(-0.1, 0.5), "le_index": u(-1, 10), "x_max": u(-0.1, 1.1)}
            if rng.random() < 0.5:
                p["d1"] = u(-0.5, 3)
            if rng.random() < 0.3:
                p["a0"] = u(-0.5, 1)
        return p
    if fam == "naca6":
        k, r = int(rng.integers(0, 4)), (2.0 if inside else 50.0)
        lines = [{"a": u(0, 1) if inside else u(-0.2, 1.2), "cl_i": u(-r, r)} for _ in range(k)]
        series = rng.integers(63, 68) if inside else rng.integers(61, 70)
        return {"series": str(series), "t": u(1e-4, 0.3999) if inside else u(-0.1, 0.5),
                "mean_lines": lines}  # fmt: skip
    if fam == "naca6a":
        series = rng.integers(63, 66) if inside else rng.integers(62, 68)
        return {"series": f"{series}A", "t": u(1e-4, 0.3999) if inside else u(-0.1, 0.5),
                "cl_i": u(-2, 2) if inside else u(-50, 50)}  # fmt: skip
    if fam == "naca16":
        return {"t": u(1e-4, 0.3999) if inside else u(-0.1, 0.5),
                "cl_i": u(-2, 2) if inside else u(-400, 400)}  # fmt: skip
    if fam == "cst":

        def n():
            return int(rng.integers(1, 10) if inside else rng.integers(0, 10))

        return {"upper": list(u(-0.1, 0.4, n())), "lower": list(u(-0.4, 0.1, n())),
                "te_upper": u(-0.01, 0.01), "te_lower": u(-0.01, 0.01),
                "n1": u(0, 1) if inside else u(-0.5, 2), "n2": u(0, 1.5) if inside else u(-0.5, 2)}  # fmt: skip
    if fam == "parsec":

        def s(sign):
            return {"x_crest": u(0.001, 0.999) if inside else u(-0.1, 1.1),
                    "z_crest": sign * u(0, 0.2), "curvature_crest": -sign * u(0, 5),
                    "z_te": u(-0.02, 0.02), "slope_te": u(-1, 1),
                    "le_radius": u(0, 0.1) if inside else u(-0.05, 0.1)}  # fmt: skip

        return {"upper": s(1.0), "lower": s(-1.0)}
    if fam == "bspline":

        def s(sign):
            if inside:
                deg = int(rng.integers(1, 8))
                n = int(rng.integers(deg + 1, deg + 8))
            else:
                deg, n = int(rng.integers(0, 10)), int(rng.integers(0, 12))
            return {"control": list(sign * u(-0.02, 0.1, n)), "degree": deg}

        return {"upper": s(1.0), "lower": s(-1.0)}
    raise KeyError(fam)


# Measured (C.B.5), seed 20261213, 3000 draws: (schema_valid, outcome) counts.
PROPERTY_RECORDED = {
    "naca4_modified": {(True, "ok"): 1547, (False, "value_error"): 1232,
                       (True, "value_error"): 201, (False, "ok"): 20},
    "naca6": {(True, "ok"): 1847, (False, "value_error"): 1153},
    "naca6a": {(True, "ok"): 2019, (False, "value_error"): 981},
    # round 1: naca16 {(True, ok): 1671, (True, value_error): 851, (False, value_error): 478};
    # round 2 bounds |c_li| <= 1.5 in the schema (VD-15), so no schema-valid draw is rejected
    "naca16": {(True, "ok"): 1155, (False, "ok"): 516, (False, "value_error"): 1329},
    "cst": {(True, "ok"): 2257, (False, "value_error"): 743},
    # round 1: parsec {(True, ok): 1992, (False, value_error): 1008}; round 2 bounds x_crest to
    # [0.05, 0.95] in the schema (VD-14), stricter than the code's (0, 1)
    "parsec": {(True, "ok"): 1570, (False, "ok"): 422, (False, "value_error"): 1008},
    "bspline": {(True, "ok"): 1743, (False, "value_error"): 1198, (False, "ok"): 59},
}  # fmt: skip


@pytest.mark.slow
@pytest.mark.parametrize("fam", sorted(PROPERTY_RECORDED))
def test_R5_2_schema_valid_implies_code_ok_except_documented(fam: str) -> None:
    rng = np.random.default_rng(20261213)
    v = vc.validator(vc.DEF)
    counts: collections.Counter = collections.Counter()
    for i in range(3000):
        p = _draw(fam, rng, i % 2 == 0)
        sv = v.is_valid(vc.definition(fam, p))
        oc, msg = _outcome(fam, p)
        counts[(sv, oc)] += 1
        if sv and oc != "ok":
            # the only schema-valid rejections: VD-09 (documented). Before round 2 also VD-15
            # (naca16 |c_li| > 16, "no monotone TE blend"); the schema now bounds |c_li| <= 1.5.
            assert oc == "value_error", (fam, p, oc, msg)
            assert fam == "naca4_modified" and "crosses zero" in msg and "d1" in p
        if (not sv) and oc == "ok":  # the schema is stricter than the code: acceptable
            if fam == "bspline":
                assert max(p["upper"]["degree"], p["lower"]["degree"]) > 7
            elif fam == "naca16":  # VD-15 schema bound, round 2
                assert abs(p["cl_i"]) > 1.5
            elif fam == "parsec":  # VD-14 schema bounds, round 2
                assert any(not (0.05 <= q["x_crest"] <= 0.95) for q in (p["upper"], p["lower"]))
            else:
                assert fam == "naca4_modified"
    assert dict(counts) == PROPERTY_RECORDED[fam]


BOUNDARY = [
    ("naca4_modified", {"t": 0.12, "le_index": 8, "x_max": 0.4}, True),
    ("naca4_modified", {"t": 0.12, "le_index": math.nextafter(8, 9), "x_max": 0.4}, False),
    ("naca4_modified", {"t": 0.12, "le_index": math.nextafter(9, 8), "x_max": 0.4}, False),
    ("naca4_modified", {"t": 0.12, "le_index": 9, "x_max": 0.6}, True),
    ("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": math.nextafter(0.3, 1)}, False),
    ("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": math.nextafter(0.6, 0)}, False),
    ("bspline", {"upper": {"control": [0.0, 0.05, 0.0], "degree": 2},
                 "lower": {"control": [0.0, -0.03, 0.0], "degree": 2}}, True),
    ("bspline", {"upper": {"control": [0.0, 0.05, 0.0], "degree": 3},
                 "lower": {"control": [0.0, -0.03, 0.0], "degree": 2}}, False),
    ("naca5_reflexed", {"designation": "23101"}, True),
    ("naca5_reflexed", {"designation": "23139"}, True),
    ("naca5_reflexed", {"designation": "23140"}, False),
]  # fmt: skip


@pytest.mark.parametrize(("fam", "p", "expect"), BOUNDARY, ids=lambda v: str(v)[:30])
def test_R5_2_boundary_points(fam: str, p: dict, expect: bool) -> None:
    sv = vc.validator(vc.DEF).is_valid(vc.definition(fam, p))
    oc, _ = _outcome(fam, p)
    # x_max one ulp off a table value: the schema rejects, the code (round(m, 10)) accepts;
    # the schema is the stricter side, which is acceptable (C.A.5)
    if fam == "naca4_modified" and p["x_max"] not in (0.2, 0.3, 0.4, 0.5, 0.6):
        assert (sv, oc) == (False, "ok")
        return
    assert sv == expect
    assert (oc == "ok") == expect


def test_R5_2_schema_valid_naca16_generates() -> None:
    """Schema-valid naca16 parameters generate (VD-15). Round 1 drew (t 0.39, c_li 20), which the
    schema accepted and the code rejected (strict xfail). Round 2 bounds |c_li| <= 1.5 in the
    schema, so the case is now schema-invalid; the test asserts the agreement instead, at that
    point and at both edges of the new bound with t at both edges of its domain."""
    v = vc.validator(vc.DEF)
    p = {"t": 0.39, "cl_i": 20.0}
    assert not v.is_valid(vc.definition("naca16", p))
    for t in (1e-6, 0.12, math.nextafter(0.4, 0.0)):
        for cl in (-1.5, 1.5):
            p = {"t": t, "cl_i": cl}
            assert v.is_valid(vc.definition("naca16", p)), p
            assert _outcome("naca16", p)[0] == "ok", p
            assert nm.sixteen_te_blend_length(t, cl) <= 0.0122  # documented bound
        for cl in (math.nextafter(-1.5, -2.0), math.nextafter(1.5, 2.0)):
            assert not v.is_valid(vc.definition("naca16", {"t": t, "cl_i": cl}))


def test_R5_2_naca16_blend_length_beyond_documented_range_measured() -> None:
    # round 1 (linear weight, ladder): {1.5: 0.0076, 2.0: 0.0122, 5.0: 0.0511}
    got = {cl: round(nm.sixteen_te_blend_length(0.39, cl), 4) for cl in (1.5, 2.0, 5.0)}
    assert got == {1.5: 0.0115, 2.0: 0.019, 5.0: 0.0912}


# ============================================================================================
# R5.3 6A step, R5.4 monotonicity warning
# ============================================================================================
def test_R5_3_six_a_step_against_quadrature_oracle() -> None:
    import verify_airfoil_families_oracle as orc
    from scipy.optimize import brentq

    def slope(x: float) -> float:
        return 0.97948 * float(orc._quad_mean_line(0.8, (x,))[1][0]) + 0.24521

    xs = brentq(slope, 0.86, 0.89, xtol=1e-13)
    y = float(orc._quad_mean_line(0.8, (xs,))[0][0])
    step = 0.24521 * (1 - xs) - 0.97948 * y
    assert abs(xs - n6.SIX_A_SWITCH_X) <= 1e-9
    assert abs(step - n6.SIX_A_ORDINATE_STEP) <= 5e-8
    assert abs(step - 5.908e-4) <= 5e-8


@pytest.mark.parametrize("cl", [-0.6, -0.2, 0.0, 0.2, 0.4, 1.5])
def test_R5_3_six_a_step_warning(cl: float) -> None:
    sec = n6.naca6a_section("64A", 0.1, cl, stations=40)
    w = [s for s in sec.warnings if "ordinate step" in s]
    if cl == 0.0:
        assert w == []
        return
    assert len(w) == 1
    stated = float(re.search(r"step of (-?[0-9.]+e[-+][0-9]+) c", w[0])[1])
    assert stated == pytest.approx(5.908e-4 * cl, abs=5e-7)
    assert math.copysign(1, stated) == math.copysign(1, cl)


def _fuzz_sections():
    rng = np.random.default_rng(20261214)
    for n in range(0, 10000, 7):
        d = f"{n // 1000}{2 + (n // 100) % 4}1{1 + n % 39:02d}"
        yield nm.naca5_reflexed_section(d, stations=60)
    for _ in range(200):
        yield n6.naca6a_section(f"{rng.integers(63, 66)}A", rng.uniform(0.02, 0.39),
                                rng.uniform(-1.5, 1.5), stations=int(rng.integers(40, 1001)))  # fmt: skip
        yield nm.naca16_section(rng.uniform(0.02, 0.39), rng.uniform(-1.5, 1.5),
                                stations=int(rng.integers(20, 1001)))  # fmt: skip
        lines = [(rng.uniform(0, 1), rng.uniform(-1, 1.5)) for _ in range(int(rng.integers(0, 3)))]
        yield n6.naca6_section(str(rng.integers(63, 68)), rng.uniform(0.02, 0.39), lines,
                               stations=int(rng.integers(40, 401)))  # fmt: skip


@pytest.mark.slow
def test_R5_4_monotonicity_warning_iff_non_monotone() -> None:
    flagged = total = 0
    for sec in _fuzz_sections():
        warn = any("not monotonic beyond the nose region" in w for w in sec.warnings)
        assert warn == (not vp.monotone_beyond_nose(sec)), sec.name
        flagged += warn
        total += 1
    assert (total, flagged) == (2029, FLAGGED)


FLAGGED = 133  # measured (C.B.5)


# ============================================================================================
# R6.2 the rewritten round-1 tests are not vacuous (mutation)
# ============================================================================================
def _relaxed_schema() -> dict:
    """The b95fe2a domains: le_index [0, 9], x_max free without d1, reflexed TT 00-99, no
    B-spline minItems rule."""
    s = copy.deepcopy(vc.ALL[vc.DEF])
    for br in s["$defs"]["generator"]["allOf"]:
        fam = br["if"]["properties"]["family"].get("const")
        params = br["then"]["properties"]["params"]
        if fam == "naca4_modified":
            params["properties"]["le_index"] = {"type": "number", "minimum": 0, "maximum": 9}
            params.pop("allOf")
        if fam == "naca5_reflexed":
            params["properties"]["designation"]["pattern"] = "^[0-9][2-5]1[0-9]{2}$"
    s["$defs"]["bsplineSurface"].pop("allOf")
    return s


def _fails(fn, *args) -> bool:
    try:
        fn(*args)
    except AssertionError:
        return True
    return False


def test_R6_2_rewritten_mismatch_test_detects_a_relaxed_schema(monkeypatch) -> None:
    monkeypatch.setitem(vc.ALL, vc.DEF, _relaxed_schema())
    rows = [(f, p, v) for (f, p), v in zip(vc.MISMATCH, vc.MISMATCH_SCHEMA_VALID, strict=True)]
    failing = [
        i
        for i, r in enumerate(rows)
        if _fails(vc.test_A6_2_schema_valid_params_that_the_code_rejects, *r)
    ]
    assert failing == [0, 1, 2, 3, 4, 5]


def test_R6_2_rewritten_mismatch_test_detects_a_relaxed_code(monkeypatch) -> None:
    monkeypatch.setattr(nm, "a0_from_le_index", lambda index: nm.A0_NORMAL * index / 6.0)
    nm.four_digit_modified.cache_clear()
    row = (vc.MISMATCH[0][0], vc.MISMATCH[0][1], vc.MISMATCH_SCHEMA_VALID[0])
    assert _fails(vc.test_A6_2_schema_valid_params_that_the_code_rejects, *row)
    nm.four_digit_modified.cache_clear()


@pytest.mark.slow
@pytest.mark.parametrize("fam", ["naca4_modified", "naca5_reflexed", "bspline"])
def test_R6_2_rewritten_random_test_detects_a_relaxed_schema(fam: str, monkeypatch) -> None:
    monkeypatch.setitem(vc.ALL, vc.DEF, _relaxed_schema())
    assert _fails(vc.test_A6_2_random_schema_valid_params, fam)


@pytest.mark.slow
def test_R6_2_random_test_detects_the_vd02_regression(monkeypatch) -> None:
    def naive(x, lines):  # b95fe2a behaviour: pointwise sum, inf - inf = NaN at the ends
        x = np.atleast_1d(np.asarray(x, dtype=float))
        y, s = np.zeros_like(x), np.zeros_like(x)
        with np.errstate(invalid="ignore"):
            for a, c in lines:
                y1, s1 = n6.mean_line_a(x, float(a), float(c))
                y, s = y + y1, s + s1
        return y, s

    monkeypatch.setattr(n6, "mean_lines_combined", naive)
    assert _fails(vc.test_A6_2_random_schema_valid_params, "naca6")


# ============================================================================================
# R6.3 the I = 0 a0 snap
# ============================================================================================
def test_R6_3_snap_cannot_hide_a_disagreement() -> None:
    fx = json.loads((ROOT / "tests" / "fixtures" / "airfoil" / "naca456_oracle.json").read_text())
    cases = [c for c in fx["cases"] if c.get("kind") == "four-modified" and c["le_index"] == 0]
    assert cases
    for c in cases:
        a0 = c["oracle_a"][0]
        assert -1e-7 < a0 < 0.0  # recovered rounding noise, negative
        with pytest.raises(ValueError, match="crosses zero"):
            nm.four_digit_modified(c["toc"], 0, c["x_max"], a0=a0, d1=c["oracle_d"][1])
        x = np.array(c["x"])
        ref = np.array(c["upper"])[:, 1]
        snapped = nm.four_digit_modified(c["toc"], 0, c["x_max"], a0=0.0, d1=c["oracle_d"][1])
        mirrored = nm.four_digit_modified(c["toc"], 0, c["x_max"], a0=-a0, d1=c["oracle_d"][1])
        d_snap = np.max(np.abs(snapped.half_thickness(x)[0] - ref))
        d_mirror = np.max(np.abs(mirrored.half_thickness(x)[0] - ref))
        assert d_snap <= 1e-6 and d_mirror <= 1e-6  # TOL_ORACLE either way
        assert abs(d_snap - d_mirror) <= 1e-7


# ============================================================================================
# R7 VD-10: PHEP64 (TM X-3069) against the stored arrays
# ============================================================================================
# [NASA-TMX3069] (PDF SHA-256 5ee63616...f6378), SUBROUTINE PHEP64(PHI,EPS), PDF p. 43 (printed
# p. 39), DATA (PHILD(I),EPSLD(I),I=1,50), transcribed by the verifier from the page image
# rendered at 4x. The listing carries φ and ε only (ψ is computed by the program).
PHEP64 = [
    (0.0, 0.0), (.01568, .00233), (.03136, .00464), (.04705, .00692), (.06274, .00914),
    (.07843, .01129), (.09414, .01336), (.10985, .01531), (.12558, .01714), (.14132, .01883),
    (.15708, .02035), (.17274, .02169), (.18842, .02287), (.20411, .02390), (.21981, .02480),
    (.23552, .02557), (.25124, .02624), (.26697, .02682), (.28270, .02731), (.29843, .02774),
    (.31416, .02812), (.32987, .02846), (.34558, .02877), (.36129, .02905), (.37700, .02931),
    (.39271, .02957), (.40842, .02982), (.42412, .03007), (.43983, .03033), (.45553, .03060),
    (.47124, .03090), (.48695, .03122), (.50266, .03158), (.51837, .03196), (.53408, .03236),
    (.54979, .03280), (.56549, .03326), (.58120, .03375), (.59691, .03427), (.61262, .03481),
    (.62832, .03538), (.64403, .03598), (.65975, .03660), (.67546, .03725), (.69117, .03792),
    (.70688, .03862), (.72258, .03935), (.73829, .04010), (.75399, .04087), (.76970, .04167),
]  # fmt: skip


def test_R7_phep64_epsilon_against_stored_arrays() -> None:
    eps = np.asarray(data.EPS_64)
    printed = np.array([e for _, e in PHEP64])
    diff = printed - eps[: len(PHEP64)]
    assert np.max(np.abs(diff)) <= 1e-5 + 1e-12  # C.A.7: one unit of the printed last digit
    differing = [i + 1 for i in np.nonzero(np.abs(diff) > 1e-12)[0]]
    assert differing == [3, 4, 5, 6, 7, 8, 9, 10, 13, 14, 15]
    assert np.allclose(diff[np.array(differing) - 1], -1e-5, atol=1e-12)  # stored one unit higher
    # the comparison discriminates: other families' arrays miss by >= 1.4e-2
    for fam in ("63", "65", "64A"):
        assert np.max(np.abs(printed - np.asarray(getattr(data, "EPS_" + fam))[:50])) > 1e-2


def test_R7_phep64_phi_column_and_regridding() -> None:
    """The printed φ column is not exactly iπ/200 (up to 1.1e-4 low near the LE). Re-gridding
    the printed (φ, ε) onto iπ/200 by a cubic spline and rounding to 5 decimals reproduces the
    stored arrays at all 50 stations; the raw printed ε matches at 39 (measured, C.B.7)."""
    phi = np.array([p for p, _ in PHEP64])
    eps = np.array([e for _, e in PHEP64])
    exact = np.arange(len(phi)) * math.pi / 200
    assert np.max(np.abs(phi - exact)) == pytest.approx(1.098e-4, abs=1e-6)
    stored = np.asarray(data.EPS_64)[: len(phi)]
    regrid = np.round(CubicSpline(phi, eps)(exact), 5)
    raw_equal = int(np.sum(np.abs(eps - stored) < 1e-12))
    regrid_equal = int(np.sum(np.abs(regrid - stored) < 1e-12))
    assert (raw_equal, regrid_equal) == (39, REGRID_EQUAL)


REGRID_EQUAL = 50  # measured (C.B.7): every station
