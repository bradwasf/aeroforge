"""Build/packaging scripts (scripts/components) and the committed catalogue (design §10, §11).

The catalogue checks run on the committed definitions (packaging/components/*.json) and measured
fragments (packaging/components/built/*.json): the manifests ``make_index.py`` would publish must
parse, match the JSON Schema, carry corresponding source for every GPL binary platform, and
record licence verdicts that the current licences/policy.toml still gives.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))

import _common  # noqa: E402
import build_solver  # noqa: E402
import build_wheelset  # noqa: E402
import make_index  # noqa: E402
import sign_test  # noqa: E402
from aeroforge.components.model import Manifest, is_copyleft  # noqa: E402
from aeroforge.components.wheels import install_wheelset  # noqa: E402

PACKAGING = ROOT / "packaging" / "components"


# ---------------------------------------------------------------------------------------------
# filter_wheel: excluded data is removed and RECORD stays valid
# ---------------------------------------------------------------------------------------------
def _hash(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _wheel(d: Path, files: dict[str, bytes]) -> Path:
    name, ver = "demo", "1.0"
    di = f"{name}-{ver}.dist-info"
    files = {**files, f"{di}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {ver}\nLicense-Expression: MIT\n".encode(),
             f"{di}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for n, data in files.items():
        w.writerow([n, _hash(data), len(data)])
    w.writerow([f"{di}/RECORD", "", ""])
    p = d / f"{name}-{ver}-py3-none-any.whl"
    with zipfile.ZipFile(p, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
        z.writestr(f"{di}/RECORD", buf.getvalue())
    return p


def test_filter_wheel_removes_paths_and_rewrites_record(tmp_path: Path) -> None:
    src = _wheel(tmp_path, {"demo/__init__.py": b"X = 1\n", "demo/db/a.dat": b"a" * 10,
                            "demo/db/b.dat": b"b" * 20, "demo/keep.csv": b"k\n"})
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    out = out_dir / src.name
    removed = build_wheelset.filter_wheel(src, out, [{"path": "demo/db/", "reason": "unlicensed"}])
    assert sorted(r["path"] for r in removed) == ["demo/db/a.dat", "demo/db/b.dat"]
    assert all(r["reason"] == "unlicensed" and len(r["sha256"]) == 64 for r in removed)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        record = z.read("demo-1.0.dist-info/RECORD").decode()
    assert not any(n.startswith("demo/db/") for n in names)
    assert "demo/db/" not in record and "demo/keep.csv" in record
    # The production installer accepts the filtered wheel (RECORD validation on).
    ws = tmp_path / "ws"
    (ws / "wheels").mkdir(parents=True)
    (ws / "wheels" / out.name).write_bytes(out.read_bytes())
    (ws / "wheelset.json").write_text(json.dumps({"format": "aeroforge.wheelset",
                                                  "python": {"implementation": "cpython", "version": "3.13"},
                                                  "wheels": [{"file": out.name, "name": "demo", "version": "1.0",
                                                              "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                                                              "size": out.stat().st_size}]}))
    install_wheelset(ws, tmp_path / "tree", max_bytes=1 << 20)
    assert (tmp_path / "tree" / "site-packages" / "demo" / "keep.csv").exists()
    assert not (tmp_path / "tree" / "site-packages" / "demo" / "db").exists()


def test_filter_wheel_fails_when_an_excluded_path_is_missing(tmp_path: Path) -> None:
    src = _wheel(tmp_path, {"demo/__init__.py": b""})
    with pytest.raises(SystemExit, match="not found"):
        build_wheelset.filter_wheel(src, tmp_path / "o.whl", [{"path": "demo/renamed_db/", "reason": "x"}])


def test_glibc_floor_from_symbol_versions() -> None:
    dump = "0 DF *UND* 0 (GLIBC_2.17) memcpy\n0 DF *UND* 0 (GLIBC_2.38) __isoc23_strtol\n0 (GLIBC_2.34) x\n"
    assert build_solver._glibc_floor(dump) == "2.38"
    assert build_solver._glibc_floor("") == "0"


def test_sign_test_refuses_directories_outside_tools_and_temp(tmp_path: Path) -> None:
    assert sign_test.allowed(tmp_path)
    assert sign_test.allowed(ROOT / ".tools" / "components-build" / "x")
    assert not sign_test.allowed(ROOT / "packaging" / "components")
    with pytest.raises(SystemExit, match="refusing"):
        sign_test.main([str(ROOT / "packaging" / "components")])


# ---------------------------------------------------------------------------------------------
# The committed catalogue
# ---------------------------------------------------------------------------------------------
def _fragments() -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = {}
    for p in sorted((PACKAGING / "built").glob("*.json")):
        f = json.loads(p.read_text())
        groups.setdefault(f"{f['component']}{'+test' if f.get('test_policy') else ''}", []).append(f)
    return groups


def test_every_definition_has_measured_fragments() -> None:
    defs = {p.stem for p in PACKAGING.glob("*.json")}
    assert defs == {"xfoil", "avl", "neuralfoil", "aeroforge-benchmarks"}
    have = {k.split("+")[0] for k in _fragments()}
    assert defs == have


@pytest.mark.parametrize("key", sorted(_fragments()))
def test_catalogue_manifest_is_valid(key: str) -> None:
    frags = _fragments()[key]
    cid = key.split("+")[0]
    m = make_index.manifest(_common.load_definition(cid), frags)
    parsed = Manifest.parse(m)
    jsonschema = pytest.importorskip("jsonschema", reason="dev dependency (uv sync --all-groups)")
    schema = json.loads((ROOT / "schemas" / "component-manifest.schema.json").read_text())
    errors = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(m)]
    assert not errors
    if parsed.kind == "solver-binary" and is_copyleft(parsed.licence["expression"]):
        payload_plats = {a.platform_tag for a in parsed.payloads()}
        toolchain_plats = {a.platform_tag for a in parsed.sources() if a.toolchain}
        assert payload_plats == toolchain_plats, "every GPL binary platform needs its toolchain source"
        assert any(a.platform_tag == "any" and not a.toolchain for a in parsed.sources())
        for f in frags:
            facts = f["provenance"]["facts"]
            assert facts["dynamic_libraries"], "linkage must be recorded"
            assert not any("gfortran" in d or "quadmath" in d for d in facts["dynamic_libraries"])
            assert "GNU release signature good" in facts["gcc_source"]["verification"]


@pytest.mark.parametrize("cid", ["xfoil", "avl", "aeroforge-benchmarks"])
def test_recorded_override_verdicts_still_hold(cid: str) -> None:
    d = _common.load_definition(cid)
    ov = d["licence"]["override"]
    now = _common.override_verdict(ov["ecosystem"], ov["name"], ov["version"])
    for f in _fragments()[cid]:
        assert (f["licence"]["verdict"], f["licence"]["expression"]) == (now["verdict"], now["expression"])
        assert now["verdict"] in ("pass", "accepted")


def test_neuralfoil_strict_verdict_and_data_exclusions() -> None:
    f = _fragments()["neuralfoil"][0]
    assert f["test_policy"] is None
    # Strict semantics (design §7): the component verdict is the worst wheel verdict.
    rank = {"pass": 0, "accepted": 1, "needs-review": 2, "violation": 3}
    worst = max((w["verdict"] for w in f["licence"]["wheels"]), key=rank.__getitem__)
    assert f["licence"]["verdict"] == worst
    # A recorded verdict may be stricter than the current policy (a later acceptance needs a
    # rebuild to take effect, which is safe), never more permissive: a wheel recorded as
    # installable must not be under a needs-review override now.
    policy = _common.la.Policy.load(_common.POLICY)
    for w in f["licence"]["wheels"]:
        o = policy.find_override("python", w["name"], w["version"])
        if w["verdict"] in ("pass", "accepted") and o is not None:
            assert o.status != "needs-review", f"{w['name']} is needs-review now: rebuild the wheel set"
    # UIUC coordinates and the other unlicensed data are removed from the AeroSandbox wheel.
    asb = next(i for i in f["provenance"]["inputs"] if i["file"].startswith("aerosandbox-"))
    assert asb["modified"] and asb["upstream"]["sha256"] != asb["sha256"]
    summary = {r["path"]: r for r in asb["removed"]}
    for ex in _common.load_definition("neuralfoil")["build"]["exclude"]["aerosandbox"]:
        assert summary[ex["path"]]["files"] >= 1, ex["path"]
    assert summary["aerosandbox/geometry/airfoil/airfoil_database/"]["files"] > 2000
    # isa_table.csv (required by `import aerosandbox`) is kept: only the sample values go
    assert summary["aerosandbox/atmosphere/isa_data/isa_sample_values.csv"]["files"] == 1
    test = _fragments().get("neuralfoil+test")
    if test:
        assert "TEST ONLY" in test[0]["test_policy"]
        assert test[0]["artifacts"][0]["name"].endswith("-testpolicy.wheelset.tar")


def test_make_index_skips_blocked_and_test_policy_fragments(tmp_path: Path) -> None:
    # Production mode: test-policy fragments are ignored and the blocked set is left out;
    # artifacts are not needed for this because nothing installable references them.
    built = tmp_path / "built"
    built.mkdir()
    for p in (PACKAGING / "built").glob("neuralfoil*.json"):
        (built / p.name).write_bytes(p.read_bytes())
    rc = make_index.main(["--built", str(built), "--out", str(tmp_path / "out"), "--version", "1",
                          "--artifacts", str(tmp_path)])
    assert rc == 0
    doc = json.loads((tmp_path / "out" / "index.json").read_text())
    assert doc["components"] == []
