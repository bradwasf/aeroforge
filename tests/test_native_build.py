"""The tests' portable native-fixture builder (``tests/_native_build.py``): what it builds
loads in this interpreter, on Windows with the interpreter's own architecture."""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
import sysconfig
from pathlib import Path

import _native_build as native
import pytest

needs_cc = pytest.mark.skipif(not native.have_cc(), reason="no C compiler")

EXT_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
double nbcore(void);
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(nbcore() + 0.5); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "nbext", NULL, -1, mm};
PyMODINIT_FUNC PyInit_nbext(void) { return PyModule_Create(&md); }
"""

#: the PE ``Machine`` of each Windows interpreter platform
PE_MACHINE = {"win-amd64": 0x8664, "win-arm64": 0xAA64, "win32": 0x14C}


def _pe_machine(path: Path) -> int:
    data = path.read_bytes()
    assert data[:2] == b"MZ"
    off = struct.unpack_from("<I", data, 0x3C)[0]
    assert data[off : off + 4] == b"PE\0\0"
    return struct.unpack_from("<H", data, off + 4)[0]


def _build(d: Path) -> tuple[Path, Path]:
    (d / "core.c").write_text(
        "double nbcore(void) { return 2.0; }\nstatic int hidden(void) { return 1; }\n"
    )
    lib = d / native.shlib("nbcore")
    native.cc(["-shared", "-fPIC", "-o", str(lib), str(d / "core.c")])
    (d / "nbext.c").write_text(EXT_SOURCE)
    flags = ["-shared", "-fPIC", "-I", sysconfig.get_paths()["include"]]
    if sys.platform == "darwin":
        flags += ["-undefined", "dynamic_lookup"]
    ext = d / ("nbext" + sysconfig.get_config_var("EXT_SUFFIX"))
    native.cc(
        [*flags, "-L", str(d), "-lnbcore", f"-Wl,-rpath,{d}", "-o", str(ext), str(d / "nbext.c")]
    )
    return lib, ext


@needs_cc
def test_a_plain_library_exports_its_functions(tmp_path):
    lib, _ = _build(tmp_path)
    get = ctypes.CDLL(str(lib)).nbcore
    get.restype = ctypes.c_double
    assert get() == 2.0
    with pytest.raises(AttributeError):  # a static function is not exported
        _ = ctypes.CDLL(str(lib)).hidden


@needs_cc
def test_an_extension_linking_a_library_imports_and_runs(tmp_path):
    _build(tmp_path)
    r = subprocess.run(
        [sys.executable, "-c", "import nbext; print(nbext.f())"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "2.5"


@needs_cc
@pytest.mark.skipif(os.name != "nt", reason="PE files: Windows")
def test_windows_builds_are_the_interpreters_architecture(tmp_path):
    lib, ext = _build(tmp_path)
    want = PE_MACHINE[sysconfig.get_platform()]
    assert _pe_machine(lib) == want and _pe_machine(ext) == want
    # nothing but the requested outputs is left next to them (objects, import libraries)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["core.c", "nbext.c", lib.name, ext.name]
    )


def test_an_unknown_flag_is_refused_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(native, "WINDOWS", True)
    monkeypatch.setattr(native, "_msvc_env", lambda: {"PATH": ""})
    with pytest.raises(NotImplementedError, match="-install_name"):
        native.cc(["-shared", "-install_name", "x", "-o", str(tmp_path / "x"), "x.c"])


@needs_cc
def test_the_same_source_builds_the_same_bytes(tmp_path):
    """Rebuilding a fixture from the same source at the same path restores the same file
    (some tests restore an earlier build and expect its digest, and so its key, again)."""
    lib, ext = _build(tmp_path)
    first = lib.read_bytes(), ext.read_bytes()
    lib.unlink()
    ext.unlink()
    lib, ext = _build(tmp_path)
    assert (lib.read_bytes(), ext.read_bytes()) == first
