"""Issue #106 O3: ``index.json.minisig`` is published before ``index.json``, as one ordered
upload step (``scripts/components/upload_release.py``), and a client that reads the two files
mid-publication fetches them once more before it reports a signature mismatch."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components import distribution
from aeroforge.components import manager as manager_mod
from aeroforge.components.errors import SignatureError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import make_index  # noqa: E402
import upload_release  # noqa: E402


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


# ---- the client --------------------------------------------------------------------------------
def _index_fetches(srv: HttpsServer) -> int:
    return sum(1 for r in srv.requests if r["path"].split("?")[0] == "/index.json")


def _mid_publication(tmp_path: Path) -> tuple[Publisher, bytes, bytes]:
    """A source whose new signature is up but whose index is still the old one: (publisher,
    old index, new index)."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    old = pub.publish(1)
    new = pub.publish(2)
    (pub.out / "index.json").write_bytes(old)  # index.json.minisig is already v2's
    return pub, old, new


def test_a_refresh_during_publication_fetches_once_more(tmp_path: Path, ca: ThrowawayCA,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    pub, _, new = _mid_publication(tmp_path)
    slept: list[float] = []

    def publication_finishes(seconds: float) -> None:  # the upload of index.json lands meanwhile
        slept.append(seconds)
        (pub.out / "index.json").write_bytes(new)

    monkeypatch.setattr(manager_mod.time, "sleep", publication_finishes)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        got = m.refresh()
        assert _index_fetches(srv) == 2
    assert got == [{"source": pub.source, "version": 2, "components": 1}]
    assert slept == [manager_mod.ComponentManager.REFRESH_RETRY_DELAY]
    assert '"action": "index-signature-retry"' in m.store.p("log.jsonl").read_text()


def test_a_second_mismatch_is_reported_and_nothing_is_accepted(tmp_path: Path, ca: ThrowawayCA,
                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    pub, _, _ = _mid_publication(tmp_path)
    monkeypatch.setattr(manager_mod.time, "sleep", lambda s: None)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(SignatureError):
            m.refresh()
        assert _index_fetches(srv) == 2  # one retry, not more
    assert m._index_state() == {}


def test_a_valid_index_is_fetched_once(tmp_path: Path, ca: ThrowawayCA,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    monkeypatch.setattr(manager_mod.time, "sleep", lambda s: pytest.fail("no retry expected"))
    with HttpsServer(pub.out, ca) as srv:
        pub.manager(tmp_path / "s", srv, ca).refresh()
        assert _index_fetches(srv) == 1


# ---- the publisher -----------------------------------------------------------------------------
def _plan(keyset_version: int = 2) -> dict:
    manifests = [{"id": "avl", "version": "3.52.0", "revision": 1,
                  "artifacts": [{"name": "avl-a.tar.xz"}, {"name": "avl-src.tar.xz"},
                                {"name": "up.tar.gz", "upstream": {"url": "https://x"}}]}]
    return make_index.release_plan(manifests, 7, keyset_version, "github")


def test_the_release_plan_lists_the_signature_just_before_the_index() -> None:
    rel = {r["tag"]: r["assets"] for r in _plan()["releases"]}
    for tag in (distribution.INDEX_TAG, distribution.index_snapshot_tag(7)):
        assert rel[tag][-2:] == ["index.json.minisig", "index.json"], tag


def test_the_upload_order_ends_with_the_signature_then_the_index() -> None:
    order = upload_release.upload_order(_plan())
    tags = [t for t, _, _ in order]
    comp = distribution.component_tag("avl", "3.52.0", 1)
    # component releases, then the index copy, then the rolling index (replaced in place)
    assert tags.index(comp) < tags.index(distribution.index_snapshot_tag(7)) < tags.index(distribution.INDEX_TAG)
    assert order[-2:] == [(distribution.INDEX_TAG, "index.json.minisig", True),
                          (distribution.INDEX_TAG, "index.json", True)]
    assert [a for t, a, _ in order if t == comp] == ["avl-a.tar.xz", "avl-src.tar.xz",
                                                    "avl-a.tar.xz.minisig", "avl-src.tar.xz.minisig"]
    assert all(not r for t, _, r in order if t != distribution.INDEX_TAG)


def test_a_plan_with_the_index_before_its_signature_is_reordered() -> None:
    plan = _plan(1)
    for r in plan["releases"]:
        if r["tag"] == distribution.INDEX_TAG:
            r["assets"] = ["index.json", "index.json.minisig"]  # an older plan's order
    assert upload_release.upload_order(plan)[-2:] == [
        (distribution.INDEX_TAG, "index.json.minisig", True), (distribution.INDEX_TAG, "index.json", True)]


def _dir(tmp: Path, plan: dict, skip: str = "") -> Path:
    for _, a, _ in upload_release.upload_order(plan):
        if a != skip:
            (tmp / a).write_bytes(b"x")
    return tmp


def test_uploads_run_one_asset_at_a_time_in_order(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    calls: list[list[str]] = []
    assert upload_release.run(plan, d, runner=lambda c: calls.append(c) or 0) == 0
    uploads = [(c[3], Path(c[4]).name, "--clobber" in c) for c in calls if c[2] == "upload"]
    assert uploads == upload_release.upload_order(plan)
    assert all(c[c.index("--repo") + 1] == distribution.REPOSITORY for c in calls)


def test_a_failed_signature_upload_stops_before_the_index(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    calls: list[list[str]] = []

    def runner(c: list[str]) -> int:
        calls.append(c)
        is_sig = c[2] == "upload" and c[3] == distribution.INDEX_TAG and c[4].endswith("index.json.minisig")
        return 1 if is_sig else 0

    assert upload_release.run(plan, d, runner=runner) == 1
    assert not any(c[2] == "upload" and c[3] == distribution.INDEX_TAG and c[4].endswith("/index.json")
                   for c in calls)


def test_a_missing_asset_is_refused_before_any_upload(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan, skip="index.json.minisig")
    calls: list[list[str]] = []
    with pytest.raises(SystemExit, match=r"index\.json\.minisig"):
        upload_release.run(plan, d, runner=lambda c: calls.append(c) or 0)
    assert calls == []


def test_a_missing_release_is_created_first(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    calls: list[list[str]] = []

    def runner(c: list[str]) -> int:
        calls.append(c)
        return 1 if c[2] == "view" else 0  # no release exists yet

    assert upload_release.run(plan, d, runner=runner) == 0
    for tag in {t for t, _, _ in upload_release.upload_order(plan)}:
        created = next(i for i, c in enumerate(calls) if c[2] == "create" and c[3] == tag)
        first = next(i for i, c in enumerate(calls) if c[2] == "upload" and c[3] == tag)
        assert created < first
