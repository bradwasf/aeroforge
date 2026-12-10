"""Where compiled code lives, read from the running process (key schema ``/7``; R6-1, R6-5).

Two questions are answered here, using only the standard library (``ctypes``):

* **Which binary holds the code of a C object?** A C function, method, slot wrapper or
  getset descriptor points at its implementation through a ``PyMethodDef``, a slot
  function pointer or a ``PyGetSetDef`` (:func:`code_addresses`); a static type object
  lies in the data segment of its binary; ``dladdr`` (``GetModuleHandleExW`` on Windows)
  maps such an address to the file of the loaded image (:func:`address_info`). Pointers
  are read only from objects whose exact type fixes the layout (CPython's own
  ``builtin_function_or_method``, ``method_descriptor``, ``classmethod_descriptor``,
  ``wrapper_descriptor``, ``getset_descriptor`` and module objects; these layouts have been
  stable since CPython 3.3, and the header size is taken from ``object.__basicsize__``, so
  free-threaded builds are covered), and every read is checked against the object's own
  name before it is used.
* **Is the loaded image the file now on disk?** (:func:`image_id_in_memory`,
  :func:`image_id_of_bytes`) Mach-O: ``LC_UUID``; ELF: the GNU build-id note; both fall back
  to the bytes of the executable segment when the id is missing. PE (Windows, not exercised
  by the test suite): the header's time stamp, image size and checksum.

Everything returns None where it does not apply (not CPython, no ``ctypes``, an unknown
image format); callers treat None as "cannot tell" (see ``graph/node.py``).
"""

from __future__ import annotations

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


def module_def_address(mod: types.ModuleType) -> int | None:
    """Address of the ``PyModuleDef`` an extension module was created from (it lies in the
    module's binary), checked against the module's name; None for other modules."""
    if not _CPYTHON or not isinstance(mod, types.ModuleType):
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


# --- image identity: loaded image vs file on disk (R6-5) --------------------------------
_MH_MAGIC_64 = 0xFEEDFACF
_FAT_MAGIC = 0xCAFEBABE
_FAT_MAGIC_64 = 0xCAFEBABF
_LC_UUID = 0x1B
_LC_SEGMENT_64 = 0x19
_ELF_MAGIC = b"\x7fELF"
_PT_LOAD, _PT_NOTE = 1, 4
_PF_X = 1
_NT_GNU_BUILD_ID = 3


class _Mem:
    """Reads bytes from the loaded image (only within its headers and segments)."""

    def __init__(self, base: int) -> None:
        self.base = base

    def __call__(self, off: int, n: int) -> bytes:
        return ctypes.string_at(self.base + off, n)


def _macho(read: Callable[[int, int], bytes], off: int) -> dict[str, Any] | None:
    """Parse a 64-bit little-endian Mach-O header at ``off``: cpu type, ``LC_UUID`` and the
    file extent of ``__TEXT``."""
    hdr = read(off, 32)
    if len(hdr) < 32:
        return None
    magic, cputype, cpusub, _ft, ncmds, sizeofcmds = struct.unpack_from("<IiiIII", hdr)
    if magic != _MH_MAGIC_64 or sizeofcmds > 1 << 24:
        return None
    cmds = read(off + 32, sizeofcmds)
    out: dict[str, Any] = {"arch": (cputype, cpusub & 0x00FFFFFF), "uuid": None, "text": None}
    pos = 0
    for _ in range(ncmds):
        if pos + 8 > len(cmds):
            return None
        cmd, size = struct.unpack_from("<II", cmds, pos)
        if size < 8:
            return None
        if cmd == _LC_UUID and size >= 24:
            out["uuid"] = cmds[pos + 8 : pos + 24]
        elif cmd == _LC_SEGMENT_64 and size >= 72:
            name = cmds[pos + 8 : pos + 24].rstrip(b"\0")
            fileoff, filesize = struct.unpack_from("<QQ", cmds, pos + 40)
            if name == b"__TEXT" and fileoff == 0:
                out["text"] = filesize
        pos += size
    return out


