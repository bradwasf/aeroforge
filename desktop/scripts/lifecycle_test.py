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
signed with ``package_updates.py``, ``make_release.py --unsigned`` and
``scripts/release/sign_release.py`` exactly as a release is (unsigned draft, then offline maintainer signing),
and served by a local HTTPS server (Python ``ssl``) on 127.0.0.1.

The app is driven by its test-only automation hook (``AEROFORGE_TEST_AUTOMATION``; see
``src-tauri/src/automation.rs``), which writes JSON events to a log this script reads. The
service API is called with the per-start token from the test data directory, as a script
client of docs/api.md would.

Scenarios (pass criteria in the design doc): L0 IDE sign-in by launch code; L1 update N→N+1;
L2 tampered artifact; L3 wrong key; L4 signed-version mismatch; L5 HTTPS requirement (http
endpoint, untrusted CA, http download URL); L6 deferral (running job, unsaved client state);
L7 migration with backup and readable home; L8 failed migration; L9 rollback (reinstall N,
downgrade guards, restore); L10 offline / auto-check off (exact requests recorded); L11
uninstall keeps data (Windows); L12 install under a mode-0775 Applications folder and bundle
file modes (macOS; merge-order dependency on #28, see scenario_install_location); L13 the
service never outlives the app (SIGTERM, SIGKILL, crash); L14 the built bundles' measured OS
floor is within the stated minimums.

Platforms: macOS (the .app bundle; run here) and Windows (NSIS per-user installer; the same
scenarios plus install/uninstall, run on a Windows build machine or inside a Windows VM; see
docs/release/testing.md). Needs 127.0.0.1:47610 free; it never stops a process it did not start.

Stages (``--stages``, default all three):

* ``build``   — throwaway keys, test runtime, N and N+1 builds, N+1's update artifact (needs the
  toolchains: Rust, Node, uv; Windows also NSIS via the Tauri CLI);
* ``prepare`` — throwaway CAs/certs for 127.0.0.1 and the signed manifests for a fixed local
  port (``--port``), into ``<work>/prepared`` — self-contained, **no signing keys**;
* ``run``     — serve ``prepared`` on 127.0.0.1 and run the scenarios. Needs only Python 3.11+
  (standard library) and the prepared directory, so it can run in a VM that has no toolchain::

    python3 desktop/scripts/lifecycle_test.py [--keep] [--report out.json]
    python3 desktop/scripts/lifecycle_test.py --stages build,prepare --keep --work W   # build host
    python  lifecycle_test.py --stages run --work W                                    # VM / guest
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import http.server
import json
import os
import platform
import plistlib
import re
import shutil
import signal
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
try:  # build/prepare only (they need the Tauri CLI); the run stage needs neither
    import make_release
    import testkeys
except ImportError:  # pragma: no cover - a guest with only this file
    make_release = testkeys = None

API_PORT = 47610
N, N1 = "0.0.1", "0.0.2"
RUNTIME_DIR = DESKTOP / "runtime-lifecycle"
PLUGIN_SRC = DESKTOP / "tests" / "lifecycle_plugin" / "aeroforge_lifecycle_plugin.py"
APP_NAME = "AeroForge.app"
EXE_REL = Path("Contents/MacOS/aeroforge-desktop")
IS_WIN = sys.platform == "win32"
DEFAULT_PORT = 47690
CLIENT_ID = "lifecycle-test-client"

results: list[dict[str, Any]] = []


def say(msg: str) -> None:
    print(f"[lifecycle] {msg}", flush=True)


def record(sid: str, name: str, ok: bool, evidence: Any) -> None:
    results.append({"id": sid, "name": name, "pass": bool(ok), "evidence": evidence})
    say(f"{'PASS' if ok else 'FAIL'} {sid} {name}: {json.dumps(evidence, default=str)[:400]}")


