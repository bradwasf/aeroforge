"""Policy-driven bundle exclusions: casadi's non-redistributable solvers, matplotlib's
unlicensed AFM metrics (issue #60; licenses/policy.toml ``bundle_exclude``).

Expectations, fixed before running:

E1 Every exclusion that applies to the installed wheel's tag (``exclusions(tags)``) of an
   override whose package is installed at the reviewed version exists in that wheel (the
   inventory is not stale), and the casadi list covers METIS 4.0.3 (``libcoinmetis``), MUMPS,
   Ipopt and the GCC runtimes. On a wheel whose tag is not macOS, a macOS ``bundle_exclude`` path
   may be absent only if no file of the same library (its *stem*) survives there, except a GCC
   runtime library that kept code loads (``KEPT_WHERE_NEEDED``). An installed wheel with no
   reviewed ``wheels`` entry is reported needs-review (the audit must say so; the test xfails
   with that reason) and never passes.
E2 ``build_runtime.strip_policy_exclusions`` removes exactly those paths with their RECORD
   lines and reports one modification per policy entry; ``license_audit.bundle_blockers``
   blocks a site that still holds an excluded path (listed or only on disk) and passes the
   stripped one.
E3 On copies of the installed casadi and matplotlib stripped as the runtime build strips them
   (the exclusions of the installed tags, of which every one present is removed):
   matplotlib builds its font cache, renders an SVG figure with the settings of
   ``aeroforge.service.report`` (including mathtext), and python-control imports; the
   AeroSandbox VLM / AeroBuildup / LiftingLine and NeuralFoil calls AeroForge's adapters make
   run with the stripped casadi, which is the copy imported; ``Opti.solve()`` (never called
   by AeroForge) fails cleanly because Ipopt is gone. No library of an excluded path is loaded
   (macOS: dyld image list; Linux: /proc/self/maps; Windows: the process's module list).
   matplotlib's compiled-in FreeType is 2.14.3 (the [[copyleft]] election's version).
E4 The installer notices quote the licence files the packages ship outside dist-info, the
   ``package_notices`` and the repository ``notices`` texts; a missing ``notices`` file is an
   error (fail closed).
E5 The policy's ``wheels`` pins are exactly the reviewed wheels: cadquery-ocp 6 and vtk 8 (as
   verify_geometry_r3_licence L1 counted them before #60), plus the inventoried macOS arm64,
   Linux aarch64 and (matplotlib) win_amd64 and Linux x86_64 wheels of matplotlib 3.11.2 (cp313),
   and the macOS arm64, Linux aarch64 and Linux x86_64 wheels of casadi 3.8.2 (cp311-abi3).
   Tolerance: exact counts and tags.
E6 ``platform_bundle_exclude`` applies only to an installed wheel with one of its tags: the
   casadi Linux entries name ``.so`` (and ``.a``) files and never apply to the macOS wheel; the
   runtime build strips them and ``bundle_blockers`` blocks them only for a wheel with that Linux
   tag; an entry for a tag that is not a reviewed ``wheels`` tag, or with other keys, is a policy
   error. No component fragment carries a wheel those entries apply to (the component builders
   read ``bundle_exclude`` only).
E7 The casadi wheels that cannot be installed here (Linux x86_64, win_amd64) are checked from
   tests/data/casadi-3.8.2-x64-wheels.json (scripts/release/wheel_inventory.py: RECORD paths and
   ELF/PE import tables of the locked wheels): the fixture's wheels are the uv.lock files; for a
   reviewed tag every exclusion names a file of that wheel, E1's stem rule holds, no kept file
   loads an excluded one, a ``KEPT_WHERE_NEEDED`` library and every kept auditwheel-grafted
   library is loaded by kept code, the plugins removed on macOS are removed, and only system
   libraries stay unresolved; the unreviewed win_amd64 wheel is needs-review.
"""

from __future__ import annotations

import importlib.metadata as im
import importlib.util
import json
import os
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


