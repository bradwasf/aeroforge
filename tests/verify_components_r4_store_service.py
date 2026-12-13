"""Round-4 verification: R3-S2 (install_id), plan-bound update (TOCTOU), GitHub Releases distribution.

Every key and certificate is a throwaway made inside the pytest temporary directory by the
existing helpers (ThrowawayCA, Publisher) and deleted with it.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components import distribution
from aeroforge.components.errors import ConflictError, RollbackError
from aeroforge.components.manager import plan_digest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


# =============================================================================================
# R3-S2: install identity under tampering
# =============================================================================================
def _installed(tmp_path: Path, ca: ThrowawayCA):
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    return pub


def test_verify_still_reports_a_real_failure_when_the_record_keeps_changing(
    tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A modified tree, and the record's install_id rewritten after every check (a tamperer, or
    endless reinstalls): verify re-checks at most three times and still reports the failure."""
    pub = _installed(tmp_path, ca)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        rec = m.install("fakesolver")
        odir = m.store.object_dir(rec["object"].split("/")[-1])
        (odir / "planted").write_text("x")
        calls = []
        orig = m._verify_one

        def verify_then_tamper(r, sources, smoke):
            res = orig(r, sources, smoke)
            calls.append(res.status)
            import json

            rp = m.store.record_path("fakesolver", "1.2.0+1")
            doc = json.loads(rp.read_text())
            doc["install_id"] = f"{len(calls):032x}"
            rp.write_text(json.dumps(doc))
            return res

        monkeypatch.setattr(m, "_verify_one", verify_then_tamper)
        out = m.verify("fakesolver", smoke=False)
        assert [r.status for r in out] == ["modified"] and calls == ["modified"] * 3


