"""TEST-ONLY helpers for the round-8 re-check suites (``verify_model_r8_*.py``).

Each ``build_*`` compiles a tiny project extension (or shared library) whose behaviour
returns ``value``, writing the binary to a temporary file and renaming it into place (a new
inode, as compilers do; :func:`_verify_model_r7_helpers.cc`).
"""

from __future__ import annotations

import sys
from pathlib import Path

import _native_build as native
import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H7

EXT = H6.EXT
DARWIN = sys.platform == "darwin"
SO = native.SHLIB
cc = H7.cc


def _v(src: str, value: float) -> str:
    return src.replace("VALUE", repr(float(value)))


# --- A6: compiled code that calls project Python code ------------------------------------
#: ``r8cb``: imports the project module ``r8helper`` at module initialisation and keeps its
#: function ``h`` in its own namespace, as Cython does for ``from r8helper import h`` in a
#: ``.pyx``. ``f()`` (C) calls the module global ``h``; ``K`` is a ``type()``-made class
#: claiming ``r8cb`` (a Cython-compiled Python class) holding ``h`` as a ``staticmethod``.
CB_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* self, PyObject* a) {
  PyObject* h = PyObject_GetAttrString(self, "h");
  if (!h) return NULL;
  PyObject* r = PyObject_CallNoArgs(h);
  Py_DECREF(h);
  return r;
}
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r8cb", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r8cb(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* hm = PyImport_ImportModule("r8helper");
  if (!m || !hm) return NULL;
  PyObject* h = PyObject_GetAttrString(hm, "h");
  if (!h) return NULL;
  Py_INCREF(h);
  PyModule_AddObject(m, "h", h);
  PyObject* d = Py_BuildValue("{s:s,s:N}", "__module__", "r8cb", "h", PyStaticMethod_New(h));
  PyObject* k = PyObject_CallFunction((PyObject*)&PyType_Type, "s(O)O", "K",
                                      (PyObject*)&PyBaseObject_Type, d);
  if (!k) return NULL;
  PyModule_AddObject(m, "K", k);
  return m;
}
"""


def build_cb(dest: Path) -> Path:
    return cc(dest, CB_SOURCE, "r8cb" + EXT)


def write_helper(dest: Path, value: float) -> None:
    (dest / "r8helper.py").write_text(f"def h():\n    return {float(value)!r}\n")


# --- A2: overridden vs inherited slots across two extensions -----------------------------
#: ``r8sa.Base``: heap type whose ``tp_call`` returns ``value``.
SA_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* call(PyObject* s, PyObject* a, PyObject* k) { return PyFloat_FromDouble(VALUE); }
static PyType_Slot hs[] = {{Py_tp_call, call}, {Py_tp_new, PyType_GenericNew}, {0, NULL}};
static PyType_Spec sB = {"r8sa.Base", sizeof(PyObject), 0,
                         Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE, hs};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r8sa", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r8sa(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "Base", PyType_FromSpec(&sB));
  return m;
}
"""

#: ``r8sb.Over``: subclass of ``r8sa.Base`` overriding ``tp_call`` (returns ``value``);
#: ``r8sb.Inh``: subclass inheriting it.
SB_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* call(PyObject* s, PyObject* a, PyObject* k) { return PyFloat_FromDouble(VALUE); }
static PyType_Slot ho[] = {{Py_tp_call, call}, {0, NULL}};
static PyType_Slot hi[] = {{0, NULL}};
static PyType_Spec sO = {"r8sb.Over", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, ho};
static PyType_Spec sI = {"r8sb.Inh", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hi};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r8sb", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r8sb(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* a = PyImport_ImportModule("r8sa");
  if (!m || !a) return NULL;
  PyObject* base = PyObject_GetAttrString(a, "Base");
  PyModule_AddObject(m, "Over", PyType_FromSpecWithBases(&sO, base));
  PyModule_AddObject(m, "Inh", PyType_FromSpecWithBases(&sI, base));
  return m;
}
"""


def build_sa(dest: Path, value: float) -> Path:
    return cc(dest, _v(SA_SOURCE, value), "r8sa" + EXT)


def build_sb(dest: Path, value: float) -> Path:
    return cc(dest, _v(SB_SOURCE, value), "r8sb" + EXT)


# --- A3: a C metaclass ------------------------------------------------------------------
#: ``r8meta.M``: a heap metaclass (base ``type``) whose own ``tp_call`` returns ``value``
#: instead of an instance; ``r8meta.Y``: a class made with it inside the extension.
META_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* mcall(PyObject* c, PyObject* a, PyObject* k) { return PyFloat_FromDouble(VALUE); }
static PyType_Slot ms[] = {{Py_tp_call, mcall}, {0, NULL}};
static PyType_Spec sM = {"r8meta.M", 0, 0,
                         Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_TYPE_SUBCLASS, ms};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r8meta", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r8meta(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyObject* M = PyType_FromSpecWithBases(&sM, (PyObject*)&PyType_Type);
  if (!M) return NULL;
  Py_INCREF(M);
  PyModule_AddObject(m, "M", M);
  PyObject* d = Py_BuildValue("{s:s}", "__module__", "r8meta");
  PyObject* y = PyObject_CallFunction(M, "s()N", "Y", d);
  if (!y) return NULL;
  PyModule_AddObject(m, "Y", y);
  return m;
}
"""


