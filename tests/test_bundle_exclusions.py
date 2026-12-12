"""Policy-driven bundle exclusions: casadi's non-redistributable solvers, matplotlib's
unlicensed AFM metrics (issue #60; licenses/policy.toml ``bundle_exclude``).

Expectations, fixed before running:

E1 Every ``bundle_exclude`` path of an override whose package is installed at the reviewed
   version exists in the installed wheel (the inventory is not stale), and the casadi list
   covers METIS 4.0.3 (``libcoinmetis``), MUMPS, Ipopt and the GCC runtimes.
E2 ``build_runtime.strip_policy_exclusions`` removes exactly those paths with their RECORD
   lines and reports one modification per policy entry; ``license_audit.bundle_blockers``
   blocks a site that still holds an excluded path (listed or only on disk) and passes the
   stripped one.
E3 On copies of the installed casadi and matplotlib stripped as the runtime build strips them:
   matplotlib builds its font cache, renders an SVG figure with the settings of
   ``aeroforge.service.report`` (including mathtext), and python-control imports; the
   AeroSandbox VLM / AeroBuildup / LiftingLine and NeuralFoil calls AeroForge's adapters make
   run with the stripped casadi, which is the copy imported; ``Opti.solve()`` (never called
   by AeroForge) fails cleanly because Ipopt is gone. No dylib of an excluded path is loaded.
E4 The installer notices quote the licence files the packages ship outside dist-info, the
   ``package_notices`` and the repository ``notices`` texts; a missing ``notices`` file is an
   error (fail closed).
E5 The policy's ``wheels`` pins are exactly the reviewed wheels: cadquery-ocp 6 and vtk 8 (as
   verify_geometry_r3_licence L1 counted them before #60), plus the one inventoried macOS arm64
   wheel each of matplotlib 3.11.2 (cp313) and casadi 3.8.2 (cp311-abi3). Tolerance: exact counts and tags.
"""

from __future__ import annotations

import importlib.metadata as im
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import license_audit as la  # noqa: E402


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "desktop" / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _installed(name: str):
    try:
        return im.distribution(name)
    except im.PackageNotFoundError:
        return None


def test_e1_every_exclusion_exists_in_the_reviewed_wheel():
    policy = la.Policy.load()
    checked = 0
    for ov in policy.overrides:
        if ov.ecosystem != "python" or not ov.bundle_exclude:
            continue
        dist = _installed(ov.name)
        if dist is None or dist.version not in ov.versions:
            continue
        site = Path(dist.locate_file(""))
        missing = [e["path"] for e in ov.bundle_exclude if not (site / e["path"].rstrip("/")).exists()]
        assert missing == [], f"{ov.name}: stale bundle_exclude paths {missing}"
        checked += 1
    assert checked >= 1, "no package with bundle_exclude is installed here"
    casadi = policy.find_override("python", "casadi", "3.8.2")
    paths = {e["path"] for e in casadi.bundle_exclude}
    for must in ("casadi/libcoinmetis.2.dylib", "casadi/libcoinmumps.3.dylib",
                 "casadi/libipopt.3.dylib", "casadi/libgfortran.5.dylib",
                 "casadi/libcasadi_nlpsol_ipopt.3.7.dylib", "casadi/include/coin-or/"):
        assert must in paths, must
    assert "non-free" in next(e["reason"] for e in casadi.bundle_exclude if "coinmetis" in e["path"])
    mpl = policy.find_override("python", "matplotlib", "3.11.2")
    assert [e["path"] for e in mpl.bundle_exclude] == ["matplotlib/mpl-data/fonts/afm/"]
    assert not mpl.bundling, "matplotlib bundling is resolved by the exclusion and the notices"
    for ov in policy.overrides:
        for rel in ov.notices:
            assert (REPO / rel).is_file(), rel


def _fake_dist(site: Path, name: str, version: str, files: dict[str, str]) -> Path:
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    (info / "WHEEL").write_text("Wheel-Version: 1.0\nTag: cp311-abi3-macosx_11_0_arm64\n")
    rows = []
    for rel, text in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text)
        rows.append(f"{rel},,")
    rows += [f"{info.name}/METADATA,,", f"{info.name}/WHEEL,,", f"{info.name}/RECORD,,"]
    (info / "RECORD").write_text("\n".join(rows) + "\n")
    return info


def _blockers(site: Path) -> list[str]:
    dists = list(im.distributions(path=[str(site)]))
    report = la.audit_environment(la.Policy.load(), REPO, distributions=dists)
    return [b["problem"] for b in la.bundle_blockers(report)]


