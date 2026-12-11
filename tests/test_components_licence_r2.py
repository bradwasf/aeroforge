"""Round-2 licence fixes: ``-l`` resolution in the static-link check (R2-L2), compiled-in
third-party sources and expression coverage of ``NOTICES.json`` (R2-L1)."""

from __future__ import annotations

import io
import json
import re
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402
import build_solver  # noqa: E402

FOO = [{"name": "foo", "archive": r"libfoo\.a$", "licence": "MIT", "licence_files": ["x"]}]


def _log(tmp: Path, *lines: str) -> Path:
    log = tmp / "arglog.txt"
    log.write_text("".join(f"{tmp}\t{ln}\n" for ln in lines))
    return log


def _lib(d: Path, *names: str) -> None:
    """Files with the content the linker judges by (R3-L1): an archive, a text stub or an ELF."""
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_bytes(b"!<arch>\n" if n.endswith(".a") else
                            b"--- !tapi-tbd\n" if n.endswith(".tbd") else b"\x7fELF\x02\x01\x01")


@pytest.mark.parametrize(("linker", "files", "static"), [
    ("ld64", ("libfoo.dylib", "libfoo.a"), False),   # shared wins inside one directory
    ("ld64", ("libfoo.tbd", "libfoo.a"), False),
    ("ld64", ("libfoo.a",), True),                  # the archive fallback (R2-L2)
    ("gnu", ("libfoo.so", "libfoo.a"), False),
    ("gnu", ("libfoo.dylib", "libfoo.a"), True),    # GNU ld does not look for .dylib
    ("gnu", ("libfoo.a",), True),
])
def test_dash_l_resolves_like_the_linker(tmp_path: Path, linker: str, files: tuple[str, ...],
                                         static: bool) -> None:
    _lib(tmp_path / "L", *files)
    log = _log(tmp_path, "cc -o p a.o -LL -lfoo")
    if static:
        with pytest.raises(SystemExit, match=r"-lfoo -> .*libfoo\.a"):
            build_solver.check_static_links(log, [], linker=linker)
        assert build_solver.check_static_links(log, FOO, linker=linker)["used"] == ["foo"]
    else:
        assert build_solver.check_static_links(log, [], linker=linker)["used"] == []


def test_first_directory_holding_the_library_wins(tmp_path: Path) -> None:
    _lib(tmp_path / "A", "libfoo.a")
    _lib(tmp_path / "B", "libfoo.dylib")
    with pytest.raises(SystemExit, match="not declared"):
        build_solver.check_static_links(_log(tmp_path, "cc -o p a.o -L A -LB -lfoo"), [], linker="ld64")
    assert build_solver.check_static_links(_log(tmp_path, "cc -o p a.o -LB -LA -lfoo"), [],
                                           linker="ld64")["used"] == []


@pytest.mark.parametrize("args", ["-Wl,-Bstatic -LL -lfoo", "-Wl,-Bstatic,-LL,-lfoo",
                                  "-LL -Wl,--library=foo -Wl,-Bstatic"])
def test_bstatic_and_wl_forms(tmp_path: Path, args: str) -> None:
    _lib(tmp_path / "L", "libfoo.so", "libfoo.a")
    decl = [*FOO, {"name": "bstatic", "flag": "-Bstatic", "licence": "MIT", "licence_files": ["x"]}]
    log = _log(tmp_path, f"cc -o p a.o {args}")
    res = build_solver.check_static_links(log, decl, linker="gnu")
    assert res["used"] == (["bstatic", "foo"] if args.index("Bstatic") < args.index("foo") else ["bstatic"])


@pytest.mark.parametrize(("arg", "ok"), [("-l:libfoo.a", False), ("-l:libfoo.so.1", True)])
def test_gnu_colon_form(tmp_path: Path, arg: str, ok: bool) -> None:
    _lib(tmp_path, "libfoo.a", "libfoo.so.1")
    log = _log(tmp_path, f"gcc -o p a.o -L. {arg}")
    if ok:
        assert build_solver.check_static_links(log, [], linker="gnu")["used"] == []
    else:
        with pytest.raises(SystemExit, match=re.escape(arg)):
            build_solver.check_static_links(log, [], linker="gnu")


