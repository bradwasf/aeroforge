"""Dependency closure, acceptance per component, scratch transactions (fix round for PR #38).

VC-09/VC-10/VC-11/VC-12 regressions, in addition to the verifier's tests in
``tests/verify_components_*.py``. Throwaway keys and CA only.
"""

from __future__ import annotations

import hashlib
import json
import tarfile
from pathlib import Path

import pytest
from components_helpers import OTHER_PLATFORM, HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.bundle import export_bundle, import_bundle
from aeroforge.components.errors import LicenceBlockedError, PlatformError
from aeroforge.components.store import Store


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _su2(pub: Publisher, *, openmpi: dict | None = None, mpi: dict | None = None) -> None:
    pub.add_solver("openmpi", "5.0.11", banner="FAKESOLVER Version 5.0.11", **(openmpi or {}))
    pub.add_solver("su2-mpi", "8.3.0", banner="FAKESOLVER Version 8.3.0",
                   variant={"family": "su2", "name": "mpi", "summary": "mpi build"},
                   dependencies=[{"id": "openmpi", "versions": ">=5.0.0,<6.0.0"}], **(mpi or {}))


def _downloads(srv: HttpsServer) -> list[str]:
    return [r["path"] for r in srv.requests if r["path"].endswith(".tar.xz")]


def test_plan_lists_the_closure_dependencies_first_without_downloading(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _su2(pub, openmpi={"licence": {"requires_acceptance": True, "terms": "OPENMPI TERMS"}})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        plan = m.plan_install("su2-mpi")
        assert [s.manifest.id for s in plan] == ["openmpi", "su2-mpi"]
        assert plan[0].terms_sha256 == hashlib.sha256(b"OPENMPI TERMS").hexdigest()
        assert plan[1].terms_sha256 is None
        assert plan[0].as_dict()["terms"] == "OPENMPI TERMS"
        assert _downloads(srv) == []
        # the dependency's terms are not accepted by the dependant's acceptance
        with pytest.raises(LicenceBlockedError) as ei:
            m.install("su2-mpi", accept_licence={})
        assert [a["id"] for a in ei.value.acceptances] == ["openmpi"]
        assert _downloads(srv) == [] and not m.installed()
        shown: list[str] = []
        m.install("su2-mpi", accept_licence=True, display=lambda label, terms: shown.append(terms))
        assert shown == ["OPENMPI TERMS"]
        assert {r["id"] for r in m.installed()} == {"openmpi", "su2-mpi"}
        rec = next(r for r in m.installed() if r["id"] == "openmpi")
        acc = json.loads(Path(rec["licence_acceptance"]).read_text())
        assert acc["displayed"] == "displayed-by-manager"
        assert acc["terms_sha256"] == plan[0].terms_sha256


@pytest.mark.parametrize("bad", ["licence", "platform"])
def test_plan_refuses_the_dependant_when_a_dependency_is_refused(tmp_path: Path, ca: ThrowawayCA,
                                                                 bad: str) -> None:
    pub = Publisher(tmp_path)
    if bad == "licence":
        _su2(pub, openmpi={"licence": {"verdict": "needs-review", "reasons": ["test"]}})
        err = LicenceBlockedError
    else:
        _su2(pub, openmpi={"platforms": [OTHER_PLATFORM]})
        err = PlatformError
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        with pytest.raises(err, match=r"su2-mpi .*cannot be installed: its dependency"):
            m.install("su2-mpi", accept_licence=True, display=lambda *_: None)
        assert _downloads(srv) == [] and not m.installed()


def test_bundle_import_by_id_installs_the_dependency_closure(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    _su2(pub)
    pub.add_dataset("unrelated")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("su2-mpi")
        m.install("unrelated")
        b = tmp_path / "b.tar"
        export_bundle(m, b, ["su2-mpi", "unrelated"])
    m2 = pub.manager(tmp_path / "air")
    import_bundle(m2, b, ids=["su2-mpi"])
    assert {r["id"] for r in m2.installed()} == {"openmpi", "su2-mpi"}
    assert all(r["origin"] == "bundle" for r in m2.installed())


def test_bundle_import_refuses_the_dependant_of_a_blocked_dependency(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    _su2(pub, openmpi={"licence": {"verdict": "needs-review", "reasons": ["test"]}})
    pub.publish(1)
    b = tmp_path / "b.tar"
    with tarfile.open(b, "w") as tf:
        for f in sorted(pub.out.iterdir()):
            tf.add(f, arcname=f.name if f.name.startswith("index.json") else f"artifacts/{f.name}")
    m = pub.manager(tmp_path / "air")
    rep = import_bundle(m, b, accept_licence=True, display=lambda *_: None)
    assert not m.installed()
    skipped = {s["component"].split()[0]: s["reason"] for s in rep["skipped"]}
    assert "openmpi" in skipped and "su2-mpi" in skipped
    assert "openmpi" in skipped["su2-mpi"]


def test_scratch_transaction_survives_recovery_while_live(tmp_path: Path) -> None:
    st = Store(tmp_path / "s")
    with st.scratch("detect") as work:
        assert work.parent.parent == st.p("txn")
        (work / "probe").write_text("x")
        st.recover()  # another process recovering the store must not delete it
        assert (work / "probe").is_file()
    assert not work.parent.exists()
    # an abandoned scratch transaction (owner died: the lock is free) is deleted
    txn = st.begin({"op": "scratch", "kind": "detect", "pid": 1})
    (txn / ".live").touch()
    (txn / "work").mkdir()
    st.recover()
    assert not txn.exists()


def test_install_survives_a_concurrent_remove_after_planning(tmp_path: Path, ca: ThrowawayCA) -> None:
    """The record returned by install is read under the lock; a remove by another process
    between planning and that read makes install plan and install again (found by the gate's
    6-process concurrency test: 2 failures in 30 runs before, 0 in 30 after)."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        other = pub.manager(tmp_path / "s", srv, ca)  # a second manager on the same store
        real_plan = m.plan_install
        calls = []

        def plan_then_concurrent_remove(*a, **k):
            steps = real_plan(*a, **k)
            calls.append(len(steps))
            if len(calls) == 1:
                other.remove("fakesolver")  # after planning saw it installed (no steps)
            return steps

        m.plan_install = plan_then_concurrent_remove  # type: ignore[method-assign]
        rec = m.install("fakesolver")
    assert calls == [0, 1]  # second plan reinstalls
    assert rec["id"] == "fakesolver" and m.installed("fakesolver")
