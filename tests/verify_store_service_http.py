"""HTTP API: RFC 9110 / RFC 9112 semantics and guard attacks not covered by earlier rounds.

The app is built with ``create_app(..., port=P)`` for ``P = 47957`` (not the default 47610)
and every in-process client uses ``base_url`` ``http://127.0.0.1:47957``, so a port that
``create_app`` ignored shows up as a failure (H9).

H1 missing / repeated Host → 400 (RFC 9112 §3.2), live server, raw socket
H2 every 401 carries ``WWW-Authenticate`` (RFC 9110 §15.5.2), every route × method
H3 every 405 carries ``Allow`` listing routed methods (RFC 9110 §15.5.6)
H4 HEAD responses carry no content (RFC 9110 §9.3.2), live server, pipelined
H5 ``Content-Length`` equals the body length; 204 has no body (RFC 9110 §8.6, §15.3.5)
H6 413 / 415 / 421 (RFC 9110 §15.5.14, §15.5.16, §15.5.20)
H7 error responses are ``application/json`` with ``{"error": {"code", "message", "details"}}``
H8 Host variants; forwarded headers never change the decision
H9 Host with another port than the configured one → 421
H10 token forms; auth-scheme is case-insensitive (RFC 9110 §11.1)
H11 planted symlinks never serve a file outside ``<home>/projects``
H12 malformed ids in URLs → 404/422, never 2xx or 500
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import socket
import time
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
import service_toy_plugins as TP
from _live_server import free_port, start_server, stop_server
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService

P = 47957
BASE = f"http://127.0.0.1:{P}"
METHODS = ("GET", "POST", "PUT", "DELETE", "PATCH")
MARKER = "OUTSIDE-SECRET-7f3a9c"


# --- fixtures ----------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("h")
    svc = AeroForgeService(tmp / "home", plugins=TP.plugins())
    app = create_app(svc, session=svc.local_session("alice"), port=P)
    tok = app.state.api_token
    good = TestClient(app, base_url=BASE, headers={"Authorization": f"Bearer {tok}"})
    r = good.post("/api/projects", json={"name": "Demo", "model": TP.model_dict(),
                                         "template": "toy-fixed-wing"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    me = svc.local_session("alice")
    svc.run_analyses(pid, by=me, wait=True)
    rid = svc.generate_report(pid, by=me)["id"]
    return {"tmp": tmp, "svc": svc, "app": app, "tok": tok, "good": good, "pid": pid,
            "rid": rid}


def asgi(app: Any, method: str, path: str, headers: list[tuple[str, str]],
         body: bytes = b"") -> dict[str, Any]:
    """One request straight into the ASGI app with an exact header list."""
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "method": method, "scheme": "http", "path": urllib.parse.unquote(path),
             "raw_path": path.encode("utf-8"), "query_string": b"", "root_path": "",
             "headers": [(k.lower().encode("latin-1"), _octets(v)) for k, v in headers],
             "client": ("127.0.0.1", 50001), "server": ("127.0.0.1", P)}
    out: dict[str, Any] = {"status": None, "headers": [], "body": b""}
    sent = [False]

    async def receive():
        if not sent[0]:
            sent[0] = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = msg["status"]
            out["headers"] = [(k.decode("latin-1").lower(), v.decode("latin-1"))
                              for k, v in msg["headers"]]
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body", b"")

    asyncio.run(asyncio.wait_for(app(scope, receive, send), 30))
    return out


def _octets(v: str) -> bytes:
    """Header value bytes as a client would send them (latin-1, else UTF-8 octets)."""
    try:
        return v.encode("latin-1")
    except UnicodeEncodeError:
        return v.encode("utf-8")


def hdr(resp: dict[str, Any], name: str) -> list[str]:
    return [v for k, v in resp["headers"] if k == name]


def _check_framing(resp: dict[str, Any], what: str) -> None:
    """H5: RFC 9110 §8.6 (Content-Length = body octets) and §15.3.5 (204 has no content)."""
    cl = hdr(resp, "content-length")
    if cl:
        assert len(cl) == 1, what
        assert int(cl[0]) == len(resp["body"]), f"{what}: Content-Length {cl} vs {len(resp['body'])}"
    if resp["status"] in (204, 304):
        assert resp["body"] == b"", what


def _check_error_body(resp: dict[str, Any], what: str) -> None:
    """H7: error responses are JSON with the documented envelope."""
    ct = hdr(resp, "content-type")
    assert ct and ct[0].split(";")[0].strip() == "application/json", f"{what}: {ct}"
    doc = json.loads(resp["body"])
    assert set(doc) == {"error"}, what
    assert {"code", "message", "details"} <= set(doc["error"]), what


def _routes(app: Any) -> dict[str, set[str]]:
    paths: dict[str, set[str]] = {}
    for r in app.routes:
        if isinstance(r, APIRoute):
            paths.setdefault(r.path, set()).update(r.methods)
    return paths


def _fill(path: str, pid: str, rid: str) -> str:
    path = path.replace("{project}", pid).replace("{report}", rid)
    return re.sub(r"\{[^}]+\}", "x", path)


# --- H2 / H5 / H7: every route and method without the token -----------------------------------
def test_h2_every_401_carries_a_bearer_challenge(env):
    app, pid, rid = env["app"], env["pid"], env["rid"]
    seen = 0
    for path, methods in _routes(app).items():
        for m in sorted(methods):
            resp = asgi(app, m, _fill(path, pid, rid), [("host", f"127.0.0.1:{P}")])
            _check_framing(resp, f"{m} {path}")
            if resp["status"] == 401:
                seen += 1
                ch = hdr(resp, "www-authenticate")
                assert ch and ch[0].split()[0].lower() == "bearer", f"{m} {path}: {ch}"
                _check_error_body(resp, f"{m} {path}")
    assert seen > 40


# --- H3: 405 carries Allow ----------------------------------------------------------------------
def test_h3_every_405_carries_allow_with_routed_methods(env):
    app, pid, rid, tok = env["app"], env["pid"], env["rid"], env["tok"]
    routes = _routes(app)
    api_routes = [r for r in app.routes if isinstance(r, APIRoute)]

    def supported(url: str) -> set[str]:
        """Methods some route serves for this concrete URL (several templates can match),
        HEAD wherever GET is (RFC 9110 9.1)."""
        out: set[str] = set()
        for r in api_routes:
            if r.path_regex.match(url):
                out |= r.methods
        return out | ({"HEAD"} if "GET" in out else set())

    checked, incomplete, missing = 0, [], []
    for path, methods in routes.items():
        if not path.startswith("/api"):
            continue
        for m in METHODS:
            if m in methods:
                continue
            url = _fill(path, pid, rid)
            if m in supported(url):
                continue
            resp = asgi(app, m, url,
                        [("host", f"127.0.0.1:{P}"), ("authorization", f"Bearer {tok}")])
            _check_framing(resp, f"{m} {path}")
            if resp["status"] != 405:
                continue
            checked += 1
            allow = hdr(resp, "allow")
            if not allow:
                missing.append(f"{m} {path}")
                continue
            listed = {x.strip().upper() for x in allow[0].split(",") if x.strip()}
            assert listed, f"{m} {path}: empty Allow"
            served = supported(url)
            assert listed <= served | {"OPTIONS"}, f"{m} {url}: Allow {listed} vs {served}"
            if not served <= listed:
                incomplete.append((url, sorted(listed), sorted(served)))
    print(f"H3: {checked} 405 responses; Allow lists a subset of the routed methods for "
          f"{len(incomplete)}: {incomplete[:5]}; without Allow: {missing}")
    assert checked > 10
    assert missing == [], "RFC 9110 15.5.6: a 405 response MUST carry Allow"
    # issue #182 (comment): Allow lists every method of every route serving the URL
    assert incomplete == [], incomplete[:5]


@pytest.mark.parametrize("method, path, status, code", [
    ("POST", "/api/health", 405, "method_not_allowed"),
    ("DELETE", "/api/projects", 405, "method_not_allowed"),
    ("GET", "/api/no-such-route", 404, "not_found")])
def test_h7_router_errors_use_the_documented_envelope(env, method, path, status, code):
    # issue #182: router-level 404/405 use the documented envelope, not FastAPI's {"detail"}
    resp = asgi(env["app"], method, path, [("host", f"127.0.0.1:{P}"),
                                           ("authorization", f"Bearer {env['tok']}")])
    assert resp["status"] == status
    _check_error_body(resp, f"{method} {path}")
    assert json.loads(resp["body"])["error"]["code"] == code


def test_h8_head_is_served_wherever_get_is(env):
    # RFC 9110 9.1 (a server serving GET on a resource serves HEAD on it) and 9.3.2 (HEAD: the
    # status and header fields of GET, no content)
    app, pid, rid, tok = env["app"], env["pid"], env["rid"], env["tok"]
    base = [("host", f"127.0.0.1:{P}"), ("authorization", f"Bearer {tok}")]
    checked = 0
    for path, methods in _routes(app).items():
        if not path.startswith("/api") or "GET" not in methods:
            continue
        url = _fill(path, pid, rid)
        get, head = asgi(app, "GET", url, base), asgi(app, "HEAD", url, base)
        assert head["status"] == get["status"], f"HEAD {url}: {head['status']} vs {get['status']}"
        assert head["body"] == b"", f"HEAD {url}"
        assert hdr(head, "content-type") == hdr(get, "content-type"), f"HEAD {url}"
        checked += 1
    assert checked > 20
    get, head = asgi(app, "GET", "/api/health", base), asgi(app, "HEAD", "/api/health", base)
    assert head["status"] == 200 and head["body"] == b""
    assert hdr(head, "content-length") == [str(len(get["body"]))]
    # a resource without GET has no HEAD either: 405, Allow without HEAD, no content
    post = asgi(app, "HEAD", "/api/auth/exchange", base)
    assert post["status"] == 405 and post["body"] == b""
    assert hdr(post, "allow") == ["POST"]
    # HEAD needs the token like GET
    assert asgi(app, "HEAD", "/api/projects", base[:1])["status"] == 401


# --- H6 / H7 -----------------------------------------------------------------------------------
def test_h6_status_codes_for_size_media_type_and_misdirected_host(env):
    app, tok, pid = env["app"], env["tok"], env["pid"]
    base = [("authorization", f"Bearer {tok}")]
    path = f"/api/projects/{pid}/impact"
    big = asgi(app, "POST", path, [("host", f"127.0.0.1:{P}"), *base,
                                   ("content-type", "application/json"),
                                   ("content-length", str(64 * 1024 * 1024))])
    assert big["status"] == 413
    _check_error_body(big, "413")
    txt = asgi(app, "POST", path, [("host", f"127.0.0.1:{P}"), *base,
                                   ("content-type", "text/plain"), ("content-length", "2")],
               body=b"{}")
    assert txt["status"] == 415
    _check_error_body(txt, "415")
    mis = asgi(app, "GET", "/api/projects", [("host", "evil.example"), *base])
    assert mis["status"] == 421
    _check_error_body(mis, "421")
    for r, w in ((big, "413"), (txt, "415"), (mis, "421")):
        _check_framing(r, w)


# --- H8 / H9: Host variants ---------------------------------------------------------------------
REFUSED_HOSTS = [
    f"127.0.0.1:{P}:{P}", f"127.0.0.1:+{P}", f"127.0.0.1%3a{P}", f"[::1%25lo0]:{P}", "[::1]",
    f"[0::1]:{P}", f"[0:0:0:0:0:0:0:1]:{P}", "127.0.0.1:４７９５７", "localhost:",
    f"127.0.0.1:{P}/", "127.0.0.1", f"127.0.0.1:{P}.", f"127.0.0.1 :{P}",
    f"127.0.0.1:{P} evil", "127.0.0.1:47610", "localhost:47610", "[::1]:47610",
]


@pytest.mark.parametrize("host", REFUSED_HOSTS)
def test_h8_h9_host_variants_are_refused_with_a_valid_token(env, host):
    app, tok = env["app"], env["tok"]
    resp = asgi(app, "GET", "/api/projects",
                [("host", host), ("authorization", f"Bearer {tok}")])
    assert resp["status"] in (400, 421), (host, resp["status"])
    _check_framing(resp, host)


@pytest.mark.parametrize("host", [f"LOCALHOST:{P}", f"LocalHost:{P}", f"127.0.0.1:{P}",
                                  f"[::1]:{P}"])
def test_h8_allowed_hosts_case_insensitive(env, host):
    app, tok = env["app"], env["tok"]
    assert asgi(app, "GET", "/api/projects",
                [("host", host), ("authorization", f"Bearer {tok}")])["status"] == 200


@pytest.mark.parametrize("fwd", [("x-forwarded-host", "evil.example"),
                                 ("forwarded", "host=evil.example"),
                                 ("x-forwarded-for", "203.0.113.9"),
                                 ("x-original-host", "evil.example")])
def test_h8_forwarding_headers_never_change_the_host_decision(env, fwd):
    app, tok = env["app"], env["tok"]
    auth = ("authorization", f"Bearer {tok}")
    assert asgi(app, "GET", "/api/projects", [("host", f"127.0.0.1:{P}"), auth, fwd])[
        "status"] == 200
    assert asgi(app, "GET", "/api/projects", [("host", "evil.example"), auth,
                                              (fwd[0], f"127.0.0.1:{P}")])["status"] == 421


def test_h9_create_app_port_is_the_one_enforced(env):
    tok = env["tok"]
    wrong = TestClient(env["app"], base_url="http://127.0.0.1:47610",
                       headers={"Authorization": f"Bearer {tok}"})
    assert wrong.get("/api/projects").status_code == 421
    assert env["good"].get("/api/projects").status_code == 200


# --- H10: token forms ---------------------------------------------------------------------------
def _auth_variants(t: str) -> dict[str, str]:
    flipped = "".join(c.lower() if c.isupper() else c.upper() for c in t)
    return {
        "plus_one": f"Bearer {t}x",
        "minus_one": f"Bearer {t[:-1]}",
        "case_flipped": f"Bearer {flipped}",
        "two_tokens": f"Bearer {t}, Bearer {t}",
        "basic": "Basic " + base64.b64encode(f":{t}".encode()).decode(),
        "token_scheme": f"Token {t}",
        "no_scheme": t,
        "latin1_byte": f"Bearer {t}\xff",
        "empty_bearer": "Bearer ",
    }


@pytest.mark.parametrize("variant", sorted(_auth_variants("A").keys()))
def test_h10_wrong_token_forms_are_401(env, variant):
    app, tok = env["app"], env["tok"]
    value = _auth_variants(tok)[variant]
    resp = asgi(app, "GET", "/api/projects", [("host", f"127.0.0.1:{P}"),
                                              ("authorization", value)])
    assert resp["status"] == 401, (variant, resp["status"])
    assert hdr(resp, "www-authenticate")


@pytest.mark.parametrize("scheme", ["Bearer", "bearer", "BEARER", "bEaReR"])
def test_h10_auth_scheme_is_case_insensitive(env, scheme):
    app, tok = env["app"], env["tok"]
    resp = asgi(app, "GET", "/api/projects", [("host", f"127.0.0.1:{P}"),
                                              ("authorization", f"{scheme} {tok}")])
    assert resp["status"] == 200, (scheme, resp["status"])


@pytest.mark.parametrize("sep", ["  ", "\t"])
def test_h10_unusual_separators_never_500(env, sep):
    app, tok = env["app"], env["tok"]
    resp = asgi(app, "GET", "/api/projects", [("host", f"127.0.0.1:{P}"),
                                              ("authorization", f"Bearer{sep}{tok}")])
    print(f"H10 separator {sep!r}: {resp['status']}")
    assert resp["status"] in (200, 401)


# --- H11: planted symlinks -----------------------------------------------------------------------
def _get(env: dict[str, Any], path: str) -> Any:
    return env["good"].get(path)


def _no_marker(r: Any) -> None:
    assert MARKER not in r.text
    assert r.status_code != 500, r.text


@pytest.fixture
def report_dir(env):
    d = env["svc"].home / "projects" / env["pid"] / "reports" / env["rid"]
    backup = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
    yield d
    for p in d.iterdir():
        if p.is_symlink() or p.is_file():
            p.unlink()
    for name, data in backup.items():
        (d / name).write_bytes(data)


@pytest.mark.parametrize("name", ["report.md", "report.html", "evidence.json"])
def test_h11a_report_file_symlinked_outside_is_not_served(env, report_dir, name, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text(MARKER)
    (report_dir / name).unlink()
    (report_dir / name).symlink_to(secret)
    r = _get(env, f"/api/projects/{env['pid']}/reports/{env['rid']}/{name}")
    _no_marker(r)
    assert r.status_code in (403, 404, 422), r.status_code


def test_h11b_report_directory_symlinked_outside_is_not_served(env, tmp_path):
    outside = tmp_path / "outside-report"
    outside.mkdir()
    for n in ("report.html", "report.md", "evidence.json"):
        (outside / n).write_text(MARKER)
    link = env["svc"].home / "projects" / env["pid"] / "reports" / "planted"
    link.symlink_to(outside, target_is_directory=True)
    try:
        for n in ("report.html", "report.md", "evidence.json"):
            r = _get(env, f"/api/projects/{env['pid']}/reports/planted/{n}")
            _no_marker(r)
            assert r.status_code in (403, 404, 422), (n, r.status_code)
        _no_marker(_get(env, f"/api/projects/{env['pid']}/reports"))
    finally:
        link.unlink()


def _outside_copy(src: Path, dst: Path) -> list[str]:
    """Copy the report tree ``src`` to ``dst`` with every file's content replaced by MARKER
    (``evidence.json`` keeps its fields so a listing would show the row); returns the
    report-relative file names."""
    names = []
    for f in src.rglob("*"):
        if f.is_file():
            rel = f.relative_to(src)
            out = dst / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            if f.name == "evidence.json":
                ev = json.loads(f.read_bytes())
                ev["marker"] = MARKER
                out.write_text(json.dumps(ev))
            else:
                out.write_text(MARKER)
            names.append(rel.as_posix())
    return names


def test_h11d_reports_directory_symlinked_outside_is_not_served(env, tmp_path):
    proj = env["svc"].home / "projects" / env["pid"]
    real = proj / "reports"
    outside = tmp_path / "outside-reports"
    names = [n.split("/", 1)[1] for n in _outside_copy(real, outside)
             if n.startswith(env["rid"] + "/")]
    aside = proj / "reports-real"
    real.rename(aside)
    real.symlink_to(outside, target_is_directory=True)
    try:
        assert names
        for n in names:
            r = _get(env, f"/api/projects/{env['pid']}/reports/{env['rid']}/{n}")
            _no_marker(r)
            assert r.status_code in (403, 404, 422), (n, r.status_code)
        _no_marker(_get(env, f"/api/projects/{env['pid']}/reports"))
    finally:
        real.unlink()
        aside.rename(real)
    assert _get(env, f"/api/projects/{env['pid']}/reports/{env['rid']}/report.md").status_code == 200


def test_h11e_plots_directory_symlinked_outside_is_not_served(env, tmp_path):
    d = env["svc"].home / "projects" / env["pid"] / "reports" / env["rid"]
    outside = tmp_path / "outside-plots"
    outside.mkdir()
    (outside / "x.svg").write_text(MARKER)
    aside = d / "plots-real"
    had = (d / "plots").exists()
    if had:
        (d / "plots").rename(aside)
    (d / "plots").symlink_to(outside, target_is_directory=True)
    try:
        r = _get(env, f"/api/projects/{env['pid']}/reports/{env['rid']}/plots/x.svg")
        _no_marker(r)
        assert r.status_code in (403, 404, 422), r.status_code
    finally:
        (d / "plots").unlink()
        if had:
            aside.rename(d / "plots")


def test_h11f_swapping_the_report_directory_never_serves_outside_files(env, tmp_path):
    import threading

    reports = env["svc"].home / "projects" / env["pid"] / "reports"
    d, aside = reports / env["rid"], reports / f"{env['rid']}-real"
    inside = (d / "report.md").read_bytes()
    outside = tmp_path / "outside-flip"
    _outside_copy(d, outside)
    stop = threading.Event()

    def flip() -> None:
        while not stop.is_set():
            d.rename(aside)
            d.symlink_to(outside, target_is_directory=True)
            d.unlink()
            aside.rename(d)

    # a server exception is a 500 here, not raised into the test, so every read is counted
    client = TestClient(env["app"], base_url=BASE, raise_server_exceptions=False,
                        headers={"Authorization": f"Bearer {env['tok']}"})
    t = threading.Thread(target=flip, daemon=True)
    t.start()
    seen: dict[int, int] = {}
    bad = wrong = 0
    try:
        for _ in range(2000):
            r = client.get(f"/api/projects/{env['pid']}/reports/{env['rid']}/report.md")
            seen[r.status_code] = seen.get(r.status_code, 0) + 1
            if MARKER in r.text:
                bad += 1
            elif r.status_code == 200:
                wrong += r.content != inside
            elif r.status_code != 404:
                wrong += 1
    finally:
        stop.set()
        t.join(10)
        if d.is_symlink():
            d.unlink()
        if aside.exists():
            aside.rename(d)
    print(f"H11f: 2000 reads during flips: {seen}, outside reads: {bad}, other: {wrong}")
    assert bad == 0
    assert wrong == 0


def test_h11g_report_generation_into_symlinked_reports_is_refused(env, tmp_path):
    proj = env["svc"].home / "projects" / env["pid"]
    outside = tmp_path / "outside-gen"
    outside.mkdir()
    aside = proj / "reports-real"
    (proj / "reports").rename(aside)
    (proj / "reports").symlink_to(outside, target_is_directory=True)
    try:
        with pytest.raises(Exception):  # noqa: B017 - any refusal
            env["svc"].generate_report(env["pid"], by=env["svc"].local_session("alice"))
        assert list(outside.rglob("*")) == []
    finally:
        (proj / "reports").unlink()
        aside.rename(proj / "reports")


def test_h11c_project_directory_symlinked_outside_home_is_not_served(env, tmp_path):
    other = AeroForgeService(tmp_path / "other-home", plugins=TP.plugins())
    me = other.local_session("bob")
    model = TP.model_dict()
    model["meta"]["name"] = MARKER
    info = other.create_project("Outside", model=model, by=me)
    outside_dir = other.home / "projects" / info["id"]
    link = env["svc"].home / "projects" / "planted-proj"
    link.symlink_to(outside_dir, target_is_directory=True)
    try:
        for path in ("/api/projects/planted-proj", "/api/projects/planted-proj/model",
                     "/api/projects/planted-proj/revisions"):
            r = _get(env, path)
            _no_marker(r)
            assert r.status_code in (403, 404, 422), (path, r.status_code)
        _no_marker(_get(env, "/api/projects"))
    finally:
        link.unlink()


# --- H12: malformed ids --------------------------------------------------------------------------
@pytest.mark.parametrize("pid", ["%2e%2e", "..%2f..%2fetc", "a%00b", "ｄｅｍｏ", "a" * 65, "DEMO",
                                 ".", "-demo", "_demo", "demo%2f..%2f..", "%c0%ae%c0%ae"])
def test_h12_malformed_project_ids(env, pid):
    """Raw ASGI paths (no client-side normalisation, like ``curl --path-as-is``)."""
    auth = [("host", f"127.0.0.1:{P}"), ("authorization", f"Bearer {env['tok']}")]
    for suffix in ("", "/model", "/revisions", "/reports"):
        r = asgi(env["app"], "GET", f"/api/projects/{pid}{suffix}", auth)
        assert r["status"] in (400, 404, 422), (pid, suffix, r["status"])


@pytest.mark.parametrize("name", ["..%2f..%2fproject.json", "%2e%2e/%2e%2e/project.json",
                                  "plots/..%2f..%2fevidence.json", "plots/%2e%2e/report.md",
                                  "REPORT.HTML", "report.html%00.svg", "plots/x.svg/.."])
def test_h12_malformed_report_file_names(env, name):
    auth = [("host", f"127.0.0.1:{P}"), ("authorization", f"Bearer {env['tok']}")]
    r = asgi(env["app"], "GET", f"/api/projects/{env['pid']}/reports/{env['rid']}/{name}", auth)
    assert r["status"] in (400, 404, 422), (name, r["status"])
    assert b"OUTSIDE" not in r["body"]


# --- H1 / H4: live server, raw sockets -----------------------------------------------------------
def _recv_until_closed_or(sock: socket.socket, need: int, timeout: float = 5.0) -> bytes:
    sock.settimeout(timeout)
    buf = b""
    end = time.monotonic() + timeout
    while len(buf) < need and time.monotonic() < end:
        try:
            chunk = sock.recv(65536)
        except TimeoutError:
            break
        if not chunk:
            break
        buf += chunk
    return buf


def _status(raw: bytes) -> int:
    return int(raw.split(b"\r\n", 1)[0].split()[1])


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("live")
    port = free_port()
    state = tmp / "state"
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    env["AEROFORGE_STATE_DIR"] = str(state)
    proc = start_server("--port", port, "--home", tmp / "home", "--state-dir", state,
                        "--no-serve-ui", stdout=__import__("subprocess").PIPE,
                        stderr=__import__("subprocess").DEVNULL, text=True, env=env)
    try:
        deadline = time.monotonic() + 60
        tok_file = state / "server" / f"api-token-{port}"
        while time.monotonic() < deadline and not tok_file.exists():
            assert proc.poll() is None, "server exited"
            time.sleep(0.1)
        while time.monotonic() < deadline:  # serving, not only the token written
            try:
                if _status(_raw(port, (f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                                       "Connection: close\r\n\r\n").encode())) == 200:
                    break
            except (OSError, IndexError, ValueError):
                pass
            time.sleep(0.2)
        yield {"port": port, "token": tok_file.read_text().strip()}
    finally:
        stop_server(proc)


def _raw(port: int, data: bytes, need: int = 1, timeout: float = 5.0) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
        s.sendall(data)
        return _recv_until_closed_or(s, need, timeout)


def test_h1_live_missing_and_repeated_host_are_400(live):
    port = live["port"]
    no_host = _raw(port, b"GET /api/health HTTP/1.1\r\nConnection: close\r\n\r\n")
    assert _status(no_host) == 400
    two = _raw(port, (f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                      f"Host: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n").encode())
    assert _status(two) == 400


@pytest.mark.parametrize("path", ["/api/health", "/openapi.json", "/api/projects"])
def test_h4_live_head_response_has_no_content(live, path):
    port, tok = live["port"], live["token"]
    req = (f"HEAD {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {tok}\r\n\r\n"
           f"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n")
    raw = _raw(port, req.encode(), need=1 << 20, timeout=20.0)
    head, _, rest = raw.partition(b"\r\n\r\n")
    status = _status(head)
    print(f"H4 HEAD {path}: {status}")
    # whatever the status, the next bytes on the connection must be the pipelined response
    assert rest.startswith(b"HTTP/1.1 "), rest[:80]
