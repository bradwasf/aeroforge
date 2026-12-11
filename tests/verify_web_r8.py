"""Independent re-check of round 8 (RW22-RW26 and the RW22 retarget) at 1d68808.

Expectations E1-E10 are in ``validation/reports/web-verification.md`` §18.1, written and
committed before these tests ran. Open defects are strict xfails naming their ID (§18.4).
Live servers use ports 47880-47889 (checked free first); 47610/47611 are never bound.
"""

from __future__ import annotations

import errno
import io
import json
import logging
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

import anyio
import pytest
from fastapi.testclient import TestClient

import aeroforge.project.fsutil as fsutil
import aeroforge.project.store as store
from aeroforge.project.fsutil import LockFileError, ProjectLock
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.report import list_reports
from aeroforge.testing import example_aircraft_dict
from aeroforge.textsafe import PrintableLogFilter

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX modes, FIFOs, symlinks and flock")
EVIL = "\x1b]0;owned\x07\x1b[2J\x9b31m‮"
_RAW = re.compile(rb"\x1b|\x07|\xc2[\x80-\x9f]|\xe2\x80\xae")  # ESC, BEL, C1, RLO (UTF-8)
_RAW_S = re.compile("[\x1b\x07\x80-\x9f‮]")
TOKEN = "t" * 43
AUTH = {"Authorization": "Bearer " + TOKEN}
PORTS = range(47880, 47890)  # this round's ports; 47610/47611 are never bound
MARK = "QQHEADQQ"  # a unique marker inside crafted heads, to detect an echo


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env.pop("PYTHONPATH", None)
    return env


def _svc(tmp: Path, *, second: bool = False, report: bool = False):
    svc = AeroForgeService(tmp / "home")
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    first = svc.list_projects()[0]["head"]
    if second:
        m = example_aircraft_dict()
        m["meta"]["description"] = "second revision"
        svc.create_revision("demo", m, message="2", by=me)
    rep = svc.generate_report("demo", by=me)["id"] if report else None
    return svc, me, first, rep


def _client(svc: AeroForgeService) -> TestClient:
    # create_app(port=) must match base_url's port, or every route answers 421 bad_host
    app = create_app(svc, session=svc.local_session("alice"), token=TOKEN, port=47880)
    return TestClient(app, base_url="http://127.0.0.1:47880", raise_server_exceptions=False)


def _root(svc: AeroForgeService) -> Path:
    return svc.projects_dir / "demo"


def _head(svc: AeroForgeService, value: object = ...) -> object:
    pj = _root(svc) / "project.json"
    doc = json.loads(pj.read_text())
    if value is not ...:
        doc["head"] = value
        pj.write_text(json.dumps(doc))
    return doc["head"]


def _code(r) -> str:
    try:
        j = r.json()
    except ValueError:
        return ""
    return ((j.get("error") or {}).get("code", "")) if isinstance(j, dict) else ""


_BODIES = {
    "POST /api/projects/{project}/revisions": lambda rid: {"model": example_aircraft_dict(),
                                                           "message": "m"},
    "POST /api/projects/{project}/changes": lambda rid: {
        "edits": [{"op": "replace", "path": "/meta/description", "value": "x"}],
        "message": "m"},
    "POST /api/projects/{project}/impact": lambda rid: {
        "edits": [{"op": "replace", "path": "/meta/description", "value": "x"}]},
    "POST /api/projects/{project}/graph/template": lambda rid: {"template": "auto"},
    "POST /api/projects/{project}/revisions/{revision}/approve": lambda rid: {"note": "n"},
}
# The four uses that do not need the head (§17). PUT .../head is the repair and is tested
# on its own: a sweep that sent it would repair the project half-way through the sweep.
ALLOWED = {"GET /api/projects/{project}/revisions", "GET /api/projects/{project}/reports",
           "GET /api/projects/{project}/reports/{report}/{name}"}
PUT_HEAD = "PUT /api/projects/{project}/head"


def _sweep(c: TestClient, rid: str, rep: str) -> dict[str, tuple[int, str, str]]:
    spec = c.get("/openapi.json", headers=AUTH).json()
    seen = {}
    for path, ops in spec["paths"].items():
        if "{project}" not in path:
            continue
        for m in ops:
            key = f"{m.upper()} {path}"
            if key == PUT_HEAD:
                continue
            url = (path.replace("{project}", "demo").replace("{revision}", rid)
                   .replace("{report}", rep).replace("{name}", "report.md")
                   .replace("{experiment}", "e1"))
            if path.endswith("/compare"):
                url += f"?a={rid}&b={rid}"
            r = c.request(m.upper(), url, headers=AUTH, json=_BODIES.get(key, lambda _: {})(rid))
            seen[key] = (r.status_code, _code(r), r.text)
    return seen


# =========================================================================================
# E1: the RW22 retarget. A real request-triggered 500, logged by uvicorn itself, live.
# =========================================================================================
def _free_port() -> int:
    for cand in PORTS:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    pytest.fail("no free port in 47880-47889")


