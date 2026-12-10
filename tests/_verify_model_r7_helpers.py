"""TEST-ONLY helpers for the round-7 re-check suites (``verify_model_r7_*.py``).

Each ``build_*`` compiles a tiny project extension (or shared library) whose behaviour
returns ``value``, writing the binary to a temporary file and renaming it into place (a new
inode, as compilers and installers do). The round-6 helpers (``_verify_model_r6_helpers``)
provide ``run_node``, ``node_module`` and ``make_dist``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
from pathlib import Path

import _verify_model_r6_helpers as H6

EXT = H6.EXT
DARWIN = sys.platform == "darwin"


def cc(dest: Path, src: str, out: str, extra: list[str] | None = None) -> Path:
    """Compile ``src`` into ``dest/out`` (shared object), via a temporary file + rename."""
    c = dest / f"_{out}.c"
    c.write_text(src)
    tmp = dest / f"_{out}.tmp"
    flags = ["-shared", "-fPIC"]
    if DARWIN:
        flags += ["-undefined", "dynamic_lookup"]
    subprocess.run(
        [
            "cc",
            *flags,
            "-I",
            sysconfig.get_paths()["include"],
            *(extra or []),
            "-o",
            str(tmp),
            str(c),
        ],
        check=True,
        capture_output=True,
    )
    c.unlink()
    target = dest / out
    os.replace(tmp, target)
    return target


# --- A2: a C type defined in one extension and subclassed in another ---------------------
A2_BASE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* get(PyObject* s, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef tm[] = {{"get", get, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static PyType_Slot hs[] = {{Py_tp_methods, tm}, {Py_tp_new, PyType_GenericNew}, {0, NULL}};
static PyType_Spec sB = {"r7base.Base", sizeof(PyObject), 0,
                         Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE, hs};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7base", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r7base(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "Base", PyType_FromSpec(&sB));
  return m;
}
"""

