"""Independent verification of the T22-02 contract drafts (report A.6).

Schema <-> generator agreement, round-trip, unknown fields, non-finite numbers, units and write
paths. Mismatches are recorded as strict xfails naming the defect ID in
validation/reports/airfoil-families-verification.md.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import bspline, cst, parsec
from aeroforge.airfoil.families import naca_modified as nm
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "docs" / "contracts" / "schemas"
FIX = Path(__file__).parent / "fixtures" / "contracts"
ALL = {p.name: json.loads(p.read_text()) for p in sorted(SCHEMAS.glob("*.schema.json"))}
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in ALL.values())
DEF = "airfoil_definition-1.schema.json"
PROJECT = "airfoil_project-1.schema.json"
POLAR = "section_polar-1.schema.json"
FIXTURES = {PROJECT: "airfoil_project_valid.json", POLAR: "section_polar_valid.json"}


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(ALL[name], registry=REGISTRY)


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def canonical_hash(obj: object) -> str:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def definition(family: str, params: dict) -> dict:
    return {
        "generator": {"family": family, "params": params},
        "edits": [],
        "constraints": [],
        "provenance": {"kind": "generated", "dataset": None, "parents": [], "notes": ""},
    }


# --------------------------------------------------------------------------------------------
# Verifier's dispatch: schema params -> the generator the contract doc names (no T22-11 model
# exists yet, so this is the doc's table read literally).
# --------------------------------------------------------------------------------------------
def _parsec_surface(d: dict, upper: bool) -> parsec.ParsecSurface:
    return parsec.ParsecSurface(**d, upper=upper)


def generate(family: str, p: dict):
    n = 60
    if family == "naca4_modified":
        if "a0" in p or "d1" in p:
            # naca4_modified_section cannot take a0/d1 (VD-09): use the constants solver.
            form = nm.four_digit_modified(
                p["t"], p["le_index"], p["x_max"], a0=p.get("a0"), d1=p.get("d1")
            )
            x = nm.cosine_stations(n)
            yt, _ = form.half_thickness(x)
            return np.column_stack([x, yt])
        return nm.naca4_modified_section(p["t"], p["le_index"], p["x_max"], stations=n).selig()
    if family == "naca5_reflexed":
        return nm.naca5_reflexed_section(p["designation"], stations=n).selig()
    if family == "naca6":
        lines = [(m["a"], m["cl_i"]) for m in p["mean_lines"]]
        return n6.naca6_section(p["series"], p["t"], lines, stations=n).selig()
    if family == "naca6a":
        return n6.naca6a_section(p["series"], p["t"], p["cl_i"], stations=n).selig()
    if family == "naca16":
        return nm.naca16_section(p["t"], p["cl_i"], stations=n).selig()
    if family == "cst":
        kw = {k: p[k] for k in ("te_upper", "te_lower", "n1", "n2") if k in p}
        return cst.CSTAirfoil(tuple(p["upper"]), tuple(p["lower"]), **kw).section(n).selig()
    if family == "parsec":
        return (
            parsec.ParsecAirfoil(
                _parsec_surface(p["upper"], True), _parsec_surface(p["lower"], False)
            )
            .section(n)
            .selig()
        )
    if family == "bspline":
        return (
            bspline.BSplineAirfoil(
                bspline.BSplineSurface(tuple(p["upper"]["control"]), p["upper"]["degree"]),
                bspline.BSplineSurface(tuple(p["lower"]["control"]), p["lower"]["degree"]),
            )
            .section(n)
            .selig()
        )
    raise KeyError(family)


def classify(family: str, params: dict) -> str:
    try:
        with np.errstate(all="ignore"):
            xy = generate(family, params)
    except ValueError:
        return "value_error"
    except Exception as exc:  # any other exception is a contract failure by itself
        return f"other:{type(exc).__name__}"
    return "ok" if np.all(np.isfinite(xy)) else "nonfinite"


# --------------------------------------------------------------------------------------------
# A6.1 schemas valid, $id resolves
# --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", sorted(ALL))
def test_A6_1_schema_valid_and_resolvable(name: str) -> None:
    Draft202012Validator.check_schema(ALL[name])
    assert REGISTRY.get_or_retrieve(ALL[name]["$id"]).value.contents is ALL[name]


def test_A6_1_project_reference_to_definition_resolves() -> None:
    doc = load(FIXTURES[PROJECT])
    validator(PROJECT).validate(doc)
    doc["airfoils"]["n2412"]["generator"]["family"] = "nonsense"
    assert not validator(PROJECT).is_valid(doc)


# --------------------------------------------------------------------------------------------
# A6.2 schema <-> code at the bounds
# --------------------------------------------------------------------------------------------
PS = {"x_crest": 0.35, "z_crest": 0.06, "curvature_crest": -0.45, "z_te": 0.0,
      "slope_te": -0.18, "le_radius": 0.0145}  # fmt: skip
PL = {"x_crest": 0.3, "z_crest": -0.04, "curvature_crest": 0.4, "z_te": 0.0,
      "slope_te": 0.06, "le_radius": 0.008}  # fmt: skip

AGREE = [  # schema-valid params the generator must accept with finite output
    ("naca4_modified", {"t": 1e-6, "le_index": 0, "x_max": 0.2}),
    ("naca4_modified", {"t": 0.399999, "le_index": 9, "x_max": 0.6}),
    ("naca4_modified", {"t": 0.12, "le_index": 8, "x_max": 0.4}),
    ("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": 0.65, "d1": 0.9}),
    ("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": 0.4, "a0": 0.0}),
    ("naca5_reflexed", {"designation": "02112"}),
    ("naca5_reflexed", {"designation": "95130"}),
    ("naca6", {"series": "63", "t": 1e-6, "mean_lines": []}),
    ("naca6", {"series": "67", "t": 0.399999, "mean_lines": [{"a": 0.0, "cl_i": 1.0}]}),
    ("naca6", {"series": "65", "t": 0.12,
               "mean_lines": [{"a": 0.5, "cl_i": 0.3}, {"a": 1.0, "cl_i": 0.2}]}),
    ("naca6", {"series": "64", "t": 0.12, "mean_lines": [{"a": 1.0, "cl_i": -0.5}]}),
    ("naca6a", {"series": "63A", "t": 0.399999, "cl_i": -1.0}),
    ("naca6a", {"series": "65A", "t": 1e-6, "cl_i": 0.0}),
    ("naca16", {"t": 1e-6, "cl_i": 0.0}),
    ("naca16", {"t": 0.399999, "cl_i": 1.0}),
    ("cst", {"upper": [0.2], "lower": [-0.2]}),
    ("cst", {"upper": [0.2, 0.1], "lower": [-0.1], "n1": 0, "n2": 0}),
    ("parsec", {"upper": {**PS, "le_radius": 0}, "lower": {**PL, "le_radius": 0}}),
    ("parsec", {"upper": {**PS, "x_crest": 1e-3}, "lower": {**PL, "x_crest": 0.999}}),
    ("bspline", {"upper": {"control": [0, 0.05, 0.03, 0], "degree": 3},
                 "lower": {"control": [0, -0.03, 0], "degree": 2}}),
    ("bspline", {"upper": {"control": [0.0] * 8 + [0.001], "degree": 7},
                 "lower": {"control": [0, -0.01], "degree": 1}}),
]  # fmt: skip


@pytest.mark.parametrize(("family", "params"), AGREE, ids=lambda v: str(v)[:40])
def test_A6_2_schema_valid_params_generate(family: str, params: dict) -> None:
    validator(DEF).validate(definition(family, params))
    assert classify(family, params) == "ok"


MISMATCH = [  # schema accepts; the generator rejects or returns NaN/inf
    pytest.param("naca4_modified", {"t": 0.12, "le_index": 8.5, "x_max": 0.4},
                 marks=pytest.mark.xfail(strict=True, reason="VD-08: schema le_index allows "
                                         "(8, 9); the code raises (TM-4741 gives no meaning)")),
    pytest.param("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": 0.1},
                 marks=pytest.mark.xfail(strict=True, reason="VD-08: schema x_max allows "
                                         "values outside the d1 table without d1; code raises")),
    pytest.param("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": 0.35},
                 marks=pytest.mark.xfail(strict=True, reason="VD-08: d1 is tabulated only at "
                                         "x_max in {0.2, ..., 0.6}; 0.35 without d1 raises")),
    pytest.param("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": 0.7},
                 marks=pytest.mark.xfail(strict=True, reason="VD-08: as above, x_max = 0.7")),
    pytest.param("bspline", {"upper": {"control": [0.0, 0.05], "degree": 3},
                             "lower": {"control": [0.0, -0.03], "degree": 3}},
                 marks=pytest.mark.xfail(strict=True, reason="VD-08: schema allows degree >= "
                                         "len(control); code raises")),
    pytest.param("bspline", {"upper": {"control": [0.05], "degree": 1},
                             "lower": {"control": [-0.03], "degree": 1}},
                 marks=pytest.mark.xfail(strict=True, reason="VD-08: minItems 1 control with "
                                         "degree 1; code raises")),
    pytest.param("naca6", {"series": "64", "t": 0.12,
                           "mean_lines": [{"a": 0.5, "cl_i": 0.4}, {"a": 1.0, "cl_i": -0.1}]},
                 marks=pytest.mark.xfail(strict=True, reason="VD-02: opposite-sign mean lines "
                                         "give NaN LE coordinates")),
]  # fmt: skip


@pytest.mark.parametrize(("family", "params"), MISMATCH, ids=lambda v: str(v)[:40])
def test_A6_2_schema_valid_params_that_the_code_rejects(family: str, params: dict) -> None:
    validator(DEF).validate(definition(family, params))
    assert classify(family, params) == "ok"


@pytest.mark.xfail(
    strict=True,
    reason="VD-04: reflexed TT is not range-checked by schema or code: '92199' (t/c = 0.99) "
    "and '02100' (t/c = 0) generate silently; the non-reflexed thickness is (0, 0.4)",
)
@pytest.mark.parametrize("designation", ["92199", "02100", "23150"])
def test_A6_2_reflexed_thickness_outside_family_range_rejected(designation: str) -> None:
    ok_schema = validator(DEF).is_valid(definition("naca5_reflexed", {"designation": designation}))
    assert not ok_schema or classify("naca5_reflexed", {"designation": designation}) != "ok"


def test_A6_2_four_digit_modified_explicit_d1_negative_thickness_measured() -> None:
    """With an explicit d1 the schema and the solver accept any x_max in (0, 1). Recorded
    minimum half-thickness (t = 0.12, I = 6) on a 4001-point grid, not tolerated (VD-09)."""
    x = np.linspace(0.0, 1.0, 4001)
    measured = {}
    for m, d1 in ((0.65, 0.2), (0.7, 0.465), (0.75, 0.7), (0.8, 1.0)):
        y, _ = nm.four_digit_modified(0.12, 6.0, m, d1=d1).half_thickness(x)
        measured[(m, d1)] = round(float(y.min()), 4)
        assert validator(DEF).is_valid(
            definition("naca4_modified", {"t": 0.12, "le_index": 6, "x_max": m, "d1": d1})
        )
    assert measured == {(0.65, 0.2): -0.0162, (0.7, 0.465): -0.0217, (0.75, 0.7): -0.0415,
                        (0.8, 1.0): -0.0795}  # fmt: skip


@pytest.mark.xfail(
    strict=True,
    reason="VD-09: 4-digit-modified with an explicit d1 (schema-valid) returns negative "
    "half-thickness for x_max >= 0.65 without an error or warning",
)
def test_A6_2_four_digit_modified_explicit_d1_never_negative() -> None:
    x = np.linspace(0.0, 1.0, 4001)
    y, _ = nm.four_digit_modified(0.12, 6.0, 0.65, d1=0.2).half_thickness(x)
    assert y.min() >= 0.0


def _random_params(family: str, rng: np.random.Generator) -> dict:
    u = rng.uniform
    if family == "naca4_modified":
        p = {"t": u(1e-4, 0.4), "le_index": u(0, 9), "x_max": u(0.01, 0.99)}
        if rng.random() < 0.5:
            p["d1"] = u(0.05, 2.0)
        return p
    if family == "naca5_reflexed":
        return {"designation": f"{rng.integers(10)}{rng.integers(2, 6)}1{rng.integers(100):02d}"}
    if family == "naca6":
        k = int(rng.integers(0, 3))
        lines = [{"a": u(0, 1), "cl_i": u(-1, 1.5)} for _ in range(k)]
        return {"series": str(rng.integers(63, 68)), "t": u(1e-4, 0.3999), "mean_lines": lines}
    if family == "naca6a":
        return {"series": f"{rng.integers(63, 66)}A", "t": u(1e-4, 0.3999), "cl_i": u(-1, 1.5)}
    if family == "naca16":
        return {"t": u(1e-4, 0.3999), "cl_i": u(-1, 1.5)}
    if family == "cst":
        return {"upper": list(u(0, 0.3, int(rng.integers(1, 10)))),
                "lower": list(u(-0.3, 0, int(rng.integers(1, 10)))),
                "n1": u(0, 1), "n2": u(0, 1.5)}  # fmt: skip
    if family == "parsec":

        def surf(sign: float) -> dict:
            return {"x_crest": u(0.01, 0.99), "z_crest": sign * u(0, 0.15),
                    "curvature_crest": -sign * u(0, 2), "z_te": u(-0.01, 0.01),
                    "slope_te": u(-0.5, 0.5), "le_radius": u(0, 0.05)}  # fmt: skip

        return {"upper": surf(1.0), "lower": surf(-1.0)}
    if family == "bspline":

        def surf(sign: float) -> dict:
            n = int(rng.integers(1, 12))
            return {"control": list(sign * u(0, 0.1, n)), "degree": int(rng.integers(1, 8))}

        return {"upper": surf(1.0), "lower": surf(-1.0)}
    raise KeyError(family)


RANDOM_FAMILIES = ["naca4_modified", "naca5_reflexed", "naca6", "naca6a", "naca16", "cst",
                   "parsec", "bspline"]  # fmt: skip
# Measured (seed 20261210, 300 schema-valid draws each), recorded, not tolerated.
RANDOM_RECORDED: dict[str, dict[str, int]] = {
    # 149 x_max not exactly in the d1 table without d1, 13 le_index in (8, 9): VD-08
    "naca4_modified": {"value_error": 162, "ok": 138},
    "naca5_reflexed": {"ok": 300},
    # all 60 non-finite draws have mean lines of opposite cl_i sign: VD-02
    "naca6": {"ok": 240, "nonfinite": 60},
    "naca6a": {"ok": 300},
    "naca16": {"ok": 300},
    "cst": {"ok": 300},
    "parsec": {"ok": 300},
    # 173 degree >= len(control): VD-08
    "bspline": {"ok": 127, "value_error": 173},
}


@pytest.mark.parametrize("family", RANDOM_FAMILIES)
def test_A6_2_random_schema_valid_params(family: str) -> None:
    rng = np.random.default_rng(20261210)
    counts: dict[str, int] = {}
    v = validator(DEF)
    for _ in range(300):
        p = _random_params(family, rng)
        v.validate(definition(family, p))  # every draw is schema-valid by construction
        c = classify(family, p)
        counts[c] = counts.get(c, 0) + 1
    assert not any(k.startswith("other:") for k in counts), counts
    assert counts == RANDOM_RECORDED[family], counts


# --------------------------------------------------------------------------------------------
# A6.3 round-trip and canonical hash
# --------------------------------------------------------------------------------------------
def _shuffle_keys(obj: object, rng: np.random.Generator) -> object:
    if isinstance(obj, dict):
        keys = list(obj)
        rng.shuffle(keys)
        return {k: _shuffle_keys(obj[k], rng) for k in keys}
    if isinstance(obj, list):
        return [_shuffle_keys(v, rng) for v in obj]
    return obj


@pytest.mark.parametrize("schema", sorted(FIXTURES))
def test_A6_3_round_trip_and_hash_invariance(schema: str) -> None:
    doc = load(FIXTURES[schema])
    validator(schema).validate(doc)
    assert json.loads(json.dumps(doc)) == doc
    h = canonical_hash(doc)
    rng = np.random.default_rng(1)
    for indent in (None, 0, 2, "\t"):
        text = json.dumps(_shuffle_keys(doc, rng), indent=indent)
        again = json.loads(text)
        assert again == doc
        assert canonical_hash(again) == h
        validator(schema).validate(again)
    # any value change changes the hash
    doc2 = copy.deepcopy(doc)
    doc2["schema"] = doc2["schema"] + " "
    assert canonical_hash(doc2) != h


def test_A6_3_definition_hash_differs_between_all_fixture_airfoils() -> None:
    doc = load(FIXTURES[PROJECT])
    hashes = {canonical_hash(v) for v in doc["airfoils"].values()}
    assert len(hashes) == len(doc["airfoils"])


# --------------------------------------------------------------------------------------------
# A6.4 unknown fields: add a key to every object in both fixtures
# --------------------------------------------------------------------------------------------
def _object_paths(obj: object, path: tuple = ()) -> Iterator[tuple]:
    if isinstance(obj, dict):
        yield path
        for k, v in obj.items():
            yield from _object_paths(v, (*path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _object_paths(v, (*path, i))


def _get(obj: object, path: tuple) -> object:
    for p in path:
        obj = obj[p]  # type: ignore[index]
    return obj


def _is_map_of_ids(schema: str, path: tuple) -> bool:
    """Objects keyed by user ids: an extra key is a new entry, tested separately below."""
    return schema == PROJECT and path in {("airfoils",), ("conditions",), ("studies",),
                                          ("experiments",)}  # fmt: skip


# Objects documented as free-form (contract docs / schema descriptions): an extra key is
# legitimately accepted there.
FREE_FORM = {
    (PROJECT, ("studies", "polar1", "settings")),
    (PROJECT, ("airfoils", "coords", "generator", "params", "normalisation")),
    (POLAR, ("provenance", "settings")),  # section-polar.md: solver settings in the cache key
}


@pytest.mark.parametrize("schema", sorted(FIXTURES))
def test_A6_4_unknown_key_rejected_in_every_object(schema: str) -> None:
    doc = load(FIXTURES[schema])
    accepted = set()
    n = 0
    for path in _object_paths(doc):
        if _is_map_of_ids(schema, path):
            continue
        d = copy.deepcopy(doc)
        _get(d, path)["zz_unknown_field"] = 1  # type: ignore[index]
        n += 1
        if validator(schema).is_valid(d):
            accepted.add((schema, path))
    assert n == {PROJECT: 77, POLAR: 11}[schema], n
    assert accepted == {fp for fp in FREE_FORM if fp[0] == schema}, sorted(accepted)


def test_A6_4_invalid_ids_rejected() -> None:
    doc = load(FIXTURES[PROJECT])
    for bad in ("", "-x", "a b", "x" * 65, "ä"):
        d = copy.deepcopy(doc)
        d["airfoils"][bad] = d["airfoils"]["n2412"]
        assert not validator(PROJECT).is_valid(d), bad


# --------------------------------------------------------------------------------------------
# A6.5 non-finite numbers
# --------------------------------------------------------------------------------------------
def _number_paths(obj: object, path: tuple = ()) -> Iterator[tuple]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _number_paths(v, (*path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _number_paths(v, (*path, i))
    elif isinstance(obj, float) or (isinstance(obj, int) and not isinstance(obj, bool)):
        yield path


def _nonfinite_acceptance(schema: str) -> tuple[int, int]:
    doc = load(FIXTURES[schema])
    accepted = total = 0
    for path in _number_paths(doc):
        for bad in (math.nan, math.inf, -math.inf):
            d = copy.deepcopy(doc)
            *head, last = path
            _get(d, tuple(head))[last] = bad  # type: ignore[index]
            total += 1
            accepted += validator(schema).is_valid(d)
    return accepted, total


# Measured, recorded: how many (number slot x {NaN, +inf, -inf}) substitutions validate.
NONFINITE_RECORDED: dict[str, tuple[int, int]] = {
    "airfoil_project-1.schema.json": (284, 342),
    "section_polar-1.schema.json": (169, 177),
}


@pytest.mark.parametrize("schema", sorted(FIXTURES))
def test_A6_5_nonfinite_acceptance_recorded(schema: str) -> None:
    assert _nonfinite_acceptance(schema) == NONFINITE_RECORDED[schema]


@pytest.mark.xfail(
    strict=True,
    reason="VD-03: the schemas accept NaN and +/-Infinity (Python json reads and writes them "
    "by default) in numeric fields, e.g. cl_i, which then reach the generators",
)
@pytest.mark.parametrize("schema", sorted(FIXTURES))
def test_A6_5_nonfinite_numbers_rejected(schema: str) -> None:
    assert _nonfinite_acceptance(schema)[0] == 0


def test_A6_5_python_json_round_trips_nan_silently() -> None:
    """Why A6.5 matters: the stdlib writes and reads NaN without complaint unless
    allow_nan=False, and the canonical hash form in section-polar.md does not set it."""
    text = json.dumps({"cl_i": math.nan})
    assert text == '{"cl_i": NaN}'
    assert math.isnan(json.loads(text)["cl_i"])
    with pytest.raises(ValueError):
        json.dumps({"cl_i": math.nan}, allow_nan=False)


# --------------------------------------------------------------------------------------------
# A6.6 units
# --------------------------------------------------------------------------------------------
def test_A6_6_angles_documented_and_plausible_in_radians() -> None:
    polar = ALL[POLAR]
    assert "rad" in json.dumps(polar)
    assert "angles in radians" in ALL[DEF]["description"]
    doc = load(FIXTURES[POLAR])
    assert max(abs(a) for a in doc["axes"]["alpha"]) <= math.pi / 2
    proj = load(FIXTURES[PROJECT])
    for c in proj["conditions"].values():
        a = c["alpha"]
        vals = [a["start"], a["stop"]] if isinstance(a, dict) else a
        assert max(abs(v) for v in vals) <= math.pi / 2
    flap = next(e for e in proj["airfoils"]["n16_212"]["edits"] if e["op"] == "deflect_flap")
    assert abs(flap["delta"]) <= math.pi / 2
    te = next(c for c in proj["airfoils"]["cst8"]["constraints"] if c["kind"] == "te_angle")
    assert 0 < te["min"] < math.pi
    assert (
        "Coordinates are in chord units (x/c, y/c), and angles are in radians"
        in (ROOT / "docs" / "contracts" / "airfoil-project.md").read_text()
    )


# --------------------------------------------------------------------------------------------
# A6.7 write paths
# --------------------------------------------------------------------------------------------
WRITE_PATTERNS = re.compile(
    r"open\([^)]*['\"][wax]b?['\"]|\.write_text\(|\.write_bytes\(|np\.save|savetxt|to_csv|"
    r"json\.dump\(|shutil\.|os\.remove|unlink\(|mkdir\("
)


def test_A6_7_no_write_calls_in_airfoil_package() -> None:
    hits = []
    for f in sorted((ROOT / "python" / "aeroforge" / "airfoil").rglob("*.py")):
        for i, line in enumerate(f.read_text().splitlines(), 1):
            if WRITE_PATTERNS.search(line):
                hits.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()}")
    assert hits == []


GEN_SCRIPT = """
import numpy as np
from aeroforge.airfoil import naca6 as n6
from aeroforge.airfoil.families import naca_modified as nm
n6.naca6('64-212'); n6.naca6('65A010'); nm.naca_modified('0012-64'); nm.naca_modified('16-212')
nm.naca5_reflexed_section('23112'); n6.SIX_A_SWITCH_X
"""


def _snapshot(d: Path) -> set[str]:
    return {str(p.relative_to(d)) for p in d.rglob("*")}


def test_A6_7_generators_write_nothing(tmp_path: Path) -> None:
    def status() -> str:
        return subprocess.run(
            ["git", "status", "--porcelain", "--ignored", "--untracked-files=all"],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip

    before = status()
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run([sys.executable, "-c", GEN_SCRIPT], cwd=tmp_path, env=env, check=True)
    assert _snapshot(tmp_path) == set()
    assert status() == before