def _req(port: int, method: str, path: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# The server process makes GET /api/projects/{p} raise an exception whose text carries
# project-like text with controls and a newline, so that a *real request* takes uvicorn's
# own "Exception in ASGI application" path (the path by which project text actually reaches
# a traceback). Round 7's test used RW22's 500 for this; RW22 is now a typed 409.
_SERVER = """
import sys
import aeroforge.server.cli as c
from aeroforge.service import AeroForgeService
filtered = sys.argv.pop(1) == "1"
if not filtered:
    c._escape_server_logs = lambda: None  # positive control: the test must see raw bytes
EVIL = "\\x1b]0;owned\\x07\\x1b[2J\\x9b31m\\u202e"

def boom(self, project_id):
    raise RuntimeError("UNHANDLED project text\\nFORGED LINE " + EVIL + project_id)

AeroForgeService.open_project = boom
sys.argv[0] = "aeroforge-server"
c.main(sys.argv[1:])
"""


@posix_only
@pytest.mark.parametrize("filtered", [True, False], ids=["filter", "control-no-filter"])
def test_e1_live_request_500_traceback_is_escaped(tmp_path, filtered):
    svc, _me, _, _ = _svc(tmp_path)
    lock = _root(svc) / ".lock"
    lock.unlink(missing_ok=True)
    lock.symlink_to(tmp_path / "victim")  # RW22: a write is a typed 409, nothing created
    port = _free_port()
    env = _env()
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    out_f = open(tmp_path / "stdout", "wb")
    err_f = open(tmp_path / "stderr", "wb")
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, "1" if filtered else "0",
                             "--port", str(port), "--home", str(tmp_path / "home"),
                             "--no-serve-ui"], env=env, stdout=out_f, stderr=err_f)
    codes = {}
    try:
        tfile = tmp_path / "state" / "server" / f"api-token-{port}"
        for _ in range(600):
            if tfile.is_file() and tfile.read_text().strip():
                break
            assert proc.poll() is None, (tmp_path / "stderr").read_bytes()[-800:]
            time.sleep(0.1)
        token = tfile.read_text().strip()
        for _ in range(300):
            try:
                if _req(port, "GET", "/api/health", token)[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        codes["unhandled"] = _req(port, "GET", "/api/projects/demo", token)[0]
        rid = json.loads(_req(port, "GET", "/api/projects/demo/revisions", token)[1])[0]["id"]
        st, body = _req(port, "PUT", "/api/projects/demo/head", token, {"revision": rid})
        codes["locked-write"] = (st, json.loads(body)["error"]["code"])
        for _ in range(100):
            blob = (tmp_path / "stdout").read_bytes() + (tmp_path / "stderr").read_bytes()
            if b"Exception in ASGI application" in blob and b"FORGED" in blob:
                break
            time.sleep(0.1)
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()
        out_f.close()
        err_f.close()
    blob = (tmp_path / "stdout").read_bytes() + (tmp_path / "stderr").read_bytes()
    assert codes == {"unhandled": 500, "locked-write": (409, "project_unwritable")}, codes
    assert b"Exception in ASGI application" in blob and b"Traceback (most recent" in blob
    assert b"UNHANDLED project text" in blob  # uvicorn logged the request's own exception
    assert not (tmp_path / "victim").exists()
    hits = [blob[max(0, m.start() - 60):m.end() + 20] for m in _RAW.finditer(blob)]
    if not filtered:
        assert hits, blob[-2000:]  # without the filter the same run shows raw bytes
        return
    assert not hits, hits[:5]
    assert b"FORGED LINE \\x1b]0;owned\\x07\\x1b[2J\\x9b31m\\u202edemo" in blob


# =========================================================================================
# E2: RW26, the dangling head
# =========================================================================================
def _bad_heads(rid: str) -> dict[str, str]:
    return {
        "empty": "", "ctrl": MARK + "\n\x1b[2J" + EVIL, "64-zeros": "0" * 64,
        "63-hex": rid[:63], "65-hex": rid + "a", "upper": rid.upper(), "trailing-nl": rid + "\n",
        "traversal": "../../../../etc/passwd" + MARK, "traversal-rev": "../revisions/" + rid,
        "long": MARK + "a" * 100_000, "arabic-digits": "\u0661" * 64, "fullwidth": "\uff41" * 64,
    }


HEAD_KINDS = ["empty", "ctrl", "64-zeros", "63-hex", "65-hex", "upper", "trailing-nl",
              "traversal", "traversal-rev", "long", "arabic-digits", "fullwidth",
              "deleted-file", "symlink-missing"]


def _make_dangling(svc: AeroForgeService, rid: str, kind: str) -> None:
    f = _root(svc) / "revisions" / f"{rid}.json"
    if kind == "deleted-file":
        f.unlink()
    elif kind == "symlink-missing":
        f.unlink()
        f.symlink_to(_root(svc) / "nowhere")
    else:
        _head(svc, _bad_heads(rid)[kind])


@pytest.mark.parametrize("kind", HEAD_KINDS)
def test_e2_rw26_every_route_refuses_a_dangling_head_typed_without_echo(tmp_path, kind):
    svc, _me, rid, rep = _svc(tmp_path, report=True)
    _make_dangling(svc, rid, kind)
    row = svc.list_projects()[0]
    assert "error" in row and "head names no revision" in row["error"], row
    assert MARK not in row["error"]
    c = _client(svc)
    seen = _sweep(c, rid, rep)
    assert len(seen) >= 30, sorted(seen)
    for key, (st, code, text) in seen.items():
        assert st != 421, key  # a wrong Host port would make every answer meaningless
        assert st < 500, (key, st, text[:200])
        assert MARK not in text and _RAW_S.search(text) is None, (key, text[:200])
        if key in ALLOWED or key == "POST /api/projects/{project}/experiments":
            continue
        assert (st, code) == (422, "project_unreadable"), (key, st, code)
    assert seen["POST /api/projects/{project}/experiments"][:2] == (422, "invalid_request")
    assert seen["GET /api/projects/{project}/reports"][0] == 200
    assert seen["GET /api/projects/{project}/reports/{report}/{name}"][0] == 200
    # the revision list answers 200 unless the head's own file is a broken symlink, which
    # store.revisions() reports as a typed 404 (Info: not a 500)
    assert seen["GET /api/projects/{project}/revisions"][:2] == (
        (404, "not_found") if kind == "symlink-missing" else (200, ""))


@pytest.mark.parametrize("kind", ["empty", "ctrl", "64-zeros", "long", "deleted-file",
                                  "symlink-missing", "upper"])
def test_e2_rw26_put_head_repairs_a_dangling_head(tmp_path, kind):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    head = _head(svc)
    _make_dangling(svc, head, kind)
    c = _client(svc)
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    assert r.status_code == 200, r.text[:300]
    assert _head(svc) == first
    for sub in ("", "/model", "/history", "/results", "/compliance"):
        assert c.get("/api/projects/demo" + sub, headers=AUTH).status_code == 200, sub
    events = [json.loads(x) for x in (_root(svc) / "log.jsonl").read_text().splitlines()]
    assert events[-1]["event"] == "head_moved" and events[-1]["revision"] == first
    assert svc.list_projects()[0]["log_integrity"] == "ok"


def test_e2_rw26_put_head_refuses_bad_references_and_never_moves_the_head(tmp_path):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    _head(svc, "0" * 64)
    c = _client(svc)
    for ref in ["", "zz", "0" * 64, "0" * 8, "../../x", "a" * 100_000, "\x1b[2J" + EVIL,
                "\u0661" * 64, first + "\n", first.upper(), None, 5, ["x"], {"a": 1}]:
        r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": ref})
        assert 400 <= r.status_code < 500, (repr(ref)[:30], r.status_code)
        assert _RAW_S.search(r.text) is None, r.text[:200]
        assert _head(svc) == "0" * 64, repr(ref)[:30]


@pytest.mark.xfail(strict=True, reason="RW34 (Info): PUT .../head {'revision': 'head'} on a "
                   "dangling head resolves to it, and the 404 handler echoes it (escaped, "
                   "200 characters)")
def test_e2_rw34_put_head_to_head_does_not_echo_the_dangling_head(tmp_path):
    svc, *_ = _svc(tmp_path)
    _head(svc, MARK + "\n\x1b[2J")
    r = _client(svc).put("/api/projects/demo/head", headers=AUTH, json={"revision": "head"})
    assert 400 <= r.status_code < 500
    assert MARK not in r.text, r.text


def _corrupt(f: Path, how: str) -> None:
    if how == "truncated":
        f.write_bytes(f.read_bytes()[:40])
    elif how == "empty":
        f.write_bytes(b"")
    elif how == "not-its-hash":
        doc = json.loads(f.read_bytes())
        doc["extra"] = 1
        f.write_text(json.dumps(doc))
    elif how == "directory":
        f.unlink()
        f.mkdir()


@pytest.mark.xfail(strict=True, reason="RW27 (Low, pre-existing): a head whose revision file "
                   "exists but is truncated, empty or not its hash passes _open (is_file only); "
                   "18 routes answer 500, GET .../revisions and PUT .../head among them")
@pytest.mark.parametrize("how", ["truncated", "empty", "not-its-hash"])
def test_e2_rw27_a_corrupt_head_revision_is_never_a_500(tmp_path, how):
    svc, _me, rid, rep = _svc(tmp_path, report=True)
    _corrupt(_root(svc) / "revisions" / f"{rid}.json", how)
    c = _client(svc)
    seen = _sweep(c, rid, rep)
    bad = {k: v[0] for k, v in seen.items() if v[0] >= 500}
    assert not bad, bad


@pytest.mark.xfail(strict=True, reason="RW27 (Low, pre-existing): one corrupt revision file "
                   "(or a directory named like one) makes GET .../revisions, the list a "
                   "repair needs, answer 500")
@pytest.mark.parametrize("how", ["truncated", "directory"])
def test_e2_rw27_revision_list_survives_one_corrupt_revision(tmp_path, how):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    _corrupt(_root(svc) / "revisions" / f"{first}.json", how)  # not the head
    r = _client(svc).get("/api/projects/demo/revisions", headers=AUTH)
    assert r.status_code < 500, r.status_code


_HANG = """
import sys
from fastapi.testclient import TestClient
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
svc = AeroForgeService(sys.argv[1]); T = "t" * 43
app = create_app(svc, session=svc.local_session("alice"), token=T, port=47880)
c = TestClient(app, base_url="http://127.0.0.1:47880", raise_server_exceptions=False)
body = None if sys.argv[4] == "-" else {"revision": sys.argv[4]}
print(c.request(sys.argv[2], "/api/projects/demo" + sys.argv[3],
                headers={"Authorization": "Bearer " + T}, json=body).status_code)
"""


def _bounded(home: Path, method: str, sub: str, ref: str = "-") -> str:
    try:
        r = subprocess.run([sys.executable, "-c", _HANG, str(home), method, sub, ref],
                           capture_output=True, text=True, timeout=20, env=_env())
    except subprocess.TimeoutExpired:
        return "HANG"
    return r.stdout.strip() or r.stderr[-300:]


@posix_only
@pytest.mark.xfail(strict=True, reason="RW28 (Low, pre-existing): a FIFO in revisions/ named "
                   "like a revision blocks GET .../revisions for ever (read_bytes on a FIFO; "
                   "no open_regular), holding a worker thread per request")
def test_e2_rw28_a_fifo_revision_never_blocks_the_revision_list(tmp_path):
    svc, *_ = _svc(tmp_path)
    os.mkfifo(_root(svc) / "revisions" / f"{'c' * 64}.json")
    t = time.monotonic()
    out = _bounded(tmp_path / "home", "GET", "/revisions")
    assert out != "HANG", f"blocked > 20 s ({time.monotonic() - t:.0f} s)"


@posix_only
@pytest.mark.xfail(strict=True, reason="RW29 (Low): PUT .../head can write a head that is not "
                   "a readable revision: _resolve's prefix glob and set_head's exists() accept a "
                   "directory, a FIFO or a corrupt file; the head is written, then the answer is "
                   "500 (or hangs) and the project is unreadable")
@pytest.mark.parametrize("kind", ["directory", "fifo", "truncated"])
def test_e2_rw29_put_head_never_writes_an_unreadable_head(tmp_path, kind):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    head = _head(svc)
    if kind == "truncated":
        target = first
        _corrupt(_root(svc) / "revisions" / f"{first}.json", "truncated")
    else:
        target = "d" * 64
        f = _root(svc) / "revisions" / f"{target}.json"
        f.mkdir() if kind == "directory" else os.mkfifo(f)
    out = _bounded(tmp_path / "home", "PUT", "/head", target[:10])
    assert _head(svc) == head, f"head moved to a {kind} (answer: {out})"
    assert out != "HANG" and not out.startswith("5"), out


# =========================================================================================
# E3: MCP tools on a dangling head, a corrupt head and a planted .lock
# =========================================================================================
def _mcp_all(svc: AeroForgeService, rid: str) -> dict[str, tuple[bool, str, str]]:
    from mcp import Client

    from aeroforge.mcp.server import build_server
    from aeroforge.service.tools import AgentGateway, AgentPermissions, tool_catalog

    gw = AgentGateway(svc, svc.agent("verifier"),
                      AgentPermissions(tier="execute", run_allowlist=["*"]))
    out: dict[str, tuple[bool, str, str]] = {}

    def args(t):
        a = {}
        for k in t.input_schema().get("required", []):
            a[k] = {"project": "demo", "message": "m", "run_id": "0" * 32,
                    "edits": [{"op": "replace", "path": "/meta/description", "value": "x"}]
                    }.get(k, rid)
        return a

    async def main():
        async with Client(build_server(gw)) as c:
            for t in tool_catalog():
                with anyio.fail_after(60):
                    r = await c.call_tool(t.name, args(t))
                txt = r.content[0].text if r.content else ""
                code = json.loads(txt)["error"]["code"] if r.is_error else ""
                out[t.name] = (bool(r.is_error), code, txt)

    anyio.run(main)
    return out


PROJECT_TOOLS = {"get_project", "get_model", "get_requirements", "get_history", "graph_status",
                 "get_results", "compare_revisions", "check_constraints", "impact_preview",
                 "estimate_run", "propose_change", "generate_report", "run_analyses"}


@pytest.mark.parametrize("kind", ["ctrl", "64-zeros", "long"])
def test_e3_rw26_every_mcp_project_tool_refuses_a_dangling_head(tmp_path, kind):
    svc, _me, rid, _ = _svc(tmp_path)
    _make_dangling(svc, rid, kind)
    res = _mcp_all(svc, rid)
    assert PROJECT_TOOLS <= set(res), sorted(res)
    for name in PROJECT_TOOLS:
        err, code, txt = res[name]
        assert (err, code) == (True, "project_unreadable"), (name, code, txt[:200])
        assert MARK not in txt and _RAW_S.search(txt) is None, (name, txt[:200])
    assert res["list_projects"][0] is False and MARK not in res["list_projects"][2]


@pytest.mark.xfail(strict=True, reason="RW27 (Low, pre-existing): on MCP a corrupt head "
                   "revision gives 13 'internal' JSONDecodeError results and logged tracebacks")
def test_e3_rw27_mcp_tools_refuse_a_corrupt_head_typed(tmp_path):
    svc, _me, rid, _ = _svc(tmp_path)
    _corrupt(_root(svc) / "revisions" / f"{rid}.json", "truncated")
    res = _mcp_all(svc, rid)
    internal = sorted(n for n, (err, code, _) in res.items() if code == "internal")
    assert not internal, internal


@posix_only
@pytest.mark.xfail(strict=True, reason="RW33 (Info): RW22's 409 is not on MCP: with a planted "
                   ".lock, propose_change and generate_report answer 'internal' LockFileError "
                   "(and log a traceback) instead of a typed project_unwritable")
def test_e3_rw33_mcp_write_tools_refuse_a_planted_lock_typed(tmp_path):
    svc, _me, rid, _ = _svc(tmp_path)
    lock = _root(svc) / ".lock"
    lock.unlink(missing_ok=True)
    lock.symlink_to(tmp_path / "victim")
    res = _mcp_all(svc, rid)
    assert not (tmp_path / "victim").exists()
    for name in ("propose_change", "generate_report"):
        assert res[name][:2] == (True, "project_unwritable"), (name, res[name][2][:200])


# =========================================================================================
# E4: the CLI
# =========================================================================================
def _cli(home: Path, *argv: str) -> subprocess.CompletedProcess:
    exe = str(Path(sys.executable).parent / "aeroforge")
    return subprocess.run([exe, "--home", str(home), *argv], capture_output=True, text=True,
                          timeout=180, env=_env())


CLI_CMDS = [["status", "demo"], ["results", "demo"], ["check", "demo"], ["estimate", "demo"],
            ["report", "demo"], ["export", "demo", "model"], ["run", "demo", "--timeout", "30"]]


@pytest.mark.parametrize("kind", ["ctrl", "64-zeros"])
def test_e4_rw26_cli_commands_refuse_a_dangling_head_in_one_line(tmp_path, kind):
    svc, _me, rid, _ = _svc(tmp_path)
    _make_dangling(svc, rid, kind)
    for argv in [*CLI_CMDS, ["diff", "demo", rid, rid], ["approve", "demo", rid]]:
        r = _cli(tmp_path / "home", *argv)
        blob = r.stdout + r.stderr
        assert r.returncode == 2, (argv, r.returncode, blob[-300:])
        assert r.stderr.count("\n") == 1 and "project_unreadable" in r.stderr, (argv, blob)
        assert MARK not in blob and _RAW_S.search(blob) is None, argv


@pytest.mark.xfail(strict=True, reason="RW27 (Low, pre-existing): with a corrupt head revision "
                   "every CLI command exits 1 with a ~25-line JSONDecodeError traceback")
def test_e4_rw27_cli_reports_a_corrupt_head_in_one_line(tmp_path):
    svc, _me, rid, _ = _svc(tmp_path)
    _corrupt(_root(svc) / "revisions" / f"{rid}.json", "truncated")
    r = _cli(tmp_path / "home", "status", "demo")
    assert "Traceback" not in r.stderr and r.stderr.count("\n") == 1, r.stderr[-400:]


@pytest.mark.xfail(strict=True, reason="RW35 (Info, pre-existing): 'aeroforge list' prints an "
                   "unreadable project as 'head=None (None)' and drops its error")
def test_e4_rw35_cli_list_shows_an_unreadable_project_as_such(tmp_path):
    svc, _me, _rid, _ = _svc(tmp_path)
    _head(svc, "0" * 64)
    r = _cli(tmp_path / "home", "list")
    assert r.returncode == 0
    assert "head=None" not in r.stdout and "unreadable" in (r.stdout + r.stderr).lower(), r.stdout


@posix_only
@pytest.mark.parametrize("kind", ["symlink", "dir", "mode-000"])
def test_e4_rw22_cli_writes_exit_2_in_one_line(tmp_path, kind):
    svc, _me, rid, _ = _svc(tmp_path)
    lock = _root(svc) / ".lock"
    lock.unlink(missing_ok=True)
    if kind == "symlink":
        lock.symlink_to(tmp_path / "victim")
    elif kind == "dir":
        lock.mkdir()
    else:
        lock.touch()
        lock.chmod(0)
    try:
        for argv in (["report", "demo"], ["approve", "demo", rid]):
            r = _cli(tmp_path / "home", *argv)
            assert r.returncode == 2, (argv, r.returncode, r.stderr[-300:])
            assert r.stderr.count("\n") == 1 and "project_unwritable" in r.stderr, r.stderr
            assert str(tmp_path) not in r.stdout + r.stderr
        r = _cli(tmp_path / "home", "status", "demo")  # reads still work
        assert r.returncode == 0, r.stderr[-300:]
    finally:
        if kind == "mode-000":
            lock.chmod(0o644)
    assert not (tmp_path / "victim").exists()


# =========================================================================================
# E5: RW22, the lock's failures on API writes
# =========================================================================================
WRITES = ["POST revisions", "POST changes", "PUT head", "approve", "PUT graph"]


def _writes(c: TestClient, rid: str) -> dict[str, object]:
    m = example_aircraft_dict()
    m["meta"]["description"] = "w"
    graph = c.get("/api/projects/demo/graph", headers=AUTH).json()["definition"]
    return {
        "POST revisions": c.post("/api/projects/demo/revisions", headers=AUTH,
                                 json={"model": m, "message": "m"}),
        "POST changes": c.post("/api/projects/demo/changes", headers=AUTH, json={
            "edits": [{"op": "replace", "path": "/meta/description", "value": "z"}],
            "message": "m"}),
        "PUT head": c.put("/api/projects/demo/head", headers=AUTH, json={"revision": rid}),
        "approve": c.post(f"/api/projects/demo/revisions/{rid}/approve", headers=AUTH,
                          json={"note": "n"}),
        "PUT graph": c.put("/api/projects/demo/graph", headers=AUTH, json=graph),
    }


def _fail_lock_open(code: int):
    real = fsutil.open_regular

    def fake(path, flags, *a, **k):
        if Path(path).name == ".lock":
            raise OSError(code, os.strerror(code), "/secret/home/projects/demo/.lock")
        return real(path, flags, *a, **k)

    return fake


@posix_only
@pytest.mark.parametrize("kind", ["symlink", "fifo", "dir", "dir-mode-555", "mode-000",
                                  "mode-444", "ro-project-dir-without-lock", "enospc", "eio",
                                  "eacces"])
def test_e5_rw22_every_lock_open_failure_is_a_409_without_a_path(tmp_path, kind, monkeypatch):
    svc, _me, rid, _ = _svc(tmp_path)
    c = _client(svc)
    root, lock = _root(svc), _root(svc) / ".lock"
    lock.unlink(missing_ok=True)
    if kind == "symlink":
        lock.symlink_to(tmp_path / "victim")
    elif kind == "fifo":
        os.mkfifo(lock)
    elif kind.startswith("dir"):
        lock.mkdir()
        if kind == "dir-mode-555":
            lock.chmod(0o555)
    elif kind.startswith("mode"):
        lock.touch()
        lock.chmod(0 if kind == "mode-000" else 0o444)
    elif kind == "ro-project-dir-without-lock":
        root.chmod(0o555)
    else:
        lock.touch()
        monkeypatch.setattr(fsutil, "open_regular", _fail_lock_open(
            {"enospc": errno.ENOSPC, "eio": errno.EIO, "eacces": errno.EACCES}[kind]))
    before = (root / "project.json").read_bytes(), (root / "log.jsonl").read_bytes()
    try:
        res = _writes(c, rid)
        reads = {s: c.get("/api/projects/demo" + s, headers=AUTH).status_code
                 for s in ("", "/model", "/revisions", "/reports", "/history")}
    finally:
        root.chmod(0o755)
        if lock.exists() and not lock.is_symlink():
            lock.chmod(0o755 if lock.is_dir() else 0o644)
    # PUT graph in a read-only directory without .lock fails earlier, in atomic_write's
    # temporary file (RW31), not in the lock
    expect = [w for w in WRITES if not (kind == "ro-project-dir-without-lock"
                                        and w == "PUT graph")]
    for w in expect:
        r = res[w]
        assert (r.status_code, _code(r)) == (409, "project_unwritable"), (w, r.status_code,
                                                                          r.text[:200])
        assert str(tmp_path) not in r.text and "/secret" not in r.text, r.text
    assert set(reads.values()) == {200}, reads
    assert ((root / "project.json").read_bytes(), (root / "log.jsonl").read_bytes()) == before
    assert not (tmp_path / "victim").exists()


def test_e5_rw22_lock_file_error_keeps_errno_and_stays_an_oserror(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    (root / ".lock").mkdir()
    with pytest.raises(LockFileError) as ei:
        with ProjectLock(root)():
            pass
    e = ei.value
    assert isinstance(e, OSError) and e.errno == errno.EISDIR and e.filename == ".lock"
    assert str(tmp_path) not in str(e)
    # a "report only" caller that catches OSError around the lock keeps doing so: a broken
    # log is re-checked under the lock (O10), the lock fails, the lock-free answer stands
    (root / "log.jsonl").write_text('{"prev": "x"}\n')
    assert store.Project(root).log_integrity() == "log.jsonl line 1: broken hash chain"


@posix_only
@pytest.mark.xfail(strict=True, reason="RW31 (Low, pre-existing): in a read-only project "
                   "directory whose .lock exists the lock succeeds and every write then fails "
                   "in atomic_write with PermissionError: 500, not 409 project_unwritable")
def test_e5_rw31_read_only_project_with_a_lock_refuses_writes_typed(tmp_path):
    svc, _me, rid, _ = _svc(tmp_path)
    c = _client(svc)
    root = _root(svc)
    (root / ".lock").touch()
    root.chmod(0o555)
    try:
        res = _writes(c, rid)
    finally:
        root.chmod(0o755)
    bad = {w: r.status_code for w, r in res.items() if r.status_code >= 500}
    assert not bad, bad


@posix_only
@pytest.mark.xfail(strict=True, reason="RW31 (Low): an flock failure (e.g. ENOLCK on a network "
                   "file system) is a plain OSError, not LockFileError: writes answer 500")
def test_e5_rw31_flock_failure_refuses_writes_typed(tmp_path, monkeypatch):
    import fcntl

    svc, _me, rid, _ = _svc(tmp_path)
    c = _client(svc)

    class NoLocks:
        LOCK_EX, LOCK_UN = fcntl.LOCK_EX, fcntl.LOCK_UN

        @staticmethod
        def flock(fd, op):
            if op == fcntl.LOCK_EX:
                raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))
            return fcntl.flock(fd, op)

    monkeypatch.setattr(fsutil, "fcntl", NoLocks)
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": rid})
    assert r.status_code < 500, r.status_code


