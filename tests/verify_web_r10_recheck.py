"""Independent re-check of web round 10 (RW38-RW45, ``web-verification.md`` §21) on main.

Expectations and results are in ``validation/reports/web-verification.md`` §22. Main merged
round 10 onto the #18/#51 write-ahead store (event announced and appended first, the change
inside the announcement window, ``log.intent`` for staged files and swaps), so these probes
test each RW claim against main's code, not against the feat/web design §21 describes.
Confirmed defects are strict xfails naming their ID (RW46+). In-process only:
``create_app(port=47890)`` with a matching ``base_url``; no socket is bound.
"""

from __future__ import annotations

import errno
import json
import os
import threading
from pathlib import Path

import pytest
import service_toy_plugins as TP
from fastapi.testclient import TestClient

import aeroforge.project.fsutil as fsutil
import aeroforge.project.store as store
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.project import Project
from aeroforge.project.fsutil import ProjectWriteError
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.report import list_reports
from aeroforge.testing import example_aircraft_dict

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX modes and flock")
TOKEN = "v" * 43
AUTH = {"Authorization": "Bearer " + TOKEN}
PORT = 47890  # in-process only; never bound


# =========================================================================================
# helpers
# =========================================================================================
def _svc(tmp: Path, *, second: bool = False, report: bool = False):
    svc = AeroForgeService(tmp / "home", plugins=TP.plugins())
    me = svc.local_session("alice")
    svc.create_project("Demo", model=TP.model_dict(), template="auto", by=me)
    first = svc.list_projects()[0]["head"]
    if second:
        m = TP.model_dict()
        m["meta"]["description"] = "second revision"
        svc.create_revision("demo", m, message="2", by=me)
    rep = svc.generate_report("demo", by=me)["id"] if report else None
    return svc, me, first, rep


def _client(svc: AeroForgeService) -> TestClient:
    app = create_app(svc, session=svc.local_session("alice"), token=TOKEN, port=PORT)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}", raise_server_exceptions=False)


def _root(svc) -> Path:
    return svc.projects_dir / "demo"


def _code(r) -> str:
    try:
        j = r.json()
    except ValueError:
        return ""
    return ((j.get("error") or {}).get("code", "")) if isinstance(j, dict) else ""


def _events(root: Path) -> list[str]:
    return [e["event"] for e in Project.open(root).events()]  # recovery, then verified


def _fresh_integrity(svc) -> tuple[str, str | None]:
    row = AeroForgeService(svc.home, plugins=TP.plugins()).list_projects()[0]
    return row["log_integrity"], row["log_problem"]


_PRIVATE = {".lock", "log.jsonl", "log.head", "log.intent"}


def _state(root: Path) -> dict[str, object]:
    """Every project file (bytes) and directory, without the lock, the log files, hidden
    temporaries and the content-addressed analysis cache ``results/``."""
    out: dict[str, object] = {}
    if not root.exists():
        return {"<none>": None}
    for dp, dns, fns in os.walk(root):
        rel = Path(dp).relative_to(root)
        if any(p.startswith(".") for p in rel.parts) or rel.parts[:1] == ("results",):
            continue
        for d in dns:
            if not d.startswith(".") and not (rel == Path(".") and d == "results"):
                out[str(rel / d) + "/"] = "DIR"
        for fn in fns:
            if fn in _PRIVATE or fn.startswith("."):
                continue
            out[str(rel / fn)] = (Path(dp) / fn).read_bytes()
    return out


