"""Where compiled code lives, read from the running process (key schema ``/8``; R6-1, R6-5,
R7-1 to R7-4, R7-6).

Three questions are answered here, using only the standard library (``ctypes``):

* **Which binary holds the code of a C object?** A C function, method, slot wrapper or
  getset descriptor points at its implementation through a ``PyMethodDef``, a slot
  function pointer or a ``PyGetSetDef`` (:func:`code_addresses`); a member descriptor at
  its ``PyMemberDef``, whose name string lies in the binary that defined it
  (:func:`member_name_address`); a type object holds its slot functions (``tp_new``,
  ``tp_dealloc``, ``tp_init``, ...; :func:`type_slot_addresses`); a static type object lies
  in the data segment of its binary; ``dladdr`` (``GetModuleHandleExW`` on Windows) maps
  such an address to the file of the loaded image (:func:`address_info`). Pointers are read
  only from objects whose exact type fixes the layout (CPython's own
  ``builtin_function_or_method``, ``method_descriptor``, ``classmethod_descriptor``,
  ``wrapper_descriptor``, ``getset_descriptor``, ``member_descriptor``, module and type
  objects; these layouts have been stable since CPython 3.3 (``PyTypeObject`` since 3.8),
  and the header size is taken from ``object.__basicsize__``, so free-threaded builds are
  covered), and every read is checked against the object before it is used (its name, or
  for a type object its size, flags, base and offsets).
* **Is the loaded image the file now on disk?** (:func:`image_id_in_memory`,
  :func:`image_id_of_bytes`) Mach-O: ``LC_UUID``. ELF: the GNU build-id note; without one,
  the bytes of every loaded segment of the file the image was mapped from (found by device
  and inode in ``/proc/self/maps``), after checking that its read-only segments are the
  ones in memory (R7-6). PE (Windows): likewise, the bytes of everything the file maps, once
  the file the image is mapped from is shown to be the file at its path (same volume and
  file ID) and its read-only sections to be the ones in memory, compared as at load
  address 0 (relocated addresses rebased, the places the loader overwrites left out).
* **Which shared libraries does a binary link, and which loaded images are they?**
  (:func:`linked_libraries`, :func:`loaded_images`, :func:`install_name_in_memory`):
  Mach-O ``LC_LOAD_DYLIB`` (and its weak, re-export, lazy and upward forms) with ``LC_RPATH``,
  ELF ``DT_NEEDED`` with ``DT_RUNPATH``/``DT_RPATH`` and ``DT_SONAME``, PE imports (R7-4).

Everything returns None where it does not apply (not CPython, no ``ctypes``, an unknown
image format); callers treat None as "cannot tell" (see ``graph/node.py``).
"""

from __future__ import annotations

import bisect
import ctypes
import functools
import hashlib
import os
import struct
import sys
import types
from collections.abc import Callable
from typing import Any

_P = ctypes.sizeof(ctypes.c_void_p)
_HEAD = object.__basicsize__  # PyObject header (larger on free-threaded builds)
_CPYTHON = sys.implementation.name == "cpython" and _P == 8

_METHOD_DESCRIPTOR = type(list.append)
_CLASSMETHOD_DESCRIPTOR = type(dict.__dict__["fromkeys"])
_WRAPPER_DESCRIPTOR = type(object.__init__)
_GETSET_DESCRIPTOR = type(type.__dict__["__dict__"])


def _ptr(addr: int) -> int:
    return ctypes.c_void_p.from_address(addr).value or 0


def _cstr(addr: int) -> bytes | None:
    return ctypes.c_char_p(addr).value if addr else None


def _named(addr: int, name: Any) -> bool:
    """True if the C string at ``addr`` is ``name`` (the check made before a read is used)."""
    return isinstance(name, str) and _cstr(addr) == name.encode("utf-8", "surrogatepass")


def code_addresses(obj: Any) -> list[int] | None:
    """Addresses of the C functions implementing ``obj`` (a C function or method, a slot
    wrapper, or a getset descriptor), or None if ``obj`` is not one of CPython's own C
    callable types (whose layout is known) or a read does not check out."""
    if not _CPYTHON:
        return None
    t = type(obj)
    base = id(obj)
    try:
        if t is types.BuiltinFunctionType:  # PyCFunctionObject: m_ml
            ml = _ptr(base + _HEAD)
            return [_ptr(ml + _P)] if ml and _named(_ptr(ml), obj.__name__) else None
        if t is _METHOD_DESCRIPTOR or t is _CLASSMETHOD_DESCRIPTOR:  # PyMethodDescrObject
            ml = _ptr(base + _HEAD + 3 * _P)  # after d_type, d_name, d_qualname
            return [_ptr(ml + _P)] if ml and _named(_ptr(ml), obj.__name__) else None
        if t is _WRAPPER_DESCRIPTOR:  # PyWrapperDescrObject: d_base, d_wrapped
            wb = _ptr(base + _HEAD + 3 * _P)
            if not wb or not _named(_ptr(wb), obj.__name__):
                return None
            return [_ptr(base + _HEAD + 4 * _P)]
        if t is _GETSET_DESCRIPTOR:  # PyGetSetDescrObject: d_getset -> PyGetSetDef
            gs = _ptr(base + _HEAD + 3 * _P)
            if not gs or not _named(_ptr(gs), obj.__name__):
                return None
            return [a for a in (_ptr(gs + _P), _ptr(gs + 2 * _P)) if a]
    except Exception:  # pragma: no cover - defensive: an unexpected attribute error
        return None
    return None


_MEMBER_DESCRIPTOR = types.MemberDescriptorType


def member_name_address(obj: Any) -> int | None:
    """Address of the name string of the ``PyMemberDef`` behind member descriptor ``obj``
    (it lies in the binary that defined the member; for ``__slots__`` of a Python class it
    lies on the heap), checked against the descriptor's name; None otherwise."""
    if not _CPYTHON or type(obj) is not _MEMBER_DESCRIPTOR:
        return None
    md = _ptr(id(obj) + _HEAD + 3 * _P)  # PyMemberDescrObject: PyDescr_COMMON, d_member
    if not md:
        return None
    name = _ptr(md)  # PyMemberDef.name
    return name if name and _named(name, getattr(obj, "__name__", None)) else None


#: ``PyTypeObject`` function slots, by index after ``ob_size`` (CPython 3.8 to 3.14):
#: tp_dealloc, tp_getattr, tp_setattr, tp_repr, tp_hash, tp_call, tp_str, tp_getattro,
#: tp_setattro, tp_traverse, tp_clear, tp_richcompare, tp_iter, tp_iternext, tp_descr_get,
#: tp_descr_set, tp_init, tp_alloc, tp_new, tp_free, tp_is_gc, tp_del, tp_finalize,
#: tp_vectorcall. (The number, sequence, mapping, async and buffer tables are reached
#: through the slot wrappers in the type's namespace.)
_TYPE_FUNCTION_SLOTS: tuple[int, ...] = (
    *(3, 5, 6, 8, 12, 13, 14, 15, 16, 20, 21, 22),
    *(24, 25, 31, 32, 34, 35, 36, 37, 38, 44, 46, 47),
)


def type_slot_addresses(t: type) -> list[int] | None:
    """Addresses of the slot functions of type object ``t`` (``tp_new``, ``tp_dealloc``,
    ``tp_init``, ... as the interpreter calls them, inherited ones included), or None if
    the layout cannot be confirmed: before anything is read, the type object's
    ``tp_basicsize``, ``tp_itemsize``, ``tp_flags``, ``tp_base``, ``tp_weaklistoffset`` and
    ``tp_dictoffset`` must equal what the type reports."""
    if not _CPYTHON or not isinstance(t, type):
        return None
    head = id(t) + _HEAD + _P  # PyObject_VAR_HEAD: the object header, then ob_size

    def at(i: int) -> int:
        return head + i * _P

    try:
        base = t.__base__
        if (
            ctypes.c_ssize_t.from_address(at(1)).value != t.__basicsize__
            or ctypes.c_ssize_t.from_address(at(2)).value != t.__itemsize__
            or ctypes.c_ulong.from_address(at(18)).value != t.__flags__
            or _ptr(at(29)) != (id(base) if base is not None else 0)
            or ctypes.c_ssize_t.from_address(at(23)).value != t.__weakrefoffset__
            or ctypes.c_ssize_t.from_address(at(33)).value != t.__dictoffset__
        ):
            return None
        return [a for a in (_ptr(at(i)) for i in _TYPE_FUNCTION_SLOTS) if a]
    except Exception:  # pragma: no cover - defensive: an unexpected attribute error
        return None


