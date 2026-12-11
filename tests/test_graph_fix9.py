"""Fix round 9: regression tests for R9-1 to R9-4 and O-R9-a (implementer's tests; the
verifier's reproducers are in ``verify_model_r9_keys.py``).

* R9-1, R9-2: a project extension's namespace and a project compiled class's namespace are
  keyed by value (helpers however wrapped, callable objects, imported data, other
  extensions' compiled code); only the extension's own compiled functions are left out.
* R9-3: a node reaching compiled code of a project extension is keyed by every loaded project
  extension (binary and namespace): Cython ``cimport`` calls through capsules.
* R9-4: the node class's own metaclass is keyed with its metaclass.
* O-R9-a: an object without a canonical form reached through a project extension makes the
  node uncacheable with a reason naming it and suggesting ``runtime_state``, and a one-time
  ``CacheWarning``.
"""

from __future__ import annotations

import functools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_model_r6_helpers as H6
import _verify_model_r8_helpers as H8
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _py(script: str, paths: list[Path]) -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(H6.HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-W", "always", "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


# =========================================================================================
# Real Cython (R9-1, R9-2, R9-3), through a throw-away uv overlay
# =========================================================================================
@needs_cc
@pytest.mark.skipif(shutil.which("uv") is None, reason="uv not on PATH")
def test_r9_real_cython_shapes_rerun(tmp_path):
    """The verifier's real-Cython script (``_verify_model_r9_cython.py``): an ``lru_cache``
    helper, an imported data global, a C static computed from a project module, and a
    ``cimport`` of another project module's ``cdef`` function rebuilt. Cython comes from an
    offline ``uv`` overlay of this interpreter (nothing is installed in the project venv);
    the nodes run in the project interpreter."""
    r = subprocess.run(
        [
            "uv",
            "run",
            "--offline",
            "--no-project",
            "--python",
            sys.executable,
            "--with",
            "cython",
            "--with",
            "setuptools",
            "python",
            str(HERE / "_verify_model_r9_cython.py"),
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    if r.returncode != 0 and "No module named" not in r.stderr and "cython" in r.stderr.lower():
        pytest.skip(f"no offline Cython for uv: {r.stderr[-300:]}")
    assert r.returncode == 0, r.stderr[-3000:]
    got = json.loads(r.stdout.strip().splitlines()[-1])
    got.pop("cython")
    assert all(v == ["executed 1.0", "executed 2.0"] for v in got.values()), got
    assert set(got) == {
        "control_plain_function",
        "R9-1_lru_cache_helper",
        "R9-2_data_global",
        "R9-2_cdef_static_from_python",
        "R9-3_cimport_cdef_function",
    }


# =========================================================================================
# R9-1 / R9-2 / R9-3: what the node-level entry holds
# =========================================================================================
TWO_EXTS = r"""
import json
import amod, r8cb
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from r8cb import f

class NF(AnalysisNode):
    type_id, version, produces = "r9.f", "1", V.Val
    def run(self, ctx):
        return V.Val(value=f())

class NP(AnalysisNode):  # reaches no project compiled code
    type_id, version, produces = "r9.p", "1", V.Val
    def run(self, ctx):
        return V.Val(value=1.0)

doc = N._identity_doc(NF)
with N._identity_pass():
    a = N._loaded_project_extensions()
    b = N._loaded_project_extensions()
print(json.dumps({
    "modules": [e["module"] for e in doc["project_extensions"]],
    "r8cb": [k for k, _ in doc["project_extensions"][1]["globals"]],
    "plain": "project_extensions" in N._identity_doc(NP),
    "pass_cached": a is b,
}))
"""


@needs_cc
def test_r9_3_every_loaded_project_extension_is_keyed(tmp_path):
    H6.build_c(tmp_path, 1.0)  # amod: loaded, never referenced by the node
    H8.write_helper(tmp_path, 1.0)
    H8.build_cb(tmp_path)
    got = _py(TWO_EXTS, [tmp_path])
    assert got["modules"] == ["amod", "r8cb"]
    assert got["r8cb"] == ["K", "h"]  # f, r8cb's own C function, is covered by its binary
    assert got["plain"] is False
    assert got["pass_cached"] is True


LOGGER = r"""
import json, warnings
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode, CacheWarning
from aeroforge.graph import node as N
from r8cb import f

with warnings.catch_warnings(record=True) as ws:
    warnings.simplefilter("always")

    class N1(AnalysisNode):
        type_id, version, produces = "r9.log1", "1", V.Val
        def run(self, ctx):
            return V.Val(value=f())

    one = N.implementation_identity(N1)
    N.implementation_identity(N1)

class N2(N1):
    type_id = "r9.log2"
    runtime_state = frozenset({"log"})

two = N.implementation_identity(N2)
print(json.dumps({
    "reason": one.get("uncacheable"),
    "warned": [str(x.message) for x in ws if issubclass(x.category, CacheWarning)],
    "two": two.get("code") is not None,
}))
"""


@needs_cc
def test_o_r9_a_uncacheable_helper_global_is_named_and_warned(tmp_path):
    (tmp_path / "r8helper.py").write_text(
        "import logging\n\nlog = logging.getLogger('r9')\n\n"
        "def h():\n    log.debug('h')\n    return 1.0\n"
    )
    H8.build_cb(tmp_path)
    got = _py(LOGGER, [tmp_path])
    reason = got["reason"]
    assert reason is not None and "logging.Logger" in reason
    assert "'log'" in reason and "runtime_state" in reason
    assert len(got["warned"]) == 1 and reason in got["warned"][0]
    assert got["two"] is True  # runtime_state restores caching


# =========================================================================================
# R9-1: a bound method's self; R9-4: the node's meta-metaclass
# =========================================================================================
def test_r9_1_bound_method_of_a_plain_instance_is_keyed_by_class_and_state():
    class S:
        def __init__(self, k: float) -> None:
            self.k = k

        def run(self) -> float:
            return self.k

    def canon(x: Any) -> Any:
        return node_mod._canon(x, (), node_mod._Walk(), None)

    a, b = canon(functools.partial(S(1.0).run)), canon(functools.partial(S(2.0).run))
    assert a != b and a == canon(functools.partial(S(1.0).run))


def test_r9_4_node_metaclass_carries_its_own_metaclass():
    import _verify_graph_nodes as V

    from aeroforge.graph import AnalysisNode

    def make(tag: float) -> type:
        ns: dict[str, Any] = {}
        exec(
            "class MM(type):\n"
            f"    def mtag(cls):\n        return {tag!r}\n"
            "class PM(type, metaclass=MM):\n    pass\n",
            ns,
        )
        return ns["PM"]

    docs = []
    for tag in (1.0, 2.0):
        pm = make(tag)
        node = pm(
            "Nm",
            (AnalysisNode,),
            {
                "__module__": __name__,
                "type_id": f"r9.m{int(tag)}",
                "version": "1",
                "produces": V.Val,
            },
        )
        docs.append(node_mod._identity_doc(node)["metaclass"])
    assert docs[0]["metaclass"]["class"].endswith("MM")
    assert docs[0]["metaclass"] != docs[1]["metaclass"]
