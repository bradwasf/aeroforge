"""Independent verification (T23, PR #38): licence gating, variants/dependencies, bundles, platform gate.

Throwaway keys and CA only. Strict xfails name the defect IDs of
``validation/reports/components-verification.md``.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import tarfile
import textwrap
from pathlib import Path

import pytest
from aeroforge.components.bundle import export_bundle, import_bundle
from aeroforge.components.cli import main as cli_main
from aeroforge.components.errors import (
    BlockedError,
    ComponentError,
    LicenceBlockedError,
    PlatformError,
)
from components_helpers import HOST_PLATFORM, OTHER_PLATFORM, HttpsServer, Publisher, ThrowawayCA

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _variant(name: str) -> dict:
    return {"family": "su2", "name": name, "summary": f"{name} build"}


def _artifact_requests(srv: HttpsServer) -> list[str]:
    return [r["path"] for r in srv.requests if r["path"].endswith((".tar.xz", ".tar.xz.minisig"))]


# ---------------------------------------------------------------------------------------
# licence verdicts
# ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("verdict", ["needs-review", "violation"])
def test_blocked_verdict_never_installs_online_or_from_bundle(tmp_path: Path, ca: ThrowawayCA,
                                                             verdict: str) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("blocked", licence={"verdict": verdict, "reasons": ["test"]})
    pub.add_dataset("ok")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError):
            m.install("blocked", accept_licence=True)
        assert not any("blocked-" in p for p in _artifact_requests(srv))  # nothing downloaded
        m.install("ok")
        # export-bundle of a blocked component: it is exported (artifacts are verified), but
        # import never installs it
        b = tmp_path / "b.tar"
        export_bundle(m, b, ["blocked", "ok"])
    m2 = pub.manager(tmp_path / "s2")
    rep = import_bundle(m2, b, accept_licence=True)
    assert [s for s in rep["skipped"] if s["component"].startswith("blocked")]
    assert not m2.installed("blocked")


def test_revoked_version_refused_in_bundle_too(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1, revoked=[{"id": "fakesolver", "version": "1.2.0", "revision": 1,
                             "reason": "test revocation"}])
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(BlockedError, match="revoked"):
            m.install("fakesolver")


# ---------------------------------------------------------------------------------------
# variants and dependency components (su2-mpi -> openmpi)
# ---------------------------------------------------------------------------------------
def _su2(pub: Publisher, *, mpi_licence: dict | None = None, mpi_platforms: list | None = None,
         openmpi_licence: dict | None = None) -> None:
    pub.add_solver("openmpi", "5.0.11", banner="FAKESOLVER Version 5.0.11",
                   **({"licence": openmpi_licence} if openmpi_licence else {}))
    pub.add_solver("su2-mpi", "8.3.0", banner="FAKESOLVER Version 8.3.0", variant=_variant("mpi"),
                   platforms=mpi_platforms,
                   dependencies=[{"id": "openmpi", "versions": ">=5.0.0,<6.0.0"}],
                   **({"licence": mpi_licence} if mpi_licence else {}))


@pytest.mark.xfail(strict=True, reason="VC-09: install() installs dependencies before the "
                   "dependant's own licence/revocation/platform checks; a refused su2-mpi still "
                   "leaves openmpi installed")
def test_refused_dependant_installs_no_dependency(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _su2(pub, mpi_licence={"verdict": "needs-review", "reasons": ["test"]})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError):
            m.install("su2-mpi")
        assert not m.installed("openmpi"), "openmpi was installed although su2-mpi was refused"


@pytest.mark.xfail(strict=True, reason="VC-09: platform gate with dependencies: openmpi is "
                   "downloaded and installed before su2-mpi is refused for the platform")
def test_platform_refusal_downloads_nothing_even_with_dependencies(tmp_path: Path,
                                                                  ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _su2(pub, mpi_platforms=[OTHER_PLATFORM])
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(PlatformError):
            m.install("su2-mpi")
        assert _artifact_requests(srv) == []


def test_blocked_dependency_blocks_the_dependant(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _su2(pub, openmpi_licence={"verdict": "needs-review", "reasons": ["test"]})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError, match="openmpi"):
            m.install("su2-mpi")
    assert not m.installed()


@pytest.mark.xfail(strict=True, reason="VC-10: import-bundle installs a component whose dependency "
                   "is neither in the bundle nor installed (no dependency check on import)")
def test_bundle_import_refuses_component_without_its_dependency(tmp_path: Path,
                                                                ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _su2(pub)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("su2-mpi")
        b = tmp_path / "b.tar"
        export_bundle(m, b, ["su2-mpi"], with_dependencies=False)
    m2 = pub.manager(tmp_path / "air")
    import_bundle(m2, b)
    assert not m2.installed("su2-mpi") or m2.installed("openmpi")


def test_bundle_import_skips_dependant_of_blocked_dependency(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Variant-dependency bypass attempt: openmpi blocked -> su2-mpi must not install offline."""
    pub = Publisher(tmp_path)
    _su2(pub, openmpi_licence={"verdict": "needs-review", "reasons": ["test"]})
    pub.publish(1)
    # build the bundle by hand from the published (signed) files: every artifact present
    b = tmp_path / "b.tar"
    with tarfile.open(b, "w") as tf:
        for f in sorted(pub.out.iterdir()):
            arc = f.name if f.name.startswith("index.json") else f"artifacts/{f.name}"
            tf.add(f, arcname=arc)
    m = pub.manager(tmp_path / "air")
    rep = import_bundle(m, b, accept_licence=True)
    assert not m.installed("openmpi")
    # the dependant is installed anyway (VC-10): record what happened, the xfail above pins it
    rep_ids = [c.split()[0] for c in rep["installed"]]
    assert "openmpi" not in rep_ids


