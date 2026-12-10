"""Live attacks on the real desktop test build (report §1.1, §1.2, §1.6; E1.x, E2.x, E6.x).

Needs a lifecycle work directory made with
``python3 desktop/scripts/lifecycle_test.py --work W --keep`` (THROWAWAY keys only) and
``AEROFORGE_VERIFY_DESKTOP_WORK=W``. Without it every test here is skipped (macOS only; the
work directory is two release builds and is too slow for the gate). The verifier's run is
recorded in validation/reports/desktop-verification.md.

The harness is independent of lifecycle_test.py's scenarios: its own throwaway CA and server
certificate, its own HTTPS and plain-HTTP recorders (every request line and header), redirect
routes, manifest variants signed with the run's throwaway keys, and an ``lsof`` socket capture
of the app's process tree (plus WebKit helper processes that appear while it runs).

The app is driven by its test-only automation hook (``check`` = check + download, never
install; ``idle`` = run the normal scheduled auto-check). It is installed into a per-test
folder; its data directory is per-test. Defects are strict xfails (DV-n).
"""

from __future__ import annotations

import http.server
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
WORK = os.environ.get("AEROFORGE_VERIFY_DESKTOP_WORK")
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not WORK or sys.platform != "darwin",
                       reason="needs AEROFORGE_VERIFY_DESKTOP_WORK (a kept lifecycle work dir) on macOS"),
]
sys.path.insert(0, str(REPO / "desktop" / "scripts"))

API = 47610


# ---------------------------------------------------------------------------------------------
# recorders
# ---------------------------------------------------------------------------------------------
class Recorder:
    """HTTP(S) server on 127.0.0.1 with fixed routes; records every request."""

    def __init__(self, cert: Path | None = None, key: Path | None = None) -> None:
        self.routes: dict[str, tuple[int, dict[str, str], bytes | Path]] = {}
        self.requests: list[dict[str, Any]] = []
        rec = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a: Any) -> None:
                pass

            def do_GET(self) -> None:
                rec.requests.append({"path": self.path, "headers": dict(self.headers.items())})
                status, headers, body = rec.routes.get(self.path, (404, {}, b"not found"))
                data = body.read_bytes() if isinstance(body, Path) else body
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.scheme = "http"
        if cert:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(str(cert), str(key))
            self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
            self.scheme = "https"
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path: str) -> str:
        return f"{self.scheme}://127.0.0.1:{self.port}{path}"

    def hits(self, prefix: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["path"].startswith(prefix)]

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _tree_pids(root: int) -> set[int]:
    pids, todo = {root}, [root]
    while todo:
        p = todo.pop()
        out = subprocess.run(["pgrep", "-P", str(p)], capture_output=True, text=True).stdout.split()
        for c in map(int, out):
            if c not in pids:
                pids.add(c)
                todo.append(c)
    return pids


def _webkit_pids() -> set[int]:
    out = subprocess.run(["pgrep", "-f", "com.apple.WebKit"], capture_output=True, text=True).stdout
    return set(map(int, out.split()))


class SocketWatch:
    """Poll ``lsof`` for internet sockets of the app's process tree and of WebKit helpers that
    started after the app (the WKWebView networking process is an XPC service, not a child)."""

    def __init__(self, pid: int, webkit_before: set[int]) -> None:
        self.pid, self.webkit_before = pid, webkit_before
        self.remotes: set[str] = set()
        self.listens: set[str] = set()
        self.stop = threading.Event()
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()

    def _loop(self) -> None:
        while not self.stop.is_set():
            pids = _tree_pids(self.pid) | (_webkit_pids() - self.webkit_before)
            out = subprocess.run(["lsof", "-nP", "-a", "-i", "-p", ",".join(map(str, pids))],
                                 capture_output=True, text=True).stdout
            for line in out.splitlines()[1:]:
                name = line.split()[-1] if "(" not in line else line.rsplit(" ", 2)[-2]
                if "->" in name:
                    self.remotes.add(name.split("->", 1)[1])
                elif "LISTEN" in line:
                    self.listens.add(name)
                elif "UDP" in line:
                    self.remotes.add("udp:" + name)
            time.sleep(0.15)

    def close(self) -> None:
        self.stop.set()
        self.t.join(5)


