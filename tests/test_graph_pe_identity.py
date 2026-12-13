"""A loaded PE image (Windows) is compared with the file on disk by more than its header.

The PE header's time stamp has a resolution of one second and the checksum is 0 unless the
linker is asked for one (``/RELEASE``), so two builds of one extension made within the same
second, whose code changed but whose image size did not, have identical headers. The R6-5
scenario (import; rebuild; define the node) must still be uncacheable in the first process
and never serve the old build's result to the next one.
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from collections.abc import Callable
from pathlib import Path

import _native_build as native
import _verify_model_r6_helpers as H
import pytest

from aeroforge.graph import _native

windows = pytest.mark.skipif(os.name != "nt", reason="loads PE images: Windows")
needs_cc = pytest.mark.skipif(not native.have_cc(), reason="no C compiler")

TEXT, RDATA, RELOC = 0x1000, 0x2000, 0x3000
PREFERRED = 0x1_8000_0000
LOADED = 0x7FF6_0000_0000  # where the loader put it
DELTA = LOADED - PREFERRED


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
        _native._pe(lambda o, n: m[o : o + n] if o >= 0 else b"", in_memory=True, base=LOADED),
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


def test_a_changed_pointer_the_loader_relocates_is_told_apart():
    """A relocated address is compared as an offset from the load address, not left out: a
    ``static const`` table of function pointers with two entries swapped, rebuilt within the
    same second, is a different image (the pointer at 0x410 now names 0x1020, not 0x1010)."""
    f = _image()
    loaded = _loaded(f)
    g = bytearray(f)
    struct.pack_into("<Q", g, 0x410, PREFERRED + 0x1020)
    assert _ids(g, loaded)[1] != _ids(f, loaded)[0]
    assert _ids(g, _loaded(g)) == (_ids(g, _loaded(g))[1],) * 2  # and is itself when loaded


def test_an_image_loaded_elsewhere_is_the_same_image():
    """ASLR: the loader's address does not enter the identity."""
    f = _image()
    m = bytearray(_loaded(f))
    struct.pack_into("<Q", m, RDATA + 0x10, 0x5000_0000 + 0x1010)
    mem = _native._pe(lambda o, n: m[o : o + n] if o >= 0 else b"", True, base=0x5000_0000)
    assert mem == _ids(f, m)[1]


def _with_dvrt(
    symbol: int = 7,
    version: int = 1,
    thunks: int = 0x2000,
    lc_dir_size: int = 0x148,
    override: int = 1,
) -> tuple[bytes, bytes]:
    """A PE32+ file with ``.text``, a read-only ``fothk`` section of function-override thunks
    at ``thunks``, ``.rdata`` holding the load configuration and ``.reloc`` holding a dynamic
    value relocation table (DVRT) whose one entry covers the thunk page; and the image as the
    loader maps it, with the thunk retargeted. ``symbol`` 7 is a function override (entry
    kind ``override``), 3 an import control transfer (DWORD entries)."""
    page = thunks & ~0xFFF
    if symbol == 7:  # an x64 32-bit relative address (kind 1) after the thunk's E9 at + 0x10
        block = struct.pack("<IIHH", page, 12, (override << 12) | (thunks + 0x11 - page), 0)
        records = struct.pack("<IIII", TEXT, 0, 4, len(block)) + struct.pack("<I", TEXT + 0x20)
        body = struct.pack("<I", len(records) + len(block)) + records + block
        body += struct.pack("<II", 1, 0)  # branch descriptor data: no place the loader writes
    else:  # a DWORD entry naming the instruction at thunk + 0x10
        body = struct.pack("<III", page, 12, thunks + 0x10 - page)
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
    struct.pack_into("<II", f, opt + 112 + 8 * 10, rdata, lc_dir_size)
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
    if symbol == 7:
        struct.pack_into("<I", m, thunks + 0x11, 0x7FFA_1000)  # the loader retargets the thunk
    else:
        struct.pack_into("<Q", m, thunks + 0x10, 0x7FFA_0000_1000)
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