def test_e2_strip_and_gate(tmp_path):
    br = _load("build_runtime")
    site = tmp_path / "site-packages"
    keep = {"casadi/__init__.py": "x", "casadi/libcasadi.3.7.dylib": "core",
            "casadi/include/licenses/metis-external/metis-4.0/LICENSE": "text"}
    gone = {"casadi/libcoinmetis.2.dylib": "metis", "casadi/include/coin-or/metis/defs.h": "h",
            "casadi/libcasadi_nlpsol_ipopt.3.7.dylib": "plugin"}
    info = _fake_dist(site, "casadi", "3.8.2", {**keep, **gone})
    (site / "casadi" / "libipopt.3.dylib").write_text("on disk, not in RECORD")
    blocked = [b for b in _blockers(site) if b.startswith("casadi 3.8.2")]
    assert len(blocked) == 1 and "bundle_exclude" in blocked[0], blocked
    done = br.strip_policy_exclusions(site)
    for rel in gone:
        assert not (site / rel).exists(), rel
    assert not (site / "casadi" / "libipopt.3.dylib").exists()
    for rel in keep:
        assert (site / rel).exists(), rel
    record = (info / "RECORD").read_text()
    assert all(f"{rel}," not in record for rel in gone) and all(f"{rel}," in record for rel in keep)
    # a file is attributed to the first policy entry that covers it (the METIS header to the
    # METIS entry, listed before the wider include/coin-or/ entry)
    assert {d["removed"] for d in done} == {"casadi/libcoinmetis.2.dylib", "casadi/include/coin-or/metis/",
                                            "casadi/libcasadi_nlpsol_ipopt.3.7.dylib",
                                            "casadi/libipopt.3.dylib"}
    assert all(d["reason"].startswith("licenses/policy.toml bundle_exclude: ") for d in done)
    assert not [b for b in _blockers(site) if b.startswith("casadi 3.8.2")]
    assert br.strip_policy_exclusions(site) == []  # idempotent


PROBE = r"""
import ctypes, json, os, sys
site, excluded = sys.argv[1], json.loads(sys.argv[2])
sys.path.insert(0, site)
import casadi, matplotlib
assert casadi.__file__.startswith(site) and matplotlib.__file__.startswith(site)
out = {}
# matplotlib: font cache from scratch (MPLCONFIGDIR is empty), report-style SVG with mathtext
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
out["fonts"] = len(font_manager.fontManager.ttflist)
out["afm"] = len(font_manager.fontManager.afmlist)
import io
with matplotlib.rc_context({"svg.fonttype": "none", "svg.hashsalt": "aeroforge"}):
    fig, ax = plt.subplots()
    ax.plot([0, 1, 2], [0, 1, 4], label=r"$C_L(\alpha)$")
    ax.set_xlabel(r"$\alpha$ [deg]"); ax.legend()
    buf = io.StringIO(); fig.savefig(buf, format="svg"); out["svg_bytes"] = len(buf.getvalue())
import control
out["control"] = control.__version__
# casadi through AeroSandbox, as AeroForge's adapters call it
import aerosandbox as asb, numpy
af = asb.Airfoil("naca2412")
op = asb.OperatingPoint(velocity=30.0, alpha=3.0)
wing = asb.Wing(name="w", symmetric=True, xsecs=[asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=af),
                                                 asb.WingXSec(xyz_le=[0.1, 4.0, 0], chord=0.6, airfoil=af)])
plane = asb.Airplane(name="p", xyz_ref=[0.25, 0, 0], wings=[wing])
num = lambda x: float(numpy.ravel(x)[0])
out["CL_vlm"] = num(asb.VortexLatticeMethod(airplane=plane, op_point=op, spanwise_resolution=4,
                                            chordwise_resolution=4).run()["CL"])
out["CL_ab"] = num(asb.AeroBuildup(airplane=plane, op_point=op).run()["CL"])
out["CL_ll"] = num(asb.LiftingLine(airplane=plane, op_point=op, spanwise_resolution=4).run()["CL"])
out["CL_nf"] = num(af.get_aero_from_neuralfoil(alpha=3.0, Re=1e6, mach=0.1)["CL"])
try:
    opti = asb.Opti(); x = opti.variable(init_guess=1.0); opti.minimize((x - 2) ** 2); opti.solve(verbose=False)
    out["opti"] = "solved"
except Exception as e:
    out["opti"] = f"{type(e).__name__}: {e}"[:300]
loaded = []
if sys.platform == "darwin":
    dyld = ctypes.CDLL(None)
    dyld._dyld_get_image_name.restype = ctypes.c_char_p
    loaded = [dyld._dyld_get_image_name(i).decode() for i in range(dyld._dyld_image_count())]
out["loaded_excluded"] = [p for p in loaded if any(os.path.basename(p) == os.path.basename(e.rstrip("/"))
                                                    for e in excluded)]
out["loaded_casadi"] = sorted(os.path.basename(p) for p in loaded if p.startswith(site))
print(json.dumps(out))
"""


