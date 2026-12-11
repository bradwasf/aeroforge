"""Independent verification (T09 / PR #31): the HTTP app with every optional package blocked.

The implementer's test (tests/test_execution.py) needs httpx for FastAPI's TestClient, so it
cannot block the ``ai`` extra. This one drives the ASGI app directly (no httpx) in a fresh
interpreter whose meta-path finder refuses httpx, mcp, mcp_types, matplotlib, pyarrow,
aerosandbox, neuralfoil and casadi, then checks none of them was imported.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = ("httpx", "mcp", "mcp_types", "matplotlib", "pyarrow", "aerosandbox", "neuralfoil",
           "casadi", "openai", "anthropic", "requests")

SCRIPT = textwrap.dedent(
    """
    import asyncio, importlib.abc, json, sys
    BLOCKED = set({blocked!r})

    class Block(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in BLOCKED:
                raise ModuleNotFoundError(f"blocked: {{name}}", name=name)
            return None

    sys.meta_path.insert(0, Block())
    sys.path[:0] = [{tests!r}]
    import service_toy_plugins as TP
    from aeroforge.server.app import create_app
    from aeroforge.service import AeroForgeService

    def call(app, method, path, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        hdrs = [(b"host", b"127.0.0.1:47610"),
                (b"authorization", ("Bearer " + app.state.api_token).encode())]
        if body is not None:
            hdrs.append((b"content-type", b"application/json"))
        path, _, qs = path.partition("?")
        scope = {{"type": "http", "asgi": {{"version": "3.0"}}, "http_version": "1.1",
                  "method": method, "scheme": "http", "path": path, "raw_path": path.encode(),
                  "query_string": qs.encode(), "root_path": "", "headers": hdrs,
                  "client": ("127.0.0.1", 5), "server": ("127.0.0.1", 47610)}}
        out = {{"body": b""}}
        sent = [False]

        async def receive():
            if sent[0]:
                await asyncio.sleep(3600)
            sent[0] = True
            return {{"type": "http.request", "body": raw, "more_body": False}}

        async def send(m):
            if m["type"] == "http.response.start":
                out["status"] = m["status"]
            elif m["type"] == "http.response.body":
                out["body"] += m.get("body", b"")

        asyncio.run(app(scope, receive, send))
        return out["status"], out["body"]

    app = create_app(AeroForgeService({home!r}))  # default plugin discovery
    for p in ("/api/health", "/api/solvers", "/api/node-types", "/api/settings", "/api/assistant"):
        s, b = call(app, "GET", p)
        assert s == 200, (p, s, b)
    s, b = call(app, "POST", "/api/assistant/chat", {{"message": "x"}})
    assert s == 200 and json.loads(b.splitlines()[0])["reason"] == "no_provider", (s, b)

    svc = AeroForgeService({home!r} + "2", plugins=TP.plugins())
    app = create_app(svc, session=svc.local_session("alice"))
    s, b = call(app, "POST", "/api/projects", {{"name": "Base", "model": TP.model_dict(),
                                               "template": "toy-fixed-wing"}})
    assert s == 201, b
    s, b = call(app, "POST", "/api/projects/base/runs", {{}})
    assert s == 202, b
    assert svc.wait_run(json.loads(b)["id"], 60)["state"] == "completed"
    s, b = call(app, "POST", "/api/projects/base/reports", {{}})
    assert s == 202, b
    rep = svc.wait_run(json.loads(b)["id"], 60)
    assert rep["state"] == "completed", rep
    s, b = call(app, "GET", "/api/projects/base/export/results?format=parquet")
    assert s == 503, (s, b)
    loaded = sorted(m for m in sys.modules if m.split(".")[0] in BLOCKED)
    assert not loaded, loaded
    print("BLOCKED-OK")
    """
)


def test_server_works_with_all_optional_packages_blocked(tmp_path):
    code = SCRIPT.format(blocked=BLOCKED, tests=str(ROOT / "tests"), home=str(tmp_path / "h"))
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    (tmp_path / "no-agents").mkdir()
    env["AEROFORGE_AGENT_PATH"] = str(tmp_path / "no-agents")  # never the developer's CLIs
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       timeout=180, env=env, cwd=tmp_path)
    assert r.returncode == 0 and "BLOCKED-OK" in r.stdout, r.stdout + r.stderr


def test_the_blocker_actually_blocks(tmp_path):
    """Control: the same finder makes ``import httpx`` fail (so the test above is real)."""
    code = textwrap.dedent(f"""
        import importlib.abc, sys
        class Block(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] in {BLOCKED!r}:
                    raise ModuleNotFoundError(name, name=name)
        sys.meta_path.insert(0, Block())
        try:
            import httpx
        except ModuleNotFoundError:
            print("blocked")
    """)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                       cwd=tmp_path)
    assert r.stdout.strip() == "blocked", r.stderr
