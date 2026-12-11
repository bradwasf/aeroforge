"""TEST-ONLY helpers for the round-10 re-check suite (``verify_model_r10_keys.py``).

* ``r10x``: a project C extension that, at initialisation, takes the single global ``X`` from
  the project module ``r10helper`` into its own namespace (as Cython does for ``from
  r10helper import X``). ``f()`` (C) reads ``X`` at call time: a dict -> ``X["a"]``, a tuple ->
  ``X[0]``; the result is called if callable, else returned.
* ``r10u``: an *unrelated* project C extension that copies every non-dunder global of
  ``r10uhelper`` into its namespace (``from r10uhelper import *`` including private names);
  no node references it.
* ``r10box``: a C type ``Box(v)`` whose value lives in a C field (no ``__dict__``); ``get()``
  returns it.
* ``r10ca``/``r10cb``/``r10cc``: three small project extensions for import-order checks;
  ``r10ca.f()`` returns ``VALUE`` of ``r10ca``.

Binaries are written to a temporary file and renamed into place (a new inode, as compilers
do; :func:`_verify_model_r7_helpers.cc`).
"""

from __future__ import annotations

from pathlib import Path

import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H7

EXT = H6.EXT
cc = H7.cc


def _v(src: str, value: float) -> str:
    return src.replace("VALUE", repr(float(value)))


X_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* self, PyObject* a) {
  PyObject* x = PyObject_GetAttrString(self, "X");
  if (!x) return NULL;
  PyObject* fn = x;
  if (PyDict_Check(x)) fn = PyDict_GetItemString(x, "a");
  else if (PyTuple_Check(x)) fn = PyTuple_GetItem(x, 0);
  if (!fn) { Py_DECREF(x); return NULL; }
  PyObject* r;
  if (PyCallable_Check(fn)) r = PyObject_CallNoArgs(fn);
  else { Py_INCREF(fn); r = fn; }
  Py_DECREF(x);
  return r;
}
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r10x", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r10x(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* hm = PyImport_ImportModule("r10helper");
  if (!m || !hm) return NULL;
  PyObject* x = PyObject_GetAttrString(hm, "X");
  if (!x) return NULL;
  PyModule_AddObject(m, "X", x);
  return m;
}
"""


def build_x(dest: Path) -> Path:
    return cc(dest, X_SOURCE, "r10x" + EXT)


U_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* g(PyObject* self, PyObject* a) { return PyFloat_FromDouble(0.0); }
static PyMethodDef mm[] = {{"g", g, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r10u", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r10u(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* hm = PyImport_ImportModule("r10uhelper");
  if (!m || !hm) return NULL;
  PyObject* d = PyModule_GetDict(hm);
  PyObject *k, *v;
  Py_ssize_t pos = 0;
  while (PyDict_Next(d, &pos, &k, &v)) {
    const char* s = PyUnicode_AsUTF8(k);
    size_t n = strlen(s);
    if (n > 4 && s[0] == '_' && s[1] == '_' && s[n-1] == '_' && s[n-2] == '_') continue;
    Py_INCREF(v);
    PyModule_AddObject(m, s, v);
  }
  return m;
}
"""


def build_u(dest: Path) -> Path:
    return cc(dest, U_SOURCE, "r10u" + EXT)


BOX_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
typedef struct { PyObject_HEAD double v; } Box;
static int Box_init(Box* s, PyObject* a, PyObject* k) {
  return PyArg_ParseTuple(a, "d", &s->v) ? 0 : -1;
}
static PyObject* Box_get(Box* s, PyObject* a) { return PyFloat_FromDouble(s->v); }
static PyMethodDef Box_m[] = {{"get", (PyCFunction)Box_get, METH_NOARGS, NULL}, {NULL}};
static PyTypeObject BoxT = {
  PyVarObject_HEAD_INIT(NULL, 0)
  .tp_name = "r10box.Box", .tp_basicsize = sizeof(Box), .tp_flags = Py_TPFLAGS_DEFAULT,
  .tp_new = PyType_GenericNew, .tp_init = (initproc)Box_init, .tp_methods = Box_m,
};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r10box", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r10box(void) {
  if (PyType_Ready(&BoxT) < 0) return NULL;
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  Py_INCREF(&BoxT);
  PyModule_AddObject(m, "Box", (PyObject*)&BoxT);
  return m;
}
"""


def build_box(dest: Path) -> Path:
    return cc(dest, BOX_SOURCE, "r10box" + EXT)


SMALL_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* self, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "NAME", NULL, -1, mm};
PyMODINIT_FUNC PyInit_NAME(void) { return PyModule_Create(&md); }
"""


def build_small(dest: Path, name: str, value: float) -> Path:
    return cc(dest, _v(SMALL_SOURCE, value).replace("NAME", name), name + EXT)


#: ``r10mcap``: a capsule exporter (as ``r9capb``) that, after creating its module, changes
#: the module object's class to a ``ModuleType`` subclass made at run time.
MCAP_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static double val(void) { return VALUE; }
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r10mcap", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r10mcap(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "_C_API", PyCapsule_New((void*)val, "r10mcap._C_API", NULL));
  PyObject* d = Py_BuildValue("{s:s}", "__module__", "r10mcap");
  PyObject* sub = PyObject_CallFunction((PyObject*)&PyType_Type, "s(O)O", "Mod",
                                        (PyObject*)&PyModule_Type, d);
  if (!sub || PyObject_SetAttrString(m, "__class__", sub) < 0) return NULL;
  return m;
}
"""

#: ``r10mcall``: imports the capsule of ``MODNAME`` at initialisation and calls it from ``f()``.
MCALL_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
typedef double (*valf)(void);
static valf p = NULL;
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(p()); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "CALLER", NULL, -1, mm};
PyMODINIT_FUNC PyInit_CALLER(void) {
  p = (valf)PyCapsule_Import("MODNAME._C_API", 0);
  if (!p) return NULL;
  return PyModule_Create(&md);
}
"""


def build_mcap(dest: Path, value: float) -> Path:
    return cc(dest, _v(MCAP_SOURCE, value), "r10mcap" + EXT)


def build_caller(dest: Path, caller: str, callee: str) -> Path:
    src = MCALL_SOURCE.replace("CALLER", caller).replace("MODNAME", callee)
    return cc(dest, src, caller + EXT)
