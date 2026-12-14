"""Component manager: install over HTTPS, tamper rejection, resume, licence and platform gates.

All keys and the TLS CA are throwaway and generated at run time (tests/components_helpers.py).
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from components_helpers import (
    HOST_PLATFORM,
    OTHER_PLATFORM,
    HttpsServer,
    Publisher,
    ThrowawayCA,
    snapshot,
)

from aeroforge.components import find_executable
from aeroforge.components.errors import (
    BlockedError,
    ConflictError,
    LicenceBlockedError,
    NetworkError,
    NotFoundError,
    PlatformError,
    SignatureError,
    UsageError,
    VerificationError,
)
from aeroforge.components.manager import RuntimeInfo
from aeroforge.components.signing import generate_keypair


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


@pytest.fixture
def pub(tmp_path: Path) -> Publisher:
    return Publisher(tmp_path)


def test_install_from_https_and_run(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        rec = m.install("fakesolver")
    assert rec["origin"] == "index" and rec["version"] == "1.2.0"
    exe = find_executable("fakesolver", manager=m)
    assert exe.is_relative_to(tmp_path / "store" / "objects")
    out = subprocess.run([str(exe)], input="quit\n", capture_output=True, text=True, check=True)
    assert "FAKESOLVER Version 1.2.0" in out.stdout
    # verify (offline: no server any more) re-hashes the tree and runs the smoke test
    res = m.verify()
    assert [r.status for r in res] == ["ok"], [r.details for r in res]
    assert "detected version 1.2.0" in res[0].details


def test_requests_carry_no_identifiers(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("fakesolver")
        reqs = list(srv.requests)
    assert reqs
    for r in reqs:
        assert "?" not in r["path"]
        assert r["headers"]["User-Agent"] == "aeroforge-components/1"
        allowed = {"Accept", "Accept-Encoding", "User-Agent", "Host", "Connection", "Range"}
        assert set(r["headers"]) <= allowed, r["headers"]
        assert "Cookie" not in r["headers"] and "Authorization" not in r["headers"]


def test_bad_artifact_hash_rejected_and_nothing_installed(pub: Publisher, ca: ThrowawayCA,
                                                          tmp_path: Path) -> None:
    man = pub.add_solver()
    pub.publish(1)
    art = pub.out / man["artifacts"][0]["name"]
    data = bytearray(art.read_bytes())
    data[len(data) // 2] ^= 0xFF  # same size, different bytes
    art.write_bytes(bytes(data))
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(VerificationError, match="SHA-256 mismatch"):
            m.install("fakesolver")
    assert m.installed() == []
    assert not any((tmp_path / "store" / "objects" / "sha256").iterdir())
    assert not any((tmp_path / "store" / "artifacts").iterdir())


def test_bad_artifact_signature_rejected(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    man = pub.add_solver()
    pub.publish(1)
    # re-sign the (genuine) artifact with a key outside the keyset
    from aeroforge.components.publish import sign_detached

    p = pub.out / man["artifacts"][0]["name"]
    Path(f"{p}.minisig").write_bytes(sign_detached(p.read_bytes(), [generate_keypair()]))
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(SignatureError, match="threshold"):
            m.install("fakesolver")
    assert m.installed() == []


def test_download_resumes_after_interruption(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    man = pub.add_solver(extra_files={"data/blob.bin": os.urandom(300_000)})
    pub.publish(1)
    name = man["artifacts"][0]["name"]
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        srv.truncate[name] = 100_000
        with pytest.raises(NetworkError, match=r"incomplete|interrupted"):
            m.install("fakesolver")
        part = tmp_path / "store" / "downloads" / f"{man['artifacts'][0]['sha256']}.part"
        assert 0 < part.stat().st_size < man["artifacts"][0]["size"]
        m.install("fakesolver")
        ranges = [r["headers"].get("Range") for r in srv.requests if r["path"].endswith(name)]
    assert ranges[0] is None and ranges[1] is not None and ranges[1].startswith("bytes=")
    assert m.verify()[0].status == "ok"


def test_download_size_cap(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    man = pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        srv.oversize[man["artifacts"][0]["name"]] = 10_000
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(NetworkError, match="more data than the signed size"):
            m.install("fakesolver")
    assert m.installed() == []


def test_plain_http_and_downgrading_redirect_refused(pub: Publisher, ca: ThrowawayCA,
                                                     tmp_path: Path) -> None:
    pub.add_solver()
    pub.publish(1)
    m = pub.manager(tmp_path / "store")
    with pytest.raises(NetworkError, match="https"):
        m.add_source("plain", "http://127.0.0.1:1/index.json")
    with HttpsServer(pub.out, ca) as srv:
        srv.redirects["index.json"] = "http://127.0.0.1:9/index.json"
        m2 = pub.manager(tmp_path / "store2", srv, ca)
        with pytest.raises(NetworkError, match="non-HTTPS"):
            m2.refresh()


def test_update_check_silent_offline(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    m = pub.manager(tmp_path / "store", ca=ca)
    assert m.check_updates()["reason"] == "no source configured"
    m.add_source("test-source", "https://127.0.0.1:9/index.json")  # nothing listens there
    res = m.check_updates()
    assert res["checked"] is False and "offline or unreachable" in res["reason"]
    m.set_updates(False)
    assert m.check_updates()["reason"] == "update checks are off"


@pytest.mark.parametrize("verdict", ["needs-review", "violation"])
def test_licence_verdict_blocks_install(pub: Publisher, ca: ThrowawayCA, tmp_path: Path,
                                        verdict: str) -> None:
    pub.add_solver(licence={"verdict": verdict, "reasons": ["casadi: needs-review (test)"]})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError, match=verdict):
            m.install("fakesolver")
        assert srv.requests[-1]["path"].endswith("index.json.minisig")  # nothing downloaded
    assert m.installed() == []


def test_licence_acceptance_required_and_recorded(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_solver(licence={"requires_acceptance": True, "terms": "You must cite the authors."})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError, match="You must cite the authors") as e:
            m.install("fakesolver")
        sha = e.value.acceptances[0]["terms_sha256"]  # type: ignore[attr-defined]
        # True without a display callback records nothing (VC-11): terms must be shown
        with pytest.raises(UsageError, match="display callback"):
            m.install("fakesolver", accept_licence=True)
        with pytest.raises(LicenceBlockedError):  # a hash of other terms is not an acceptance
            m.install("fakesolver", accept_licence={"fakesolver": "0" * 64})
        assert m.installed() == []
        shown: list[tuple[str, str]] = []
        rec = m.install("fakesolver", accept_licence=True, display=lambda lb, tx: shown.append((lb, tx)))
        assert shown == [("fakesolver 1.2.0 (rev 1)", "You must cite the authors.")]
    acc = Path(rec["licence_acceptance"])
    assert acc.is_file() and acc.is_relative_to(tmp_path / "store")
    doc = json.loads(acc.read_text())
    assert doc["terms_sha256"] == sha and doc["displayed"] == "displayed-by-manager"


def test_upstream_only_needs_explicit_request_and_upstream_hash(pub: Publisher, ca: ThrowawayCA,
                                                                tmp_path: Path) -> None:
    from components_helpers import base_manifest

    from aeroforge.components.publish import artifact_entry

    upstream_dir = tmp_path / "upstream"
    upstream_dir.mkdir()
    f = upstream_dir / "coords.dat"
    f.write_bytes(b"NACA 0012 test coordinates\n1.0 0.0\n")
    with HttpsServer(upstream_dir, ca) as up:
        art = artifact_entry(f, role="payload", platform="any", fmt="file",
                             installed_size=f.stat().st_size, url=up.url + "coords.dat",
                             upstream=True)
        pub.manifests.append(base_manifest(
            "updata", "1.0.0", 1, "dataset", artifacts=[art],
            licence={"redistribution": "upstream-only", "requires_acceptance": True,
                     "terms": "Personal download from the upstream site."}))
        pub.publish(1)
        with HttpsServer(pub.out, ca) as srv:
            m = pub.manager(tmp_path / "store", srv, ca)
            m.refresh()
            with pytest.raises(LicenceBlockedError, match="from-upstream"):
                m.install("updata", accept_licence=True, display=lambda *_: None)
            sha = m.plan_install("updata", from_upstream=True)[0].terms_sha256
            rec = m.install("updata", accept_licence={"updata": sha}, from_upstream=True)
            assert rec["origin"] == "upstream"
            assert any(r["path"] == "/coords.dat" for r in up.requests)
            # upstream file changed: the pinned upstream hash refuses it
            size = f.stat().st_size
            f.write_bytes(b"x" * size)  # same size, different content
            m.remove("updata")
            for p in (tmp_path / "store" / "artifacts").glob("*/coords.dat*"):
                p.unlink()
            with pytest.raises(VerificationError, match="SHA-256 mismatch"):
                m.install("updata", accept_licence={"updata": sha}, from_upstream=True)


def test_platform_mismatch_gives_guidance(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_solver(platforms=[OTHER_PLATFORM],
                   guidance={"default": ["Build it with scripts/build_fakesolver.sh",
                                         "Run aeroforge components register-external fakesolver PATH"]})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(PlatformError, match="register-external fakesolver PATH"):
            m.install("fakesolver")
    info = m.info("fakesolver")["available"][0]
    assert info["host_artifact"] is None and info["guidance"]


def test_revoked_version_refused(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_solver()
    pub.publish(1, revoked=[{"id": "fakesolver", "version": "1.2.0", "revision": 1,
                             "reason": "miscompiled"}])
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(BlockedError, match="miscompiled"):
            m.install("fakesolver")


def test_dependencies_and_conflicts(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_dataset("basedata", "1.0.0")
    pub.add_solver("needsdata", "2.0.0",
                   dependencies=[{"id": "basedata", "versions": ">=1.0.0,<2.0.0"}])
    pub.add_solver("rival", "1.0.0",
                   conflicts=[{"id": "needsdata", "versions": "*", "reason": "same port"}])
    pub.add_solver("orphan", "1.0.0", dependencies=[{"id": "nothere", "versions": "*"}])
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("needsdata")
        assert {r["id"] for r in m.installed()} == {"basedata", "needsdata"}
        with pytest.raises(ConflictError, match="same port"):
            m.install("rival")
        with pytest.raises(NotFoundError, match="nothere"):
            m.install("orphan")


def test_python_runtime_mismatch_refused(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_wheelset(runtime_provides={"numpy": "0.0.1"})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        with pytest.raises(ConflictError, match=r"numpy 0\.0\.1"):
            m.install("pywheels")
        other = RuntimeInfo("3.0", "cpython", {})
        m2 = pub.manager(tmp_path / "store", srv, ca, runtime=other)
        with pytest.raises(PlatformError, match="cpython"):
            m2.install("pywheels")


def test_install_leaves_no_residue_outside_store(pub: Publisher, ca: ThrowawayCA, tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    """Install + remove write only inside the store; environment and PATH unchanged."""
    pub.add_solver(with_source=True)
    pub.add_wheelset()
    pub.publish(1)
    home = tmp_path / "home"
    tmpd = tmp_path / "tmpdir"
    home.mkdir()
    tmpd.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("TMPDIR", str(tmpd))
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmpd))
    env_before = dict(os.environ)
    outside_before = snapshot(tmp_path)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        m.install("fakesolver")
        m.install("pywheels")
        assert m.verify()[0].status == "ok"
        m.remove("fakesolver")
        m.remove("pywheels")
    assert dict(os.environ) == env_before
    after = snapshot(tmp_path)
    changed = {k for k in set(after) | set(outside_before)
               if after.get(k) != outside_before.get(k) and not k.startswith("store/")}
    assert changed == set(), changed
    assert not list((store / "objects" / "sha256").iterdir())
    assert not list((store / "installed").iterdir())
    assert not list((store / "txn").iterdir()) and not list((store / "trash").iterdir())
    assert m.installed() == []


def test_idempotent_install_and_side_by_side_versions(pub: Publisher, ca: ThrowawayCA,
                                                      tmp_path: Path) -> None:
    pub.add_solver("fakesolver", "1.2.0")
    pub.add_solver("fakesolver", "1.3.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        a = m.install("fakesolver", "1.2.0")
        assert m.install("fakesolver", "1.2.0")["installed_at"] == a["installed_at"]
        m.install("fakesolver")
    assert [r["version"] for r in m.installed("fakesolver")] == ["1.2.0", "1.3.0"]
    assert m.verify("fakesolver")[0].status == "ok"
    with pytest.raises(Exception, match="several versions"):
        m.remove("fakesolver")


def test_modified_installed_file_detected(pub: Publisher, ca: ThrowawayCA, tmp_path: Path) -> None:
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("fakesolver")
    exe = find_executable("fakesolver", manager=m)
    exe.write_bytes(exe.read_bytes() + b"# tampered\n")
    res = m.verify()
    assert res[0].status == "modified"


def test_find_executable_never_uses_path(pub: Publisher, tmp_path: Path,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    fake_bin = tmp_path / "pathbin"
    fake_bin.mkdir()
    (fake_bin / "fakesolver").write_text("#!/bin/sh\necho evil\n")
    (fake_bin / "fakesolver").chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}")
    m = pub.manager(tmp_path / "store")
    with pytest.raises(NotFoundError, match="not installed"):
        find_executable("fakesolver", manager=m)


def test_host_platform_fixture_is_consistent() -> None:
    assert HOST_PLATFORM["os"] in ("macos", "linux", "windows")


_HOST_UNDER_AUDIT = textwrap.dedent("""
    import json, sys
    events = []
    sys.addaudithook(lambda e, a: e.startswith("socket.") and events.append(e))
    sys.path[:0] = [sys.argv[1]]
    from aeroforge.components.platforms import host_machine, host_platform
    from aeroforge.components.wheels import _script_kind
    print(json.dumps({"machine": host_machine(), "arch": host_platform().arch,
                      "script_kind": _script_kind(), "events": events}))
""")


def test_host_detection_matches_platform_machine_without_a_socket_call() -> None:
    """Host detection asks for the architecture alone. platform.machine() on Windows goes
    through platform.uname(), which also calls socket.gethostname(): the offline bundle import
    must make no socket call (verify_components_licence's audit-hook guard)."""
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-c", _HOST_UNDER_AUDIT, str(root / "python")],
                         capture_output=True, text=True, check=True, timeout=60)
    doc = json.loads(out.stdout)
    assert doc["events"] == []
    assert doc["machine"] == platform.machine()  # the same name, here read the usual way
    m = platform.machine().lower()
    assert doc["arch"] == {"amd64": "x86_64", "x64": "x86_64", "arm64": "aarch64"}.get(m, m)
    if os.name == "nt":
        arm = platform.machine().lower() in ("arm64", "aarch64")
        assert doc["script_kind"] == ("win-arm64" if arm else "win-amd64")
    else:
        assert doc["script_kind"] == "posix"
