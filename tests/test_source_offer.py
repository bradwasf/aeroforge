"""Corresponding source of third-party copyleft object code in the installers (issue #94, item 1).

S1  every copyleft package in the base runtime is covered by a ``[[copyleft]]`` offer or licence
    election (measured on this environment's copies of the runtime's packages), and the expected
    mechanisms are the ones recorded: casadi (CasADi, qpOASES, CSparse, Eigen, PIQP's LDL) and
    scipy's GCC runtime offered, FreeType in matplotlib and Pillow elected FTL.
S2  the recorded archives agree with the lock files: PyPI sdists with ``uv.lock``; entries name
    locked versions.
S3  ``source_offer.coverage`` fails closed: copyleft in an elected expression, copyleft wording in
    a licence text, files that do not match, another wheel, crates without a checksum, npm.
S4  malformed ``[[copyleft]]`` entries are load errors.
S5  ``installer_notices.main`` fails on an uncovered package and generates the offer section and
    ``source-offer.json``.
S6  ``scripts/release/third_party_source.py`` verifies every archive and writes a reproducible tar;
    ``build_target.sh`` runs it after the notices step.
S7  ``[[copyleft_inventory]]`` (issue #102): removing any entry of a package, the code bundled
    inside casadi and Pillow's "absent" entry included, fails the check.
S8  the written offer is to any third party (GPL-2.0 §3(b)); proc-macro crates keep their offer
    and say they are not linked.
S9  the Linux aarch64 runtime (recorded from a build by ``scripts/release/copyleft_fixture.py``)
    is covered: casadi's bundled code and its GCC runtime, scipy's two GCC runtimes, numpy's
    static gfortran functions offered; FreeType elected FTL; scipy's libquadmath and Pillow's
    libimagequant/FriBiDi absent; dropping any Linux entry uncovers its package.
"""

from __future__ import annotations

import copy
import importlib.util
import io
import json
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import license_audit as la  # noqa: E402
import source_offer as so  # noqa: E402


