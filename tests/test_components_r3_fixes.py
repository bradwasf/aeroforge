"""Round-3 fixes beyond the verifier's own tests (validation/reports/components-verification.md,
Round 3): R3-L1 (the linker's own map), R3-B1, R3-S1, R3-S2, the plan-bound update, the
D7 platform message and GitHub Releases distribution."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.parse
from pathlib import Path

import _build_host as build_host
import pytest
from _build_host import build_host_only
from components_helpers import HttpsServer, Publisher, ThrowawayCA
from verify_components_r2_binscan import LINUX, _problems, elf
from verify_components_r2_service import _client
from verify_components_r2_store import _hdr, _pad, _pax_record

from aeroforge.components import distribution
from aeroforge.components.archive import _BoundedTarInfo, extract_tar
from aeroforge.components.errors import ConflictError, UnsafeArchiveError
from aeroforge.components.manager import plan_digest
from aeroforge.components.service_api import ConfirmationBroker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402
import check_release  # noqa: E402
import linkcheck  # noqa: E402
import make_index  # noqa: E402
from build_solver import check_static_links  # noqa: E402

WRAP = str(ROOT / "scripts" / "components" / "ccwrap")
needs_ld64 = pytest.mark.skipif(sys.platform != "darwin" or shutil.which("cc") is None, reason="ld64 case")
FOO = [{"name": "foo", "archive": r"(^|/)libfoo\.a$", "licence": "MIT", "licence_files": ["x"]}]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


# =============================================================================================
# R3-L1: the linker's map is the primary record; arguments are judged by content
# =============================================================================================
LD64_MAP = """# Path: avl
# Arch: arm64
# Object files:
[  0] linker synthesized
[  1] /opt/homebrew/Cellar/gcc/16.2.0/lib/gcc/current/gcc/aarch64-apple-darwin25/16/libemutls_w.a(emutls_s.o)
[  2] /var/folders/T//ccUNYQrM.o
[  3] /opt/homebrew/Cellar/gcc/16.2.0/bin/../lib/gcc/current/gcc/aarch64-apple-darwin25/16/../../../libgfortran.a(memory.o)
[  4] /Library/Developer/CommandLineTools/SDKs/MacOSX26.sdk/usr/lib/libSystem.tbd
# Sections:
# Address\tSize\tSegment\tSection
# Symbols:
# Address\tSize\tFile  Name
"""
# excerpts of real GNU ld 2.44 maps (gcc:14, aarch64)
GNU_MAP = """Archive member included to satisfy reference by file (symbol)

/usr/local/lib/gcc/aarch64-linux-gnu/14.4.0/../../../../lib64/libgfortran.a(compile_options.o)
                              /tmp/cc8mGbLY.o (_gfortran_set_options)
libfoo.a(foo.o)               (--whole-archive)
/usr/local/lib/gcc/aarch64-linux-gnu/14.4.0/libgcc_eh.a(unwind-dw2.o)
                              /usr/local/lib/gcc/aarch64-linux-gnu/14.4.0/libgcc.a(x.o) (_Unwind_Find_FDE)

Merging program properties

Removed property 0xc0000000 to merge /tmp/a.o (0x1) and libfoo.a(foo.o) (not found)

Discarded input sections

 .text          0x0000000000000000        0x0 /usr/lib/aarch64-linux-gnu/crt1.o

