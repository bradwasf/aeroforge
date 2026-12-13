"""Verifier, round 3 (validation/reports/desktop-verification.md §4.1): fix round 3 (4ad6e88) and
measured-floor platform minimums, beyond the implementer's tests and the round-1/round-2 verifier tests.

Expectations were committed before any of these ran (§4.1). Defects are strict xfails (DV-n);
observations are plain tests that pin today's behaviour and say so in their names. Every
process here is started by this module and signalled only by its own PID; ports come from the
round-2 verifier range (``verify_desktop_orphans.PORTS``), never 47610.
"""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "release"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_no_telemetry as T  # noqa: E402  (scripts/ is on pytest's pythonpath)
import sign_release  # noqa: E402
import verify_desktop_orphans as O  # noqa: E402

from aeroforge.server.cli import SHUTDOWN_GRACE_S  # noqa: E402

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and watchdog")
#: §4.1: a bounded shutdown takes at most SHUTDOWN_GRACE_S + 1 s (scheduling slack)
BOUNDED = SHUTDOWN_GRACE_S + 1.0
URL = "https://evil.example.com/collect"


def _tree(tmp: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp


# =============================================================================================
# R3-16: the telemetry guard's test-module search (DV-19, new)
# =============================================================================================
DV19 = (
    "defect DV-19 (Low, residual of DV-7a/DV-16): non_test_rust() lexes the *inside* of a "
    "test module, but finds the module head with a regex on the raw text, so the characters "
    "`#[cfg(test)] mod x {` inside a comment, string or raw string of NON-test code start a "
    "fake test module: everything up to the next balanced `}` (here: the end of the file) "
    "is cut out and never scanned"
)

MARKER_FORMS = {
    "line-comment": "// see #[cfg(test)] mod tests {\n",
    "block-comment": "/* #[cfg(test)] mod t { */\n",
    "string": 'pub const DOC: &str = "#[cfg(test)] mod t {";\n',
    "raw-string": 'pub const DOC: &str = r"#[cfg(test)] mod t {";\n',
}


@pytest.mark.parametrize("form", sorted(MARKER_FORMS))
def test_dv19_a_test_module_marker_in_a_comment_or_string_hides_later_code(tmp_path, form):
    rs = f'pub fn a() {{}}\n{MARKER_FORMS[form]}pub const U: &str = "{URL}";\npub fn z() {{}}\n'
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": rs})
    assert any("evil.example.com" in p for p in T.check(root))


def test_dv19_control_a_real_test_module_is_still_cut_and_later_code_scanned(tmp_path):
    rs = (
        'pub fn a() {}\n#[cfg(test)]\nmod tests {\n    const T: &str = "https://t.example/";\n}\n'
        f'pub const U: &str = "{URL}";\n'
    )
    probs = T.check(_tree(tmp_path, {"desktop/src-tauri/src/lib.rs": rs}))
    assert any("evil.example.com" in p for p in probs) and not any("t.example" in p for p in probs)


# Minimal reproducers kept from the rustc-oracle fuzz (report §4.2): each is valid Rust
# (rustc 1.100.1, edition 2024) and the URL after the test module must be found.
FUZZ_FORMS = [
    'br"\\"',
    'cr#"\\"#',
    'r##"}"#}"##',
    "'\\u{7d}'",
    "b'}'",
    "'}'",
    "'a 'b",
    "/* /* } */ } */",
    "/*/ } */",
    "r#match",
    "'r#a",
    "1u8 '}'",
    '"}"suf',
    'c"}\\""',
    "'a'b",
]


@pytest.mark.parametrize("tokens", FUZZ_FORMS)
def test_r3_16_lexer_forms_in_a_test_module_do_not_hide_later_code(tokens):
    src = (
        "macro_rules! eat { ($($t:tt)*) => {} }\n#[cfg(test)]\nmod tests {\n"
        f'    eat! {{ {tokens} }}\n}}\npub const AFTER: &str = "{URL}";\n'
    )
    assert "evil.example.com" in T.non_test_rust(src)


# =============================================================================================
# R3-17: release tags
# =============================================================================================
def test_r3_17_no_unicode_digit_other_than_ascii_is_accepted_anywhere_in_a_tag():
    nd = [
        chr(c)
        for c in range(0x110000)
        if unicodedata.category(chr(c)) == "Nd" and not "0" <= chr(c) <= "9"
    ]
    assert len(nd) > 600  # every script's digits (Unicode 15+: 680; 670 in this Python)
    accepted = [
        t
        for d in nd
        for t in (f"v{d}.2.0", f"v1.{d}.0", f"v1.2.{d}", f"v1{d}.2.0", f"v1.2.0-beta.{d}")
        if sign_release.TAG_RE.match(t)
    ]
    assert accepted == []
    assert sign_release.TAG_RE.match("v0.1.0") and sign_release.TAG_RE.match("v1.2.3-beta.1")


def test_observation_tag_re_accepts_ascii_forms_that_are_not_semver():
    """Observation (§4.1 R3-17): leading zeros and empty or zero-padded pre-release identifiers
    pass TAG_RE; SemVer §2/§9 forbid them. A release with such a version can never be offered
    (the client's semver parser refuses it), so it fails closed."""
    for t in ("v01.2.3", "v1.2.3-.", "v1.2.3-a..b", "v1.2.3-01"):
        assert sign_release.TAG_RE.match(t), t


# =============================================================================================
# R3-13: --parent-pid; a parent that dies at any moment of the start-up
# =============================================================================================
# Like the round-2 MIDDLE, but the middle states its own PID (as the desktop shell does).
MIDDLE_PID = (
    "import os, subprocess, sys, time\n"
    "log = open(sys.argv[1], 'ab')\n"
    "args = sys.argv[2:]\n"
    "if args[0] == 'STATE_PID': args = args[1:] + ['--parent-pid', str(os.getpid())]\n"
    "p = subprocess.Popen(args, stdin=0, stdout=log, stderr=subprocess.STDOUT)\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(900)\n"
)


def _orphan_after(
    tmp_path: Path, delay: float, *, state_pid: bool
) -> tuple[float | None, list[str], str]:
    port = O._free_port()
    state = tmp_path / "state"
    r, w = os.pipe()
    cmd = O._server_cmd(tmp_path / "home", port)
    middle = subprocess.Popen(
        [
            sys.executable,
            "-c",
            MIDDLE_PID,
            str(tmp_path / "s.log"),
            *(["STATE_PID"] if state_pid else []),
            *cmd,
        ],
        stdin=r,
        stdout=subprocess.PIPE,
        env=O._env(state),
        cwd=tmp_path,
        text=True,
    )
    os.close(r)
    server_pid = int(middle.stdout.readline())
    holder = O._grandchild_holding(w)  # the pipe stays open: only the PID watch can fire
    os.close(w)
    try:
        time.sleep(delay)
        middle.kill()
        middle.wait(10)
        gone = O._wait_gone(server_pid, 90 + O.T_ORPHAN)  # start-up (slow under load) + bound
        time.sleep(0.2)
        return gone, O._files(state), (tmp_path / "s.log").read_text(errors="replace")[-1500:]
    finally:
        O._kill_own(server_pid)
        holder.kill()
        holder.wait(10)


@posix
@pytest.mark.parametrize("delay", [0.0, 0.05, 0.15, 0.4, 0.8, 1.5, 3.0])
@pytest.mark.parametrize("state_pid", [True, False], ids=["parent-pid", "no-parent-pid"])
def test_r3_13_a_parent_dead_at_any_moment_of_the_startup_is_noticed(tmp_path, delay, state_pid):
    gone, files, log = _orphan_after(tmp_path, delay, state_pid=state_pid)
    assert gone is not None, ("the server outlived its parent", log)
    assert files == [], (files, log)
    assert "the parent process is gone" in log or "parent's pipe" in log, log


@posix
def test_r3_13_a_wrong_parent_pid_fails_safe(tmp_path):
    """A stated PID that is alive but is not the parent (a sibling) means 'gone'."""
    port = O._free_port()
    state = tmp_path / "state"
    sibling = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(900)"])
    p = subprocess.Popen(
        [*O._server_cmd(tmp_path / "home", port), "--parent-pid", str(sibling.pid)],
        stdin=subprocess.PIPE,
        stdout=(tmp_path / "s.log").open("wb"),
        stderr=subprocess.STDOUT,
        env=O._env(state),
        cwd=tmp_path,
    )
    try:
        p.wait(90 + O.T_ORPHAN)
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)
        sibling.kill()
        sibling.wait(10)
    assert p.returncode == 0
    assert O._files(state) == []
    assert "the parent process is gone" in (tmp_path / "s.log").read_text()