def source_state() -> dict[str, Any]:
    """The commit the test versions are built from and whether the tree was clean: the release's
    lifecycle gate (scripts/release/release_tools.py lifecycle-report) accepts a report only for
    the release commit, built from a clean tree."""
    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=REPO, capture_output=True, text=True,
                              check=False).stdout.strip()
    return {"commit": git("rev-parse", "HEAD") or None,
            "tree_clean": git("status", "--porcelain", "--untracked-files=normal") == ""}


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

    def __init__(self, root: Path, cert: Path, key: Path, port: int = 0) -> None:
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

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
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
    """Build one test version; return the macOS .app or the Windows NSIS setup.exe (a copy)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AEROFORGE_", "TAURI_SIGNING"))}
    env["AEROFORGE_TEST_UPDATER_PUBKEY"] = pubkey
    resources = {"bundle": {"resources": {"../runtime-lifecycle/": "runtime/", "../../web/dist/": "web/"}}}
    bundle = TAURI_DIR / "target" / "release" / "bundle"
    if IS_WIN:  # package_updates expects exactly one setup.exe: drop the previous version's output
        shutil.rmtree(bundle / "nsis", ignore_errors=True)
    run([*testkeys.tauri_cli(), "build", "--features", features, "--bundles", "nsis" if IS_WIN else "app",
         "--config", json.dumps(resources), "--config", json.dumps({"version": version})],
        cwd=DESKTOP, env=env)
    dest_dir = out / version
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.mkdir(parents=True)
    if IS_WIN:
        setup = next(f for f in (bundle / "nsis").glob(f"*_{version}_*-setup.exe"))
        dest = dest_dir / setup.name
        shutil.copy2(setup, dest)
        return dest
    dest = dest_dir / APP_NAME
    shutil.copytree(bundle / "macos" / APP_NAME, dest, symlinks=True)
    return dest


def harden_modes(*roots: Path) -> None:
    """``chmod -R go-w``: bundled files no more writable than the shell itself."""
    if IS_WIN:
        return
    for root in roots:
        for p in [root, *root.rglob("*")]:
            if not p.is_symlink():
                p.chmod(p.stat().st_mode & ~0o022)


def group_or_world_writable(*roots: Path) -> list[str]:
    return [str(p) for root in roots for p in [root, *root.rglob("*")]
            if not p.is_symlink() and p.stat().st_mode & 0o022][:10]


def build_all(work: Path, pubkey: str, key_file: Path, wrong_key: Path) -> dict[str, Path]:
    whl = plugin_wheel(work / "wheel")
    # test build: never released, so it may carry packages a release bundle may not (#60)
    run([sys.executable, str(HERE / "build_runtime.py"), "--out", str(RUNTIME_DIR),
         "--extra-package", str(whl), "--allow-licence-blockers"])
    run([sys.executable, str(HERE / "build_solvers.py"), "--runtime", str(RUNTIME_DIR)])
    run(["npm", "run", "build"], cwd=REPO / "web")  # always: the bundle must match this checkout
    harden_modes(RUNTIME_DIR, REPO / "web" / "dist")  # as scripts/release/build_target.sh does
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
    arch = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}[
        platform.machine().lower()]
    return f"{arch}-pc-windows-msvc" if IS_WIN else f"{arch}-apple-darwin"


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


class MacDriver:
    """macOS: the "installation" is an .app bundle in a per-test Applications folder."""

    kind = "macos"

    def __init__(self, env_dir: Path) -> None:
        self.app = env_dir / "Applications" / APP_NAME

    def install(self, src: Path) -> None:
        """Manual install (drag to Applications): replace the bundle with a copy of ``src``."""
        if self.app.exists():
            shutil.rmtree(self.app)
        self.app.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, self.app, symlinks=True)

    def reinstall_older(self, src: Path) -> None:
        self.install(src)

    def uninstall(self) -> None:
        shutil.rmtree(self.app)  # macOS uninstall = move the app to the Trash

    def installed(self) -> bool:
        return (self.app / EXE_REL).is_file()

    def exe(self) -> Path:
        return self.app / EXE_REL

    def version(self) -> str:
        return bundle_version(self.app)

    def content_hash(self) -> str:
        return tree_hash(self.app)

    def runtime_python(self) -> Path:
        return self.app / "Contents" / "Resources" / "runtime" / "bin" / "python3"


class WinDriver:
    """Windows: the NSIS per-user installer (installMode currentUser, no admin), run silently.

    NOT YET EXERCISED (no Windows desktop build has been run; the hosted Windows runners run the
    Python tests only): written against Tauri's NSIS template behaviour
    (per-user install under %LOCALAPPDATA%, HKCU uninstall key named after the product, silent
    mode ``/S``, uninstaller ``uninstall.exe``). Its first execution will be the release build's
    lifecycle run on the maintainer's Windows VM (docs/release.md, "Windows build").
    """

    kind = "windows"
    KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\AeroForge"

    def __init__(self, env_dir: Path) -> None:
        self.env_dir = env_dir

    def _reg(self, name: str) -> str | None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.KEY) as k:
                return str(winreg.QueryValueEx(k, name)[0])
        except OSError:
            return None

    def install_dir(self) -> Path:
        loc = self._reg("InstallLocation")
        if loc:
            return Path(loc.strip('"'))
        return Path(os.environ["LOCALAPPDATA"]) / "AeroForge"

    def install(self, src: Path) -> None:
        run([str(src), "/S"])
        for _ in range(600):
            if self.exe().is_file() and self._reg("DisplayVersion"):
                return
            time.sleep(0.5)
        raise SystemExit(f"silent install of {src.name} did not finish")

    def reinstall_older(self, src: Path) -> None:
        """Manual rollback path on Windows: uninstall (user data stays), install the older one."""
        self.uninstall()
        self.install(src)

    def uninstall(self) -> None:
        d = self.install_dir()
        run([str(d / "uninstall.exe"), "/S"])
        for _ in range(600):  # the NSIS uninstaller re-launches itself from %TEMP% and returns
            if not self.exe().is_file() and self._reg("DisplayVersion") is None:
                return
            time.sleep(0.5)
        raise SystemExit("silent uninstall did not finish")

    def installed(self) -> bool:
        return self.exe().is_file()

    def exe(self) -> Path:
        # Tauri's NSIS template records the main binary as DisplayIcon; its file name follows
        # productName/mainBinaryName, so read it rather than assume it.
        icon = self._reg("DisplayIcon")
        if icon:
            return Path(icon.strip('"').split(",")[0])
        exes = [f for f in self.install_dir().glob("*.exe") if f.name.lower() != "uninstall.exe"]
        return exes[0] if len(exes) == 1 else self.install_dir() / "AeroForge.exe"

    def version(self) -> str:
        return self._reg("DisplayVersion") or "?"

    def content_hash(self) -> str:
        return tree_hash(self.install_dir())

    def runtime_python(self) -> Path:
        return self.install_dir() / "runtime" / "python.exe"


def launch_args(platform: str = sys.platform) -> list[str]:
    """Arguments for every app launch. macOS: never restore windows. After a crash (L13c, or
    any earlier one of this bundle ID) AppKit otherwise shows a modal "reopen windows?" alert
    at the next launch, before the app runs at all, and every later scenario (and every live
    test that starts the app through :class:`Env`) would hang on it. ``-Key value`` arguments
    are AppKit's argument domain: they apply to this launch only and write nothing to the
    user's defaults."""
    return ["-ApplePersistenceIgnoreState", "YES"] if platform == "darwin" else []


