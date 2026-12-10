"""Desktop runtime content policy (docs/design/desktop-updater.md §3.12, T22 resolution 6).

The desktop installers strip AeroSandbox's bundled UIUC airfoil coordinates
(``aerosandbox/geometry/airfoil/airfoil_database``; no licence, needs-review). That is only
acceptable if no AeroForge code path reads them. Expectations, fixed before running:

R1 No AeroForge source refers to the database or AeroSandbox's UIUC loader.
R2 Importing every AeroForge module, discovering plugins and starting the service (node
   types, templates, solvers listed) opens no file in that directory (checked with a Python
   audit hook on ``open``, in a subprocess, with AeroSandbox installed when available).
R3 ``build_runtime.strip_package_data`` removes exactly the listed directory and its RECORD
   lines and reports the modification (package, version, licence, file count).
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FORBIDDEN = ("airfoil_database", "get_UIUC_coordinates", "_asb_root")


def _load_build_runtime():
    spec = importlib.util.spec_from_file_location(
        "build_runtime", REPO / "desktop" / "scripts" / "build_runtime.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_r1_no_source_reference_to_the_uiuc_database():
    hits = []
    for p in (REPO / "python" / "aeroforge").rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        hits += [f"{p.relative_to(REPO)}: {w}" for w in FORBIDDEN if w in text]
    assert hits == []


PROBE = r"""
import json, pkgutil, importlib, sys, tempfile
opened = []
def hook(event, args):
    if event == "open" and args and isinstance(args[0], (str, bytes)):
        p = args[0].decode() if isinstance(args[0], bytes) else args[0]
        if "airfoil_database" in p:
            opened.append(p)
sys.addaudithook(hook)
import aeroforge
skipped = []
for m in pkgutil.walk_packages(aeroforge.__path__, "aeroforge."):
    try:
        importlib.import_module(m.name)
    except Exception as e:  # optional extras not installed here
        skipped.append(f"{m.name}: {type(e).__name__}")
from aeroforge.service import AeroForgeService
svc = AeroForgeService(tempfile.mkdtemp())
svc.list_node_types(); svc.list_templates(); svc.list_solvers()
try:
    import aerosandbox  # noqa: F401
    asb = True
except ImportError:
    asb = False
print(json.dumps({"opened": opened, "skipped": skipped, "aerosandbox": asb}))
"""


def test_r2_no_code_path_opens_the_uiuc_database(tmp_path):
    out = subprocess.run([sys.executable, "-c", PROBE], capture_output=True, text=True,
                         cwd=tmp_path, timeout=300)
    assert out.returncode == 0, out.stderr[-2000:]
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["opened"] == []
    if not res["aerosandbox"]:
        pytest.skip("aerosandbox not installed: R2 ran without it (reported, not silent)")


def test_r3_strip_removes_only_the_listed_directory(tmp_path):
    br = _load_build_runtime()
    site = tmp_path / "site-packages"
    db = site / "aerosandbox" / "geometry" / "airfoil" / "airfoil_database"
    db.mkdir(parents=True)
    (db / "s1223.dat").write_text("S1223\n1 0\n")
    (db / "e423.dat").write_text("E423\n1 0\n")
    keep = site / "aerosandbox" / "geometry" / "airfoil" / "airfoil.py"
    keep.write_text("# code\n")
    info = site / "aerosandbox-4.2.9.dist-info"
    info.mkdir()
    (info / "RECORD").write_text(
        "aerosandbox/geometry/airfoil/airfoil.py,sha256=x,7\n"
        "aerosandbox/geometry/airfoil/airfoil_database/s1223.dat,sha256=y,11\n"
        "aerosandbox/geometry/airfoil/airfoil_database/e423.dat,sha256=z,10\n")
    done = br.strip_package_data(site)
    assert not db.exists() and keep.exists()
    assert (info / "RECORD").read_text() == "aerosandbox/geometry/airfoil/airfoil.py,sha256=x,7\n"
    assert done == [{"package": "aerosandbox", "version": "4.2.9",
                     "licence": "MIT (modification permitted)",
                     "removed": "aerosandbox/geometry/airfoil/airfoil_database", "files": 2,
                     "bytes": 19, "reason": done[0]["reason"]}]
    assert br.strip_package_data(site) == []  # idempotent

    # fail closed: if upstream moves the database, the build stops instead of shipping it
    moved = site / "aerosandbox" / "data" / "airfoil_database"
    moved.mkdir(parents=True)
    (moved / "naca0012.dat").write_text("NACA0012\n1 0\n")
    with pytest.raises(SystemExit, match="update STRIP_PACKAGE_DATA"):
        br.strip_package_data(site)


def test_r4_solver_deployment_target_matches_the_app_minimum():
    """Bundled solvers must not require a newer macOS than the app declares."""
    conf = json.loads((REPO / "desktop" / "src-tauri" / "tauri.conf.json").read_text())
    spec = importlib.util.spec_from_file_location(
        "build_solvers", REPO / "desktop" / "scripts" / "build_solvers.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.MIN_MACOS == conf["bundle"]["macOS"]["minimumSystemVersion"]