def _load(path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


POLICY = la.Policy.load()
ENTRIES = so.load_entries(POLICY)
SHA = "a" * 64


def _policy_with(*entries: dict, inventories: list[dict] | None = None) -> la.Policy:
    """POLICY with these ``[[copyleft]]`` entries and, unless given, one ``[[copyleft_inventory]]``
    per package listing exactly its entries' components (the S7 tests exercise the inventory) and,
    for a package with an "absent" entry, the native binary ``<package>/a.so`` (S8)."""
    raw = copy.deepcopy(POLICY.raw)
    raw["copyleft"] = list(entries)
    if inventories is None:
        by_pkg: dict[tuple, list[str]] = {}
        absent: set[tuple] = set()
        for e in entries:
            key = (e["package"], tuple(e["versions"]), tuple(e.get("wheel_tags", [])))
            by_pkg.setdefault(key, []).append(e["component"])
            if e.get("mechanism") == "absent":
                absent.add(key)
        inventories = [{"ecosystem": "python", "package": k[0], "versions": list(k[1]),
                        "wheel_tags": list(k[2]), "components": v, "evidence": "test",
                        **({"native": [f"{k[0]}/a.so"]} if k in absent else {})}
                       for k, v in by_pkg.items()]
    raw["copyleft_inventory"] = inventories
    return la.Policy.from_dict(raw)


def _offer(**kw) -> dict:
    e = {"ecosystem": "python", "package": "libx", "versions": ["1.0"], "component": "libx",
         "component_version": "1.0", "licence": "LGPL-2.1-or-later", "mechanism": "offer",
         "files": ["libx/libx.dylib"], "relink": "separate shared library",
         "sources": [{"file": "libx-1.0.tar.gz", "url": "https://example.org/libx-1.0.tar.gz",
                      "sha256": SHA, "what": "libx source"}],
         "evidence": "test"}
    e.update(kw)
    return e


def _election(**kw) -> dict:
    e = {"ecosystem": "python", "package": "plot", "versions": ["1.0"], "component": "FreeType",
         "component_version": "2.14.3", "licence": "FTL", "mechanism": "election",
         "offered": "FTL OR GPL-2.0-or-later", "elected": "FTL", "files": ["plot/ft.so"],
         "evidence": "test"}
    e.update(kw)
    return e


def _pkg(name="libx", expression="LGPL-2.1-or-later", elected=None, texts=None, files=None, tags=()):
    return so.Package(name, "1.0", expression, elected if elected is not None else expression,
                      list(tags), texts or {}, files)


# ---- S1: the real runtime --------------------------------------------------------------------
def _runtime_packages():
    """The base runtime's distributions as installed in this environment (every extra but those
    build_runtime.EXCLUDED_EXTRAS leaves out), checked exactly as installer_notices checks them."""
    notices = _load("desktop/scripts/installer_notices.py", "installer_notices_s1")
    br = _load("desktop/scripts/build_runtime.py", "build_runtime_s1")
    report, dists = notices.audit_runtime(POLICY, Path(sys.prefix))
    keep = {"runtime", *(f"extra:{e}" for e in br.runtime_extras())}
    names = {la.normalize_name(p["name"]) for p in report["packages"]
             if p["status"] != "not-installed" and keep & set(p["scopes"])}
    report = {**report, "packages": [p for p in report["packages"]
                                     if la.normalize_name(p["name"]) in names]}
    dists = [d for d in dists if la.normalize_name(d.metadata["Name"]) in names]
    comps, _ = notices.python_components(POLICY, Path(sys.prefix), (report, dists))
    return notices.copyleft_packages(report, dists, comps, ENTRIES, Path(sys.executable)), comps


@pytest.fixture(scope="module")
def runtime():
    pkgs, comps = _runtime_packages()
    casadi = next((p for p in pkgs if p.name == "casadi"), None)
    if casadi is None:
        pytest.skip("casadi is not installed (extra 'aero'; no win_arm64 wheel): the measured "
                    "runtime would not be the shipped one")
    reviewed = {t for e in ENTRIES if e.package == "casadi" for t in e.wheel_tags}
    if not set(casadi.wheel_tags) & reviewed:
        pytest.skip(f"[[copyleft]] covers the reviewed macOS arm64 and Linux aarch64 wheels only; "
                    f"this environment has casadi {casadi.wheel_tags} (another platform needs its "
                    "own inventory, and installer_notices.py refuses its runtime until then)")
    return pkgs, comps


def test_s1_every_copyleft_package_in_the_runtime_is_covered(runtime):
    pkgs, _ = runtime
    res = so.coverage(POLICY, pkgs)
    assert res.problems == []
    offered = {(o.package, o.component.split(" ")[0]) for o in res.offers}
    assert {("casadi", "CasADi"), ("casadi", "qpOASES"), ("casadi", "CSparse"), ("casadi", "Eigen"),
            ("casadi", "PIQP"), ("scipy", "GCC"), ("certifi", "certifi"), ("tqdm", "tqdm")} <= offered
    elected = {(p.name, e.elected) for p, e in res.elections}
    assert elected == {("matplotlib", "FTL"), ("pillow", "FTL")}


def test_s1_piqp_ldl_object_code_is_offered(runtime):
    """PIQP's sparse LDLt is a modified SuiteSparse LDL (LGPL-2.1-or-later, LDL_License.txt in
    PIQP v0.6.3), not BSD-2 like the rest of PIQP: every casadi library carrying its symbols is
    covered by an LGPL-2.1-or-later offer whose sources include the PIQP archive, and the notices
    quote LDL's own licence text."""
    import fnmatch
    import shutil
    import subprocess

    nm = shutil.which("nm")
    if nm is None:
        pytest.skip("nm not available")
    import casadi

    site = Path(casadi.__file__).resolve().parent.parent
    hits = []
    for lib in sorted((site / "casadi").glob("*.dylib")):
        out = subprocess.run([nm, "-C", str(lib)], capture_output=True, text=True, check=False).stdout
        if "piqp::sparse::LDLt" in out:
            hits.append(lib.relative_to(site).as_posix())
    assert hits, "no PIQP LDLt symbols found: re-inventory casadi's bundled code"
    from importlib.metadata import distribution

    tags = la.read_dist_info(distribution("casadi")).wheel_tags
    ldl = [e for e in ENTRIES if e.matches("casadi", casadi.__version__, tags) and e.mechanism == "offer"
           and e.licence == "LGPL-2.1-or-later" and e.component.startswith("PIQP")]
    assert len(ldl) == 1, [e.component for e in ENTRIES if e.package == "casadi"]
    e = ldl[0]
    uncovered = [h for h in hits if not any(fnmatch.fnmatchcase(h, g) for g in e.files)]
    assert uncovered == []
    assert any(s.file.startswith("piqp-0.6.3") for s in e.sources)
    assert any(s.file == "casadi-3.8.2.tar.gz" for s in e.sources)  # cmake/patch_piqp.cmake
    text = (REPO / "licenses/texts/piqp-0.6.3-LDL_License.txt").read_text()
    assert text.startswith("LDL, Copyright (c) 2005-2022 by Timothy A. Davis.")
    assert "SPDX-License-Identifier: LGPL-2.1+" in text
    assert "licenses/texts/piqp-0.6.3-LDL_License.txt" in e.notices


def test_s1_dropping_any_entry_uncovers_its_package(runtime):
    """The check is not vacuous: without ANY one entry, its package fails. Until issue #102 only
    the entries carrying a licence of the package's elected expression, or a package's only
    entry, were detectable; the code bundled inside casadi (qpOASES, CSparse, Eigen, PIQP's LDL)
    and Pillow's "absent" entry are now caught by the package's [[copyleft_inventory]]."""
    pkgs, _ = runtime
    checked = []
    for i, e in enumerate(ENTRIES):
        if not any(e.matches(p.name, p.version, p.wheel_tags) for p in pkgs):
            continue  # an entry for another platform's wheel: S9 checks the Linux ones
        res = so.coverage(POLICY, pkgs, entries=ENTRIES[:i] + ENTRIES[i + 1:])
        assert any(p.startswith(f"python:{e.package}@") for p in res.problems), (e.label, res.problems)
        checked.append((e.package, e.component.split(" ")[0]))
    for must in [("casadi", "qpOASES"), ("casadi", "CSparse"), ("casadi", "Eigen"), ("casadi", "PIQP"),
                 ("pillow", "libimagequant,"), ("pillow", "FreeType"), ("casadi", "CasADi")]:
        assert must in checked, must
    # every entry for this environment's wheels was checked, and every other entry is for a
    # wheel tag of another platform
    mine = [e for e in ENTRIES if any(e.matches(p.name, p.version, p.wheel_tags) for p in pkgs)]
    assert len(checked) == len(mine)
    assert all(e.wheel_tags for e in ENTRIES if e not in mine)


def test_s1_matplotlib_freetype_is_elected_ftl_in_the_installer(runtime):
    _, comps = runtime
    mpl = next(c for c in comps if c.name == "matplotlib")
    leaves = {lf.id for lf in la.leaves(la.parse_spdx(mpl.elected))}
    assert "FTL" in leaves and "GPL-2.0-or-later" not in leaves
    assert any(k.endswith("freetype-2.14.3-FTL.TXT") for k in mpl.licence_files)
    # the audit's own election is unchanged (fragments re-judge it; see the policy note). The
    # policy pins the wheel's RECORD, so the judge is given the files of the reviewed wheel.
    tag = "cp313-cp313-macosx_11_0_arm64"
    ov = POLICY.find_override("python", "matplotlib", "3.11.2")
    (pin,) = [w for w in ov.wheels if w["tag"] == tag]
    row = la.judge("python", "matplotlib", "3.11.2", la.Detection(None, "test", []), POLICY,
                   True, [tag], la.RecordCheck(pin["record"], 1, []))
    assert "GPL-2.0-or-later" in row.elected


def test_s1_ftl_text_is_freetypes_own():
    text = (REPO / "licenses/texts/freetype-2.14.3-FTL.TXT").read_text()
    assert text.startswith("                    The FreeType Project LICENSE")
    assert "Redistribution in binary form must provide a  disclaimer" in text


def test_s1_casadi_row_names_all_of_casadis_own_object_code(runtime):
    """Issue #102 (d): CasADi's "In this installer" column also names libmatlab_ipc
    (casadi/interfaces/matlab_ipc) and casadi-cli (casadi/core/casadi_cli.cpp), CasADi LGPL
    object code. The *_adaptor libraries are casadi/mockups (MIT) and are not in the row."""
    pkgs, _ = runtime
    res = so.coverage(POLICY, pkgs)
    [row] = [o for o in res.offers if o.package == "casadi" and o.component == "CasADi"]
    for f in ("`casadi/libmatlab_ipc.dylib`", "`casadi/casadi-cli`", "`casadi/_casadi.so`"):
        assert f in row.where, row.where
    assert "adaptor" not in row.where
    casadi = next(p for p in pkgs if p.name == "casadi")
    assert {"casadi/libmatlab_ipc.dylib", "casadi/casadi-cli"} <= set(casadi.files)
    [inv] = [i for i in so.load_inventories(POLICY) if i.matches("casadi", casadi.version, casadi.wheel_tags)]
    assert "casadi/mockups" in inv.evidence and "MIT" in inv.evidence


# ---- S2: archives agree with the locks -------------------------------------------------------
def test_s2_pypi_sdists_match_uv_lock_and_entries_name_locked_versions():
    lock = tomllib.loads((REPO / "uv.lock").read_text())
    locked = {(la.normalize_name(p["name"]), p["version"]): p for p in lock["package"]}
    checked = 0
    for e in ENTRIES:
        for v in e.versions:
            assert (la.normalize_name(e.package), v) in locked, e.label
        for s in e.sources:
            if s.url.startswith("https://files.pythonhosted.org/") and s.file.endswith(".tar.gz"):
                sd = locked[(la.normalize_name(e.package), e.versions[0])]["sdist"]
                assert (sd["url"], sd["hash"]) == (s.url, f"sha256:{s.sha256}"), e.label
                checked += 1
    assert checked >= 5  # casadi x3, certifi, tqdm


def test_s2_one_file_name_one_archive():
    res = so.Result(offers=[so.Offer("python", e.package, e.versions[0], e.component, e.component_version,
                                     e.licence, "", e.sources) for e in ENTRIES if e.mechanism == "offer"])
    files = [a.file for a in so.archives(res)]
    assert len(files) == len(set(files)) and "gcc-13.4.0.tar.xz" in files


# ---- S3: the check fails closed --------------------------------------------------------------
def test_s3_copyleft_without_an_entry_fails_and_an_offer_covers_it():
    pol = _policy_with()
    assert any("python:libx@1.0: ships LGPL-2.1-or-later" in p
               for p in so.coverage(pol, [_pkg()]).problems)
    pol = _policy_with(_offer())
    res = so.coverage(pol, [_pkg(files=["libx/libx.dylib"])])
    assert res.problems == [] and res.offers[0].sources[0].sha256 == SHA


def test_s3_offer_must_name_the_licence_shipped():
    pol = _policy_with(_offer(licence="MPL-2.0", relink=""))
    res = so.coverage(pol, [_pkg(expression="LGPL-2.1-or-later AND MPL-2.0")])
    assert [p for p in res.problems if "LGPL-2.1-or-later" in p] and not [
        p for p in res.problems if "ships MPL-2.0" in p]


def test_s3_election_covers_only_an_or_the_expression_has():
    expr = "MIT AND (FTL OR GPL-2.0-or-later)"
    elected = "MIT AND GPL-2.0-or-later"  # the audit's mechanical choice
    assert so.coverage(_policy_with(), [_pkg("plot", expr, elected)]).problems
    assert so.coverage(_policy_with(_election()), [_pkg("plot", expr, elected)]).problems == []
    # an election for an OR the expression does not have covers nothing
    other = _election(offered="FTL OR GPL-3.0-or-later")
    assert so.coverage(_policy_with(other), [_pkg("plot", expr, elected)]).problems


def test_s3_redistribution_elected_applies_the_election():
    pol = _policy_with(_election())
    ents = so.load_entries(pol)
    got = so.redistribution_elected(pol, ents, "plot", "1.0", [], "MIT AND (FTL OR GPL-2.0-or-later)",
                                    "MIT AND GPL-2.0-or-later")
    assert got == "MIT AND FTL"
    assert so.redistribution_elected(pol, ents, "other", "1.0", [], "MIT", "MIT") == "MIT"


def test_s3_copyleft_wording_needs_an_entry_but_code_does_not_count():
    lgpl = {"LICENSE": "GNU LESSER GENERAL PUBLIC LICENSE\n Version 2.1"}
    res = so.coverage(_policy_with(), [_pkg("pkg", "MIT", texts=lgpl)])
    assert any("licence texts mention copyleft" in p for p in res.problems)
    spdx_table = {"pkg/licenses/_spdx.py": "'LGPL-2.1-only': {...}"}
    assert so.coverage(_policy_with(), [_pkg("pkg", "MIT", texts=spdx_table)]).problems == []
    psf = {"LICENSE": "previously distributed under the GNU General Public License (GPL)"}
    assert so.coverage(_policy_with(), [_pkg("pkg", "PSF-2.0", texts=psf)]).problems == []


def test_s3_files_must_match_the_installed_package():
    pol = _policy_with(_offer())
    assert any("not installed" in p for p in so.coverage(pol, [_pkg(files=["libx/other.so"])]).problems)
    absent = _offer(mechanism="absent", sources=[], relink="", files=["libx/libgpl*"], texts=["L"])
    pol = _policy_with(absent)
    res = so.coverage(pol, [_pkg(expression="MIT", texts={"L": "GPL-3.0-or-later"},
                                 files=["libx/libgpl.dylib"])])
    assert any("says it is absent" in p for p in res.problems)
    res = so.coverage(pol, [_pkg(expression="MIT", texts={"L": "GPL-3.0-or-later"}, files=["libx/a.so"])])
    assert res.problems == [] and res.absent


def test_s3_absent_covers_a_named_licence_only_while_its_files_are_absent():
    """A package's licence can name copyleft code its wheel does not ship (scipy's LICENSE names
    libquadmath, which the Linux aarch64 wheel lacks): an ``absent`` entry with that licence covers
    the leaf while none of its globs match, and is a problem once one does."""
    absent = _offer(mechanism="absent", sources=[], relink="", files=["libx.libs/libquadmath*"],
                    texts=["LICENSE.txt"])
    pkg = dict(expression="BSD-3-Clause AND LGPL-2.1-or-later",
               texts={"LICENSE.txt": "libquadmath: LGPL-2.1-or-later"})
    assert so.coverage(_policy_with(), [_pkg(**pkg, files=["libx/a.so"])]).problems
    res = so.coverage(_policy_with(absent), [_pkg(**pkg, files=["libx/a.so"])])
    assert res.problems == [] and res.absent
    res = so.coverage(_policy_with(absent), [_pkg(**pkg, files=["libx.libs/libquadmath-1.so.0"])])
    assert any("says it is absent" in p for p in res.problems)
    # an absent entry for another licence does not cover the leaf
    other = _offer(mechanism="absent", sources=[], relink="", licence="GPL-3.0-or-later",
                   files=["libx.libs/libquadmath*"], texts=["LICENSE.txt"])
    assert so.coverage(_policy_with(other), [_pkg(**pkg, files=["libx/a.so"])]).problems
    # and without the installed file list nothing can be shown absent
    assert so.coverage(_policy_with(absent), [_pkg(**pkg)]).problems


def test_s3_absent_licence_must_come_from_its_texts_alone():
    """Issue #117: an "absent" entry covers a licence of the package's expression only while no
    other licence text of the package mentions that licence family. A second LGPL text (code the
    wheel may well ship) makes the leaf uncovered, and a text with copyleft wording that no entry
    names fails a package that has no offer."""
    absent = _offer(mechanism="absent", sources=[], relink="", files=["libx.libs/libquadmath*"],
                    texts=["LICENSE.txt"])
    pol = _policy_with(absent)
    own = {"LICENSE.txt": "libquadmath: LGPL-2.1-or-later"}
    pkg = dict(expression="BSD-3-Clause AND LGPL-2.1-or-later", files=["libx/a.so"])
    assert so.coverage(pol, [_pkg(**pkg, texts=own)]).problems == []
    extra = {**own, "libx/vendored/COPYING": "GNU LESSER GENERAL PUBLIC LICENSE\nVersion 2.1"}
    res = so.coverage(pol, [_pkg(**pkg, texts=extra)])
    assert any("ships LGPL-2.1-or-later object code" in p for p in res.problems), res.problems
    assert any("'libx/vendored/COPYING' mentions LGPL" in p for p in res.problems), res.problems
    # a GPL text of another family is not covered either: every copyleft text must be named
    gpl = {**own, "libx/other/LICENSE": "GNU GENERAL PUBLIC LICENSE, version 3"}
    res = so.coverage(pol, [_pkg(**pkg, texts=gpl)])
    assert [p for p in res.problems if "'libx/other/LICENSE' mentions GPL" in p], res.problems
    # a named text the package does not ship is an error
    res = so.coverage(_policy_with({**absent, "texts": ["LICENSE.txt", "GONE"]}), [_pkg(**pkg, texts=own)])
    assert any("names the licence text 'GONE'" in p for p in res.problems), res.problems
    # an absent entry without `texts` does not load
    with pytest.raises(ValueError, match="needs `texts`"):
        so.load_entries(_policy_with({k: v for k, v in absent.items() if k != "texts"}))


def test_s3_entry_for_another_wheel_does_not_cover():
    pol = _policy_with(_offer(wheel_tags=["cp313-cp313-macosx_11_0_arm64"]))
    assert so.coverage(pol, [_pkg(tags=["cp313-cp313-manylinux_2_28_x86_64"])]).problems
    assert so.coverage(pol, [_pkg(tags=["cp313-cp313-macosx_11_0_arm64"])]).problems == []


def test_s3_crates_and_npm():
    crate = so.Crate("selectors", "0.41.0", "MPL-2.0", so.CRATES_IO, "b" * 64)
    res = so.coverage(_policy_with(), [], [crate, so.Crate("serde", "1.0.0", "MIT OR Apache-2.0", None, None)])
    assert res.problems == [] and len(res.offers) == 1
    s = res.offers[0].sources[0]
    assert (s.url, s.sha256) == ("https://static.crates.io/crates/selectors/selectors-0.41.0.crate", "b" * 64)
    res = so.coverage(_policy_with(), [], [so.Crate("x", "1.0.0", "MPL-2.0", "git+https://x", None)])
    assert any("rust:x@1.0.0" in p for p in res.problems)
    res = so.coverage(_policy_with(), [], [], [("lib", "1.0.0", "LGPL-3.0-or-later"), ("ok", "1", "MIT")])
    assert [p for p in res.problems if p.startswith("npm:lib@1.0.0")] and len(res.problems) == 1


def test_s3_desktop_crates_read_cargo_lock():
    lock = so.cargo_lock_checksums((REPO / "desktop/src-tauri/Cargo.lock").read_text())
    src, checksum = lock[("selectors", "0.41.0")]
    assert src == so.CRATES_IO and len(checksum) == 64


def test_s3_absent_files_are_checked_on_disk_too(tmp_path):
    """Issue #102 (c): a file the "absent" entry forbids is refused when it is on disk but not
    in RECORD (planted, or left by a modified wheel), also as a symlink."""
    absent = _offer(mechanism="absent", sources=[], relink="", files=["libx/.dylibs/libgpl*"], texts=["L"])
    pol = _policy_with(absent)
    root = tmp_path / "site-packages"
    (root / "libx" / ".dylibs").mkdir(parents=True)
    (root / "libx" / "a.so").write_bytes(b"x")
    pkg = _pkg(expression="MIT", texts={"L": "GPL-3.0-or-later"}, files=["libx/a.so"])
    pkg.root = root
    assert so.coverage(pol, [pkg]).problems == []
    (root / "libx" / ".dylibs" / "libgpl.0.dylib").write_bytes(b"planted, not in RECORD")
    res = so.coverage(pol, [pkg])
    assert any("says it is absent" in p and "libx/.dylibs/libgpl*" in p for p in res.problems), res.problems
    (root / "libx" / ".dylibs" / "libgpl.0.dylib").unlink()
    (root / "libx" / ".dylibs" / "libgpl.1.dylib").symlink_to(root / "libx" / "a.so")
    assert any("says it is absent" in p for p in so.coverage(pol, [pkg]).problems)
    # nothing to check at all is not a pass
    blind = _pkg(expression="MIT", texts={"L": "GPL-3.0-or-later"}, files=None)
    assert any("could not be read" in p for p in so.coverage(pol, [blind]).problems)


def _pillow_absent(**kw) -> dict:
    e = _offer(package="pillow", component="libimagequant", mechanism="absent", sources=[], relink="",
               licence="GPL-3.0-or-later", files=["PIL/.dylibs/libimagequant*"],
               pil_features=["libimagequant"], texts=["LICENSE"])
    e.update(kw)
    return e


def test_s3_absent_pil_features_must_be_off(tmp_path):
    """Issue #102 (c): statically linked code has no file; the runtime's PIL.features must say
    the absent library is not compiled in, and an unchecked or unknown feature fails."""
    pol = _policy_with(_pillow_absent())

    def pkg(features):
        p = _pkg("pillow", "MIT-CMU", texts={"LICENSE": "GPL-3.0-or-later"}, files=["PIL/x.py"])
        p.root, p.features = tmp_path, features
        return p

    assert so.coverage(pol, [pkg({"libimagequant": False})]).problems == []
    for feats, needle in [({"libimagequant": True}, "is True"), ({"libimagequant": None}, "is None"),
                          ({}, "could not be checked"), (None, "could not be checked")]:
        res = so.coverage(pol, [pkg(feats)])
        assert any(needle in p for p in res.problems), (feats, res.problems)


def test_s3_pil_features_probe_runs_the_given_interpreter():
    """The probe the notices build runs with the bundled runtime's interpreter (here this
    environment's, which has the same Pillow wheel)."""
    assert so.pil_features(Path(sys.executable), ["libimagequant"]) == {"libimagequant": False}
    assert so.pil_features(Path(sys.executable), ["no_such_feature"]) is None  # ValueError: refused
    assert so.pil_features(Path("/nonexistent/python3"), ["libimagequant"]) is None
    pillow = [e for e in ENTRIES if e.package == "pillow" and e.mechanism == "absent"]
    assert pillow and pillow[0].pil_features == ["libimagequant"]


@pytest.mark.parametrize(("change", "message"), [
    ({"package": "libx"}, "belongs to an 'absent' entry of pillow"),
    ({"mechanism": "election", "offered": "FTL OR GPL-2.0-or-later", "elected": "FTL"},
     "belongs to an 'absent' entry of pillow"),
    ({"pil_features": ["lib imagequant"]}, "PIL.features names"),
    ({"pil_features": "libimagequant"}, "PIL.features names"),
])
def test_s4_malformed_pil_features_are_load_errors(change, message):
    with pytest.raises(ValueError, match=message):
        so.load_entries(_policy_with(_pillow_absent(**change)))


# ---- S7: per-package inventories (issue #102 (a)) ----------------------------------------------
def test_s7_the_policys_inventories_match_its_entries():
    """Every package with a [[copyleft]] entry has exactly one inventory for the same versions
    and wheels, naming exactly its entries' components, and no inventory is left over."""
    invs = so.load_inventories(POLICY)
    for e in ENTRIES:
        for v in e.versions:
            for tag in e.wheel_tags or [""]:
                m = [i for i in invs if i.matches(e.package, v, [tag])]
                assert len(m) == 1, (e.label, tag)
                assert e.component in m[0].components, e.label
    for i in invs:
        comps = {e.component for e in ENTRIES if e.package == i.package
                 and set(e.versions) & set(i.versions)
                 and (not e.wheel_tags or not i.wheel_tags or set(e.wheel_tags) & set(i.wheel_tags))}
        assert set(i.components) == comps, (i.package, i.wheel_tags)


def test_s7_inventory_catches_a_removed_bundled_component():
    """The issue's case: two components in one package; removing the second entry (which adds
    an offer row but no licence of the package's own expression) now fails."""
    main = _offer(component="libx", licence="LGPL-2.1-or-later")
    bundled = _offer(component="bundled-ldl", licence="LGPL-2.1-or-later", files=["libx/libldl.dylib"])
    inv = [{"ecosystem": "python", "package": "libx", "versions": ["1.0"], "components": ["libx", "bundled-ldl"],
            "evidence": "test"}]
    files = ["libx/libx.dylib", "libx/libldl.dylib"]
    assert so.coverage(_policy_with(main, bundled, inventories=inv), [_pkg(files=files)]).problems == []
    res = so.coverage(_policy_with(main, inventories=inv), [_pkg(files=files)])
    assert res.problems == ["python:libx@1.0: [[copyleft_inventory]] lists 'bundled-ldl', which no "
                            "[[copyleft]] entry for this package covers"]
    # without any inventory the package is refused instead of passing (what the review found)
    assert so.coverage(_policy_with(main, inventories=[]), [_pkg(files=files)]).problems == [
        "python:libx@1.0: no [[copyleft_inventory]] in licenses/policy.toml lists the copyleft "
        "components this package must cover, so removing one of its [[copyleft]] entries would go unnoticed"]


def test_s7_inventory_refusals():
    entry = _offer()
    inv = {"ecosystem": "python", "package": "libx", "versions": ["1.0"], "components": ["libx"], "evidence": "t"}
    pkg = _pkg(files=["libx/libx.dylib"])
    # an entry the inventory does not name
    other = {**inv, "components": ["something-else"]}
    res = so.coverage(_policy_with(entry, inventories=[other]), [pkg])
    assert any("'libx' is not in the package's [[copyleft_inventory]]" in p for p in res.problems)
    assert any("lists 'something-else'" in p for p in res.problems)
    # two inventories for one package
    res = so.coverage(_policy_with(entry, inventories=[inv, inv]), [pkg])
    assert any("2 [[copyleft_inventory]] tables match" in p for p in res.problems)
    # an inventory with no entry left (all of a package's entries removed)
    res = so.coverage(_policy_with(inventories=[inv]), [_pkg(expression="MIT", files=["libx/libx.dylib"])])
    assert any("lists 'libx'" in p for p in res.problems)
    # copyleft wording alone needs an inventory too
    lgpl = {"LICENSE": "GNU LESSER GENERAL PUBLIC LICENSE"}
    res = so.coverage(_policy_with(inventories=[]), [_pkg("pkg", "MIT", texts=lgpl)])
    assert any("no [[copyleft_inventory]]" in p for p in res.problems)
    # another version is not covered by the inventory
    res = so.coverage(_policy_with(entry, inventories=[{**inv, "versions": ["2.0"]}]), [pkg])
    assert any("no [[copyleft_inventory]]" in p for p in res.problems)


@pytest.mark.parametrize(("change", "message"), [
    ({"components": []}, "non-empty 'components'"),
    ({"components": ["a", "a"]}, "listed twice"),
    ({"versions": ["*"]}, "exact version"),
    ({"ecosystem": "rust"}, "only ecosystem 'python'"),
    ({"extra": 1}, "unknown keys"),
    ({"components": "a"}, "list of non-blank strings"),
    ({"acknowledged_texts": [{"text": "L"}]}, "needs a `text`, a `reason`"),
    ({"acknowledged_texts": [{"text": "L", "reason": "r", "excluded": ["/abs"]}]}, "needs a `text`"),
    ({"acknowledged_texts": [{"text": "L", "reason": "r", "other": 1}]}, "needs a `text`"),
])
def test_s7_malformed_inventories_are_load_errors(change, message):
    inv = {"ecosystem": "python", "package": "libx", "versions": ["1.0"], "components": ["libx"],
           "evidence": "t", **change}
    with pytest.raises(ValueError, match=message):
        so.load_inventories(_policy_with(inventories=[inv]))


# ---- S8: the offer's wording and rows (issue #102 (b), (e)) ------------------------------------
def test_s8_written_offer_is_to_any_third_party():
    """GPL-2.0 §3(b): "Accompany it with a written offer, valid for at least three years, to give
    any third party ...". The offer cites §3(b), so it must be open to any third party, which
    also covers GPL-3.0 §6(b) ("anyone who possesses the object code") and LGPL-2.1 §6(c) ("the
    same user")."""
    text = "\n".join(so.render("9.9.9", "aarch64-apple-darwin", so.Result(), solvers=False))
    flat = " ".join(text.split())
    assert "give any third party the complete corresponding source" in flat
    assert "GPL-2.0 §3(b)" in flat and "anyone who possesses this installer (GPL-3.0 §6(b))" in flat
    assert "they will give anyone who possesses" not in flat
    assert "for a charge no more than their cost of physically performing this distribution" in flat
    # the wording quoted, from a verbatim GPL-2.0 text in the repository
    gpl2 = (REPO / "packaging/components/cad/notices/texts/freeimage-3.18.0/license-gplv2.txt").read_text()
    assert "to give any third party, for a charge no more than your cost" in " ".join(gpl2.split())


def test_s8_proc_macro_crates_are_offered_and_marked_not_linked():
    """Issue #102 (e): cssparser-macros is a proc-macro, run by the compiler and not linked into
    the executable; it keeps its offer row, which says so."""
    macro = so.Crate("cssparser-macros", "0.6.1", "MPL-2.0", so.CRATES_IO, "c" * 64, proc_macro=True)
    lib = so.Crate("cssparser", "0.35.0", "MPL-2.0", so.CRATES_IO, "d" * 64)
    res = so.coverage(_policy_with(), [], [macro, lib])
    rows = {o.package: o.where for o in res.offers}
    assert rows["cssparser-macros"].startswith("not linked into this installer: a procedural macro")
    assert rows["cssparser"] == "the `aeroforge-desktop` executable (statically linked)"
    notices = _load("desktop/scripts/installer_notices.py", "installer_notices_s8")
    meta = {"packages": [
        {"name": "cssparser-macros", "version": "0.6.1", "targets": [{"kind": ["proc-macro"]}]},
        {"name": "cssparser", "version": "0.35.0", "targets": [{"kind": ["lib"]}]},
        {"name": "build-dep", "version": "1.0.0", "targets": [{"kind": ["lib"]}, {"kind": ["custom-build"]}]}]}
    assert notices.proc_macro_crates(meta) == {("cssparser-macros", "0.6.1")}


def test_s8_cssparser_macros_in_the_desktop_lock_is_a_proc_macro():
    """The crate the review named, as cargo metadata reports it for the shipped target."""
    import shutil

    if shutil.which("cargo") is None:
        pytest.skip("cargo not available")
    notices = _load("desktop/scripts/installer_notices.py", "installer_notices_s8b")
    macros = notices.desktop_proc_macros("aarch64-apple-darwin")
    assert any(name == "cssparser-macros" for name, _ in macros)
    assert not any(name == "cssparser" for name, _ in macros)


# ---- S4: load errors -------------------------------------------------------------------------
@pytest.mark.parametrize(("change", "message"), [
    ({"sources": [{"file": "a.tgz", "url": "http://x/a.tgz", "sha256": SHA, "what": "w"}]}, "https URL"),
    ({"sources": [{"file": "a.tgz", "url": "https://x/a.tgz", "sha256": "abc", "what": "w"}]}, "64-hex"),
    ({"sources": [{"file": "d/a.tgz", "url": "https://x/a.tgz", "sha256": SHA, "what": "w"}]}, "plain file name"),
    ({"sources": []}, "needs `sources`"),
    ({"relink": ""}, "needs `relink`"),
    ({"licence": "MIT"}, "source condition"),
    ({"mechanism": "maybe"}, "mechanism must be"),
    ({"versions": ["*"]}, "exact version"),
    ({"versions": "1.0"}, "exact version"),
    ({"ecosystem": "rust"}, "only ecosystem 'python'"),
    ({"surprise": 1}, "unknown keys"),
    ({"evidence": ""}, "non-empty 'evidence'"),
    ({"files": ["/abs"]}, "relative paths"),
])
def test_s4_malformed_offers_are_load_errors(change, message):
    with pytest.raises(ValueError, match=message):
        so.load_entries(_policy_with(_offer(**change)))


@pytest.mark.parametrize(("change", "message"), [
    ({"elected": "MIT"}, "one of the options"),
    ({"offered": "FTL AND GPL-2.0-or-later"}, "upstream OR"),
    ({"offered": "FTL OR LGPL-2.1-or-later", "elected": "LGPL-2.1-or-later"}, "must not carry"),
    ({"files": []}, "needs the `files`"),
    ({"mechanism": "absent"}, "belong to an election"),
])
def test_s4_malformed_elections_are_load_errors(change, message):
    with pytest.raises(ValueError, match=message):
        so.load_entries(_policy_with(_election(**change)))


# ---- S5: installer_notices -------------------------------------------------------------------
def test_s5_installer_notices_fails_on_uncovered_copyleft_and_writes_the_offer(tmp_path, monkeypatch, capsys):
    notices = _load("desktop/scripts/installer_notices.py", "installer_notices_s5")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "RUNTIME.json").write_text(json.dumps({
        "python": "3.13.18", "source": "test", "excluded_extras": {}, "package_modifications": [],
        "interpreter_removals": []}))
    report = {"policy_errors": [], "packages": [
        {"name": "libx", "version": "1.0", "status": la.PASS, "scopes": ["runtime"],
         "expression": "LGPL-2.1-or-later", "elected": "LGPL-2.1-or-later"}]}
    crate = notices.gn.Component("rust", "selectors", "0.41.0", "MPL-2.0", "MPL-2.0", la.PASS,
                                 "crates.io", {}, {}, [])
    monkeypatch.setattr(notices, "rust_components", lambda policy, target: [crate])
    monkeypatch.setattr(notices.gn, "npm_components", lambda policy: [])
    monkeypatch.setattr(notices, "desktop_proc_macros", lambda target: set())
    monkeypatch.setattr(notices, "audit_runtime", lambda policy, rt: (report, []))
    monkeypatch.setattr(notices, "python_components", lambda policy, rt, audited=None: ([], []))
    out = tmp_path / "out"
    monkeypatch.setattr(sys, "argv", ["installer_notices.py", "--runtime", str(runtime), "--target",
                                      "aarch64-apple-darwin", "--out", str(out), "--app-version", "9.9.9"])
    assert notices.main() == 1
    assert "problem: python:libx@1.0: ships LGPL-2.1-or-later object code" in capsys.readouterr().out
    text = (out / "THIRD_PARTY_NOTICES.md").read_text()
    for needle in ("## Corresponding source and written offer", "commit tagged\n`v9.9.9`",
                   "aeroforge-9.9.9-third-party-source-aarch64-apple-darwin.tar", "GPL-3.0 §6(d)",
                   "LGPL-2.1 §4", "MPL-2.0 §3.2(a)", "at least three years",
                   "https://static.crates.io/crates/selectors/selectors-0.41.0.crate"):
        assert needle in text, needle
    man = json.loads((out / "source-offer.json").read_text())
    assert man["bundle"] == "aeroforge-9.9.9-third-party-source-aarch64-apple-darwin.tar"
    assert [a["file"] for a in man["archives"]] == ["selectors-0.41.0.crate"]
    # the offer text is generated, not hand-written in the script
    src = (REPO / "desktop/scripts/installer_notices.py").read_text()
    assert "this is a written offer" not in src and "so.render(" in src