# =========================================================================================
# E6: RW23, permission-denied reasons and recovery; RW32, the unlogged write
# =========================================================================================
@posix_only
@pytest.mark.parametrize("which", ["log.jsonl", "log.head", "both"])
def test_e6_rw23_permission_denied_is_reported_and_recovers_in_the_same_service(tmp_path,
                                                                                which):
    svc, _me, _rid, _ = _svc(tmp_path)
    root = _root(svc)
    files = [root / "log.jsonl", root / "log.head"] if which == "both" else [root / which]
    assert svc.list_projects()[0]["log_integrity"] == "ok"  # cached verdict first
    for f in files:
        f.chmod(0)
    try:
        want = f"{files[0].name} is not readable (permission denied)"
        row = svc.list_projects()[0]
        assert (row["log_integrity"], row["log_problem"]) == ("broken", want), row
        assert AeroForgeService(tmp_path / "home").list_projects()[0]["log_problem"] == want
        assert svc.log_problems() == [("demo", want)]
        assert _client(svc).get("/api/projects/demo", headers=AUTH).status_code == 200
    finally:
        for f in files:
            f.chmod(0o644)
    row = svc.list_projects()[0]  # the same long-lived service: no stale "broken"
    assert (row["log_integrity"], row["log_problem"]) == ("ok", None), row
    assert svc.log_problems() == []