# A macOS `bundle_exclude` entry names a .dylib; another platform's wheel has the same library
# under another file name. A *stem* is the directory plus the library name without "lib", the
# version, an auditwheel hash and the extension: casadi/libcoinmetis.2.dylib,
# casadi/libcoinmetis.so.2.0.0 and casadi/libcoinmetis-2.dll are all casadi/coinmetis.
def _stem(path: str) -> str:
    d, _, b = path.rstrip("/").rpartition("/")
    for pat in (r"^(.*?)-[0-9a-f]{8}(?:-[0-9a-f]{8})?\.so(?:\..*)?$", r"^(.*?)\.so(?:\..*)?$",
                r"^(.*?)(?:\.\d+)*\.dylib$", r"^(.*?)(?:-\d+)?\.dll(?:\.a)?$",
                r"^(.*?)\.(?:la|lib|a|exe|pc|pyd)$"):
        m = re.match(pat, b)
        if m:
            b = m.group(1)
            break
    return f"{d}/{re.sub(r'^lib', '', b)}"


# The macOS reason for excluding casadi's GCC runtime is "referenced only by the excluded
# MUMPS/Ipopt/COIN-OR/Uno libraries". Where casadi bundles OpenBLAS (Linux), the kept
# libcasadi-tp-openblas NEEDs libgfortran, which NEEDs libquadmath, so that premise does not
# hold and they stay (allowed licences, GPL-3.0-or-later WITH GCC-exception-3.1 and
# LGPL-2.1-or-later). E7 checks against the recorded import tables that kept code loads them.
KEPT_WHERE_NEEDED = {"casadi/gfortran", "casadi/quadmath"}


def _is_macos(tags) -> bool:
    return any("-macosx_" in t for t in tags)


def _stale_exclusions(ov, files: list[str], tags, exists) -> list[str]:
    """Exclusions of ``ov`` for a wheel with ``tags`` whose files are ``files`` that name nothing
    there and are not explained by the stem rule (module docstring, E1)."""
    excluded = set(ov.excluded_paths(files, tags))
    platform = {e["path"] for e in ov.platform_bundle_exclude if set(tags) & set(e["wheel_tags"])}
    stale = []
    for e in ov.exclusions(tags):
        p = e["path"]
        if exists(p):
            continue
        if p in platform or _is_macos(tags):
            stale.append(p)
            continue
        stem = _stem(p)
        survivors = [f for f in files if _stem(f) == stem and f not in excluded]
        if survivors and stem not in KEPT_WHERE_NEEDED:
            stale.append(f"{p} (absent, but {survivors} of the same library are kept)")
    return stale


def _assert_needs_review(ov, version: str, tags) -> None:
    """The installed wheel of a pinned package has no reviewed entry: the audit must report it
    needs-review (unacknowledged); the test then xfails with that reason instead of passing."""
    det = la.Detection(ov.expression, "metadata", [])
    verdict = la.judge("python", ov.name, version, det, la.Policy.load(), True, list(tags))
    assert verdict.status == la.NEEDS_REVIEW and not verdict.acknowledged, verdict
    pytest.xfail(f"needs-review: {ov.name} {version} wheel {sorted(tags)} has no reviewed `wheels` "
                 f"entry in licenses/policy.toml (reviewed: {sorted(ov.wheel_tags)}); the audit "
                 "reports it and the runtime build keeps it out")


def test_e1_every_exclusion_exists_in_the_reviewed_wheel():
    policy = la.Policy.load()
    checked, unreviewed = 0, []
    for ov in policy.overrides:
        if ov.ecosystem != "python" or not (ov.bundle_exclude or ov.platform_bundle_exclude):
            continue
        dist = _installed(ov.name)
        if dist is None or dist.version not in ov.versions:
            continue
        tags = la.read_dist_info(dist).wheel_tags
        if ov.wheels and not set(tags) & ov.wheel_tags:
            unreviewed.append((ov, dist.version, tags))
            continue
        site = Path(dist.locate_file(""))
        files = [f.as_posix() for f in (dist.files or [])]
        stale = _stale_exclusions(ov, files, tags, lambda p, site=site: (site / p.rstrip("/")).exists())
        assert stale == [], f"{ov.name} {tags}: stale bundle_exclude paths {stale}"
        checked += 1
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
    for ov, version, tags in unreviewed:
        _assert_needs_review(ov, version, tags)
    assert checked >= 1, "no package with bundle_exclude is installed here"


