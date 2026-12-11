#!/usr/bin/env python3
"""Verifier's own end-to-end run of the component manager (T23, PR #38).

Independent of ``validation/scripts/components_e2e.py``: own case inputs, own request and
connection capture, and an OS-level network refusal (macOS ``sandbox-exec``) for the offline
import in addition to a PEP 578 audit hook.

Input: a release directory made with ``make_index.py --test`` and signed by ``sign_test.py``
(throwaway key; ``test-trust-root.json`` inside). It is served over HTTPS on 127.0.0.1 with a
throwaway CA. Writes a JSON report (``--out``); exit 0 only if every step passed.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "python"), str(ROOT / "tests")]

CONNECTIONS: list[list[str]] = []


def _audit(event: str, args: tuple[Any, ...]) -> None:
    if event == "socket.connect":
        CONNECTIONS.append([event, repr(args[1])])
    elif event == "socket.getaddrinfo":
        CONNECTIONS.append([event, repr(args[:2])])


sys.addaudithook(_audit)

from aeroforge.components import ComponentManager, find_executable  # noqa: E402
from aeroforge.components.bundle import export_bundle  # noqa: E402
from components_helpers import HttpsServer, ThrowawayCA, snapshot  # noqa: E402

XFOIL_IN = "NACA 2412\nOPER\nVISC 1e6\nALFA 4\n\nQUIT\n"
# Rectangular wing, AR 10: span 2.0 (two 1.0 halves by YDUPLICATE), chord 0.2, Sref 0.4.
AVL_FILE = textwrap.dedent("""\
    AR10 rectangular wing (verifier input)
    0.0
    0 0 0.0
    0.4 0.2 2.0
    0.0 0.0 0.0
    SURFACE
    Wing
    8 1.0 12 1.0
    YDUPLICATE
    0.0
    SECTION
    0.0 0.0 0.0 0.2 0.0
    SECTION
    0.0 1.0 0.0 0.2 0.0
    """)
AVL_IN = "LOAD wing.avl\nOPER\nA A 4\nX\n\n\nQUIT\n"

OFFLINE = textwrap.dedent("""
    import json, subprocess, sys
    events = []
    def hook(event, args):
        if event.startswith("socket.") or event in ("urllib.Request",):
            events.append([event, repr(args)[:160]])
    sys.addaudithook(hook)
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    from aeroforge.components import ComponentManager, find_executable
    from aeroforge.components.bundle import import_bundle
    m = ComponentManager(sys.argv[3], trust_root=sys.argv[4])
    rep = import_bundle(m, sys.argv[5])
    ver = [r.as_dict() for r in m.verify()]
    exe = find_executable("xfoil", manager=m)
    out = subprocess.run([str(exe)], input=sys.argv[6], capture_output=True, text=True,
                         cwd=sys.argv[7], timeout=60).stdout
    cl = [l.strip() for l in out.splitlines() if "CL =" in l]
    # a deliberate connection attempt proves that the sandbox refuses the network
    import socket
    probe = "connected"
    try:
        s = socket.create_connection(("127.0.0.1", int(sys.argv[8])), timeout=2)
        s.close()
    except OSError as e:
        probe = f"refused: {type(e).__name__}: {e}"
    print(json.dumps({"installed": rep["installed"], "skipped": rep["skipped"], "verify": ver,
                      "xfoil": cl[-1] if cl else None, "probe": probe,
                      "events": [e for e in events if e[0] != "socket.__new__"]}))