def _writes(svc, me, first):
    """name -> (expected event, call) for every synchronous logged write."""
    head = svc.list_projects()[0]["head"]
    g = svc.get_graph_definition("demo")["definition"]
    g["base_seed"] = 4243
    m = TP.model_dict()
    m["meta"]["description"] = "third"
    return {
        "commit": ("revision_created", lambda: svc.create_revision("demo", m, message="3", by=me)),
        "change": (
            "revision_created",
            lambda: svc.propose_change(
                "demo",
                [{"op": "replace", "path": "/meta/description", "value": "z"}],
                message="m",
                by=me,
            ),
        ),
        "set_head": ("head_moved", lambda: svc.set_head("demo", first, by=me)),
        "approve": ("revision_approved", lambda: svc.approve_revision("demo", head, by=me)),
        "graph": ("graph_changed", lambda: svc.set_graph_definition("demo", g, by=me)),
        "experiment_define": (
            "experiment_defined",
            lambda: svc.define_experiment(
                "demo",
                {
                    "name": "e2",
                    "outputs": ["planform.area"],
                    "parameters": [{"path": "/mass/items/pilot/mass", "values": ["70 kg"]}],
                },
                by=me,
            ),
        ),
        "report": ("report_generated", lambda: svc.generate_report("demo", by=me)),
    }


WRITES = ["commit", "change", "set_head", "approve", "graph", "experiment_define", "report"]


# =========================================================================================
# RW38: an error after the bytes are in place
# =========================================================================================
@posix_only
@pytest.mark.parametrize("write", WRITES)
def test_rw38_emfile_on_every_directory_fsync_never_fails_or_hides_a_write(
    tmp_path, monkeypatch, write
):
    """§20's second trigger (EMFILE under load) on main: every directory open of
    ``fsync_dir`` fails. The write must succeed, be logged, and leave a verifying log."""
    svc, me, first, _ = _svc(tmp_path, second=True, report=True)
    root = _root(svc)
    event, call = _writes(svc, me, first)[write]
    n = len(_events(root))
    real_open = os.open
    fired = []

    def op(path, flags, *a, **k):
        if flags == os.O_RDONLY and os.path.isdir(path):
            fired.append(path)
            raise OSError(errno.EMFILE, os.strerror(errno.EMFILE))
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(fsutil.os, "open", op)
    call()
    monkeypatch.undo()
    assert fired, "the injection never fired"
    assert event in _events(root)[n:]
    assert _fresh_integrity(svc) == ("ok", None)


@pytest.mark.parametrize("write", WRITES)
def test_rw38_an_error_after_any_rename_is_decided_on_disk(tmp_path, monkeypatch, write):
    """Generalises the implementer's ``_raise_after`` to every write and to a non-write errno
    (EIO): every rename of a project file (not of a log file, and not inside a hidden
    ``.build-*`` directory) succeeds and then raises. Each write must succeed and be logged:
    the change is on disk, so a refusal would be a change standing behind an error."""
    svc, me, first, _ = _svc(tmp_path, second=True, report=True)
    root = _root(svc)
    event, call = _writes(svc, me, first)[write]
    n, before = len(_events(root)), _state(root)
    real = fsutil.replace
    fired = []

    def rep(src, dst):
        real(src, dst)
        rel = Path(os.path.realpath(dst)).relative_to(os.path.realpath(root)).parts
        if rel[-1] not in ("log.head", "log.intent", "log.jsonl") and not any(
            x.startswith(".") for x in rel
        ):
            fired.append("/".join(rel))
            raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(fsutil, "replace", rep)
    monkeypatch.setattr(store, "replace", rep)
    call()  # no error: the change is on disk
    monkeypatch.undo()
    assert fired, "the injection never fired"
    if write not in ("report", "approve"):  # a regenerated report may be byte-identical
        assert _state(root) != before
    assert event in _events(root)[n:]
    assert _fresh_integrity(svc) == ("ok", None)