# ---- S6: the release asset -------------------------------------------------------------------
def _manifest(blobs: dict[str, bytes]) -> dict:
    import hashlib

    return {"schema": 1, "bundle": "aeroforge-9.9.9-third-party-source-t.tar",
            "archives": [{"file": n, "url": f"https://example.org/{n}", "sha256": hashlib.sha256(b).hexdigest(),
                          "what": "w"} for n, b in sorted(blobs.items())]}


def test_s6_bundle_verifies_and_is_reproducible(tmp_path):
    tps = _load("scripts/release/third_party_source.py", "third_party_source_s6")
    blobs = {"a-1.tar.gz": b"alpha", "b-2.crate": b"beta"}
    fetched = []

    def fetch(url, dest):
        fetched.append(url)
        dest.write_bytes(blobs[url.rsplit("/", 1)[1]])

    man = _manifest(blobs)
    one = tps.build(man, tmp_path / "o1", tmp_path / "cache", fetch)
    two = tps.build(man, tmp_path / "o2", tmp_path / "cache", fetch)
    assert len(fetched) == 2  # the second build used the verified cache
    assert one.read_bytes() == two.read_bytes()
    with tarfile.open(one) as tf:
        names = tf.getnames()
        sums = tf.extractfile("aeroforge-9.9.9-third-party-source-t/SHA256SUMS").read().decode()
        assert tf.extractfile("aeroforge-9.9.9-third-party-source-t/b-2.crate").read() == b"beta"
    assert names == ["aeroforge-9.9.9-third-party-source-t/" + n
                     for n in ("SHA256SUMS", "SOURCE-OFFER.json", "a-1.tar.gz", "b-2.crate")]
    assert sums.splitlines()[0].endswith("  a-1.tar.gz")