#: Set for every app this harness starts: the service under test never looks up or runs the
#: machine's own agent CLIs (``claude --version``, ``codex login status``, …; issue #179).
#: The shell passes ``AEROFORGE_*`` on to the service; see docs/design/ai-agents.md.
NO_AGENT_CLIS = {"AEROFORGE_AGENT_DISCOVERY": "off"}


def app_env(**extra: str) -> dict[str, str]:
    """The environment of an app this harness starts: this process's, without its
    ``AEROFORGE_*`` and ``TAURI_*`` settings, with agent-CLI discovery off, plus ``extra``."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AEROFORGE_", "TAURI_"))}
    env.update(NO_AGENT_CLIS)
    env.update(extra)
    return env


class Env:
    """One test installation: the app (via the platform driver), a data directory and a log."""

    def __init__(self, root: Path, name: str, app_src: Path, ca: Path) -> None:
        self.dir = root / "env" / name
        self.drv = WinDriver(self.dir) if IS_WIN else MacDriver(self.dir)
        self.data = self.dir / "data"
        self.log = Log(self.dir / "events.jsonl")
        self.ca = ca
        self.dir.mkdir(parents=True, exist_ok=True)
        if IS_WIN and self.drv.installed():
            if self.drv.version() not in (N, N1):  # never remove a real installation
                raise SystemExit(f"AeroForge {self.drv.version()} is installed for this user; the "
                                 "lifecycle test only replaces its own 0.0.1/0.0.2 test builds. Abort.")
            self.drv.uninstall()  # each scenario starts from a clean installation
        self.install(app_src)

    def install(self, app_src: Path) -> None:
        self.drv.install(app_src)

    @property
    def settings(self) -> Path:
        return self.data / "desktop-settings.json"

    def token(self) -> str:
        f = self.data / "state" / "server" / f"api-token-{API_PORT}"
        return f.read_text().strip()

    def start(self, mode: str, endpoint: str | None = None, **extra: str) -> subprocess.Popen:
        wait_port_free()
        env = app_env()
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
        return subprocess.Popen([str(self.drv.exe()), *launch_args()], env=env, stdout=out, stderr=out,
                                stdin=subprocess.DEVNULL)

    def reap_strays(self) -> None:
        """After killing a hung app, stop what it started (its service) and could not stop
        itself: processes running from this scenario's own install folder (POSIX; on Windows
        the uninstall step ends them)."""
        if IS_WIN:
            return
        root = str(self.dir.resolve()) + os.sep
        ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True)
        for line in ps.stdout.splitlines():
            pid, _, cmd = line.strip().partition(" ")
            if pid.isdigit() and int(pid) != os.getpid() and cmd.startswith(root):
                with contextlib.suppress(OSError):
                    os.kill(int(pid), signal.SIGTERM)
        wait_port_free(30)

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
            self.reap_strays()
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
    hash_before = env.drv.content_hash()

    # --- L6: deferral with a running job and unsaved client state
    go, hold = env.dir / "go", env.dir / "hold-release"
    mark = len(env.log.events())
    p = env.start("update", srv.url("good/latest.json"),
                  AEROFORGE_TEST_GO_FILE=str(go), AEROFORGE_TEST_HOLD_RELEASE=str(hold))
    if env.log.wait("waiting_go", N, 180, p, since=mark) is None:
        raise SystemExit("N did not reach the automation gate (see the env's events.jsonl)")
    tok = env.token()
    model = json.loads(subprocess.run(
        [str(env.drv.runtime_python()), "-I", "-B", "-c",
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
    unchanged = env.drv.content_hash() == hash_before and env.drv.version() == N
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
    still_waiting = not env.log.find("confirmation_requested", N) and env.drv.content_hash() == hash_before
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
    ver_after = env.drv.version()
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

    # --- L9: rollback to N by reinstalling it (Windows: uninstall, then install N)
    env.drv.reinstall_older(b["n"])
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

    # --- L11: uninstall removes the app and keeps the user's data
    data_files = sorted(str(f.relative_to(env.data)) for f in env.data.rglob("*") if f.is_file()
                        and "logs" not in f.parts)
    env.drv.uninstall()
    kept = all((env.data / f).is_file() for f in data_files)
    record("L11", "uninstall removes the application and keeps every user data file",
           not env.drv.installed() and kept and (env.data / "home" / "projects" / "lifecycle").is_dir(),
           {"app_removed": not env.drv.installed(), "data_files_kept": len(data_files) if kept else "missing",
            "platform": env.drv.kind})


def scenario_install_location(work: Path, b: dict[str, Path], ca: Path) -> None:
    """L12, macOS: the app in an ``Applications`` folder of
    mode 0775, as ``/Applications`` is (``drwxrwxr-x root:admin``). The service must start
    with the bundled UI (``--ui-dir`` inside the bundle) and the IDE must sign in; no bundled
    UI or runtime file may be group/other-writable.

    MERGE ORDER: on feat/desktop alone this passes (the explicit ``--ui-dir`` has no ancestor
    check here). #28 (feat/web) adds ``pin_ui_dir``, which refuses a 0775 ancestor:
    merged before its fix for that, L12a FAILS. Merge #28 only once it carries that fix, then run
    this again; L12a passing on the merged tree is the acceptance check for the contract
    "the UI tree must be no more writable than the server's own code in the same bundle".
    """
    if IS_WIN:
        return  # per-user install under %LOCALAPPDATA%; the ancestor modes do not apply
    env = Env(work, "applications-0775", b["n"], ca)
    apps = env.drv.app.parent
    apps.chmod(0o775)
    mark = len(env.log.events())
    p = env.start("idle", AEROFORGE_TEST_IDLE_S="10")
    ready = env.log.wait("service_ready", N, 180, p, since=mark)
    served = None
    signed_in = False
    if ready is not None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{API_PORT}/", timeout=10) as r:
                served = r.status == 200 and b"<html" in r.read(4096).lower()
        except OSError as e:
            served = f"error: {e}"
        for _ in range(50):
            logtxt = (env.data / "logs" / "service.log").read_text(errors="replace")
            if '"POST /api/auth/exchange HTTP/1.1" 200' in logtxt:
                signed_in = True
                break
            time.sleep(0.2)
    p.wait(120)
    wait_port_free(30)
    errors = [e for e in env.log.events()[mark:] if e["event"] == "service_error"]
    record("L12a", "installed in a mode-0775 Applications folder (as /Applications): service "
                   "starts with the bundled UI and the IDE signs in [MERGE ORDER: requires #28's "
                   "ancestor-mode fix once #28 is merged]",
           ready is not None and served is True and signed_in,
           {"apps_mode": oct(apps.stat().st_mode & 0o777), "service_ready": ready is not None,
            "ui_served": served, "exchange_200": signed_in,
            "service_error": errors[-1]["data"] if errors else None, "depends_on": "#28 ancestor-mode fix"})
    res = env.drv.app / "Contents" / "Resources"
    writable = group_or_world_writable(res / "runtime", res / "web")
    record("L12b", "no bundled UI or runtime file is group- or world-writable",
           writable == [], {"writable": writable})


#: The shell's ``service::STOP_GRACE`` (the server's shutdown bound + 5 s) and the margin L13
#: allows on top of it.
STOP_GRACE_S = 15
ORPHAN_MARGIN_S = 5
SERVER_STATE_FILES = ("api-token-", "launch-url-", "ui-origin-", "open-ui-")


def service_pids(env: Env) -> list[int]:
    """POSIX: the service processes running from this scenario's installation."""
    root = str(env.dir.resolve()) + os.sep
    ps = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True)
    out = []
    for line in ps.stdout.splitlines():
        pid, _, cmd = line.strip().partition(" ")
        if pid.isdigit() and cmd.startswith(root) and "aeroforge.server.cli" in cmd:
            out.append(int(pid))
    return out