@posix_only
@pytest.mark.parametrize("route", ["PUT head", "approve", "POST revisions", "PUT graph"])
def test_rw38_a_write_only_project_dir_is_logged_or_not_made_on_every_route(tmp_path, route):
    """§20's deterministic trigger (project directory 0o300) on four routes."""
    svc, _me, first, _ = _svc(tmp_path, second=True)
    root, c = _root(svc), _client(svc)
    head = svc.list_projects()[0]["head"]
    g = c.get("/api/projects/demo/graph", headers=AUTH).json()["definition"]
    g["base_seed"] = 77
    calls = {
        "PUT head": (
            "head_moved",
            lambda: c.put("/api/projects/demo/head", headers=AUTH, json={"revision": first}),
        ),
        "approve": (
            "revision_approved",
            lambda: c.post(
                f"/api/projects/demo/revisions/{head}/approve", headers=AUTH, json={"note": "n"}
            ),
        ),
        "POST revisions": (
            "revision_created",
            lambda: c.post(
                "/api/projects/demo/revisions",
                headers=AUTH,
                json={
                    "model": TP.model_dict()
                    | {"meta": {**TP.model_dict()["meta"], "description": "w"}},
                    "message": "m",
                },
            ),
        ),
        "PUT graph": (
            "graph_changed",
            lambda: c.put("/api/projects/demo/graph", headers=AUTH, json=g),
        ),
    }
    event, call = calls[route]
    n, before = len(_events(root)), _state(root)
    os.chmod(root, 0o300)
    try:
        r = call()
    finally:
        os.chmod(root, 0o755)
    logged = event in _events(root)[n:]
    assert _fresh_integrity(svc) == ("ok", None), (r.status_code, r.text[:200])
    if r.status_code < 300:
        assert logged, r.text[:200]
    else:
        assert (r.status_code, _code(r)) == (409, "project_unwritable"), r.text[:200]
        assert _state(root) == before and not logged
        assert str(tmp_path) not in r.text


@posix_only
def test_rw38_retargeted_commit_into_a_write_only_revisions_dir(tmp_path):
    """The retarget §21 asks for: a typed refusal with nothing written, or a logged success
    (as the sibling ``put_head`` test accepts). On main it is the refusal."""
    svc, me, _first, _ = _svc(tmp_path)
    root = _root(svc)
    m = TP.model_dict()
    m["meta"]["description"] = "rw38"
    n, before = len(_events(root)), _state(root)
    os.chmod(root / "revisions", 0o300)
    try:
        try:
            svc.create_revision("demo", m, message="m", by=me)
            refused = None
        except ProjectWriteError as e:
            refused = e
    finally:
        os.chmod(root / "revisions", 0o755)
    logged = "revision_created" in _events(root)[n:]
    if refused is None:
        assert logged
    else:
        assert _state(root) == before and not logged
        assert refused.filename == "revisions"
    assert _fresh_integrity(svc) == ("ok", None)


def test_rw38_the_final_log_head_advance_failing_is_a_completed_logged_write(tmp_path, monkeypatch):
    """The announcement lands; the advance of ``log.head`` after the change fails before its
    rename (ENOSPC, once). The write is done: no error, the event is in the log, the head
    moved, and the next recovery adopts the line. The record is never cut."""
    svc, me, first, _ = _svc(tmp_path, second=True)
    root = _root(svc)
    log0 = (root / "log.jsonl").read_bytes()
    real = store.atomic_write
    failed = []

    def aw(path, data):
        if Path(path).name == "log.head" and b" " not in data and not failed:
            failed.append(data)  # the first advance (an announcement holds a space)
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real(path, data)

    monkeypatch.setattr(store, "atomic_write", aw)
    svc.set_head("demo", first, by=me)
    monkeypatch.undo()
    assert failed
    assert (root / "log.jsonl").read_bytes().startswith(log0)
    assert "head_moved" in _events(root)
    assert Project.open(root).head == first
    assert _fresh_integrity(svc) == ("ok", None)


def test_rw38_no_op_head_move_in_a_read_only_project_writes_nothing(tmp_path):
    """The ``_write_landed`` no-op fix, as main has it (``_land``): a head move to the same
    head in a read-only project is refused before any write and leaves every file as it was,
    including the log files."""
    svc, _me, first, _ = _svc(tmp_path)
    root = _root(svc)
    (root / ".lock").touch()
    files = {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()}
    saved = {str(root): 0o755}
    os.chmod(root, 0o555)
    try:
        r = _client(svc).put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    finally:
        os.chmod(root, saved[str(root)])
    assert (r.status_code, _code(r)) == (409, "project_unwritable"), r.text[:200]
    assert {p.name: p.read_bytes() for p in root.iterdir() if p.is_file()} == files
    assert _fresh_integrity(svc) == ("ok", None)