@posix_only
@pytest.mark.xfail(strict=True, reason="RW32 (Low, pre-existing): when the log append fails "
                   "(log.head/log.jsonl unreadable, or ENOSPC) a head move answers 500 but has "
                   "already rewritten project.json: the head moved and no event was logged")
@pytest.mark.parametrize("how", ["log.head-mode-000", "enospc"])
def test_e6_rw32_a_failed_write_leaves_no_unlogged_change(tmp_path, how, monkeypatch):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    root = _root(svc)
    head = _head(svc)
    n = len((root / "log.jsonl").read_bytes().splitlines())
    c = _client(svc)
    if how == "enospc":
        def full(*a, **k):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        monkeypatch.setattr(store, "append_line", full)
    else:
        (root / "log.head").chmod(0)
    try:
        r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    finally:
        (root / "log.head").chmod(0o600)
        monkeypatch.undo()
    logged = len((root / "log.jsonl").read_bytes().splitlines()) > n
    if r.status_code == 200:
        assert logged
    else:
        assert _head(svc) == head, f"answered {r.status_code}, head moved, logged={logged}"


# =========================================================================================
# E7: RW24, the log filter
# =========================================================================================
class _Obj:
    def __str__(self):
        return "obj\n" + EVIL


def _emit(msg, *args) -> tuple[str, str]:
    buf, err = io.StringIO(), io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(logging.Formatter("%(message)s"))
    h.addFilter(PrintableLogFilter())
    lg = logging.getLogger(f"verify.r8.{id(buf)}")
    lg.handlers, lg.propagate = [h], False
    old, sys.stderr = sys.stderr, err
    try:
        lg.warning(msg, *args)
    finally:
        sys.stderr = old
    return buf.getvalue(), err.getvalue()


