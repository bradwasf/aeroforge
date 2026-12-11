"""Round-2 fixes beyond the verifier's own tests: R2-S1 (tarfile is the single source of truth
for header positions), R2-T1 (bounded, link-by-link transition fetching) and R2-F1 (the install
executes exactly the confirmed plan)."""

from __future__ import annotations

import lzma
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA
from verify_components_r2_service import _client
from verify_components_r2_store import _desync_tar, _hdr, _pad, _pax_record

from aeroforge.components.archive import MAX_META_BYTES, extract_tar
from aeroforge.components.errors import ConflictError, TrustError, UnsafeArchiveError
from aeroforge.components.keysets import MAX_KEYSET_TRANSITIONS
from aeroforge.components.manager import plan_digest
from aeroforge.components.service_api import ConfirmationBroker


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _extract(tmp: Path, raw: bytes, name: str = "a.tar") -> list[str]:
    p = tmp / name
    p.write_bytes(raw)
    (tmp / "x").mkdir()
    return extract_tar(p, tmp / "x", max_bytes=1 << 20)


# ---- R2-S1 ------------------------------------------------------------------------------------
def test_hidden_oversized_pax_header_is_refused_inside_xz_too(tmp_path: Path) -> None:
    with pytest.raises(UnsafeArchiveError, match="metadata header"):
        _extract(tmp_path, lzma.compress(_desync_tar(4 << 20)), "a.tar.xz")


def test_pax_header_at_the_limit_is_accepted_and_one_byte_more_is_refused(tmp_path: Path) -> None:
    def tar(size: int) -> bytes:
        n = size - 20
        while len(rec := _pax_record("comment", "A" * n)) != size:
            n += size - len(rec)
        return _hdr("././@PaxHeader", len(rec), b"x") + _pad(rec) + _hdr("a", 0) + b"\0" * 1024

    (tmp_path / "ok").mkdir()
    assert _extract(tmp_path / "ok", tar(MAX_META_BYTES)) == ["a"]
    (tmp_path / "big").mkdir()
    with pytest.raises(UnsafeArchiveError, match="metadata header"):
        _extract(tmp_path / "big", tar(MAX_META_BYTES + 1))


def test_metadata_header_chain_is_bounded(tmp_path: Path) -> None:
    rec = _pax_record("comment", "x")
    chain = (_hdr("././@PaxHeader", len(rec), b"x") + _pad(rec)) * 9
    with pytest.raises(UnsafeArchiveError, match="in a row"):
        _extract(tmp_path, chain + _hdr("a", 0) + b"\0" * 1024)


def test_sparse_members_are_refused(tmp_path: Path) -> None:
    with pytest.raises(UnsafeArchiveError, match="sparse"):
        _extract(tmp_path, _hdr("a", 0, b"S") + b"\0" * 1024)
    (tmp_path / "pax").mkdir()
    rec = _pax_record("GNU.sparse.map", "0,0") + _pax_record("GNU.sparse.realsize", "0")
    with pytest.raises(UnsafeArchiveError, match="sparse"):
        _extract(tmp_path / "pax", _hdr("././@PaxHeader", len(rec), b"x") + _pad(rec)
                 + _hdr("a", 0) + b"\0" * 1024)


# ---- R2-T1 ------------------------------------------------------------------------------------
def _keyset_requests(srv: HttpsServer) -> list[str]:
    return [r["path"] for r in srv.requests if "keyset-" in r["path"]]


def test_refresh_follows_a_valid_rotation_chain(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.rotate()
    pub.rotate()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        assert len(_keyset_requests(srv)) == 4
    assert m.trusted_keyset().version == 3


def test_refresh_stops_at_the_first_bad_link(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.rotate()
    pub.rotate(sign_old=False)      # keyset-3 is not signed by keyset 2: an invalid link
    pub.rotate()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(TrustError, match="keyset-3"):
            m.refresh()
        assert not any("keyset-4" in p for p in _keyset_requests(srv))


def test_refresh_refuses_a_span_longer_than_the_bound_without_fetching(tmp_path: Path,
                                                                        ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.keyset_version = 1 + MAX_KEYSET_TRANSITIONS + 1
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(TrustError, match="rotations"):
            m.refresh()
        assert _keyset_requests(srv) == []


# ---- R2-F1 ------------------------------------------------------------------------------------
def test_republished_artifact_with_the_same_version_is_not_installed(tmp_path: Path,
                                                                      ca: ThrowawayCA) -> None:
    """Same id, version and revision but a different artifact: the plan hash differs (409)."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        before = plan_digest(m.plan_install("fakesolver"))
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        tok = c.post("/api/components/confirm", json={"action": "install", "arguments": {
            "id": "fakesolver"}}).json()["confirmation"]
        assert shown[-1]["plan_digest"] == before and shown[-1]["plan"][0]["artifact_sha256"]
        pub.manifests.clear()
        pub.add_solver("fakesolver", "1.2.0", banner="FAKESOLVER Version 1.2.0 rebuilt")
        pub.publish(2)
        m.refresh()
        assert plan_digest(m.plan_install("fakesolver")) != before
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 409 and "confirm again" in r.text, r.text
        assert m.installed() == []
        # confirming again shows and installs the new plan
        tok = c.post("/api/components/confirm", json={"action": "install", "arguments": {
            "id": "fakesolver"}}).json()["confirmation"]
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 200 and r.json()["version"] == "1.2.0"


def test_install_with_an_expected_plan(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(ConflictError, match="confirm again"):
            m.install("fakesolver", expect_plan="0" * 64)
        assert m.installed() == []
        digest = plan_digest(m.plan_install("fakesolver"))
        assert m.install("fakesolver", expect_plan=digest)["version"] == "1.2.0"


def test_the_plan_is_not_a_caller_argument(tmp_path: Path, ca: ThrowawayCA) -> None:
    """``expect_plan`` comes from the grant only: a body carrying it is an unknown argument."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: True))
        args = {"id": "fakesolver", "expect_plan": "0" * 64}
        tok = c.post("/api/components/confirm", json={"action": "install", "arguments": args})
        assert tok.status_code == 200
        r = c.post("/api/components/install", json={**args, "confirmation": tok.json()["confirmation"]})
        assert r.status_code == 400 and "unknown arguments ['expect_plan']" in r.text, r.text
        assert m.installed() == []


# ---- R2-D1: the Open MPI design is consistent with binscan ------------------------------------
def test_open_mpi_design_uses_no_cross_component_library_reference() -> None:
    root = Path(__file__).resolve().parents[1]
    design = " ".join((root / "docs/design/component-manager.md").read_text().split())
    assert "finds `libmpi` through its own run path pointing into the `openmpi` object" not in design
    assert "load `libmpi` through `@rpath` from the `openmpi` component" not in design
    assert "`su2-mpi` bundles the MPI client libraries" in design
    assert "no file of one component loads a library from another component's tree" in design
    report = " ".join((root / "validation/reports/components.md").read_text().split())
    assert "Open MPI is relocated with `OPAL_PREFIX`" not in report          # not present tense
    assert "The planned `openmpi` component (design §11.1, not yet built) is to be relocated" in report