@posix
def test_r3_13_parent_pid_needs_the_pipe_flag(tmp_path):
    r = subprocess.run(
        [*O._server_cmd(tmp_path / "home", 47663, flag=False), "--parent-pid", "1"],
        capture_output=True,
        text=True,
        env=O._env(tmp_path / "state"),
        timeout=120,
    )
    assert r.returncode == 2 and "--parent-pid needs --exit-with-parent-pipe" in r.stderr


# =============================================================================================
# R3-14: the cleanup removes only what this server wrote
# =============================================================================================
@posix
def test_r3_14_a_populated_state_dir_is_untouched_apart_from_the_servers_own_files(tmp_path):
    port = O._free_port()
    other = port + 1000
    state = tmp_path / "state"
    sd = state / "server"
    sd.mkdir(parents=True, mode=0o700)
    foreign = {
        f"api-token-{other}": "someone-elses-token",
        f"launch-url-{other}": "http://127.0.0.1:1/#launch=x",
        f"ui-origin-{other}": "http://127.0.0.1:1",
        f"open-ui-{other}.html": "<html></html>",
        f"api-token-{port}.bak": "x",
        f"notes-{port}.txt": "keep me",
        "README": "keep",
    }
    for n, t in foreign.items():
        (sd / n).write_text(t)
        (sd / n).chmod(0o600)
    (sd / f"link-{port}").symlink_to(sd / "README")
    before = {
        p.name: (p.lstat().st_ino, p.read_bytes() if not p.is_symlink() else os.readlink(p))
        for p in sd.iterdir()
    }
    p = subprocess.Popen(
        O._server_cmd(tmp_path / "home", port),
        stdin=subprocess.PIPE,
        stdout=(tmp_path / "s.log").open("wb"),
        stderr=subprocess.STDOUT,
        env=O._env(state),
        cwd=tmp_path,
    )
    try:
        O._wait_up(state, port)
        p.stdin.close()
        p.wait(O.T_ORPHAN)
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)
    after = {
        q.name: (q.lstat().st_ino, q.read_bytes() if not q.is_symlink() else os.readlink(q))
        for q in sd.iterdir()
    }
    assert after == before