def test_legacy_record_without_install_id_still_reports_failure(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    import json

    pub = _installed(tmp_path, ca)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        rec = m.install("fakesolver")
        rp = m.store.record_path("fakesolver", "1.2.0+1")
        doc = json.loads(rp.read_text())
        del doc["install_id"]
        rp.write_text(json.dumps(doc))
        (m.store.object_dir(rec["object"].split("/")[-1]) / "planted").write_text("x")
        assert [r.status for r in m.verify("fakesolver", smoke=False)] == ["modified"]


# =============================================================================================
# Update bound to the confirmed plan: TOCTOU after update's own comparison
# =============================================================================================
def _two_versions(tmp_path: Path, ca: ThrowawayCA, srv: HttpsServer, pub: Publisher):
    m = pub.manager(tmp_path / "s", srv, ca)
    m.refresh()
    m.install("fakesolver")
    pub.add_solver("fakesolver", "1.3.0")
    pub.publish(2)
    m.refresh()
    return m, plan_digest(s for _, st in m.plan_update() for s in st)


def test_republish_between_update_check_and_install_is_refused(
    tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index changes after update() compared the plan but before install() locks the store:
    install's own check under the lock refuses it; nothing is installed."""
    pub = _installed(tmp_path, ca)
    with HttpsServer(pub.out, ca) as srv:
        m, digest = _two_versions(tmp_path, ca, srv, pub)
        orig = m.install

        def republish_then_install(*a, **k):
            pub.manifests.clear()
            pub.add_solver("fakesolver", "1.2.0")
            pub.add_solver("fakesolver", "1.3.0", banner="FAKESOLVER Version 1.3.0 rebuilt")
            pub.publish(3)
            m.refresh()
            return orig(*a, **k)

        monkeypatch.setattr(m, "install", republish_then_install)
        with pytest.raises(ConflictError, match="confirm again"):
            m.update(expect_plan=digest)
        assert [r["version"] for r in m.installed("fakesolver")] == ["1.2.0"]


def test_update_installed_meanwhile_by_another_process_is_a_conflict(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = _installed(tmp_path, ca)
    with HttpsServer(pub.out, ca) as srv:
        m, digest = _two_versions(tmp_path, ca, srv, pub)
        other = pub.manager(tmp_path / "s", None, ca)  # the same store, another manager
        other.install("fakesolver", "1.3.0")
        with pytest.raises(ConflictError):
            m.update(expect_plan=digest)


def test_multi_component_update_can_be_partly_applied_before_a_conflict(
    tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Observation (not a claimed property): with two updates confirmed together, a change that
    affects only the second gives 409 after the first was installed."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.add_solver("othersolver", "1.0.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        m.install("othersolver")
        pub.add_solver("fakesolver", "1.3.0")
        pub.add_solver("othersolver", "1.1.0")
        pub.publish(2)
        m.refresh()
        digest = plan_digest(s for _, st in m.plan_update() for s in st)
        orig, seen = m.install, []

        def change_second(cid, *a, **k):
            seen.append(cid)
            if len(seen) == 2:
                pub.manifests[:] = [
                    x for x in pub.manifests if not (x["id"] == cid and x["version"] != "1.0.0")
                ]
                pub.add_solver(cid, "1.1.0", banner="FAKESOLVER Version 1.1.0 rebuilt")
                pub.publish(3)
                m.refresh()
            return orig(cid, *a, **k)

        monkeypatch.setattr(m, "install", change_second)
        with pytest.raises(ConflictError):
            m.update(expect_plan=digest)
        versions = {cid: sorted(r["version"] for r in m.installed(cid)) for cid in seen}
        assert len([c for c, v in versions.items() if len(v) == 2]) == 1, versions  # one applied


# =============================================================================================
# GitHub Releases distribution: rollback through mirrors or old immutable indexes; release-asset URL form end to end
# =============================================================================================
def _snapshot(pub: Publisher, d: Path) -> Path:
    d.mkdir()
    for f in ("index.json", "index.json.minisig"):
        shutil.copy(pub.out / f, d / f)
    return d


def test_mirror_serving_an_old_signed_index_cannot_roll_back(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = _installed(tmp_path, ca)
    old = _snapshot(pub, tmp_path / "components-index-v1")  # what the immutable v1 release holds
    pub.add_solver("fakesolver", "1.3.0")
    pub.publish(2)
    with HttpsServer(pub.out, ca) as srv, HttpsServer(old, ca) as mirror:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.add_source("some-mirror", mirror.url + "index.json")
        with pytest.raises(RollbackError, match="older"):
            m.refresh("some-mirror")
        # forgetting and re-adding sources does not forget the trusted version
        m.remove_source("some-mirror")
        m.remove_source(pub.source)
        m.add_source(pub.source, mirror.url + "index.json")
        with pytest.raises(RollbackError, match="older"):
            m.refresh()
        assert [s.index.version for s in m.stored_sources()] == [2]


def test_fresh_store_accepts_an_unexpired_older_index(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Residual by design (observation): with no state, any unexpired signed index is accepted,
    including an old immutable snapshot; the index expiry bounds the window."""
    pub = _installed(tmp_path, ca)
    old = _snapshot(pub, tmp_path / "components-index-v1")
    pub.publish(2)
    with HttpsServer(old, ca) as mirror:
        m = pub.manager(tmp_path / "fresh", None, ca)
        m.add_source("mirror", mirror.url + "index.json")
        assert m.refresh()[0]["version"] == 1


def test_release_asset_urls_install_with_signature_and_hash_checks(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    """Artifacts addressed as <server>/releases/download/<tag>/<asset> (GitHub Releases form) with the
    signature resolved next to each artifact: installs; a substituted asset is refused."""
    pub = Publisher(tmp_path)
    with HttpsServer(pub.out, ca) as srv:
        man = pub.add_solver("fakesolver", "1.2.0")
        tag = distribution.component_tag("fakesolver", "1.2.0", 1)
        rel = pub.out / "releases" / "download" / tag
        rel.mkdir(parents=True)
        for a in man["artifacts"]:
            a["url"] = f"{srv.url}releases/download/{tag}/{a['name']}"
        pub.publish(1)
        for a in man["artifacts"]:
            shutil.move(pub.out / a["name"], rel / a["name"])
            shutil.move(pub.out / f"{a['name']}.minisig", rel / f"{a['name']}.minisig")
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        assert m.install("fakesolver")["version"] == "1.2.0"
        m.remove("fakesolver")
        # a substituted asset in the release (same name, other bytes) fails the hash check
        name = man["artifacts"][0]["name"]
        (rel / name).write_bytes((rel / name).read_bytes() + b"\0")
        m2 = pub.manager(tmp_path / "s2", srv, ca)
        m2.refresh()
        with pytest.raises(Exception, match=r"(?i)sha-?256|size|signature|hash"):
            m2.install("fakesolver")


def test_no_release_tag_or_workflow_exists_for_components() -> None:
    """Distribution policy: nothing was published. Local tags and the repository's workflow files only (the
    GitHub release and run lists were checked with gh in the report)."""
    tags = subprocess.run(
        ["git", "tag", "--list", "components-*"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert tags == []
    wf = ROOT / ".github" / "workflows"
    texts = [p.read_text() for p in wf.glob("*.y*ml")] if wf.is_dir() else []
    assert not any("components-index" in t or "release-plan.json" in t for t in texts)
