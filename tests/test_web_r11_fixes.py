"""Implementer regression tests for web items RW46-RW50 and the component follow-up C-R7-1. The verifier's reproducers are in
``tests/verify_web_r10_recheck.py`` and ``tests/verify_components_r6_recheck.py``; these pin
the fixes beyond them. In-process only: no server is bound, no network."""

from __future__ import annotations

import errno
import json
import os
import threading
from pathlib import Path

import pytest
import service_toy_plugins as TP
from fastapi import FastAPI
from fastapi.testclient import TestClient

from aeroforge.project import ProjectExistsError
from aeroforge.project.store import Project
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ConflictError
from aeroforge.service.report import list_reports
from aeroforge.service.runs import _job_error

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
TOKEN = "w" * 43
AUTH = {"Authorization": "Bearer " + TOKEN}
PORT = 47890  # in-process only; never bound


def _client(svc: AeroForgeService) -> TestClient:
    app = create_app(svc, session=svc.local_session("alice"), token=TOKEN, port=PORT)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}", raise_server_exceptions=False)


def _code(r) -> str:
    j = r.json()
    return ((j.get("error") or {}).get("code", "")) if isinstance(j, dict) else ""


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(f.relative_to(root)): f.read_bytes() for f in sorted(root.rglob("*")) if f.is_file()
    }


# =========================================================================================
# RW46: of two same-name creators only the one that made the directory may remove it
# =========================================================================================
def test_rw46_an_exclusive_create_refuses_any_existing_directory_and_leaves_it(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / "log.creating").write_text("another creator's staged record\n")
    before = _tree(root)
    with pytest.raises(ProjectExistsError):
        Project.create(root, "X", exclusive=True)
    assert _tree(root) == before  # nothing written, nothing removed
    empty = tmp_path / "e"
    empty.mkdir()
    with pytest.raises(ProjectExistsError):  # even an empty directory is someone's claim
        Project.create(empty, "X", exclusive=True)
    assert empty.is_dir()


def test_rw46_a_non_exclusive_create_still_fills_an_existing_empty_directory(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    Project.create(root, "X")
    assert Project.open(root).name == "X"
    with pytest.raises(ProjectExistsError) as ei:  # still a FileExistsError, and path-free
        Project.create(root, "Y")
    assert isinstance(ei.value, FileExistsError) and str(tmp_path) not in str(ei.value)


def test_rw46_a_directory_claimed_after_the_free_check_is_a_conflict_and_kept(
    tmp_path, monkeypatch
):
    """Another creator's half-made directory appears between create_project's free-name
    check and its own create: the answer is the duplicate-name conflict, and the other
    creator's files are untouched (before the fix they were removed by the rollback)."""
    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    svc.projects_dir.mkdir(parents=True)
    other = svc.projects_dir / "neu"
    real_mkdir = Path.mkdir

    def mkdir(self, *a, **k):
        r = real_mkdir(self, *a, **k)
        if self == svc.projects_dir and not other.exists():
            real_mkdir(other)
            (other / "log.creating").write_text("in flight\n")
        return r

    monkeypatch.setattr(Path, "mkdir", mkdir)
    with pytest.raises(ConflictError, match="already exists"):
        svc.create_project("Neu", by=me)
    monkeypatch.undo()
    assert (other / "log.creating").read_text() == "in flight\n"


def test_rw46_a_duplicate_name_answers_409_conflict_sequentially_and_racing(tmp_path):
    svc = AeroForgeService(tmp_path / "seq")
    c = _client(svc)
    assert c.post("/api/projects", headers=AUTH, json={"name": "Race"}).status_code == 201
    r = c.post("/api/projects", headers=AUTH, json={"name": "Race"})
    assert (r.status_code, _code(r)) == (409, "conflict"), r.text[:200]
    assert str(tmp_path) not in r.text
    for i in range(8):
        svc = AeroForgeService(tmp_path / f"h{i}")
        clients = [_client(svc) for _ in range(2)]
        bar, out = threading.Barrier(2), [None, None]

        def go(k, clients=clients, bar=bar, out=out):
            bar.wait()
            out[k] = clients[k].post("/api/projects", headers=AUTH, json={"name": "Race"})

        ts = [threading.Thread(target=go, args=(k,)) for k in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        got = sorted((r.status_code, _code(r)) for r in out)
        assert got[0][0] == 201 and got[1] == (409, "conflict"), got
        rows = svc.list_projects()
        assert [(x["id"], x["log_integrity"]) for x in rows] == [("race", "ok")], rows


def test_rw46_a_project_dir_ignores_the_windows_verbatim_prefix_of_a_racing_resolve(
    tmp_path, monkeypatch
):
    """#220: on Windows, ``Path.resolve`` of a project folder whose ``projects`` folder another
    request creates at the same moment can come back with the ``\\\\?\\`` prefix that a resolve
    of the ``projects`` folder itself does not have (``ntpath.realpath`` keeps the prefix when
    its two lookups fail differently). ``project_dir`` must still see the folder inside
    ``projects``: before the fix the comparison failed and the duplicate create answered
    ``422 invalid_request``. Simulated here on any OS: the resolve of the project folder returns
    the prefixed form, as the Windows race does (tests/test_windows_only.py reproduces the race
    itself on Windows)."""
    from aeroforge.service import paths

    projects = tmp_path / "projects"
    real_resolve = Path.resolve

    def resolve(self, strict=False):
        r = real_resolve(self, strict=strict)
        return Path("\\\\?\\" + str(r)) if self.name == "race" else r

    monkeypatch.setattr(paths, "_WINDOWS", True)
    monkeypatch.setattr(Path, "resolve", resolve)
    got = paths.project_dir(projects, "race")
    monkeypatch.undo()
    assert got == (tmp_path / "projects").resolve() / "race"


def test_plain_windows_path_drops_only_a_leading_verbatim_prefix():
    from aeroforge.service.paths import plain_windows_path

    assert plain_windows_path("\\\\?\\C:\\h\\projects\\race") == "C:\\h\\projects\\race"
    assert plain_windows_path("\\\\?\\UNC\\srv\\share\\p") == "\\\\srv\\share\\p"
    assert plain_windows_path("C:\\h\\p") == "C:\\h\\p"
    assert plain_windows_path("/h/p") == "/h/p"
    assert plain_windows_path("C:\\x\\\\?\\y") == "C:\\x\\\\?\\y"


# =========================================================================================
# RW47 / RW48: typed, path-free project errors
# =========================================================================================
def test_rw47_a_foreign_format_names_no_path(tmp_path):
    root = tmp_path / "p"
    Project.create(root, "X")
    doc = json.loads((root / "project.json").read_text())
    doc["format"] = "other"
    (root / "project.json").write_text(json.dumps(doc))
    with pytest.raises(ValueError) as ei:
        Project.open(root)
    assert str(tmp_path) not in str(ei.value) and "format" in str(ei.value)


@posix_only
def test_rw48_the_listing_row_of_an_unreadable_approvals_dir_is_typed(tmp_path):
    svc = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    me = svc.local_session("alice")
    svc.create_project("Demo", model=TP.model_dict(), template="auto", by=me)
    svc.create_project("Other", by=me)
    ap = svc.projects_dir / "demo" / "approvals"
    os.chmod(ap, 0)
    try:
        rows = {r["id"]: r for r in svc.list_projects()}
        r = _client(svc).get("/api/projects/demo", headers=AUTH)
    finally:
        os.chmod(ap, 0o755)
    assert rows["demo"]["error"].startswith("ProjectUnreadableError: project 'demo' cannot be")
    assert str(tmp_path) not in rows["demo"]["error"]
    assert rows["other"].get("error") is None  # one unreadable project hides no other
    assert (r.status_code, _code(r)) == (422, "project_unreadable"), r.text[:200]
    assert str(tmp_path) not in r.text


# =========================================================================================
# RW49: a damaged evidence.json leaves the listing working
# =========================================================================================
@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"revision": {"id": 5}, "content_sha256": "x", "volatile": {"generated_at": "t"}}',
        '{"revision": "r", "content_sha256": "x", "volatile": {"generated_at": "t"}}',
        '{"revision": {"id": "r"}, "content_sha256": "x", "volatile": {}}',
        '{"revision": {"id": "r"}, "compare_to": 7, "content_sha256": "x",'
        ' "volatile": {"generated_at": "t"}}',
    ],
)
def test_rw49_a_damaged_evidence_file_is_left_out_and_the_others_listed(tmp_path, content):
    svc = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    me = svc.local_session("alice")
    svc.create_project("Demo", model=TP.model_dict(), template="auto", by=me)
    first = svc.list_projects()[0]["head"]
    good = svc.generate_report("demo", by=me)["id"]
    m = TP.model_dict()
    m["meta"]["description"] = "second"
    svc.create_revision("demo", m, message="2", by=me)
    bad = svc.generate_report("demo", by=me)["id"]
    assert good != bad and first
    (svc.projects_dir / "demo" / "reports" / bad / "evidence.json").write_text(content)
    assert [r["id"] for r in list_reports(svc, "demo")] == [good]
    r = _client(svc).get("/api/projects/demo/reports", headers=AUTH)
    assert r.status_code == 200 and [x["id"] for x in r.json()] == [good], r.text[:200]