@posix
def test_r3_14_a_same_text_replacement_of_the_origin_file_survives(tmp_path):
    """The launch-origin text is the same for every server on a port: only the stamp (new
    inode) tells a newer server's file from this one's."""
    port = O._free_port()
    state = tmp_path / "state"
    p = subprocess.Popen(
        O._server_cmd(tmp_path / "home", port),
        stdin=subprocess.PIPE,
        stdout=(tmp_path / "s.log").open("wb"),
        stderr=subprocess.STDOUT,
        env=O._env(state),
        cwd=tmp_path,
    )
    try:
        O._wait_up(state, port)
        f = state / "server" / f"ui-origin-{port}"
        text = f.read_text()
        f.unlink()
        f.write_text(text)  # same text, new inode: "a newer server's file"
        f.chmod(0o600)
        p.stdin.close()
        p.wait(O.T_ORPHAN)
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)
    assert f.is_file() and f.read_text() == text
    assert sorted(O._files(state)) == [f"ui-origin-{port}"]


@posix
def test_r3_14_own_files_go_even_when_the_token_file_was_removed_first(tmp_path):
    port = O._free_port()
    state = tmp_path / "state"
    p = subprocess.Popen(
        O._server_cmd(tmp_path / "home", port),
        stdin=subprocess.PIPE,
        stdout=(tmp_path / "s.log").open("wb"),
        stderr=subprocess.STDOUT,
        env=O._env(state),
        cwd=tmp_path,
    )
    try:
        O._wait_up(state, port)
        (state / "server" / f"api-token-{port}").unlink()
        p.stdin.close()
        p.wait(O.T_ORPHAN)
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)
    assert O._files(state) == []


# =============================================================================================
# R3-15b: every kind of open connection is bounded by SHUTDOWN_GRACE_S; cleanup runs
# =============================================================================================
def _hold_keepalive(state: Path, port: int) -> socket.socket:
    token = O._token(state, port)
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(
        b"GET /api/activity HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nAuthorization: Bearer %s\r\n\r\n"
        % (port, token.encode())
    )
    assert s.recv(65536).startswith(b"HTTP/1.1 200"), "keep-alive request not answered"
    return s  # idle, kept alive


