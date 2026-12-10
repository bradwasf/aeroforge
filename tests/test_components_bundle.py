"""Offline bundles: export, offline import, tamper and traversal rejection (design §9)."""

from __future__ import annotations

import datetime as dt
import io
import socket
import subprocess
import tarfile
from pathlib import Path

import pytest
from aeroforge.components import find_executable
from aeroforge.components.bundle import export_bundle, import_bundle
from aeroforge.components.errors import (
    ExpiredIndexError,
    RollbackError,
    SignatureError,
    UnsafeArchiveError,
    VerificationError,
)

from tests.components_helpers import HttpsServer, Publisher, ThrowawayCA, read_json


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _online_store(tmp: Path, pub: Publisher, ca: ThrowawayCA, ids: list[str]) -> Path:
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp / "online", srv, ca)
        m.refresh()
        for cid in ids:
            m.install(cid)
        bundle = tmp / "offline.tar"
        rep = export_bundle(m, bundle, ids)
    assert rep["source"] == pub.source
    return bundle


class _NoNetwork:
    """Make any socket connection attempt fail loudly during an 'offline' operation."""

    def __enter__(self) -> None:
        self._orig = socket.socket.connect

        def refuse(*a: object, **k: object) -> None:
            raise OSError("network disabled for this test")

        socket.socket.connect = refuse  # type: ignore[method-assign]

    def __exit__(self, *exc: object) -> None:
        socket.socket.connect = self._orig  # type: ignore[method-assign]