def module_def_address(mod: types.ModuleType) -> int | None:
    """Address of the ``PyModuleDef`` an extension module was created from (it lies in the
    module's binary), checked against the module's name; None for other modules."""
    if not _CPYTHON or not issubclass(type(mod), types.ModuleType):
        return None
    md = _ptr(id(mod) + _HEAD + _P)  # PyModuleObject: md_dict, md_def
    if not md:
        return None
    name = getattr(mod, "__name__", None)
    if not isinstance(name, str):
        return None
    m_name = _cstr(_ptr(md + _HEAD + 3 * _P))  # PyModuleDef_Base: header, m_init, m_index, m_copy
    if m_name is None:
        return None
    full = name.encode("utf-8", "surrogatepass")
    if m_name != full and m_name != full.rpartition(b".")[2]:
        return None
    return md


@functools.lru_cache(maxsize=1)
def resolver() -> Callable[[int], tuple[str, int] | None] | None:
    if not _CPYTHON:
        return None
    try:
        if os.name == "nt":  # pragma: no cover - not exercised by the test suite
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
            get_handle = k32.GetModuleHandleExW
            get_handle.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
            get_handle.restype = ctypes.c_int
            get_name = k32.GetModuleFileNameW
            get_name.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
            get_name.restype = ctypes.c_uint32
            from_address_unchanged_refcount = 0x4 | 0x2

            def resolve_nt(addr: int) -> tuple[str, int] | None:
                handle = ctypes.c_void_p()
                if not get_handle(
                    from_address_unchanged_refcount, ctypes.c_void_p(addr), ctypes.byref(handle)
                ):
                    return None
                buf = ctypes.create_unicode_buffer(32768)
                if not get_name(handle, buf, len(buf)) or not handle.value:
                    return None
                return buf.value, handle.value

            return resolve_nt

        class _DlInfo(ctypes.Structure):
            _fields_ = [
                ("dli_fname", ctypes.c_char_p),
                ("dli_fbase", ctypes.c_void_p),
                ("dli_sname", ctypes.c_char_p),
                ("dli_saddr", ctypes.c_void_p),
            ]

        try:
            dladdr = ctypes.CDLL(None).dladdr
        except AttributeError:  # pragma: no cover - older glibc: dladdr lives in libdl
            from ctypes import util as ctypes_util

            dladdr = ctypes.CDLL(ctypes_util.find_library("dl")).dladdr
        dladdr.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DlInfo)]
        dladdr.restype = ctypes.c_int

        def resolve_posix(addr: int) -> tuple[str, int] | None:
            info = _DlInfo()
            if not dladdr(ctypes.c_void_p(addr), ctypes.byref(info)) or not info.dli_fname:
                return None
            if not info.dli_fbase:
                return None
            return os.fsdecode(info.dli_fname), info.dli_fbase

        return resolve_posix
    except Exception:  # pragma: no cover - no usable ctypes: nothing can be resolved
        return None


def address_info(addr: int) -> tuple[str, int] | None:
    """``(real path of the loaded image's file, image base address)`` for an address inside
    a loaded binary, or None (not CPython, no such call, or an address outside any image:
    code generated at run time)."""
    resolve = resolver()
    if resolve is None or not addr:
        return None
    got = resolve(addr)
    if got is None:
        return None
    real = _realpaths.get(got[0])
    if real is None:
        # glibc reports the main program by the name it was started with (``python3``):
        # only an absolute name is resolved (the interpreter is recognised by its image base,
        # :func:`interpreter_bases`)
        real = os.path.realpath(got[0]) if os.path.isabs(got[0]) else got[0]
        _realpaths[got[0]] = real
    return real, got[1]


@functools.lru_cache(maxsize=1)
def interpreter_bases() -> frozenset[int]:
    """Image bases of the interpreter's own code: the image holding ``len`` and the one
    holding the static type ``int`` (the executable, or ``libpython`` when it is shared)."""
    out: set[int] = set()
    for addr in (*(code_addresses(len) or ()), id(int) if _CPYTHON else 0):
        info = address_info(addr) if addr else None
        if info is not None:
            out.add(info[1])
    return frozenset(out)


#: ``file name reported for a loaded image -> its real path`` (an image's name is fixed when
#: it is loaded).
_realpaths: dict[str, str] = {}


# --- image identity: loaded image vs file on disk (R6-5, R7-6) ---------------------------
_MH_MAGIC_64 = 0xFEEDFACF
_FAT_MAGIC = 0xCAFEBABE
_FAT_MAGIC_64 = 0xCAFEBABF
_LC_UUID = 0x1B
_LC_SEGMENT_64 = 0x19
_LC_ID_DYLIB = 0xD
_LC_RPATH = 0x8000001C
#: Mach-O load commands naming a library to load: ``LC_LOAD_DYLIB``, ``LC_LAZY_LOAD_DYLIB``,
#: ``LC_LOAD_WEAK_DYLIB`` (weak: may be missing), ``LC_REEXPORT_DYLIB``,
#: ``LC_LOAD_UPWARD_DYLIB``.
_LC_DYLIBS = {0xC: False, 0x20: False, 0x80000018: True, 0x8000001F: False, 0x80000023: False}
_ELF_MAGIC = b"\x7fELF"
_PT_LOAD, _PT_DYNAMIC, _PT_NOTE = 1, 2, 4
_PF_X, _PF_W = 1, 2
_NT_GNU_BUILD_ID = 3
_DT_NEEDED, _DT_STRTAB, _DT_STRSZ, _DT_SONAME, _DT_RPATH, _DT_RUNPATH = 1, 5, 10, 14, 15, 29


class _Mem:
    """Reads bytes from the loaded image (only within its headers and segments). With
    ``size`` (a PE image's ``SizeOfImage``), a read outside ``[0, size)`` returns nothing,
    which the caller counts as unreadable."""

    def __init__(self, base: int, size: int | None = None) -> None:
        self.base = base
        self.size = size

    def __call__(self, off: int, n: int) -> bytes:
        if self.size is not None and (off < 0 or n < 0 or off + n > self.size):
            return b""
        return ctypes.string_at(self.base + off, n)


def _lc_str(cmds: bytes, pos: int, size: int) -> str | None:
    """The ``lc_str`` of the load command at ``pos`` (its offset is the word after
    ``cmd``/``cmdsize``)."""
    off = struct.unpack_from("<I", cmds, pos + 8)[0]
    if off < 12 or off >= size:
        return None
    raw = cmds[pos + off : pos + size].split(b"\0", 1)[0]
    return os.fsdecode(raw)