def test_only_the_bytes_a_dynamic_relocation_names_are_left_out():
    """The places are the entries' own (a function-override relocation's 8 bytes, the
    instruction at an import-control-transfer offset), not their whole page: a change
    elsewhere in the thunk page still counts."""
    for symbol in (7, 3):
        f, m = _with_dvrt(symbol)
        g = bytearray(f)
        g[0x430] ^= 0xFF  # thunk + 0x30: the same page, outside every entry
        assert _ids(g, m)[1] != _ids(f, m)[0], symbol


def test_a_function_override_entry_of_an_unknown_kind_is_not_read():
    f, m = _with_dvrt(override=9)
    (mem, unread), (disk, _) = _read_only(f, m)
    assert mem != disk and unread == ["dynamic relocation symbol 7"]


def test_the_load_configuration_is_read_by_its_own_size():
    """The loader reads the structure's ``Size``, not the data directory's (old linkers
    write 0x40 there for compatibility)."""
    f, m = _with_dvrt(lc_dir_size=0x40)
    mem, disk = _ids(f, m)
    assert mem == disk and mem.count("-") == 4


def _read_only(f: bytes, m: bytes, base: int = LOADED) -> tuple[tuple, tuple]:
    return (
        _native._pe_read_only(lambda o, n: m[o : o + n] if o >= 0 else b"", True, base),
        _native._pe_read_only(lambda o, n: f[o : o + n] if o >= 0 else b"", False),
    )


def test_a_table_it_cannot_read_keeps_its_places_in_the_comparison():
    """Another table version: where the loader writes is not known, so nothing is left out
    and the table is reported. The thunk the loader patched then differs (a false alarm:
    the node is uncacheable); it never falls back to the header alone, which a same-second
    rebuild shares."""
    f, m = _with_dvrt(version=2)
    (mem, unread), (disk, _) = _read_only(f, m)
    assert mem != disk and mem.count("-") == 4
    assert unread == ["dynamic relocation table version 2"]
    unpatched = bytes(m[:0x2010]) + f[0x410:0x418] + bytes(m[0x2018:])
    assert _read_only(f, unpatched)[0][0] == disk  # not patched: the same image
    g = bytearray(f)
    g[0x210] ^= 0xFF
    assert _read_only(g, unpatched)[1][0] != disk  # and a rebuild is still seen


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


def test_a_delay_load_descriptor_holding_addresses_keeps_its_places_in_the_comparison():
    f, m = _with_delay_imports(attrs=0)
    (mem, unread), (disk, _) = _read_only(f, m)
    assert mem != disk and mem.count("-") == 4
    assert unread == ["delay-load descriptor holding addresses"]


def test_an_import_address_table_past_its_section_is_not_read():
    """A table that runs past the section holding it is not left out (it would hide bytes
    of another section)."""
    f = _image()
    struct.pack_into("<II", f, 0x58 + 112 + 8 * 12, RDATA, 0x100)  # .rdata maps 0x40 bytes
    (mem, unread), (disk, _) = _read_only(f, _loaded(f))
    assert mem != disk and unread == ["import address table"]


def test_a_read_outside_the_image_is_unreadable_not_skipped():
    """Memory is read within ``SizeOfImage`` only; a section that cannot be read gives an
    identity that equals no file's."""
    f = _image()
    short = _loaded(f)[: RDATA + 0x20]
    mem, disk = _ids(f, short)
    assert mem.endswith("-unreadable-memory") and mem != disk
    buf = ctypes.create_string_buffer(b"0123456789")
    read = _native._Mem(ctypes.addressof(buf), 10)
    assert read(6, 4) == b"6789" and read(6, 5) == b"" and read(-1, 2) == b""


def _imports_in(m: bytes) -> list:
    buf = ctypes.create_string_buffer(bytes(m), len(m))
    return _native._pe_imports_in_memory(ctypes.addressof(buf))


