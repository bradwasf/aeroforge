"""The JSON Schemas under schemas/ and the code validators accept and reject the same documents."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from aeroforge.components.errors import ManifestError
from aeroforge.components.keysets import Keyset
from aeroforge.components.model import Index, Manifest
from aeroforge.components.signing import generate_keypair
from referencing import Registry, Resource

from tests.components_helpers import Publisher, base_manifest

SCHEMAS = Path(__file__).resolve().parent.parent / "schemas"


def _schema(name: str) -> dict[str, Any]:
    return json.loads((SCHEMAS / f"{name}.schema.json").read_text())


def _validator(name: str) -> jsonschema.Draft202012Validator:
    reg = Registry()
    for f in SCHEMAS.glob("component-*.schema.json"):
        doc = json.loads(f.read_text())
        reg = reg.with_resource(f.name, Resource.from_contents(doc))
        reg = reg.with_resource(doc["$id"], Resource.from_contents(doc))
    s = _schema(name)
    jsonschema.Draft202012Validator.check_schema(s)
    return jsonschema.Draft202012Validator(s, registry=reg)


@pytest.fixture(scope="module")
def docs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    pub = Publisher(tmp_path_factory.mktemp("schema"))
    pub.add_solver(with_source=True, licence={"expression": "GPL-2.0-or-later"})
    pub.add_dataset()
    pub.add_wheelset()
    pub.manifests.append(base_manifest(
        "exttool", "1.0.0", 1, "external",
        detect={"executable": "exttool", "version_regex": "v(\\S+)"},
        guidance={"default": ["install it"]}))
    raw = pub.publish(3, revoked=[{"id": "testdata", "version": "1.0.0", "revision": 1,
                                   "reason": "test"}])
    return {"index": json.loads(raw), "keyset": json.loads(pub.keyset_raw)}


def test_schemas_accept_generated_documents(docs: dict[str, Any]) -> None:
    _validator("component-index").validate(docs["index"])
    for m in docs["index"]["components"]:
        _validator("component-manifest").validate(m)
        Manifest.parse(m)
    _validator("component-keyset").validate(docs["keyset"])
    Keyset.parse(json.dumps(docs["keyset"]).encode())


MUTATIONS = [
    ("bad id", lambda m: m.update(id="Bad_ID")),
    ("bad semver", lambda m: m.update(version="1.0")),
    ("revision 0", lambda m: m.update(revision=0)),
    ("unknown kind", lambda m: m.update(kind="plugin")),
    ("unknown field", lambda m: m.update(extra=1)),
    ("bad validation status", lambda m: m.update(validation_status="validated")),
    ("bad verdict", lambda m: m["licence"].update(verdict="ok")),
    ("missing licence evidence", lambda m: m["licence"].pop("evidence")),
    ("acceptance without terms", lambda m: m["licence"].update(requires_acceptance=True)),
    ("http artifact url", lambda m: m["artifacts"][0].update(url="http://x.invalid/a.tar.xz")),
    ("bad artifact sha", lambda m: m["artifacts"][0].update(sha256="ABC")),
    ("missing signature", lambda m: m["artifacts"][0].pop("signature")),
    ("payload tar without tree digest", lambda m: m["artifacts"][0].pop("tree_sha256")),
    ("bad platform os", lambda m: m["artifacts"][0].update(platform={"os": "beos", "arch": "x86_64"})),
    ("executable escapes", lambda m: m["entry_points"]["executables"].update(fakesolver="../bin/x")),
    ("executable windows abs", lambda m: m["entry_points"]["executables"].update(fakesolver="C:\\x.exe")),
    ("bad built_at", lambda m: m["provenance"].update(built_at="2026-12-10")),
    ("upstream url http", lambda m: m["upstream"].update(url="http://x.invalid")),
]

CROSS_FIELD = [
    ("GPL binary without source", lambda m: m.update(artifacts=[a for a in m["artifacts"] if a["role"] != "source"])),
    ("duplicate artifact names", lambda m: m["artifacts"].append(copy.deepcopy(m["artifacts"][0]))),
    ("binary without executables", lambda m: m.update(entry_points={})),
    ("no payload", lambda m: m.update(artifacts=[a for a in m["artifacts"] if a["role"] != "payload"])),
    ("upstream artifact in redistributable component",
     lambda m: m["artifacts"][0].update(upstream=True, url="https://x.invalid/a") or m["artifacts"][0].pop("signature")),
]


@pytest.mark.parametrize("label,mutate", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_schema_and_code_reject_the_same(docs: dict[str, Any], label: str, mutate: Any) -> None:
    m = copy.deepcopy(docs["index"]["components"][0])
    mutate(m)
    assert not _validator("component-manifest").is_valid(m), f"schema accepted: {label}"
    with pytest.raises(ManifestError):
        Manifest.parse(m)


@pytest.mark.parametrize("label,mutate", CROSS_FIELD, ids=[m[0] for m in CROSS_FIELD])
def test_cross_field_rules_enforced_in_code(docs: dict[str, Any], label: str, mutate: Any) -> None:
    m = copy.deepcopy(docs["index"]["components"][0])
    mutate(m)
    with pytest.raises(ManifestError):
        Manifest.parse(m)


def test_index_level_rules(docs: dict[str, Any]) -> None:
    good = docs["index"]
    for mutate in (lambda d: d.update(format="other"), lambda d: d.update(spec_version=2),
                   lambda d: d.update(version=0), lambda d: d.update(expires=d["issued"]),
                   lambda d: d["components"].append(copy.deepcopy(d["components"][0]))):
        d = copy.deepcopy(good)
        mutate(d)
        with pytest.raises(ManifestError):
            Index.parse(json.dumps(d).encode())


def test_keyset_schema_matches_code() -> None:
    k = generate_keypair()
    doc = json.loads(Keyset.build([k.public]))
    v = _validator("component-keyset")
    v.validate(doc)
    bad = copy.deepcopy(doc)
    bad["keys"][0]["public_key"] = "not-a-key"
    assert not v.is_valid(bad)
    with pytest.raises(ManifestError):
        Keyset.parse(json.dumps(bad).encode())


def test_lock_schema(tmp_path: Path) -> None:
    doc = {"format": "aeroforge.components.lock", "lock_version": 1,
           "components": {"xfoil": {"version": "6.99.0", "revision": 1, "origin": "index",
                                    "artifacts": {"macos-aarch64": "a" * 64}, "index": None}}}
    _validator("component-lock").validate(doc)
    doc["components"]["xfoil"]["origin"] = "magic"
    assert not _validator("component-lock").is_valid(doc)
