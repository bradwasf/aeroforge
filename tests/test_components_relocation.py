"""Relocation/OS-floor scanner and build variants (design §3.1, §7; SU2/Construct2D requirements).

The Mach-O and ELF files are synthesised here byte by byte, so the tests run on any host and
cover both formats regardless of where the suite runs.
"""

from __future__ import annotations

import copy
import json
import struct
import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.errors import ManifestError
from aeroforge.components.model import Manifest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402

MAC = {"os": "macos", "arch": "aarch64", "macos_min": "13.0"}
LINUX = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.38"}


# ---- synthetic Mach-O ------------------------------------------------------------------------
def _lc_str(cmd: int, s: str, head: bytes) -> bytes:
    body = s.encode() + b"\0"
    size = (8 + len(head) + len(body) + 7) // 8 * 8
    return struct.pack("<2I", cmd, size) + head + body.ljust(size - 8 - len(head), b"\0")


def macho(*, filetype: int = 2, loads: tuple[str, ...] = ("/usr/lib/libSystem.B.dylib",),
          rpaths: tuple[str, ...] = (), install_id: str | None = None, minos: str = "13.0") -> bytes:
    cmds = []
    for n in loads:
        cmds.append(_lc_str(binscan.LC_LOAD_DYLIB, n, struct.pack("<4I", 24, 0, 0, 0)))
    for r in rpaths:
        cmds.append(_lc_str(binscan.LC_RPATH, r, struct.pack("<I", 12)))
    if install_id:
        cmds.append(_lc_str(binscan.LC_ID_DYLIB, install_id, struct.pack("<4I", 24, 0, 0, 0)))
    major, minor = (int(x) for x in minos.split("."))
    cmds.append(struct.pack("<6I", binscan.LC_BUILD_VERSION, 24, 1, (major << 16) | (minor << 8), 0, 0))
    body = b"".join(cmds)
    hdr = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, filetype, len(cmds), len(body), 0, 0)
    return hdr + body


# ---- synthetic ELF64 (sections only; enough for the dynamic and version-needs tables) -------
def elf(*, needed: tuple[str, ...] = ("libc.so.6",), runpath: str | None = None,
        glibc: tuple[str, ...] = ("2.17",), executable: bool = True) -> bytes:
    strs = b"\0"

    def s(x: str) -> int:
        nonlocal strs
        off = len(strs)
        strs += x.encode() + b"\0"
        return off

    dyn = b"".join(struct.pack("<qQ", 1, s(n)) for n in needed)
    if runpath:
        dyn += struct.pack("<qQ", 29, s(runpath))
    dyn += struct.pack("<qQ", 0, 0)
    file_off = s("libc.so.6")
    aux = b""
    for i, v in enumerate(glibc):
        nxt = 16 if i < len(glibc) - 1 else 0
        aux += struct.pack("<IHHII", 0, 0, 0, s(f"GLIBC_{v}"), nxt)
    verneed = struct.pack("<HHIII", 1, len(glibc), file_off, 16, 0) + aux
    # layout: ehdr(64) | dynstr | dynamic | verneed | shdrs
    o_str = 64
    o_dyn = o_str + len(strs)
    o_ver = o_dyn + len(dyn)
    o_sh = o_ver + len(verneed)
    sh = [struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
          struct.pack("<IIQQQQIIQQ", 0, 3, 0, 0, o_str, len(strs), 0, 0, 1, 0),
          struct.pack("<IIQQQQIIQQ", 0, 6, 0, 0, o_dyn, len(dyn), 1, 0, 8, 16),
          struct.pack("<IIQQQQIIQQ", 0, 0x6FFFFFFE, 0, 0, o_ver, len(verneed), 1, 1, 4, 0)]
    ehdr = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
            + struct.pack("<HHIQQQIHHHHHH", 2 if executable else 3, 183, 1, 0, 0, o_sh, 0, 64, 56, 0, 64,
                          len(sh), 1))
    return ehdr + strs + dyn + verneed + b"".join(sh)


def tree(tmp: Path, files: dict[str, bytes]) -> Path:
    for rel, data in files.items():
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp / rel).write_bytes(data)
    return tmp


# ---- relocation ------------------------------------------------------------------------------
def test_static_macos_binary_is_relocatable(tmp_path: Path) -> None:
    rep = binscan.scan(tree(tmp_path, {"bin/xfoil": macho(), "COPYING": b"GPL"}), MAC)
    assert rep.problems == [] and rep.macos_min == "13.0"


def test_homebrew_references_are_rejected(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/su2": macho(loads=("/opt/homebrew/opt/open-mpi/lib/libmpi.40.dylib",
                                                 "/usr/lib/libSystem.B.dylib"),
                                          rpaths=("/opt/homebrew/Cellar/gcc/16.2.0/lib/gcc/current",))})
    probs = binscan.scan(t, MAC).problems
    assert any("libmpi.40.dylib outside the payload" in p for p in probs)
    assert any("absolute LC_RPATH /opt/homebrew" in p for p in probs)


def test_bundled_dylibs_via_rpath_resolve(tmp_path: Path) -> None:
    t = tree(tmp_path, {
        "bin/su2": macho(loads=("@rpath/libgomp.1.dylib", "/usr/lib/libSystem.B.dylib"),
                         rpaths=("@loader_path/../lib",)),
        "lib/libgomp.1.dylib": macho(filetype=6, install_id="@rpath/libgomp.1.dylib",
                                     loads=("/usr/lib/libSystem.B.dylib",)),
    })
    assert binscan.scan(t, MAC).problems == []
    (t / "lib" / "libgomp.1.dylib").unlink()
    assert any("does not resolve inside the payload" in p for p in binscan.scan(t, MAC).problems)