def test_s6_bundle_refuses_a_wrong_archive(tmp_path):
    tps = _load("scripts/release/third_party_source.py", "third_party_source_s6b")
    man = _manifest({"a-1.tar.gz": b"alpha"})
    with pytest.raises(ValueError, match="SHA-256"):
        tps.build(man, tmp_path / "o", tmp_path / "cache", lambda url, dest: dest.write_bytes(b"tampered"))
    assert not list((tmp_path / "o").glob("*.tar")) and not list((tmp_path / "cache").iterdir())
    with pytest.raises(ValueError, match="non-HTTPS"):
        tps._https_fetch("http://example.org/a", tmp_path / "x")
    bad = {**man, "archives": [{**man["archives"][0], "file": "../evil"}]}
    with pytest.raises(ValueError, match="bad archive file name"):
        tps.build(bad, tmp_path / "o", tmp_path / "cache", lambda url, dest: None)


def test_s6_build_target_bundles_the_source_after_the_notices():
    bt = (REPO / "scripts/release/build_target.sh").read_text()
    notices = bt.index("desktop/scripts/installer_notices.py")
    bundle = bt.index("scripts/release/third_party_source.py")
    assert notices < bundle and '--out "$out"' in bt[bundle:bundle + 200]
    assert "desktop/notices-out/source-offer.json" in bt[bundle:bundle + 200]
    assert io  # keep the import used by the tar helpers explicit