def test_e1_stem_rule():
    assert {_stem(p) for p in ("casadi/libcoinmetis.2.dylib", "casadi/libcoinmetis.so.2.0.0",
                               "casadi/libcoinmetis-2.dll", "casadi/libcoinmetis.dll.a",
                               "casadi/libcoinmetis.la")} == {"casadi/coinmetis"}
    assert _stem("casadi/libgfortran-8f1e9814.so.5.0.0") == _stem("casadi/libgfortran.5.dylib")
    assert _stem("casadi/libCbc.3.10.12.dylib") != _stem("casadi/libCbcSolver-3.dll")
    assert _stem("casadi/cbc") == _stem("casadi/cbc.exe") == "casadi/cbc"
    assert _stem("casadi/libcasadi_nlpsol_ipopt.3.7.dylib") == _stem("casadi/libcasadi_nlpsol_ipopt.so.3.7")


MACOS_TAG, LINUX_TAG = "cp311-abi3-macosx_11_0_arm64", "cp311-abi3-manylinux_2_28_aarch64"
X64_TAGS = ("cp311-abi3-manylinux_2_28_x86_64", "cp311-abi3-manylinux2014_x86_64")
LINUX_TAGS = (LINUX_TAG, *X64_TAGS)
WIN_TAG = "cp311-abi3-win_amd64"


def _fake_dist(site: Path, name: str, version: str, files: dict[str, str], tag: str = MACOS_TAG) -> Path:
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    (info / "WHEEL").write_text(f"Wheel-Version: 1.0\nTag: {tag}\n")
    rows = []
    for rel, text in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        (site / rel).write_text(text)
        rows.append(f"{rel},,")
    rows += [f"{info.name}/METADATA,,", f"{info.name}/WHEEL,,", f"{info.name}/RECORD,,"]
    (info / "RECORD").write_text("\n".join(rows) + "\n")
    return info


def _blockers(site: Path, policy: la.Policy | None = None) -> list[str]:
    dists = list(im.distributions(path=[str(site)]))
    report = la.audit_environment(policy or la.Policy.load(), REPO, distributions=dists)
    return [b["problem"] for b in la.bundle_blockers(report)]


