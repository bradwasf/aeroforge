#!/usr/bin/env python3
"""Desktop update lifecycle test on the real app (docs/design/desktop-updater.md §6.2, L0–L10).

TEST ONLY. Everything secret or trusted here is THROWAWAY and lives in one temporary directory
that is deleted at the end (unless ``--keep``):

* two minisign key pairs from ``testkeys.py`` (the build's test key and a "wrong" key);
* two throwaway certificate authorities and server certificates for ``127.0.0.1`` (openssl).
  The app trusts the first CA only through ``AEROFORGE_TEST_EXTRA_CA``, read by test builds
  only; **the system trust store and keychains are never touched**;
* the test data directories, app copies, logs and served files.

It builds two test versions of the app with ``--features throwaway-test-key``: N = 0.0.1 and
N+1 = 0.0.2 (also ``test-settings-v2``, a synthetic desktop-settings migration). The runtime
includes a test-only plugin (``desktop/tests/lifecycle_plugin``) whose node holds a graph run
open, so deferral is tested against a real service job. N+1's update artifact is packaged and
signed with ``package_updates.py`` and ``make_release.py`` exactly as the release workflow does,
and served by a local HTTPS server (Python ``ssl``) on 127.0.0.1.

The app is driven by its test-only automation hook (``AEROFORGE_TEST_AUTOMATION``; see
``src-tauri/src/automation.rs``), which writes JSON events to a log this script reads. The
service API is called with the per-start token from the test data directory, as a script
client of docs/api.md would.

Scenarios (pass criteria in the design doc): L0 IDE sign-in by launch code; L1 update N→N+1;
L2 tampered artifact; L3 wrong key; L4 signed-version mismatch; L5 HTTPS requirement (http
endpoint, untrusted CA, http download URL); L6 deferral (running job, unsaved client state);
L7 migration with backup and readable home; L8 failed migration; L9 rollback (reinstall N,
downgrade guards, restore); L10 offline / auto-check off (exact requests recorded).

macOS arm64 or x86_64 only (the .app bundle format). Needs port 47610 free; it never stops a
process it did not start. Usage::

    python3 desktop/scripts/lifecycle_test.py [--skip-build] [--keep] [--report out.json]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import os
import platform
import plistlib
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parent
REPO = DESKTOP.parent
TAURI_DIR = DESKTOP / "src-tauri"
sys.path.insert(0, str(HERE))
import make_release  # noqa: E402
import testkeys  # noqa: E402

API_PORT = 47610
N, N1 = "0.0.1", "0.0.2"
RUNTIME_DIR = DESKTOP / "runtime-lifecycle"
PLUGIN_SRC = DESKTOP / "tests" / "lifecycle_plugin" / "aeroforge_lifecycle_plugin.py"
APP_NAME = "AeroForge.app"
EXE_REL = Path("Contents/MacOS/aeroforge-desktop")
CLIENT_ID = "lifecycle-test-client"

results: list[dict[str, Any]] = []


def say(msg: str) -> None:
    print(f"[lifecycle] {msg}", flush=True)


def record(sid: str, name: str, ok: bool, evidence: Any) -> None:
    results.append({"id": sid, "name": name, "pass": bool(ok), "evidence": evidence})
    say(f"{'PASS' if ok else 'FAIL'} {sid} {name}: {json.dumps(evidence, default=str)[:400]}")


def run(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess:
    say("$ " + " ".join(str(c) for c in cmd)[:300])
    return subprocess.run(cmd, check=True, **kw)


# ---------------------------------------------------------------------------------------------
# throwaway TLS
# ---------------------------------------------------------------------------------------------
OPENSSL_CFG = """[req]
distinguished_name = dn
prompt = no
[dn]
CN = placeholder
[v3_ca]
basicConstraints = critical,CA:TRUE
keyUsage = critical,keyCertSign,cRLSign
subjectKeyIdentifier = hash
[v3_srv]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = IP:127.0.0.1
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
"""


def make_ca_and_server(d: Path, name: str) -> tuple[Path, Path, Path]:
    """Throwaway CA + 127.0.0.1 server cert (2-day validity). Returns (ca.pem, srv.pem, srv.key)."""
    d.mkdir(parents=True, exist_ok=True)
    cfg = d / "openssl.cnf"
    cfg.write_text(OPENSSL_CFG)
    ca_key, ca = d / "ca.key", d / "ca.pem"
    key, csr, crt = d / "srv.key", d / "srv.csr", d / "srv.pem"
    q = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(ca_key),
         "-out", str(ca), "-days", "2", "-config", str(cfg), "-extensions", "v3_ca",
         "-subj", f"/CN=AeroForge THROWAWAY lifecycle test CA {name}"], **q)
    run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(csr),
         "-config", str(cfg), "-subj", "/CN=127.0.0.1"], **q)
    run(["openssl", "x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
         "-CAcreateserial", "-out", str(crt), "-days", "2", "-extfile", str(cfg),
         "-extensions", "v3_srv"], **q)
    return ca, crt, key


class Served:
    """HTTPS static file server on 127.0.0.1 that records every request (method, path, headers)."""

    def __init__(self, root: Path, cert: Path, key: Path) -> None:
        self.root = root
        self.requests: list[dict[str, Any]] = []
        served = self

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a: Any, **kw: Any) -> None:
                super().__init__(*a, directory=str(served.root), **kw)

            def log_message(self, *_a: Any) -> None:  # quiet
                pass

            def do_GET(self) -> None:
                served.requests.append({"method": "GET", "path": self.path,
                                        "headers": dict(self.headers.items()),
                                        "t": time.time()})
                super().do_GET()

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(str(cert), str(key))
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def url(self, rel: str) -> str:
        return f"https://127.0.0.1:{self.port}/{rel}"

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


# ---------------------------------------------------------------------------------------------
# build
# ---------------------------------------------------------------------------------------------
def plugin_wheel(out: Path) -> Path:
    """Pack the test-only plugin into a pure-Python wheel (no build backend, no network)."""
    name, ver = "aeroforge_lifecycle_plugin", "0.0.0"
    whl = out / f"{name}-{ver}-py3-none-any.whl"
    di = f"{name}-{ver}.dist-info"
    files = {
        f"{name}.py": PLUGIN_SRC.read_bytes(),
        f"{di}/METADATA": f"Metadata-Version: 2.1\nName: aeroforge-lifecycle-plugin\nVersion: {ver}\n"
                          "Summary: TEST ONLY - AeroForge desktop lifecycle test plugin\n".encode(),
        f"{di}/WHEEL": b"Wheel-Version: 1.0\nGenerator: lifecycle_test.py\nRoot-Is-Purelib: true\n"
                       b"Tag: py3-none-any\n",
        f"{di}/entry_points.txt": f"[aeroforge.plugins]\nlifecycletest = {name}:register\n".encode(),
    }
    record_lines = []
    for p, data in files.items():
        h = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record_lines.append(f"{p},sha256={h},{len(data)}")
    record_lines.append(f"{di}/RECORD,,")
    files[f"{di}/RECORD"] = ("\n".join(record_lines) + "\n").encode()
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(whl, "w", zipfile.ZIP_DEFLATED) as z:
        for p, data in files.items():
            z.writestr(p, data)
    return whl


def tauri_build(version: str, features: str, pubkey: str, out: Path) -> Path:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AEROFORGE_", "TAURI_SIGNING"))}
    env["AEROFORGE_TEST_UPDATER_PUBKEY"] = pubkey
    resources = {"bundle": {"resources": {"../runtime-lifecycle/": "runtime/", "../../web/dist/": "web/"}}}
    run([*testkeys.tauri_cli(), "build", "--features", features, "--bundles", "app",
         "--config", json.dumps(resources), "--config", json.dumps({"version": version})],
        cwd=DESKTOP, env=env)
    app = TAURI_DIR / "target" / "release" / "bundle" / "macos" / APP_NAME
    dest = out / version / APP_NAME
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(app, dest, symlinks=True)
    return dest


def build_all(work: Path, pubkey: str, key_file: Path, wrong_key: Path) -> dict[str, Path]:
    whl = plugin_wheel(work / "wheel")
    run([sys.executable, str(HERE / "build_runtime.py"), "--out", str(RUNTIME_DIR),
         "--extra-package", str(whl)])
    run([sys.executable, str(HERE / "build_solvers.py"), "--runtime", str(RUNTIME_DIR)])
    run(["npm", "run", "build"], cwd=REPO / "web")  # always: the bundle must match this checkout
    builds = work / "builds"
    app_n = tauri_build(N, "throwaway-test-key", pubkey, builds)
    app_n1 = tauri_build(N1, "throwaway-test-key,test-settings-v2", pubkey, builds)
    # package N+1's update artifact from the bundle directory it was just built into
    dist = work / "dist"
    run([sys.executable, str(HERE / "package_updates.py"), "--bundle-dir",
         str(TAURI_DIR / "target" / "release" / "bundle"), "--target", host_target(),
         "--version", N1, "--out", str(dist)])
    return {"n": app_n, "n1": app_n1, "dist": dist}


def host_target() -> str:
    arch = {"arm64": "aarch64", "x86_64": "x86_64"}[platform.machine()]
    return f"{arch}-apple-darwin"


# ---------------------------------------------------------------------------------------------
# app control
# ---------------------------------------------------------------------------------------------
def port_free(port: int = API_PORT) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) != 0


def wait_port_free(timeout: float = 60) -> None:
    end = time.time() + timeout
    while time.time() < end:
        if port_free():
            return
        time.sleep(0.5)
    raise SystemExit(f"127.0.0.1:{API_PORT} is held by another process; not stopping it. Abort.")


def tree_hash(app: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(app.rglob("*")):
        rel = p.relative_to(app).as_posix()
        if p.is_symlink():
            h.update(f"L {rel} {os.readlink(p)}\n".encode())
        elif p.is_file():
            h.update(f"F {rel} ".encode() + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def bundle_version(app: Path) -> str:
    with open(app / "Contents" / "Info.plist", "rb") as f:
        return plistlib.load(f)["CFBundleShortVersionString"]


def file_hash(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


class Log:
    def __init__(self, path: Path) -> None:
        self.path = path

    def events(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return out

    def find(self, event: str, version: str | None = None, since: int = 0) -> list[dict[str, Any]]:
        return [e for e in self.events()[since:]
                if e["event"] == event and (version is None or e["version"] == version)]

    def wait(self, event: str, version: str | None = None, timeout: float = 300,
             proc: subprocess.Popen | None = None, since: int = 0) -> dict[str, Any] | None:
        """Wait for ``event`` among the events after index ``since``."""
        end = time.time() + timeout
        while time.time() < end:
            hits = self.find(event, version, since)
            if hits:
                return hits[-1]
            if proc is not None and proc.poll() is not None:
                time.sleep(0.5)
                hits = self.find(event, version, since)
                return hits[-1] if hits else None
            time.sleep(0.2)
        return None


class Env:
    """One test installation: an app copy, a data directory and a log."""

    def __init__(self, root: Path, name: str, app_src: Path, ca: Path) -> None:
        self.dir = root / "env" / name
        self.app = self.dir / "Applications" / APP_NAME
        self.data = self.dir / "data"
        self.log = Log(self.dir / "events.jsonl")
        self.ca = ca
        self.dir.mkdir(parents=True, exist_ok=True)
        self.install(app_src)

    def install(self, app_src: Path) -> None:
        """Manual install path: replace the app bundle with a copy of ``app_src``."""
        if self.app.exists():
            shutil.rmtree(self.app)
        self.app.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(app_src, self.app, symlinks=True)

    @property
    def settings(self) -> Path:
        return self.data / "desktop-settings.json"

    def token(self) -> str:
        f = self.data / "state" / "server" / f"api-token-{API_PORT}"
        return f.read_text().strip()

    def start(self, mode: str, endpoint: str | None = None, **extra: str) -> subprocess.Popen:
        wait_port_free()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AEROFORGE_", "TAURI_"))}
        env.update({
            "AEROFORGE_DESKTOP_DATA_DIR": str(self.data),
            "AEROFORGE_TEST_LOG": str(self.log.path),
            "AEROFORGE_TEST_AUTOMATION": mode,
            "AEROFORGE_TEST_EXTRA_CA": str(self.ca),
            "AEROFORGE_TEST_DEFER_POLL_MS": "500",
            # an unreachable default so no scenario can reach GitHub by accident
            "AEROFORGE_TEST_ENDPOINT_STABLE": endpoint or "https://127.0.0.1:9/none/latest.json",
            "AEROFORGE_TEST_ENDPOINT_BETA": "https://127.0.0.1:9/none/beta.json",
        })
        env.update(extra)
        out = open(self.dir / f"stdout-{len(list(self.dir.glob('stdout-*')))}.txt", "w")
        return subprocess.Popen([str(self.app / EXE_REL)], env=env, stdout=out, stderr=out,
                                stdin=subprocess.DEVNULL)

    def run_mode(self, mode: str, endpoint: str | None = None, timeout: float = 240,
                 **extra: str) -> dict[str, Any]:
        """Start, wait for the process to exit, return the events of this run."""
        before = len(self.log.events())
        p = self.start(mode, endpoint, **extra)
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            p.terminate()  # our own child
            p.wait(20)
            raise SystemExit(f"app run '{mode}' did not finish within {timeout} s") from None
        wait_port_free(30)
        evs = self.log.events()[before:]
        return {"rc": p.returncode, "events": evs}


def ev(evs: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    hits = [e for e in evs if e["event"] == name]
    return hits[-1] if hits else None


def api(token: str, method: str, path: str, body: Any = None) -> Any:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{API_PORT}{path}", data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


# ---------------------------------------------------------------------------------------------
# scenarios
# ---------------------------------------------------------------------------------------------
def write_settings(env: Env, **changes: Any) -> None:
    s = json.loads(env.settings.read_text())
    s.update(changes)
    env.settings.write_text(json.dumps(s, indent=2) + "\n")


def scenario_update_chain(work: Path, b: dict[str, Path], srv: Served, ca: Path) -> None:
    """L6 deferral → L1 update → L7 migration → L0 sign-in → L9 rollback."""
    env = Env(work, "update", b["n"], ca)
    r = env.run_mode("report")
    st = ev(r["events"], "started")
    ok = st is not None and st["data"]["settings_state"]["state"] == "created" and \
        st["data"]["key"]["kind"] == "test" and ev(r["events"], "service_ready") is not None
    record("L7a", "first start of N creates v1 settings and home; service ready", ok,
           {"settings_state": st and st["data"]["settings_state"], "home": st and st["data"]["home_state"]})
    hash_before = tree_hash(env.app)

    # --- L6: deferral with a running job and unsaved client state
    go, hold = env.dir / "go", env.dir / "hold-release"
    mark = len(env.log.events())
    p = env.start("update", srv.url("good/latest.json"),
                  AEROFORGE_TEST_GO_FILE=str(go), AEROFORGE_TEST_HOLD_RELEASE=str(hold))
    if env.log.wait("waiting_go", N, 180, p, since=mark) is None:
        raise SystemExit("N did not reach the automation gate (see the env's events.jsonl)")
    tok = env.token()
    model = json.loads(subprocess.run(
        [str(env.app / "Contents/Resources/runtime/bin/python3"), "-I", "-c",
         "import json; from aeroforge.testing import example_aircraft_dict as f; print(json.dumps(f()))"],
        check=True, capture_output=True, text=True).stdout)
    api(tok, "POST", "/api/projects", {"name": "Lifecycle", "id": "lifecycle", "model": model})
    api(tok, "PUT", "/api/projects/lifecycle/graph",
        {"format": "aeroforge-graph", "format_version": 1,
         "nodes": [{"name": "hold", "type": "lifecycletest.hold"}]})
    run_info = api(tok, "POST", "/api/projects/lifecycle/runs", {})
    api(tok, "PUT", f"/api/activity/clients/{CLIENT_ID}", {"dirty": True, "detail": "lifecycle test edits"})
    act = api(tok, "GET", "/api/activity")
    go.touch()
    deferred = env.log.wait("request_install", N, 300, p)
    defer_ok = deferred is not None and deferred["data"]["result"] == {"Ok": "deferred"}
    unchanged = tree_hash(env.app) == hash_before and bundle_version(env.app) == N
    record("L6a", "install deferred while a job runs and a client is dirty; bundle unchanged",
           defer_ok and unchanged and act["busy"] and act["dirty"],
           {"activity": {k: act[k] for k in ("busy", "dirty")}, "active_jobs": [j["kind"] for j in act["active_jobs"]],
            "request_install": deferred and deferred["data"], "bundle_unchanged": unchanged})
    hold.touch()  # let the job finish
    for _ in range(300):
        if api(tok, "GET", f"/api/runs/{run_info['id']}")["state"] != "running":
            break
        time.sleep(0.2)
    job_state = api(tok, "GET", f"/api/runs/{run_info['id']}")["state"]
    time.sleep(3.0)  # ≥ 5 polls at 500 ms with the client still dirty
    still_waiting = not env.log.find("confirmation_requested", N) and tree_hash(env.app) == hash_before
    record("L6b", "job finished but unsaved client state still defers (no confirmation asked)",
           job_state == "completed" and still_waiting, {"job_state": job_state, "still_waiting": still_waiting})
    api(tok, "PUT", f"/api/activity/clients/{CLIENT_ID}", {"dirty": False})
    conf = env.log.wait("confirmation_requested", N, 60, p)
    # the N-era settings as N+1 will find them (N recorded its successful check in them)
    h_pre = file_hash(env.settings)
    record("L6c", "when idle the app asks for confirmation (and only then installs)", conf is not None,
           {"confirmation_requested": conf is not None})

    # --- L1: install, restart into N+1
    done = env.log.wait("exit", N1, 300)
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        pass
    wait_port_free(60)
    phases = [e["data"] for e in env.log.find("phase", N)]
    progress = [ph for ph in phases if ph.get("phase") == "downloading"]
    started_n1 = env.log.find("started", N1)
    ver_after = bundle_version(env.app)
    ok = done is not None and ver_after == N1 and bool(started_n1) and len(progress) >= 2 and \
        progress[-1].get("received") == progress[-1].get("total")
    record("L1", "N detects, downloads with progress, verifies, installs and restarts as N+1", ok,
           {"bundle_version_after": ver_after, "progress_events": len(progress),
            "last_progress": progress[-1] if progress else None,
            "n1_started": bool(started_n1), "n1_found_update": [e["data"] for e in env.log.find("check", N1)]})

    # --- L7: settings migration with backup; home readable
    s_now = json.loads(env.settings.read_text())
    backups = sorted((env.data / "backups" / "desktop-settings").glob("*"))
    b_hash = file_hash(backups[-1] / "desktop-settings.json") if backups else None
    mig = started_n1[0]["data"]["settings_state"] if started_n1 else None
    record("L7b", "N+1 migrates settings v1→v2 and keeps a backup identical to the N-era file",
           s_now.get("schema_version") == 2 and b_hash == h_pre and bool(mig) and mig["state"] == "migrated",
           {"schema_version": s_now.get("schema_version"), "backup": backups[-1].name if backups else None,
            "backup_equals_pre_update_file": b_hash == h_pre, "settings_state": mig})
    mark = len(env.log.events())
    p = env.start("idle", AEROFORGE_TEST_IDLE_S="12")
    if env.log.wait("started", N1, 180, p, since=mark) is None:
        raise SystemExit("N+1 did not start in idle mode")
    time.sleep(1.0)
    projects = [x["id"] for x in api(env.token(), "GET", "/api/projects")]
    signed_in = False
    for _ in range(50):  # the IDE window exchanges its launch code once the page has loaded
        logtxt = (env.data / "logs" / "service.log").read_text(errors="replace")
        if '"POST /api/auth/exchange HTTP/1.1" 200' in logtxt:
            signed_in = True
            break
        time.sleep(0.2)
    leaked = "launch=" in logtxt or tok in logtxt
    p.wait(120)
    wait_port_free(30)
    record("L7c", "home stays readable after the update (project listed by N+1)", "lifecycle" in projects,
           {"projects": projects})
    record("L0", "IDE window signs in with a one-time launch code handed over in-page "
                 "(exchange 200 in the service log; no code or token in the log)",
           signed_in and not leaked, {"exchange_200": signed_in, "code_or_token_in_log": leaked})

    # --- L9: rollback to N by reinstalling it
    env.install(b["n"])
    h_v2 = file_hash(env.settings)
    r = env.run_mode("report")
    st = ev(r["events"], "started")
    record("L9a", "reinstalled N refuses the newer (v2) settings and leaves them unchanged",
           st is not None and st["data"]["settings_state"]["state"] == "newer_than_supported"
           and file_hash(env.settings) == h_v2,
           {"settings_state": st and st["data"]["settings_state"], "file_unchanged": file_hash(env.settings) == h_v2})
    r = env.run_mode("restore-settings-latest")
    rs = ev(r["events"], "restore")
    r = env.run_mode("report")
    st = ev(r["events"], "started")
    record("L9b", "restoring the pre-migration backup brings the v1 settings back; N runs",
           rs is not None and "Ok" in rs["data"]["result"] and file_hash(env.settings) == h_pre
           and st["data"]["settings_state"]["state"] == "current" and ev(r["events"], "service_ready") is not None,
           {"restore": rs and rs["data"], "equals_pre_update_file": file_hash(env.settings) == h_pre,
            "settings_state": st and st["data"]["settings_state"]})
    # home downgrade guard: a home written by a newer AeroForge is never served by N
    marker = env.data / "home" / "datastore.json"
    original = marker.read_text()
    newer = json.loads(original)
    newer["data_version"] = 99
    marker.write_text(json.dumps(newer))
    h_home = file_hash(marker)
    r = env.run_mode("report")
    st = ev(r["events"], "started")
    home_state = st and st["data"]["home_state"]
    record("L9c", "N refuses to serve a home from a newer AeroForge (downgrade guard); data untouched",
           home_state is not None and home_state.get("state") == "newer_than_supported"
           and ev(r["events"], "service_ready") is None and file_hash(marker) == h_home,
           {"home_state": home_state, "service_started": ev(r["events"], "service_ready") is not None})
    marker.write_text(original)


def scenario_failed_migration(work: Path, b: dict[str, Path], ca: Path) -> None:
    env = Env(work, "failmig", b["n"], ca)
    env.run_mode("report")
    h = file_hash(env.settings)
    env.install(b["n1"])  # manual install of N+1
    r = env.run_mode("report", AEROFORGE_TEST_FAIL_MIGRATION="1")
    st = ev(r["events"], "started")
    state = st and st["data"]["settings_state"]
    record("L8", "failed migration restores the v1 file byte-identical; the app still starts",
           state is not None and state["state"] == "migration_failed" and file_hash(env.settings) == h
           and ev(r["events"], "service_ready") is not None,
           {"settings_state": state, "file_identical": file_hash(env.settings) == h})


def scenario_refusals(work: Path, b: dict[str, Path], srv: Served, untrusted: Served, ca: Path) -> None:
    cases = [
        ("L2", "tampered artifact (one byte flipped, original signature) is refused", "tampered/latest.json"),
        ("L3", "artifact signed with a different (wrong) key is refused", "wrongkey/latest.json"),
        ("L4", "manifest version 0.0.3 with an artifact signed for 0.0.2 is refused", "mismatch/latest.json"),
        ("L5c", "an http:// download URL in the manifest is refused", "httpurl/latest.json"),
    ]
    env = Env(work, "refusals", b["n"], ca)
    h0 = tree_hash(env.app)
    for sid, name, rel in cases:
        r = env.run_mode("check", srv.url(rel))
        chk, dl = ev(r["events"], "check"), ev(r["events"], "download")
        unchanged = tree_hash(env.app) == h0
        refused = chk is not None and chk["data"].get("found") and dl is not None and dl["data"]["ok"] is False
        record(sid, name, bool(refused) and unchanged,
               {"found": chk and chk["data"].get("found"), "download": dl and dl["data"], "bundle_unchanged": unchanged})
    # L5a http endpoint; L5b untrusted CA
    r = env.run_mode("check", f"http://127.0.0.1:{srv.port}/good/latest.json")
    chk = ev(r["events"], "check")
    record("L5a", "a plain http:// update endpoint is rejected before any request",
           chk is not None and "error" in chk["data"], {"check": chk and chk["data"]})
    n_before = len(untrusted.requests)
    r = env.run_mode("check", untrusted.url("good/latest.json"))
    chk = ev(r["events"], "check")
    record("L5b", "https server whose certificate chains to an untrusted CA fails the TLS check",
           chk is not None and "error" in chk["data"] and len(untrusted.requests) == n_before,
           {"check": chk and chk["data"], "requests_reaching_server": len(untrusted.requests) - n_before})


def scenario_offline(work: Path, b: dict[str, Path], srv: Served, ca: Path) -> None:
    env = Env(work, "offline", b["n"], ca)
    env.run_mode("report")
    fast = {"AEROFORGE_TEST_AUTO_CHECK_DELAY_MS": "300", "AEROFORGE_TEST_IDLE_S": "5"}
    write_settings(env, auto_check="off")
    n0 = len(srv.requests)
    r = env.run_mode("idle", srv.url("good/latest.json"), **fast)
    record("L10a", "auto-check off: no update request at all during start-up and idle",
           len(srv.requests) == n0 and ev(r["events"], "idle_done") is not None,
           {"requests": len(srv.requests) - n0})
    write_settings(env, auto_check="on", last_check_unix=None)
    n0 = len(srv.requests)
    r = env.run_mode("idle", srv.url("good/latest.json"), **fast)
    reqs = srv.requests[n0:]
    record("L10b", "auto-check on (positive control): exactly one manifest request; its exact headers",
           len(reqs) == 1 and reqs[0]["path"] == "/good/latest.json",
           {"requests": [{"path": q["path"], "headers": q["headers"]} for q in reqs]})
    write_settings(env, auto_check="on", last_check_unix=None)
    r = env.run_mode("idle", "https://127.0.0.1:9/down/latest.json", **fast)
    done = ev(r["events"], "idle_done")
    record("L10c", "update server unreachable: check fails silently, start-up completes",
           done is not None and ev(r["events"], "service_ready") is not None
           and done["data"]["phase"].get("phase") == "error",
           {"phase": done and done["data"]["phase"], "service_ready": ev(r["events"], "service_ready") is not None})


# ---------------------------------------------------------------------------------------------
def make_manifests(work: Path, dist: Path, key: Path, wrong_key: Path, port: int) -> Path:
    serve = work / "serve"
    good = serve / "good"
    good.mkdir(parents=True)
    for f in dist.iterdir():
        if f.is_file():
            shutil.copy2(f, good / f.name)
    base = f"https://127.0.0.1:{port}/good/"
    run([sys.executable, str(HERE / "make_release.py"), "--dir", str(good), "--version", N1,
         "--notes-text", "Lifecycle test release (throwaway key; never distributed).",
         "--base-url", base, "--key-file", str(key)])
    manifest = json.loads((good / "latest.json").read_text())
    plat_key = next(iter(manifest["platforms"]))
    art_name = manifest["platforms"][plat_key]["url"].rsplit("/", 1)[1]
    art = good / art_name

    def variant(name: str, mutate) -> None:
        d = serve / name
        d.mkdir()
        m = json.loads(json.dumps(manifest))
        mutate(d, m)
        (d / "latest.json").write_text(json.dumps(m, indent=2))

    def tampered(d: Path, m: dict) -> None:
        data = bytearray(art.read_bytes())
        data[len(data) // 2] ^= 0x01
        (d / art_name).write_bytes(bytes(data))
        m["platforms"][plat_key]["url"] = f"https://127.0.0.1:{port}/{d.name}/{art_name}"

    def wrongkey(d: Path, m: dict) -> None:
        shutil.copy2(art, d / art_name)
        m["platforms"][plat_key]["signature"] = make_release.sign(d / art_name, N1, wrong_key)
        m["platforms"][plat_key]["url"] = f"https://127.0.0.1:{port}/{d.name}/{art_name}"

    def mismatch(d: Path, m: dict) -> None:
        m["version"] = "0.0.3"

    def httpurl(d: Path, m: dict) -> None:
        m["platforms"][plat_key]["url"] = f"http://127.0.0.1:{port}/good/{art_name}"

    variant("tampered", tampered)
    variant("wrongkey", wrongkey)
    variant("mismatch", mismatch)
    variant("httpurl", httpurl)
    return serve


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--skip-build", type=Path, metavar="WORK",
                    help="reuse builds from an earlier --keep run's work directory")
    ap.add_argument("--keep", action="store_true", help="keep the temp directory (holds THROWAWAY keys)")
    ap.add_argument("--report", type=Path, help="write the results as JSON here")
    ap.add_argument("--only", default="", help="comma list: update,failmig,refusals,offline")
    args = ap.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("the lifecycle test drives the macOS .app bundle; run it on macOS")
    wait_port_free(5)

    if args.skip_build:
        work = args.skip_build.resolve()
        for d in ("env", "serve", "tls"):
            shutil.rmtree(work / d, ignore_errors=True)
    else:
        work = Path(tempfile.mkdtemp(prefix="aeroforge-lifecycle-"))
    say(f"work directory (THROWAWAY keys inside; deleted at the end unless --keep): {work}")
    servers: list[Served] = []
    try:
        keys = work / "keys"
        if args.skip_build:
            key, wrong = keys / "test.key", keys / "wrong.key"
            pub = (keys / "test.pub.marked").read_text().strip()
        else:
            key, pub = testkeys.generate(keys, "test")
            (keys / "test.pub.marked").write_text(pub)
            wrong, _ = testkeys.generate(keys, "wrong")
        t0 = time.time()
        b = ({"n": work / "builds" / N / APP_NAME, "n1": work / "builds" / N1 / APP_NAME, "dist": work / "dist"}
             if args.skip_build else build_all(work, pub, key, wrong))
        build_s = time.time() - t0
        ca, crt, k = make_ca_and_server(work / "tls" / "trusted", "A")
        _, crt2, k2 = make_ca_and_server(work / "tls" / "untrusted", "B")
        # the served tree is built after the port is known (URLs inside the manifests)
        placeholder = work / "serve"
        placeholder.mkdir(exist_ok=True)
        srv = Served(placeholder, crt, k)
        servers.append(srv)
        shutil.rmtree(placeholder)
        srv.root = make_manifests(work, b["dist"], key, wrong, srv.port)
        untrusted = Served(srv.root, crt2, k2)
        servers.append(untrusted)
        sizes = {"app_bytes": sum(f.stat().st_size for f in b["n1"].rglob("*") if f.is_file() and not f.is_symlink()),
                 "update_artifact_bytes": sum(f.stat().st_size for f in b["dist"].glob("*.tar.gz"))}
        only = set(filter(None, args.only.split(",")))
        if not only or "refusals" in only:
            scenario_refusals(work, b, srv, untrusted, ca)
        if not only or "offline" in only:
            scenario_offline(work, b, srv, ca)
        if not only or "failmig" in only:
            scenario_failed_migration(work, b, ca)
        if not only or "update" in only:
            scenario_update_chain(work, b, srv, ca)
    finally:
        for s in servers:
            s.close()
        if args.keep:
            say(f"kept {work} (contains THROWAWAY test keys: delete it when done)")
        else:
            shutil.rmtree(work, ignore_errors=True)
            say(f"deleted {work} (throwaway keys, certificates, app copies, data)")
    failed = [r for r in results if not r["pass"]]
    report = {"host": f"{platform.system()} {platform.machine()} {platform.mac_ver()[0]}",
              "versions": {"n": N, "n1": N1}, "build_seconds": round(build_s), "sizes": sizes,
              "results": results, "passed": len(results) - len(failed), "failed": len(failed)}
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, default=str) + "\n")
    say(f"{report['passed']} passed, {report['failed']} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