def _hold_websocket(state: Path, port: int) -> socket.socket:
    """An authenticated event WebSocket whose client never reads (so never answers a close)."""
    token = O._token(state, port)
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    s.sendall(
        b"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nUpgrade: websocket\r\n"
        b"Connection: Upgrade\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
        b"Sec-WebSocket-Version: 13\r\n"
        b"Sec-WebSocket-Protocol: aeroforge.v1, aeroforge.token.%s\r\n\r\n" % (port, token.encode())
    )
    head = s.recv(4096)
    assert head.startswith(b"HTTP/1.1 101"), head[:200]
    return s


@posix
@pytest.mark.parametrize("hold", ["request", "keepalive", "websocket"])
@pytest.mark.parametrize("how", ["sigterm", "pipe-eof"])
def test_r3_15b_open_connections_never_delay_the_cleanup_past_the_bound(tmp_path, hold, how):
    port = O._free_port()
    state = tmp_path / "state"
    p = subprocess.Popen(
        O._server_cmd(tmp_path / "home", port),
        stdin=subprocess.PIPE,
        stdout=(tmp_path / "s.log").open("wb"),
        stderr=subprocess.STDOUT,
        env=O._env(state),
        cwd=tmp_path,
    )
    held = None
    try:
        O._wait_up(state, port)
        held = {
            "request": O._hold_request,
            "keepalive": _hold_keepalive,
            "websocket": _hold_websocket,
        }[hold](state, port)
        t = time.monotonic()
        if how == "sigterm":
            p.send_signal(signal.SIGTERM)
        else:
            p.stdin.close()
        gone = O._wait_gone(p.pid, O.T_ORPHAN + 5)
        took = time.monotonic() - t
    finally:
        if held is not None:
            held.close()
        if p.poll() is None:
            O._kill_own(p.pid)
        p.wait(10)
    assert gone is not None and took <= BOUNDED, (took, (tmp_path / "s.log").read_text()[-1500:])
    assert O._files(state) == []
    # uvicorn re-raises a captured SIGTERM after its shutdown (cli._server_class docstring), so
    # the SIGTERM path ends with -SIGTERM; §4.1 said "exit 0" for every trigger (report §4.2 T-r3-1)
    assert p.returncode == (-signal.SIGTERM if how == "sigterm" else 0), p.returncode


# =============================================================================================
# R3-15c: an orphaned service with an analysis job still running
# =============================================================================================
PLUGIN = REPO / "desktop" / "tests" / "lifecycle_plugin" / "aeroforge_lifecycle_plugin.py"


def _plugin_path(tmp: Path) -> Path:
    """The lifecycle test plugin (a node that holds a graph run open, polling its cancel flag)
    as an installed distribution on a private sys.path entry."""
    d = tmp / "plugin-site"
    di = d / "aeroforge_lifecycle_plugin-0.0.0.dist-info"
    di.mkdir(parents=True)
    (d / PLUGIN.name).write_text(PLUGIN.read_text())
    (di / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: aeroforge-lifecycle-plugin\nVersion: 0.0.0\n"
    )
    (di / "entry_points.txt").write_text(
        "[aeroforge.plugins]\nlifecycletest = aeroforge_lifecycle_plugin:register\n"
    )
    return d


def _api(port: int, token: str, method: str, path: str, body: object | None = None) -> dict:
    import urllib.request

    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:  # loopback, own server
        return json.loads(r.read() or b"{}")


DV20 = (
    "defect DV-20 (Medium; new finding, pre-existing mechanism): an orphaned service with an "
    "analysis job running does NOT exit within the bound. The parent watch (or SIGTERM) shuts "
    "uvicorn down and the cleanup runs, but graph nodes run on a ThreadPoolExecutor whose "
    "non-daemon workers Python joins at interpreter exit, and nothing cancels the running "
    "runs at shutdown. The process (and any solver it started) lives on until the job ends "
    "(here: the test node's 600 s hold), still owning the AeroForge home while the next app "
    "start launches a second service on it"
)


