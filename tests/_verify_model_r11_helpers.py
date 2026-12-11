"""TEST-ONLY helpers for the round-11 re-check suite (``verify_model_r11_keys.py``).

* ``r11reg``: a project C extension, the one a node *reaches*. It keeps a callback in a C
  static (``register(f)``, as Cython's ``cdef object _cb``) and a gain in a C double
  (``set_gain(x)``). ``f()`` calls the callback if one is registered, else returns the gain.
  ``k()`` returns its module attribute ``K``, and ``fn_call()`` calls its module attribute
  ``fn``. It exports no capsule.
* ``build_plugin(name, helper, register)``: a project C extension that, at initialisation,
  takes the global ``X`` of the project module ``helper`` into its own namespace (as Cython's
  ``from helper import X``), defines ``cb()`` (C), which reads ``X`` from its own namespace
  (calls it if callable, else returns it), and then runs one registration snippet:
  ``callback`` (``r11reg.register(cb)``), ``startup_copy`` (``r11reg.set_gain(X)``),
  ``patch_attr`` (``r11reg.K = X``), ``patch_fn`` (``r11reg.fn = cb``) or ``py_registry``
  (``r11registry.HANDLERS.append(cb)``). No node references the plugin.
* ``r11ocb``/``r11oca``: a capsule exporter whose capsule function reads ``X`` (taken from
  ``r11ohelper`` at initialisation) from its own namespace, and a caller that imports the
  capsule at initialisation (Cython ``cimport`` shape), as ``r9capb``/``r9capa``.
* ``run(...)``: one node in a fresh interpreter against a persistent ``ResultStore``;
  returns a dict with outcome, value, the ``CacheWarning`` count, the uncacheable reason and
  the error message.

Binaries are written to a temporary file and renamed into place (a new inode).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H7

EXT = H6.EXT
cc = H7.cc

REG_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* cbv = NULL;
static double gain = 1.0;
static PyObject* reg(PyObject* s, PyObject* o) {
  Py_XDECREF(cbv); Py_INCREF(o); cbv = o; Py_RETURN_NONE;
}
static PyObject* set_gain(PyObject* s, PyObject* o) {
  gain = PyFloat_AsDouble(o);
  if (PyErr_Occurred()) return NULL;
  Py_RETURN_NONE;
}
static PyObject* f(PyObject* s, PyObject* a) {
  if (cbv) return PyObject_CallNoArgs(cbv);
  return PyFloat_FromDouble(gain);
}
static PyObject* k(PyObject* s, PyObject* a) { return PyObject_GetAttrString(s, "K"); }
static PyObject* fn_call(PyObject* s, PyObject* a) {
  PyObject* fn = PyObject_GetAttrString(s, "fn");
  if (!fn) return NULL;
  PyObject* r = PyObject_CallNoArgs(fn);
  Py_DECREF(fn);
  return r;
}
static PyMethodDef mm[] = {
  {"register", reg, METH_O, NULL}, {"set_gain", set_gain, METH_O, NULL},
  {"f", f, METH_NOARGS, NULL}, {"k", k, METH_NOARGS, NULL},
  {"fn_call", fn_call, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r11reg", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r11reg(void) { return PyModule_Create(&md); }
"""


def build_reg(dest: Path) -> Path:
    return cc(dest, REG_SOURCE, "r11reg" + EXT)