def test_rw38_head_move_whose_project_json_write_never_lands_is_logged_and_completed(
    tmp_path, monkeypatch
):
    """Write-ahead consequence on main (observation O1 of §22): the event is appended, then
    ``project.json`` cannot be written (ENOSPC before the rename). The caller is refused
    (409), yet the event is logged and the next recovery completes the move, so the head
    moves after a refusal. The log stays consistent; the refusal must not claim that nothing
    was changed."""
    svc, _me, first, _ = _svc(tmp_path, second=True)
    root, c = _root(svc), _client(svc)
    real = store.atomic_write

    def aw(path, data):
        if Path(path).name == "project.json":
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real(path, data)

    monkeypatch.setattr(store, "atomic_write", aw)
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    monkeypatch.undo()
    assert (r.status_code, _code(r)) == (409, "project_unwritable"), r.text[:200]
    assert "nothing was changed" not in r.text
    assert _fresh_integrity(svc) == ("ok", None)
    assert Project.open(root).head == first  # completed by recovery
    assert "head_moved" in _events(root)


# =========================================================================================
# RW39: a refused create / experiment definition leaves nothing
# =========================================================================================
@pytest.mark.parametrize(
    "step", ["creation-record", "project.json", "log.jsonl", "log.head", "mkdir-reports"]
)
def test_rw39_a_create_refused_at_any_step_leaves_no_directory(tmp_path, monkeypatch, step):
    svc = AeroForgeService(tmp_path / "home")
    c = _client(svc)
    svc.projects_dir.mkdir(parents=True)
    real_aw, real_mkdir = store.atomic_write, Path.mkdir

    def aw(path, data):
        name = Path(path).name
        if (step == "creation-record" and name == store.CREATION_RECORD) or name == step:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real_aw(path, data)

    def mkdir(self, *a, **k):
        if step == "mkdir-reports" and self.name == "reports":
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        return real_mkdir(self, *a, **k)

    monkeypatch.setattr(store, "atomic_write", aw)
    monkeypatch.setattr(Path, "mkdir", mkdir)
    r = c.post("/api/projects", headers=AUTH, json={"name": "Neu"})
    monkeypatch.undo()
    assert (r.status_code, _code(r)) == (409, "project_unwritable"), r.text[:200]
    assert str(tmp_path) not in r.text
    assert not (svc.projects_dir / "neu").exists()
    assert c.get("/api/projects", headers=AUTH).json() == []
    assert c.post("/api/projects", headers=AUTH, json={"name": "Neu"}).status_code == 201


@pytest.mark.xfail(
    strict=True,
    reason=(
        "RW46 (Medium): create_project checks that the directory is free outside any lock, and "
        "Project.create checks project.json before taking the project lock; the losing creator "
        "of a same-name race then fails and RW39's rollback (shutil.rmtree(root)) deletes the "
        "winner's committed project, which was already answered 201."
    ),
)
def test_rw46_a_losing_same_name_create_never_deletes_the_winners_project(tmp_path, monkeypatch):
    a = AeroForgeService(tmp_path / "home")
    b = AeroForgeService(tmp_path / "home")
    real = store.Project.create.__func__
    once = []

    def create(cls, root, name, **kw):
        if not once:  # B passed its free-name check; A creates the project now
            once.append(1)
            a.create_project("Race", model=example_aircraft_dict(), by=a.local_session("al"))
        return real(cls, root, name, **kw)

    monkeypatch.setattr(store.Project, "create", classmethod(create))
    with pytest.raises(Exception):  # noqa: B017 - B must lose; how it loses is not the point
        b.create_project("Race", by=b.local_session("bob"))
    monkeypatch.undo()
    assert (a.projects_dir / "race" / "project.json").exists()
    assert a.list_projects()[0]["log_integrity"] == "ok"