@pytest.mark.parametrize("arg", [ValueError("v\n" + EVIL), Path("/p\n" + EVIL), b"\x1b[2J",
                                 _Obj(), ["a", EVIL], {"k": EVIL}, ("t", EVIL), EVIL + "\r\n"])
def test_e7_rw24_any_argument_is_escaped_on_one_line(arg):
    out, err = _emit("x %s", arg)
    assert out.count("\n") == 1 and _RAW_S.search(out) is None and "\r" not in out, out
    assert "Logging error" not in err


def test_e7_rw24_numbers_keep_their_formats_and_the_filter_is_idempotent():
    assert _emit("%d %.1f %x %c %s %s", 3, 2.5, 255, 65, None, True)[0] == "3 2.5 ff A None True\n"
    rec = logging.LogRecord("x", 30, __file__, 1, "%s %r %d", ("a\x1b\\x1b", _Obj(), 3), None)
    f = PrintableLogFilter()
    f.filter(rec)
    once = rec.getMessage()
    f.filter(rec)
    assert rec.getMessage() == once and _RAW_S.search(once) is None
    out, err = _emit("%s %s", "only one")  # mismatched arguments: logging contains it
    assert out == "" and "Logging error" in err


class _StrRaises:
    def __str__(self):
        raise RuntimeError("boom")