# =========================================================================================
# RW50: job error text for any OSError names no path
# =========================================================================================
def test_rw50_job_errors_keep_the_errno_text_and_drop_the_filename():
    e = FileExistsError(errno.EEXIST, "File exists", "/home/u/p/x")
    assert _job_error(e) == "FileExistsError: File exists"
    e2 = OSError(errno.EIO, None, "/home/u/p/y")  # no strerror: the errno's own text
    assert _job_error(e2) == f"OSError: {os.strerror(errno.EIO)}"
    assert _job_error(ValueError("plain")) == "ValueError: plain"


# =========================================================================================
# C-R7-1: an OSError from the components API is a typed 409 naming no path
# =========================================================================================
def test_c_r7_1_an_oserror_from_a_component_action_is_a_409_without_a_path():
    from aeroforge.components.service_api import build_router

    class Manager:
        def verify(self, _id, smoke=True):
            raise OSError(errno.ENOSPC, "No space left on device", "/abs/store/objects/x")

    app = FastAPI()
    app.include_router(build_router(lambda: Manager(), lambda: None), prefix="/api")
    r = TestClient(app, raise_server_exceptions=False).get("/api/components/verify")
    assert r.status_code == 409, r.text[:200]
    assert "No space left on device" in r.text and "/abs/store" not in r.text


def test_exclusive_rollback_keeps_a_project_another_creator_wrote_into_the_claim(tmp_path, monkeypatch):
    """Re-check of #133, N2: when a non-exclusive creator fills the directory an exclusive create
    claimed, the exclusive call is refused and must not remove the other creator's project."""
    from aeroforge.project import ProjectExistsError
    from aeroforge.project.store import Project

    root = tmp_path / "p"
    real = Project._create_in.__func__

    def interleave(cls, r, name, clock):
        monkeypatch.setattr(Project, "_create_in", classmethod(real))
        Project.create(r, "B")
        return real(cls, r, name, clock)

    monkeypatch.setattr(Project, "_create_in", classmethod(interleave))
    with pytest.raises(ProjectExistsError):
        Project.create(root, "A", exclusive=True)
    assert Project.open(root).name == "B"
