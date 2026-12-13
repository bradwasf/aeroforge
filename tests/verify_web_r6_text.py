"""Independent re-check of O15 (round 6): project text reaching a terminal or a log at 741ed2a.

Expectation G6 is in ``validation/reports/web-verification.md`` §14.1, written and committed
before these tests ran. The live sweep starts a real ``aeroforge-server`` on a port from
47880-47899 (checked free by binding first; 47610/47611 are never used), puts control
characters into every project text field it can, requests every GET route of the OpenAPI
document for every project, sends raw control bytes in request paths and queries, and then
scans everything the server wrote to stdout and stderr. The token is never printed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from _live_server import start_server
from _worker_ports import describe, worker_ports

from aeroforge.service import AeroForgeService
from aeroforge.testing import example_aircraft_dict
from aeroforge.textsafe import printable

POSIX = os.name != "nt"
EVIL = "\x1b]0;owned\x07\x1b[2J\x9b31m‮⁦\x00\r"
# raw control output: ESC, BEL, NUL, CR, C1 as UTF-8, bidi overrides/isolates as UTF-8
_RAW = re.compile(rb"[\x00\x07\x1b\r]|\xc2[\x80-\x9f]|\xe2\x80[\xaa-\xae]|\xe2\x81[\xa6-\xa9]")


# =========================================================================================
# printable: what it escapes
# =========================================================================================
def test_g6_printable_escapes_c0_del_c1_and_bidi():
    s = printable("".join(map(chr, range(0x00, 0xA0))) + "‮⁦‏")
    assert not re.search(r"[\x00-\x08\x0a-\x1f\x7f-\x9f‪-‮⁦-⁩‎‏]",
                         s)
    assert "\t" in s and printable("a\nb") == "a\\x0ab" and printable("a\nb", newlines=True) == \
        "a\nb"


def test_g6_info_printable_gaps():
    """Info (facts): U+061C ARABIC LETTER MARK (a Unicode Bidi_Control character) is kept;
    lone surrogates (how Python decodes a non-UTF-8 file name on Linux) are kept, so printing
    them to a strict UTF-8 stream raises; a backslash is kept, so an escaped ``\\x1b`` reads the
    same as a literal one."""
    assert printable("؜") == "؜"
    assert printable("\udc9b") == "\udc9b"
    with pytest.raises(UnicodeEncodeError):
        printable("\udc9b").encode("utf-8")
    assert printable("\\x1b") == printable("\x1b")


# =========================================================================================
# the aeroforge CLI
# =========================================================================================
def _cli(home: Path, *args: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    return subprocess.run([sys.executable, "-m", "aeroforge.cli", "--home", str(home), *args],
                          capture_output=True, timeout=120, env=env)


def _crafted_name(home: Path, pid: str, name: str) -> None:
    pj = home / "projects" / pid / "project.json"
    doc = json.loads(pj.read_text())
    doc["name"] = name
    pj.write_text(json.dumps(doc))


def test_g6_cli_list_escapes_control_sequences(tmp_path):
    home = tmp_path / "home"
    svc = AeroForgeService(home)
    svc.create_project("Demo", model=example_aircraft_dict(), by=svc.local_session("alice"))
    _crafted_name(home, "demo", EVIL)
    r = _cli(home, "list")
    assert r.returncode == 0, r.stderr[-800:]
    out = r.stdout + r.stderr
    if os.linesep != "\n":  # the CLI's text streams end lines with CRLF on Windows
        out = out.replace(os.linesep.encode(), b"\n")
    assert not _RAW.search(out), r.stdout


def test_g6_rw20_a_project_name_cannot_forge_a_row_in_aeroforge_list(tmp_path):
    """RW20 (Low): ``_say`` calls ``printable(..., newlines=True)`` for every CLI line, so a
    newline in project text survives. A crafted ``project.json`` name then prints a second,
    forged row in ``aeroforge list`` (here a fake approved project), which textsafe's own
    docstring rules out for one-line records."""
    home = tmp_path / "home"
    svc = AeroForgeService(home)
    svc.create_project("Demo", model=example_aircraft_dict(), by=svc.local_session("alice"))
    _crafted_name(home, "demo", "Demo\nprod-aircraft            Production Aircraft      "
                                "head=deadbeef0000 (approved)")
    r = _cli(home, "list")
    assert r.returncode == 0, r.stderr[-800:]
    rows = r.stdout.decode().splitlines()
    assert len(rows) == 1, rows


# =========================================================================================
# the live server: every GET route, raw bytes in requests, then scan stdout/stderr
# =========================================================================================
def _free_port() -> int:
    for cand in worker_ports(47880, 47900):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    pytest.fail(f"no free port in {describe(worker_ports(47880, 47900))}")


def _evil_home(tmp: Path) -> Path:
    home = tmp / "home"
    svc = AeroForgeService(home)
    me = svc.local_session("alice")
    svc.create_project("Demo" + EVIL, model=example_aircraft_dict(), by=me,
                       message="initial" + EVIL)
    svc.create_project("Broken", model=example_aircraft_dict(), by=me)
    svc.create_project("Crafted", model=example_aircraft_dict(), by=me)
    root = svc.projects_dir
    # a broken log whose problem text is built from project data where possible
    log = root / "broken" / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[0] = lines[0].replace("Broken", "Br0ken")
    log.write_text("\n".join(lines) + "\n")
    # a project.json that fails to load, with control characters in the failing field
    pj = root / "crafted" / "project.json"
    doc = json.loads(pj.read_text())
    doc["format_version"] = EVIL
    doc["name"] = EVIL
    pj.write_text(json.dumps(doc))
    # a project directory whose name holds control characters (not a valid id)
    bad = root / ("x" + EVIL.replace("\x00", "").replace("/", ""))
    shutil.copytree(root / "broken", bad)
    return home


def _get(port: int, path: str, token: str) -> tuple[int, bytes]:
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _raw(port: int, target: bytes, token: str) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=30) as s:
        s.sendall(b"GET " + target + b" HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                  b"Authorization: Bearer %s\r\nConnection: close\r\n\r\n"
                  % (port, token.encode()))
        out = b""
        while chunk := s.recv(65536):
            out += chunk
        return out


@pytest.mark.skipif(not POSIX, reason="SIGTERM shutdown")
@pytest.mark.parametrize("crafted", [
    False,
    True,
], ids=["sweep", "rw21-crafted-project-json-routes"])
def test_g6_live_server_writes_no_raw_control_characters(tmp_path, crafted):
    """``sweep``: every GET route for every project except ``crafted``, start-up included.
    ``rw21-…``: the same for ``crafted``, whose ``project.json`` does not load.

    RW21 (Low): a project whose ``project.json`` fails to load answers 500 on its routes
    (pre-existing), and uvicorn's error log prints the traceback, whose ``ValueError`` message
    holds the crafted ``format_version`` raw: ESC ]0;…BEL, ESC [2J, C1 CSI and bidi controls
    reach the server's terminal on every request (the UI opening the project is enough). O15's
    escaping covers the start-up warning but not exceptions logged by uvicorn."""
    home = _evil_home(tmp_path)
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    # the route sweep reaches /api/assistant: never let it detect the machine's real agent
    # CLIs (AI-D12); same isolation as tests/conftest.py
    env["AEROFORGE_AGENT_PATH"] = os.environ["AEROFORGE_AGENT_PATH"]
    out_f = open(tmp_path / "stdout", "wb")
    err_f = open(tmp_path / "stderr", "wb")
    proc = start_server("--port", port, "--home", home, "--no-serve-ui", env=env,
                        stdout=out_f, stderr=err_f)
    statuses: dict[str, int] = {}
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
                if _get(port, "/api/health", token)[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        spec = json.loads(_get(port, "/openapi.json", token)[1])
        pids = [p.get("id") for p in json.loads(_get(port, "/api/projects", token)[1])]
        pids = [p for p in pids if p and (p == "crafted") == crafted] + (
            [] if crafted else ["x" + EVIL])
        for path, ops in spec["paths"].items():
            if "get" not in ops or "{" in path.replace("{project_id}", "").replace(
                    "{project}", ""):
                continue
            for pid in pids if "{" in path else [None]:
                url = path
                if pid is not None:
                    url = path.replace("{project_id}", urllib.parse.quote(pid, safe="")) \
                              .replace("{project}", urllib.parse.quote(pid, safe=""))
                code, _ = _get(port, url + "?q=" + urllib.parse.quote(EVIL), token)
                statuses[f"{path} [{pid!r}]"] = code
        for target in (b"/api/projects/\x1b]0;owned\x07", b"/api/x?\x1b[2J=\x07",
                       b"/api/projects?%1b%5b2J", b"/\xc2\x9b31m", b"/api/health?\x1b[31m"):
            try:
                _raw(port, target, token)
            except OSError:
                pass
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
    assert b"event log integrity check failed" in blob  # the warnings were printed
    assert len(statuses) > (5 if crafted else 10), statuses
    # a project.json that does not load answers 500 on its own routes (pre-existing; the
    # exception, with its project text, then goes to uvicorn's error log, scanned below)
    assert {k for k, v in statuses.items() if v == 500} <= {
        k for k in statuses if "['crafted']" in k}
    hits = [blob[max(0, m.start() - 80):m.end() + 20] for m in _RAW.finditer(blob)]
    assert not hits, hits[:5]