# ---------------------------------------------------------------------------------------------
# rig
# ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def rig(tmp_path_factory):
    import lifecycle_test as LT
    import make_release

    work = Path(WORK)  # type: ignore[arg-type]
    tmp = tmp_path_factory.mktemp("live")
    ca, crt, key = LT.make_ca_and_server(tmp / "tls", "verify")
    https, plain = Recorder(crt, key), Recorder()
    app_n = next((work / "builds" / LT.N).iterdir())
    env = LT.Env(tmp, "app", app_n, ca)
    art = next((work / "dist").glob("*.app.tar.gz"))
    plat = next(iter(json.loads((work / "prepared" / "serve" / "good" / "latest.json")
                                .read_text())["platforms"]))
    keys = work / "keys"
    signed: dict[tuple[str, str], str] = {}

    def sign(path: Path, version: str, keyname: str = "test") -> str:
        k = (str(path), version + keyname)
        if k not in signed:
            d = tmp / "sig" / f"{len(signed)}"
            d.mkdir(parents=True)
            cp = d / path.name
            os.link(path, cp)
            signed[k] = make_release.sign(cp, version, keys / f"{keyname}.key")
        return signed[k]

    def publish(name: str, manifest: Any, raw: bytes | None = None) -> str:
        body = raw if raw is not None else json.dumps(manifest).encode()
        https.routes[f"/{name}/latest.json"] = (200, {"Content-Type": "application/json"}, body)
        return https.url(f"/{name}/latest.json")

    https.routes["/art/a.tar.gz"] = (200, {"Content-Type": "application/octet-stream"}, art)

    def manifest(version: str, *, sig: str | None = None, url: str | None = None, **extra: Any) -> dict:
        return {"version": version, "notes": "verify", "pub_date": "2026-12-10T00:00:00Z",
                "platforms": {plat: {"url": url or https.url("/art/a.tar.gz"),
                                     "signature": sig if sig is not None else sign(art, version)}},
                **extra}

    def check(endpoint: str, **extra: str) -> dict[str, Any]:
        r = env.run_mode("check", endpoint, timeout=300, **extra)
        evs = r["events"]
        out = {"rc": r["rc"], "check": LT.ev(evs, "check"), "download": LT.ev(evs, "download")}
        out["check"] = out["check"]["data"] if out["check"] else None
        out["download"] = out["download"]["data"] if out["download"] else None
        return out

    yield {"LT": LT, "env": env, "https": https, "plain": plain, "art": art, "plat": plat,
           "sign": sign, "publish": publish, "manifest": manifest, "check": check, "tmp": tmp,
           "ca": ca}
    https.close()
    plain.close()
    shutil.rmtree(tmp / "tls", ignore_errors=True)  # throwaway CA private key
    shutil.rmtree(tmp / "sig", ignore_errors=True)


def _refused(r: dict[str, Any]) -> bool:
    """Nothing was offered, or the offer was not downloaded successfully."""
    c, d = r["check"] or {}, r["download"] or {}
    return c.get("found") is None or d.get("ok") is False


# ---------------------------------------------------------------------------------------------
# E1 trust chain
# ---------------------------------------------------------------------------------------------
def test_e1_0_positive_control_a_good_update_downloads(rig):
    r = rig["check"](rig["publish"]("good", rig["manifest"]("0.0.2")))
    assert r["check"] == {"found": "0.0.2"} and r["download"]["ok"] is True, r


def test_e1_2_unsigned_update_is_refused(rig):
    for name, sig in (("unsigned-empty", ""), ("unsigned-garbage", "bm90IGEgc2lnbmF0dXJl")):
        r = rig["check"](rig["publish"](name, rig["manifest"]("0.0.2", sig=sig)))
        assert _refused(r), (name, r)
    m = rig["manifest"]("0.0.2")
    del m["platforms"][rig["plat"]]["signature"]
    r = rig["check"](rig["publish"]("unsigned-missing", m))
    assert _refused(r) and r["check"].get("error"), r