# ---- S9: the Linux aarch64 runtime -------------------------------------------------------------
LINUX = REPO / "tests" / "data" / "linux-aarch64-runtime-copyleft.json"
LINUX_TAGS = {"cp311-abi3-manylinux_2_28_aarch64", "cp313-cp313-manylinux_2_27_aarch64",
              "cp313-cp313-manylinux_2_28_aarch64", "cp313-cp313-manylinux_2_26_aarch64"}


def _linux_packages() -> list[so.Package]:
    raw = json.loads(LINUX.read_text())["packages"]
    return [so.Package(p["name"], p["version"], p["expression"], p["elected"], p["wheel_tags"],
                       p["texts"], p["files"], None, p.get("features")) for p in raw]


def test_s9_linux_runtime_is_covered():
    pkgs = _linux_packages()
    by = {la.normalize_name(p.name): p for p in pkgs}
    assert LINUX_TAGS & set(by["casadi"].wheel_tags) and "aarch64" in by["scipy"].wheel_tags[0]
    # the fixture still describes the locked versions
    lock = tomllib.loads((REPO / "uv.lock").read_text())
    locked = {la.normalize_name(p["name"]): p["version"] for p in lock["package"]}
    assert all(locked.get(la.normalize_name(p.name)) == p.version for p in pkgs), [
        (p.name, p.version) for p in pkgs if locked.get(la.normalize_name(p.name)) != p.version]
    res = so.coverage(POLICY, pkgs)
    assert res.problems == []
    linux = [o for o in res.offers if o.package in {"casadi", "scipy", "numpy"}]
    offered = {(o.package, o.component.split(" ")[0]) for o in linux}
    assert {("casadi", "CasADi"), ("casadi", "qpOASES"), ("casadi", "CSparse"), ("casadi", "Eigen"),
            ("casadi", "PIQP"), ("casadi", "GCC"), ("scipy", "GCC"), ("numpy", "GCC")} <= offered
    assert sum(1 for o in linux if o.package == "scipy") == 2  # AlmaLinux 8 and CentOS 7 libgfortran
    assert {(p.name, e.elected) for p, e in res.elections} == {("matplotlib", "FTL"), ("pillow", "FTL")}
    assert {(p.name, e.component.split(" ")[0]) for p, e in res.absent} >= {("scipy", "libquadmath")}
    # nothing of the excluded casadi libraries reached the runtime
    files = set(by["casadi"].files or [])
    ov = POLICY.find_override("python", "casadi", by["casadi"].version)
    assert ov is not None
    excluded = {e["path"] for e in ov.exclusions(by["casadi"].wheel_tags)}
    assert not files & excluded and "casadi/libcoinmetis.so.2" in excluded