def _reviewed_as(info: Path, tag: str) -> la.Policy:
    """The real policy with casadi's ``tag`` wheel pinned (``record``) to the fake dist
    ``info``, as a reviewer would pin it: its RECORD without the policy's exclusions for that
    tag (issue #94 item 9). The real pins name the real wheels, which the fake files are not."""
    ov = la.Policy.load().find_override("python", "casadi", "3.8.2")
    digest = la.check_installed_record(info).digest_without([e["path"] for e in ov.exclusions([tag])])
    raw = tomllib.loads((REPO / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    o = next(o for o in raw["override"] if o["name"] == "casadi")
    pinned = [w for w in o["wheels"] if w["tag"] == tag]
    assert len(pinned) == 1 and "record" in pinned[0], "the real policy pins casadi's RECORD"
    pinned[0]["record"] = digest
    return la.Policy.from_dict(raw, lock_path=REPO / "uv.lock")


def test_e2_strip_and_gate(tmp_path):
    br = _load("build_runtime")
    site = tmp_path / "site-packages"
    keep = {"casadi/__init__.py": "x", "casadi/libcasadi.3.7.dylib": "core",
            "casadi/include/licenses/metis-external/metis-4.0/LICENSE": "text"}
    gone = {"casadi/libcoinmetis.2.dylib": "metis", "casadi/include/coin-or/metis/defs.h": "h",
            "casadi/libcasadi_nlpsol_ipopt.3.7.dylib": "plugin"}
    info = _fake_dist(site, "casadi", "3.8.2", {**keep, **gone})
    pol = _reviewed_as(info, MACOS_TAG)
    blocked = [b for b in _blockers(site, pol) if b.startswith("casadi 3.8.2")]
    assert len(blocked) == 1 and "bundle_exclude" in blocked[0], blocked
    # an excluded file on disk that RECORD does not list also differs from the reviewed wheel
    (site / "casadi" / "libipopt.3.dylib").write_text("on disk, not in RECORD")
    blocked = [b for b in _blockers(site, pol) if b.startswith("casadi 3.8.2")]
    assert len(blocked) == 1 and "needs-review" in blocked[0], blocked
    done = br.strip_policy_exclusions(site, pol)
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
    # the RECORD pin still holds after the strip: the bundle's RECORD without its excluded rows
    assert not [b for b in _blockers(site, pol) if b.startswith("casadi 3.8.2")]
    assert br.strip_policy_exclusions(site, pol) == []  # idempotent
    # and still catches any other change (the fake RECORD has no hashes: an added library)
    (site / "casadi" / "libextra.dylib").write_text("not reviewed")
    assert [b for b in _blockers(site, pol) if b.startswith("casadi 3.8.2")]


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
from matplotlib import ft2font
out["freetype"] = [ft2font.__freetype_version__, ft2font.__freetype_build_type__]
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
elif sys.platform.startswith("linux"):
    with open("/proc/self/maps") as fh:
        loaded = sorted({ln.split(None, 5)[5].strip() for ln in fh if len(ln.split(None, 5)) == 6
                         and ln.split(None, 5)[5].startswith("/")})
elif sys.platform == "win32":
    from ctypes import wintypes
    psapi, kernel32 = ctypes.WinDLL("psapi"), ctypes.WinDLL("kernel32")
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    proc = kernel32.GetCurrentProcess()
    mods, need = (wintypes.HMODULE * 4096)(), wintypes.DWORD()
    psapi.EnumProcessModules.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.POINTER(wintypes.DWORD)]
    psapi.EnumProcessModules(proc, mods, ctypes.sizeof(mods), ctypes.byref(need))
    psapi.GetModuleFileNameExW.argtypes = [wintypes.HANDLE, wintypes.HMODULE, wintypes.LPWSTR,
                                           wintypes.DWORD]
    for h in mods[: need.value // ctypes.sizeof(wintypes.HMODULE)]:
        buf = ctypes.create_unicode_buffer(32768)
        psapi.GetModuleFileNameExW(proc, h, buf, 32768)
        loaded.append(buf.value)
out["loaded_excluded"] = [p for p in loaded if any(os.path.basename(p) == os.path.basename(e.rstrip("/"))
                                                    for e in excluded)]
out["loaded_casadi"] = sorted(os.path.basename(p) for p in loaded
                              if os.path.normcase(p).startswith(os.path.normcase(site)))
out["loaded_count"] = len(loaded)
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
    tags = {n: la.read_dist_info(d).wheel_tags for n, d in (("casadi", casadi), ("matplotlib", mpl))}
    for n, d in (("casadi", casadi), ("matplotlib", mpl)):
        ov = policy.find_override("python", n, d.version)
        if not set(tags[n]) & ov.wheel_tags:
            _assert_needs_review(ov, d.version, tags[n])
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
    # every exclusion of the installed tags that names a file of the installed wheel is removed
    # (E1 accounts for the macOS names a non-macOS wheel does not have)
    expected = {e["path"] for n, d in (("casadi", casadi), ("matplotlib", mpl))
                for e in policy.find_override("python", n, d.version).exclusions(tags[n])
                if (venv_site / e["path"].rstrip("/")).exists()}
    assert set(excluded) == expected, set(expected) ^ set(excluded)
    assert not (site / "matplotlib" / "mpl-data" / "fonts" / "afm").exists()
    assert (site / "matplotlib" / "mpl-data" / "fonts" / "pdfcorefonts" / "readme.txt").is_file()
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "MPLCONFIGDIR": str(tmp_path / "mpl"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    if sys.platform == "win32":  # the interpreter needs the system directories and a temp dir
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ})
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent),
                                       str(Path(os.environ.get("SYSTEMROOT", "C:/Windows")) / "System32")])
    proc = subprocess.run([sys.executable, "-c", PROBE, str(site), json.dumps(excluded)],
                          capture_output=True, text=True, cwd=tmp_path, env=env, timeout=900)
    assert proc.returncode == 0, proc.stderr[-4000:]
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    assert res["fonts"] > 30 and res["svg_bytes"] > 1000 and res["control"], res
    assert all(abs(res[k]) > 1e-3 for k in ("CL_vlm", "CL_ab", "CL_ll", "CL_nf")), res
    assert "ipopt" in res["opti"] and res["opti"] != "solved", res["opti"]
    assert res["freetype"] == ["2.14.3", "local"], res["freetype"]
    assert res["loaded_excluded"] == [], res["loaded_excluded"]
    core = {"darwin": "libcasadi.3.7.dylib", "linux": "libcasadi.so.3.7", "win32": "libcasadi.dll"}
    plat = "linux" if sys.platform.startswith("linux") else sys.platform
    if plat in core:  # the module list was read, and the stripped copy is the one loaded
        assert res["loaded_count"] > 0 and core[plat] in res["loaded_casadi"], res["loaded_casadi"]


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
    assert {k: len(v) for k, v in pins.items()} == {"cadquery-ocp": 6, "vtk": 8, "matplotlib": 4, "casadi": 4}
    assert pins["matplotlib"] == ["cp313-cp313-macosx_11_0_arm64", "cp313-cp313-manylinux_2_26_aarch64",
                                  "cp313-cp313-win_amd64", "cp313-cp313-manylinux_2_17_x86_64"]
    assert pins["casadi"] == [MACOS_TAG, LINUX_TAG, *X64_TAGS]
    # cadquery-ocp and vtk keep their pre-#60 pins: their win_amd64 (and cadquery-ocp's Linux)
    # wheels are inventoried in the evidence but stay needs-review (MSVC runtime, licences the
    # policy does not list)
    assert not [t for n in ("cadquery-ocp", "vtk") for t in pins[n] if "win" in t]


