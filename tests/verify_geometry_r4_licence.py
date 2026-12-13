"""Round-4 re-check of the licence tooling after 3ace7c4 (fourth independent verifier).

Expectations: validation/reports/geometry-verification.md §13.1, rows L1–L4 (committed before
any check was run). Offline and fast: the 14 reviewed wheels were downloaded and digested
outside the suite (§13.3); here the documented `record` definition is re-implemented
independently and the installed-file check is attacked on a synthetic distribution in
``tmp_path`` (never the real environment).

Defects found are strict xfails named R4-L<n>.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import importlib.metadata as im
import io
import json
import os
import tomllib
from pathlib import Path

import license_audit as la
import pytest

ROOT = Path(__file__).resolve().parents[1]
MAC_TAG = "cp313-cp313-macosx_11_0_arm64"


def _b64(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _my_digest(record_text: str) -> str:
    """The documented `record` definition, written from docs/licensing-compliance.md, not from
    `license_audit.py`: SHA-256 of the compact JSON of the sorted (path, hash, size) rows,
    without installer files (INSTALLER, REQUESTED, direct_url.json, uv_cache.json), the RECORD
    files themselves and anything under __pycache__."""
    skip = {"INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json", "RECORD", "RECORD.jws",
            "RECORD.p7s"}  # fmt: skip
    rows = []
    for row in csv.reader(io.StringIO(record_text)):
        if not row:
            continue
        p = row[0].split("/")
        if "__pycache__" in p or (len(p) == 2 and p[0].endswith(".dist-info") and p[1] in skip):
            continue
        rows.append(row)
    return hashlib.sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).hexdigest()


# ===================================================================================== L1
def _pins() -> dict[str, dict]:
    raw = tomllib.loads((ROOT / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    return {o["name"]: o for o in raw["override"] if o.get("wheels")}


@pytest.mark.parametrize("name", ["cadquery-ocp", "vtk"])
def test_l1_installed_record_digest_is_the_reviewed_macos_wheel(name):
    """Tolerance: exact. Independent digest == audit digest == the policy's entry for the
    installed wheel's tag (the macOS arm64 entry on the reviewing host: the reviewed wheel's
    digest, recomputed from the downloaded wheel in §13.3). The entry is looked up by the
    installed WHEEL tags; an installed wheel with no reviewed entry (e.g. win_amd64, inventoried
    in the policy evidence but needs-review) must be reported needs-review by the audit, and the
    test then xfails with that reason: it never passes."""
    try:
        dist = im.distribution(name)
    except im.PackageNotFoundError:
        pytest.skip(f"{name} (cad extra) not installed")
    rec = Path(str(dist._path)) / "RECORD"  # type: ignore[attr-defined]
    text = rec.read_text(encoding="utf-8")
    mine = _my_digest(text)
    assert mine == la.record_digest(la.record_rows(text))
    pin = _pins()[name]
    assert dist.version in pin["versions"]
    tags = la.read_dist_info(dist).wheel_tags
    listed = [w for w in pin["wheels"] if w["tag"] in tags]
    if not listed:
        policy = la.Policy.load()
        ov = policy.find_override("python", name, dist.version)
        got = la.judge(
            "python",
            name,
            dist.version,
            la.Detection(ov.expression, "metadata", []),
            policy,
            True,
            tags,
            la.check_installed_record(rec.parent),
        )
        assert got.status == la.NEEDS_REVIEW and not got.acknowledged, got
        pytest.xfail(
            f"needs-review: {name} {dist.version} wheel {tags} has no reviewed `wheels` "
            f"entry (installed RECORD digest {mine}); see the policy evidence"
        )
    assert all("record" in w for w in listed)
    assert mine in {w["record"] for w in listed}
    if MAC_TAG in tags:
        (w,) = [w for w in pin["wheels"] if w["tag"] == MAC_TAG]
        assert mine == w["record"]


def test_l1_my_digest_matches_the_audit_on_edge_rows():
    """Installer rows, __pycache__ rows, CRLF line endings and row order do not change either
    digest; a changed hash does. Tolerance: exact."""
    base = "pkg/a.py,sha256=AAA,1\npkg/b.so,sha256=BBB,2\npkg-1.0.dist-info/METADATA,sha256=C,3\n"
    noisy = (
        "pkg/b.so,sha256=BBB,2\r\npkg-1.0.dist-info/INSTALLER,sha256=x,3\r\n"
        "pkg/__pycache__/a.cpython-313.pyc,,\r\npkg-1.0.dist-info/RECORD,,\r\n"
        "pkg-1.0.dist-info/METADATA,sha256=C,3\r\npkg/a.py,sha256=AAA,1\r\n"
    )
    for t in (base, noisy):
        assert _my_digest(t) == la.record_digest(la.record_rows(t)) == _my_digest(base)
    assert _my_digest(base.replace("BBB", "BBC")) != _my_digest(base)


# ===================================================================================== L2
def _two(name2: str) -> la.Policy:
    raw = tomllib.loads((ROOT / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    cq = next(o for o in raw["override"] if o["name"] == "cadquery-ocp")
    bypass = {"ecosystem": "python", "name": name2, "versions": ["9.9"], "expression": "MIT",
              "evidence": "bypass attempt"}  # fmt: skip
    raw["override"] = [cq, bypass]
    return la.Policy.from_dict(raw)


@pytest.mark.parametrize("variant", ["CadQuery_OCP", "cadquery.ocp", "CADQUERY-OCP"])
def test_l2_second_override_under_a_name_variant_is_a_policy_error(variant):
    """A second override spelled differently is the same package (PEP 503 normalisation): a
    policy error, and no override of cadquery-ocp applies to any version (needs-review)."""
    p = _two(variant)
    assert p.errors and ("python", "cadquery-ocp") in p.conflicted
    for v in ("8.0.1.1.0", "9.9"):
        got = la.judge("python", "cadquery-ocp", v, la.Detection("Apache-2.0", "metadata", []), p,
                       True, [MAC_TAG])  # fmt: skip
        assert got.status == la.NEEDS_REVIEW and not got.acknowledged, v


# ===================================================================================== L3
def _install(site: Path, files: dict[str, bytes]) -> Path:
    """A synthetic installed distribution `some_pkg` 1.0 in ``site`` with a correct RECORD."""
    di = site / "some_pkg-1.0.dist-info"
    rows = []
    for rel, data in files.items():
        f = site / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        rows.append(f"{rel},{_b64(data)},{len(data)}")
    di.mkdir(parents=True, exist_ok=True)
    (di / "METADATA").write_bytes(b"Metadata-Version: 2.1\nName: some-pkg\nVersion: 1.0\n")
    rows.append(f"some_pkg-1.0.dist-info/METADATA,{_b64((di / 'METADATA').read_bytes())},"
                f"{(di / 'METADATA').stat().st_size}")  # fmt: skip
    rows.append("some_pkg-1.0.dist-info/RECORD,,")
    (di / "RECORD").write_text("\n".join(rows) + "\n")
    return di


FILES = {"some_pkg/__init__.py": b"import ctypes\n", "some_pkg/.dylibs/libfoo.dylib": b"\0foo"}


@pytest.fixture
def site(tmp_path: Path) -> tuple[Path, Path]:
    s = tmp_path / "site"
    _install(s, FILES)
    out = tmp_path / "outside"
    out.mkdir()
    (out / "libevil.dylib").write_bytes(b"evil")
    return s, out


def test_l3_clean_synthetic_install_has_no_problems(site):
    s, _ = site
    rc = la.check_installed_record(s / "some_pkg-1.0.dist-info")
    assert rc is not None and rc.problems == [] and rc.n_files == 3


def test_l3_symlinked_file_to_outside_is_reported(site):
    s, out = site
    os.symlink(out / "libevil.dylib", s / "some_pkg/.dylibs/libevil.dylib")
    rc = la.check_installed_record(s / "some_pkg-1.0.dist-info")
    assert rc is not None and any("libevil" in p for p in rc.problems)


def test_l3_listed_file_replaced_by_symlink_to_modified_copy_is_reported(site):
    s, out = site
    f = s / "some_pkg/.dylibs/libfoo.dylib"
    (out / "foo2").write_bytes(f.read_bytes() + b"!")
    f.unlink()
    os.symlink(out / "foo2", f)
    rc = la.check_installed_record(s / "some_pkg-1.0.dist-info")
    assert rc is not None and any("differs" in p for p in rc.problems)


# R4-L1 fixed (implementer, §14): the walk follows symlinked directories (os.walk with
# followlinks, a real-path loop guard) and reports each one, and every file under it that
# the RECORD does not list.
def test_r4_l1_symlinked_directory_inside_the_package_is_reported(site):
    s, out = site
    os.symlink(out, s / "some_pkg/.dylibs/extra")
    rc = la.check_installed_record(s / "some_pkg-1.0.dist-info")
    assert rc is not None and rc.problems, "unlisted libevil.dylib behind a symlinked dir"


# R4-L1 fixed (implementer, §14): a file under __pycache__ must be the bytecode of a
# listed, verified source (name, magic number, and the code object compared with a fresh
# compile of that source); anything else is reported.
def test_r4_l1_non_bytecode_file_in_pycache_is_reported(site):
    s, _ = site
    (s / "some_pkg/__pycache__").mkdir()
    (s / "some_pkg/__pycache__/libevil.dylib").write_bytes(b"evil")
    rc = la.check_installed_record(s / "some_pkg-1.0.dist-info")
    assert rc is not None and rc.problems


def test_l3_namespace_file_of_another_distribution_fails_safe(site):
    """A file another distribution owns inside some_pkg/ (namespace sharing) is reported as
    "not in RECORD": a false positive, but on the safe side (needs-review, the gate fails and
    a human looks). Recorded as a nit, not a defect."""
    s, _ = site
    (s / "some_pkg/py.typed").write_text("")
    rc = la.check_installed_record(s / "some_pkg-1.0.dist-info")
    assert rc is not None and any("py.typed: not in RECORD" in p for p in rc.problems)
