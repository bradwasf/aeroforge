"""Verifier, round 2 (report §3.1 D): the exact update requests of the real test build.

Same opt-in and rig as ``tests/verify_desktop_live.py`` (``AEROFORGE_VERIFY_DESKTOP_WORK``, a
kept lifecycle work directory, macOS, ``slow``). The round-1 test checks headers against an
allowed *set*; this one pins the exact header names and values of every request, the empty
body, and that the manifest client (fetched by the shell since DV-11) sends the same headers as
the plugin's download. The recorded requests are written to ``$AEROFORGE_VERIFY_EVIDENCE`` (a
JSON file) when that variable is set.
"""

from __future__ import annotations

import json
import os
import shutil

from verify_desktop_live import WORK, pytestmark, rig  # noqa: F401  (fixture and opt-in)

assert WORK is None or os.path.isdir(WORK)


def test_d_exact_headers_and_no_body_on_every_update_request(rig):  # noqa: F811
    LT, env, https = rig["LT"], rig["env"], rig["https"]
    good = rig["publish"]("exact", rig["manifest"]("0.0.2"))
    shutil.rmtree(env.data, ignore_errors=True)
    env.data.mkdir(parents=True)
    (env.data / "desktop-settings.json").write_text(json.dumps(
        {"schema_version": 1, "auto_check": "off", "channel": "stable", "last_check_unix": None}))
    https.requests.clear()
    r = env.run_mode("check", good, timeout=300)
    assert LT.ev(r["events"], "check")["data"] == {"found": "0.0.2"}
    reqs = [{"path": q["path"], "headers": {k.lower(): v for k, v in q["headers"].items()}}
            for q in https.requests]
    if os.environ.get("AEROFORGE_VERIFY_EVIDENCE"):
        with open(os.environ["AEROFORGE_VERIFY_EVIDENCE"], "w") as f:
            json.dump(reqs, f, indent=2)
    assert [q["path"] for q in reqs] == ["/exact/latest.json", "/art/a.tar.gz"], reqs
    host = f"127.0.0.1:{https.port}"
    manifest, artifact = reqs[0]["headers"], reqs[1]["headers"]
    assert manifest == {"host": host, "accept": "application/json",
                        "user-agent": "tauri-plugin-updater/2.14.1"}, manifest
    assert set(artifact) == {"host", "accept", "user-agent"}, artifact
    assert artifact["accept"] == "application/octet-stream" and artifact["host"] == host
    assert artifact["user-agent"] == manifest["user-agent"]
    assert all("?" not in q["path"] and "content-length" not in q["headers"] for q in reqs)
