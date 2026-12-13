"""A loaded PE image (Windows) is compared with the file on disk by more than its header.

The PE header's time stamp has a resolution of one second and the checksum is 0 unless the
linker is asked for one (``/RELEASE``), so two builds of one extension made within the same
second, whose code changed but whose image size did not, have identical headers. The R6-5
scenario (import; rebuild; define the node) must still be uncacheable in the first process
and never serve the old build's result to the next one.
"""

from __future__ import annotations

import os
import struct
from pathlib import Path

import _native_build as native
import _verify_model_r6_helpers as H
import pytest

from aeroforge.graph import _native

windows = pytest.mark.skipif(os.name != "nt", reason="loads PE images: Windows")
needs_cc = pytest.mark.skipif(not native.have_cc(), reason="no C compiler")

TEXT, RDATA, RELOC = 0x1000, 0x2000, 0x3000
DELTA = 0x7FF6_0000_0000 - 0x1_8000_0000  # where the loader put it, minus the preferred base


def _image() -> bytearray:
    """A minimal PE32+ file: ``.text`` (code), ``.rdata`` (an 16-byte import address table,
    then a pointer with a ``DIR64`` base relocation) and ``.reloc``."""
    f = bytearray(0x800)
    f[0:2] = b"MZ"
    struct.pack_into("<I", f, 0x3C, 0x40)
    f[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", f, 0x44, 0x8664, 3, 0x65000000, 0, 0, 240, 0x2022)
    opt = 0x58
    struct.pack_into("<H", f, opt, 0x20B)
    struct.pack_into("<Q", f, opt + 24, 0x1_8000_0000)  # preferred base
    struct.pack_into("<I", f, opt + 56, 0x4000)  # SizeOfImage
    struct.pack_into("<I", f, opt + 108, 16)  # NumberOfRvaAndSizes
    struct.pack_into("<II", f, opt + 112 + 8 * 5, RELOC, 12)
    struct.pack_into("<II", f, opt + 112 + 8 * 12, RDATA, 16)
    sec = opt + 240
    for i, (name, va, vsize, rptr, chars) in enumerate(
        [
            (b".text", TEXT, 0x40, 0x200, 0x60000020),
            (b".rdata", RDATA, 0x40, 0x400, 0x40000040),
            (b".reloc", RELOC, 12, 0x600, 0x42000040),
        ]
    ):
        struct.pack_into("<8sIIII", f, sec + 40 * i, name, vsize, va, 0x200, rptr)
        struct.pack_into("<I", f, sec + 40 * i + 36, chars)
    f[0x200:0x240] = bytes(range(0x40))  # code
    struct.pack_into("<QQ", f, 0x400, 0x2100, 0)  # IAT as written: hint/name RVAs
    struct.pack_into("<Q", f, 0x410, 0x1_8000_1010)  # a pointer into .text
    struct.pack_into("<IIHH", f, 0x600, RDATA, 12, 0xA010, 0)
    return f


def _loaded(f: bytes) -> bytes:
    """``f`` as the loader maps it: sections at their RVAs, the IAT bound, relocations applied."""
    m = bytearray(0x4000)
    m[0:0x200] = f[0:0x200]
    for va, rptr, n in ((TEXT, 0x200, 0x40), (RDATA, 0x400, 0x40), (RELOC, 0x600, 12)):
        m[va : va + n] = f[rptr : rptr + n]
    struct.pack_into("<QQ", m, RDATA, 0x7FFA_1234_5678, 0)
    ptr = struct.unpack_from("<Q", m, RDATA + 0x10)[0]
    struct.pack_into("<Q", m, RDATA + 0x10, ptr + DELTA)
    return bytes(m)


def _ids(f: bytes, m: bytes) -> tuple[str | None, str | None]:
    return (
        _native._pe(lambda o, n: m[o : o + n], in_memory=True),
        _native._pe(lambda o, n: f[o : o + n], in_memory=False),
    )


def test_a_loaded_image_and_its_file_have_one_identity():
    f = _image()
    mem, disk = _ids(f, _loaded(f))
    assert mem == disk and mem is not None and mem.startswith("pe:8664-65000000-4000-00000000-")


def test_a_rebuild_with_the_same_header_is_told_apart():
    """The same header (time stamp, size, checksum 0), one byte of code changed."""
    f = _image()
    loaded = _loaded(f)
    g = bytearray(f)
    g[0x210] ^= 0xFF
    assert _ids(g, loaded)[1] != _ids(f, loaded)[0]
    h = bytearray(f)  # a read-only constant changed, outside every place the loader writes
    h[0x420] = 0x7F
    assert _ids(h, loaded)[1] != _ids(f, loaded)[0]


def _with_dvrt(symbol: int = 7, version: int = 1, thunks: int = 0x2000) -> tuple[bytes, bytes]:
    """A PE32+ file with ``.text``, a read-only ``fothk`` section of function-override thunks
    at ``thunks``, ``.rdata`` holding the load configuration and ``.reloc`` holding a dynamic
    value relocation table (DVRT) whose one entry covers the thunk page; and the image as the
    loader maps it, with the thunk retargeted. ``symbol`` 7 is a function override, 3 an
    import control transfer (plain page blocks)."""
    page = thunks & ~0xFFF
    block = struct.pack("<IIHH", page, 12, 0xA000 | (thunks + 0x10 - page), 0)
    if symbol == 7:
        records = struct.pack("<IIII", TEXT, 0, 4, len(block)) + struct.pack("<I", TEXT + 0x20)
        body = struct.pack("<I", len(records) + len(block)) + records + block
        body += struct.pack("<II", 1, 0)  # branch descriptor data: no place the loader writes
    else:
        body = block
    table = struct.pack("<II", version, 12 + len(body)) + struct.pack("<QI", symbol, len(body))
    table += body
    rdata, reloc = 0x3000, 0x4000
    f = bytearray(0xA00)
    f[0:2] = b"MZ"
    struct.pack_into("<I", f, 0x3C, 0x40)
    f[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", f, 0x44, 0x8664, 4, 0x65000000, 0, 0, 240, 0x2022)
    opt = 0x58
    struct.pack_into("<H", f, opt, 0x20B)
    struct.pack_into("<Q", f, opt + 24, 0x1_8000_0000)
    struct.pack_into("<I", f, opt + 56, 0x5000)
    struct.pack_into("<I", f, opt + 108, 16)
    struct.pack_into("<II", f, opt + 112 + 8 * 10, rdata, 0x148)
    layout = [
        (b".text", TEXT, 0x40, 0x200, 0x60000020),
        (b"fothk", thunks, 0x40, 0x400, 0x60000020),
        (b".rdata", rdata, 0x148, 0x600, 0x40000040),
        (b".reloc", reloc, len(table), 0x800, 0x42000040),
    ]
    for i, (name, va, vsize, rptr, chars) in enumerate(layout):
        struct.pack_into("<8sIIII", f, opt + 240 + 40 * i, name, vsize, va, 0x200, rptr)
        struct.pack_into("<I", f, opt + 240 + 40 * i + 36, chars)
    f[0x200:0x240] = bytes(range(0x40))
    f[0x400:0x440] = bytes(range(0x40, 0x80))
    struct.pack_into("<I", f, 0x600, 0x148)  # load configuration: its size
    struct.pack_into("<IH", f, 0x600 + 0xE0, 0, 4)  # the DVRT: offset 0 in section 4
    f[0x800 : 0x800 + len(table)] = table
    m = bytearray(0x5000)
    m[0:0x200] = f[0:0x200]
    for _name, va, vsize, rptr, _chars in layout:
        m[va : va + vsize] = f[rptr : rptr + vsize]
    struct.pack_into("<Q", m, thunks + 0x10, 0x7FFA_0000_1000)  # the loader retargets the thunk
    return bytes(f), bytes(m)


@pytest.mark.parametrize("symbol", [7, 3])
@pytest.mark.parametrize("thunks", [0x2000, 0x2200])  # a section starting inside the page
def test_pages_the_loader_patches_through_dynamic_relocations_are_left_out(symbol, thunks):
    """Current Windows DLLs and the MSVC runtime DLLs next to python.exe (vcruntime140.dll)
    carry function-override thunks the loader retargets as it maps them, described by the
    load configuration's dynamic value relocation table: found by the hosted run, where every
    such image differed from its file in ``fothk`` alone."""
    f, m = _with_dvrt(symbol, thunks=thunks)
    mem, disk = _ids(f, m)
    assert mem == disk and mem is not None and len(mem) > len("pe:8664-65000000-5000-00000000")
    g = bytearray(f)
    g[0x210] ^= 0xFF  # code outside every patched page still counts
    assert _ids(g, m)[1] != mem


def test_a_dynamic_relocation_table_it_cannot_read_leaves_the_header_alone():
    """Another table version: no place the loader writes is known, so the read-only sections
    are not compared and the identity is the header (what it was before the digest)."""
    f, m = _with_dvrt(version=2)
    assert _ids(f, m) == ("pe:8664-65000000-5000-00000000",) * 2


def _with_delay_imports(attrs: int = 1) -> tuple[bytes, bytes]:
    """:func:`_image` with a delay-load import in ``.rdata`` (read-only): its import address
    table (two entries), name table and module handle; and the image after both functions
    were first called, which fills the table and the handle."""
    f = _image()
    opt = 0x58
    struct.pack_into("<I", f, opt + 240 + 40 + 8, 0x100)  # .rdata: 0x100 bytes
    struct.pack_into("<II", f, opt + 112 + 8 * 13, RDATA + 0x80, 64)
    struct.pack_into("<QQ", f, 0x440, 0x1_8000_1030, 0x1_8000_1038)  # IAT: the helper thunks
    struct.pack_into("<QQQ", f, 0x450, RDATA + 0xC0, RDATA + 0xD0, 0)  # name table
    struct.pack_into("<8I", f, 0x480, attrs, RDATA + 0xE0, RDATA + 0xF0, RDATA + 0x40,
                     RDATA + 0x50, 0, 0, 0)  # fmt: skip
    m = bytearray(_loaded(f))
    m[RDATA + 0x40 : RDATA + 0x100] = f[0x440:0x500]
    struct.pack_into("<QQ", m, RDATA + 0x40, 0x7FFA_2222_0010, 0x7FFA_2222_0020)
    struct.pack_into("<Q", m, RDATA + 0xF0, 0x7FFA_2222_0000)
    return bytes(f), bytes(m)


def test_a_delay_load_table_filled_on_first_call_is_left_out():
    """The delay-load helper writes the table and handle on a function's first call, also
    where they lie in a section mapped read-only."""
    f, m = _with_delay_imports()
    mem, disk = _ids(f, m)
    assert mem == disk and mem is not None and mem.count("-") == 4
    g = bytearray(f)
    g[0x450] ^= 0x01  # the name table is read, not written: a change still counts
    assert _ids(g, m)[1] != mem


def test_a_delay_load_descriptor_holding_addresses_leaves_the_header_alone():
    f, m = _with_delay_imports(attrs=0)
    assert _ids(f, m) == ("pe:8664-65000000-4000-00000000",) * 2


def test_mutable_read_only_data_is_left_out():
    """``.mrdata`` is mapped read-only but the DLL reprotects it to change its own state:
    found by the hosted run, where dbghelp.dll differed from its file there alone once a
    test had called it."""
    f = _image()
    struct.pack_into("<8s", f, 0x58 + 240 + 40, b".mrdata")
    m = bytearray(_loaded(f))
    m[RDATA + 0x20] = 0x5A  # state the DLL wrote
    mem, disk = _ids(f, m)
    assert mem == disk and mem is not None and mem.count("-") == 4


def _header(path: Path) -> tuple[int, int]:
    """(file offset of the COFF ``TimeDateStamp``, ``SizeOfImage``)."""
    data = path.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[pe : pe + 4] == b"PE\0\0"
    return pe + 8, struct.unpack_from("<I", data, pe + 24 + 56)[0]


def _same_second(*paths: Path) -> None:
    """Give every file the same PE time stamp, as two builds in one second have."""
    for p in paths:
        at, _ = _header(p)
        with open(p, "r+b") as f:
            f.seek(at)
            f.write(struct.pack("<I", 0x65000000))


@windows
@needs_cc
def test_rebuild_with_an_identical_pe_header_is_still_seen(tmp_path):
    ext, nxt, nodes = tmp_path / "ext", tmp_path / "next", tmp_path / "nodes"
    for d in (ext, nxt, nodes):
        d.mkdir()
    old, new = H.build_c(ext, 1.0), H.build_c(nxt, 2.0)
    _same_second(old, new)
    assert _header(old)[1] == _header(new)[1]  # the same image size: identical headers
    assert old.read_bytes() != new.read_bytes()
    H.node_module(nodes, "pe1", "pe1", "import amod", "amod.f()")
    pre = (
        "import amod, _native_build\n"
        f"_native_build.replace({str(new)!r}, {str(old)!r})"  # rebuilt after the import
    )
    store = tmp_path / "results"
    got = [
        H.run_node([nodes, ext], "pe1", "N", store, pre),
        H.run_node([nodes, ext], "pe1", "N", store),
        H.run_node([nodes, ext], "pe1", "N", store),
    ]
    assert got == ["executed 1.0 cw=1", "executed 2.0", "cached 2.0"]
