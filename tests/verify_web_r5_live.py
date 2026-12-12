"""Independent re-check of RW10 surfacing (round 5), live: a real ``aeroforge-server``.

Expectation F7 is in ``validation/reports/web-verification.md`` §12.1, written and committed
before these tests ran. Ports come from 47880-47899, checked free by binding first; 47610 and
47611 are never used. The token is read from the server's owner-only file and never printed.
The browser part (the Explorer's ``log`` tag) is opt-in (``AEROFORGE_VERIFY_BROWSER=1``): it
drives the built UI with the Playwright Chromium from ``web/node_modules``.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
from _worker_ports import describe, worker_ports

from aeroforge.project import store
from aeroforge.service import AeroForgeService
from aeroforge.testing import example_aircraft_dict

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"


def _free_port() -> int:
    for cand in worker_ports(47880, 47900):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    pytest.fail(f"no free port in {describe(worker_ports(47880, 47900))}")


def _home(tmp: Path) -> Path:
    home = tmp / "home"
    svc = AeroForgeService(home)
    me = svc.local_session("alice")
    for name in ("Demo", "Tampered", "Crash", "Crafted"):
        svc.create_project(name, model=example_aircraft_dict(), by=me)
    # tampered: an edited middle line (reported, never repaired)
    log = svc._open("tampered").root / "log.jsonl"
    lines = log.read_text().splitlines()
    lines[0] = lines[0].replace("Tampered", "Tamp3red")
    log.write_text("\n".join(lines) + "\n")
    # crash: the head one complete record behind (repaired on open, no warning). Main merge
    # (#18 write-ahead log): a crash leftover is a record announced in log.head, so it is made
    # by the store itself with the final log.head move lost (was: a hand-appended line, which
    # main reports as damage: not announced, no project id).
    root = svc._open("crash").root
    real = store.atomic_write

    def lose_head_move(path, data):
        if Path(path).name == "log.head" and b" " not in data.strip():
            raise OSError(errno.EIO, "simulated crash before the final log.head move")
        return real(path, data)

    store.atomic_write = lose_head_move
    try:
        svc.generate_report("crash", by=me)
    finally:
        store.atomic_write = real
    assert len((root / "log.head").read_text().split()) == 2  # tip + the announced record
    # crafted: project.json from someone else, with a terminal escape in a field
    pj = svc._open("crafted").root / "project.json"
    doc = json.loads(pj.read_text())
    doc["format_version"] = "\x1b]0;owned\x07\x1b[2J"
    pj.write_text(json.dumps(doc))
    return home


def _start(tmp: Path, home: Path, port: int, *extra: str) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["AEROFORGE_STATE_DIR"] = str(tmp / "state")
    return subprocess.Popen([sys.executable, "-m", "aeroforge.server.cli", "--port", str(port),
                             "--home", str(home), *extra], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _read_until_running(proc: subprocess.Popen, timeout: float = 60) -> list[str]:
    lines, end = [], time.time() + timeout
    while time.time() < end:
        line = proc.stderr.readline()
        if not line:
            break
        lines.append(line)
        if "Uvicorn running" in line or "Application startup complete" in line:
            break
    return lines


def _get(port: int, path: str, token: str):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                 headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _token(tmp: Path, port: int) -> str:
    f = tmp / "state" / "server" / f"api-token-{port}"
    for _ in range(100):
        if f.is_file() and f.read_text().strip():
            return f.read_text().strip()
        time.sleep(0.1)
    pytest.fail("no token file")


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(10)


@pytest.mark.skipif(not POSIX, reason="SIGTERM shutdown")
def test_f7_start_up_warning_and_api_surfacing(tmp_path):
    home = _home(tmp_path)
    port = _free_port()
    proc = _start(tmp_path, home, port, "--no-serve-ui")
    try:
        err = "".join(_read_until_running(proc))
        warnings = [ln for ln in err.splitlines() if ln.startswith("WARNING: project")]
        assert any("'tampered'" in w and "broken hash chain" in w for w in warnings), err
        assert not any("'demo'" in w or "'crash'" in w for w in warnings), warnings
        # O15 fixed: the crafted project's error text reaches the terminal escaped, with no
        # raw control characters - retarget (implementer, web-verification.md §13)
        crafted = [w for w in warnings if "'crafted'" in w]
        assert crafted and "\\x1b]0;owned\\x07" in crafted[0], warnings
        assert not any(c in err for c in "\x1b\x07"), warnings
        token = _token(tmp_path, port)
        by_id = {s["id"]: s for s in _get(port, "/api/projects", token)}
        assert by_id["demo"]["log_integrity"] == "ok" and by_id["demo"]["log_problem"] is None
        assert by_id["crash"]["log_integrity"] == "ok"  # repaired at start-up
        assert by_id["tampered"]["log_integrity"] == "broken"
        assert "broken hash chain" in by_id["tampered"]["log_problem"]
        assert "error" in by_id["crafted"]
        detail = _get(port, "/api/projects/tampered", token)
        assert detail["log_integrity"] == "broken" and detail["log_problem"]
        events = [json.loads(x)["event"] for x in
                  (home / "projects" / "crash" / "log.jsonl").read_text().splitlines()]
        assert events[-2:] == ["report_generated", "log_recovered"]  # main: log_recovered
    finally:
        _stop(proc)


_UI_SCRIPT = r"""
const [pwPath, url] = process.argv.slice(2);
const { chromium } = await import(pwPath);
const browser = await chromium.launch();
try {
  const page = await browser.newPage();
  await page.goto(url);
  const tag = page.getByTestId('log-broken-tampered');
  await tag.waitFor({ timeout: 30000 });
  const out = {
    tampered: await tag.textContent(),
    title: await tag.getAttribute('title'),
    demo: await page.getByTestId('log-broken-demo').count(),
    crash: await page.getByTestId('log-broken-crash').count(),
  };
  console.log('RESULT ' + JSON.stringify(out));
} finally {
  await browser.close();
}
"""


@pytest.mark.skipif(os.environ.get("AEROFORGE_VERIFY_BROWSER") != "1",
                    reason="opt-in browser check (AEROFORGE_VERIFY_BROWSER=1); §12.2")
def test_f7_the_explorer_shows_the_log_tag(tmp_path):
    node = shutil.which("node")
    pw = ROOT / "web" / "node_modules" / "playwright" / "index.mjs"
    assert node and pw.is_file() and (ROOT / "web" / "dist" / "index.html").is_file()
    home = _home(tmp_path)
    port = _free_port()
    proc = _start(tmp_path, home, port, "--ui-dir", str(ROOT / "web" / "dist"))
    try:
        _read_until_running(proc)
        token = _token(tmp_path, port)
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/auth/launch-code",
                                     method="POST", data=b"",
                                     headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            code = json.loads(r.read())["code"]
        script = tmp_path / "ui.mjs"
        script.write_text(_UI_SCRIPT)
        r = subprocess.run([node, str(script), pw.as_uri(),
                            f"http://127.0.0.1:{port}/#launch={code}"],
                           capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, r.stderr[-1500:]
        out = json.loads(r.stdout.split("RESULT ", 1)[1])
        assert out["tampered"].strip() == "log"
        assert "broken hash chain" in out["title"]
        assert out["demo"] == 0 and out["crash"] == 0
    finally:
        _stop(proc)