Memory Configuration
"""


def test_maps_of_both_linkers_list_the_loaded_archives() -> None:
    assert [Path(a).name for a in linkcheck.map_archives(LD64_MAP)] == ["libemutls_w.a", "libgfortran.a"]
    assert [Path(a).name for a in linkcheck.map_archives(GNU_MAP)] == ["libgfortran.a", "libfoo.a", "libgcc_eh.a"]
    assert linkcheck.map_archives("Memory Configuration\n\nLinker script and memory map\n") == []
    assert linkcheck.map_archives("something else") is None


def _log_with_map(tmp: Path, map_text: str, args: str = "-o p a.o") -> Path:
    (tmp / "p.map").write_text(map_text, newline="")
    log = tmp / "arglog.txt"
    log.write_text(f"{tmp}\tcc {args}\tmap={tmp / 'p.map'}\n", newline="")
    return log


@build_host_only
def test_an_archive_only_the_map_shows_is_refused(tmp_path: Path) -> None:
    """Whatever spelling brought it in (here: none visible in the arguments), the map decides."""
    log = _log_with_map(tmp_path, GNU_MAP)
    with pytest.raises(SystemExit, match=r"libfoo\.a \(loaded by the linker, per its map\)"):
        check_static_links(log, [], linker="gnu")
    decl = [{"name": n, "archive": rx, "licence": "x", "licence_files": ["x"]} for n, rx in
            (("foo", r"(^|/)libfoo\.a$"), ("libgfortran", r"(^|/)libgfortran\.a$"),
             ("libgcc", r"(^|/)lib(gcc|gcc_eh|emutls_w)\.a$"))]
    res = check_static_links(log, decl, linker="gnu", require_maps=True)
    assert res["used"] == ["foo", "libgcc", "libgfortran"] and len(res["linker_map_archives"]) == 3


@build_host_only
def test_builds_require_a_readable_map_for_every_link(tmp_path: Path) -> None:
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc -o p a.o\n", newline="")
    assert check_static_links(log, [], linker="ld64")["used"] == []
    with pytest.raises(SystemExit, match="link with no linker map"):
        check_static_links(log, [], linker="ld64", require_maps=True)
    log.write_text(f"{tmp_path}\tcc -o p a.o\tmap={tmp_path / 'gone.map'}\n", newline="")
    with pytest.raises(SystemExit, match="missing or not understood"):
        check_static_links(log, [], linker="ld64", require_maps=True)
    with pytest.raises(SystemExit, match="missing or not understood"):
        check_static_links(_log_with_map(tmp_path, "garbage\n"), [], linker="ld64")


@needs_ld64
def test_ccwrap_records_the_map_of_a_real_link_and_the_libgcc_family_is_declared(tmp_path: Path) -> None:
    """The real AVL/XFOIL link pulls libemutls_w.a (part of libgcc) in through the driver, with
    no argument naming it; the definitions now declare it by archive (R3-L1)."""
    fc = shutil.which("gfortran")
    if fc is None:
        pytest.skip("needs gfortran")
    (tmp_path / "p.f").write_text("      program p\n      write(*,*) sqrt(2.0d0)\n      end\n", newline="")
    log = tmp_path / "arglog.txt"
    subprocess.run(["sh", WRAP, fc, "-O2", "-o", "p", "p.f", "-static-libgfortran", "-static-libgcc"],
                   cwd=tmp_path, check=True, env={**os.environ, "AEROFORGE_ARGLOG": str(log)})
    assert "\tmap=" in log.read_text()
    declared = json.loads((ROOT / "packaging/components/avl.json").read_text())["build"]["static_libraries"]
    res = check_static_links(log, declared, linker="ld64", require_maps=True)
    assert {"libgfortran", "libgcc"} <= set(res["used"])
    assert any(a.endswith("libgfortran.a") for a in res["linker_map_archives"])
    flag_only = [{k: v for k, v in s.items() if k != "archive" or "flag" not in s} for s in declared]
    with pytest.raises(SystemExit, match="per its map"):
        check_static_links(log, flag_only, linker="ld64", require_maps=True)


def _arch(p: Path) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"!<arch>\n")
    return p


@pytest.mark.parametrize("args,files", [
    ("-Wl,-weak-lfoo -L.", ["libfoo.a"]),
    ("-Wl,-force_load,sub/x.bin", ["sub/x.bin"]),
    ("-Wl,-reexport_library -Wl,sub/x.bin", ["sub/x.bin"]),
    ("@a.rsp", ["libfoo.a"]),                     # nested: a.rsp -> @b.rsp -> libfoo.a
    ("-F. -framework Foo", ["Foo.framework/Foo"]),  # a static framework
    ("-B./sub -lfoo", ["sub/libfoo.a"]),          # driver -B adds a library directory
], ids=["weak-l", "force_load", "reexport_library", "nested-rsp", "framework", "driver-B"])
def test_more_ld64_spellings_are_judged_by_content(tmp_path: Path, args: str, files: list[str]) -> None:
    for f in files:
        _arch(tmp_path / f)
    (tmp_path / "a.rsp").write_text("@b.rsp\n", newline="")
    (tmp_path / "b.rsp").write_text("'libfoo.a'\n", newline="")
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc -o p a.o {args}\n", newline="")
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [], linker="ld64")


@pytest.mark.parametrize("linker", ["ld64", "gnu"])
@pytest.mark.parametrize("variant", ["filelist", "library_path", "os_named_after_L", "named_dot_o", "driver_rsp",
                                     "linker_rsp"])
def test_argument_forms_without_a_map(tmp_path: Path, linker: str, variant: str) -> None:
    """The argument-list layer alone (logs without a map) sees every R3-L1 form."""
    if os.name == "nt" and variant in ("filelist", "library_path"):
        pytest.skip(build_host.REASON)  # these two name an absolute host path in the log
    extra = ""
    if variant == "filelist":
        _arch(tmp_path / "libfoo.a")
        (tmp_path / "list.txt").write_text(f"{tmp_path}/libfoo.a\n", newline="")
        args = "-Wl,-filelist,list.txt"
    elif variant == "library_path":
        _arch(tmp_path / "d" / "libm.a")
        args, extra = "-lm", f"\tLIBRARY_PATH={tmp_path / 'd'}"
    elif variant == "os_named_after_L":
        _arch(tmp_path / "libm.a")
        args = "-lm -L."
    elif variant == "named_dot_o":
        _arch(tmp_path / "vendor.o")
        args = "vendor.o"
    elif variant == "driver_rsp":
        _arch(tmp_path / "libfoo.a")
        (tmp_path / "args.rsp").write_text("-Wl,-L.,-lfoo\n", newline="")
        args = "@args.rsp"  # driver syntax inside: only the driver's expansion reads it
    else:
        _arch(tmp_path / "libfoo.a")
        (tmp_path / "ld.rsp").write_text("-L. -lfoo\n", newline="")
        args = "-Wl,@ld.rsp"
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tcc -o p a.o {args}{extra}\n", newline="")
    with pytest.raises(SystemExit, match="not declared"):
        check_static_links(log, [], linker=linker)


def test_unreadable_inputs_and_scripts_fail_closed(tmp_path: Path) -> None:
    log = tmp_path / "arglog.txt"
    for args, why in (("@missing.rsp", "response file missing.rsp cannot be read"),
                      ("-Wl,-filelist,nolist.txt", "-filelist nolist.txt cannot be read"),
                      ("-Wl,-T,link.ld", "linker script link.ld cannot be read")):
        log.write_text(f"{tmp_path}\tgcc -o p a.o {args}\n", newline="")
        with pytest.raises(SystemExit, match=why):
            check_static_links(log, [], linker="gnu")
    (tmp_path / "libbar.so").write_text("SEARCH_DIR(/opt/x)\nGROUP ( libbar.so.1 )\n", newline="")
    log.write_text(f"{tmp_path}\tgcc -o p a.o -L. -lbar\n", newline="")
    with pytest.raises(SystemExit, match="linker script command SEARCH_DIR"):
        check_static_links(log, [], linker="gnu")
    # the C library's own script names shared objects only: accepted
    (tmp_path / "libc.so").write_text("/* GNU ld script */\nOUTPUT_FORMAT(elf64-littleaarch64)\n"
                                      f"GROUP ( {tmp_path}/libc.so.6 AS_NEEDED ( {tmp_path}/ld.so.1 ) )\n", newline="")
    for n in ("libc.so.6", "ld.so.1"):
        (tmp_path / n).write_bytes(b"\x7fELF\x02\x01\x01")
    log.write_text(f"{tmp_path}\tgcc -o p a.o -L. -lc\n", newline="")
    assert check_static_links(log, [], linker="gnu")["used"] == []


def test_content_not_name_decides(tmp_path: Path) -> None:
    (tmp_path / "libfoo.a").write_bytes(b"\x7fELF\x02\x01\x01")   # an ELF named .a is not an archive
    log = tmp_path / "arglog.txt"
    log.write_text(f"{tmp_path}\tgcc -o p a.o libfoo.a\n", newline="")
    assert check_static_links(log, [], linker="gnu")["used"] == []
    # a universal (fat) file holding an archive slice is an archive
    fat = bytearray(b"\xca\xfe\xba\xbe" + (1).to_bytes(4, "big") + bytes(20))
    fat[8 + 8:8 + 12] = (64).to_bytes(4, "big")
    (tmp_path / "libfat.dylib").write_bytes(bytes(fat) + bytes(64 - len(fat)) + b"!<arch>\n")
    assert linkcheck.file_kind(tmp_path / "libfat.dylib") == "archive"
    log.write_text(f"{tmp_path}\tcc -o p a.o -L. -lfat\n", newline="")
    with pytest.raises(SystemExit, match=r"libfat\.dylib"):
        check_static_links(log, [], linker="ld64")


def test_link_detection_matches_ccwrap() -> None:
    assert linkcheck.is_link(["cc", "-o", "p", "a.o"])
    for argv in (["cc", "-c", "a.c"], ["gfortran", "-v"], ["gcc", "-print-file-name=libgcc.a"],
                 ["gcc", "-dumpmachine"], ["cc", "-E", "x.c"], ["gcc", "--version"]):
        assert not linkcheck.is_link(argv), argv


def test_ccwrap_adds_no_map_to_compiles_or_queries(tmp_path: Path) -> None:
    log = tmp_path / "log"
    env = {**os.environ, "AEROFORGE_ARGLOG": str(log), "LIBRARY_PATH": "/opt/lp"}
    for args in (["-c", "x.c"], ["-v"], ["-print-file-name=libgcc.a"], ["-o", "p", "a.o"]):
        subprocess.run(["sh", WRAP, "/bin/echo", *args], env=env, check=True, stdout=subprocess.DEVNULL)
    lines = [ln.split("\t") for ln in log.read_text().splitlines()]
    assert [any(f.startswith("map=") for f in ln) for ln in lines] == [False, False, False, True]
    assert all("LIBRARY_PATH=/opt/lp" in ln for ln in lines)


# =============================================================================================
# R3-B1: audit modules are load paths; the D7 message is a platform problem
# =============================================================================================
def test_audit_lists_are_split_and_each_module_is_checked(tmp_path: Path) -> None:
    probs = _problems(tmp_path, {"bin/app": elf(extra=((binscan.DT_AUDIT, "$ORIGIN/../lib/ok.so:/opt/evil/a.so"),),
                                                interp="/lib/ld-linux-aarch64.so.1")}, LINUX)
    # each module is reported on its own, never the joined list
    assert any("/opt/evil/a.so" in p for p in probs), probs
    assert not any(":/opt/evil" in p for p in probs), probs
    assert "DT_AUDIT" in binscan.__doc__


def test_the_d7_abi_floor_message_is_never_excepted() -> None:
    p = "lib/libsu2.so: needs GLIBCXX_3.4.32 from bundled lib/libstdc++.so.6, which does not define it"
    assert binscan.PLATFORM_PROBLEM.search(p)
    assert binscan.apply_exceptions([p], [{"pattern": ".*", "reason": "catch-all"}])[0] == [p]


# =============================================================================================
# R3-S1: pax global headers keep nothing; member pax dicts keep only what tarfile applies
# =============================================================================================
def _tar(tmp: Path, blocks: list[bytes]) -> Path:
    p = tmp / "a.tar"
    p.write_bytes(b"".join(blocks) + b"\0" * 1024)
    return p


def _meta(typ: bytes, *recs: bytes) -> bytes:
    data = b"".join(recs)
    return _hdr("pax_global_header" if typ == b"g" else "././@PaxHeader", len(data), typ) + _pad(data)


def _member(name: str) -> bytes:
    return _hdr(name, 1) + _pad(b"x")


@pytest.mark.parametrize("key", ["path", "size", "linkpath", "uid", "mtime", "GNU.sparse.size"])
def test_a_global_header_that_changes_members_is_refused(tmp_path: Path, key: str) -> None:
    p = _tar(tmp_path, [_meta(b"g", _pax_record(key, "1")), _member("a")])
    (tmp_path / "x").mkdir()
    with pytest.raises(UnsafeArchiveError, match=f"pax global header sets '{key}'"):
        extract_tar(p, tmp_path / "x", max_bytes=1 << 20)


def test_a_git_archive_comment_is_accepted_and_kept_nowhere(tmp_path: Path) -> None:
    """``git archive`` writes one global header with the commit id; it is harmless."""
    p = _tar(tmp_path, [_meta(b"g", _pax_record("comment", "a" * 40)),
                        _meta(b"x", _pax_record("aeroforge.note", "n" * 4096), _pax_record("mtime", "5")),
                        _member("a"), _member("b")])
    (tmp_path / "x").mkdir()
    assert extract_tar(p, tmp_path / "x", max_bytes=1 << 20) == ["a", "b"]
    with tarfile.open(p, tarinfo=_BoundedTarInfo) as tf:
        a, b = tf.getmembers()
        assert tf.pax_headers == {} and a.pax_headers == {"mtime": "5"} and b.pax_headers == {}
        assert a.mtime == 5


def test_invalid_global_header_framing_is_refused(tmp_path: Path) -> None:
    for bad in (b"9 comment=x\n", b"12 commentxx\n", b"x"):
        p = _tar(tmp_path, [_hdr("pax_global_header", len(bad), b"g") + _pad(bad), _member("a")])
        d = tmp_path / f"x{len(list(tmp_path.iterdir()))}"
        d.mkdir()
        with pytest.raises(UnsafeArchiveError):
            extract_tar(p, d, max_bytes=1 << 20)


# =============================================================================================
# R3-S2: install identity; R2-F1 for updates
# =============================================================================================
def test_every_install_has_its_own_identity(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        first = m.install("fakesolver")["install_id"]
        m.remove("fakesolver")
        second = m.install("fakesolver")["install_id"]
        assert len(first) == len(second) == 32 and first != second
        rec = m.installed("fakesolver")[0]
        assert m._confirm_record(rec)[0] == "same"
        assert m._confirm_record({**rec, "install_id": first})[0] == "replaced"
        legacy = {k: v for k, v in rec.items() if k != "install_id"}
        assert m._confirm_record(legacy)[0] == "replaced"  # compared whole; differs by the id
        m.remove("fakesolver")
        assert m._confirm_record(rec)[0] == "removed"


def test_update_is_bound_to_the_confirmed_plan(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    shown: list[dict] = []
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        pub.add_solver("fakesolver", "1.3.0")
        pub.publish(2)
        m.refresh()
        c = _client(m, ConfirmationBroker(lambda s: shown.append(s) or True))
        tok = c.post("/api/components/confirm", json={"action": "update", "arguments": {}}).json()["confirmation"]
        assert [p["version"] for p in shown[-1]["plan"]] == ["1.3.0"]
        assert shown[-1]["plan_digest"] == plan_digest(s for _, st in m.plan_update() for s in st)
        # the newest version is republished with another artifact before the update runs
        pub.manifests.clear()
        pub.add_solver("fakesolver", "1.2.0")
        pub.add_solver("fakesolver", "1.3.0", banner="FAKESOLVER Version 1.3.0 rebuilt")
        pub.publish(3)
        m.refresh()
        r = c.post("/api/components/update", json={"confirmation": tok})
        assert r.status_code == 409 and "confirm again" in r.text, r.text
        assert [x["version"] for x in m.installed("fakesolver")] == ["1.2.0"]
        tok = c.post("/api/components/confirm", json={"action": "update", "arguments": {}}).json()["confirmation"]
        r = c.post("/api/components/update", json={"confirmation": tok})
        assert r.status_code == 200 and r.json()[0]["available"].startswith("1.3.0"), r.text
        r = c.post("/api/components/update", json={"expect_plan": "0" * 64, "confirmation": tok})
        assert r.status_code in (400, 403)


def test_update_with_an_expected_plan(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver", "1.2.0")
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        pub.add_solver("fakesolver", "1.3.0")
        pub.publish(2)
        m.refresh()
        with pytest.raises(ConflictError, match="confirm again"):
            m.update(expect_plan="0" * 64)
        digest = plan_digest(s for _, st in m.plan_update() for s in st)
        assert [u["available"] for u in m.update(expect_plan=digest)] == ["1.3.0+1"]


# =============================================================================================
# GitHub Releases distribution
# =============================================================================================
def test_release_asset_urls_and_tags() -> None:
    tag = distribution.component_tag("xfoil", "6.99.0", 1)
    url = distribution.asset_url(tag, "xfoil-6.99.0-r1-macos-aarch64.tar.xz")
    assert url == ("https://github.com/bradwasf/aeroforge/releases/download/components-xfoil-6.99.0-r1/"
                   "xfoil-6.99.0-r1-macos-aarch64.tar.xz")
    assert distribution.parse_asset_url(url) == (tag, "xfoil-6.99.0-r1-macos-aarch64.tar.xz")
    # the client resolves an artifact's relative signature next to it, in the same release
    assert urllib.parse.urljoin(url, "xfoil-6.99.0-r1-macos-aarch64.tar.xz.minisig") == url + ".minisig"
    # keyset transitions resolve next to the index, in the rolling index release
    assert urllib.parse.urljoin(distribution.OFFICIAL_INDEX_URL, "keyset-2.json") == (
        "https://github.com/bradwasf/aeroforge/releases/download/components-index/keyset-2.json")
    for bad in ("../x", "a/b", "", ".hidden", "a b"):
        with pytest.raises(ValueError):
            distribution.asset_url(tag, bad)
    assert distribution.parse_asset_url("https://github.com/other/repo/releases/download/t/a") is None
    assert distribution.index_snapshot_tag(7) == "components-index-v7"


def test_make_index_writes_release_asset_urls_and_a_release_plan(tmp_path: Path) -> None:
    built = tmp_path / "built"
    built.mkdir()
    shutil.copy(ROOT / "packaging/components/built/aeroforge-benchmarks-any.json", built)
    frag = json.loads((built / "aeroforge-benchmarks-any.json").read_text())
    for a in frag["artifacts"]:
        src = ROOT / ".tools/components-build/release" / a["name"]
        if not src.is_file():
            pytest.skip("needs the built benchmarks artifact (scripts/components/build_dataset.py)")
        shutil.copy(src, tmp_path / a["name"])
    out = tmp_path / "out"
    assert make_index.main(["--built", str(built), "--out", str(out), "--version", "4",
                            "--keyset-version", "2", "--artifacts", str(tmp_path)]) == 0
    idx = json.loads((out / "index.json").read_text())
    assert idx["source"] == distribution.OFFICIAL_SOURCE_ID
    m = idx["components"][0]
    tag = distribution.component_tag(m["id"], m["version"], m["revision"])
    for a in m["artifacts"]:
        assert a["url"] == distribution.asset_url(tag, a["name"]) and a["signature"] == a["name"] + ".minisig"
        assert check_release._url_problem(_ns(m, a), _ns(m, a, art=True)) is None
    plan = json.loads((out / "release-plan.json").read_text())
    rel = {r["tag"]: r for r in plan["releases"]}
    assert rel["components-index"]["replace_assets"] is True
    assert rel["components-index"]["assets"] == ["index.json", "index.json.minisig", "keyset-2.json",
                                                 "keyset-2.json.minisig"]
    assert rel["components-index-v4"]["assets"] == rel["components-index"]["assets"]
    assert rel[tag]["assets"] == [x for a in m["artifacts"] for x in (a["name"], a["name"] + ".minisig")]
    # a --test release keeps bare names for a local server
    assert make_index.main(["--built", str(built), "--out", str(tmp_path / "t"), "--version", "1",
                            "--artifacts", str(tmp_path), "--test"]) == 0
    t = json.loads((tmp_path / "t" / "index.json").read_text())
    assert t["source"] == "aeroforge" and t["components"][0]["artifacts"][0]["url"] == m["artifacts"][0]["name"]


class _ns:
    def __init__(self, m: dict, a: dict, *, art: bool = False) -> None:
        if art:
            self.name, self.url, self.signature = a["name"], a["url"], a["signature"]
        else:
            self.id, self.version, self.revision = m["id"], m["version"], m["revision"]


def test_check_release_refuses_other_hosting(tmp_path: Path) -> None:
    m = {"id": "xfoil", "version": "6.99.0", "revision": 1}
    good = {"name": "x.tar.xz", "url": distribution.asset_url("components-xfoil-6.99.0-r1", "x.tar.xz"),
            "signature": "x.tar.xz.minisig"}
    assert check_release._url_problem(_ns(m, good), _ns(m, good, art=True)) is None
    for bad in ({**good, "url": "x.tar.xz"},
                {**good, "url": distribution.asset_url("components-xfoil-6.99.0-r2", "x.tar.xz")},
                {**good, "url": "https://example.org/x.tar.xz"},
                {**good, "signature": "https://example.org/x.tar.xz.minisig"}):
        assert check_release._url_problem(_ns(m, bad), _ns(m, bad, art=True)), bad


def test_cli_adds_the_official_source(tmp_path: Path) -> None:
    from aeroforge.components.cli import main

    assert main(["sources", "add-official", "--root", str(tmp_path / "store")]) == 0
    cfg = json.loads((tmp_path / "store" / "sources.json").read_text())
    assert cfg["sources"] == [{"id": "aeroforge-official", "url": distribution.OFFICIAL_INDEX_URL}]