# ---- E6: platform-scoped exclusions ------------------------------------------------------------
def test_e6_platform_exclusions_apply_to_their_wheel_only():
    casadi = la.Policy.load().find_override("python", "casadi", "3.8.2")
    scoped = casadi.platform_bundle_exclude
    assert scoped and all(set(e["wheel_tags"]) <= set(LINUX_TAGS) for e in scoped)
    assert not any(e["path"].endswith(".dylib") for e in scoped)
    by_tag = {t: {e["path"] for e in scoped if t in e["wheel_tags"]} for t in LINUX_TAGS}
    for must in ("casadi/libcoinmetis.so.2", "casadi/libcoinmumps.so.3", "casadi/libipopt.so.3",
                 "casadi/libalpaqa.so.1.0.0", "casadi/libcasadi_nlpsol_ipopt.so.3.7",
                 "casadi/libcasadi_nlpsol_blocksqp.so", "casadi/libcasadi_linsol_ma27.so"):
        assert all(must in by_tag[t] for t in LINUX_TAGS), must
    assert "casadi/libgomp-7eb2fb8b.so.1.0.0" in by_tag[LINUX_TAG]
    for must in ("casadi/libCbc.so.3", "casadi/libClp.so.1.14.10", "casadi/libbonmin.so.4",
                 "casadi/libsleqp.so", "casadi/libspral.a", "casadi/libcasadi_conic_clp.so.3.7",
                 "casadi/libcasadi_nlpsol_madnlp.so"):
        assert all(must in by_tag[t] for t in X64_TAGS) and must not in by_tag[LINUX_TAG], must
    assert "casadi/libgomp-870cb1d0.so.1.0.0" in by_tag[X64_TAGS[0]] - by_tag[X64_TAGS[1]]
    assert "casadi/libgomp-a34b3233.so.1.0.0" in by_tag[X64_TAGS[1]] - by_tag[X64_TAGS[0]]
    mac = [e["path"] for e in casadi.exclusions([MACOS_TAG])]
    assert mac == [e["path"] for e in casadi.bundle_exclude], "the macOS wheel's list is unchanged"
    for t in LINUX_TAGS:
        assert set(e["path"] for e in casadi.exclusions([t])) == set(mac) | by_tag[t]
        assert casadi.excluded_paths(["casadi/libcoinmetis.so.2"], [t]) == ["casadi/libcoinmetis.so.2"]
    assert casadi.excluded_paths(["casadi/libcoinmetis.so.2"], [MACOS_TAG]) == []
    assert casadi.exclusions([WIN_TAG]) == casadi.bundle_exclude, "win_amd64 is not reviewed"