""")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("release", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    rel = args.release.resolve()
    trust = rel / "test-trust-root.json"
    rep: dict[str, Any] = {"release": str(rel.relative_to(ROOT)), "steps": [], "ok": True}

    def step(name: str, ok: bool = True, **kw: Any) -> None:
        rep["steps"].append({"step": name, "ok": ok, **kw})
        print(f"[{'ok' if ok else 'FAIL'}] {name}: {kw}", flush=True)
        rep["ok"] &= ok

    with tempfile.TemporaryDirectory(prefix="af-verify-e2e-") as td:
        t = Path(td)
        ca = ThrowawayCA(t / "ca")
        store = t / "store"
        with HttpsServer(rel, ca) as srv:
            port = srv.server_address[1]
            m = ComponentManager(store, trust_root=trust, ssl_context=ca.client_context())
            m.add_source("verify", srv.url + "index.json")
            chk = m.check_updates()
            step("update check (opt-out default)", chk["checked"], reason=chk["reason"])
            for cid in ("xfoil", "avl", "aeroforge-benchmarks"):
                t0 = time.monotonic()
                rec = m.install(cid)
                step(f"install {cid}", True, seconds=round(time.monotonic() - t0, 2),
                     artifact=rec["artifact"]["name"], sha256=rec["artifact"]["sha256"],
                     files=rec["tree"]["files"], bytes=rec["tree"]["bytes"],
                     trust_root=rec["trust_root"])
            for v in m.verify():
                step(f"verify {v.id}", v.status == "ok", details=v.details)
            # real runs, by absolute path from the store, with an empty PATH
            runs = {}
            for cid, stdin, files, key in (("xfoil", XFOIL_IN, {}, "CL ="),
                                           ("avl", AVL_IN, {"wing.avl": AVL_FILE}, "CLtot =")):
                exe = find_executable(cid, manager=m)
                wd = t / f"run-{cid}"
                wd.mkdir()
                for n, text in files.items():
                    (wd / n).write_text(text)
                p = subprocess.run([str(exe)], input=stdin, capture_output=True, text=True, cwd=wd,
                                   timeout=60, env={"PATH": "", "DISPLAY": ""}, check=False)
                lines = [ln.strip() for ln in p.stdout.splitlines() if key in ln]
                runs[cid] = p.stdout
                step(f"run {cid}", bool(lines) and exe.is_relative_to(store), exe=str(exe.relative_to(store)),
                     first=lines[0] if lines else None, last=lines[-1] if lines else None,
                     n_result_lines=len(lines))
            # XFOIL prints CL after every viscous Newton iteration; the converged value is the
            # last one, and the final rms must be small.
            cls = re.findall(r"CL =\s+([-0-9.]+)", runs["xfoil"])
            rms = [float(x) for x in re.findall(r"rms:\s+([-0-9.E+]+)", runs["xfoil"])]
            converged = bool(rms) and rms[-1] < 1e-4
            step("XFOIL viscous solution converged", converged, iterations=len(rms),
                 final_rms=rms[-1] if rms else None, cl_per_iteration=cls)
            rep["xfoil_converged_cl"] = cls[-1] if cls else None
            step("XFOIL: implementer's 0.7606 is the converged CL", bool(cls) and cls[-1] == "0.7606",
                 converged_cl=cls[-1] if cls else None, first_iteration_cl=cls[0] if cls else None)
            cltot = re.findall(r"CLtot =\s+([-0-9.]+)", runs["avl"])
            step("AVL CLtot equals the implementer's 0.33720", bool(cltot) and set(cltot) == {"0.33720"},
                 measured=cltot)
            bundle = t / "verify.tar"
            t0 = time.monotonic()
            info = export_bundle(m, bundle, ["xfoil", "avl", "aeroforge-benchmarks"])
            step("export-bundle", True, seconds=round(time.monotonic() - t0, 2),
                 bytes=bundle.stat().st_size, artifacts=sorted({c["artifact"] for c in info["contents"]}))
            rep["requests"] = [{"path": r["path"], "headers": r["headers"]} for r in srv.requests]
        rep["connections_online_phase"] = list(CONNECTIONS)
        # offline import in a separate process: OS-level network denial + audit hook
        wd = t / "run-offline"
        wd.mkdir()
        sandbox = shutil.which("sandbox-exec")
        cmd = [sys.executable, "-c", OFFLINE, str(ROOT / "python"), str(ROOT / "tests"),
               str(t / "store-offline"), str(trust), str(bundle), XFOIL_IN, str(wd), str(port)]
        if sandbox:
            cmd = [sandbox, "-p", "(version 1)(allow default)(deny network*)", *cmd]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if p.returncode != 0:
            step("offline import", False, stderr=p.stderr[-2000:])
        else:
            off = json.loads(p.stdout.strip().splitlines()[-1])
            step("offline import (sandbox-exec deny network*)" if sandbox else "offline import",
                 sorted(off["installed"]) == ["aeroforge-benchmarks 0.1.0 (rev 1)", "avl 3.52.0 (rev 1)",
                                              "xfoil 6.99.0 (rev 1)"],
                 installed=off["installed"], skipped=off["skipped"])
            step("offline verify", all(v["status"] == "ok" for v in off["verify"]),
                 statuses={v["id"]: v["status"] for v in off["verify"]})
            step("offline XFOIL run gives the online converged CL",
                 bool(off["xfoil"]) and off["xfoil"].endswith(str(rep["xfoil_converged_cl"])),
                 result=off["xfoil"])
            only_probe = [e for e in off["events"] if not e[1].endswith(f"{port}))") and
                          f"'127.0.0.1', {port}" not in e[1]]
            step("no socket activity during offline import except the deliberate probe",
                 only_probe == [], events=off["events"])
            step("sandbox refuses the deliberate connection", off["probe"].startswith("refused"),
                 probe=off["probe"])
        # remove everything; nothing left
        for r in list(m.installed()):
            m.remove(r["id"], force=True)
        left = [k for k in snapshot(store) if k.startswith(("installed/", "objects/", "txn/", "trash/"))]
        step("remove all, no residue", not left, leftovers=left[:5])
    hosts = {c[1] for c in rep["connections_online_phase"]}
    step("every connection went to 127.0.0.1", all("127.0.0.1" in h for h in hosts), destinations=sorted(hosts))
    args.out.write_text(json.dumps(rep, indent=1, default=str) + "\n")
    print(f"wrote {args.out}; ok={rep['ok']}")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
