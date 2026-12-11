"""TEST-ONLY helpers for ``verify_model_r5_keys.py`` (round-5 re-check of key schema ``/5``).

``run_in_process`` runs one node class in a fresh interpreter against a persistent
``ResultStore`` (a project's ``results/``) and returns ``"<outcome> <value>"``; two calls with
an edit in between model "edit, restart, run again". ``build_extension`` compiles a tiny C
extension module (a static type, a heap type made by ``PyType_FromSpec`` like PyO3 /
nanobind / pybind11 classes, and a module-level C function) whose results are ``value``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import sysconfig
from pathlib import Path

HERE = Path(__file__).parent

PROC = r"""
import importlib, os, sys
from pathlib import Path
paths, modname, clsname, store = sys.argv[1:5]
for p in reversed(paths.split(os.pathsep)):
    sys.path.insert(0, p)
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
cls = getattr(importlib.import_module(modname), clsname)
r = Engine(AnalysisGraph([NodeSpec("n", cls)]), ResultStore(Path(store)), model_loader=None).run({})
rec = r.records.get("n")
print(r.outcomes["n"], rec.outputs["value"] if rec is not None and rec.outputs else rec)
"""


def run_in_process(paths: list[Path], modname: str, clsname: str, store: Path) -> str:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join([str(HERE), env.get("PYTHONPATH", "")])
    r = subprocess.run(
        [
            sys.executable,
            "-c",
            PROC,
            os.pathsep.join(str(p) for p in paths),
            modname,
            clsname,
            str(store),
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-2000:])
    return r.stdout.strip().splitlines()[-1]


C_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* factor(PyObject* self, PyObject* args) { return PyFloat_FromDouble(VALUE); }
static PyObject* get(PyObject* self, PyObject* args) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef type_methods[] = {{"get", get, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static PyTypeObject SGainType = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "MODNAME.SGain",
    .tp_basicsize = sizeof(PyObject),
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_new = PyType_GenericNew,
    .tp_methods = type_methods,
};
static PyType_Slot heap_slots[] = {
    {Py_tp_methods, type_methods}, {Py_tp_new, PyType_GenericNew}, {0, NULL}};
static PyType_Spec heap_spec = {"MODNAME.HGain", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT,
                                heap_slots};
static PyMethodDef mod_methods[] = {{"factor", factor, METH_NOARGS, NULL},
                                    {NULL, NULL, 0, NULL}};
static struct PyModuleDef moddef = {PyModuleDef_HEAD_INIT, "MODNAME", NULL, -1, mod_methods};
PyMODINIT_FUNC PyInit_MODNAME(void) {
    PyObject* m = PyModule_Create(&moddef);
    if (m == NULL || PyType_Ready(&SGainType) < 0) return NULL;
    Py_INCREF(&SGainType);
    PyModule_AddObject(m, "SGain", (PyObject*)&SGainType);
    PyObject* h = PyType_FromSpec(&heap_spec);
    if (h == NULL) return NULL;
    PyModule_AddObject(m, "HGain", h);
    return m;
}
"""


def ext_filename(modname: str) -> str:
    return modname + sysconfig.get_config_var("EXT_SUFFIX")


def build_extension(dest: Path, modname: str, value: float) -> Path:
    """Compile ``modname`` into ``dest``; ``factor()``, ``SGain().get()`` and
    ``HGain().get()`` return ``value``."""
    src = dest / f"{modname}.c"
    src.write_text(C_SOURCE.replace("MODNAME", modname).replace("VALUE", repr(float(value))))
    out = dest / ext_filename(modname)
    flags = ["-shared", "-fPIC"]
    if sys.platform == "darwin":
        flags += ["-undefined", "dynamic_lookup"]
    subprocess.run(
        ["cc", *flags, "-I", sysconfig.get_paths()["include"], "-o", str(out), str(src)],
        check=True,
        capture_output=True,
    )
    src.unlink()
    return out


def have_cc() -> bool:
    try:
        subprocess.run(["cc", "--version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True