@pytest.mark.xfail(
    strict=True,
    reason=(
        "RW46 (Medium): two concurrent POST /projects with the same name: one answers 201, "
        "the other fails, and the 201 project is deleted by the loser's rollback."
    ),
)
def test_rw46_concurrent_same_name_creates_over_http_keep_the_created_project(tmp_path):
    lost = []
    for i in range(20):
        svc = AeroForgeService(tmp_path / f"h{i}")
        app = create_app(svc, session=svc.local_session("alice"), token=TOKEN, port=PORT)
        clients = [
            TestClient(app, base_url=f"http://127.0.0.1:{PORT}", raise_server_exceptions=False)
            for _ in range(2)
        ]
        bar, codes = threading.Barrier(2), [0, 0]

        def go(k, clients=clients, bar=bar, codes=codes):
            bar.wait()
            codes[k] = (
                clients[k].post("/api/projects", headers=AUTH, json={"name": "Race"}).status_code
            )

        ts = [threading.Thread(target=go, args=(k,)) for k in range(2)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(60)
        if 201 in codes and not (svc.projects_dir / "race" / "project.json").exists():
            lost.append(tuple(codes))
    assert not lost, (len(lost), lost)


@pytest.mark.parametrize("where", ["append", "stage", "mkdir"])
def test_rw39_a_refused_first_experiment_definition_leaves_nothing(tmp_path, monkeypatch, where):
    svc, _me, _first, _ = _svc(tmp_path)
    root = _root(svc)
    before = _state(root)
    real_mkstemp, real_mkdir = store.tempfile.mkstemp, Path.mkdir
    if where == "append":
        monkeypatch.setattr(
            store, "append_line", lambda *a, **k: (_ for _ in ()).throw(OSError(errno.ENOSPC, "x"))
        )
    elif where == "stage":

        def mk(*a, **k):
            if Path(k.get("dir", "")).name.startswith("exp-"):
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            return real_mkstemp(*a, **k)

        monkeypatch.setattr(store.tempfile, "mkstemp", mk)
    else:

        def mkdir(self, *a, **k):
            if self.name.startswith("exp-"):
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
            return real_mkdir(self, *a, **k)

        monkeypatch.setattr(Path, "mkdir", mkdir)
    r = _client(svc).post(
        "/api/projects/demo/experiments",
        headers=AUTH,
        json={
            "name": "e",
            "outputs": ["planform.area"],
            "parameters": [{"path": "/mass/items/pilot/mass", "values": ["80 kg"]}],
        },
    )
    monkeypatch.undo()
    assert (r.status_code, _code(r)) == (409, "project_unwritable"), r.text[:200]
    assert _state(root) == before
    assert not (root / "experiments").exists()
    assert _fresh_integrity(svc) == ("ok", None)


# =========================================================================================
# RW40: the swap's second rename
# =========================================================================================
@pytest.mark.parametrize("errno_", [errno.ENOSPC, errno.EIO])
def test_rw40_a_failed_second_rename_keeps_the_previous_report_listed(
    tmp_path, monkeypatch, errno_
):
    svc, me, _first, rep = _svc(tmp_path, report=True)
    root = _root(svc)
    files = {p.name: p.read_bytes() for p in (root / "reports" / rep).iterdir() if p.is_file()}
    n = len(_events(root))
    real = os.replace
    fired = []

    def rep_(src, dst, *a, **k):
        if Path(src).name.startswith(".build-") and Path(dst).name == rep:
            fired.append(1)
            raise OSError(errno_, os.strerror(errno_))
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", rep_)
    with pytest.raises(OSError) as ei:
        svc.generate_report("demo", by=me)
    monkeypatch.undo()
    assert fired
    assert isinstance(ei.value, ProjectWriteError) == (errno_ == errno.ENOSPC)
    assert str(tmp_path) not in str(ei.value)
    assert [x["id"] for x in svc.list_reports("demo")] == [rep]
    assert {
        p.name: p.read_bytes() for p in (root / "reports" / rep).iterdir() if p.is_file()
    } == files
    assert not [p.name for p in (root / "reports").iterdir() if p.name.startswith(".")]
    # write-ahead: the event may be in the log, but only with a recovery record that says the
    # swap was not applied
    new = list(Project.open(root).events())[n:]
    if any(e["event"] == "report_generated" for e in new):
        effects = [e.get("effect") or {} for e in new if e["event"] == "log_recovered"]
        assert [x.get("outcome") for x in effects if x.get("kind") == "swap"] and all(
            x.get("outcome") not in ("applied", "completed")
            for x in effects
            if x.get("kind") == "swap"
        ), new
    assert _fresh_integrity(svc) == ("ok", None)


# =========================================================================================
# RW41: a hash-valid revision whose model does not validate
# =========================================================================================
def _bad_model_revision(root: Path, first: str) -> str:
    doc = json.loads((root / "revisions" / f"{first}.json").read_bytes())
    doc["model"] = {"meta": {"name": "x"}, "not_a_model_field": 1}
    rid = sha256_hex(doc)
    (root / "revisions" / f"{rid}.json").write_bytes(canonical_json(doc).encode())
    return rid


def test_rw41_an_invalid_model_head_is_refused_and_every_model_route_answers_422(tmp_path):
    svc, _me, first, _ = _svc(tmp_path)
    root, c = _root(svc), _client(svc)
    rid = _bad_model_revision(root, first)
    store._VALID_MODELS.discard(rid)
    for ref in (rid, rid[:12]):
        r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": ref})
        assert r.status_code in (404, 422) and Project.open(root).head == first, r.text[:200]
    pj = root / "project.json"  # planted as head behind the store's back
    doc = json.loads(pj.read_text())
    doc["head"] = rid
    pj.write_text(json.dumps(doc))
    for u in ("", "/model", "/results", "/compliance", "/graph/status", "/history"):
        r = c.get(f"/api/projects/demo{u}", headers=AUTH)
        assert (r.status_code, _code(r)) == (422, "project_unreadable"), (u, r.text[:200])
        assert str(tmp_path) not in r.text


# =========================================================================================
# RW42 / RW44: no absolute path in answers
# =========================================================================================
@posix_only
@pytest.mark.parametrize("kind", ["mode-000", "directory", "symlink-loop"])
def test_rw42_an_unreadable_project_json_names_no_path(tmp_path, kind):
    svc, _me, _first, _ = _svc(tmp_path)
    c, pj = _client(svc), _root(svc) / "project.json"
    keep = pj.read_bytes()
    if kind == "mode-000":
        os.chmod(pj, 0)
    elif kind == "directory":
        pj.unlink()
        pj.mkdir()
    else:
        pj.unlink()
        pj.symlink_to(pj)
    try:
        texts = [
            c.get("/api/projects/demo", headers=AUTH).text,
            c.get("/api/projects", headers=AUTH).text,
        ]
    finally:
        if kind == "mode-000":
            os.chmod(pj, 0o644)
        elif kind == "directory":
            pj.rmdir()
        else:
            pj.unlink()
        pj.write_bytes(keep)
    assert not [t for t in texts if str(tmp_path) in t], texts


@pytest.mark.xfail(
    strict=True,
    reason=(
        "RW47 (Low): RW42 covers OSError only. Project.open's ValueError "
        "f'{root} is not an AeroForge project' reaches _open's 422 and the listing's error "
        "verbatim, so a project.json with a foreign 'format' discloses the absolute path."
    ),
)
def test_rw47_a_foreign_format_project_json_names_no_path(tmp_path):
    svc, _me, _first, _ = _svc(tmp_path)
    c, pj = _client(svc), _root(svc) / "project.json"
    doc = json.loads(pj.read_text())
    doc["format"] = "something-else"
    pj.write_text(json.dumps(doc))
    texts = [
        c.get("/api/projects/demo", headers=AUTH).text,
        c.get("/api/projects", headers=AUTH).text,
    ]
    assert not [t for t in texts if str(tmp_path) in t], texts


@posix_only
@pytest.mark.xfail(
    strict=True,
    reason=(
        "RW48 (Low): list_projects puts f'{type(e).__name__}: {e}' into a row's error, so an "
        "OSError raised by _summary (approvals/ unreadable) carries the absolute path; GET of "
        "the same project answers 500 instead of a typed 422."
    ),
)
def test_rw48_an_unreadable_approvals_dir_is_typed_and_names_no_path(tmp_path):
    svc, _me, _first, _ = _svc(tmp_path)
    c, ap = _client(svc), _root(svc) / "approvals"
    os.chmod(ap, 0)
    try:
        lst = c.get("/api/projects", headers=AUTH)
        one = c.get("/api/projects/demo", headers=AUTH)
    finally:
        os.chmod(ap, 0o755)
    assert str(tmp_path) not in lst.text, lst.text[:300]
    assert one.status_code in (409, 422), (one.status_code, one.text[:200])


@posix_only
def test_rw44_every_job_kind_in_a_read_only_project_names_no_path(tmp_path):
    svc, me, _first, _ = _svc(tmp_path)
    exp = svc.define_experiment(
        "demo",
        {
            "name": "e",
            "outputs": ["planform.area"],
            "parameters": [{"path": "/mass/items/pilot/mass", "values": ["80 kg"]}],
        },
        by=me,
    )["id"]
    saved = {}
    for dp, dns, _ in os.walk(svc.projects_dir):
        for x in [dp, *(os.path.join(dp, d) for d in dns)]:
            saved[x] = os.stat(x).st_mode & 0o7777
    for x in sorted(saved, key=len, reverse=True):
        os.chmod(x, 0o555)
    try:
        jobs = [
            svc.run_analyses("demo", by=me, wait=True, timeout=60),
            svc.run_experiment("demo", exp, by=me, wait=True, timeout=60),
        ]
        try:
            jobs.append(svc.generate_report("demo", by=me))
        except ProjectWriteError as e:
            jobs.append({"state": "failed", "error": str(e)})
    finally:
        for x in sorted(saved, key=len):
            os.chmod(x, saved[x])
    for j in jobs:
        assert j.get("state") == "failed", j
        assert str(tmp_path) not in (j.get("error") or ""), j.get("error")


@pytest.mark.xfail(
    strict=True,
    reason=(
        "RW50 (Info): runs._job_error maps write errnos and store errors, but formats any other "
        "OSError (ENOENT, ENOTDIR, EIO, EEXIST) with str(e), which holds its absolute filename. "
        "No reachable job trigger was found (the synchronous estimate fails first), so Info."
    ),
)
def test_rw50_job_error_text_for_non_write_errnos_names_no_path():
    from aeroforge.service.runs import _job_error

    for e in (
        FileNotFoundError(errno.ENOENT, "No such file or directory", "/home/u/p/x"),
        NotADirectoryError(errno.ENOTDIR, "Not a directory", "/home/u/p/results/r"),
        OSError(errno.EIO, "Input/output error", "/home/u/p/y"),
    ):
        assert "/home/u" not in _job_error(e), _job_error(e)


# =========================================================================================
# RW43: the lock-free None row is re-checked
# =========================================================================================
def test_rw43_a_none_row_for_a_listed_report_is_rechecked_under_the_lock(tmp_path, monkeypatch):
    svc, _me, _first, rep = _svc(tmp_path, report=True)
    ev = _root(svc) / "reports" / rep / "evidence.json"
    real = Path.is_file
    seen = []

    def is_file(self):
        if self == ev:
            seen.append(1)
            if len(seen) == 1:
                return False
        return real(self)

    monkeypatch.setattr(Path, "is_file", is_file)
    assert [r["id"] for r in list_reports(svc, "demo")] == [rep]
    assert len(seen) >= 2  # looked at again, under the lock


def test_rw43_listings_racing_two_regenerators_never_miss_the_report(tmp_path):
    svc, me, _first, rep = _svc(tmp_path, report=True)
    stop = threading.Event()
    errs: list[BaseException] = []

    def regen():
        while not stop.is_set():
            try:
                svc.generate_report("demo", by=me)
            except BaseException as e:
                errs.append(e)
                return

    ts = [threading.Thread(target=regen) for _ in range(2)]
    for t in ts:
        t.start()
    misses = listings = 0
    try:
        import time

        end = time.monotonic() + 6.0
        while time.monotonic() < end:
            ids = [r["id"] for r in list_reports(svc, "demo")]
            listings += 1
            misses += rep not in ids
    finally:
        stop.set()
        for t in ts:
            t.join(60)
    assert not errs, errs
    assert listings > 50 and misses == 0, (listings, misses)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "RW49 (Info, pre-existing): _report_row json.loads a report's evidence.json unguarded, "
        "so one report whose evidence.json is not JSON makes the whole reports listing a 500 "
        "(O14 guards crafted entries, not unparsable files)."
    ),
)
def test_rw49_one_unparsable_evidence_file_does_not_break_the_listing(tmp_path):
    svc, _me, _first, rep = _svc(tmp_path, report=True)
    (_root(svc) / "reports" / rep / "evidence.json").write_text("{")
    r = _client(svc).get("/api/projects/demo/reports", headers=AUTH)
    assert r.status_code == 200, (r.status_code, r.text[:200])