def test_e1_3_truncated_artifact_is_refused(rig):
    data = rig["art"].read_bytes()
    rig["https"].routes["/art/trunc.tar.gz"] = (200, {}, data[:-1024])
    r = rig["check"](rig["publish"]("trunc", rig["manifest"](
        "0.0.2", sig=rig["sign"](rig["art"], "0.0.2"), url=rig["https"].url("/art/trunc.tar.gz"))))
    assert r["check"] == {"found": "0.0.2"} and r["download"]["ok"] is False, r
    assert "signature" in r["download"]["error"].lower(), r


def test_e1_5_signature_of_a_different_file_is_refused(rig):
    other = rig["tmp"] / "other.bin"
    other.write_bytes(os.urandom(2048))
    r = rig["check"](rig["publish"]("otherfile", rig["manifest"](
        "0.0.2", sig=rig["sign"](other, "0.0.2"))))
    assert r["download"]["ok"] is False and "signature" in r["download"]["error"].lower(), r


def test_e1_5b_trusted_comment_file_name_is_not_bound(rig):
    """Observation (by design, not a defect): the signature binds the bytes and the version, not
    the file name or platform in its trusted comment. A different, validly signed file of the
    same version (here a random blob standing for another platform's artifact) is accepted by
    check + download; installing it would fail at extraction."""
    blob = rig["tmp"] / "blob.tar.gz"
    blob.write_bytes(os.urandom(4096))
    rig["https"].routes["/art/blob.tar.gz"] = (200, {}, blob)
    r = rig["check"](rig["publish"]("blob", rig["manifest"](
        "0.0.2", sig=rig["sign"](blob, "0.0.2"), url=rig["https"].url("/art/blob.tar.gz"))))
    assert r["download"]["ok"] is True, r


@pytest.mark.parametrize("version", ["0.0.0", "0.0.1-beta.9", "0.0.1"])
def test_e1_6_7_rollback_and_same_version_are_not_offered(rig, version):
    r = rig["check"](rig["publish"](f"old-{version}", rig["manifest"](version)))
    assert r["check"] == {"found": None}, r


def test_e1_7b_build_metadata_counts_as_newer(rig):
    """Observation: semver's Ord orders build metadata (0.0.1+1 > 0.0.1) although SemVer §10
    says it has no precedence; a maintainer-signed `0.0.1+1` would be offered to 0.0.1. Needs
    a signature for exactly that version, so it is not an attack path; recorded as Info."""
    r = rig["check"](rig["publish"]("buildmeta", rig["manifest"]("0.0.1+1")))
    assert r["check"] == {"found": "0.0.1+1"}, r


@pytest.mark.xfail(strict=True, reason="defect DV-5: the stable channel offers a pre-release; nothing binds "
                   "a manifest or signature to a channel, so a beta build announced in the stable "
                   "manifest (operator mistake or asset-write compromise) reaches stable users")
def test_e1_9_stable_channel_never_offers_a_prerelease(rig):
    r = rig["check"](rig["publish"]("beta-on-stable", rig["manifest"]("0.0.2-beta.1")))
    assert r["check"] == {"found": None}, r


def test_e1_11_14_download_url_policy(rig):
    for name, url in (("dl-http", f"http://127.0.0.1:{rig['plain'].port}/a.tar.gz"),
                      ("dl-host", "https://evil.invalid/a.tar.gz"),
                      ("dl-query", rig["https"].url("/art/a.tar.gz?id=1"))):
        r = rig["check"](rig["publish"](name, rig["manifest"]("0.0.2", url=url)))
        assert r["download"]["ok"] is False and "refusing the download URL" in r["download"]["error"], r
    assert rig["plain"].requests == []


