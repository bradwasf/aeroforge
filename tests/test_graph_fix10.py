"""Fix round 10: regression tests for R10-1 to R10-4 (implementer's tests; the verifier's
reproducers are in ``verify_model_r10_keys.py``).

* R10-1: a spawned node process loads the project extensions the engine's process had
  loaded before it checks the identity; one it cannot load makes the node fail cleanly.
* R10-2: a path, a compiled pattern and a bare ``object()`` have canonical forms; a loaded
  project extension that the walk does not reach and that exports no capsule is keyed by
  its binary only (its namespace is not read); a capsule exporter is keyed in full.
* R10-3: below a project extension's namespace, a function held in a container is keyed with
  the globals it reads.
* R10-4: a project extension image whose module left ``sys.modules`` is keyed by its image id.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Any

import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H7
import _verify_model_r8_helpers as H8
import _verify_model_r9_helpers as H9
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


def _py(script: str, paths: list[Path]) -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(H6.HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def _canon(x: Any) -> Any:
    return node_mod._canon(x, (), node_mod._Walk(), None)


# =========================================================================================
# R10-2: value-like objects
# =========================================================================================
def test_r10_2_paths_patterns_and_sentinels_have_canonical_forms():
    assert _canon(Path("/tmp/a")) == _canon(Path("/tmp/a")) != _canon(Path("/tmp/b"))
    assert _canon(Path("/tmp/a")) != _canon(PurePosixPath("/tmp/a"))  # class is kept
    assert _canon(re.compile("a+")) == _canon(re.compile("a+"))
    assert _canon(re.compile("a+")) != _canon(re.compile("a+", re.I))
    assert _canon(re.compile("a+")) != _canon(re.compile(b"a+"))
    assert _canon(object()) == _canon(object()) == {"sentinel": "object"}


# =========================================================================================
# R10-2 / R10-4: what the key holds for loaded project extensions
# =========================================================================================
DOC = r"""
import json, sys
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
{pre}
from r8cb import f

class NF(AnalysisNode):
    type_id, version, produces = "r10.f", "1", V.Val
    def run(self, ctx):
        return V.Val(value=f())

impl = N.implementation_identity(NF).get("uncacheable")
doc = N._identity_doc(NF) if impl is None else {{"project_extensions": [{{}}]}}
print(json.dumps({{
    "impl": impl,
    "exts": [
        e.get("module") if "module" in e else "orphans"
        for e in doc["project_extensions"]
    ],
    "full": [e["module"] for e in doc["project_extensions"] if "globals" in e],
    "orphans": len(doc["project_extensions"][-1].get("orphan_images", [])),
}}))
"""


def _ext(tmp_path: Path) -> Path:
    H8.write_helper(tmp_path, 1.0)
    H8.build_cb(tmp_path)
    return tmp_path


@needs_cc
def test_r10_2_unreached_extension_is_keyed_by_binary_and_its_namespace_is_not_read(tmp_path):
    _ext(tmp_path)
    H6.build_c(tmp_path, 1.0)  # amod: loaded, not reached, no capsule
    # a logger in amod's namespace (no canonical form) must not matter: it is not read
    got = _py(DOC.format(pre="import amod, logging; amod.log = logging.getLogger('x')"), [tmp_path])
    assert got["impl"] is None
    assert got["exts"] == ["amod", "r8cb"]
    assert got["full"] == ["r8cb"]


@needs_cc
def test_r10_2_capsule_exporter_is_keyed_in_full_even_if_not_reached(tmp_path):
    _ext(tmp_path)
    H9.build_capb(tmp_path, 1.0)
    got = _py(DOC.format(pre="import r9capb"), [tmp_path])
    assert got["full"] == ["r8cb", "r9capb"]
    # and a value without a canonical form there makes the node uncacheable (conservative:
    # compiled code the node reaches may call into it through the capsule)
    got = _py(
        DOC.format(pre="import r9capb, logging; r9capb.log = logging.getLogger('x')"), [tmp_path]
    )
    assert "logging.Logger" in got["impl"] and "'r9capb'" in got["impl"]


@needs_cc
def test_r10_4_orphaned_project_extension_image_is_keyed_by_its_image_id(tmp_path):
    _ext(tmp_path)
    H6.build_c(tmp_path, 1.0)
    got = _py(DOC.format(pre="import amod; del sys.modules['amod']"), [tmp_path])
    assert got["impl"] is None
    assert got["exts"] == ["r8cb", "orphans"] and got["orphans"] == 1


# =========================================================================================
# R10-3: functions inside containers below a project extension's namespace
# =========================================================================================
def test_r10_3_function_in_a_container_is_keyed_with_its_globals_below_a_namespace():
    ns: dict[str, Any] = {}
    exec("def g():\n    return 1.0\n\ndef h():\n    return g()\n", ns)
    w = node_mod._Walk()
    flat = node_mod._canon((ns["h"],), (), w, None)
    assert "globals" not in flat["tuple"][0]
    w.deep[0] += 1
    deep = node_mod._canon((ns["h"],), (), w, None)
    assert [k for k, _ in deep["tuple"][0]["globals"]] == ["g"]


# =========================================================================================
# R10-1: spawned node processes
# =========================================================================================
#: ``r10gate``: a project extension whose initialisation fails once the file ``MARKER``
#: exists, so a spawned node process cannot load it after the parent did.
GATE_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <unistd.h>
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r10gate", NULL, -1, NULL};
PyMODINIT_FUNC PyInit_r10gate(void) {
  if (access("MARKER", F_OK) == 0) {
    PyErr_SetString(PyExc_ImportError, "r10gate: blocked in this process");
    return NULL;
  }
  return PyModule_Create(&md);
}
"""

PROC = r"""
import json, pathlib, sys
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.graph.store import MemoryStore
import r10gate
pathlib.Path(sys.argv[1]).write_text("")  # from now on r10gate cannot be loaded
import r10p
r = Engine(AnalysisGraph([NodeSpec("n", r10p.N)]), MemoryStore(), model_loader=None).run({})
rec = r.records.get("n")
print(json.dumps({
    "key": r10p.N._impl.get("code") is not None,
    "outcome": r.outcomes["n"],
    "error": str(getattr(rec, "error", None)),
}))
"""


@needs_cc
def test_r10_1_child_that_cannot_load_a_parent_extension_fails_cleanly(tmp_path):
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    _ext(ext)
    marker = tmp_path / "blocked"
    H7.cc(ext, GATE_SOURCE.replace("MARKER", str(marker)), "r10gate" + H6.EXT)
    H6.node_module(nodes, "r10p", "r10.p", "from r8cb import f", "f()", '    executor = "process"')
    env_script = PROC.replace("sys.argv[1]", repr(str(marker)))
    got = _py(env_script, [nodes, ext])
    assert got["key"] is True, got  # cacheable in the parent: the child checks the identity
    assert got["outcome"] == "failed", got
    assert "could not load the project extension module 'r10gate'" in got["error"], got