def test_s9_dropping_any_linux_entry_uncovers_its_package():
    """As S1 for the Linux wheels: with the Linux [[copyleft_inventory]] tables, removing ANY one
    entry for a Linux wheel (casadi's bundled code, scipy's second GCC runtime, Pillow's "absent"
    entry included) makes its package fail."""
    pkgs = _linux_packages()
    checked = []
    for i, e in enumerate(ENTRIES):
        if not any(e.matches(p.name, p.version, p.wheel_tags) for p in pkgs):
            continue
        res = so.coverage(POLICY, pkgs, entries=ENTRIES[:i] + ENTRIES[i + 1:])
        assert any(p.startswith(f"python:{e.package}@") for p in res.problems), (e.label, res.problems)
        checked.append((e.package, e.component.split(" ")[0]))
    assert len(checked) == 15, checked  # 13 Linux entries + certifi and tqdm (no wheel tags)
    for must in [("casadi", "qpOASES"), ("casadi", "GCC"), ("pillow", "libimagequant,"),
                 ("pillow", "FreeType"), ("numpy", "GCC"), ("scipy", "libquadmath")]:
        assert must in checked, must
    assert checked.count(("scipy", "GCC")) == 2


def test_s9_pillow_absent_entry_checks_pil_features():
    """Pillow's Linux "absent" entry also asks the runtime's PIL.features (as on macOS): the
    fixture records libimagequant as not compiled in, and a runtime reporting it fails."""
    pkgs = _linux_packages()
    pil = next(p for p in pkgs if p.name == "pillow")
    assert pil.features == {"libimagequant": False}
    assert so.coverage(POLICY, pkgs).problems == []
    pil.features = {"libimagequant": True}
    assert any("check_feature('libimagequant')" in p for p in so.coverage(POLICY, pkgs).problems)
    pil.features = None
    assert any("could not be checked" in p for p in so.coverage(POLICY, pkgs).problems)