def test_e1_12_13_redirects_leaving_the_policy_are_refused(rig):
    https, plain = rig["https"], rig["plain"]
    plain.routes["/latest.json"] = (200, {}, json.dumps(rig["manifest"]("0.0.2")).encode())
    plain.routes["/a.tar.gz"] = (200, {}, rig["art"])
    https.routes["/redir-http/latest.json"] = (302, {"Location": plain.url("/latest.json")}, b"")
    https.routes["/redir-host/latest.json"] = (302, {"Location": "https://evil.invalid/latest.json"}, b"")
    for name in ("redir-http", "redir-host"):
        r = rig["check"](https.url(f"/{name}/latest.json"))
        assert r["check"].get("error"), (name, r)
    # artifact redirect to plain http
    https.routes["/art/redir.tar.gz"] = (302, {"Location": plain.url("/a.tar.gz")}, b"")
    r = rig["check"](rig["publish"]("dl-redir", rig["manifest"]("0.0.2", url=https.url("/art/redir.tar.gz"))))
    assert r["download"]["ok"] is False, r
    assert plain.requests == [], "the plain-HTTP target received a request"
    # positive control: an https redirect inside the policy is followed
    https.routes["/redir-ok/latest.json"] = (302, {"Location": https.url("/good/latest.json")}, b"")
    rig["publish"]("good", rig["manifest"]("0.0.2"))
    assert rig["check"](https.url("/redir-ok/latest.json"))["check"] == {"found": "0.0.2"}


@pytest.mark.xfail(strict=True, reason="defect DV-11 (Low): no size bound on the manifest (and none on the "
                   "artifact, which is buffered in memory); a 64 MiB manifest is parsed and offered")
def test_e1_15_oversize_manifest_is_refused(rig):
    big = rig["manifest"]("0.0.2")
    big["notes"] = "x" * (64 << 20)
    r = rig["check"](rig["publish"]("big", big))
    assert r["check"].get("found") is None, {k: (str(v)[:200]) for k, v in r.items()}


@pytest.mark.parametrize("raw", [b"{", b"[]", b"null", b'{"version": "0.0.2"}',
                                 b'{"version": 2, "platforms": {}}', b"\xff\xfe\x00"])
def test_e1_16_malformed_manifests_fail_cleanly(rig, raw):
    r = rig["check"](rig["publish"]("bad", None, raw=raw))
    assert r["rc"] == 0 and r["check"] and r["check"].get("error"), r


@pytest.mark.parametrize("version", ["\uff10.\uff10.\uff12", "0.0.2\u200b", " 0.0.2", "0.0.2.0", "00.0.2"])
def test_e1_17_unicode_and_non_semver_versions_are_rejected(rig, version):
    m = rig["manifest"]("0.0.2")
    m["version"] = version
    r = rig["check"](rig["publish"]("uni", m))
    assert r["check"].get("error") or r["check"].get("found") is None, r


def test_e1_17b_v_prefix_is_the_ascii_value(rig):
    """`v0.0.2` is parsed as 0.0.2 by the plugin (trim 'v'); the signature for 0.0.2 matches."""
    m = rig["manifest"]("0.0.2")
    m["version"] = "v0.0.2"
    r = rig["check"](rig["publish"]("vprefix", m))
    assert r["check"] == {"found": "0.0.2"} and r["download"]["ok"] is True, r