class _IntWithStr(int):
    def __str__(self):
        return "int\n" + EVIL


@pytest.mark.xfail(strict=True, reason="RW30 (Info, new in round 8): the filter calls str() "
                   "itself, so an argument whose __str__ raises makes the logging call raise "
                   "into the caller (logging's handleError never sees it)")
def test_e7_rw30_a_raising_str_never_escapes_the_logging_call():
    _emit("x %s", _StrRaises())  # without the filter logging prints "--- Logging error ---"


@pytest.mark.xfail(strict=True, reason="RW30 (Info, new in round 8): numbers that are not "
                   "int/float subclasses (numpy.int64, Decimal) become strings, so %d loses the "
                   "whole message")
@pytest.mark.parametrize("num", ["numpy", "decimal"])
def test_e7_rw30_numeric_types_keep_percent_d(num):
    import numpy as np

    out, err = _emit("n=%d", np.int64(5) if num == "numpy" else Decimal(5))
    assert out == "n=5\n" and "Logging error" not in err, (out, err[-200:])


@pytest.mark.xfail(strict=True, reason="RW30 (Info): an int (or float) subclass with its own "
                   "__str__ is passed through unescaped")
def test_e7_rw30_an_int_subclass_str_is_escaped():
    out, _ = _emit("x %s", _IntWithStr(3))
    assert _RAW_S.search(out) is None and out.count("\n") == 1, out


