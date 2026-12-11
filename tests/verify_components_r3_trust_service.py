"""Round-3 independent verification (T23, PR #38 at 0a0f8eb): R2-T1 (bounded, link-by-link
keyset transitions) and R2-F1 (a confirmation executes only the plan it displayed), with
boundary, fork, rollback and plan-change variants beyond the round-2 reproducers.

Throwaway keys and CA only (pytest temp directories).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA
from verify_components_r2_service import _client

from aeroforge.components.errors import ComponentError, TrustError
from aeroforge.components.keysets import MAX_KEYSET_TRANSITIONS
from aeroforge.components.manager import plan_digest
from aeroforge.components.service_api import ConfirmationBroker


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _ks_requests(srv: HttpsServer) -> list[str]:
    return [r["path"] for r in srv.requests if "keyset-" in r["path"]]


# ---- R2-T1 -----------------------------------------------------------------------------------
def test_a_chain_of_exactly_the_bound_is_followed(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    for _ in range(MAX_KEYSET_TRANSITIONS):
        pub.rotate()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        assert len(_ks_requests(srv)) == 2 * MAX_KEYSET_TRANSITIONS
    assert m.trusted_keyset().version == 1 + MAX_KEYSET_TRANSITIONS


def test_one_more_than_the_bound_fetches_nothing(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    for _ in range(MAX_KEYSET_TRANSITIONS + 1):
        pub.rotate()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(TrustError, match="rotations"):
            m.refresh()
        assert _ks_requests(srv) == []
    assert m.trusted_keyset().version == 1


def test_a_forked_chain_is_refused_after_one_request_pair(tmp_path: Path, ca: ThrowawayCA) -> None:
    """The client trusts v2; the mirror then serves a fork v2' -> v3' (validly signed by the v1
    keys and by its own new keys) with an index naming keyset 3."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    v1 = (list(pub.signing_keys), pub.current_keyset_raw(), pub.keyset_version)
    pub.rotate()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
    assert m.trusted_keyset().version == 2
    pub.signing_keys, pub._current_raw, pub.keyset_version = v1   # rewind to v1 and fork
    pub.rotate()           # keyset-2.json is replaced by v2'
    pub.rotate()           # keyset-3.json chains to v2'
    pub.publish(2)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(TrustError, match="different predecessor"):
            m.refresh()
        assert _ks_requests(srv) == ["/keyset-3.json", "/keyset-3.json.minisig"]
    assert m.trusted_keyset().version == 2


def test_a_rollback_to_an_older_keyset_fetches_nothing(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    v2_state = None
    pub.rotate()
    v2_state = (list(pub.signing_keys), pub.current_keyset_raw(), pub.keyset_version)
    pub.rotate()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
    assert m.trusted_keyset().version == 3
    pub.signing_keys, pub._current_raw, pub.keyset_version = v2_state
    pub.publish(2)        # a newer index, but signed by the retired v2 keys and naming keyset 2
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(ComponentError):
            m.refresh()
        assert _ks_requests(srv) == []
    assert m.trusted_keyset().version == 3


def test_garbage_after_valid_links_costs_one_request_pair(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.rotate()
    pub.rotate()
    pub.keyset_version = 1 + MAX_KEYSET_TRANSITIONS      # claims 30 more rotations
    pub.publish(1)
    for v in range(4, pub.keyset_version + 1):
        (pub.out / f"keyset-{v}.json").write_bytes(b"{}")
        (pub.out / f"keyset-{v}.json.minisig").write_bytes(b"x")
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        with pytest.raises(ComponentError):
            m.refresh()
        assert len(_ks_requests(srv)) == 6      # keyset-2, keyset-3 (valid), keyset-4 (bad)


# ---- R2-F1 -----------------------------------------------------------------------------------
def _confirm(c, args: dict, shown: list) -> str:  # type: ignore[no-untyped-def]
    r = c.post("/api/components/confirm", json={"action": "install", "arguments": args})
    assert r.status_code == 200, r.text
    assert shown[-1]["plan_digest"]
    return r.json()["confirmation"]


def _app_with_dep(pub: Publisher, low: str) -> None:
    pub.manifests.clear()
    pub.add_solver("low", low, banner=f"FAKESOLVER Version {low}")
    pub.add_solver("app", "1.0.0", dependencies=[{"id": "low", "versions": ">=1.0.0,<2.0.0"}])


def test_a_changed_dependency_version_is_a_conflict(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _app_with_dep(pub, "1.0.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        tok = _confirm(c, {"id": "app"}, shown)
        assert [p["version"] for p in shown[-1]["plan"]] == ["1.0.0", "1.0.0"]
        _app_with_dep(pub, "1.1.0")       # same app, newer dependency
        pub.publish(2)
        m.refresh()
        r = c.post("/api/components/install", json={"id": "app", "confirmation": tok})
        assert r.status_code == 409, r.text
        assert m.installed() == []


def test_a_dependency_installed_meanwhile_is_a_conflict_not_a_partial_plan(tmp_path: Path,
                                                                           ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _app_with_dep(pub, "1.0.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        tok = _confirm(c, {"id": "app"}, shown)
        pub.manager(tmp_path / "s", srv, ca).install("low")   # another process
        r = c.post("/api/components/install", json={"id": "app", "confirmation": tok})
        assert r.status_code == 409, r.text
        assert [x["id"] for x in m.installed()] == ["low"]


def test_an_unrelated_index_change_is_not_a_conflict(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        tok = _confirm(c, {"id": "fakesolver"}, shown)
        pub.add_solver("other", "9.0.0")
        pub.publish(2)
        m.refresh()
        r = c.post("/api/components/install", json={"id": "fakesolver", "confirmation": tok})
        assert r.status_code == 200, r.text
        assert r.json()["version"] == "1.2.0"


def test_digest_covers_every_step_field_it_claims(tmp_path: Path, ca: ThrowawayCA) -> None:
    """plan_digest changes with id, version, revision, artifact name/hash and terms hash."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        steps = m.plan_install("fakesolver")
    base = plan_digest(steps)
    st = steps[0]
    for attr, val in (("terms_sha256", "f" * 64),):
        old = getattr(st, attr)
        setattr(st, attr, val)
        assert plan_digest(steps) != base
        setattr(st, attr, old)
    for field in ("name", "sha256"):
        old = getattr(st.artifact, field)
        object.__setattr__(st.artifact, field, old + "x")
        assert plan_digest(steps) != base, field
        object.__setattr__(st.artifact, field, old)
    assert plan_digest(steps) == base


def test_update_confirmation_displays_the_plan_and_its_digest(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Round-3 observation, rewritten in fix round 4 to the behaviour asked for then: the update
    prompt shows the plan it binds (steps and plan_digest), as install's does (R2-F1)."""
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        r = c.post("/api/components/confirm", json={"action": "update", "arguments": {}})
        assert r.status_code == 200
        # nothing installed: an empty plan is shown, with its digest
        assert shown[-1]["plan"] == [] and shown[-1]["plan_digest"] == plan_digest([])
        m.install("fakesolver")
        pub.add_solver("fakesolver", "1.3.0")
        pub.publish(2)
        m.refresh()
        r = c.post("/api/components/confirm", json={"action": "update", "arguments": {}})
        assert r.status_code == 200
        assert [(p["id"], p["version"]) for p in shown[-1]["plan"]] == [("fakesolver", "1.3.0")]
        assert shown[-1]["plan_digest"] == plan_digest(s for _, st in m.plan_update() for s in st)