def pid_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return not st.strip() or st.strip().startswith("Z")


def server_state_files(env: Env) -> list[str]:
    d = env.data / "state" / "server"
    return sorted(f.name for f in d.iterdir() if f.name.startswith(SERVER_STATE_FILES)) if d.is_dir() else []


def scenario_orphans(work: Path, b: dict[str, Path], ca: Path, ids: set[str] | None = None,
                     repeat: int = 1) -> None:
    """L13: the service never outlives the app. The app is ended three ways while its
    service runs: (a) SIGTERM (the shell catches it, drains and stops the service), (b)
    SIGKILL and (c) a crash (``abort``; test-build mode ``crash``), where the shell can do
    nothing and the service must notice on its own (``--exit-with-parent-pipe``: end-of-file
    on the pipe the shell held, or its parent watchdog). Pass: the service process is gone and
    the port free within STOP_GRACE + margin, and none of its token, launch-link, origin or
    redirect files is left behind. The shell states its PID to the service (``--parent-pid``).
    ``ids`` limits the cases (e.g. ``{"L13a"}``); ``repeat`` runs each that often
    (``--repeat``; results ``L13a#1`` …)."""
    env = Env(work, "orphans", b["n"], ca)
    limit = STOP_GRACE_S + ORPHAN_MARGIN_S
    cases = [("L13a", "SIGTERM to the app: it stops its service and exits", "term"),
             ("L13b", "SIGKILL to the app: the service notices and shuts down on its own", "kill"),
             ("L13c", "app crash (abort): the service notices and shuts down on its own", "crash")]
    cases = [c for c in cases if ids is None or c[0] in ids]  # L13d: scenario_kill_during_job
    runs = [(f"{sid}#{k + 1}" if repeat > 1 else sid, name, how)
            for sid, name, how in cases for k in range(repeat)]
    for sid, name, how in runs:
        if IS_WIN and how == "term":
            record(sid, name + " [not applicable on Windows: a GUI process gets no SIGTERM; "
                   "console events are handled, ending the process is L13b]", True, {"skipped": "windows"})
            continue
        go = env.dir / f"go-{how}"
        go.unlink(missing_ok=True)
        mark = len(env.log.events())
        mode = "crash" if how == "crash" else "idle"
        p = env.start(mode, AEROFORGE_TEST_IDLE_S="600", AEROFORGE_TEST_GO_FILE=str(go))
        ready = env.log.wait("service_ready", N, 180, p, since=mark)
        files_before: list[str] = []
        for _ in range(100):
            files_before = server_state_files(env)
            if any(f.startswith("launch-url-") for f in files_before):
                break
            time.sleep(0.1)
        pids = [] if IS_WIN else service_pids(env)
        cmdlines = [subprocess.run(["ps", "-o", "command=", "-p", str(x)], capture_output=True,
                                   text=True).stdout for x in pids]
        t0 = time.time()
        if how == "term":
            p.send_signal(signal.SIGTERM)
        elif how == "kill":
            p.kill()
        else:
            go.write_text("go")  # the app aborts once it sees this file
        try:
            p.wait(limit + 30)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(10)
        gone_after = None
        while time.time() - t0 < limit + 30:
            if all(pid_gone(x) for x in pids) and port_free():
                gone_after = round(time.time() - t0, 2)
                break
            time.sleep(0.1)
        left = server_state_files(env)
        evs = env.log.events()[mark:]
        evidence: dict[str, Any] = {
            "service_ready": ready is not None, "service_pids": pids,
            "files_while_running": files_before, "app_returncode": p.returncode,
            "service_gone_after_s": gone_after, "limit_s": limit, "files_left": left,
            "parent_pid_stated": all(f"--parent-pid {p.pid}" in c for c in cmdlines)}
        ok = (ready is not None and bool(pids or IS_WIN) and gone_after is not None
              and (IS_WIN or evidence["parent_pid_stated"])
              and gone_after <= limit and left == []
              and any(f.startswith("launch-url-") for f in files_before))
        if how == "term":
            stopped = ev(evs, "signal_stopped")
            evidence["signal_stopped"] = stopped["data"] if stopped else None
            ok = ok and stopped is not None and p.returncode == 0
        else:
            ok = ok and p.returncode != 0 and ev(evs, "signal_shutdown") is None
            if how == "crash":
                evidence["crashing_logged"] = ev(evs, "crashing") is not None
                ok = ok and evidence["crashing_logged"]
        if gone_after is None:
            env.reap_strays()
        record(sid, name, ok, evidence)
    if ids is None or "L13d" in ids:
        for k in range(repeat):
            scenario_kill_during_job(env, f"L13d#{k + 1}" if repeat > 1 else "L13d", k, limit)