def test_unresolved_dash_l_fails_closed_except_os_libraries(tmp_path: Path) -> None:
    assert build_solver.check_static_links(_log(tmp_path, "cc -o p a.o -lm -lpthread"), [],
                                           linker="gnu")["used"] == []
    with pytest.raises(SystemExit, match="compiler's own directories"):
        build_solver.check_static_links(_log(tmp_path, "gfortran -o p a.o -lgfortran"), [], linker="gnu")
    with pytest.raises(SystemExit, match="no recorded working directory"):
        log = tmp_path / "old.txt"
        log.write_text("cc -o p a.o -L. -lfoo\n")          # a log line without a working directory
        build_solver.check_static_links(log, [], linker="gnu")


def test_container_paths_are_mapped_to_the_host(tmp_path: Path) -> None:
    _lib(tmp_path / "tools" / "lib", "libfoo.a")
    log = tmp_path / "arglog.txt"
    log.write_text("/w/build\tgcc -o p a.o -L../tools/lib -lfoo\n")
    with pytest.raises(SystemExit, match=r"libfoo\.a"):
        build_solver.check_static_links(log, [], linker="gnu", path_map={"/w": tmp_path})


# ---- R2-L1: compiled-in third-party sources ---------------------------------------------------
def _tgz(tmp: Path, data: bytes) -> Path:
    p = tmp / "up.tgz"
    with tarfile.open(p, "w:gz") as tf:
        ti = tarfile.TarInfo("up/src/lapack.f")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    return p


def test_compiled_source_must_be_pinned_compiled_and_present(tmp_path: Path) -> None:
    import hashlib

    data = b"      SUBROUTINE DGETRF\n"
    tgz = _tgz(tmp_path, data)
    decl = [{"name": "LAPACK", "licence": "BSD-3-Clause", "licence_files": ["l"],
             "compiled_source": {"upstream_member": "up/src/lapack.f",
                                 "sha256": hashlib.sha256(data).hexdigest(), "symbols": ["dgetrf_"]}}]
    log = _log(tmp_path, "gfortran -c ../src/lapack.f", "gfortran -o p lapack.o")
    nm = "0000000100000000 T _dgetrf_\n"
    assert build_solver.check_compiled_sources(decl, tgz, log, nm) == ["LAPACK"]
    assert build_solver.check_compiled_sources(decl, tgz, log, nm.replace("_dgetrf_", "dgetrf_")) == ["LAPACK"]
    with pytest.raises(SystemExit, match="not defined in the binary"):
        build_solver.check_compiled_sources(decl, tgz, log, "0 U _dgetrf_\n")
    with pytest.raises(SystemExit, match="was not compiled"):
        build_solver.check_compiled_sources(decl, tgz, _log(tmp_path, "gfortran -o p x.o"), nm)
    bad = [{**decl[0], "compiled_source": {**decl[0]["compiled_source"], "sha256": "0" * 64}}]
    with pytest.raises(SystemExit, match="pinned SHA-256"):
        build_solver.check_compiled_sources(bad, tgz, log, nm)


def _notices(tmp: Path, expr: str, statics: list[dict], program: str | None = "GPL-2.0-or-later") -> list[str]:
    (tmp / "COPYING").write_text("x")
    (tmp / "LICENSE").write_text("x")
    (tmp / binscan.NOTICES_FILE).write_text(json.dumps({
        "format": binscan.NOTICES_FORMAT, "licence": expr, "licence_files": ["COPYING"],
        **({"program_licence": program} if program is not None else {}),
        "static_libraries": statics, "bundled_libraries": []}))
    return binscan.check_notices(tmp, {"COPYING", "LICENSE", binscan.NOTICES_FILE}, [])


def test_every_licence_in_the_expression_needs_a_notice_entry(tmp_path: Path) -> None:
    expr = "GPL-2.0-or-later AND BSD-3-Clause AND GPL-3.0-or-later WITH GCC-exception-3.1"
    gcc = {"name": "libgcc", "licence": "GPL-3.0-or-later WITH GCC-exception-3.1", "licence_files": ["LICENSE"]}
    lapack = {"name": "LAPACK", "licence": "BSD-3-Clause", "licence_files": ["LICENSE"]}
    assert _notices(tmp_path, expr, [gcc, lapack]) == []
    probs = _notices(tmp_path, expr, [gcc])
    assert len(probs) == 1 and "licence BSD-3-Clause" in probs[0], probs
    assert _notices(tmp_path, "(GPL-2.0-or-later)", []) == []