def test_e3_aeroforge_paths_run_on_stripped_copies(tmp_path):
    casadi, mpl = _installed("casadi"), _installed("matplotlib")
    if casadi is None or mpl is None or _installed("aerosandbox") is None or _installed("control") is None:
        pytest.skip("casadi/matplotlib/aerosandbox/control not installed (extras aero, control)")
    policy = la.Policy.load()
    if (policy.find_override("python", "casadi", casadi.version) is None
            or policy.find_override("python", "matplotlib", mpl.version) is None):
        pytest.skip("installed versions are not the reviewed ones")
    br = _load("build_runtime")
    venv_site = Path(casadi.locate_file(""))
    site = tmp_path / "site-packages"
    site.mkdir()
    for dist, pkgs in ((casadi, ["casadi"]), (mpl, ["matplotlib", "mpl_toolkits"])):
        for pkg in pkgs:
            if (venv_site / pkg).is_dir():
                shutil.copytree(venv_site / pkg, site / pkg, ignore=shutil.ignore_patterns("__pycache__"))
        info = Path(dist._path)  # type: ignore[attr-defined]
        shutil.copytree(info, site / info.name)
    done = br.strip_policy_exclusions(site)
    excluded = sorted({d["removed"] for d in done})
    expected = {e["path"] for n in ("casadi", "matplotlib")
                for e in policy.find_override("python", n, _installed(n).version).bundle_exclude}
    assert set(excluded) == expected, set(expected) ^ set(excluded)
    assert not (site / "matplotlib" / "mpl-data" / "fonts" / "afm").exists()
    assert (site / "matplotlib" / "mpl-data" / "fonts" / "pdfcorefonts" / "readme.txt").is_file()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MPLCONFIGDIR": str(tmp_path / "mpl"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run([sys.executable, "-c", PROBE, str(site), json.dumps(excluded)],
                          capture_output=True, text=True, cwd=tmp_path, env=env, timeout=900)
    assert proc.returncode == 0, proc.stderr[-4000:]
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    assert res["fonts"] > 30 and res["svg_bytes"] > 1000 and res["control"], res
    assert all(abs(res[k]) > 1e-3 for k in ("CL_vlm", "CL_ab", "CL_ll", "CL_nf")), res
    assert "ipopt" in res["opti"] and res["opti"] != "solved", res["opti"]
    assert res["loaded_excluded"] == [], res["loaded_excluded"]
    if sys.platform == "darwin":
        assert "libcasadi.3.7.dylib" in res["loaded_casadi"], res["loaded_casadi"]


def test_e4_notices_quote_package_and_policy_texts(tmp_path, monkeypatch):
    notices = _load("installer_notices")
    policy = la.Policy.load()
    mpl = _installed("matplotlib")
    if mpl is not None and policy.find_override("python", "matplotlib", mpl.version):
        files = notices.package_licence_files(mpl, policy)
        assert "matplotlib/mpl-data/fonts/ttf/LICENSE_DEJAVU" in files
        assert "matplotlib/mpl-data/fonts/ttf/LICENSE_STIX" in files
        assert "Adobe" in files["matplotlib/mpl-data/fonts/pdfcorefonts/readme.txt"]
    casadi = _installed("casadi")
    if casadi is not None and policy.find_override("python", "casadi", casadi.version):
        files = notices.package_licence_files(casadi, policy)
        assert "LLVM Exceptions" in files["AeroForge licenses/texts/llvm-libcxx-LICENSE.TXT"]
        assert "Mozilla Public License Version 2.0" in files[
            "AeroForge licenses/texts/eigen-3.4.0-COPYING.MPL2"]
        assert any(k.startswith("casadi/include/licenses/highs-external/") for k in files)
    # a missing repository notice fails closed
    site = tmp_path / "site-packages"
    _fake_dist(site, "casadi", "3.8.2", {"casadi/__init__.py": "x"})
    (dist,) = im.distributions(path=[str(site)])
    monkeypatch.setattr(notices, "REPO", tmp_path / "no-repo")
    with pytest.raises(SystemExit, match=re.escape("notices file licenses/texts/llvm-libcxx-LICENSE.TXT is missing")):
        notices.package_licence_files(dist, policy)


def test_e5_policy_wheel_pins_are_exactly_the_reviewed_wheels():
    raw = tomllib.loads((REPO / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    pins: dict[str, list[str]] = {}
    for o in raw["override"]:
        for _ in o["versions"]:
            pins.setdefault(o["name"], []).extend(w["tag"] for w in o.get("wheels", []))
    pins = {k: v for k, v in pins.items() if v}
    assert {k: len(v) for k, v in pins.items()} == {"cadquery-ocp": 6, "vtk": 8, "matplotlib": 1, "casadi": 1}
    assert pins["matplotlib"] == ["cp313-cp313-macosx_11_0_arm64"]
    assert pins["casadi"] == ["cp311-abi3-macosx_11_0_arm64"]