# =========================================================================================
# E8: RW25, listings during a regeneration's swap
# =========================================================================================
def test_e8_rw25_listings_racing_regenerations_never_miss_the_report(tmp_path):
    svc, me, _rid, rep = _svc(tmp_path, report=True)
    stop = threading.Event()
    errors: list[BaseException] = []

    def regen():
        try:
            while not stop.is_set():
                svc.generate_report("demo", by=me)
        except BaseException as e:  # reported below
            errors.append(e)

    threads = [threading.Thread(target=regen) for _ in range(2)]
    for t in threads:
        t.start()
    n = miss = 0
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < 8:
            ids = [r["id"] for r in list_reports(svc, "demo")]
            n += 1
            miss += rep not in ids or len(ids) != 1
    finally:
        stop.set()
        for t in threads:
            t.join(60)
    assert not errors, errors
    assert n > 100 and miss == 0, (n, miss)


@posix_only
def test_e8_rw25_lock_unavailable_with_an_old_dir_falls_back_without_raising(tmp_path):
    svc, _me, _rid, rep = _svc(tmp_path, report=True)
    reports = _root(svc) / "reports"
    shutil.copytree(reports / rep, reports / f".old-{rep}-deadbeef")  # a crash's leftover
    lock = _root(svc) / ".lock"
    lock.unlink(missing_ok=True)
    lock.symlink_to(tmp_path / "victim")
    t = time.monotonic()
    assert [r["id"] for r in list_reports(svc, "demo")] == [rep]
    assert time.monotonic() - t < 5 and not (tmp_path / "victim").exists()
    r = _client(svc).get("/api/projects/demo/reports", headers=AUTH)
    assert r.status_code == 200 and [x["id"] for x in r.json()] == [rep]


@pytest.mark.xfail(strict=True, reason="RW36 (Info): RW25's .old-* trigger relies on readdir "
                   "seeing the swap; in a large reports/ directory APFS readdir can miss a "
                   "renamed entry under both names, so the report is left out (80 of 2397 "
                   "listings with 600 reports, §18.2)")
def test_e8_rw36_a_torn_readdir_during_the_swap_still_lists_the_report(tmp_path, monkeypatch):
    svc, _me, _rid, rep = _svc(tmp_path, report=True)
    reports = _root(svc) / "reports"
    real = Path.iterdir
    calls = {"n": 0}

    def torn(self):
        if self == reports and calls["n"] == 0:
            calls["n"] += 1
            # what a readdir overlapping the swap's rename can return (measured on APFS in
            # §18.2): neither the report nor its .old-* name; the directory really changes
            old = reports / f".old-{rep}-0000"
            os.replace(reports / rep, old)
            names = [p for p in real(self) if p.name != old.name]
            os.replace(old, reports / rep)
            return iter(names)
        return real(self)

    monkeypatch.setattr(Path, "iterdir", torn)
    assert [r["id"] for r in list_reports(svc, "demo")] == [rep]