@pytest.mark.parametrize("linux_tag", LINUX_TAGS)
def test_e6_runtime_build_strips_and_gate_blocks_on_linux_only(tmp_path, linux_tag):
    br = _load("build_runtime")
    files = {"casadi/__init__.py": "x", "casadi/libcasadi.so.3.7": "core",
             "casadi/libcoinmetis.so.2": "metis", "casadi/libcasadi_nlpsol_ipopt.so.3.7": "plugin"}
    mac_site, linux_site = tmp_path / "mac", tmp_path / "linux"
    _fake_dist(mac_site, "casadi", "3.8.2", files, MACOS_TAG)
    info = _fake_dist(linux_site, "casadi", "3.8.2", files, linux_tag)
    mac_pol = _reviewed_as(mac_site / "casadi-3.8.2.dist-info", MACOS_TAG)
    pol = _reviewed_as(info, linux_tag)
    # the macOS wheel never names these files: neither blocked nor removed there
    assert not [b for b in _blockers(mac_site, mac_pol) if b.startswith("casadi 3.8.2")]
    assert br.strip_policy_exclusions(mac_site, mac_pol) == []
    assert (mac_site / "casadi" / "libcoinmetis.so.2").exists()
    blocked = [b for b in _blockers(linux_site, pol) if b.startswith("casadi 3.8.2")]
    assert len(blocked) == 1 and "bundle_exclude" in blocked[0], blocked
    done = br.strip_policy_exclusions(linux_site, pol)
    assert {d["removed"] for d in done} == {"casadi/libcoinmetis.so.2", "casadi/libcasadi_nlpsol_ipopt.so.3.7"}
    assert all(d["reason"].startswith("licenses/policy.toml bundle_exclude: ") for d in done)
    assert not (linux_site / "casadi" / "libcoinmetis.so.2").exists()
    assert (linux_site / "casadi" / "libcasadi.so.3.7").exists()
    assert "casadi/libcoinmetis.so.2," not in (info / "RECORD").read_text()
    assert not [b for b in _blockers(linux_site, pol) if b.startswith("casadi 3.8.2")]


