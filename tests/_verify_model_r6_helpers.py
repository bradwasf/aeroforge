"""TEST-ONLY helpers for the round-6 re-check suites (``verify_model_r6_*.py``).

* ``run_node`` runs one node class in a fresh interpreter against a persistent
  ``ResultStore`` and returns ``"<outcome> <value>"``. Two calls with an edit in between
  model "edit, restart, run again".
* ``build_c`` compiles a tiny C extension module ``amod`` whose types and functions return
  ``value``. ``build_reexporter`` compiles ``bmod``, which re-exports ``amod``'s objects.
  ``build_plain_lib`` compiles a plain shared library (for ctypes and cffi).
* ``make_dist`` writes a package and a ``*.dist-info`` whose ``RECORD`` lists its files with
  their real hashes (as pip and uv write them), into a ``--target``-style directory.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

HERE = Path(__file__).parent

PROC = r"""
import importlib, os, sys, warnings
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
    cls = getattr(importlib.import_module(modname), clsname)  # class creation keys it
    r = Engine(AnalysisGraph([NodeSpec("n", cls)]), ResultStore(Path(store)), model_loader=None).run({})
rec = r.records.get("n")
n_cw = sum(1 for w in caught if w.category.__name__ == "CacheWarning")
print(r.outcomes["n"], rec.outputs["value"] if rec is not None and rec.outputs else rec,
      f"cw={n_cw}" if n_cw else "")
"""


def run_node(paths: list[Path], modname: str, clsname: str, store: Path, pre: str = "") -> str:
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
            pre,
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return r.stdout.strip().splitlines()[-1].strip()


NODE = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
{imports}

class N(AnalysisNode):
    type_id, version, produces = "r6.{tid}", "1", V.Val
{body}
    def run(self, ctx):
        return V.Val(value={expr})
"""


def node_module(d: Path, name: str, tid: str, imports: str, expr: str, body: str = "") -> None:
    (d / f"{name}.py").write_text(NODE.format(imports=imports, tid=tid, expr=expr, body=body))