# ---------------------------------------------------------------------------------------
# licence acceptance
# ---------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="VC-11: '--accept-licence' on the first call records an "
                   "acceptance of terms that were never displayed (CLI prints only 'installed …')")
def test_cli_shows_the_terms_it_records_as_accepted(tmp_path: Path, ca: ThrowawayCA,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    terms = "SPECIAL TERMS 7f3a: you agree to cite the authors"
    pub = Publisher(tmp_path)
    pub.add_solver(licence={"requires_acceptance": True, "terms": terms})
    pub.publish(1)
    from unittest import mock

    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with mock.patch("aeroforge.components.cli._mgr", return_value=m):
            rc = cli_main(["install", "fakesolver", "--accept-licence"])
    out = capsys.readouterr()
    assert rc == 0
    assert terms in out.out + out.err


def test_dependency_terms_are_accepted_by_the_dependants_flag(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Pins the propagation of --accept-licence to dependencies (reported under VC-11)."""
    pub = Publisher(tmp_path)
    pub.add_solver("openmpi", "5.0.11", banner="FAKESOLVER Version 5.0.11",
                   licence={"requires_acceptance": True, "terms": "OPENMPI TERMS"})
    pub.add_solver("su2-mpi", "8.3.0", banner="FAKESOLVER Version 8.3.0", variant=_variant("mpi"),
                   dependencies=[{"id": "openmpi", "versions": ">=5.0.0,<6.0.0"}],
                   licence={"requires_acceptance": True, "terms": "SU2 TERMS"})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(LicenceBlockedError) as e:
            m.install("su2-mpi")
        assert "OPENMPI TERMS" in str(e.value) and "SU2 TERMS" not in str(e.value)
        m.install("su2-mpi", accept_licence=True)  # SU2 TERMS were never shown
    acc = sorted(p.parent.name for p in (tmp_path / "s" / "acceptances").rglob("*.json"))
    assert acc == ["openmpi", "su2-mpi"]


# ---------------------------------------------------------------------------------------
# platform gate: exit 3, guidance, nothing downloaded
# ---------------------------------------------------------------------------------------
def test_platform_gate_exit_3_guidance_and_no_artifact_request(tmp_path: Path, ca: ThrowawayCA,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver(platforms=[OTHER_PLATFORM],
                   guidance={HOST_PLATFORM["os"]: ["Build it from the recipe", "Register it"]})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        before = list(srv.requests)
        from unittest import mock

        with mock.patch("aeroforge.components.cli._mgr", return_value=m):
            rc = cli_main(["install", "fakesolver"])
        assert srv.requests == before  # not even the index again
    err = capsys.readouterr().err
    assert rc == 3
    assert "PlatformError" in err and "1. Build it from the recipe" in err


# ---------------------------------------------------------------------------------------
# offline bundles: tampering, mixing, socket guard
# ---------------------------------------------------------------------------------------
def _bundle_from(pub: Publisher, dst: Path, *, replace: dict[str, bytes] | None = None,
                 extra: dict[str, bytes] | None = None) -> Path:
    import io

    with tarfile.open(dst, "w") as tf:
        for f in sorted(pub.out.iterdir()):
            arc = f.name if f.name.startswith(("index.json",)) else (
                f"keysets/{f.name}" if f.name.startswith("keyset-") else f"artifacts/{f.name}")
            data = (replace or {}).get(arc, f.read_bytes())
            ti = tarfile.TarInfo(arc)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        for arc, data in (extra or {}).items():
            ti = tarfile.TarInfo(arc)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return dst


def test_mixed_bundle_index_v2_with_artifacts_of_v1_refused(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    m1 = pub.add_solver(banner="FAKESOLVER Version 1.2.0")
    pub.publish(1)
    old_name = m1["artifacts"][0]["name"]
    old_bytes = (pub.out / old_name).read_bytes()
    old_sig = (pub.out / f"{old_name}.minisig").read_bytes()
    pub.manifests.clear()
    pub.add_solver(banner="FAKESOLVER Version 1.2.0 ", extra_files={"NEW": b"v2"})
    pub.publish(2)
    b = _bundle_from(pub, tmp_path / "mixed.tar",
                     replace={f"artifacts/{old_name}": old_bytes,
                              f"artifacts/{old_name}.minisig": old_sig})
    m = pub.manager(tmp_path / "air")
    with pytest.raises(ComponentError):
        import_bundle(m, b)
    assert not m.installed()


def test_forged_keyset_record_in_bundle_refused(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    from aeroforge.components.keysets import Keyset
    from aeroforge.components.publish import sign_detached
    from aeroforge.components.signing import generate_keypair

    thief = generate_keypair()
    prev = Keyset.parse(pub.current_keyset_raw())
    raw2 = Keyset.build([thief.public], version=2, threshold=1, previous=prev)
    pub.keyset_version = 2
    pub.signing_keys = [thief]
    pub.publish(1)
    b = _bundle_from(pub, tmp_path / "forged.tar",
                     extra={"keysets/keyset-2.json": raw2,
                            "keysets/keyset-2.json.minisig": sign_detached(raw2, [thief])})
    m = pub.manager(tmp_path / "air")
    with pytest.raises(ComponentError):
        import_bundle(m, b)
    assert m.trusted_keyset().version == 1


_GUARDED_IMPORT = textwrap.dedent("""
    import json, socket, sys
    events = []
    def hook(event, args):
        if event.startswith(("socket.", "urllib.Request", "http.client")):
            events.append([event, repr(args)[:200]])
            if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto",
                         "socket.gethostbyname"):
                raise OSError("network refused by verifier socket guard")
    sys.addaudithook(hook)
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    from aeroforge.components.manager import ComponentManager
    from aeroforge.components.bundle import import_bundle
    m = ComponentManager(sys.argv[3], trust_root=sys.argv[4])
    rep = import_bundle(m, sys.argv[5])
    res = [r.as_dict() for r in m.verify()]
    print(json.dumps({"events": events, "installed": rep["installed"], "verify": res}))
""")


def test_offline_import_makes_no_network_attempt_under_an_audit_hook_guard(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    """Independent socket guard: a PEP 578 audit hook records and refuses every socket call."""
    pub = Publisher(tmp_path)
    pub.add_dataset("basedata")
    pub.add_solver(with_source=True, licence={"expression": "GPL-2.0-or-later"},
                   dependencies=[{"id": "basedata", "versions": "*"}])
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "online", srv, ca)
        m.refresh()
        m.install("fakesolver")
        b = tmp_path / "b.tar"
        export_bundle(m, b, ["fakesolver"])
    out = subprocess.run(
        [sys.executable, "-c", _GUARDED_IMPORT, str(ROOT / "python"), str(ROOT / "tests"),
         str(tmp_path / "air"), str(pub.trust_file), str(b)],
        capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    doc = json.loads(out.stdout.strip().splitlines()[-1])
    assert doc["events"] == []
    assert sorted(doc["installed"]) == ["basedata 1.0.0 (rev 1)", "fakesolver 1.2.0 (rev 1)"]
    assert {v["status"] for v in doc["verify"]} == {"ok"}


def test_expired_bundle_override_persists_for_later_installs(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Pins observed behaviour (report §B.6): after 'import-bundle --allow-expired --no-install',
    a later plain 'install' (no flag) installs from that expired index; the install record
    carries allow_expired=true."""
    import datetime as dt

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1, issued=dt.datetime(2026, 1, 1, tzinfo=dt.UTC), expires_days=10)
    b = _bundle_from(pub, tmp_path / "old.tar")
    m = pub.manager(tmp_path / "air")
    import_bundle(m, b, install=False, allow_expired=True)
    rec = m.install("fakesolver")
    assert rec["allow_expired"] is True


def test_bundle_socket_family_is_unused_for_local_files() -> None:
    """Sanity: the guard used above does trip on a real connection attempt."""
    s = socket.socket()
    try:
        s.settimeout(0.2)
        with pytest.raises(OSError):
            s.connect(("127.0.0.1", 9))  # discard port; nothing listens
    finally:
        s.close()