# ---------------------------------------------------------------------------------------------
# E2 network capture, E2.5/E6.6 sidecar, E6.1/E6.2 launch code and RW7
# ---------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def idle_run(rig):
    """First start (auto_check = ask, the default) with hostile environment variables, 20 s
    idle; probes run while the app is up."""
    LT, env, https = rig["LT"], rig["env"], rig["https"]
    shutil.rmtree(env.data, ignore_errors=True)
    https.requests.clear()
    url = rig["publish"]("good", rig["manifest"]("0.0.2"))
    hostile = {"PYTHONPATH": "/nonexistent/evil", "PYTHONSTARTUP": "/nonexistent/evil.py",
               "OTEL_EXPORTER_OTLP_ENDPOINT": "http://127.0.0.1:9/otel",
               "FASTAPI_OTEL_AUTO_CONFIGURE": "true", "OTEL_TRACES_EXPORTER": "otlp"}
    wk = _webkit_pids()
    p = env.start("idle", url, AEROFORGE_TEST_IDLE_S="20", AEROFORGE_TEST_AUTO_CHECK_DELAY_MS="300",
                  **hostile)
    watch = SocketWatch(p.pid, wk)
    obs: dict[str, Any] = {}
    try:
        env.log.wait("service_ready", timeout=180)
        time.sleep(3)
        kids = _tree_pids(p.pid) - {p.pid}
        procs = {}
        for k in kids:
            cmd = subprocess.run(["ps", "-wwE", "-o", "command=", "-p", str(k)],
                                 capture_output=True, text=True).stdout
            if "aeroforge.server.cli" in cmd:
                procs[k] = cmd
        obs["sidecar"] = procs
        token = env.token()
        obs["token"] = token

        def call(method: str, path: str, body: Any = None, headers: dict | None = None):
            req = urllib.request.Request(f"http://127.0.0.1:{API}{path}", method=method,
                                         data=None if body is None else json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **(headers or {})})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status, json.loads(r.read() or b"null")
            except urllib.error.HTTPError as e:
                return e.code, None

        auth = {"Authorization": f"Bearer {token}"}
        def exchange(origin: str | None) -> int:
            _, c = call("POST", "/api/auth/launch-code", {}, auth)  # a fresh single-use code
            return call("POST", "/api/auth/exchange", {"code": c["code"]},
                        {"Origin": origin} if origin else {})[0]

        obs["exchange_47611"] = exchange("http://127.0.0.1:47611")
        obs["exchange_localhost"] = exchange("http://localhost:47610")
        obs["exchange_no_origin"] = exchange(None)
        obs["exchange_own"] = exchange("http://127.0.0.1:47610")
        obs["activity_no_token"] = call("GET", "/api/activity")[0]
        obs["activity_foreign_origin"] = call("GET", "/api/activity", None,
                                              {**auth, "Origin": "http://127.0.0.1:47611"})[0]
        p.wait(120)
    finally:
        watch.close()
        if p.poll() is None:
            p.terminate()  # our own child
            p.wait(20)
    LT.wait_port_free(30)
    obs["remotes"], obs["listens"] = watch.remotes, watch.listens
    obs["requests"] = list(https.requests)
    obs["events"] = env.log.events()
    files = [f for f in env.dir.rglob("*") if f.is_file() and f.suffix in {".log", ".jsonl", ".txt", ".json"}]
    home = Path.home() / "Library"
    files += [f for d in (home / "WebKit" / "org.aeroforge.desktop", home / "Caches" / "org.aeroforge.desktop")
              if d.is_dir() for f in d.rglob("*") if f.is_file()]
    obs["files_with_token"] = [str(f) for f in files if token.encode() in f.read_bytes()]
    obs["files_with_launch"] = [str(f) for f in files
                                if re.search(rb"launch=[A-Za-z0-9_-]{16,}", f.read_bytes())]
    return obs


def test_e2_1_first_start_ask_makes_no_request(idle_run):
    assert idle_run["requests"] == []


def test_e2_1_app_process_tree_talks_only_to_loopback(idle_run):
    bad = [r for r in idle_run["remotes"] if not re.match(r"(udp:)?(127\.0\.0\.1|\[::1\]|localhost)", r)]
    assert bad == [], sorted(idle_run["remotes"])
    assert idle_run["listens"] and all("127.0.0.1" in x for x in idle_run["listens"]), idle_run["listens"]


def _sidecar_cmd(idle_run) -> str:
    (cmd,) = idle_run["sidecar"].values()
    return cmd


