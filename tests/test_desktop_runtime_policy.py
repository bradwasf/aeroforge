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
import shutil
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
    # ``python -m`` entry points (from main, #38/#41/#42) run their CLI when imported; the
    # ``cli`` modules they wrap are imported by this walk like every other module
    if m.name.endswith(".__main__"):
        continue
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
    (db / "s1223.dat").write_text("S1223\n1 0\n", newline="")
    (db / "e423.dat").write_text("E423\n1 0\n", newline="")
    keep = site / "aerosandbox" / "geometry" / "airfoil" / "airfoil.py"
    keep.write_text("# code\n", newline="")
    info = site / "aerosandbox-4.2.9.dist-info"
    info.mkdir()
    (info / "RECORD").write_text(
        "aerosandbox/geometry/airfoil/airfoil.py,sha256=x,7\n"
        "aerosandbox/geometry/airfoil/airfoil_database/s1223.dat,sha256=y,11\n"
        "aerosandbox/geometry/airfoil/airfoil_database/e423.dat,sha256=z,10\n", newline="")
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
    (moved / "naca0012.dat").write_text("NACA0012\n1 0\n", newline="")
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


# ---------------------------------------------------------------------------------------------
# R5: every stripped AeroSandbox file is unread by the APIs AeroForge uses (all strip rules)
# ---------------------------------------------------------------------------------------------
R5_PROBE = r"""
import json, sys
site, stripped = sys.argv[1], json.loads(sys.argv[2])
sys.path.insert(0, site)
opened = []
def hook(event, args):
    if event == "open" and args and isinstance(args[0], (str, bytes)):
        p = args[0].decode() if isinstance(args[0], bytes) else str(args[0])
        if any(s in p.replace("\\", "/") for s in stripped):
            opened.append(p)
sys.addaudithook(hook)
import aerosandbox as asb
assert asb.__file__.startswith(site), asb.__file__  # the stripped copy, not the venv's
# what aeroforge.solvers.aero (feat/adapters-aero, feat/avl-xfoil) calls:
atmo = asb.Atmosphere(altitude=1000.0, method="isa", temperature_deviation=5.0)
op = asb.OperatingPoint(atmosphere=atmo, velocity=30.0, alpha=3.0)
af = asb.Airfoil("naca2412")
af2 = asb.Airfoil(name="custom", coordinates=af.coordinates)
polar = af2.get_aero_from_neuralfoil(alpha=3.0, Re=1e6, mach=0.1, model_size="large")
wing = asb.Wing(name="w", symmetric=True, xsecs=[
    asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=af),
    asb.WingXSec(xyz_le=[0.1, 4.0, 0], chord=0.6, airfoil=af,
                 control_surfaces=[asb.ControlSurface(name="ail", symmetric=False, deflection=2.0)])])
plane = asb.Airplane(name="p", xyz_ref=[0.25, 0, 0], wings=[wing],
                     fuselages=[asb.Fuselage(name="f", xsecs=[
                         asb.FuselageXSec(xyz_c=[x, 0, 0], radius=0.2) for x in (-1.0, 0.0, 2.0)])])
vlm = asb.VortexLatticeMethod(airplane=plane, op_point=op, spanwise_resolution=4, chordwise_resolution=4).run()
ab = asb.AeroBuildup(airplane=plane, op_point=op).run()
ll = asb.LiftingLine(airplane=plane, op_point=op, spanwise_resolution=4).run()
adapters = False
try:
    import aeroforge.solvers.aero  # present once feat/adapters-aero is merged
    adapters = True
except ImportError:
    pass
import numpy
num = lambda x: float(numpy.ravel(x)[0])  # noqa: E731
print(json.dumps({"opened": opened, "CL_vlm": num(vlm["CL"]), "CL_ab": num(ab["CL"]),
                  "CL_ll": num(ll["CL"]), "CL_nf": num(polar["CL"]), "adapters": adapters}))
"""


def test_r5_apis_aeroforge_uses_run_on_a_stripped_copy_without_reading_stripped_data(tmp_path):
    """Strip a copy of the installed AeroSandbox/NeuralFoil exactly as the runtime build does,
    then run the AeroSandbox and NeuralFoil calls AeroForge's aero adapters make: they must
    work (nothing needed was stripped) and open no stripped path (audit hook on ``open``)."""
    try:
        import aerosandbox
        import neuralfoil
    except ImportError:
        pytest.skip("aerosandbox/neuralfoil not installed (uv group `oracle`): R5 not run")
    br = _load_build_runtime()
    venv_site = Path(aerosandbox.__file__).resolve().parents[1]
    site = tmp_path / "site-packages"
    site.mkdir()
    for pkg in ("aerosandbox", "neuralfoil"):
        shutil.copytree(venv_site / pkg, site / pkg, ignore=shutil.ignore_patterns("__pycache__"))
        for info in venv_site.glob(f"{pkg}-*.dist-info"):
            shutil.copytree(info, site / info.name)
    done = br.strip_package_data(site)
    stripped = sorted(d["removed"] for d in done)
    assert stripped == sorted(rel for rel, _s, _r in br.STRIP_PACKAGE_DATA["aerosandbox"]), (
        "every rule matched the installed wheel (else the inventory is stale)")
    assert neuralfoil.__file__
    out = subprocess.run([sys.executable, "-c", R5_PROBE, str(site), json.dumps(stripped)],
                         capture_output=True, text=True, cwd=tmp_path, timeout=600)
    assert out.returncode == 0, out.stderr[-3000:]
    res = json.loads(out.stdout.strip().splitlines()[-1])
    assert res["opened"] == [], res["opened"]
    assert all(abs(res[k]) > 1e-3 for k in ("CL_vlm", "CL_ab", "CL_ll", "CL_nf")), res


def test_r6_every_rule_fails_closed_when_its_data_moves(tmp_path):
    br = _load_build_runtime()
    for rel, sentinel, _reason in br.STRIP_PACKAGE_DATA["aerosandbox"]:
        site = tmp_path / rel.replace("/", "_") / "site-packages"
        (site / "aerosandbox-9.9.9.dist-info").mkdir(parents=True)
        (site / "aerosandbox-9.9.9.dist-info" / "RECORD").write_text("", newline="")
        name = sentinel.replace("*", "moved")
        moved = site / "aerosandbox" / "somewhere_new" / name
        moved.parent.mkdir(parents=True)
        moved.write_text("data", newline="")
        with pytest.raises(SystemExit, match="update STRIP_PACKAGE_DATA"):
            br.strip_package_data(site)


def test_tcl_cleanup_preserves_python_threading(tmp_path: Path) -> None:
    """Windows matches lib/thread* against Lib/threading.py. Use the same case everywhere."""
    lib = tmp_path / "lib"
    tcl = lib / "thread2.8.8"
    tcl.mkdir(parents=True)
    (tcl / "pkgIndex.tcl").touch()
    threading = lib / "threading.py"
    threading.write_bytes(b"stdlib")
    _load_build_runtime().strip(tmp_path)
    assert not tcl.exists()
    assert threading.read_bytes() == b"stdlib"