def test_s9_every_bundled_gcc_runtime_library_is_offered():
    """casadi's own expression does not name the GCC runtime its OpenBLAS needs, so dropping that
    entry is not detectable by licence: every GCC runtime library in a Linux wheel must instead
    match the files of an offer for that package."""
    import fnmatch

    gcc = ("libgfortran", "libquadmath", "libgomp", "libstdc++", "libgcc_s", "libatomic")
    seen, used = [], set()
    for p in _linux_packages():
        offers = [e for e in ENTRIES if e.mechanism == "offer" and e.matches(p.name, p.version, p.wheel_tags)]
        for f in p.files or []:
            if not f.rsplit("/", 1)[-1].startswith(gcc):
                continue
            seen.append(f)
            by = [e for e in offers if any(fnmatch.fnmatchcase(f, g) for g in e.files)]
            assert by, f
            used.update(e.label for e in by)
    assert {f.split("/")[0] for f in seen} == {"casadi", "scipy.libs"}, seen
    # every GCC runtime offer for a Linux wheel names a file that is shipped
    gcc_offers = {e.label for e in ENTRIES if e.mechanism == "offer" and set(e.wheel_tags) & LINUX_TAGS
                  and any(g.rsplit("/", 1)[-1].startswith(gcc) for g in e.files)}
    assert gcc_offers and gcc_offers <= used, gcc_offers - used


@pytest.mark.parametrize("where", ["macos", "linux"])
def test_s10_unrelated_gpl_text_in_an_absent_package_fails(where, request):
    """Issue #117, on the real runtimes: Pillow's "absent" entry names GPL-3.0, LGPL-2.1 and
    GPL-2.0 for libimagequant, FriBiDi and the xz tools. A GPL licence text of something else
    added to the same package must not be acknowledged by it."""
    pkgs = copy.deepcopy(request.getfixturevalue("runtime")[0]) if where == "macos" else _linux_packages()
    assert so.coverage(POLICY, pkgs).problems == []
    pillow = next(p for p in pkgs if la.normalize_name(p.name) == "pillow")
    gpl = (REPO / "licenses" / "texts" / "gcc-14.2.0-COPYING3").read_text()
    pillow.texts = {**pillow.texts, "PIL/vendored/libother/COPYING": gpl}
    res = so.coverage(POLICY, pkgs)
    assert res.problems and all("python:pillow@" in p for p in res.problems), res.problems
    assert any("'PIL/vendored/libother/COPYING' mentions" in p for p in res.problems), res.problems


def test_s11_the_written_offer_names_a_working_contact():
    """Issue #102: the offer used to send readers to "the contact named in the repository's
    README", which named none. It now names the repository's issue tracker itself."""
    text = "\n".join(so.render("0.1.0", "aarch64-apple-darwin", so.Result(offers=[so.Offer(
        "python", "libx", "1.0", "libx", "1.0", "LGPL-2.1-or-later", "`libx`",
        [so.Source("https://example.org/x.tar.gz", SHA, "x.tar.gz", "src")])]), solvers=False))
    flat = " ".join(text.split())
    assert "Ask by opening an issue at https://github.com/bradwasf/aeroforge/issues" in flat, flat
    assert "contact named in the repository's README" not in flat
    # a durable fallback that needs no public issue (the repository's private reporting form)
    assert ("If the issue tracker is closed or unavailable, ask privately through the repository's "
            "Security tab (private vulnerability reporting) at "
            "https://github.com/bradwasf/aeroforge/security/advisories/new.") in flat, flat
    assert "@" not in flat.split("Written offer", 1)[1], "no e-mail address in the offer"


# ---- S12: review of issue #117 -----------------------------------------------------------------
@pytest.mark.parametrize(("text", "family"), [
    ("you can redistribute it and/or modify it under the terms of the GNU General Public License "
     "as published by the Free Software Foundation; either version 2", "GPL"),
    ("This library is distributed under GPLv3.", "GPL"),
    ("Licence: GPL v2+", "GPL"),
    ("released under the General Public Licence, version 3", "GPL"),
    ("This module is licensed under the GPL.", "GPL"),
    ("Parts are under the GNU LGPL v2.1.", "LGPL"),
    ("GNU Affero General Public License", "AGPL"),
    ("Eclipse Public License - v 2.0", "EPL"),
    ("SPDX-License-Identifier: EPL-1.0", "EPL"),
    ("COMMON DEVELOPMENT AND DISTRIBUTION LICENSE (CDDL) Version 1.0", "CDDL"),
    ("SPDX-License-Identifier: CDDL-1.1", "CDDL"),
    ("European Union Public Licence v. 1.2", "EUPL"),
    ("SPDX-License-Identifier: EUPL-1.2", "EUPL"),
    ("governed by the CeCILL-C license under French law", "CECILL"),
])
def test_s12_copyleft_wording_forms_are_recognised(text, family):
    """Issue #117 review: notice forms the first marker set missed ("... as published by the Free
    Software Foundation", "GPLv3", "GPL v2+", "General Public Licence, version 3", "licensed under
    the GPL", "GNU LGPL v2.1"), and the EPL, CDDL, EUPL and CeCILL families."""
    assert so.marker_families({"COPYING": text}) == {"COPYING": {family}}
    # an unacknowledged text with this wording fails a package that is otherwise permissive
    res = so.coverage(_policy_with(), [_pkg("pkg", "MIT", texts={"COPYING": text})])
    assert any("its licence texts mention copyleft licences" in p for p in res.problems), res.problems


@pytest.mark.parametrize("text", [
    "previously distributed under the GNU General Public License (GPL)",  # PSF history
    "the GPL family of licences was considered and rejected",
    "Apache License 2.0 with LLVM Exceptions. ---- LLVM Exceptions to the Apache 2.0 License ---- "
    "In addition, if you combine or link compiled forms of this Software with software that is\n"
    "licensed under the GPLv2 (\"Combined Software\") and if a court of competent jurisdiction "
    "determines that the patent provision (Section 3), the indemnity provision (Section 9) or other "
    "Section of the License conflicts with the conditions of the GPLv2, you may retroactively and "
    "prospectively choose to deem waived or otherwise exclude such Section(s) of the License, but only "
    "in their entirety and only with respect to the Combined Software.",
])
def test_s12_mentions_that_license_nothing_are_not_copyleft_wording(text):
    """The LLVM exception's GPLv2 clause (libc++, pyarrow) names the GPL without licensing anything
    under it; neither do the PSF history's or a passing mention of the GPL."""
    assert so.marker_families({"LICENSE": text}) == {}


def test_s12_an_absent_entry_needs_a_text_of_its_licence_family():
    """Issue #117 review: an "absent" entry whose `texts` do not mention its licence family at
    all (here an LGPL entry naming only an MPL text) does not account for the LGPL leaf."""
    absent = _offer(mechanism="absent", sources=[], relink="", files=["libx.libs/libquadmath*"],
                    texts=["MPL.txt"])
    pkg = _pkg(expression="BSD-3-Clause AND LGPL-2.1-or-later", files=["libx/a.so"],
               texts={"MPL.txt": "Mozilla Public License Version 2.0"})
    res = so.coverage(_policy_with(absent), [pkg])
    assert any("LGPL-2.1-or-later" in p for p in res.problems), res.problems
    # naming the text that describes the absent LGPL code covers it
    ok = _offer(mechanism="absent", sources=[], relink="", files=["libx.libs/libquadmath*"],
                texts=["LICENSE.txt"])
    pkg.texts = {"LICENSE.txt": "libquadmath: GNU LESSER GENERAL PUBLIC LICENSE Version 2.1"}
    assert so.coverage(_policy_with(ok), [pkg]).problems == []