def scenario_kill_during_job(env: Env, sid: str, k: int, limit: float) -> None:
    """L13d: the app is SIGKILLed while an analysis job runs (the test plugin's hold
    node). The service cancels the job, cleans up and exits within the bound; the app started
    again at once runs exactly one service (the home lock: a second service on the same home
    never runs while the first is alive)."""
    name = ("SIGKILL to the app while a job runs: the service cancels it and exits; a restart "
            "runs exactly one service")
    if IS_WIN:
        record(sid, name + " [POSIX process listing; Windows: not run here]", True,
               {"skipped": "windows"})
        return
    hold = env.dir / f"hold-release-13d-{k}"
    hold.unlink(missing_ok=True)
    mark = len(env.log.events())
    p = env.start("idle", AEROFORGE_TEST_IDLE_S="600", AEROFORGE_TEST_HOLD_RELEASE=str(hold))
    evidence: dict[str, Any] = {}
    ok = False
    try:
        ready = env.log.wait("service_ready", N, 180, p, since=mark)
        tok = env.token()
        model = json.loads(subprocess.run(
            [str(env.drv.runtime_python()), "-I", "-B", "-c",
             "import json; from aeroforge.testing import example_aircraft_dict as f; "
             "print(json.dumps(f()))"], check=True, capture_output=True, text=True).stdout)
        pid_ = f"l13d-{k}"
        api(tok, "POST", "/api/projects", {"name": pid_, "id": pid_, "model": model})
        api(tok, "PUT", f"/api/projects/{pid_}/graph",
            {"format": "aeroforge-graph", "format_version": 1,
             "nodes": [{"name": "hold", "type": "lifecycletest.hold"}]})
        api(tok, "POST", f"/api/projects/{pid_}/runs", {})
        busy = False
        for _ in range(100):
            busy = bool(api(tok, "GET", "/api/activity")["busy"])
            if busy:
                break
            time.sleep(0.1)
        pids = service_pids(env)
        t0 = time.time()
        p.kill()
        p.wait(30)
        gone_after = None
        while time.time() - t0 < limit + 30:
            if all(pid_gone(x) for x in pids) and port_free():
                gone_after = round(time.time() - t0, 2)
                break
            time.sleep(0.1)
        left = server_state_files(env)
        if gone_after is None:
            env.reap_strays()
        # the app again, at once: exactly one service, a new one
        mark2 = len(env.log.events())
        p2 = env.start("idle", AEROFORGE_TEST_IDLE_S="600")
        ready2 = env.log.wait("service_ready", N, 180, p2, since=mark2)
        pids2 = service_pids(env)
        p2.send_signal(signal.SIGTERM)
        try:
            p2.wait(limit + 30)
        except subprocess.TimeoutExpired:
            p2.kill()
            p2.wait(10)
        evidence = {"service_ready": ready is not None, "job_running_at_kill": busy,
                    "service_pids": pids, "service_gone_after_s": gone_after, "limit_s": limit,
                    "files_left": left, "restart_ready": ready2 is not None,
                    "restart_service_pids": pids2, "restart_returncode": p2.returncode}
        ok = (ready is not None and busy and bool(pids) and gone_after is not None
              and gone_after <= limit and left == [] and ready2 is not None and len(pids2) == 1
              and not set(pids2) & set(pids) and p2.returncode == 0)
    except Exception as e:  # recorded, never hidden
        evidence["error"] = f"{type(e).__name__}: {e}"
        if p.poll() is None:
            p.kill()
            p.wait(10)
        env.reap_strays()
    finally:
        hold.touch()
    record(sid, name, ok, evidence)


