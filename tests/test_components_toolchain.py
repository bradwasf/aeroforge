"""Toolchain source artifacts (GCC runtime source of statically linked GPL binaries, design §7)."""

from __future__ import annotations

import copy
import socket
import tarfile
from pathlib import Path

import pytest
from components_helpers import HOST, HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.bundle import export_bundle, import_bundle
from aeroforge.components.errors import ManifestError
from aeroforge.components.model import Manifest

GPL = {"expression": "GPL-2.0-or-later"}


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _publisher(tmp: Path) -> Publisher:
    pub = Publisher(tmp)
    # Two GPL solvers built with the same toolchain share one toolchain source artifact.
    pub.add_solver("solvera", with_source=True, toolchain_source="gcc-9.9.9", licence=GPL)
    pub.add_solver("solverb", with_source=True, toolchain_source="gcc-9.9.9", licence=GPL)
    pub.publish(1)
    return pub


def test_install_caches_component_source_but_not_toolchain_source(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = _publisher(tmp_path)
    tc_name = f"gcc-9.9.9-{HOST.os}-{HOST.arch}.tar.xz"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("solvera")
        cached = {p.name for p in m.store.artifacts.glob("*/*")}
        assert "solvera-1.2.0-r1-source.tar.xz" in cached
        assert tc_name not in cached  # ~100 MB in reality: published and exported, not cached
        assert not any(tc_name in r["path"] for r in srv.requests)
        # fetch_source returns the platform-independent and this host's toolchain source
        names = sorted(p.name for p in m.fetch_source("solvera"))
        assert names == sorted([tc_name, "solvera-1.2.0-r1-source.tar.xz"])


def test_export_includes_shared_toolchain_source_once_and_imports_offline(tmp_path: Path,
                                                                           ca: ThrowawayCA) -> None:
    pub = _publisher(tmp_path)
    tc_name = f"gcc-9.9.9-{HOST.os}-{HOST.arch}.tar.xz"
    bundle = tmp_path / "b.tar"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("solvera")
        m.install("solverb")
        rep = export_bundle(m, bundle, ["solvera", "solverb"])  # fetches the toolchain source
    names = tarfile.open(bundle).getnames()
    assert names.count(f"artifacts/{tc_name}") == 1  # shared artifact stored once
    assert names.count(f"artifacts/{tc_name}.minisig") == 1
    assert sum(c["artifact"] == tc_name for c in rep["contents"]) == 2  # listed per component
    orig = socket.socket.connect

    def refuse(*a: object, **k: object) -> None:
        raise OSError("network disabled for this test")

    socket.socket.connect = refuse  # type: ignore[method-assign]
    try:
        m2 = pub.manager(tmp_path / "airgapped")
        import_bundle(m2, bundle)
        assert {p.name for p in m2.fetch_source("solverb")} == {tc_name, "solverb-1.2.0-r1-source.tar.xz"}
    finally:
        socket.socket.connect = orig  # type: ignore[method-assign]


def test_toolchain_flag_only_on_source_artifacts(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    m = pub.add_solver("solvera", with_source=True, toolchain_source="gcc-9.9.9", licence=GPL)
    Manifest.parse(m)
    bad = copy.deepcopy(m)
    bad["artifacts"][0]["toolchain"] = True  # the payload
    with pytest.raises(ManifestError, match="toolchain"):
        Manifest.parse(bad)
    bad = copy.deepcopy(m)
    next(a for a in bad["artifacts"] if a.get("toolchain"))["toolchain"] = "yes"
    with pytest.raises(ManifestError, match="toolchain"):
        Manifest.parse(bad)


def test_schema_agrees_on_toolchain_flag(tmp_path: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema", reason="dev dependency (uv sync --all-groups)")
    import json

    schema = json.loads((Path(__file__).parents[1] / "schemas" / "component-manifest.schema.json").read_text())
    v = jsonschema.Draft202012Validator(schema)
    pub = Publisher(tmp_path)
    m = pub.add_solver("solvera", with_source=True, toolchain_source="gcc-9.9.9", licence=GPL)
    assert not list(v.iter_errors(m))
    bad = copy.deepcopy(m)
    bad["artifacts"][0]["toolchain"] = True
    assert list(v.iter_errors(bad))
