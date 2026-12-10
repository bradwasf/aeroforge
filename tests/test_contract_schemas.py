"""Round-trip and validation tests of the T22-02 draft contract schemas.

Schemas: docs/contracts/schemas/*.schema.json (contract text: docs/contracts/section-polar.md and
the airfoil-project section of the same directory). Fixtures: tests/fixtures/contracts/. The
semantic rules that JSON Schema cannot express (array lengths, null <-> failed state, ordered
axes, definition hash) are checked by :func:`section_polar_semantic_errors`.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import math
from collections.abc import Callable
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "docs" / "contracts" / "schemas"
FIX = Path(__file__).parent / "fixtures" / "contracts"


def _schema(name: str) -> dict:
    return json.loads((SCHEMAS / name).read_text())


ALL = {p.name: json.loads(p.read_text()) for p in sorted(SCHEMAS.glob("*.schema.json"))}
REGISTRY = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in ALL.values())


def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(ALL[name], registry=REGISTRY)


def canonical_hash(obj: object) -> str:
    """SHA-256 of canonical JSON: sorted keys, no whitespace, UTF-8, finite (section-polar.md)."""
    text = json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def section_polar_semantic_errors(doc: dict) -> list[str]:
    errors = []
    axes = doc["axes"]
    n = len(axes["alpha"]) * len(axes["reynolds"]) * len(axes["mach"])
    for name, ax in axes.items():
        if any(b <= a for a, b in itertools.pairwise(ax)):
            errors.append(f"axis {name} not strictly increasing")
    arrays = {k: doc[k] for k in ("cl", "cd", "cm", "state")}
    if "regime" in doc:
        arrays["regime"] = doc["regime"]
    for q in ("cl", "cd", "cm"):
        for k, v in doc["accuracy"][q].items():
            arrays[f"accuracy.{q}.{k}"] = v
    for k, v in arrays.items():
        if len(v) != n:
            errors.append(f"{k} has {len(v)} entries, expected {n}")
    if errors:
        return errors
    for i, st in enumerate(doc["state"]):
        missing = any(doc[q][i] is None for q in ("cl", "cd", "cm"))
        if st in ("failed", "not_run") and not missing:
            errors.append(f"point {i}: state {st} but values present")
        if missing and st not in ("failed", "not_run"):
            errors.append(f"point {i}: null value with state {st}")
    for name, (lo, hi) in doc["validity"].items():
        if lo > hi:
            errors.append(f"validity.{name} lower bound above upper")
    return errors


@pytest.mark.parametrize("name", sorted(ALL))
def test_schemas_are_valid_draft_2020_12(name: str) -> None:
    Draft202012Validator.check_schema(ALL[name])
    assert ALL[name]["$id"].endswith(name)


@pytest.mark.parametrize(
    ("schema", "fixture"),
    [
        ("section_polar-1.schema.json", "section_polar_valid.json"),
        ("airfoil_project-1.schema.json", "airfoil_project_valid.json"),
    ],
)
def test_fixture_validates_and_round_trips(schema: str, fixture: str) -> None:
    text = (FIX / fixture).read_text()
    doc = json.loads(text)
    validator(schema).validate(doc)
    again = json.loads(json.dumps(doc))
    assert again == doc
    validator(schema).validate(again)
    assert canonical_hash(again) == canonical_hash(doc)


def test_section_polar_semantics_and_definition_hash() -> None:
    polar = json.loads((FIX / "section_polar_valid.json").read_text())
    project = json.loads((FIX / "airfoil_project_valid.json").read_text())
    assert section_polar_semantic_errors(polar) == []
    assert polar["airfoil"]["definition_hash"] == canonical_hash(project["airfoils"]["n2412"])
    bad = copy.deepcopy(polar)
    bad["cd"] = bad["cd"][:-1]
    bad["axes"]["alpha"][1] = bad["axes"]["alpha"][0]
    errs = section_polar_semantic_errors(bad)
    assert any("cd has 7 entries" in e for e in errs)
    assert any("not strictly increasing" in e for e in errs)
    bad = copy.deepcopy(polar)
    bad["cl"][2], bad["cd"][2], bad["cm"][2] = 0.5, 0.01, -0.05  # values at a failed point
    bad["cl"][0] = None  # gap at a converged point
    bad["validity"]["mach"] = [0.1, 0.0]
    errs = section_polar_semantic_errors(bad)
    assert any("state failed but values present" in e for e in errs)
    assert any("null value with state converged" in e for e in errs)
    assert any("validity.mach" in e for e in errs)


def test_every_implemented_generator_family_is_in_the_schema() -> None:
    families = set(
        ALL["airfoil_definition-1.schema.json"]["$defs"]["generator"]["properties"]["family"][
            "enum"
        ]
    )
    implemented = {
        "naca6",
        "naca6a",
        "naca4_modified",
        "naca16",
        "naca5_reflexed",
        "cst",
        "parsec",
        "bspline",
    }
    assert implemented <= families
    project = json.loads((FIX / "airfoil_project_valid.json").read_text())
    used = {a["generator"]["family"] for a in project["airfoils"].values()}
    assert used == families  # the fixture exercises every family


Mutation = Callable[[dict], None]


def _set(path: str, value: object) -> Mutation:
    def apply(doc: dict) -> None:
        *head, last = path.split(".")
        node = doc
        for key in head:
            node = node[int(key)] if isinstance(node, list) else node[key]
        if isinstance(node, list):
            node[int(last)] = value
        else:
            node[last] = value

    return apply


def _delete(path: str) -> Mutation:
    def apply(doc: dict) -> None:
        *head, last = path.split(".")
        node = doc
        for key in head:
            node = node[int(key)] if isinstance(node, list) else node[key]
        del node[last]

    return apply


POLAR_MUTATIONS = {
    "wrong schema id": _set("schema", "aeroforge.section_polar/2"),
    "missing provenance": _delete("provenance"),
    "bad state": _set("state.0", "ok"),
    "string value": _set("cl.0", "0.1"),
    "bad hash": _set("airfoil.definition_hash", "abc"),
    "negative Re": _set("axes.reynolds.0", -1.0),
    "xtr above 1": _set("transition.xtr_upper", 1.5),
    "extra key": _set("extra", 1),
    "validity triple": _set("validity.alpha", [0.0, 1.0, 2.0]),
    "bad validity tag": _set("accuracy.cl.validity.0", "ok"),
}

PROJECT_MUTATIONS = {
    "unknown family": _set("airfoils.n2412.generator.family", "naca7"),
    "naca4 missing t": _delete("airfoils.n2412.generator.params.t"),
    "naca4 extra param": _set("airfoils.n2412.generator.params.q", 1),
    "naca6 bad series": _set("airfoils.n64_212.generator.params.series", "62"),
    "6A series on naca6": _set("airfoils.n64_212.generator.params.series", "64A"),
    "reflexed simple designation": _set("airfoils.n23112.generator.params.designation", "23012"),
    "cst missing lower": _delete("airfoils.cst8.generator.params.lower"),
    "parsec crest at 1": _set("airfoils.parsec1.generator.params.upper.x_crest", 1.0),
    "unknown edit": _set("airfoils.n2412.edits.0.op", "twist"),
    "te gap missing blend": _delete("airfoils.n2412.edits.0.blend"),
    "edit extra field": _set("airfoils.n2412.edits.0.factor", 2.0),
    "constraint without bound": _delete("airfoils.n2412.constraints.0.min"),
    "thickness_at without x": _delete("airfoils.n2412.constraints.0.x"),
    "database without dataset": _set("airfoils.coords.provenance.dataset", None),
    "bad provenance kind": _set("airfoils.n2412.provenance.kind", "copied"),
    "bad id": _set("conditions", {"bad id!": {"reynolds": [1e6], "mach": [0], "alpha": [0]}}),
    "zero alpha step": _set("conditions.re3m.alpha.step", 0.0),
    "unknown solver": _set("studies.polar1.solver", "fluent"),
    # non-finite numbers (VD-03), including inside free-form objects
    "NaN cl_i": _set("airfoils.n16_212.generator.params.cl_i", float("nan")),
    "Infinity t": _set("airfoils.n64a210.generator.params.t", float("inf")),
    "-Infinity weight": _set("airfoils.cst8.generator.params.lower.0", float("-inf")),
    "NaN in free-form settings": _set("studies.polar1.settings", {"npan": float("nan")}),
    "Infinity in normalisation": _set(
        "airfoils.coords.generator.params.normalisation", {"scale": [1.0, float("inf")]}
    ),
    # parameter domains matched to the generators (VD-04, VD-08)
    "le_index between 8 and 9": _set("airfoils.n0012_64.generator.params.le_index", 8.5),
    "x_max off the d1 table": _set("airfoils.n0012_64.generator.params.x_max", 0.35),
    "reflexed thickness 00": _set("airfoils.n23112.generator.params.designation", "23100"),
    "reflexed thickness 45": _set("airfoils.n23112.generator.params.designation", "23145"),
    "bspline degree too high": _set(
        "airfoils.bs1.generator.params.upper", {"control": [0, 0.05, 0], "degree": 3}
    ),
    # round 2 (VD-14, VD-15): PARSEC outer bounds and the 16-series design-lift bound, one ulp out
    "naca16 cl_i above 1.5": _set("airfoils.n16_212.generator.params.cl_i", math.nextafter(1.5, 2)),
    "naca16 cl_i below -1.5": _set(
        "airfoils.n16_212.generator.params.cl_i", math.nextafter(-1.5, -2)
    ),
    "parsec x_crest below 0.05": _set(
        "airfoils.parsec1.generator.params.upper.x_crest", math.nextafter(0.05, 0)
    ),
    "parsec x_crest above 0.95": _set(
        "airfoils.parsec1.generator.params.lower.x_crest", math.nextafter(0.95, 1)
    ),
    "parsec z_crest above 1": _set("airfoils.parsec1.generator.params.upper.z_crest", 1.0000001),
    "parsec z_te below -1": _set("airfoils.parsec1.generator.params.lower.z_te", -1.0000001),
    "parsec le_radius above 0.5": _set("airfoils.parsec1.generator.params.upper.le_radius", 0.5001),
    "parsec slope_te above 10": _set("airfoils.parsec1.generator.params.upper.slope_te", 10.001),
    "parsec curvature below -1000": _set(
        "airfoils.parsec1.generator.params.upper.curvature_crest", -1000.1
    ),
    "parsec z_crest 1e305 (VD-14)": _set("airfoils.parsec1.generator.params.upper.z_crest", 1e305),
}


@pytest.mark.parametrize("mutation", sorted(POLAR_MUTATIONS))
def test_invalid_section_polar_rejected(mutation: str) -> None:
    doc = json.loads((FIX / "section_polar_valid.json").read_text())
    POLAR_MUTATIONS[mutation](doc)
    assert not validator("section_polar-1.schema.json").is_valid(doc)


def test_finite_guard_accepts_large_finite_numbers_and_domain_edges() -> None:
    """The VD-03 guard rejects only non-finite numbers; the VD-08 domains keep valid edges."""
    doc = json.loads((FIX / "airfoil_project_valid.json").read_text())
    doc["studies"]["polar1"]["settings"] = {"big": 1.7976931348623157e308, "neg": -1e300}
    p = doc["airfoils"]["n0012_64"]["generator"]["params"]
    p.update({"le_index": 9, "x_max": 0.65, "d1": 0.9})
    doc["airfoils"]["n23112"]["generator"]["params"]["designation"] = "23139"
    doc["airfoils"]["bs1"]["generator"]["params"]["lower"] = {"control": [0, -0.01], "degree": 1}
    validator("airfoil_project-1.schema.json").validate(doc)
    p.update({"le_index": 8, "x_max": 0.6})
    del p["d1"]
    validator("airfoil_project-1.schema.json").validate(doc)
    # round 2 bounds (VD-14, VD-15): both edges are valid
    doc["airfoils"]["n16_212"]["generator"]["params"]["cl_i"] = -1.5
    doc["airfoils"]["parsec1"]["generator"]["params"]["upper"].update(
        {
            "x_crest": 0.05,
            "z_crest": 1.0,
            "curvature_crest": -1000,
            "z_te": -1.0,
            "slope_te": 10.0,
            "le_radius": 0.5,
        }
    )
    doc["airfoils"]["parsec1"]["generator"]["params"]["lower"]["x_crest"] = 0.95
    validator("airfoil_project-1.schema.json").validate(doc)
    doc["airfoils"]["n16_212"]["generator"]["params"]["cl_i"] = 1.5
    validator("airfoil_project-1.schema.json").validate(doc)
    polar = json.loads((FIX / "section_polar_valid.json").read_text())
    polar["provenance"]["settings"] = {"tol": 1e-300}
    validator("section_polar-1.schema.json").validate(polar)
    polar["provenance"]["settings"] = {"tol": [float("nan")]}
    assert not validator("section_polar-1.schema.json").is_valid(polar)


def test_canonical_json_refuses_non_finite_numbers() -> None:
    with pytest.raises(ValueError):
        canonical_hash({"cl_i": float("nan")})

    def reject(token: str) -> float:
        raise ValueError(f"non-finite number {token} in JSON")

    with pytest.raises(ValueError, match="NaN"):
        json.loads('{"cl_i": NaN}', parse_constant=reject)


@pytest.mark.parametrize("mutation", sorted(PROJECT_MUTATIONS))
def test_invalid_airfoil_project_rejected(mutation: str) -> None:
    doc = json.loads((FIX / "airfoil_project_valid.json").read_text())
    PROJECT_MUTATIONS[mutation](doc)
    assert not validator("airfoil_project-1.schema.json").is_valid(doc)