def scenario_os_floor(b: dict[str, Path]) -> None:
    """L14: the freshly built N and N+1 bundles need no newer OS than the stated
    minimums (``desktop/platform-minimums.json``), measured file by file with ``os_floor.py``,
    and the bundle declares exactly that macOS minimum (``LSMinimumSystemVersion``)."""
    if not (DESKTOP / "platform-minimums.json").is_file() or not (HERE / "os_floor.py").is_file():
        record("L14", "built bundles need no newer OS than stated", False,
               {"error": "run from a checkout: needs desktop/platform-minimums.json and os_floor.py"})
        return
    stated = json.loads((DESKTOP / "platform-minimums.json").read_text())
    if IS_WIN:
        record("L14", "built bundles need no newer OS than stated [Windows: the floor step of "
               "scripts/release/build_target.sh measures the installer's build output]", True,
               {"skipped": "windows"})
        return
    sys.path.insert(0, str(HERE))
    import os_floor
    limits = {k: stated[k] for k in ("macos", "glibc", "windows")}
    ev_: dict[str, Any] = {"stated": limits}
    ok = True
    for key in ("n", "n1"):
        floors = os_floor.measure([b[key]])
        over = os_floor.exceeding(floors, limits)
        plist = plistlib.loads((b[key] / "Contents" / "Info.plist").read_bytes())
        ev_[key] = {"files_measured": len({f.file for f in floors}),
                    "measured": {k: v["floor"] for k, v in os_floor.summary(floors).items()},
                    "above": [(f.os, f.version, f.file) for f in over[:10]],
                    "LSMinimumSystemVersion": plist.get("LSMinimumSystemVersion")}
        ok = ok and not over and plist.get("LSMinimumSystemVersion") == stated["macos"] and bool(floors)
    record("L14", "built N and N+1 need no newer OS than the stated minimums, and declare the "
                  "macOS minimum", ok, ev_)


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
    h0 = env.drv.content_hash()
    for sid, name, rel in cases:
        r = env.run_mode("check", srv.url(rel))
        chk, dl = ev(r["events"], "check"), ev(r["events"], "download")
        unchanged = env.drv.content_hash() == h0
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
    # the production path: an unsigned draft, then offline signing with sign_release.py as the
    # maintainer runs it (here with the throwaway key, an empty password and no upload)
    unsigned = serve / "unsigned"
    shutil.move(str(good), unsigned)
    run([sys.executable, str(HERE / "make_release.py"), "--unsigned", "--dir", str(unsigned),
         "--version", N1, "--notes-text", "Lifecycle test release (throwaway key; never distributed).",
         "--base-url", base])
    for meta in unsigned.glob("artifacts-*.json"):
        meta.unlink()  # build metadata is never uploaded to the draft
    pub_file = key.parent / "test.pub.marked"  # the marked throwaway public key (build stage)
    subprocess.run([sys.executable, str(REPO / "scripts" / "release" / "sign_release.py"),
                    "--tag", f"v{N1}", "--from-dir", str(unsigned), "--work", str(good),
                    "--key", str(key), "--pubkey", str(pub_file), "--password-stdin",
                    "--base-url", base, "--no-upload"], input="\n", text=True, check=True)
    shutil.rmtree(unsigned)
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