def test_absolute_install_name_of_bundled_dylib_is_rejected(tmp_path: Path) -> None:
    t = tree(tmp_path, {
        "bin/su2": macho(loads=("@executable_path/../lib/libstdc++.6.dylib",)),
        "lib/libstdc++.6.dylib": macho(filetype=6, install_id="/opt/homebrew/opt/gcc/lib/gcc/current/libstdc++.6.dylib"),
    })
    probs = binscan.scan(t, MAC).problems
    assert probs == ["lib/libstdc++.6.dylib: absolute install name "
                     "/opt/homebrew/opt/gcc/lib/gcc/current/libstdc++.6.dylib"]


def test_macos_floor_must_cover_the_newest_file(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/a": macho(minos="11.0"),
                        "lib/b.dylib": macho(filetype=6, install_id="@rpath/b.dylib", minos="27.2")})
    rep = binscan.scan(t, MAC)
    assert rep.macos_min == "27.2"
    assert rep.problems == ["declared macos_min 13.0 is below the measured 27.2"]
    assert binscan.scan(t, {**MAC, "macos_min": "27.2"}).problems == []


def test_elf_glibc_floor_and_origin_runpath(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/su2": elf(needed=("libmpi.so.40", "libc.so.6", "libm.so.6"),
                                       runpath="$ORIGIN/../lib", glibc=("2.17", "2.38", "2.34")),
                        "lib/libmpi.so.40": elf(needed=("libc.so.6",), executable=False)})
    rep = binscan.scan(t, LINUX)
    assert rep.glibc_min == "2.38" and rep.problems == []
    assert binscan.scan(t, {**LINUX, "libc_min": "2.31"}).problems == [
        "declared glibc floor 2.31 is below the measured 2.38"]
    (t / "lib" / "libmpi.so.40").unlink()
    assert any("libmpi.so.40, which is neither glibc nor bundled" in p for p in binscan.scan(t, LINUX).problems)


def test_elf_absolute_runpath_and_unbundled_libraries_are_rejected(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/c2d": elf(needed=("libgfortran.so.5", "libc.so.6"),
                                       runpath="/home/build/gcc/lib64")})
    probs = binscan.scan(t, LINUX).problems
    assert "bin/c2d: run path /home/build/gcc/lib64 is not relative to $ORIGIN" in probs
    assert any("libgfortran.so.5" in p for p in probs)


def test_wrong_format_for_platform(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/x": elf()})
    assert "ELF file in a macos payload" in binscan.scan(t, MAC).problems
    assert "native files in a platform-independent payload" in binscan.scan(t, "any").problems


def test_non_native_and_truncated_files(tmp_path: Path) -> None:
    t = tree(tmp_path, {"README": b"text", "data.bin": b"\x00" * 64})
    assert binscan.scan(t, MAC).binaries == []
    tree(tmp_path, {"bin/broken": macho()[:40]})
    with pytest.raises(ValueError, match="bin/broken"):
        binscan.read_binary(t / "bin" / "broken", "bin/broken")
    # scan reports it as a problem (never a silent pass, never a crash)
    assert any(p.startswith("unreadable native file: bin/broken") for p in binscan.scan(t, MAC).problems)


# ---- variants --------------------------------------------------------------------------------
def _schema() -> dict[str, Any]:
    return json.loads((ROOT / "schemas" / "component-manifest.schema.json").read_text())


def test_variants_with_dependency_install_together(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("openmpi", "5.0.11")
    pub.add_solver("su2-serial", "8.3.0", variant={"family": "su2", "name": "serial",
                                                  "summary": "single process"})
    mpi = pub.add_solver("su2-mpi", "8.3.0", variant={"family": "su2", "name": "mpi",
                                                     "summary": "distributed memory (Open MPI)"},
                         dependencies=[{"id": "openmpi", "versions": ">=5.0.0,<6.0.0"}])
    pub.publish(1)
    jsonschema.validate(mpi, _schema())
    ca = ThrowawayCA(tmp_path / "ca")
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        assert m.info("su2-mpi")["available"][0]["variant"]["family"] == "su2"
        m.install("su2-mpi")
        m.install("su2-serial")
        assert {r["id"] for r in m.installed()} == {"openmpi", "su2-mpi", "su2-serial"}


def test_variant_validation_matches_schema(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    good = pub.add_solver("su2-omp", variant={"family": "su2", "name": "omp", "summary": "OpenMP threads"})
    Manifest.parse(good)
    jsonschema.validate(good, _schema())
    for bad in ({"family": "su2", "name": "OMP", "summary": "x"},
                {"family": "su2", "name": "omp", "summary": " "},
                {"family": "su2", "name": "omp"},
                {"family": "su2", "name": "omp", "summary": "x", "extra": 1}):
        d = copy.deepcopy(good)
        d["variant"] = bad
        with pytest.raises(ManifestError):
            Manifest.parse(d)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(d, _schema())


def test_index_rejects_two_components_claiming_one_variant(tmp_path: Path) -> None:
    pub = Publisher(tmp_path)
    v = {"family": "su2", "name": "mpi", "summary": "MPI"}
    pub.add_solver("su2-mpi", variant=v)
    pub.add_solver("su2-mpi-alt", variant=v)
    with pytest.raises(ManifestError, match="variant su2/mpi is claimed by su2-mpi and su2-mpi-alt"):
        pub.publish(1)  # the publisher parses the index it signs