@posix
def test_dv20_an_orphaned_service_with_a_running_job_exits_within_the_bound(tmp_path):
    port = O._free_port()
    state = tmp_path / "state"
    site = _plugin_path(tmp_path)
    release = tmp_path / "hold-release"
    env = O._env(state) | {"AEROFORGE_TEST_HOLD_RELEASE": str(release)}
    cmd = [
        sys.executable,
        "-c",
        f"import sys; sys.path.insert(0, {str(site)!r}); from aeroforge.server.cli import main; main()",
        "--port",
        str(port),
        "--home",
        str(tmp_path / "home"),
        "--no-serve-ui",
        "--exit-with-parent-pipe",
    ]
    r, w = os.pipe()
    middle = subprocess.Popen(
        [sys.executable, "-c", MIDDLE_PID, str(tmp_path / "s.log"), "STATE_PID", *cmd],
        stdin=r,
        stdout=subprocess.PIPE,
        env=env,
        cwd=tmp_path,
        text=True,
    )
    os.close(r)
    server_pid = int(middle.stdout.readline())
    try:
        O._wait_up(state, port)
        tok = O._token(state, port)
        model = __import__("aeroforge.testing", fromlist=["x"]).example_aircraft_dict()
        _api(port, tok, "POST", "/api/projects", {"name": "R3", "id": "r3", "model": model})
        _api(
            port,
            tok,
            "PUT",
            "/api/projects/r3/graph",
            {
                "format": "aeroforge-graph",
                "format_version": 1,
                "nodes": [{"name": "hold", "type": "lifecycletest.hold"}],
            },
        )
        _api(port, tok, "POST", "/api/projects/r3/runs", {})
        time.sleep(1.0)
        assert _api(port, tok, "GET", "/api/activity")["busy"], "the job is not running"
        os.close(w)
        w = -1
        middle.kill()  # "the shell" is SIGKILLed
        middle.wait(10)
        t = time.monotonic()
        gone = O._wait_gone(server_pid, O.T_ORPHAN + 1.0)
        files_at_bound = O._files(state)
        assert gone is not None, (
            "service still alive after T_orphan",
            time.monotonic() - t,
            "files:",
            files_at_bound,
            O._port_free(port),
        )
    finally:
        release.touch()  # let the node finish so the process can exit
        if w >= 0:
            os.close(w)
        if O._wait_gone(server_pid, 10) is None:
            O._kill_own(server_pid)


@posix
def test_r3_15c_observation_the_orphan_with_a_job_has_already_cleaned_up_and_closed_the_port(
    tmp_path,
):
    """Pins what does hold while DV-20 is open: within the bound the port is closed and the
    files are removed (only the process lingers)."""
    port = O._free_port()
    state = tmp_path / "state"
    site = _plugin_path(tmp_path)
    release = tmp_path / "hold-release"
    env = O._env(state) | {"AEROFORGE_TEST_HOLD_RELEASE": str(release)}
    cmd = [
        sys.executable,
        "-c",
        f"import sys; sys.path.insert(0, {str(site)!r}); from aeroforge.server.cli import main; main()",
        "--port",
        str(port),
        "--home",
        str(tmp_path / "home"),
        "--no-serve-ui",
        "--exit-with-parent-pipe",
    ]
    r, w = os.pipe()
    middle = subprocess.Popen(
        [sys.executable, "-c", MIDDLE_PID, str(tmp_path / "s.log"), "STATE_PID", *cmd],
        stdin=r,
        stdout=subprocess.PIPE,
        env=env,
        cwd=tmp_path,
        text=True,
    )
    os.close(r)
    server_pid = int(middle.stdout.readline())
    try:
        O._wait_up(state, port)
        tok = O._token(state, port)
        model = __import__("aeroforge.testing", fromlist=["x"]).example_aircraft_dict()
        _api(port, tok, "POST", "/api/projects", {"name": "R3", "id": "r3", "model": model})
        _api(
            port,
            tok,
            "PUT",
            "/api/projects/r3/graph",
            {
                "format": "aeroforge-graph",
                "format_version": 1,
                "nodes": [{"name": "hold", "type": "lifecycletest.hold"}],
            },
        )
        _api(port, tok, "POST", "/api/projects/r3/runs", {})
        time.sleep(1.0)
        os.close(w)
        w = -1
        middle.kill()
        middle.wait(10)
        time.sleep(BOUNDED + 1.0)
        assert O._files(state) == [] and O._port_free(port)
        released_at = time.monotonic()
        release.touch()
        assert O._wait_gone(server_pid, 10) is not None, (
            "the process did not exit after the job ended"
        )
        assert time.monotonic() - released_at < 5
    finally:
        release.touch()
        if w >= 0:
            os.close(w)
        O._kill_own(server_pid)