def _macho(read: Callable[[int, int], bytes], off: int) -> dict[str, Any] | None:
    """Parse a 64-bit little-endian Mach-O header at ``off``: cpu type, ``LC_UUID``, the file
    extent of ``__TEXT``, the install name (``LC_ID_DYLIB``), the libraries it loads and its
    ``LC_RPATH`` entries."""
    hdr = read(off, 32)
    if len(hdr) < 32:
        return None
    magic, cputype, cpusub, _ft, ncmds, sizeofcmds = struct.unpack_from("<IiiIII", hdr)
    if magic != _MH_MAGIC_64 or sizeofcmds > 1 << 24:
        return None
    cmds = read(off + 32, sizeofcmds)
    out: dict[str, Any] = {
        "arch": (cputype, cpusub & 0x00FFFFFF),
        "uuid": None,
        "text": None,
        "id": None,
        "needed": [],
        "rpaths": [],
    }
    pos = 0
    for _ in range(ncmds):
        if pos + 8 > len(cmds):
            return None
        cmd, size = struct.unpack_from("<II", cmds, pos)
        if size < 8 or pos + size > len(cmds):
            return None
        if cmd == _LC_UUID and size >= 24:
            out["uuid"] = cmds[pos + 8 : pos + 24]
        elif cmd == _LC_SEGMENT_64 and size >= 72:
            name = cmds[pos + 8 : pos + 24].rstrip(b"\0")
            fileoff, filesize = struct.unpack_from("<QQ", cmds, pos + 40)
            if name == b"__TEXT" and fileoff == 0:
                out["text"] = filesize
        elif cmd == _LC_ID_DYLIB and size >= 24:
            out["id"] = _lc_str(cmds, pos, size)
        elif cmd in _LC_DYLIBS and size >= 24:
            name_s = _lc_str(cmds, pos, size)
            if name_s:
                out["needed"].append((name_s, _LC_DYLIBS[cmd]))
        elif cmd == _LC_RPATH and size >= 12:
            rp = _lc_str(cmds, pos, size)
            if rp:
                out["rpaths"].append(rp)
        pos += size
    return out