#: ``r7sub.Sub``: a heap subclass of ``r7base.Base`` with a C method of its own (``other``);
#: ``r7sub.Bare``: a heap subclass with no code of its own. Neither changes ``get``.
A2_SUB = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* other(PyObject* s, PyObject* a) { return PyLong_FromLong(7); }
static PyMethodDef tm[] = {{"other", other, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static PyType_Slot hs[] = {{Py_tp_methods, tm}, {0, NULL}};
static PyType_Slot none[] = {{0, NULL}};
static PyType_Spec sS = {"r7sub.Sub", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hs};
static PyType_Spec sN = {"r7sub.Bare", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, none};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7sub", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r7sub(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* a = PyImport_ImportModule("r7base");
  if (!m || !a) return NULL;
  PyObject* base = PyObject_GetAttrString(a, "Base");
  PyModule_AddObject(m, "Sub", PyType_FromSpecWithBases(&sS, base));
  PyModule_AddObject(m, "Bare", PyType_FromSpecWithBases(&sN, base));
  return m;
}
"""


def build_a2_base(dest: Path, value: float) -> Path:
    return cc(dest, A2_BASE.replace("VALUE", repr(float(value))), "r7base" + EXT)


def build_a2_sub(dest: Path) -> Path:
    return cc(dest, A2_SUB, "r7sub" + EXT)


# --- A3: a heap type whose own code pointers all lie in the interpreter -----------------
#: ``r7mem.P``: ``tp_new`` (in this binary) sets the member ``x`` to ``value``; the member is
#: a ``PyMemberDef``; ``tp_getattro`` is the interpreter's ``PyObject_GenericGetAttr`` (the
#: only slot wrapper in the type's namespace).
A3_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stddef.h>
typedef struct { PyObject_HEAD double x; } PObj;
static PyObject* pnew(PyTypeObject* t, PyObject* a, PyObject* k) {
  PObj* o = (PObj*)t->tp_alloc(t, 0);
  if (o) o->x = VALUE;
  return (PyObject*)o;
}
static PyMemberDef mem[] = {{"x", Py_T_DOUBLE, offsetof(PObj, x), Py_READONLY, NULL},
                            {NULL, 0, 0, 0, NULL}};
static PyType_Slot hs[] = {{Py_tp_new, pnew}, {Py_tp_members, mem},
                           {Py_tp_getattro, PyObject_GenericGetAttr}, {0, NULL}};
static PyType_Spec sP = {"r7mem.P", sizeof(PObj), 0, Py_TPFLAGS_DEFAULT, hs};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7mem", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r7mem(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "P", PyType_FromSpec(&sP));
  return m;
}
"""


def build_a3(dest: Path, value: float) -> Path:
    return cc(dest, A3_SOURCE.replace("VALUE", repr(float(value))), "r7mem" + EXT)


# --- A4: a multi-phase (PEP 489) extension, re-imported after a rebuild ------------------
A4_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static int ex(PyObject* m) { return 0; }
static PyModuleDef_Slot slots[] = {{Py_mod_exec, ex}, {0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7mp", NULL, 0, mm, slots};
PyMODINIT_FUNC PyInit_r7mp(void) { return PyModuleDef_Init(&md); }
"""


def build_a4(dest: Path, value: float) -> Path:
    return cc(dest, A4_SOURCE.replace("VALUE", repr(float(value))), "r7mp" + EXT)


# --- A5: a project extension calling a separately built project shared library ----------
def core_lib_name() -> str:
    return "libr7core" + (".dylib" if DARWIN else ".so")


def build_a5_core(dest: Path, value: float) -> Path:
    extra = ["-install_name", "@rpath/" + core_lib_name()] if DARWIN else []
    return cc(dest, f"double r7core(void) {{ return {float(value)!r}; }}\n", core_lib_name(), extra)


A5_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
double r7core(void);
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(r7core()); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7wrap", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r7wrap(void) { return PyModule_Create(&md); }
"""


def build_a5_wrapper(dest: Path) -> Path:
    extra = ["-L", str(dest), "-lr7core", f"-Wl,-rpath,{dest}"]
    return cc(dest, A5_SOURCE, "r7wrap" + EXT, extra)


# --- A6: a ufunc made by a project extension --------------------------------------------
A6_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#define NPY_NO_DEPRECATED_API NPY_2_0_API_VERSION
#include <numpy/ndarraytypes.h>
#include <numpy/ufuncobject.h>
static void loop(char** args, const npy_intp* dims, const npy_intp* steps, void* data) {
  char* out = args[1];
  for (npy_intp i = 0; i < dims[0]; i++, out += steps[1]) *(double*)out = VALUE;
}
static PyUFuncGenericFunction funcs[] = {loop};
static char tys[] = {NPY_DOUBLE, NPY_DOUBLE};
static PyObject* make(PyObject* s, PyObject* a) {
  return PyUFunc_FromFuncAndData(funcs, NULL, tys, 1, 1, 1, PyUFunc_None, "r7u", NULL, 0);
}
static PyMethodDef mm[] = {{"make", make, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7uf", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r7uf(void) {
  import_array(); import_umath();
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "u", make(NULL, NULL));
  return m;
}
"""


def build_a6(dest: Path, value: float) -> Path:
    import numpy as np

    return cc(
        dest, A6_SOURCE.replace("VALUE", repr(float(value))), "r7uf" + EXT, ["-I", np.get_include()]
    )


def run_node(paths: list[Path], modname: str, clsname: str, store: Path, pre: str = "") -> str:
    return H6.run_node(paths, modname, clsname, store, pre)


def node_module(d: Path, name: str, tid: str, imports: str, expr: str, body: str = "") -> None:
    H6.node_module(d, name, tid, imports, expr, body)


# --- A3b: a Python-style class made by ``type()`` inside an extension (Cython's shape) ----
#: ``r7cls.K``: ``type("K", (object,), {"__module__": "r7cls", "get": staticmethod(<C get>)})``.
#: Its own namespace holds only the interpreter's ``__dict__``/``__weakref__`` getsets; its
#: behaviour (``get``) lies in this binary, as a Cython-compiled Python class's methods do.
A3B_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* get(PyObject* s, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef gd = {"get", get, METH_NOARGS, NULL};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7cls", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r7cls(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyObject* fn = PyCFunction_NewEx(&gd, NULL, NULL);
  PyObject* sm = PyStaticMethod_New(fn);
  PyObject* d = Py_BuildValue("{s:s,s:O}", "__module__", "r7cls", "get", sm);
  PyObject* k = PyObject_CallFunction((PyObject*)&PyType_Type, "s(O)O", "K",
                                      (PyObject*)&PyBaseObject_Type, d);
  if (!k) return NULL;
  PyModule_AddObject(m, "K", k);
  return m;
}
"""


def build_a3b(dest: Path, value: float) -> Path:
    return cc(dest, A3B_SOURCE.replace("VALUE", repr(float(value))), "r7cls" + EXT)