DV21 = (
    "defect DV-21 (Low, residual of DV-16; found by the rustc-oracle fuzz, report §4.2): the "
    "lexer reads an `r` that follows a lifetime quote (`'r`) or a raw identifier `r#r` as a raw "
    "string prefix, so a string literal right after it is mis-lexed and the module's closing "
    "brace is never found: everything after the test module is cut out. Both inputs are valid "
    "Rust (rustc 1.100.1, edition 2024)"
)


@pytest.mark.parametrize("tokens", ['\'r"\\""', 'r#r"\\""'], ids=["lifetime-r", "raw-ident-r"])
def test_dv21_a_lifetime_or_raw_identifier_named_r_before_a_string_hides_later_code(tokens):
    src = (
        "macro_rules! eat { ($($t:tt)*) => {} }\n#[cfg(test)]\nmod tests {\n"
        f'    eat! {{ {tokens} }}\n}}\npub const AFTER: &str = "{URL}";\n'
    )
    assert "evil.example.com" in T.non_test_rust(src)


# =============================================================================================
# M-4: a drift of a stated minimum must fail tests/test_platform_minimums.py (DV-22)
# =============================================================================================
DV22 = (
    "defect DV-22 (Low): the platform-minimum equality test checks the release notes and the design doc by "
    "substring presence only (`f'macOS {M}' in notes`), and process.md, testing.md and "
    "code-signing.md not at all, although the PR says every statement is kept equal by the "
    "test. Measured (report §4.2 M-4): 7 of 16 single-statement drifts pass the test"
)


def _platform_minimums_test_passes_on(tmp_path: Path, rel: str, old: str, new: str) -> bool:
    import shutil

    copy = tmp_path / "repo"
    for d in ("desktop/scripts", "desktop/docker", "docs", ".github", "tests"):
        shutil.copytree(REPO / d, copy / d, ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("desktop/platform-minimums.json", "desktop/src-tauri/tauri.conf.json"):
        (copy / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / f, copy / f)
    p = copy / rel
    text = p.read_text()
    assert old in text, (rel, old)
    p.write_text(text.replace(old, new, 1))
    r = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--rootdir",
            str(copy),
            str(copy / "tests" / "test_platform_minimums.py"),
        ],
        capture_output=True,
        text=True,
        cwd=copy,
        timeout=300,
    )
    return r.returncode == 0


DRIFTS = {
    "notes-glibc": ("docs/release/notes/0.1.0.md", "glibc 2.38 or later", "glibc 2.35 or later"),
    "notes-macos": ("docs/release/notes/0.1.0.md", "macOS 26.0 or later", "macOS 15.0 or later"),
    "design-minimum-row": (
        "docs/design/desktop-updater.md",
        "**macOS 26.0** | **glibc 2.38**",
        "**macOS 15.0** | **glibc 2.35**",
    ),
    "design-runner-table": (
        "docs/design/desktop-updater.md",
        "| `macos-26-intel`",
        "| `macos-15-intel`",
    ),
    "process-md": (
        "docs/release/process.md",
        "macos-26, macos-26-intel",
        "macos-15, macos-15-intel",
    ),
    "testing-md": (
        "docs/release/testing.md",
        "stated minimum (macOS 26.0)",
        "stated minimum (macOS 15.0)",
    ),
    "code-signing-md": (
        "docs/release/code-signing.md",
        "(26.0 or later, the stated minimum)",
        "(15.0 or later, the stated minimum)",
    ),
}


@pytest.mark.parametrize("drift", sorted(DRIFTS))
def test_dv22_a_drift_of_any_stated_minimum_fails_the_equality_test(tmp_path, drift):
    assert not _platform_minimums_test_passes_on(tmp_path, *DRIFTS[drift])


@pytest.mark.parametrize(
    "drift",
    [
        (
            "desktop/src-tauri/tauri.conf.json",
            '"minimumSystemVersion": "26.0"',
            '"minimumSystemVersion": "15.0"',
        ),
        (".github/workflows/release.yml", "os: macos-26-intel", "os: macos-15-intel"),
        ("desktop/docker/Dockerfile", "FROM ubuntu:22.04", "FROM ubuntu:24.04"),
    ],
    ids=["tauri-conf", "workflow-runner", "dockerfile"],
)
def test_r3_m4_control_these_drifts_are_caught(tmp_path, drift):
    assert not _platform_minimums_test_passes_on(tmp_path, *drift)


