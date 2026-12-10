"""Verifier Linux check (T23 verification, verify/component-manager).

Runs *inside* a throwaway Linux arm64 container and prints one JSON object on stdout. It exercises
the real CLI (exit codes), the platform gate, install of xfoil and avl from a locally served test
release, `verify`, and converged XFOIL/AVL runs with an empty PATH.

Expected container layout (all read-only except /tmp):
  /tmp/v       copy of this worktree's `python/` and `tests/` (components_helpers.py)
  /tmp/deps    `pip install --target` of the runtime deps (cryptography, installer)
  /rel         signed test release + test-trust-root.json (build_solver.py / make_index.py --test)
  /w/wing.avl  the AVL case used by validation/scripts/components_e2e.py

Equivalent invocation for validation/reports/components-verification-linux.json (the actual runs
mounted the worktree at /src and copied python/ and tests/ to /tmp/v; containers are --rm):
  docker run --rm -v "$PWD/.tools/components-build/rel-verify:/rel:ro" -v <case>:/w:ro \
      -v <prepared /tmp/v>:/tmp/v:ro <image> sh -c 'pip install -q --target /tmp/deps \
      cryptography installer && python3 /tmp/v/verify_components_linux.py'
with <image> = python:3.13-slim-bookworm (glibc 2.36: below the 2.38 floor, expect exit 3 and no artifact
requests) and python:3.13-slim (glibc 2.41: expect install + runs). The HTTPS server binds
127.0.0.1 inside the container; the CA and keys are throwaway and live in a temp directory.
"""
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path[:0] = ["/tmp/v/python", "/tmp/v/tests"]
from components_helpers import HttpsServer, ThrowawayCA  # noqa: E402

out = {"libc": platform.libc_ver(), "machine": platform.machine()}
td = Path(tempfile.mkdtemp())
ca = ThrowawayCA(td / "ca")
env = {**os.environ, "SSL_CERT_FILE": str(ca.ca_pem), "PYTHONPATH": "/tmp/deps:/tmp/v/python"}


def cli(*a):
    p = subprocess.run([sys.executable, "-m", "aeroforge.components", *a, "--root", str(td / "s"),
                        "--trust-root", "/rel/test-trust-root.json"],
                       capture_output=True, text=True, env=env)
    return p.returncode, p.stdout, p.stderr


with HttpsServer(Path("/rel"), ca) as srv:
    print(cli("sources", "add", "verify", srv.url + "index.json")[0], file=sys.stderr)
    rc, so, se = cli("sources", "refresh")
    out["refresh"] = [rc, so.strip()]
    n0 = len(srv.requests)
    rc, so, se = cli("install", "xfoil")
    out["install_xfoil"] = {"exit": rc, "stderr": se.strip()[-900:]}
    out["artifact_requests_during_install"] = [r["path"] for r in srv.requests[n0:]]
    if rc == 0:
        cli("install", "avl")
        rc, so, se = cli("verify")
        out["verify"] = [rc, so.strip()]
        sys.path.insert(0, "/tmp/deps")
        from aeroforge.components import ComponentManager, find_executable
        m = ComponentManager(td / "s", trust_root="/rel/test-trust-root.json")
        x = find_executable("xfoil", manager=m)
        o = subprocess.run([str(x)], input="NACA 2412\nOPER\nVISC 1e6\nALFA 4\n\nQUIT\n",
                           capture_output=True, text=True, cwd=td,
                           env={"PATH": "", "DISPLAY": ""}).stdout
        # every Newton iteration prints "CL =": keep all of them, the converged one is the last
        out["xfoil_cl_per_iteration"] = re.findall(r"CL =\s+([-0-9.]+)", o)
        out["xfoil_rms"] = re.findall(r"rms:\s+(\S+)", o)[-1:]
        (td / "wing.avl").write_text(Path("/w/wing.avl").read_text())
        a = find_executable("avl", manager=m)
        o = subprocess.run([str(a)], input="LOAD wing.avl\nOPER\nA A 4\nX\n\n\nQUIT\n",
                           capture_output=True, text=True, cwd=td,
                           env={"PATH": "", "DISPLAY": ""}).stdout
        out["avl_cltot"] = re.findall(r"CLtot =\s+([-0-9.]+)", o)
print(json.dumps(out, indent=1))
