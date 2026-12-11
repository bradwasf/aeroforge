"""TEST-ONLY helpers for the round-9 re-check suite (``verify_model_r9_keys.py``).

Each ``build_*`` compiles a tiny project extension whose behaviour returns ``value`` (or
reads project Python code/data), writing the binary to a temporary file and renaming it into
place (a new inode, as compilers do; :func:`_verify_model_r7_helpers.cc`).
"""

from __future__ import annotations

from pathlib import Path

import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H7

EXT = H6.EXT
cc = H7.cc


def _v(src: str, value: float) -> str:
    return src.replace("VALUE", repr(float(value)))


# --- A3: a data global imported from a project Python module ----------------------------
#: ``r9data``: does ``from r9consts import GAIN`` at initialisation (as Cython does for that
#: line in a ``.pyx``); ``f()`` returns the module global ``GAIN``, looked up at call time.
DATA_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* self, PyObject* a) { return PyObject_GetAttrString(self, "GAIN"); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r9data", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r9data(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* c = PyImport_ImportModule("r9consts");
  if (!m || !c) return NULL;
  PyObject* g = PyObject_GetAttrString(c, "GAIN");
  if (!g) return NULL;
  PyModule_AddObject(m, "GAIN", g);
  return m;
}
"""


def build_data(dest: Path) -> Path:
    return cc(dest, DATA_SOURCE, "r9data" + EXT)


def write_consts(dest: Path, value: float) -> None:
    (dest / "r9consts.py").write_text(f"GAIN = {float(value)!r}\n")


# --- A4: compiled code of one project extension calling another's through a capsule ------
#: ``r9capb``: exports ``r9capb._C_API``, a capsule holding a pointer to ``double val(void)``
#: (returns ``value``), as Cython does for ``cdef`` functions another module ``cimport``s.
CAPB_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static double val(void) { return VALUE; }
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r9capb", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r9capb(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "_C_API", PyCapsule_New((void*)val, "r9capb._C_API", NULL));
  return m;
}
"""

#: ``r9capa``: imports the capsule at initialisation (the module ``r9capb`` is not kept in its
#: namespace, as with Cython's ``cimport``); ``f()`` calls the function pointer.
CAPA_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
typedef double (*valf)(void);
static valf p = NULL;
static PyObject* f(PyObject* s, PyObject* a) { return PyFloat_FromDouble(p()); }
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r9capa", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r9capa(void) {
  p = (valf)PyCapsule_Import("r9capb._C_API", 0);
  if (!p) return NULL;
  return PyModule_Create(&md);
}
"""


def build_capb(dest: Path, value: float) -> Path:
    return cc(dest, _v(CAPB_SOURCE, value), "r9capb" + EXT)


def build_capa(dest: Path) -> Path:
    return cc(dest, CAPA_SOURCE, "r9capa" + EXT)


# --- A1(m), A5: an extension holding a project *module* and calling into it --------------
#: ``r9cm``: ``import r9lazy`` at initialisation, kept as the module global ``M``; ``f()``
#: returns ``M.h()`` (attribute looked up at call time, so a module ``__getattr__`` applies).
CM_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* f(PyObject* self, PyObject* a) {
  PyObject* m = PyObject_GetAttrString(self, "M");
  if (!m) return NULL;
  PyObject* r = PyObject_CallMethod(m, "h", NULL);
  Py_DECREF(m);
  return r;
}
static PyMethodDef mm[] = {{"f", f, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r9cm", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r9cm(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* l = PyImport_ImportModule("r9lazy");
  if (!m || !l) return NULL;
  PyModule_AddObject(m, "M", l);
  return m;
}
"""


def build_cm(dest: Path) -> Path:
    return cc(dest, CM_SOURCE, "r9cm" + EXT)


# --- A1: contents of ``r8helper.py`` (the module ``r8cb`` takes ``h`` from) ---------------
#: ``{v}`` is the value; each defines ``h`` so that ``h()`` returns it.
HELPERS: dict[str, str] = {
    "plain": "def h():\n    return {v}\n",
    "transitive_global": "def g():\n    return {v}\n\ndef h():\n    return g()\n",
    "partial": "import functools\n\ndef g(x):\n    return {v}\n\nh = functools.partial(g, 0)\n",
    "partial_of_bound_method": (
        "import functools\n\nclass S:\n    def run(self):\n        return {v}\n\n"
        "h = functools.partial(S().run)\n"
    ),
    "partial_of_class": (
        "import functools\n\nclass C(float):\n    def __new__(cls):\n"
        "        return float.__new__(cls, {v})\n\nh = functools.partial(C)\n"
    ),
    "lru_cache": "import functools\n\n@functools.lru_cache\ndef h():\n    return {v}\n",
    "wraps_decorator": (
        "import functools\n\ndef deco(fn):\n    @functools.wraps(fn)\n"
        "    def w(*a):\n        return fn(*a)\n    return w\n\n@deco\ndef h():\n    return {v}\n"
    ),
    "factory_closure": (
        "def g():\n    return {v}\n\ndef make(fn):\n    def inner():\n        return fn()\n"
        "    return inner\n\nh = make(g)\n"
    ),
    "default_argument_class": (
        "class C:\n    @staticmethod\n    def val():\n        return {v}\n\n"
        "def h(c=C):\n    return c.val()\n"
    ),
    "callable_instance": (
        "class Helper:\n    def __call__(self):\n        return {v}\n\nh = Helper()\n"
    ),
    "runtime_class_attribute": (
        "def _impl():\n    return {v}\n\nclass P:\n    pass\n\nP.run = staticmethod(_impl)\n\n"
        "def h():\n    return P.run()\n"
    ),
}