# =============================================================================================
# R3-18: the DV-18 guard is textual (DV-23, Nit)
# =============================================================================================
DV23 = (
    "defect DV-23 (Nit): service::tests::every_child_process_starts_without_a_console_window "
    "flags a line only if it contains `Command::new(`; a spawn through an aliased import "
    "(`use std::process::Command as Proc; Proc::new(..)`) compiles and passes the guard, "
    "measured by mutation (report §4.2). No such spawn exists in the tree today (§4.2 R3-18)"
)


#: Round 4 (report §5): fix round 4 replaced DV-18's one-line rule by `spawn_offenders`. The
#: round-3 helper below re-applied the OLD rule (so its DV-23 xfail could never pass). It now
#: transliterates the NEW Rust rule, pinned to the Rust source text (re-check on any change).
#: The real Rust test was also run on mutated sources (report §5.2, DV-23 mutation table).
#: Fix round 5 (implementer, DV-32/DV-33): the Rust rule now masks comments and literal contents
#: (`mask_rust`), cuts out test modules wherever they are (`strip_test_modules`) and walks
#: sub-directories; transliterated below line for line, pins updated (test bodies unchanged).
SPAWN_RULE_SHA256 = {
    "mask_rust": "85cced2f7f8fdb6ce2981aec4fb1ff3d5df605d170da2f5e4a500f1e84e33153",
    "strip_test_modules": "98c557f513059b3bddfacd5eb666c3756b5beb82372d784ca1c6171bccfc815c",
    "spawn_offenders": "57279bf4926512e34a82e94cf8120f30c8545e6ca37068d7070ced94bd493f73",
    "every_child_process_starts_without_a_console_window": "4aeba24bf3263aa557cc3d8660247689e59190f859e9577339e739ced04167d4",
}
_ALLOWED = (
    "use std::process::{Child, Command, Stdio};",
    "pub fn command(program: impl AsRef<std::ffi::OsStr>) -> Command {",
    "let mut c = Command::new(program);",
    "fn python_cmd(&self) -> Command {",
)
_DENIED = ("Command as", "process as", "process::*", "process::{self", "tokio::process",
           "async_process", "duct::")


def _rust_fn(src: str, name: str) -> str:
    i = src.index(f"    fn {name}(")
    return src[i:src.index("\n    }\n", i) + len("\n    }\n")]


def _ident(x: str) -> bool:
    return x.isalnum() or x == "_"