def _elf(read: Callable[[int, int], bytes], in_memory: bool) -> dict[str, Any] | None:
    """Parse a 64-bit little-endian ELF image: GNU build-id, its loadable segments and its
    dynamic section. Offsets are file offsets for a file and load addresses (relative to the
    image base) in memory."""
    eh = read(0, 64)
    if len(eh) < 64 or eh[:4] != _ELF_MAGIC or eh[4] != 2 or eh[5] != 1:
        return None
    phoff = struct.unpack_from("<Q", eh, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", eh, 54)
    if phentsize < 56 or phnum > 4096:
        return None
    ph = read(phoff, phentsize * phnum)
    if len(ph) < phentsize * phnum:
        return None
    segs = []
    for i in range(phnum):
        p_type, p_flags, p_off, p_vaddr, _pa, p_filesz = struct.unpack_from(
            "<IIQQQQ", ph, i * phentsize
        )
        segs.append((p_type, p_flags, p_off, p_vaddr, p_filesz))
    loads = [s for s in segs if s[0] == _PT_LOAD]
    if not loads:
        return None
    bias = loads[0][3] - loads[0][2]  # vaddr of file offset 0 (first PT_LOAD maps it)

    def where(off: int, vaddr: int) -> int:
        return vaddr - bias if in_memory else off

    out: dict[str, Any] = {"arch": None, "uuid": None, "text": None}
    for p_type, _f, p_off, p_vaddr, p_filesz in segs:
        if p_type != _PT_NOTE or p_filesz > 1 << 20:
            continue
        if not any(ld[3] <= p_vaddr and p_vaddr + p_filesz <= ld[3] + ld[4] for ld in loads):
            continue  # not inside a loaded segment: not readable in memory
        notes = read(where(p_off, p_vaddr), p_filesz)
        pos = 0
        while pos + 12 <= len(notes):
            namesz, descsz, ntype = struct.unpack_from("<III", notes, pos)
            name_end = pos + 12 + ((namesz + 3) & ~3)
            desc = notes[name_end : name_end + descsz]
            if ntype == _NT_GNU_BUILD_ID and notes[pos + 12 : pos + 12 + namesz] == b"GNU\0":
                out["uuid"] = desc
                break
            pos = name_end + ((descsz + 3) & ~3)
        if out["uuid"] is not None:
            break
    #: ``(where, size, writable, file offset)`` of every loadable segment, in header order
    out["loads"] = [(where(o, v), n, bool(f & _PF_W), o) for _t, f, o, v, n in loads]
    dyn = next((s for s in segs if s[0] == _PT_DYNAMIC), None)
    out["dynamic"] = None if dyn is None else (where(dyn[2], dyn[3]), dyn[4])
    out["to_file"] = [(v, o, n) for _t, _f, o, v, n in loads]  # vaddr -> file offset
    return out


def _elf_dynamic(read: Callable[[int, int], bytes], info: dict[str, Any]) -> dict[str, Any]:
    """``DT_NEEDED``, ``DT_SONAME`` and ``DT_RUNPATH``/``DT_RPATH`` of an ELF *file*."""
    out: dict[str, Any] = {"id": None, "needed": [], "rpaths": [], "runpath": None}
    if info.get("dynamic") is None:
        return out
    off, size = info["dynamic"]
    raw = read(off, min(size, 1 << 20))
    tags: list[tuple[int, int]] = []
    for i in range(len(raw) // 16):
        tag, val = struct.unpack_from("<qQ", raw, 16 * i)
        if tag == 0:
            break
        tags.append((tag, val))
    strtab = next((v for t, v in tags if t == _DT_STRTAB), None)
    strsz = next((v for t, v in tags if t == _DT_STRSZ), 0)
    if strtab is None:
        return out
    seg = next(((v, o) for v, o, n in info["to_file"] if v <= strtab < v + n), None)
    if seg is None:
        return out
    table = read(strtab - seg[0] + seg[1], min(strsz, 1 << 24))

    def string(i: int) -> str:
        return os.fsdecode(table[i:].split(b"\0", 1)[0])

    for t, v in tags:
        if t == _DT_NEEDED:
            out["needed"].append((string(v), False))
        elif t == _DT_SONAME:
            out["id"] = string(v)
        elif t == _DT_RUNPATH:
            out["runpath"] = string(v).split(":")
        elif t == _DT_RPATH:
            out["rpaths"] = string(v).split(":")
    return out


_SCN_MEM_WRITE, _SCN_MEM_EXECUTE = 0x80000000, 0x20000000
#: file systems whose file IDs name one file for its lifetime (FAT and exFAT derive theirs
#: from a directory entry, which a new file may reuse; network shares need not keep them)
_NT_STABLE_FILE_IDS = {"NTFS", "ReFS"}
_PE_RELOC_DIR, _PE_LOAD_CONFIG_DIR, _PE_IAT_DIR, _PE_DELAY_DIR = 5, 10, 12, 13
#: base relocation types: padding, and the two the loader adds its load delta to (32- and
#: 64-bit addresses); an image with another type has a relocation table this does not read
_PE_REL_ABSOLUTE, _PE_REL_HIGHLOW, _PE_REL_DIR64 = 0, 3, 10
_PE_REL_WIDTH = {_PE_REL_HIGHLOW: 4, _PE_REL_DIR64: 8}
#: sections mapped read-only that are written all the same: ``.00cfg`` (the guard-check
#: pointers the loader sets) and ``.mrdata`` (mutable read-only data: state a DLL keeps
#: read-only and reprotects to change, as ntdll.dll and dbghelp.dll do)
_PE_WRITTEN_READ_ONLY = {b".00cfg", b".mrdata"}
#: dynamic value relocation symbols (winnt.h ``IMAGE_DYNAMIC_RELOCATION_*``): import control
#: transfer (DWORD entries), indirect control transfer and switch-table branch (WORD
#: entries), each giving the page offset of an instruction the loader may rewrite; ARM64X
#: and ARM64 kernel import call transfer (variable-size records: their whole pages are left
#: out); function override (records holding base relocation blocks)
_PE_DVRT_IMPORT_CONTROL, _PE_DVRT_INDIR_CONTROL, _PE_DVRT_SWITCHTABLE = 3, 4, 5
_PE_DVRT_ARM64X, _PE_DVRT_FUNCTION_OVERRIDE, _PE_DVRT_ARM64_KERNEL_IMPORT = 6, 7, 8
#: bytes left out from the page offset of an instruction a dynamic relocation names: the
#: instruction there (an x64 instruction is at most 15 bytes; ARM64 ones are 4)
_PE_INSTRUCTION_BYTES = 16
#: bytes a function-override relocation entry rewrites, by its kind (winnt.h
#: ``IMAGE_FUNCTION_OVERRIDE_*``; 0 is padding): an x64 32-bit relative address, an ARM64
#: ``B``/``BL`` instruction, an ARM64 thunk (taken as an instruction window)
_PE_OVERRIDE_BYTES = {1: 4, 2: 4, 3: _PE_INSTRUCTION_BYTES}
#: offset of ``DynamicValueRelocTableOffset`` in the load configuration (PE32, PE32+)
_PE_DVRT_FIELD = {False: 0x88, True: 0xE0}


def _pe_layout(read: Callable[[int, int], bytes]) -> dict[str, Any] | None:
    """Header fields, data directories and section table of a PE image (file or memory)."""
    dos = read(0, 64)
    if len(dos) < 64 or dos[:2] != b"MZ":
        return None
    lfanew = struct.unpack_from("<I", dos, 0x3C)[0]
    coff = read(lfanew, 24)
    if len(coff) < 24 or coff[:4] != b"PE\0\0":
        return None
    machine, nsec, stamp = struct.unpack_from("<HHI", coff, 4)
    opt_size = struct.unpack_from("<H", coff, 20)[0]
    opt = read(lfanew + 24, opt_size)
    dd = {0x10B: 96, 0x20B: 112}.get(struct.unpack_from("<H", opt, 0)[0] if len(opt) >= 2 else 0)
    if dd is None or len(opt) < dd:
        return None
    plus = dd == 112
    count = min(struct.unpack_from("<I", opt, dd - 4)[0], 16, (len(opt) - dd) // 8)
    table = read(lfanew + 24 + opt_size, 40 * nsec)
    if len(table) < 40 * nsec:
        return None
    sections = []
    for i in range(nsec):
        name, vsize, va, rsize, rptr = struct.unpack_from("<8sIIII", table, 40 * i)
        chars = struct.unpack_from("<I", table, 40 * i + 36)[0]
        sections.append((name.rstrip(b"\0"), va, vsize, rptr, rsize, chars))
    size_of_image, size_of_headers = struct.unpack_from("<II", opt, 56)
    return {
        "plus": plus,
        "image_base": struct.unpack_from("<Q", opt, 24)[0]
        if plus
        else struct.unpack_from("<I", opt, 28)[0],
        "size_of_image": size_of_image,
        "size_of_headers": size_of_headers,
        "head": f"pe:{machine:x}-{stamp:08x}-{size_of_image:x}-"
        f"{struct.unpack_from('<I', opt, 64)[0]:08x}",
        "dirs": [struct.unpack_from("<II", opt, dd + 8 * i) for i in range(count)],
        "sections": sections,
    }


def _pe_file_at(
    read: Callable[[int, int], bytes], layout: dict[str, Any]
) -> Callable[[int, int], bytes]:
    """``at(rva, n)`` on a PE file: the bytes the loader maps at ``rva``."""

    def at(rva: int, n: int) -> bytes:
        for _name, va, vsize, rptr, rsize, _chars in layout["sections"]:
            if va <= rva < va + max(vsize, rsize) and rva - va < rsize:
                return read(rptr + rva - va, min(n, rsize - (rva - va)))
        return b""

    return at


def _pe_in_one_section(layout: dict[str, Any], rva: int, n: int) -> bool:
    """True if ``[rva, rva + n)`` lies inside one section as mapped."""
    return any(
        va <= rva and rva + n <= va + (vsize or rsize)
        for _name, va, vsize, _rptr, rsize, _chars in layout["sections"]
    )


class _PeTables:
    """Where the loader writes into a PE image as it maps it, read from the image's tables:
    ``masks`` (``(rva, size)`` it overwrites: left out), ``rebase`` (``(rva, width)`` of each
    address it adds its load delta to) and ``unread`` (tables that could not be read; their
    places stay in the comparison, so they can only cause a false alarm)."""

    def __init__(self) -> None:
        self.masks: list[tuple[int, int]] = []
        self.rebase: list[tuple[int, int]] = []
        self.unread: list[str] = []


def _pe_blocks(data: bytes) -> list[tuple[int, bytes]] | None:
    """``(page rva, entries)`` of a list of relocation blocks (page RVA, block size, entries),
    or None if it is malformed."""
    out, pos = [], 0
    while pos + 8 <= len(data):
        page, block = struct.unpack_from("<II", data, pos)
        if block < 8 or pos + block > len(data):
            return None
        out.append((page, data[pos + 8 : pos + block]))
        pos += block
    return out if pos == len(data) else None


def _pe_base_relocations(
    layout: dict[str, Any], at: Callable[[int, int], bytes], t: _PeTables
) -> None:
    dirs = layout["dirs"]
    if len(dirs) <= _PE_RELOC_DIR or not dirs[_PE_RELOC_DIR][0]:
        return
    rva, size = dirs[_PE_RELOC_DIR]
    data = at(rva, size)
    blocks = (
        _pe_blocks(data) if len(data) == size and _pe_in_one_section(layout, rva, size) else None
    )
    if blocks is None:
        t.unread.append("base relocation table")
        return
    other = set()
    for page, entries in blocks:
        for (e,) in struct.iter_unpack("<H", entries[: len(entries) & ~1]):
            kind, where = e >> 12, page + (e & 0xFFF)
            if kind in _PE_REL_WIDTH:
                t.rebase.append((where, _PE_REL_WIDTH[kind]))
            elif kind != _PE_REL_ABSOLUTE:
                other.add(kind)
    t.unread += [f"base relocation type {k}" for k in sorted(other)]


def _pe_import_address_table(layout: dict[str, Any], t: _PeTables) -> None:
    dirs = layout["dirs"]
    if len(dirs) <= _PE_IAT_DIR or not dirs[_PE_IAT_DIR][0]:
        return
    rva, size = dirs[_PE_IAT_DIR]
    if _pe_in_one_section(layout, rva, size):
        t.masks.append((rva, size))
    else:
        t.unread.append("import address table")


def _pe_delay_load(layout: dict[str, Any], at: Callable[[int, int], bytes], t: _PeTables) -> None:
    """The delay-load import address tables and module handles: the delay-load helper fills
    them on a function's first call, also where they lie in a section mapped read-only."""
    dirs, ptr = layout["dirs"], 8 if layout["plus"] else 4
    if len(dirs) <= _PE_DELAY_DIR or not dirs[_PE_DELAY_DIR][0]:
        return
    rva, size = dirs[_PE_DELAY_DIR]
    table = at(rva, size)
    if len(table) != size or not _pe_in_one_section(layout, rva, size):
        t.unread.append("delay-load import table")
        return
    for pos in range(0, size - 31, 32):
        attrs, _name, handle, iat, names = struct.unpack_from("<5I", table, pos)
        if not (attrs or handle or iat or names):
            return
        if not attrs & 1:
            t.unread.append("delay-load descriptor holding addresses")
            continue
        count = 0
        while count < 1 << 16:
            entry = at(names + ptr * count, ptr)
            if len(entry) < ptr or not int.from_bytes(entry, "little"):
                break
            count += 1
        if len(entry) < ptr or count >= 1 << 16:
            t.unread.append("delay-load name table")
            continue
        for where, n in ((handle, ptr if handle else 0), (iat, ptr * count)):
            if not n:
                continue
            if _pe_in_one_section(layout, where, n):
                t.masks.append((where, n))
            else:
                t.unread.append("delay-load import address table")


def _pe_dynamic_relocations(
    layout: dict[str, Any], at: Callable[[int, int], bytes], t: _PeTables
) -> None:
    """The places the load configuration's dynamic value relocation table (DVRT) lets the
    loader patch: the function-override thunks of current Windows DLLs and of the MSVC
    runtime DLLs (``fothk``), and the instructions of the other symbols it reads."""
    dirs, plus = layout["dirs"], layout["plus"]
    if len(dirs) <= _PE_LOAD_CONFIG_DIR or not dirs[_PE_LOAD_CONFIG_DIR][0]:
        return
    lc_rva = dirs[_PE_LOAD_CONFIG_DIR][0]
    field = _PE_DVRT_FIELD[plus]
    head = at(lc_rva, 4)
    if len(head) < 4:
        t.unread.append("load configuration")
        return
    if struct.unpack_from("<I", head)[0] < field + 6:  # its own Size, as the loader reads it
        return  # a load configuration from before the table existed
    where = at(lc_rva + field, 6)
    if len(where) < 6:
        t.unread.append("load configuration")
        return
    offset, section = struct.unpack_from("<IH", where)
    if not section:
        return
    if section > len(layout["sections"]):
        t.unread.append("dynamic relocation table")
        return
    rva = layout["sections"][section - 1][1] + offset
    hdr = at(rva, 8)
    version, size = struct.unpack_from("<II", hdr) if len(hdr) == 8 else (0, -1)
    data = at(rva + 8, size) if size >= 0 else b""
    if len(data) != size or not _pe_in_one_section(layout, rva, 8 + size):
        t.unread.append("dynamic relocation table")
        return
    if version != 1:
        t.unread.append(f"dynamic relocation table version {version}")
        return
    entry = "<QI" if plus else "<II"
    step, pos = struct.calcsize(entry), 0
    while pos < size:
        if pos + step > size:
            t.unread.append("dynamic relocation table")
            return
        symbol, n = struct.unpack_from(entry, data, pos)
        body = data[pos + step : pos + step + n]
        pos += step + n
        if len(body) != n:
            t.unread.append("dynamic relocation table")
            return
        if not _pe_dynamic_entry(symbol, body, t):
            t.unread.append(f"dynamic relocation symbol {symbol}")


def _pe_dynamic_entry(symbol: int, body: bytes, t: _PeTables) -> bool:
    """Adds the places one DVRT entry names to ``t``; False if it is not read."""
    if symbol == _PE_DVRT_FUNCTION_OVERRIDE:
        # IMAGE_FUNCTION_OVERRIDE_HEADER (size of the records), then records: original RVA,
        # BDD offset, size of the RVA list, size of the relocation blocks (entries: kind in
        # the top 4 bits, page offset below); the branch descriptor data after the records
        # holds no place the loader writes
        if len(body) < 4 or struct.unpack_from("<I", body)[0] > len(body) - 4:
            return False
        records = body[4 : 4 + struct.unpack_from("<I", body)[0]]
        found: list[tuple[int, int]] = []
        rp = 0
        while rp < len(records):
            if rp + 16 > len(records):
                return False
            _orig, _bdd, rvas, size = struct.unpack_from("<IIII", records, rp)
            start = rp + 16 + rvas
            blocks = _pe_blocks(records[start : start + size])
            if start + size > len(records) or blocks is None:
                return False
            for page, entries in blocks:
                for (e,) in struct.iter_unpack("<H", entries[: len(entries) & ~1]):
                    kind = e >> 12
                    if kind in _PE_OVERRIDE_BYTES:
                        found.append((page + (e & 0xFFF), _PE_OVERRIDE_BYTES[kind]))
                    elif kind:
                        return False
            rp = start + size
        t.masks += found
        return True
    blocks = _pe_blocks(body)
    if blocks is None:
        return False
    if symbol in (_PE_DVRT_ARM64X, _PE_DVRT_ARM64_KERNEL_IMPORT):
        t.masks += [(page, 0x1000) for page, _entries in blocks]
        return True
    width = {_PE_DVRT_IMPORT_CONTROL: 4, _PE_DVRT_INDIR_CONTROL: 2, _PE_DVRT_SWITCHTABLE: 2}
    if symbol not in width:
        return False
    fmt = "<I" if width[symbol] == 4 else "<H"
    for page, entries in blocks:
        usable = len(entries) - len(entries) % width[symbol]
        for (e,) in struct.iter_unpack(fmt, entries[:usable]):
            t.masks.append((page + (e & 0xFFF), _PE_INSTRUCTION_BYTES))
    return True


def _pe_tables(layout: dict[str, Any], at: Callable[[int, int], bytes]) -> _PeTables:
    t = _PeTables()
    _pe_base_relocations(layout, at, t)
    _pe_import_address_table(layout, t)
    _pe_delay_load(layout, at, t)
    _pe_dynamic_relocations(layout, at, t)
    t.masks.sort()
    t.rebase.sort()
    return t


def _pe_read_only_digest(
    layout: dict[str, Any],
    at: Callable[[int, int], bytes],
    t: _PeTables,
    base: int,
    code_only: bool = False,
) -> str | None:
    """SHA-256 of every section the loader maps read-only (code, read-only data) as it would
    be at load address 0: each address the loader relocated has ``base`` (the address the
    image was loaded at, or the preferred base for a file) taken off, and the places it
    overwrites (``t.masks``) are zeroed, so a loaded image and the file it came from give the
    same digest and a changed pointer is still seen. Sections written all the same
    (``_PE_WRITTEN_READ_ONLY``) are left out; with ``code_only``, every section that is not
    executable too. None if a section cannot be read."""
    mstarts = [m[0] for m in t.masks]
    reach = max((k for _m, k in t.masks), default=0)
    rstarts = [r[0] for r in t.rebase]
    h = hashlib.sha256()
    total = 0
    for name, va, vsize, _rptr, rsize, chars in layout["sections"]:
        n = min(vsize or rsize, rsize)
        if chars & _SCN_MEM_WRITE or name in _PE_WRITTEN_READ_ONLY or n <= 0:
            continue
        if code_only and not chars & _SCN_MEM_EXECUTE:
            continue
        total += n
        if total > 1 << 30:
            return None
        data = bytearray(at(va, n))
        if len(data) != n:
            return None
        for r, w in t.rebase[bisect.bisect_left(rstarts, va) :]:
            if r + w > va + n:
                break
            value = int.from_bytes(data[r - va : r - va + w], "little")
            data[r - va : r - va + w] = ((value - base) % (1 << 8 * w)).to_bytes(w, "little")
        for m, k in t.masks[max(0, bisect.bisect_left(mstarts, va - reach)) :]:
            if m >= va + n:
                break
            lo, hi = max(m, va) - va, min(m + k, va + n) - va
            if lo < hi:
                data[lo:hi] = bytes(hi - lo)
        h.update(struct.pack("<II", va, n))
        h.update(data)
    return h.hexdigest()


def _pe_read_only(
    read: Callable[[int, int], bytes],
    in_memory: bool,
    base: int | None = None,
    code_only: bool = False,
) -> tuple[str, list[str]] | None:
    """``(identity, tables not read)`` of a PE image's read-only sections
    (:func:`_pe_read_only_digest`, after the header's machine, time stamp, image size and
    checksum); None if it is not a PE image. ``base``: where the image in memory was loaded
    (``read.base`` by default); a file is taken at its preferred base. A section that cannot
    be read gives an identity of its side alone, which equals no identity of the other."""
    layout = _pe_layout(read)
    if layout is None:
        return None
    if in_memory:
        at, base = read, getattr(read, "base", None) if base is None else base
        if base is None:
            raise ValueError("the load address of an image in memory is needed")
    else:
        at, base = _pe_file_at(read, layout), layout["image_base"]
    t = _pe_tables(layout, at)
    digest = _pe_read_only_digest(layout, at, t, base, code_only)
    if digest is None:
        return f"{layout['head']}-unreadable-{'memory' if in_memory else 'file'}", t.unread
    return f"{layout['head']}-{digest}", t.unread


def _pe(read: Callable[[int, int], bytes], in_memory: bool, base: int | None = None) -> str | None:
    """The identity :func:`_pe_read_only` gives (without the tables not read)."""
    got = _pe_read_only(read, in_memory, base)
    return None if got is None else got[0]


def _pe_file_digest(read: Callable[[int, int], bytes]) -> str | None:
    """``pe:<header fields>-<SHA-256>`` of everything a PE file maps (its headers and every
    section's raw data, writable data included), or ``pe-unreadable-file`` if part of it
    cannot be read; None if it is not a PE file."""
    layout = _pe_layout(read)
    if layout is None:
        return None
    h = hashlib.sha256()
    total = 0
    for off, n in [(0, layout["size_of_headers"])] + [
        (rptr, rsize) for _name, _va, _vsize, rptr, rsize, _chars in layout["sections"]
    ]:
        total += n
        data = read(off, n) if total <= 1 << 30 else b""
        if len(data) != n:
            return "pe-unreadable-file"
        h.update(struct.pack("<QQ", off, n))
        h.update(data)
    return f"{layout['head']}-{h.hexdigest()}"


_warned_images: set[tuple[str, str]] = set()


def _warn_image(path: str, what: str) -> None:
    """A warning, once per image and reason, that part of an image's check was not made."""
    if (path, what) in _warned_images:
        return
    _warned_images.add((path, what))
    import warnings

    warnings.warn(f"{path}: {what}", RuntimeWarning, stacklevel=3)


def _nt_file_id(handle: int) -> bytes | None:  # pragma: no cover - Windows only
    """The volume and file ID of an open file (``FileIdInfo``; without it, the volume serial
    number and file index), or None."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    ex = k32.GetFileInformationByHandleEx
    ex.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    ex.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(24)  # FILE_ID_INFO
    if ex(handle, 18, buf, 24):
        return b"id:" + buf.raw
    old = k32.GetFileInformationByHandle
    old.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    old.restype = ctypes.c_int
    info = ctypes.create_string_buffer(52)  # BY_HANDLE_FILE_INFORMATION
    if old(handle, info):
        serial = struct.unpack_from("<I", info.raw, 28)[0]
        high, low = struct.unpack_from("<II", info.raw, 44)
        return b"ix:" + struct.pack("<IQ", serial, high << 32 | low)
    return None


def _nt_file_system(handle: int) -> str | None:  # pragma: no cover - Windows only
    """The name of the file system of an open file (``NTFS``, ``ReFS``, ``FAT32``, ...)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    get = k32.GetVolumeInformationByHandleW
    get.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_void_p,
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]  # fmt: skip
    get.restype = ctypes.c_int
    name = ctypes.create_unicode_buffer(64)
    return name.value if get(handle, None, 0, None, None, None, name, len(name)) else None


def _nt_mapped_file_id(base: int) -> bytes | None:  # pragma: no cover - Windows only
    """The volume and file ID of the file the image at ``base`` is mapped from. Its name is
    the file's current one (``GetMappedFileNameW``: a renamed file is followed), as an NT
    device path, opened through ``\\\\?\\GLOBALROOT``."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    mapped = k32.K32GetMappedFileNameW
    mapped.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    mapped.restype = ctypes.c_uint32
    buf = ctypes.create_unicode_buffer(32768)
    if not mapped(k32.GetCurrentProcess(), base, buf, len(buf)):
        return None
    create = k32.CreateFileW
    create.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                       ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]  # fmt: skip
    create.restype = ctypes.c_void_p
    # FILE_READ_ATTRIBUTES, every share mode, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS
    h = create("\\\\?\\GLOBALROOT" + buf.value, 0x80, 7, None, 3, 0x02000000, None)
    if h in (None, ctypes.c_void_p(-1).value):
        return None
    try:
        return _nt_file_id(h)
    finally:
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle(h)


def _nt_module_file_name(base: int) -> str | None:  # pragma: no cover - Windows only
    """The path the image at ``base`` was loaded from (``GetModuleFileNameW``, fixed at
    load), or None."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    get = k32.GetModuleFileNameW
    get.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    get.restype = ctypes.c_uint32
    buf = ctypes.create_unicode_buffer(32768)
    return buf.value if get(base, buf, len(buf)) else None


def _pe_id_in_memory(base: int) -> str | None:  # pragma: no cover - Windows only
    """Identity of the loaded PE image at ``base``, the counterpart of
    :func:`_elf_id_in_memory`.

    The file the image is mapped from must be the file now at the path it was loaded from:
    the same volume and file ID, on a file system whose file IDs name one file for its
    lifetime (``_NT_STABLE_FILE_IDS``). Windows refuses to open a file for writing while an
    image section maps it, so that file's bytes are the ones mapped, writable and read-only
    data included; a rebuild that replaces the file (renaming the loaded one aside, as
    installers and these tests do) is a new file ID. As a second check, the code in memory
    must be the file's (:func:`_pe_read_only` of the executable sections, relocated
    addresses rebased and the places the loader overwrites left out). Read-only data is not
    compared in memory: an image may rewrite it itself (``.mrdata``; MinGW's runtime
    pseudo-relocator fills the ``.refptr`` slots of auto-imported data, as casadi's
    extension and ``libcasadi.dll`` show), and the file ID already covers it. The identity
    is then :func:`_pe_file_digest` of the file, which :func:`image_id_of_file` computes for
    the file that was hashed. Otherwise it is ``pe-stale:`` or, where the check cannot be
    made, ``pe-unverified:`` (with a warning); neither equals a file's identity, so the node
    is uncacheable: a false alarm at worst."""
    head = _Mem(base, 0x1000)  # the header page
    layout = _pe_layout(head)
    if layout is None:
        return f"pe-unverified:{base:x}"
    mem = _Mem(base, layout["size_of_image"])
    path = _nt_module_file_name(base)
    if not path:
        return f"pe-unverified:{base:x}"
    import msvcrt

    try:
        with open(path, "rb") as f:
            handle = msvcrt.get_osfhandle(f.fileno())  # type: ignore[attr-defined]
            here, system = _nt_file_id(handle), _nt_file_system(handle)
            data = f.read()
    except OSError:
        return f"pe-stale:{base:x}"
    if system not in _NT_STABLE_FILE_IDS:
        _warn_image(path, f"on a {system or 'unknown'} file system a file ID may name another "
                    "file later, so the loaded image cannot be checked; keys that include it "
                    "are uncacheable")  # fmt: skip
        return f"pe-unverified:{base:x}"
    mapped = _nt_mapped_file_id(base)
    if here is None or mapped is None:
        _warn_image(path, "the file ID of the image or of its file could not be read; "
                    "keys that include it are uncacheable")  # fmt: skip
        return f"pe-unverified:{base:x}"
    if here != mapped:
        return f"pe-stale:{base:x}"

    def read(off: int, n: int) -> bytes:
        return data[off : off + n] if off >= 0 else b""

    in_memory = _pe_read_only(mem, True, base, code_only=True)
    on_disk = _pe_read_only(read, False, code_only=True)
    if in_memory is None or on_disk is None:
        return f"pe-unverified:{base:x}"
    for what in sorted(set(in_memory[1] + on_disk[1])):
        _warn_image(path, f"{what} not read; its places are compared as they are")
    if in_memory[0] != on_disk[0]:
        return f"pe-stale:{base:x}"
    return _pe_file_digest(read)


def _pe_imports_in_memory(base: int) -> list[tuple[str, bool]]:  # pragma: no cover - Windows
    """Names of the DLLs a loaded PE32+ image imports (delay-loaded ones are weak). Every
    read stays within the image (``SizeOfImage``); a read outside it raises."""
    layout = _pe_layout(_Mem(base, 0x1000))
    if layout is None or not layout["plus"]:  # PE32+ only
        raise ValueError("not a PE32+ image")
    read = _Mem(base, layout["size_of_image"])
    out: list[tuple[str, bool]] = []
    for index, size, name_at, weak in ((1, 20, 12, False), (13, 32, 4, True)):
        rva = layout["dirs"][index][0] if len(layout["dirs"]) > index else 0
        if not rva:
            continue
        for i in range(4096):
            desc = read(rva + size * i, size)
            if len(desc) < size:
                raise ValueError("import descriptor outside the image")
            if not any(desc):
                break
            name_rva = struct.unpack_from("<I", desc, name_at)[0]
            if name_rva:
                name = read(name_rva, min(260, layout["size_of_image"] - name_rva))
                if b"\0" not in name:
                    raise ValueError("import name outside the image")
                out.append((os.fsdecode(name.split(b"\0", 1)[0]), weak))
    return out


def mapped_file(base: int) -> tuple[int, int, int, str] | None:
    """``(device major, device minor, inode, path)`` of the file mapped at ``base`` (the image's
    first segment), from ``/proc/self/maps`` (Linux); None where that cannot be read. A path
    ending in `` (deleted)`` means the file was removed or replaced since it was mapped."""
    try:
        with open("/proc/self/maps", "rb") as f:
            for line in f:
                parts = line.split(None, 5)
                if len(parts) < 6 or int(parts[0].split(b"-", 1)[0], 16) != base:
                    continue
                if int(parts[2], 16) != 0:
                    return None
                major, minor = (int(x, 16) for x in parts[3].split(b":"))
                return major, minor, int(parts[4]), os.fsdecode(parts[5].rstrip(b"\n"))
    except (OSError, ValueError):
        return None
    return None


def _elf_segments_digest(read: Callable[[int, int], bytes], info: dict[str, Any]) -> str:
    """SHA-256 of the file bytes of every loadable segment of an ELF file, in header order
    (code, read-only data and the initial content of writable data)."""
    h = hashlib.sha256()
    for _where, n, _w, off in info["loads"]:
        if n > 1 << 30:
            raise ValueError("segment too large")
        h.update(struct.pack("<QQ", off, n))
        h.update(read(off, n))
    return h.hexdigest()


def _elf_id_in_memory(base: int, info: dict[str, Any]) -> str | None:
    """Identity of a loaded ELF image without a build-id (R7-6).

    Writable segments cannot be compared in memory (relocations and the running code change
    them), so the image is identified by the *file it was mapped from*: the device and inode
    of its mapping (``/proc/self/maps``) must be those of the file now at the mapping's path,
    and that file's read-only segments must be the bytes in memory. Its identity is then
    :func:`_elf_segments_digest` of that file, which :func:`image_id_of_bytes` computes for
    the file that was hashed: a rebuild that changes only ``.data`` and replaces the file
    (a new inode, as compilers and installers do) is told apart. Not seen: an in-place
    overwrite that keeps the inode, which changes the read-only pages in memory along with
    the file but not the writable pages already copied (graph.md, "Still not covered").

    Without ``/proc/self/maps`` (another ELF platform) the read-only segments in memory are
    hashed (``elf-ro:``), so a change of code or read-only data is still seen."""
    mem = _Mem(base)
    mapped = mapped_file(base)
    if mapped is None:
        h = hashlib.sha256()
        for where, n, writable, _off in info["loads"]:
            if not writable and n <= 1 << 30:
                h.update(struct.pack("<Q", n))
                h.update(mem(where, n))
        return "elf-ro:" + h.hexdigest()
    major, minor, ino, path = mapped
    stale = f"elf-stale:{major}.{minor}.{ino}"  # equals no file's identity
    if path.endswith(" (deleted)") or not os.path.isabs(path):
        return stale
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            if (os.major(st.st_dev), os.minor(st.st_dev), st.st_ino) != (major, minor, ino):
                return stale
            data = f.read()
    except OSError:
        return stale

    def read(off: int, n: int) -> bytes:
        return data[off : off + n]

    finfo = _elf(read, in_memory=False)
    if finfo is None or len(finfo["loads"]) != len(info["loads"]):
        return stale
    for (where, n, writable, _o), (_w, fn, fwritable, foff) in zip(
        info["loads"], finfo["loads"], strict=True
    ):
        if n != fn or writable != fwritable:
            return stale
        if not writable and mem(where, n) != read(foff, n):
            return stale  # the mapped file was changed in place since it was loaded
    return "elf-text:" + _elf_segments_digest(read, finfo)


def image_id_in_memory(base: int) -> str | None:
    """Identity of the loaded image whose header is at ``base``: ``macho-uuid:…`` (its
    ``LC_UUID``), ``elf-uuid:…`` (its GNU build-id), ``elf-text:…`` (an ELF image without
    one: :func:`_elf_id_in_memory`), ``macho-text:…`` (SHA-256 of ``__TEXT``; current macOS
    loads no image without ``LC_UUID``), ``pe:…`` on Windows; None for an unknown format."""
    if not _CPYTHON or not base:
        return None
    read = _Mem(base)
    try:
        head = read(0, 4)
        if head[:2] == b"MZ":  # pragma: no cover - Windows only
            try:
                return _pe_id_in_memory(base)
            except Exception:
                return f"pe-unverified:{base:x}"  # equals no file's identity
        if head == _ELF_MAGIC:
            info = _elf(read, in_memory=True)
            if info is not None and not info["uuid"]:
                return _elf_id_in_memory(base, info)
            kind = "elf"
        elif struct.unpack("<I", head)[0] == _MH_MAGIC_64:
            info = _macho(read, 0)
            kind = "macho"
            if info is not None and info["text"] is not None:
                info["text"] = (0, info["text"])
        else:
            return None
    except Exception:  # pragma: no cover - defensive
        return None
    return _id_string(kind, info, read, info["arch"] if info else None)


def _id_string(
    kind: str, info: dict[str, Any] | None, read: Callable[[int, int], bytes], arch: Any
) -> str | None:
    if info is None:
        return None
    a = "" if arch is None else f"{arch[0]:x}.{arch[1]:x}:"
    if info["uuid"]:
        return f"{kind}-uuid:{a}{info['uuid'].hex()}"
    if info["text"] is not None:
        off, n = info["text"]
        if n > 1 << 30:
            return None
        return f"{kind}-text:{a}{hashlib.sha256(read(off, n)).hexdigest()}"
    return None


def _macho_slice(read: Callable[[int, int], bytes], like: str) -> int | None:
    """Offset of the Mach-O slice whose architecture is the one in ``like`` (a
    ``macho-…:<cpu>.<sub>:…`` identity), in a thin or universal (fat) file."""
    arch_s = like.split(":", 2)[1]
    cpu, sub = (int(x, 16) for x in arch_s.split("."))
    offsets = [0]
    head = read(0, 8)
    magic = struct.unpack_from(">I", head, 0)[0] if len(head) >= 8 else 0
    if magic in (_FAT_MAGIC, _FAT_MAGIC_64):
        n = min(struct.unpack_from(">I", head, 4)[0], 64)
        table = read(8, 32 * n)
        offsets = []
        for i in range(n):
            if magic == _FAT_MAGIC:
                c, s, off = struct.unpack_from(">iiI", table, 20 * i)
            else:
                c, s, off = struct.unpack_from(">iiQ", table, 32 * i)
            if c == cpu and (s & 0x00FFFFFF) == sub:
                offsets.append(off)
    for off in offsets:
        info = _macho(read, off)
        if info is not None and info["arch"] == (cpu, sub):
            return off
    return None


def file_reader(f: Any) -> Callable[[int, int], bytes]:
    """``read(offset, n)`` on an open binary file (``os.pread`` where available), so headers
    are parsed without reading a whole library."""
    if hasattr(os, "pread"):

        def pread(off: int, n: int) -> bytes:  # holds ``f``, so its descriptor stays open
            return os.pread(f.fileno(), n, off) if off >= 0 and n >= 0 else b""

        return pread

    def read(off: int, n: int) -> bytes:  # pragma: no cover - Windows only
        if off < 0 or n < 0:
            return b""
        f.seek(off)
        return f.read(n)

    return read


def image_id_of_bytes(data: bytes, like: str | None) -> str | None:
    """The identity (as :func:`image_id_in_memory` computes it) of the image file ``data``.
    ``like`` is the in-memory identity it is compared with: it selects the slice of a
    universal (fat) Mach-O file and the kind of identity (id, segments)."""
    return image_id_of_file(lambda off, n: data[off : off + n] if off >= 0 else b"", like)


def image_id_of_file(read: Callable[[int, int], bytes], like: str | None) -> str | None:
    """:func:`image_id_of_bytes` for a file read through ``read(offset, n)``."""
    if like is None:
        return None
    try:
        if like.startswith("pe:"):  # pragma: no cover - Windows only
            return _pe_file_digest(read)
        if like.startswith("elf-"):
            info = _elf(read, in_memory=False)
            if info is None:
                return None
            if like.startswith("elf-uuid:"):
                return _id_string("elf", {**info, "text": None}, read, None)
            if like.startswith("elf-text:"):
                return "elf-text:" + _elf_segments_digest(read, info)
            if like.startswith("elf-ro:"):
                h = hashlib.sha256()
                for _w, n, writable, off in info["loads"]:
                    if not writable and n <= 1 << 30:
                        h.update(struct.pack("<Q", n))
                        h.update(read(off, n))
                return "elf-ro:" + h.hexdigest()
            return None
        if not like.startswith("macho-"):
            return None
        off = _macho_slice(read, like)
        if off is None:
            return None
        info = _macho(read, off)
        if info is None:
            return None
        if like.startswith("macho-text:"):
            info["uuid"] = None
        if info["text"] is not None:
            info["text"] = (off, info["text"])
        return _id_string("macho", info, read, info["arch"])
    except (struct.error, ValueError, IndexError, OSError):
        return None


# --- linked libraries (R7-4) --------------------------------------------------------------
def linked_libraries(read: Callable[[int, int], bytes], like: str | None) -> dict[str, Any] | None:
    """What the image file read through ``read(offset, n)`` (whose loaded image has identity
    ``like``) asks the loader for: ``{"format", "id", "needed": [(name, weak)], "rpaths",
    "runpath"}``. Mach-O: install name, ``LC_*_DYLIB`` and ``LC_RPATH``; ELF: ``DT_SONAME``,
    ``DT_NEEDED``, ``DT_RPATH`` and ``DT_RUNPATH``. None for another format (PE imports are
    read from memory, :func:`pe_imports`)."""
    if like is None:
        return None
    try:
        if like.startswith("elf-"):
            info = _elf(read, in_memory=False)
            if info is None:
                return None
            return {"format": "elf", **_elf_dynamic(read, info)}
        if like.startswith("macho-"):
            off = _macho_slice(read, like)
            info = None if off is None else _macho(read, off)
            if info is None:
                return None
            return {
                "format": "macho",
                "id": info["id"],
                "needed": info["needed"],
                "rpaths": info["rpaths"],
                "runpath": None,
            }
    except (struct.error, ValueError, IndexError, OSError):
        return None
    return None


def pe_imports(base: int) -> list[tuple[str, bool]] | None:  # pragma: no cover - Windows
    """DLL names imported by the loaded PE image at ``base`` (delay-loaded ones weak)."""
    if not _CPYTHON or os.name != "nt":
        return None
    try:
        return _pe_imports_in_memory(base)
    except Exception:
        return None


def install_name_in_memory(base: int) -> str | None:
    """``LC_ID_DYLIB`` of the loaded Mach-O image at ``base`` (None for another format)."""
    if not _CPYTHON or not base:
        return None
    try:
        read = _Mem(base)
        if struct.unpack("<I", read(0, 4))[0] != _MH_MAGIC_64:
            return None
        info = _macho(read, 0)
    except Exception:  # pragma: no cover - defensive
        return None
    return None if info is None else info["id"]


def loaded_images() -> list[tuple[str, int]] | None:
    """``(file name as the loader reports it, image base)`` of every image loaded in the
    process (macOS: ``_dyld_get_image_*``; Linux: ``dl_iterate_phdr``; Windows:
    ``EnumProcessModules``), or None where they cannot be listed. Names are reported as the
    loader resolved them; the main program's may be empty or relative."""
    if not _CPYTHON:
        return None
    try:
        if os.name == "nt":  # pragma: no cover - Windows only
            return _loaded_images_nt()
        libc = ctypes.CDLL(None)
        if sys.platform == "darwin":
            count = libc._dyld_image_count
            count.restype = ctypes.c_uint32
            header = libc._dyld_get_image_header
            header.argtypes = [ctypes.c_uint32]
            header.restype = ctypes.c_void_p
            name = libc._dyld_get_image_name
            name.argtypes = [ctypes.c_uint32]
            name.restype = ctypes.c_char_p
            out = []
            for i in range(count()):
                h, n = header(i), name(i)
                if h and n:
                    out.append((os.fsdecode(n), h))
            return out
        return _loaded_images_phdr(libc)
    except Exception:  # pragma: no cover - no usable loader interface
        return None


_count_fn: list[Any] = []


def image_count() -> int | None:
    """Number of images loaded in the process, cheaply (macOS: ``_dyld_image_count``;
    Linux: a counting ``dl_iterate_phdr``), or None where it cannot be told. Used to tell
    whether the loaded images changed since a result was cached."""
    if not _CPYTHON or os.name == "nt":
        return None
    try:
        if not _count_fn:
            libc = ctypes.CDLL(None)
            if sys.platform == "darwin":
                fn = libc._dyld_image_count
                fn.restype = ctypes.c_uint32
                _count_fn.append(fn)
            else:
                cb_t = ctypes.CFUNCTYPE(
                    ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p
                )
                it = libc.dl_iterate_phdr
                it.argtypes = [cb_t, ctypes.c_void_p]
                it.restype = ctypes.c_int
                n = [0]

                def visit(_info: Any, _size: int, _data: Any) -> int:
                    n[0] += 1
                    return 0

                cb = cb_t(visit)

                def count() -> int:
                    n[0] = 0
                    it(cb, None)
                    return n[0]

                _count_fn.append(count)
        return int(_count_fn[0]())
    except Exception:  # pragma: no cover - no usable loader interface
        return None


def _loaded_images_phdr(libc: Any) -> list[tuple[str, int]] | None:
    class _Info(ctypes.Structure):
        _fields_ = [
            ("dlpi_addr", ctypes.c_void_p),
            ("dlpi_name", ctypes.c_char_p),
            ("dlpi_phdr", ctypes.c_void_p),
            ("dlpi_phnum", ctypes.c_uint16),
        ]

    callback_t = ctypes.CFUNCTYPE(
        ctypes.c_int, ctypes.POINTER(_Info), ctypes.c_size_t, ctypes.c_void_p
    )
    out: list[tuple[str, int]] = []

    def visit(info: Any, _size: int, _data: Any) -> int:
        i = info.contents
        bias = i.dlpi_addr or 0
        lows = []
        for k in range(i.dlpi_phnum):
            p_type, _f, _o, p_vaddr = struct.unpack_from(
                "<IIQQ", ctypes.string_at(i.dlpi_phdr + 56 * k, 24)
            )
            if p_type == _PT_LOAD:
                lows.append(p_vaddr)
        if lows:
            page = os.sysconf("SC_PAGE_SIZE")
            out.append((os.fsdecode(i.dlpi_name or b""), bias + (min(lows) & ~(page - 1))))
        return 0

    iterate = libc.dl_iterate_phdr
    iterate.argtypes = [callback_t, ctypes.c_void_p]
    iterate.restype = ctypes.c_int
    iterate(callback_t(visit), None)
    return out


def _loaded_images_nt() -> list[tuple[str, int]]:  # pragma: no cover - Windows only
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    enum = k32.K32EnumProcessModules
    enum.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    enum.restype = ctypes.c_int
    k32.GetCurrentProcess.restype = ctypes.c_void_p
    get_name = k32.GetModuleFileNameW
    get_name.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32]
    get_name.restype = ctypes.c_uint32
    handles = (ctypes.c_void_p * 4096)()
    needed = ctypes.c_uint32()
    if not enum(k32.GetCurrentProcess(), handles, ctypes.sizeof(handles), ctypes.byref(needed)):
        return []
    out = []
    for h in handles[: needed.value // ctypes.sizeof(ctypes.c_void_p)]:
        buf = ctypes.create_unicode_buffer(32768)
        if h and get_name(h, buf, len(buf)):
            out.append((buf.value, h))
    return out