def stage_prepare(work: Path, port: int) -> None:
    """Certificates and signed manifests for a fixed port, into <work>/prepared.

    The result holds no signing key (only signatures, the test builds, the throwaway CA
    certificates and the 2-day localhost TLS certificate/key the run stage serves with)."""
    prep = work / "prepared"
    shutil.rmtree(prep, ignore_errors=True)
    prep.mkdir(parents=True)
    keys = work / "keys"
    make_ca_and_server(prep / "tls" / "trusted", "A")
    make_ca_and_server(prep / "tls" / "untrusted", "B")
    for f in (prep / "tls").rglob("*"):
        if f.name in ("ca.key", "srv.csr", "ca.srl", "openssl.cnf"):
            f.unlink()  # the run stage needs the CA certificate and the server cert/key only
    make_manifests(prep, work / "dist", keys / "test.key", keys / "wrong.key", port)
    builds = prep / "builds"
    try:  # hard links: same volume, no second copy of ~0.8 GB
        shutil.copytree(work / "builds", builds, symlinks=True, copy_function=os.link)
    except OSError:
        shutil.rmtree(builds, ignore_errors=True)
        shutil.copytree(work / "builds", builds, symlinks=True)
    n = next(p for p in (builds / N).iterdir())
    n1 = next(p for p in (builds / N1).iterdir())
    (prep / "prepared.json").write_text(json.dumps({
        "platform": "windows" if IS_WIN else "macos", "port": port,
        "n": str(n.relative_to(prep)), "n1": str(n1.relative_to(prep)),
    }, indent=2) + "\n")