def test_offline_install_from_bundle(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_dataset("basedata")
    pub.add_solver("fakesolver", with_source=True,
                   licence={"expression": "GPL-2.0-or-later"},
                   dependencies=[{"id": "basedata", "versions": "*"}])
    pub.publish(1)
    bundle = _online_store(tmp_path, pub, ca, ["fakesolver"])
    names = tarfile.open(bundle).getnames()
    assert "index.json" in names and "index.json.minisig" in names
    assert any(n.endswith("-source.tar.xz") for n in names)  # GPL source always travels along
    assert any("basedata" in n for n in names)  # dependency included
    with _NoNetwork():
        m = pub.manager(tmp_path / "airgapped")
        rep = import_bundle(m, bundle)
        assert sorted(rep["installed"]) == ["basedata 1.0.0 (rev 1)", "fakesolver 1.2.0 (rev 1)"]
        exe = find_executable("fakesolver", manager=m)
        out = subprocess.run([str(exe)], input="", capture_output=True, text=True, check=True)
        assert "FAKESOLVER" in out.stdout
        assert all(r.status == "ok" for r in m.verify())
        assert {r["origin"] for r in m.installed()} == {"bundle"}
        # the source artifact is available offline for GPL compliance
        src = m.fetch_source("fakesolver")
        assert src[0].name.endswith("-source.tar.xz")
        # remove + reinstall works offline from the verified artifact cache
        m.remove("fakesolver")
        m.install("fakesolver")


def test_bundle_with_tampered_artifact_refused(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    bundle = _online_store(tmp_path, pub, ca, ["fakesolver"])
    bad = tmp_path / "bad.tar"
    with tarfile.open(bundle) as src, tarfile.open(bad, "w") as dst:
        for mem in src.getmembers():
            data = src.extractfile(mem).read() if mem.isfile() else None  # type: ignore[union-attr]
            if mem.name.startswith("artifacts/") and mem.name.endswith(".tar.xz"):
                data = bytes(data[:-1]) + bytes([data[-1] ^ 1])  # type: ignore[index]
            dst.addfile(mem, io.BytesIO(data) if data is not None else None)
    m = pub.manager(tmp_path / "victim")
    with pytest.raises(VerificationError, match="hash or size"):
        import_bundle(m, bad)
    assert m.installed() == []
    assert not list((tmp_path / "victim" / "txn").iterdir())


def test_bundle_with_forged_index_refused(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    bundle = _online_store(tmp_path, pub, ca, ["fakesolver"])
    bad = tmp_path / "bad.tar"
    with tarfile.open(bundle) as src, tarfile.open(bad, "w") as dst:
        for mem in src.getmembers():
            data = src.extractfile(mem).read()  # type: ignore[union-attr]
            if mem.name == "index.json":
                data = data.replace(b'"expires": "', b'"expires": "2', 0)
                data = data.replace(b'"Test fakesolver"', b'"Evil fakesolver"')
                mem.size = len(data)
            dst.addfile(mem, io.BytesIO(data))
    with pytest.raises(SignatureError):
        import_bundle(pub.manager(tmp_path / "victim"), bad)


@pytest.mark.parametrize("evil", ["../../escape.txt", "/tmp/abs.txt", "artifacts/../../x",
                                  "C:/evil.txt"])
def test_bundle_path_traversal_refused(tmp_path: Path, evil: str) -> None:
    pub = Publisher(tmp_path)
    bad = tmp_path / "evil.tar"
    with tarfile.open(bad, "w") as tf:
        ti = tarfile.TarInfo(evil)
        ti.size = 4
        tf.addfile(ti, io.BytesIO(b"evil"))
    with pytest.raises(UnsafeArchiveError):
        import_bundle(pub.manager(tmp_path / "victim"), bad)
    assert not (tmp_path / "escape.txt").exists()


def test_bundle_symlink_member_refused(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    bad = tmp_path / "evil.tar"
    with tarfile.open(bad, "w") as tf:
        ti = tarfile.TarInfo("index.json")
        ti.type = tarfile.SYMTYPE
        ti.linkname = "/etc/passwd"
        tf.addfile(ti)
    with pytest.raises(UnsafeArchiveError):
        import_bundle(pub.manager(tmp_path / "victim"), bad)


def test_older_bundle_refused_after_newer_index(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    old_bundle = _online_store(tmp_path, pub, ca, ["fakesolver"])
    pub.publish(2)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "client", srv, ca)
        m.refresh()
    with pytest.raises(RollbackError, match="older"):
        import_bundle(m, old_bundle)


def test_expired_bundle_needs_explicit_override(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1, issued=dt.datetime.now(dt.UTC) - dt.timedelta(days=9), expires_days=10)
    bundle = _online_store(tmp_path, pub, ca, ["fakesolver"])
    # the client's clock is 30 days later: the index has expired
    later = dt.datetime.now(dt.UTC) + dt.timedelta(days=30)
    m = pub.manager(tmp_path / "airgapped", now=lambda: later)
    with pytest.raises(ExpiredIndexError, match="--allow-expired"):
        import_bundle(m, bundle)
    rep = import_bundle(m, bundle, allow_expired=True)
    assert rep["installed"]
    rec = m.installed()[0]
    assert rec["allow_expired"] is True
    from aeroforge.components.lockfile import component_provenance, resolve

    assert component_provenance(resolve(m, "fakesolver"))["allow_expired"] is True


def test_upstream_only_never_exported(tmp_path: Path, ca: ThrowawayCA) -> None:
    from aeroforge.components.publish import artifact_entry

    from tests.components_helpers import base_manifest

    up = tmp_path / "upstream"
    up.mkdir()
    (up / "u.dat").write_bytes(b"upstream data\n")
    with HttpsServer(up, ca) as upsrv:
        pub = Publisher(tmp_path)
        pub.add_solver()
        art = artifact_entry(up / "u.dat", role="payload", platform="any", fmt="file",
                             installed_size=14, url=upsrv.url + "u.dat", upstream=True)
        pub.manifests.append(base_manifest("updata", "1.0.0", 1, "dataset", artifacts=[art],
                                           licence={"redistribution": "upstream-only"}))
        pub.publish(1)
        with HttpsServer(pub.out, ca) as srv:
            m = pub.manager(tmp_path / "s", srv, ca)
            m.refresh()
            m.install("fakesolver")
            m.install("updata", from_upstream=True)
            rep = export_bundle(m, tmp_path / "b.tar", ["fakesolver", "updata"])
    assert not any(c["artifact"] == "u.dat" for c in rep["contents"])
    assert any("upstream-only" in e for e in rep["excluded"])
    toc = read_json_from_tar(tmp_path / "b.tar")
    assert toc["excluded"]


def read_json_from_tar(path: Path) -> dict:
    import json

    with tarfile.open(path) as tf:
        return json.loads(tf.extractfile("bundle.json").read())  # type: ignore[union-attr]


def test_bundle_toc_is_not_trusted(tmp_path: Path, ca: ThrowawayCA) -> None:
    """bundle.json is informational: a lying table of contents changes nothing."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    bundle = _online_store(tmp_path, pub, ca, ["fakesolver"])
    lied = tmp_path / "lied.tar"
    with tarfile.open(bundle) as src, tarfile.open(lied, "w") as dst:
        for mem in src.getmembers():
            data = src.extractfile(mem).read()  # type: ignore[union-attr]
            if mem.name == "bundle.json":
                data = b'{"contents": [{"id": "evil", "sha256": "00"}]}'
                mem.size = len(data)
            dst.addfile(mem, io.BytesIO(data))
    m = pub.manager(tmp_path / "c")
    rep = import_bundle(m, lied)
    assert rep["installed"] == ["fakesolver 1.2.0 (rev 1)"]
    assert read_json(tmp_path / "c" / "trust" / "index-state.json")[pub.source]["version"] == 1