def have_cc() -> bool:
    try:
        subprocess.run(["cc", "--version"], capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def _cc(dest: Path, src: str, out: str) -> Path:
    c = dest / f"_{out}.c"
    c.write_text(src)
    tmp = dest / f"_{out}.tmp"
    flags = ["-shared", "-fPIC"]
    if sys.platform == "darwin":
        flags += ["-undefined", "dynamic_lookup"]
    subprocess.run(
        ["cc", *flags, "-I", sysconfig.get_paths()["include"], "-o", str(tmp), str(c)],
        check=True,
        capture_output=True,
    )
    c.unlink()
    target = dest / out
    os.replace(tmp, target)  # a new inode, as compilers and installers write binaries
    return target


EXT = sysconfig.get_config_var("EXT_SUFFIX")

#: ``amod``: types whose ``__module__`` is honest or not, and module-level C functions.
#: * ``S``: static type ``amod.S``; ``SB``: static type named ``SB`` (``__module__`` reads
#:   ``builtins``, as for any static type whose ``tp_name`` has no dot);
#: * ``U``: heap type ``amod.U``; ``HB``: heap type ``builtins.HB`` (PyO3 0.30's default
#:   ``tp_name`` when ``#[pyclass(module = ...)]`` is omitted); ``T``: heap type named
#:   ``bmod.T`` (it claims the module that re-exports it); ``HN``: heap type named ``HN``
#:   (no dot: it has no ``__module__`` at all); ``R``: heap type ``amod.R`` (tests reassign
#:   its ``__module__``);
#: * ``f()`` (no argument) and ``g(x)`` (one argument) return ``value``.
A_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* get(PyObject* s, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyObject* g(PyObject* s, PyObject* o) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef tm[] = {{"get", get, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static PyTypeObject SType = {PyVarObject_HEAD_INIT(NULL, 0) .tp_name = "amod.S",
  .tp_basicsize = sizeof(PyObject), .tp_flags = Py_TPFLAGS_DEFAULT, .tp_new = PyType_GenericNew,
  .tp_methods = tm};
static PyTypeObject SBType = {PyVarObject_HEAD_INIT(NULL, 0) .tp_name = "SB",
  .tp_basicsize = sizeof(PyObject), .tp_flags = Py_TPFLAGS_DEFAULT, .tp_new = PyType_GenericNew,
  .tp_methods = tm};
static PyType_Slot hs[] = {{Py_tp_methods, tm}, {Py_tp_new, PyType_GenericNew}, {0, NULL}};
static PyType_Spec sU = {"amod.U", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hs};
static PyType_Spec sHB = {"builtins.HB", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hs};
static PyType_Spec sT = {"bmod.T", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hs};
static PyType_Spec sHN = {"HN", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hs};
static PyType_Spec sR = {"amod.R", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, hs};
static PyMethodDef mm[] = {{"f", get, METH_NOARGS, NULL}, {"g", g, METH_O, NULL},
                           {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "amod", NULL, -1, mm};
PyMODINIT_FUNC PyInit_amod(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m || PyType_Ready(&SType) < 0 || PyType_Ready(&SBType) < 0) return NULL;
  Py_INCREF(&SType); PyModule_AddObject(m, "S", (PyObject*)&SType);
  Py_INCREF(&SBType); PyModule_AddObject(m, "SB", (PyObject*)&SBType);
  PyModule_AddObject(m, "U", PyType_FromSpec(&sU));
  PyModule_AddObject(m, "HB", PyType_FromSpec(&sHB));
  PyModule_AddObject(m, "T", PyType_FromSpec(&sT));
  PyModule_AddObject(m, "HN", PyType_FromSpec(&sHN));
  PyModule_AddObject(m, "R", PyType_FromSpec(&sR));
  return m;
}
"""

B_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "bmod", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_bmod(void) {
  PyObject* m = PyModule_Create(&md);
  PyObject* a = PyImport_ImportModule("amod");
  if (!m || !a) return NULL;
  const char* names[] = {"S", "U", "T", NULL};
  for (int i = 0; names[i]; i++) PyModule_AddObject(m, names[i], PyObject_GetAttrString(a, names[i]));
  return m;
}
"""


def build_c(dest: Path, value: float) -> Path:
    return _cc(dest, A_SOURCE.replace("VALUE", repr(float(value))), "amod" + EXT)


def build_reexporter(dest: Path) -> Path:
    return _cc(dest, B_SOURCE, "bmod" + EXT)


def plain_lib_name() -> str:
    return "libr6plain" + (".dylib" if sys.platform == "darwin" else ".so")


def build_plain_lib(dest: Path, value: float) -> Path:
    return _cc(dest, f"double get(void) {{ return {float(value)!r}; }}\n", plain_lib_name())


# --- fake installed distributions -------------------------------------------------------
def record_hash(path: Path) -> str:
    d = hashlib.sha256(path.read_bytes()).digest()
    return "sha256=" + base64.urlsafe_b64encode(d).rstrip(b"=").decode()


def make_dist(
    target: Path,
    name: str,
    version: str,
    files: dict[str, str | bytes],
    *,
    record_names: dict[str, str] | None = None,
    listed: list[str] | None = None,
) -> Path:
    """Write ``files`` (relative paths) under ``target`` and ``<name>-<version>.dist-info``
    with a ``RECORD`` listing each file with its current hash. ``record_names`` maps a real
    relative path to the text written in ``RECORD`` instead (path tricks). ``listed``
    restricts the ``RECORD`` to those files. Returns the dist-info directory."""
    for rel, content in files.items():
        p = target / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)
    for old in target.glob(f"{name}-*.dist-info"):
        shutil.rmtree(old)
    di = target / f"{name}-{version}.dist-info"
    di.mkdir()
    (di / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    lines = []
    for rel in listed if listed is not None else list(files):
        shown = (record_names or {}).get(rel, rel)
        lines.append(f"{shown},{record_hash(target / rel)},{(target / rel).stat().st_size}")
    lines += [f"{di.name}/METADATA,,", f"{di.name}/RECORD,,"]
    (di / "RECORD").write_text("\n".join(lines) + "\n")
    return di