def build_meta(dest: Path, value: float) -> Path:
    return cc(dest, _v(META_SOURCE, value), "r8meta" + EXT)


# --- A4: ``__slots__`` on a ``type()``-made class of an extension -------------------------
SLOTS_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* get(PyObject* s, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef gd = {"get", get, METH_NOARGS, NULL};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r8sl", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r8sl(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyObject* fn = PyCFunction_NewEx(&gd, NULL, NULL);
  PyObject* d = Py_BuildValue("{s:s,s:(ss),s:N}", "__module__", "r8sl", "__slots__", "a", "b",
                              "get", PyStaticMethod_New(fn));
  PyObject* k = PyObject_CallFunction((PyObject*)&PyType_Type, "s(O)O", "K",
                                      (PyObject*)&PyBaseObject_Type, d);
  if (!k) return NULL;
  PyModule_AddObject(m, "K", k);
  return m;
}
"""


def build_slots(dest: Path, value: float) -> Path:
    return cc(dest, _v(SLOTS_SOURCE, value), "r8sl" + EXT)


# --- C: linked libraries ------------------------------------------------------------------
def lib(name: str) -> str:
    return f"lib{name}{SO}"


def build_leaf(dest: Path, value: float, name: str = "r8leaf", extra: list[str] | None = None):
    """``lib<name>``: ``double r8leaf(void)`` returns ``value``."""
    flags = (["-install_name", f"@rpath/{lib(name)}"] if DARWIN else []) + (extra or [])
    return cc(dest, f"double r8leaf(void) {{ return {float(value)!r}; }}\n", lib(name), flags)


def build_mid(dest: Path, leafdir: Path, extra: list[str] | None = None) -> Path:
    """``libr8mid``: ``double r8mid(void)`` returns ``r8leaf()``; links ``libr8leaf`` through
    its own run path."""
    flags = ["-install_name", f"@rpath/{lib('r8mid')}"] if DARWIN else []
    flags += ["-L", str(leafdir), "-lr8leaf", f"-Wl,-rpath,{leafdir}"] + (extra or [])
    return cc(
        dest, "double r8leaf(void);\ndouble r8mid(void) { return r8leaf(); }\n", lib("r8mid"), flags
    )


WRAP_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
double XSYMX(void);
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(XSYMX()); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "XMODX", NULL, -1, mm};
PyMODINIT_FUNC PyInit_XMODX(void) { return PyModule_Create(&md); }
"""


def build_wrap(dest: Path, mod: str, sym: str, link: list[str]) -> Path:
    src = WRAP_SOURCE.replace("XSYMX", sym).replace("XMODX", mod)
    return cc(dest, src, mod + EXT, link)


WEAK_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
extern double r8leaf(void) __attribute__((weak_import));
static PyObject* f(PyObject* s, PyObject* a) {
  return PyFloat_FromDouble(r8leaf ? r8leaf() : VALUE);
}
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r8weak", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r8weak(void) { return PyModule_Create(&md); }
"""


def build_weak(dest: Path, value: float, leafdir: Path) -> Path:
    """``r8weak.f()``: ``r8leaf()`` if the weakly linked ``libr8leaf`` is loaded, else
    ``value`` (macOS ``-weak_library``)."""
    link = [f"-Wl,-weak_library,{leafdir / lib('r8leaf')}", f"-Wl,-rpath,{leafdir}"]
    return cc(dest, _v(WEAK_SOURCE, value), "r8weak" + EXT, link)


def run_node(paths: list[Path], modname: str, clsname: str, store: Path, pre: str = "") -> str:
    return H6.run_node(paths, modname, clsname, store, pre)


def node_module(d: Path, name: str, tid: str, imports: str, expr: str, body: str = "") -> None:
    H6.node_module(d, name, tid, imports, expr, body)