def _elf(read: Callable[[int, int], bytes], in_memory: bool) -> dict[str, Any] | None:
    """Parse a 64-bit little-endian ELF image: GNU build-id and the executable segment.
    Offsets are file offsets for a file and load addresses (relative to the image base) in
    memory."""
    eh = read(0, 64)
    if len(eh) < 64 or eh[:4] != _ELF_MAGIC or eh[4] != 2 or eh[5] != 1:
        return None
    phoff = struct.unpack_from("<Q", eh, 32)[0]
    phentsize, phnum = struct.unpack_from("<HH", eh, 54)
    if phentsize < 56 or phnum > 4096:
        return None
    ph = read(phoff, phentsize * phnum)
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
    text = [s for s in loads if s[1] & _PF_X]
    if text:
        _t, _f, p_off, p_vaddr, p_filesz = text[0]
        out["text"] = (where(p_off, p_vaddr), p_filesz)
    return out


def _pe(read: Callable[[int, int], bytes]) -> str | None:  # pragma: no cover - Windows only
    dos = read(0, 64)
    if len(dos) < 64 or dos[:2] != b"MZ":
        return None
    lfanew = struct.unpack_from("<I", dos, 0x3C)[0]
    nt = read(lfanew, 24 + 68)
    if len(nt) < 92 or nt[:4] != b"PE\0\0":
        return None
    machine, _nsec, stamp = struct.unpack_from("<HHI", nt, 4)
    size_of_image = struct.unpack_from("<I", nt, 24 + 56)[0]
    checksum = struct.unpack_from("<I", nt, 24 + 64)[0]
    return f"pe:{machine:x}-{stamp:08x}-{size_of_image:x}-{checksum:08x}"


def image_id_in_memory(base: int) -> str | None:
    """Identity of the loaded image whose header is at ``base``: ``macho-uuid:…`` (its
    ``LC_UUID``), ``elf-uuid:…`` (its GNU build-id), ``macho-text:…`` / ``elf-text:…`` (SHA-256
    of ``__TEXT`` / the executable segment) when it has no id, ``pe:…`` on Windows; None for
    an unknown format."""
    if not _CPYTHON or not base:
        return None
    read = _Mem(base)
    try:
        head = read(0, 4)
        if head[:2] == b"MZ":  # pragma: no cover - Windows only
            return _pe(read)
        if head == _ELF_MAGIC:
            info = _elf(read, in_memory=True)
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


def image_id_of_bytes(data: bytes, like: str | None) -> str | None:
    """The identity (as :func:`image_id_in_memory` computes it) of the image file ``data``.
    ``like`` is the in-memory identity it is compared with: it selects the slice of a
    universal (fat) Mach-O file and the kind of identity (id or executable segment)."""
    if like is None:
        return None

    def read(off: int, n: int) -> bytes:
        return data[off : off + n]

    try:
        if like.startswith("pe:"):  # pragma: no cover - Windows only
            return _pe(read)
        if like.startswith("elf-"):
            info = _elf(read, in_memory=False)
            if info is not None and like.startswith("elf-text:"):
                info["uuid"] = None
            return _id_string("elf", info, read, None)
        if not like.startswith("macho-"):
            return None
        arch_s = like.split(":", 2)[1]
        cpu, sub = (int(x, 16) for x in arch_s.split("."))
        offsets = [0]
        magic = struct.unpack_from(">I", data, 0)[0] if len(data) >= 8 else 0
        if magic in (_FAT_MAGIC, _FAT_MAGIC_64):
            n = struct.unpack_from(">I", data, 4)[0]
            offsets = []
            for i in range(min(n, 64)):
                if magic == _FAT_MAGIC:
                    c, s, off = struct.unpack_from(">iiI", data, 8 + 20 * i)
                else:
                    c, s, off = struct.unpack_from(">iiQ", data, 8 + 32 * i)
                if c == cpu and (s & 0x00FFFFFF) == sub:
                    offsets.append(off)
        for off in offsets:
            info = _macho(read, off)
            if info is None or info["arch"] != (cpu, sub):
                continue
            if like.startswith("macho-text:"):
                info["uuid"] = None
            if info["text"] is not None:
                info["text"] = (off, info["text"])
            return _id_string("macho", info, read, info["arch"])
    except (struct.error, ValueError, IndexError):
        return None
    return None