@pytest.mark.parametrize("where", ["macos", "linux"])
def test_s12_a_new_native_library_in_an_absent_package_fails(where, request, tmp_path):
    """Issue #117 review: Pillow's elected expression is MIT-CMU, so with a GPL heading inside the
    licence text its absent entry already names, a new GPL library in the wheel passed every other
    check. Every native binary of a package with an "absent" entry must now be on its inventory's
    `native` list."""
    pkgs = copy.deepcopy(request.getfixturevalue("runtime")[0]) if where == "macos" else _linux_packages()
    pillow = next(p for p in pkgs if la.normalize_name(p.name) == "pillow")
    assert pillow.elected == "MIT-CMU" and so.coverage(POLICY, pkgs).problems == []
    lic = next(k for k in pillow.texts if k.endswith("LICENSE") and not k.startswith("AeroForge"))
    pillow.texts = {**pillow.texts, lic: pillow.texts[lic] + "\n\nlibnewgpl\n\nGNU GENERAL PUBLIC "
                    "LICENSE\nVersion 3, 29 June 2007\n"}
    libs = "PIL/.dylibs" if where == "macos" else "pillow.libs"
    pillow.files = [*pillow.files, f"{libs}/libnewgpl.dylib"]
    res = so.coverage(POLICY, pkgs)
    assert res.problems == [f"python:pillow@{pillow.version}: native binary '{libs}/libnewgpl.dylib' "
                            "is not in its [[copyleft_inventory]] `native` list (a new library may "
                            "hold copyleft code the 'absent' entry rules out)"], res.problems


def test_s12_native_binaries_on_disk_count_and_globs_cover_only_extension_modules(tmp_path):
    """A library planted on disk (not in RECORD) is found too, and a package with an "absent"
    entry and no `native` list fails."""
    absent = _offer(mechanism="absent", sources=[], relink="", files=["libx/libgpl*"], texts=["L"])
    pkg = _pkg(expression="MIT", texts={"L": "GPL-3.0-or-later"}, files=["libx/a.so", "libx/m.py"])
    pkg.root = tmp_path
    (tmp_path / "libx" / "sub").mkdir(parents=True)
    (tmp_path / "libx" / "a.so").write_bytes(b"x")
    assert so.coverage(_policy_with(absent), [pkg]).problems == []
    (tmp_path / "libx" / "sub" / "libother.so.1").write_bytes(b"planted")
    res = so.coverage(_policy_with(absent), [pkg])
    assert any("native binary 'libx/sub/libother.so.1'" in p for p in res.problems), res.problems
    inv = {"ecosystem": "python", "package": "libx", "versions": ["1.0"], "components": ["libx"],
           "evidence": "t"}
    res = so.coverage(_policy_with(absent, inventories=[inv]), [pkg])
    assert any("must list its native binaries in `native`" in p for p in res.problems), res.problems
    # an extension-module glob covers the package's own modules, nested ones included
    ext = {**inv, "native": ["libx/*.cpython-313-darwin.so"]}
    (tmp_path / "libx" / "sub" / "libother.so.1").unlink()
    (tmp_path / "libx" / "a.so").unlink()
    (tmp_path / "libx" / "sub" / "m.cpython-313-darwin.so").write_bytes(b"x")
    pkg.files = ["libx/m.py"]
    assert so.coverage(_policy_with(absent, inventories=[ext]), [pkg]).problems == []


@pytest.mark.parametrize("native", [["libx/*"], ["libx/.dylibs/*.dylib"], ["libx/lib*.so"], ["/abs/a.so"],
                                    ["../a.so"], "libx/a.so"])
def test_s12_native_lists_name_files_not_wildcards(native):
    inv = {"ecosystem": "python", "package": "libx", "versions": ["1.0"], "components": ["libx"],
           "evidence": "t", "native": native}
    with pytest.raises(ValueError, match="`native` must list relative paths"):
        so.load_inventories(_policy_with(inventories=[inv]))


def test_s12_offer_packages_must_name_every_copyleft_text():
    """Issue #117 review: the named-text check applies to packages with an offer as well. casadi
    offers CasADi and four bundled libraries, yet its wheel carries the licences of more vendored
    code (Ipopt, MUMPS, ...); a text no entry names fails unless the package's inventory
    acknowledges it with a reason."""
    entry = _offer(texts=["libx/COPYING.LIB"])
    inv = {"ecosystem": "python", "package": "libx", "versions": ["1.0"], "components": ["libx"],
           "evidence": "t"}
    texts = {"libx/COPYING.LIB": "GNU LESSER GENERAL PUBLIC LICENSE Version 2.1",
             "libx/vendored/solver/LICENSE": "Eclipse Public License - v 2.0"}
    pkg = _pkg(files=["libx/libx.dylib"], texts=texts)
    res = so.coverage(_policy_with(entry, inventories=[inv]), [pkg])
    assert res.problems == ["python:libx@1.0: the licence text 'libx/vendored/solver/LICENSE' mentions "
                            "EPL and no [[copyleft]] entry of the package names it in `texts` (nor its "
                            "[[copyleft_inventory]] in `acknowledged_texts`)"], res.problems
    acked = {**inv, "acknowledged_texts": [{"text": "libx/vendored/solver/LICENSE", "reason": "r"}]}
    assert so.coverage(_policy_with(entry, inventories=[acked]), [pkg]).problems == []
    # an acknowledged text the package does not ship
    gone = {**inv, "acknowledged_texts": [{"text": "libx/other/LICENSE", "reason": "r"}]}
    res = so.coverage(_policy_with(entry, inventories=[gone]), [pkg])
    assert any("acknowledges the licence text 'libx/other/LICENSE', which the package does not ship"
               in p for p in res.problems), res.problems


def test_s12_acknowledged_excluded_code_must_be_excluded_by_the_override():
    """An acknowledgement that says the code is removed from bundles names path prefixes; each
    must start a bundle_exclude path of the package's override for its wheels (casadi's)."""
    tag = "cp311-abi3-macosx_11_0_arm64"
    pkg = _pkg("casadi", "LGPL-3.0-or-later", files=["casadi/libcasadi.3.7.dylib"], tags=[tag],
               texts={"casadi/include/licenses/ipopt-external/LICENSE": "Eclipse Public License - v 2.0"})
    pkg.version = "3.8.2"
    entry = _offer(package="casadi", versions=["3.8.2"], component="CasADi", wheel_tags=[tag],
                   licence="LGPL-3.0-or-later", files=["casadi/libcasadi.3.7.dylib"])
    def inv(excluded):
        return {"ecosystem": "python", "package": "casadi", "versions": ["3.8.2"], "wheel_tags": [tag],
                "components": ["CasADi"], "evidence": "t", "acknowledged_texts": [{
                    "text": "casadi/include/licenses/ipopt-external/LICENSE", "reason": "r",
                    "excluded": excluded}]}
    assert so.coverage(_policy_with(entry, inventories=[inv(["casadi/libipopt"])]), [pkg]).problems == []
    res = so.coverage(_policy_with(entry, inventories=[inv(["casadi/libnotexcluded"])]), [pkg])
    assert res.problems == ["python:casadi@3.8.2: [[copyleft_inventory]] acknowledges "
                            "'casadi/include/licenses/ipopt-external/LICENSE' as code that bundles "
                            "exclude, but no bundle_exclude path starts with 'casadi/libnotexcluded'"]


def test_s12_the_policys_acknowledged_texts_name_excluded_code():
    """Every acknowledged text of the real policy has a reason, and every one but the ProxQP
    build-tooling licence is for code the override removes from bundles."""
    acks = [(i.package, a) for i in so.load_inventories(POLICY) for a in i.acknowledged_texts]
    assert acks and all(a["reason"] for _, a in acks)
    unexcluded = {a["text"] for _, a in acks if not a.get("excluded")}
    assert unexcluded == {"casadi/include/licenses/proxqp-external/cmake-module/LICENSE"}, unexcluded