def test_the_imports_of_a_loaded_image_are_read_within_it():
    """``_pe_imports_in_memory`` reads within ``SizeOfImage`` only: a name outside the image
    raises (the caller then makes the node uncacheable) instead of reading other memory."""
    f = _image()
    struct.pack_into("<I", f, 0x58 + 240 + 40 + 8, 0x100)  # .rdata: 0x100 bytes
    struct.pack_into("<II", f, 0x58 + 112 + 8 * 1, RDATA + 0x40, 40)
    struct.pack_into("<5I", f, 0x440, 0, 0, 0, RDATA + 0x80, RDATA)  # name, first thunk
    f[0x480:0x489] = b"libx.dll\0"
    m = bytearray(_loaded(f))
    m[RDATA + 0x40 : RDATA + 0x100] = f[0x440:0x500]
    assert _imports_in(m) == [("libx.dll", False)]
    struct.pack_into("<I", m, RDATA + 0x40 + 12, 0x3FFC)  # the name runs past the image
    m[0x3FFC:0x4000] = b"abcd"
    with pytest.raises(ValueError, match="outside the image"):
        _imports_in(m)


def test_only_the_dlls_cpython_ships_next_to_the_interpreter_are_its_own(tmp_path):
    """python3.dll, python3XY.dll and the vcruntime140 DLLs in the interpreter's directory
    are the interpreter's; any other DLL there, and a vcruntime140.dll anywhere else, is a
    library a key names."""
    from aeroforge.graph import node

    minor = sys.version_info.minor
    shipped = {"python3.dll", f"python3{minor}.dll", "VCRUNTIME140.dll", "vcruntime140_1.dll"}
    for n in [*shipped, "other.dll", "msvcp140.dll", "python39.dll", "python3.exe"]:
        (tmp_path / n).touch()
    got = {os.path.basename(p) for p in node._interpreter_dlls([str(tmp_path)])}
    assert got == shipped
    project = tmp_path / "project"
    project.mkdir()
    (project / "vcruntime140.dll").touch()
    assert not node._is_interpreter_image(os.path.realpath(project / "vcruntime140.dll"), 1)
    assert not node._is_interpreter_image(os.path.realpath(tmp_path / "other.dll"), 1)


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


def test_in_memory_only_the_code_is_compared_with_the_file():
    """Read-only data an image writes itself is not compared in memory: MinGW's runtime
    pseudo-relocator fills ``.refptr`` slots in ``.rdata`` at start-up (found by the hosted
    x64 run, in casadi's extension and ``libcasadi.dll``). The file ID covers that data;
    the code must still be the file's, a relocated address in it rebased."""
    f = _image()
    m = bytearray(_loaded(f))
    m[RDATA + 0x28 : RDATA + 0x30] = struct.pack("<Q", 0x7FFA_0000_0040)  # a filled slot

    def code(image: bytes, in_memory: bool) -> str | None:
        got = _native._pe_read_only(lambda o, n: image[o : o + n] if o >= 0 else b"",
                                    in_memory, LOADED if in_memory else None, code_only=True)  # fmt: skip
        return got and got[0]

    assert code(bytes(m), True) == code(bytes(f), False)
    assert _ids(f, m)[0] != _ids(f, m)[1]  # everything mapped read-only: it differs
    m[TEXT + 0x10] ^= 0xFF  # code changed in memory
    assert code(bytes(m), True) != code(bytes(f), False)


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