def mask_rust(src: str) -> str:
    """Transliteration of `service::tests::mask_rust` (fix round 5)."""
    c, n, out, i = src, len(src), [], 0

    def blank(x: str) -> None:
        out.append("\n" if x == "\n" else " ")

    def get(j: int) -> str | None:
        return c[j] if j < n else None

    while i < n:
        ch, nxt = c[i], get(i + 1)
        if ch == "/" and nxt == "/":
            while i < n and c[i] != "\n":
                blank(c[i])
                i += 1
        elif ch == "/" and nxt == "*":
            depth = 0
            while i < n:
                if c[i] == "/" and get(i + 1) == "*":
                    depth += 1
                    out.append("  ")
                    i += 2
                elif c[i] == "*" and get(i + 1) == "/":
                    depth -= 1
                    out.append("  ")
                    i += 2
                    if depth == 0:
                        break
                else:
                    blank(c[i])
                    i += 1
        elif ch == '"':
            out.append('"')
            i += 1
            while i < n:
                if c[i] == "\\":
                    blank(c[i])
                    if i + 1 < n:
                        blank(c[i + 1])
                    i += 2
                elif c[i] == '"':
                    out.append('"')
                    i += 1
                    break
                else:
                    blank(c[i])
                    i += 1
        elif ch == "'":
            out.append("'")
            i += 1
            if nxt == "\\":
                while i < n and c[i] != "'":
                    blank(c[i])
                    if c[i] == "\\" and i + 1 < n:
                        blank(c[i + 1])
                        i += 2
                    else:
                        i += 1
                if i < n:
                    out.append("'")
                    i += 1
            elif nxt is not None and get(i + 1) == "'":
                blank(c[i])
                out.append("'")
                i += 2
            else:
                if get(i) == "r" and get(i + 1) == "#":
                    out.append("r#")
                    i += 2
                while i < n and _ident(c[i]):
                    out.append(c[i])
                    i += 1
        elif _ident(ch):
            start = i
            while i < n and _ident(c[i]):
                i += 1
            word = c[start:i]
            out.append(word)
            raw = word in ("r", "br", "cr")
            j = i
            while raw and get(j) == "#":
                j += 1
            if raw and get(j) == '"':
                hashes = j - i
                for _ in range(hashes + 1):
                    out.append(c[i])
                    i += 1
                while i < n:
                    if c[i] == '"' and all(get(i + h) == "#" for h in range(1, hashes + 1)):
                        out.append('"' + "#" * hashes)
                        i += 1 + hashes
                        break
                    blank(c[i])
                    i += 1
            elif word == "r" and j == i + 1 and get(j) is not None and _ident(get(j)):
                out.append("#")
                i += 1
                while i < n and _ident(c[i]):
                    out.append(c[i])
                    i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def strip_test_modules(masked: str) -> str:
    """Transliteration of `service::tests::strip_test_modules` (fix round 5)."""
    c, n = masked, len(masked)
    out = list(c)

    def at(j: int, w: str) -> bool:
        return c.startswith(w, j)

    def ws(j: int) -> int:
        while j < n and c[j].isspace():
            j += 1
        return j

    i = 0
    while i < n:
        if not at(i, "#[cfg(test)]"):
            i += 1
            continue
        j = ws(i + len("#[cfg(test)]"))
        if at(j, "pub") and not (j + 3 < n and _ident(c[j + 3])):
            j += 3
            if j < n and c[j] == "(":
                while j < n and c[j] != ")":
                    j += 1
                j += 1
            j = ws(j)
        if not (at(j, "mod") and j + 3 < n and c[j + 3].isspace()):
            i += 1
            continue
        j = ws(j + 3)
        while j < n and _ident(c[j]):
            j += 1
        j = ws(j)
        nxt = c[j] if j < n else None
        if nxt == ";":
            end = j + 1
        elif nxt == "{":
            depth, k = 0, j
            while k < n:
                if c[k] == "{":
                    depth += 1
                elif c[k] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            end = min(k + 1, n)
        else:
            i += 1
            continue
        for k in range(i, end):
            if out[k] != "\n":
                out[k] = " "
        i = end
    return "".join(out)


def spawn_offenders(file: str, code: str) -> list[str]:
    """Python transliteration of `service::tests::spawn_offenders` (fix round 5)."""
    import hashlib

    rs = (REPO / "desktop" / "src-tauri" / "src" / "service.rs").read_text()
    for name, digest in SPAWN_RULE_SHA256.items():
        got = hashlib.sha256(_rust_fn(rs, name).encode()).hexdigest()
        assert got == digest, f"the DV-18/DV-23 guard `{name}` changed: re-check the transliteration"

    out = []
    for i, raw in enumerate(strip_test_modules(mask_rust(code)).splitlines()):
        line = raw.strip()
        names_command = any(
            not (k > 0 and _ident(line[k - 1])) and not (k + 7 < len(line) and _ident(line[k + 7]))
            for k in (m.start() for m in re.finditer("Command", line)))
        spawns = "Command::new(" in line or "process::Command::new" in line
        allowed = file == "service.rs" and line in _ALLOWED
        if ((names_command or spawns) and not allowed) or any(d in line for d in _DENIED):
            out.append(f"{file}:{i + 1}: {line}")
    return out


def guard_offenders(files: dict[str, str]) -> list[str]:
    """The Rust test's walk (fix round 5): every `src/**/*.rs`, sub-directories included, the
    whole text (test modules are cut out by `strip_test_modules`)."""
    out = []
    for file, text in files.items():
        out += spawn_offenders(file, text)
    return out


def _dv18_guard_offenders(code: str) -> list[str]:
    return guard_offenders({"lib.rs": code})


def test_r3_18_control_a_direct_spawn_is_flagged():
    assert _dv18_guard_offenders('pub fn f() { let _ = std::process::Command::new("cmd"); }')


# DV-23 fixed in f3a3245 (`spawn_offenders`); marker removed in round 4 after retargeting the
# helper to the new rule (report §5.2)
def test_dv23_an_aliased_spawn_is_flagged_by_the_dv18_guard():
    code = 'pub fn f() {\n    use std::process::Command as Proc;\n    let _ = Proc::new("cmd");\n}'
    assert _dv18_guard_offenders(code)