# =========================================================================================
# RW45: write errnos outside the lock are typed
# =========================================================================================
@posix_only
@pytest.mark.parametrize("where", ["projects-dir", "project", "experiments-dir"])
def test_rw45_writes_refused_outside_the_lock_are_typed(tmp_path, where):
    svc, me, _first, _ = _svc(tmp_path)
    c = _client(svc)
    if where == "experiments-dir":
        svc.define_experiment(
            "demo",
            {
                "name": "e",
                "outputs": ["planform.area"],
                "parameters": [{"path": "/mass/items/pilot/mass", "values": ["80 kg"]}],
            },
            by=me,
        )
    target = {
        "projects-dir": svc.projects_dir,
        "project": _root(svc),
        "experiments-dir": _root(svc) / "experiments",
    }[where]
    (_root(svc) / ".lock").touch()
    os.chmod(target, 0o555)
    try:
        rs = (
            [c.post("/api/projects", headers=AUTH, json={"name": "Other"})]
            if where == "projects-dir"
            else []
        )
        rs.append(
            c.post(
                "/api/projects/demo/experiments",
                headers=AUTH,
                json={
                    "name": "e9",
                    "outputs": ["planform.area"],
                    "parameters": [{"path": "/mass/items/pilot/mass", "values": ["71 kg"]}],
                },
            )
        )
    finally:
        os.chmod(target, 0o755)
    for r in rs:
        if where == "projects-dir" and r is rs[-1]:
            continue  # the project itself is writable here
        assert (r.status_code, _code(r)) == (409, "project_unwritable"), r.text[:200]
        assert str(tmp_path) not in r.text


# =========================================================================================
# Security surface (sanity, not part of round 10)
# =========================================================================================
def test_security_host_header_token_and_csp_still_hold(tmp_path):
    svc = AeroForgeService(tmp_path / "home")
    c = _client(svc)
    assert c.get("/api/projects").status_code == 401
    assert (
        c.get("/api/projects", headers={"Authorization": "Bearer " + "x" * 43}).status_code == 401
    )
    assert c.get("/api/projects", headers=AUTH).status_code == 200
    for host in ("evil.example", f"127.0.0.1.evil.example:{PORT}", f"localhost:{PORT + 1}"):
        r = c.get("/api/projects", headers={**AUTH, "Host": host})
        assert r.status_code in (400, 421), (host, r.status_code)
    r = c.get("/", headers=AUTH)
    csp = r.headers.get("content-security-policy", "")
    if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
        assert "default-src" in csp and "'unsafe-eval'" not in csp, csp