def _with_casadi(mutate) -> la.Policy:
    raw = tomllib.loads((REPO / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    for o in raw["override"]:
        if o["name"] == "casadi":
            mutate(o)
    return la.Policy.from_dict(raw, lock_path=REPO / "uv.lock")


@pytest.mark.parametrize("mutate", [
    lambda o: o["platform_bundle_exclude"][0].update(wheel_tags=["cp313-cp313-win_amd64"]),
    lambda o: o["platform_bundle_exclude"][0].update(wheel_tags=[]),
    lambda o: o["platform_bundle_exclude"][0].pop("wheel_tags"),
    lambda o: o["platform_bundle_exclude"][0].update(extra="x"),
    lambda o: o["platform_bundle_exclude"][0].update(path="../casadi/x.so"),
    lambda o: o["platform_bundle_exclude"][0].update(reason=" "),
])
def test_e6_malformed_platform_exclusion_is_a_policy_error(mutate):
    # like a malformed `bundle_exclude`: the policy does not load at all
    with pytest.raises(ValueError, match="platform_bundle_exclude"):
        _with_casadi(mutate)


def test_e6_no_component_ships_a_wheel_with_platform_exclusions():
    policy = la.Policy.load()
    scoped = {(la.normalize_name(o.name), t) for o in policy.overrides
              for e in o.platform_bundle_exclude for t in e["wheel_tags"]}
    hits = []
    for frag in sorted((REPO / "packaging" / "components" / "built").glob("*.json")):
        for w in json.loads(frag.read_text()).get("licence", {}).get("wheels", []):
            tags = w.get("licence_inputs", {}).get("wheel_tags", [])
            hits += [f"{frag.name}: {w['name']} {t}" for t in tags if (la.normalize_name(w["name"]), t) in scoped]
    assert hits == [], ("scripts/components builders apply bundle_exclude only; extend them to "
                        f"platform_bundle_exclude before shipping these wheels: {hits}")


# ---- E7: the casadi x64 wheels, from their recorded inventory ----------------------------------
X64_FIXTURE = REPO / "tests" / "data" / "casadi-3.8.2-x64-wheels.json"
# What a kept Linux file may NEED from outside the wheel: glibc and the GCC runtime every
# manylinux system provides (PEP 600 / auditwheel policy), nothing else.
LINUX_SYSTEM = {"ld-linux-x86-64.so.2", "libc.so.6", "libdl.so.2", "libm.so.6", "libpthread.so.0",
                "librt.so.1", "libstdc++.so.6", "libgcc_s.so.1"}


def _x64_wheels() -> list[dict]:
    return json.loads(X64_FIXTURE.read_text(encoding="utf-8"))["wheels"]


def _fixture_exists(w: dict):
    paths = set(w["paths"])
    return lambda p: p in paths or (p.endswith("/") and any(q.startswith(p) for q in paths))


def test_e7_fixture_wheels_are_the_locked_wheels():
    locked = la.locked_wheels(REPO / "uv.lock")[("casadi", "3.8.2")]
    wheels = _x64_wheels()
    assert sorted(t for w in wheels for t in w["tags"]) == sorted([*X64_TAGS, WIN_TAG])
    for w in wheels:
        assert sorted(locked[w["sha256"]]) == w["tags"], w["file"]
        assert f"casadi-3.8.2-{w['tags'][0]}.whl" == w["file"]
        assert w["imports"] and all(p in w["paths"] for p in w["imports"])


@pytest.mark.parametrize("tag", X64_TAGS)
def test_e7_linux_x86_64_exclusions_match_the_reviewed_wheel(tag):
    casadi = la.Policy.load().find_override("python", "casadi", "3.8.2")
    assert tag in casadi.wheel_tags
    (w,) = [w for w in _x64_wheels() if tag in w["tags"]]
    files = [p for p in w["paths"] if not p.endswith("/")]
    exists = _fixture_exists(w)
    assert _stale_exclusions(casadi, files, [tag], exists) == []
    # every platform entry of this tag names a file of this wheel (none is vacuous)
    assert all(exists(e["path"]) for e in casadi.platform_bundle_exclude if tag in e["wheel_tags"])
    excluded = set(casadi.excluded_paths(files, [tag]))
    by_name = {p.rsplit("/", 1)[-1]: p for p in files}
    kept = {p: libs for p, libs in w["imports"].items() if p not in excluded}
    loads_excluded = {p: [n for n in libs if by_name.get(n) in excluded] for p, libs in kept.items()}
    assert {p: v for p, v in loads_excluded.items() if v} == {}
    unresolved = {n for libs in kept.values() for n in libs if n not in by_name}
    assert unresolved <= LINUX_SYSTEM, unresolved - LINUX_SYSTEM
    # a library the macOS list excludes but this wheel keeps is loaded by kept code
    for stem in KEPT_WHERE_NEEDED:
        mine = [p for p in files if _stem(p) == stem and p not in excluded]
        assert mine, f"{stem}: not in this wheel; drop it from KEPT_WHERE_NEEDED or explain"
        names = {m.rsplit("/", 1)[-1] for m in mine}
        assert any(names & set(libs) for libs in kept.values()), (stem, names)
    # a library auditwheel grafted in (name-<hash8>.so...) stays only while kept code loads it
    # (libgomp, needed only by the excluded libuno, is removed as on Linux aarch64)
    grafted = [p for p in files if p not in excluded and re.search(r"-[0-9a-f]{8}\.so", p)]
    loaded = {n for libs in kept.values() for n in libs}
    assert [p for p in grafted if p.rsplit("/", 1)[-1] not in loaded] == []
    # the plugins removed on macOS (those that load an excluded library) are removed here too
    mac_plugins = {_stem(e["path"]) for e in casadi.bundle_exclude if "/libcasadi_" in e["path"]}
    here = {_stem(p) for p in excluded if "/libcasadi_" in p}
    assert mac_plugins <= here, mac_plugins - here


def test_e7_win_amd64_is_not_reviewed_and_is_needs_review():
    """The Windows wheel is inventoried (fixture, policy comment) but not pinned: mingw-w64 code
    under ZPL-2.1, a licence the policy does not list, is compiled into every DLL. Until the owner
    decides, the audit reports it needs-review and no exclusion list is applied to it."""
    policy = la.Policy.load()
    casadi = policy.find_override("python", "casadi", "3.8.2")
    assert WIN_TAG not in casadi.wheel_tags
    v = la.judge("python", "casadi", "3.8.2", la.Detection("LGPL-3.0-or-later", "metadata", []),
                 policy, True, [WIN_TAG])
    assert v.status == la.NEEDS_REVIEW and not v.acknowledged
    (w,) = [w for w in _x64_wheels() if WIN_TAG in w["tags"]]
    # the facts the policy comment states: the core loads the MinGW runtime DLLs it ships
    core = set(w["imports"]["casadi/libcasadi.dll"])
    assert {"libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll"} <= core
    assert "libgfortran-5.dll" in w["imports"]["casadi/libcasadi-tp-openblas.dll"]
    assert "casadi/std-e414687e404555e5.dll" in w["paths"]
    assert not [p for p, libs in w["imports"].items() if "std-e414687e404555e5.dll" in libs]