PLUGIN_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* cb(PyObject* self, PyObject* a) {
  PyObject* x = PyObject_GetAttrString(self, "X");
  if (!x) return NULL;
  if (PyCallable_Check(x)) { PyObject* r = PyObject_CallNoArgs(x); Py_DECREF(x); return r; }
  return x;
}
static PyMethodDef mm[] = {{"cb", cb, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "NAME", NULL, -1, mm};
PyMODINIT_FUNC PyInit_NAME(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* hm = PyImport_ImportModule("HELPER");
  if (!m || !hm) return NULL;
  PyObject* x = PyObject_GetAttrString(hm, "X");
  if (!x) return NULL;
  PyModule_AddObject(m, "X", x);
  PyObject* cbf = PyObject_GetAttrString(m, "cb");
  if (!cbf) return NULL;
  REGISTER
  return m;
}
"""

_R = 'PyObject* r = PyImport_ImportModule("r11reg"); if (!r) return NULL;\n'
REGISTER = {
    "callback": _R + 'if (!PyObject_CallMethod(r, "register", "O", cbf)) return NULL;',
    "startup_copy": _R + 'if (!PyObject_CallMethod(r, "set_gain", "O", x)) return NULL;',
    "patch_attr": _R + 'if (PyObject_SetAttrString(r, "K", x) < 0) return NULL;',
    "patch_fn": _R + 'if (PyObject_SetAttrString(r, "fn", cbf) < 0) return NULL;',
    "py_registry": 'PyObject* rm = PyImport_ImportModule("r11registry"); if (!rm) return NULL;\n'
    'PyObject* l = PyObject_GetAttrString(rm, "HANDLERS"); if (!l) return NULL;\n'
    "if (PyList_Append(l, cbf) < 0) return NULL;",
}


def build_plugin(dest: Path, name: str, helper: str, register: str) -> Path:
    src = PLUGIN_SOURCE.replace("NAME", name).replace("HELPER", helper)
    return cc(dest, src.replace("REGISTER", REGISTER[register]), name + EXT)


#: ``r11ocb``: a capsule exporter. ``val()`` (the capsule's function) reads ``X`` from the
#: module namespace it keeps a reference to, as Cython code reads a module global.
OCB_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* mod = NULL;
static double val(void) {
  PyObject* x = PyObject_GetAttrString(mod, "X");
  if (!x) return -1.0;
  PyObject* r = PyCallable_Check(x) ? PyObject_CallNoArgs(x) : (Py_INCREF(x), x);
  Py_DECREF(x);
  if (!r) return -1.0;
  double d = PyFloat_AsDouble(r);
  Py_DECREF(r);
  return d;
}
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r11ocb", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r11ocb(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* hm = PyImport_ImportModule("r11ohelper");
  if (!m || !hm) return NULL;
  PyObject* x = PyObject_GetAttrString(hm, "X");
  if (!x) return NULL;
  PyModule_AddObject(m, "X", x);
  PyModule_AddObject(m, "_C_API", PyCapsule_New((void*)val, "r11ocb._C_API", NULL));
  Py_INCREF(m);
  mod = m;
  return m;
}
"""

OCA_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
typedef double (*valf)(void);
static valf p = NULL;
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(p()); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r11oca", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r11oca(void) {
  p = (valf)PyCapsule_Import("r11ocb._C_API", 0);
  if (!p) return NULL;
  return PyModule_Create(&md);
}
"""


def build_ocb(dest: Path, extra: list[str] | None = None) -> Path:
    return cc(dest, OCB_SOURCE, "r11ocb" + EXT, extra)


def build_oca(dest: Path) -> Path:
    return cc(dest, OCA_SOURCE, "r11oca" + EXT)


SMALL_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* self, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "NAME", NULL, -1, mm};
PyMODINIT_FUNC PyInit_NAME(void) { return PyModule_Create(&md); }
"""


def build_small(dest: Path, name: str, value: float) -> Path:
    src = SMALL_SOURCE.replace("VALUE", repr(float(value))).replace("NAME", name)
    return cc(dest, src, name + EXT)


PROC = r"""
import importlib, json, os, sys, warnings
from pathlib import Path
paths, modname, clsname, store, pre = sys.argv[1:6]
for p in reversed([p for p in paths.split(os.pathsep) if p]):
    sys.path.insert(0, p)
if pre:
    exec(pre)
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    cls = getattr(importlib.import_module(modname), clsname)
    r = Engine(AnalysisGraph([NodeSpec("n", cls)]), ResultStore(Path(store)),
               model_loader=None).run({})
rec = r.records.get("n")
print(json.dumps({
    "outcome": r.outcomes["n"],
    "value": rec.outputs["value"] if rec is not None and rec.outputs else None,
    "cw": sum(1 for w in caught if w.category.__name__ == "CacheWarning"),
    "uncacheable": rec.uncacheable if rec is not None else None,
    "error": rec.error.message if rec is not None and rec.error else None,
}))
"""


def run(paths: list[Path], modname: str, store: Path, pre: str = "", clsname: str = "N") -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join([str(H6.HERE), env.get("PYTHONPATH", "")])
    args = [os.pathsep.join(str(p) for p in paths), modname, clsname, str(store), pre]
    r = subprocess.run(
        [sys.executable, "-c", PROC, *args], capture_output=True, text=True, env=env, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def short(d: Any) -> str:
    """``"<outcome> <value>"`` plus `` cw=N`` / `` uncacheable`` markers."""
    s = f"{d['outcome']} {d['value']}"
    if d.get("uncacheable"):
        s += " uncacheable"
    return s