@pytest.mark.parametrize(("expr", "statics", "missing"), [
    # ids compared exactly, not as substrings (R3-L2)
    ("GPL-2.0-or-later AND BSD-3-Clause", [("x", "not BSD-3-Clause; vendor terms")], ["BSD-3-Clause"]),
    ("GPL-2.0-or-later AND GPL-3.0-or-later", [("y", "LGPL-3.0-or-later")], ["GPL-3.0-or-later"]),
    ("GPL-2.0-or-later AND GPL-3.0-or-later WITH GCC-exception-3.1", [("z", "GPL-3.0-or-later")],
     ["GPL-3.0-or-later WITH GCC-exception-3.1"]),
    # the program's own licence is named, not taken from the first position
    ("BSD-3-Clause AND GPL-2.0-or-later", [], ["BSD-3-Clause"]),
    # OR: one alternative carried is enough; none carried names the group
    ("GPL-2.0-or-later AND (MIT OR Apache-2.0)", [("m", "MIT")], []),
    ("GPL-2.0-or-later AND (MIT OR Apache-2.0)", [], ["(MIT OR Apache-2.0)"]),
    # prose in "licence" carries nothing; "spdx" states what it carries
    ("GPL-2.0-or-later AND LGPL-2.1-or-later", [("p", "LGPL-2.0-or-later (distributed under LGPL-2.1-or-later)")],
     ["LGPL-2.1-or-later"]),
])
def test_coverage_compares_parsed_licence_ids(tmp_path: Path, expr: str, statics: list, missing: list) -> None:
    entries = [{"name": n, "licence": lic, "licence_files": ["LICENSE"]} for n, lic in statics]
    probs = [p for p in _notices(tmp_path, expr, entries) if "has no notice entry" in p]
    assert [p.split("licence ", 1)[1].split(" of ", 1)[0] for p in probs] == missing, probs


def test_spdx_field_carries_the_ids_and_program_licence_is_required(tmp_path: Path) -> None:
    prose = {"name": "p", "licence": "LGPL-2.0-or-later (distributed under LGPL-2.1-or-later)",
             "spdx": "LGPL-2.1-or-later", "licence_files": ["LICENSE"]}
    assert _notices(tmp_path, "GPL-2.0-or-later AND LGPL-2.1-or-later", [prose]) == []
    bad = {**prose, "spdx": "LGPL 2.1"}
    assert any("is not an SPDX expression" in p for p in _notices(tmp_path, "GPL-2.0-or-later", [bad]))
    assert any("program_licence (the program's own licence) is not named" in p
               for p in _notices(tmp_path, "GPL-2.0-or-later", [], program=None))
    assert any("program_licence 'MIT' is not a top-level operand" in p
               for p in _notices(tmp_path, "GPL-2.0-or-later", [], program="MIT"))
    assert any("is not an SPDX expression" in p for p in _notices(tmp_path, "GPL-2.0-or-later AND", []))


@pytest.mark.parametrize("cid", ["xfoil", "avl"])
def test_every_licence_in_each_solver_expression_is_declared_with_shipped_text(cid: str) -> None:
    """Definition-level form of the payload check: the build cannot produce a NOTICES.json that
    misses a licence of the component's policy expression (ids compared exactly, R3-L2)."""
    d = json.loads((ROOT / "packaging" / "components" / f"{cid}.json").read_text())
    pol = (ROOT / "licenses" / "policy.toml").read_text()
    m = re.search(rf'name = "{cid}"\nversions = \[[^\]]*\]\nexpression = "([^"]+)"', pol)
    assert m
    b = d["build"]
    shipped = {*b["licence_texts"], *b["gcc_licence_texts"], "NOTICE.txt"}
    assert "COPYING" in shipped
    tree = binscan.parse_spdx(m.group(1))
    leaves = binscan.spdx_leaves(tree)
    assert binscan.spdx_leaves(binscan.parse_spdx(b["program_licence"])) <= leaves
    # one licence id, and a top-level operand of the policy expression (R4-L5)
    prog = binscan.parse_spdx(b["program_licence"])
    assert prog is not None and prog[0] == "leaf"
    assert prog in (tree[1] if tree[0] == "and" else [tree]), (cid, b["program_licence"], m.group(1))
    for lic in leaves - binscan.spdx_leaves(binscan.parse_spdx(b["program_licence"])):
        hits = [s for s in b["static_libraries"]
                if lic in binscan.spdx_leaves(binscan.parse_spdx(s.get("spdx", s["licence"])))]
        assert hits and all(set(s["licence_files"]) <= shipped for s in hits), (cid, lic)