def stage_run(work: Path, only: set[str], repeat: int = 1) -> dict[str, Any]:
    prep = work / "prepared"
    meta = json.loads((prep / "prepared.json").read_text())
    if meta["platform"] != ("windows" if IS_WIN else "macos"):
        raise SystemExit(f"prepared for {meta['platform']}, running on {sys.platform}")
    b = {"n": prep / meta["n"], "n1": prep / meta["n1"]}
    tls = prep / "tls"
    ca = tls / "trusted" / "ca.pem"
    srv = Served(prep / "serve", tls / "trusted" / "srv.pem", tls / "trusted" / "srv.key", meta["port"])
    untrusted = Served(prep / "serve", tls / "untrusted" / "srv.pem", tls / "untrusted" / "srv.key")
    try:
        shutil.rmtree(work / "env", ignore_errors=True)
        if not only or "refusals" in only:
            scenario_refusals(work, b, srv, untrusted, ca)
        if not only or "offline" in only:
            scenario_offline(work, b, srv, ca)
        if not only or "failmig" in only:
            scenario_failed_migration(work, b, ca)
        if not only or "update" in only:
            scenario_update_chain(work, b, srv, ca)
        if not only or "location" in only:
            scenario_install_location(work, b, ca)
        if not only or "orphans" in only:
            scenario_orphans(work, b, ca, repeat=repeat)
        elif sel := {x.upper()[:3] + x[3:] for x in only if re.fullmatch(r"l13[a-d]", x)}:
            scenario_orphans(work, b, ca, sel, repeat=repeat)
        if not only or "floor" in only:
            scenario_os_floor(b)
    finally:
        srv.close()
        untrusted.close()
    art = list((prep / "serve" / "good").glob("*.tar.gz")) + list((prep / "serve" / "good").glob("*-setup.exe"))
    return {"update_artifact_bytes": sum(f.stat().st_size for f in art),
            "installed_bytes_n1": sum(f.stat().st_size for f in b["n1"].rglob("*") if f.is_file() and not f.is_symlink())
            if b["n1"].is_dir() else b["n1"].stat().st_size}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stages", default="build,prepare,run")
    ap.add_argument("--work", type=Path, help="work directory (default: a new temp directory)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="local HTTPS port for the manifests")
    ap.add_argument("--keep", action="store_true", help="keep the work directory (holds THROWAWAY keys)")
    ap.add_argument("--report", type=Path, help="write the results as JSON here")
    ap.add_argument("--only", default="",
                    help="comma list: update,failmig,refusals,offline,location,orphans,l13a..l13d,floor")
    ap.add_argument("--repeat", type=int, default=1, help="run each orphan case (L13) this often")
    args = ap.parse_args()
    stages = set(args.stages.split(","))
    if sys.platform not in ("darwin", "win32"):
        raise SystemExit("the lifecycle test drives the macOS .app or the Windows NSIS installer")
    if "run" in stages:
        wait_port_free(5)
    work = (args.work or Path(tempfile.mkdtemp(prefix="aeroforge-lifecycle-"))).resolve()
    work.mkdir(parents=True, exist_ok=True)
    say(f"work directory (THROWAWAY keys inside; deleted at the end unless --keep): {work}")
    report: dict[str, Any] = {"host": f"{platform.system()} {platform.machine()} {platform.release()}",
                              "versions": {"n": N, "n1": N1}, "stages": sorted(stages),
                              "only": args.only, **source_state()}
    try:
        if "build" in stages:
            keys = work / "keys"
            key, pub = testkeys.generate(keys, "test")
            (keys / "test.pub.marked").write_text(pub)
            testkeys.generate(keys, "wrong")
            t0 = time.time()
            build_all(work, pub, key, keys / "wrong.key")
            report["build_seconds"] = round(time.time() - t0)
        if "prepare" in stages:
            stage_prepare(work, args.port)
        if "run" in stages:
            report["sizes"] = stage_run(work, set(filter(None, args.only.split(","))), args.repeat)
    finally:
        if args.keep:
            say(f"kept {work} (contains THROWAWAY test keys: delete it when done)")
        else:
            shutil.rmtree(work, ignore_errors=True)
            say(f"deleted {work} (throwaway keys, certificates, app copies, data)")
    failed = [r for r in results if not r["pass"]]
    report.update({"results": results, "passed": len(results) - len(failed), "failed": len(failed)})
    if args.report:
        args.report.write_text(json.dumps(report, indent=2, default=str) + "\n")
    say(f"{report['passed']} passed, {report['failed']} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
