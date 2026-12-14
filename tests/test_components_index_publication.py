"""Issue #106 O3: ``index.json.minisig`` is published before ``index.json``, as one ordered
upload step (``scripts/components/upload_release.py``), and a client that reads the two files
mid-publication fetches them once more before it reports a signature mismatch."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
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


@pytest.mark.parametrize("gone", ["index.json", "index.json.minisig"])
def test_a_file_missing_while_it_is_replaced_is_fetched_once_more(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch, gone: str) -> None:
    """``gh release upload --clobber`` deletes the old asset before the new one is up: a refresh
    in that gap gets HTTP 404 for one of the two files, and fetches both once more."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    saved = (pub.out / gone).read_bytes()
    (pub.out / gone).unlink()
    monkeypatch.setattr(manager_mod.time, "sleep", lambda s: (pub.out / gone).write_bytes(saved))
    with HttpsServer(pub.out, ca) as srv:
        got = pub.manager(tmp_path / "s", srv, ca).refresh()
    assert got[0]["version"] == 1


def test_other_network_errors_are_not_retried(tmp_path: Path, ca: ThrowawayCA,
                                              monkeypatch: pytest.MonkeyPatch) -> None:
    from aeroforge.components.errors import NetworkError

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    monkeypatch.setattr(manager_mod.time, "sleep", lambda s: pytest.fail("no retry expected"))
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
    with pytest.raises(NetworkError):  # the server is gone: connection refused, not a 404
        m.refresh()


def test_a_store_that_cannot_log_the_retry_still_reports_the_mismatch(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    pub, _, _ = _mid_publication(tmp_path)
    monkeypatch.setattr(manager_mod.time, "sleep", lambda s: None)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)

        def read_only(*_a, **_k):
            raise PermissionError("read-only store")

        monkeypatch.setattr(m.store, "log", read_only)
        with pytest.raises(SignatureError):
            m.refresh()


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
            (tmp / a).write_bytes(f"content of {a}".encode())
    return tmp


class FakeGitHub:
    """``gh`` against an in-memory set of releases: tag -> {asset: sha256 digest}."""

    def __init__(self, releases: dict | None = None, fail: Callable[[list[str]], bool] = lambda c: False):
        self.releases = releases if releases is not None else {}
        self.fail = fail
        self.calls: list[list[str]] = []

    def __call__(self, c: list[str]) -> tuple[int, str]:
        self.calls.append(c)
        if self.fail(c):
            return 1, ""
        if c[1] == "api":
            tag = c[2].rsplit("/", 1)[1]
            if tag not in self.releases:
                return 1, ""
            return 0, json.dumps({"assets": [{"name": n, "digest": d}
                                             for n, d in self.releases[tag].items()]})
        if c[2] == "create":
            self.releases[c[3]] = {}
        elif c[2] == "upload":
            f = Path(c[4])
            self.releases[c[3]][f.name] = f"sha256:{hashlib.sha256(f.read_bytes()).hexdigest()}"
        return 0, ""

    def uploads(self) -> list[tuple[str, str, bool]]:
        return [(c[3], Path(c[4]).name, "--clobber" in c) for c in self.calls
                if c[1] == "release" and c[2] == "upload"]


def test_uploads_run_one_asset_at_a_time_in_order(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    gh = FakeGitHub()
    assert upload_release.run(plan, d, runner=gh) == 0
    assert gh.uploads() == upload_release.upload_order(plan)
    assert all(c[c.index("--repo") + 1] == distribution.REPOSITORY for c in gh.calls if "--repo" in c)
    assert all(distribution.REPOSITORY in c[2] for c in gh.calls if c[1] == "api")


def test_a_failed_signature_upload_stops_before_the_index(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    gh = FakeGitHub(fail=lambda c: c[1:3] == ["release", "upload"] and c[3] == distribution.INDEX_TAG
                    and c[4].endswith("index.json.minisig"))
    assert upload_release.run(plan, d, runner=gh) == 1
    assert (distribution.INDEX_TAG, "index.json", True) not in gh.uploads()


def test_a_missing_asset_is_refused_before_any_upload(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan, skip="index.json.minisig")
    gh = FakeGitHub()
    with pytest.raises(SystemExit, match=r"index\.json\.minisig"):
        upload_release.run(plan, d, runner=gh)
    assert gh.calls == []


def test_a_missing_release_is_created_first(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    gh = FakeGitHub()  # no release exists yet
    assert upload_release.run(plan, d, runner=gh) == 0
    calls = gh.calls
    for tag in {t for t, _, _ in upload_release.upload_order(plan)}:
        created = next(i for i, c in enumerate(calls) if c[2] == "create" and c[3] == tag)
        first = next(i for i, c in enumerate(calls) if c[2] == "upload" and c[3] == tag)
        assert created < first


def test_a_rerun_after_a_failed_index_upload_uploads_only_what_is_missing(tmp_path: Path) -> None:
    """The run stopped after the signature (index.json failed): a second run skips every asset
    already up with the same SHA-256 and uploads index.json; a third run uploads nothing."""
    plan = _plan()
    d = _dir(tmp_path, plan)
    gh = FakeGitHub(fail=lambda c: c[1:3] == ["release", "upload"] and Path(c[4]).name == "index.json"
                    and c[3] == distribution.INDEX_TAG)
    assert upload_release.run(plan, d, runner=gh) == 1
    gh.fail, gh.calls = (lambda c: False), []
    assert upload_release.run(plan, d, runner=gh) == 0
    assert gh.uploads() == [(distribution.INDEX_TAG, "index.json", True)]
    gh.calls = []
    assert upload_release.run(plan, d, runner=gh) == 0 and gh.uploads() == []


def test_an_old_index_on_the_rolling_release_is_replaced(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    gh = FakeGitHub()
    assert upload_release.run(plan, d, runner=gh) == 0
    gh.releases[distribution.INDEX_TAG].update({"index.json": "sha256:" + "0" * 64,
                                                "index.json.minisig": "sha256:" + "1" * 64})
    gh.calls = []
    assert upload_release.run(plan, d, runner=gh) == 0
    assert gh.uploads() == [(distribution.INDEX_TAG, "index.json.minisig", True),
                            (distribution.INDEX_TAG, "index.json", True)]


def test_an_immutable_asset_with_other_content_is_never_replaced(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    tag, asset, _ = upload_release.upload_order(plan)[0]
    gh = FakeGitHub({tag: {asset: "sha256:" + "f" * 64}})
    assert upload_release.run(plan, d, runner=gh) == 1
    assert gh.uploads() == []  # stopped at once, before the index


def test_index_only_uploads_the_rolling_release_alone(tmp_path: Path) -> None:
    plan = _plan()
    d = _dir(tmp_path, plan)
    gh = FakeGitHub()
    assert upload_release.run(plan, d, runner=gh, index_only=True) == 0
    rolling = [o for o in upload_release.upload_order(plan) if o[0] == distribution.INDEX_TAG]
    assert gh.uploads() == rolling and rolling[-2:] == [
        (distribution.INDEX_TAG, "index.json.minisig", True), (distribution.INDEX_TAG, "index.json", True)]