#: ``amod.f()`` calls the first entry of a ``static const`` table of function pointers
#: (``.rdata``, relocated by the loader); ``pick`` keeps the compiler from folding the call
POINTER_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static double one(void) { return 1.0; }
static double two(void) { return 2.0; }
static double (*const table[2])(void) = { FIRST, SECOND };
static volatile int pick = 0;
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(table[pick]()); }
static PyMethodDef M[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef D = {PyModuleDef_HEAD_INIT, "amod", NULL, -1, M};
PyMODINIT_FUNC PyInit_amod(void) { return PyModule_Create(&D); }
"""

#: ``amod.f()`` returns the first value of a writable initialised array (``.data``)
DATA_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static double values[2] = { VALUE, 0.0 };
static volatile int pick = 0;
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(values[pick]); }
static PyMethodDef M[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef D = {PyModuleDef_HEAD_INIT, "amod", NULL, -1, M};
PyMODINIT_FUNC PyInit_amod(void) { return PyModule_Create(&D); }
"""


def _same_build(*paths: Path) -> None:
    """Give every file the same PE time stamps and build hash, as two builds in one second
    by a linker without ``/Brepro`` have: the COFF, debug-directory and export time stamps,
    and the ``/Brepro`` hash in the REPRO debug entry (zeroed)."""
    for p in paths:
        data = bytearray(p.read_bytes())
        layout = _native._pe_layout(lambda o, n, d=data: bytes(d[o : o + n]) if o >= 0 else b"")
        assert layout is not None

        def offset(rva: int, layout: dict = layout) -> int:
            for _name, va, vsize, rptr, rsize, _chars in layout["sections"]:
                if va <= rva < va + max(vsize, rsize):
                    return rptr + rva - va
            raise AssertionError(hex(rva))

        struct.pack_into("<I", data, _header(p)[0], 0x65000000)
        dirs = layout["dirs"]
        if dirs[0][0]:  # export directory: its TimeDateStamp
            struct.pack_into("<I", data, offset(dirs[0][0]) + 4, 0x65000000)
        if len(dirs) > 6 and dirs[6][0]:  # debug directory: 28-byte entries
            at = offset(dirs[6][0])
            for e in range(dirs[6][1] // 28):
                struct.pack_into("<I", data, at + 28 * e + 4, 0x65000000)
                kind, size, _rva, ptr = struct.unpack_from("<IIII", data, at + 28 * e + 12)
                if kind == 16:  # IMAGE_DEBUG_TYPE_REPRO
                    data[ptr : ptr + size] = bytes(size)
        p.write_bytes(bytes(data))


def _differ_only_in(old: Path, new: Path, section: bytes) -> None:
    a, b = old.read_bytes(), new.read_bytes()
    layout = _native._pe_layout(lambda o, n: a[o : o + n] if o >= 0 else b"")
    assert layout is not None and len(a) == len(b)
    where = {
        next((s[0] for s in layout["sections"] if s[3] <= i < s[3] + s[4]), b"?")
        for i in range(len(a))
        if a[i] != b[i]
    }
    count = sum(x != y for x, y in zip(a, b, strict=True))
    assert where == {section} and 0 < count <= 16, (where, count)


def _rebuilt_after_import(tmp_path: Path, build: Callable[[Path, float], Path], section: bytes):
    ext, nxt, nodes = tmp_path / "ext", tmp_path / "next", tmp_path / "nodes"
    for d in (ext, nxt, nodes):
        d.mkdir()
    old, new = build(ext, 1.0), build(nxt, 2.0)
    _same_build(old, new)
    _differ_only_in(old, new, section)
    H.node_module(nodes, "pe2", "pe2", "import amod", "amod.f()")
    pre = (
        "import amod, _native_build\n"
        f"_native_build.replace({str(new)!r}, {str(old)!r})"  # rebuilt after the import
    )
    store = tmp_path / "results"
    return [
        H.run_node([nodes, ext], "pe2", "N", store, pre),
        H.run_node([nodes, ext], "pe2", "N", store),
        H.run_node([nodes, ext], "pe2", "N", store),
    ]


@windows
@needs_cc
def test_a_rebuild_that_swaps_relocated_pointers_is_seen(tmp_path):
    """Identical headers and build hashes; only two relocated pointers in ``.rdata`` swapped."""

    def build(d: Path, value: float) -> Path:
        first, second = ("one", "two") if value == 1.0 else ("two", "one")
        src = POINTER_SOURCE.replace("FIRST", first).replace("SECOND", second)
        return H._cc(d, src, "amod" + H.EXT)

    got = _rebuilt_after_import(tmp_path, build, b".rdata")
    assert got == ["executed 1.0 cw=1", "executed 2.0", "cached 2.0"]


@windows
@needs_cc
def test_a_rebuild_that_changes_only_writable_data_is_seen(tmp_path):
    """Identical headers and build hashes; only an initialised writable array changed. The
    read-only sections are the same, so only the file ID of the mapped file tells the
    builds apart (the file at the path is a new file: the loaded one was renamed aside)."""

    def build(d: Path, value: float) -> Path:
        return H._cc(d, DATA_SOURCE.replace("VALUE", repr(value)), "amod" + H.EXT)

    got = _rebuilt_after_import(tmp_path, build, b".data")
    assert got == ["executed 1.0 cw=1", "executed 2.0", "cached 2.0"]
