#!/usr/bin/env python3
"""End-to-end check of the real component catalogue (T23; validation/reports/components.md).

Input: a release directory made by ``scripts/components/make_index.py`` and signed by
``scripts/components/sign_test.py`` (throwaway key). The directory is served over HTTPS on
127.0.0.1 with a throwaway CA (tests/components_helpers.py), and a fresh store is driven through
the production ``ComponentManager``:

1. refresh + install every installable component (timed), ``verify`` with smoke tests;
2. run XFOIL and AVL through ``find_executable`` on a small real case, and NeuralFoil through
   ``activate_python`` in a child interpreter;
3. ``export-bundle`` (host platform), then in a second, empty store with the server stopped and
   socket connections refused: ``import-bundle`` + ``verify``;
4. remove everything and check that no installed tree, record or transaction is left.

Writes a JSON summary (``--out``). Exit 0 only if every step succeeded.
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tests"))

sys.path.insert(0, str(ROOT / "scripts" / "components"))
try:
    import aeroforge  # noqa: F401
except ImportError:
    # The compiled core in the checkout was built for another platform (the Linux container run
    # mounts the macOS checkout read-only). The component library is pure Python and never uses
    # the core, so load the package without its __init__.
    import types

    _pkg = types.ModuleType("aeroforge")
    _pkg.__path__ = [str(ROOT / "python" / "aeroforge")]
    sys.modules["aeroforge"] = _pkg
from _common import runtime_python  # noqa: E402
from aeroforge.components import ComponentManager, find_executable  # noqa: E402
from aeroforge.components.bundle import export_bundle, import_bundle  # noqa: E402
from components_helpers import HttpsServer, ThrowawayCA, snapshot  # noqa: E402

XFOIL_CASE = "NACA 2412\nOPER\nVISC 1e6\nALFA 4\n\nQUIT\n"
AVL_CASE_FILE = """Plain wing
0.0
0 0 0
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
"""
AVL_CMDS = "LOAD wing.avl\nOPER\nA A 4\nX\n\n\nQUIT\n"


def parse_result(cid: str, out: str) -> tuple[str, dict[str, Any]]:
    """The solver's final result line (VC-14).

    XFOIL prints ``a = ... CL = ...`` after every Newton iteration of the viscous solution; the
    result is the line after the last iteration, and only if the iteration converged (no
    "Convergence failed", final rms below 1e-4). The first ``CL =`` line is iteration 1.
    AVL prints ``CLtot =`` once per executed case; the case list has one.
    """
    lines = [ln.strip() for ln in out.splitlines()]
    if cid == "xfoil":
        rms = [float(m.group(1)) for ln in lines if (m := re.match(r"\d+\s+rms:\s*(\S+)", ln))]
        cls = [ln for ln in lines if re.search(r"\bCL =", ln)]
        converged = bool(rms) and rms[-1] < 1e-4 and "Convergence failed" not in out
        return (cls[-1] if cls else ""), {"iterations": len(rms), "final_rms": rms[-1] if rms else None,
                                          "converged": converged, "cl_lines": len(cls)}
    cls = [ln for ln in lines if "CLtot =" in ln]
    return (cls[-1] if cls else ""), {"cltot_lines": len(cls), "converged": len(cls) == 1}


def _du(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("release", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    rel: Path = args.release.resolve()
    trust = rel / "test-trust-root.json"
    # relative to the repository when inside it: reports carry no host paths
    shown = rel.resolve().relative_to(ROOT).as_posix() if rel.resolve().is_relative_to(ROOT) else str(rel)
    res: dict[str, Any] = {"release": shown, "steps": [], "ok": True}

    def step(name: str, **kw: Any) -> None:
        res["steps"].append({"step": name, **kw})
        print(f"[{'ok' if kw.get('ok', True) else 'FAIL'}] {name}: "
              + ", ".join(f"{k}={v}" for k, v in kw.items() if k != "ok"), flush=True)
        if not kw.get("ok", True):
            res["ok"] = False

    with tempfile.TemporaryDirectory(prefix="af-e2e-") as td:
        td_p = Path(td)
        ca = ThrowawayCA(td_p / "ca")
        store = td_p / "store"
        srv = HttpsServer(rel, ca).__enter__()
        m = ComponentManager(store, trust_root=trust, ssl_context=ca.client_context())
        m.add_source("e2e", srv.url + "index.json")
        m.refresh()
        avail = [(mm.id, str(mm.version)) for _, mm in m.available()]
        step("refresh", components=avail)
        for cid, _ in avail:
            _, mm = m.find_manifest(cid)
            if m.select_artifact(mm, raise_error=False) is None:
                step(f"install {cid}", skipped=f"no artifact for {m.host.tag} (guided path)")
                continue
            t0 = time.monotonic()
            try:
                rec = m.install(cid)
                step(f"install {cid}", seconds=round(time.monotonic() - t0, 2),
                     ref=f"{rec['version']}+{rec['revision']}", artifact=rec["artifact"]["name"],
                     download_bytes=rec["artifact"]["size"], installed_bytes=rec["tree"]["bytes"],
                     installed_files=rec["tree"]["files"])
            except Exception as e:
                step(f"install {cid}", ok=False, error=f"{type(e).__name__}: {e}")
        res["downloaded_requests"] = len(srv.requests)
        # sizes on disk after install
        res["store_bytes_after_install"] = _du(store)
        res["objects"] = {p.name: _du(p) for p in (store / "objects" / "sha256").iterdir()} \
            if (store / "objects" / "sha256").is_dir() else {}
        res["artifact_cache_bytes"] = _du(store / "artifacts")
        for v in m.verify():
            step(f"verify {v.id}", ok=v.status == "ok", details=v.details)

        # Real use through the public API.
        for cid, stdin, files in (("xfoil", XFOIL_CASE, {}), ("avl", AVL_CMDS, {"wing.avl": AVL_CASE_FILE})):
            try:
                exe = find_executable(cid, manager=m)
                wd = td_p / f"run-{cid}"
                wd.mkdir()
                for n, text in files.items():
                    (wd / n).write_text(text)
                t0 = time.monotonic()
                p = subprocess.run([str(exe)], input=stdin, capture_output=True, text=True, cwd=wd,
                                   timeout=60, env={"PATH": "/usr/bin:/bin", "DISPLAY": ""}, check=False)
                line, extra = parse_result(cid, p.stdout)
                step(f"run {cid}", ok=bool(line) and extra.get("converged", True),
                     exe=str(exe.relative_to(store)), seconds=round(time.monotonic() - t0, 2),
                     result=line[:120], **extra)
            except Exception as e:
                step(f"run {cid}", ok=False, error=f"{type(e).__name__}: {e}")
        if any(r["id"] == "neuralfoil" for r in m.installed()):
            code = ("import sys; from aeroforge.components import activate_python, ComponentManager; "
                    f"m = ComponentManager({str(store)!r}, trust_root={str(trust)!r}); activate_python('neuralfoil', manager=m); "
                    "import aerosandbox as asb, neuralfoil; a = asb.Airfoil('naca2412').get_aero_from_neuralfoil(alpha=5.0, Re=1e6); "
                    "print(neuralfoil.__file__); print('CL=%.4f' % float(a['CL'][0]))")
            rt_py = runtime_python(td_p / "runtime")
            p = subprocess.run([str(rt_py), "-c", code], capture_output=True, text=True, timeout=600,
                               env={"PATH": "/usr/bin:/bin", "HOME": td, "MPLCONFIGDIR": td,
                                    "PYTHONPATH": str(ROOT / "python")}, check=False)
            lines = p.stdout.strip().splitlines()
            step("run neuralfoil", ok=p.returncode == 0 and str(store) in (lines[0] if lines else ""),
                 result=lines[-1] if lines else p.stderr[-400:], imported_from_store=bool(lines and str(store) in lines[0]))

        # Offline bundle round trip.
        bundle = td_p / "catalogue.afbundle"
        t0 = time.monotonic()
        # export fetches the toolchain source, which install does not cache
        ids = [r["id"] for r in m.installed()]
        info = export_bundle(m, bundle, ids)
        srv.__exit__(None, None, None)
        step("export-bundle", seconds=round(time.monotonic() - t0, 2), bytes=bundle.stat().st_size,
             contents=[c["artifact"] for c in info.get("contents", [])])

        real_connect = socket.socket.connect

        def refuse(self: socket.socket, address: Any) -> None:
            raise OSError(f"network disabled for the offline check ({address})")

        socket.socket.connect = refuse  # type: ignore[method-assign]
        try:
            store2 = td_p / "store-offline"
            m2 = ComponentManager(store2, trust_root=trust)
            t0 = time.monotonic()
            out = import_bundle(m2, bundle)
            step("import-bundle offline", seconds=round(time.monotonic() - t0, 2),
                 installed=[r["id"] for r in m2.installed()], skipped=out.get("skipped"))
            for v in m2.verify():
                step(f"verify offline {v.id}", ok=v.status == "ok", details=v.details)
        finally:
            socket.socket.connect = real_connect  # type: ignore[method-assign]

        # Removal leaves no residue.
        for mgr, st in ((m, store), (m2, store2)):
            for r in list(mgr.installed()):
                mgr.remove(r["id"], force=True)
            left = [k for k in snapshot(st) if k.startswith(("installed/", "objects/", "txn/", "trash/"))]
            step(f"remove all ({st.name})", ok=not left, leftovers=left[:5])
    args.out.write_text(json.dumps(res, indent=1, default=str) + "\n")
    print(f"wrote {args.out}; ok={res['ok']}")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