def test_e2_5_e6_6_sidecar_is_isolated_and_otel_is_stripped(idle_run):
    cmd = _sidecar_cmd(idle_run)
    head = cmd.split(" -m aeroforge.server.cli")[0]
    assert re.search(r"python3?\S* -I -B$", head), head
    assert "--ui-origin http://127.0.0.1:47610" in cmd and "--ui-dir " in cmd
    for var in ("PYTHONPATH=", "OTEL_EXPORTER_OTLP_ENDPOINT=", "FASTAPI_OTEL_AUTO_CONFIGURE=",
                "OTEL_TRACES_EXPORTER="):
        assert var not in cmd, var
    assert "OTEL_SDK_DISABLED=true" in cmd


@pytest.mark.xfail(strict=True, reason="defect DV-8 (Low): D-022 says the sidecar gets a sanitised "
                   "environment with no PYTHON* variables; only PYTHONPATH/PYTHONHOME are removed. `-I` "
                   "makes the sidecar's own interpreter ignore them, but every child process inherits them")
def test_e2_5_sidecar_env_has_no_python_variables(idle_run):
    cmd = _sidecar_cmd(idle_run)
    leaked = re.findall(r"\b(PYTHON[A-Z_]*)=", cmd)
    assert leaked == [], leaked


def test_e6_1_no_token_or_launch_code_in_any_log_or_webkit_store(idle_run):
    assert idle_run["files_with_token"] == []
    assert idle_run["files_with_launch"] == []
    urls = [e["data"].get("url") for e in idle_run["events"] if e["event"] == "page_load"]
    assert urls and not any("launch" in (u or "") or "token" in (u or "") for u in urls), urls
    assert any(e["event"] == "launch_handoff" and e["data"].get("eval_ok") for e in idle_run["events"])


def test_e6_2_rw7_chain_closed_for_the_shells_service(idle_run):
    """RW7's last hop needs the service to accept Origin 47611; the shell passes --ui-origin with
    its own origin, which replaces the defaults."""
    assert idle_run["exchange_47611"] == 403
    # Observation (feat/web design, app.py create_app): a served-UI service also accepts its own
    # `localhost:<port>` alias as a UI origin. The shell hands codes only to 127.0.0.1 pages.
    assert idle_run["exchange_localhost"] == 200
    assert idle_run["exchange_no_origin"] in (401, 403)
    assert idle_run["exchange_own"] == 200, "control: the IDE's own origin works"
    assert idle_run["activity_no_token"] == 401
    assert idle_run["activity_foreign_origin"] == 403


def test_e2_2_beta_channel_and_download_requests_carry_no_identifiers(rig):
    """Manual check on the beta channel: exactly two manifest requests (stable + beta), then one
    artifact request; every header is in the allowed set and no query string is used."""
    LT, env, https = rig["LT"], rig["env"], rig["https"]
    good = rig["publish"]("good", rig["manifest"]("0.0.2"))
    beta = rig["publish"]("betach", rig["manifest"]("0.0.2-beta.1"))
    shutil.rmtree(env.data, ignore_errors=True)
    env.data.mkdir(parents=True)
    (env.data / "desktop-settings.json").write_text(json.dumps(
        {"schema_version": 1, "auto_check": "off", "channel": "beta", "last_check_unix": None}))
    https.requests.clear()
    r = env.run_mode("check", good, timeout=300, AEROFORGE_TEST_ENDPOINT_BETA=beta)
    assert LT.ev(r["events"], "check")["data"] == {"found": "0.0.2"}  # 0.0.2 > 0.0.2-beta.1
    paths = [q["path"] for q in https.requests]
    assert sorted(paths) == ["/art/a.tar.gz", "/betach/latest.json", "/good/latest.json"], paths
    allowed = {"host", "user-agent", "accept", "accept-encoding", "connection"}
    for q in https.requests:
        hdr = {k.lower(): v for k, v in q["headers"].items()}
        assert set(hdr) <= allowed, hdr
        assert hdr["user-agent"] == "tauri-plugin-updater/2.14.1"
        assert "?" not in q["path"]
