"""Round-8 re-check of fix round 7 (R7-1 to R7-7, the per-object identity cache, key schema
``/8``). Reviewer's suite (independent of the implementer). Expectations:
``validation/reports/model-graph-verification.md``, "Round-8 re-check (fix round 7)". Every
defect is a strict xfail with a minimal reproducer.

Pattern of the rebuild tests (as in round 7): a project extension built with value 1.0, a
node run in a fresh process (``executed 1.0``), the binary rebuilt with 2.0 (new inode) or a
project source edited, the node run in a second fresh process against the same
``ResultStore``. Pass: ``executed 2.0`` or uncacheable (``cw=1``). Fail: ``cached 1.0``.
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
import _verify_model_r8_helpers as H
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")
darwin_only = pytest.mark.skipif(sys.platform != "darwin", reason="Mach-O load commands")


def _seq(
    tmp_path: Path, builds, imports: str, expr: str, body: str = "", pre: str = ""
) -> list[str]:
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H.node_module(nodes, "r8n", "r8.n", imports, expr, body)
    store = tmp_path / "results"
    out = []
    for b in builds:
        b(ext)
        out.append(H.run_node([nodes, ext], "r8n", "N", store, pre))
    return out


def _ok(got: list[str], first: str = "executed 1.0", second: str = "executed 2.0") -> bool:
    return got[0].startswith(first) and (
        got[1] == second or (got[1].startswith("executed") and "cw=1" in got[1])
    )


def _py(script: str, paths: list[Path], *args: str) -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(H6.HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script, *args], capture_output=True, text=True, env=env, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def _amod(v: float):
    return lambda e: H6.build_c(e, v)


# =========================================================================================
# A1: classes made by type() at run time holding compiled methods (R7-1)
# =========================================================================================
A1_CASES = {
    "project_module_plain": "import amod\nT = type('T', (), {'g': amod.f})",
    "project_module_static": "import amod\nT = type('T', (), {'g': staticmethod(amod.f)})",
    "claims_extension": "import amod\nT = type('T', (), {'__module__': 'amod', 'g': staticmethod(amod.f)})",
    "claims_extension_exposed": (
        "import amod\nT = type('T', (), {'__module__': 'amod', 'g': staticmethod(amod.f)})\n"
        "amod.T = T"
    ),
    "claims_extension_classmethod": (
        "import amod\nT = type('T', (), {'__module__': 'amod', 'g': classmethod(amod.g)})"
    ),
}


@needs_cc
@pytest.mark.parametrize("case", sorted(A1_CASES))
def test_a1_type_made_at_run_time_holding_c_methods_rebuilt_reruns(tmp_path, case):
    got = _seq(tmp_path, [_amod(1.0), _amod(2.0)], A1_CASES[case], "T.g()")
    assert _ok(got), got


# =========================================================================================
# A2: overridden vs inherited slots across two extensions (R7-1 own slots, R7-3 bases)
# =========================================================================================
@needs_cc
def test_a2_overriding_subclass_binary_rebuilt_reruns(tmp_path):
    got = _seq(
        tmp_path,
        [lambda e: (H.build_sa(e, 5.0), H.build_sb(e, 1.0)), lambda e: H.build_sb(e, 2.0)],
        "from r8sb import Over",
        "Over()()",
    )
    assert _ok(got), got


@needs_cc
def test_a2_inherited_slot_base_binary_rebuilt_reruns(tmp_path):
    got = _seq(
        tmp_path,
        [lambda e: (H.build_sa(e, 1.0), H.build_sb(e, 9.0)), lambda e: H.build_sa(e, 2.0)],
        "from r8sb import Inh",
        "Inh()()",
    )
    assert _ok(got), got


# =========================================================================================
# A3: metaclasses (R8-2)
# =========================================================================================
_PM = "class PM(type):\n    def __call__(cls):\n        return {v}\n\nclass X(metaclass=PM):\n    pass\n"


@needs_cc
def test_a3_class_made_by_a_c_metaclass_inside_its_extension_rebuilt_reruns(tmp_path):
    got = _seq(
        tmp_path,
        [lambda e: H.build_meta(e, 1.0), lambda e: H.build_meta(e, 2.0)],
        "from r8meta import Y",
        "Y()",
    )
    assert _ok(got), got


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R8-2: the metaclass of a reached class is not keyed; a project class whose "
    "metaclass is a C type of a project extension (its tp_call runs on X()) keeps its key "
    "when that extension is rebuilt",
)
def test_a3_project_class_with_a_c_metaclass_metaclass_rebuilt_reruns(tmp_path):
    got = _seq(
        tmp_path,
        [lambda e: H.build_meta(e, 1.0), lambda e: H.build_meta(e, 2.0)],
        "from r8meta import M\n\nclass X(metaclass=M):\n    pass",
        "X()",
    )
    assert _ok(got), got


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R8-2: the metaclass of a reached class is not keyed; editing a project Python "
    "metaclass's __call__ between processes serves the old result",
)
def test_a3_project_class_with_a_python_metaclass_edited_reruns(tmp_path):
    def write(v):
        return lambda e: (e / "r8pm.py").write_text(_PM.format(v=v))

    got = _seq(tmp_path, [write(1.0), write(2.0)], "from r8pm import X", "X()")
    assert _ok(got), got


# =========================================================================================
# A4 / A5: __slots__, and methods reassigned before the first key
# =========================================================================================
@needs_cc
@pytest.mark.parametrize(("expr", "body"), [("K.get()", ""), ("self.k.get()", "    k = K()\n")])
def test_a4_slots_class_of_an_extension_rebuilt_reruns(tmp_path, expr, body):
    got = _seq(
        tmp_path,
        [lambda e: H.build_slots(e, 1.0), lambda e: H.build_slots(e, 2.0)],
        "from r8sl import K",
        expr,
        body,
    )
    assert _ok(got), got


@needs_cc
def test_a5_method_reassigned_before_the_first_key_is_keyed_by_its_binary(tmp_path):
    got = _seq(
        tmp_path,
        [lambda e: (H6.build_c(e, 1.0), H7.build_a3b(e, 5.0)), _amod(2.0)],
        "import amod\nfrom r7cls import K\nK.get = staticmethod(amod.f)",
        "K.get()",
    )
    assert _ok(got), got


# =========================================================================================
# A6: compiled code that calls project Python code (R8-1)
# =========================================================================================
def _cb1(e: Path) -> None:
    H.write_helper(e, 1.0)
    H.build_cb(e)


def _cb2(e: Path) -> None:
    H.write_helper(e, 2.0)


@needs_cc
def test_a6_control_helper_reached_directly_edited_reruns(tmp_path):
    got = _seq(tmp_path, [_cb1, _cb2], "import r8helper", "r8helper.h()")
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
def test_a6_control_extension_module_held_as_a_value_edited_helper_reruns(tmp_path):
    """A project extension module used as a value is hashed with its public globals."""
    got = _seq(tmp_path, [_cb1, _cb2], "import r8cb", "self.M.f()", "    M = r8cb\n")
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R8-1: a project extension's C (or Cython) function is keyed by its binary only; "
    "the project Python function it calls through its module namespace (Cython's "
    "`from helper import h`) is not in the key, and graph.md does not list the route",
)
def test_a6_c_function_calling_a_project_python_function_helper_edited_reruns(tmp_path):
    got = _seq(tmp_path, [_cb1, _cb2], "from r8cb import f", "f()")
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R8-1: a type()-made class claiming an extension (a Cython-compiled Python class) "
    "holding a project Python function is keyed by the extension's binary; the function's "
    "code is not in the key",
)
def test_a6_compiled_class_holding_a_project_python_function_helper_edited_reruns(tmp_path):
    got = _seq(tmp_path, [_cb1, _cb2], "from r8cb import K", "K.h()")
    assert got == ["executed 1.0", "executed 2.0"]


# =========================================================================================
# A7: ctypes types whose base _ctypes._CData is unattributable (observation O-R8-c)
# =========================================================================================
def test_a7_ctypes_structure_is_never_mis_keyed():
    """``_ctypes._CData`` (a heap type ``_ctypes`` does not expose) is unattributable since R7-3
    walks C bases: a node reaching ``ctypes.Structure`` is uncacheable (safe), never keyed by
    something else."""
    import ctypes

    try:
        doc = node_mod._canon(ctypes.Structure, (), node_mod._Walk(), None)
    except node_mod.UnattributableCodeError as e:
        assert "_ctypes._CData" in str(e)
    else:
        assert doc["c"] == {"python": node_mod._python_identity()}, doc


# =========================================================================================
# B: the per-object identity cache never serves a stale identity
# =========================================================================================
DIFFERENTIAL = r"""
import importlib, json, os, sys, types
from pathlib import Path
import _verify_model_r6_helpers as H6, _verify_model_r7_helpers as H7
from aeroforge.graph import node as N
real, link = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(real))
import amod, r7mp, r7cls
W = N._Walk()
def ident(o):
    try:
        return N._canon(o, (), W, None)
    except N.UnattributableCodeError as e:
        return "uncacheable"
def fresh(o):
    saved, saved_t = dict(N._identity_cache), dict(N._type_code_cache)
    N._identity_cache.clear(); N._type_code_cache.clear()
    try:
        return ident(o)
    finally:
        N._identity_cache.clear(); N._identity_cache.update(saved)
        N._type_code_cache.clear(); N._type_code_cache.update(saved_t)
bad = []
def check(tag, o):
    c = ident(o)
    if c != fresh(o):
        bad.append(tag)
    return c
old = {"amod.f": amod.f, "amod.U": amod.U, "r7mp.f": r7mp.f, "r7cls.K": r7cls.K}
first = {k: check("initial " + k, o) for k, o in old.items()}
# rebuild, re-import through a symlinked directory (a second image of each binary)
H6.build_c(real, 2.0); H7.build_a4(real, 2.0); H7.build_a3b(real, 2.0)
sys.path.insert(0, str(link))
for n in ("amod", "r7mp", "r7cls"):
    del sys.modules[n]
importlib.invalidate_caches()
import amod as a2, r7mp as m2, r7cls as c2
after_old = {k: check("old after re-import " + k, o) for k, o in old.items()}
new = {k: check("new " + k, o) for k, o in
       {"amod.f": a2.f, "amod.U": a2.U, "r7mp.f": m2.f, "r7cls.K": c2.K}.items()}
importlib.reload(m2)
check("after reload r7mp.f", m2.f)
saved = sys.modules["amod"]
sys.modules["amod"] = types.ModuleType("amod")
check("replaced amod.f", a2.f)
sys.modules["amod"] = saved
c2.K.get = staticmethod(a2.f)
check("K method replaced", c2.K)
del c2.K.get
check("K method deleted", c2.K)
print(json.dumps({
    "bad": bad,
    "values": [old["amod.f"](), a2.f(), old["r7mp.f"](), m2.f()],
    "old_uncacheable_after_reimport": sorted(k for k, v in after_old.items() if v == "uncacheable"),
    "old_changed": sorted(k for k in old if after_old[k] not in ("uncacheable", first[k])),
    "new_keyed": sorted(k for k, v in new.items() if v != "uncacheable"),
}))
"""


@needs_cc
def test_b1_to_b4_cached_identity_equals_a_fresh_computation(tmp_path):
    """Reload, re-import of a rebuilt binary (second image), a module object replaced under
    its name, and a heap type's method replaced or deleted after the first key: after each,
    the cached identity equals the identity computed with the per-object caches cleared, the
    old image's objects are uncacheable, and the new ones are keyed."""
    real, link = tmp_path / "real", tmp_path / "link"
    real.mkdir()
    os.symlink(real, link)
    H6.build_c(real, 1.0)
    H7.build_a4(real, 1.0)
    H7.build_a3b(real, 1.0)
    got = _py(DIFFERENTIAL, [], str(real), str(link))
    if not got["values"] == [1.0, 2.0, 1.0, 2.0]:
        pytest.skip(f"no second image was loaded on this platform: {got['values']}")
    assert got["bad"] == []
    assert got["old_changed"] == []
    assert got["old_uncacheable_after_reimport"] == ["amod.U", "amod.f", "r7cls.K", "r7mp.f"]
    assert got["new_keyed"] == ["amod.U", "amod.f", "r7cls.K", "r7mp.f"]


def test_b5_an_entry_whose_object_died_is_never_served(monkeypatch):
    """Simulated ``id()`` reuse: an entry under the id of a live object, whose weak reference
    is dead, is recomputed."""
    import math
    import weakref

    class Dead:
        pass

    d = Dead()
    ref = weakref.ref(d)
    del d
    assert ref() is None
    obj = math.sin
    monkeypatch.setitem(node_mod._identity_cache, id(obj), (ref, {"python": "STALE"}, (), None))
    got = node_mod._canon(obj, (), node_mod._Walk(), None)
    assert got["code"] == {"python": node_mod._python_identity()}


THREADS = r"""
import json, sys, threading, types, math
import numpy as np
import amod, r7cls, r7base, r7sub
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
def make(i):
    return type(f"N{i}", (AnalysisNode,), {"type_id": f"r8.t{i}", "version": "1",
        "produces": V.Val, "a": np.add, "m": math.sin, "f": amod.f, "U": amod.U,
        "K": r7cls.K, "S": r7sub.Sub, "run": lambda self, ctx: V.Val(value=1.0)})
classes = [make(i) for i in range(16)]
key = lambda c: json.dumps(N.implementation_identity(c), sort_keys=True)
want = [key(c) for c in classes]
N._identity_cache.clear()
errors, wrong = [], []
stop = threading.Event()
def churn():
    while not stop.is_set():
        for name in ("amod", "r7cls", "r7sub"):
            m = sys.modules[name]
            sys.modules[name] = types.ModuleType(name)
            sys.modules[name] = m
def work():
    try:
        for _ in range(10):
            for i, c in enumerate(classes):
                if key(c) != want[i]:
                    wrong.append(i)
    except Exception as e:
        errors.append(repr(e)[:200])
t0 = threading.Thread(target=churn)
t0.start()
ts = [threading.Thread(target=work) for _ in range(16)]
[t.start() for t in ts]
[t.join() for t in ts]
stop.set()
t0.join()
print(json.dumps({"errors": errors, "wrong": len(wrong)}))
"""


@needs_cc
def test_b6_threads_compute_the_single_threaded_keys(tmp_path):
    H6.build_c(tmp_path, 1.0)
    H7.build_a3b(tmp_path, 1.0)
    H7.build_a2_base(tmp_path, 1.0)
    H7.build_a2_sub(tmp_path)
    got = _py(THREADS, [tmp_path])
    assert got["errors"] == []
    # a key computed while a module is momentarily replaced may name the same file as a
    # plain library (a miss, never a stale key); none was observed
    assert got["wrong"] == 0


# =========================================================================================
# C: R7-4, linked libraries (macOS natively; Linux evidence from Docker in the report)
# =========================================================================================
def _wrap(mod: str, sym: str, link: list[str]):
    return lambda e: H.build_wrap(e, mod, sym, link)


@needs_cc
def test_c1_transitive_library_rebuilt_reruns(tmp_path):
    def b1(e):
        H.build_leaf(e, 1.0)
        H.build_mid(e, e)
        H.build_wrap(e, "r8tw", "r8mid", ["-L", str(e), "-lr8mid", f"-Wl,-rpath,{e}"])

    got = _seq(tmp_path, [b1, lambda e: H.build_leaf(e, 2.0)], "from r8tw import f", "f()")
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@darwin_only
def test_c1_rpath_of_the_loader_chain_rebuilt_reruns(tmp_path):
    """``libr8mid`` has no ``LC_RPATH``; dyld resolves its ``@rpath/libr8leaf`` through the
    extension's run paths."""

    def b1(e):
        (e / "libs").mkdir()
        H.build_leaf(e / "libs", 1.0)
        H.cc(
            e,
            "double r8leaf(void);\ndouble r8mid(void) { return r8leaf(); }\n",
            H.lib("r8mid"),
            ["-install_name", "@rpath/" + H.lib("r8mid"), "-L", str(e / "libs"), "-lr8leaf"],
        )
        H.build_wrap(
            e,
            "r8tw",
            "r8mid",
            ["-L", str(e), "-lr8mid", f"-Wl,-rpath,{e}", f"-Wl,-rpath,{e / 'libs'}"],
        )

    got = _seq(tmp_path, [b1, lambda e: H.build_leaf(e / "libs", 2.0)], "from r8tw import f", "f()")
    assert got == ["executed 1.0", "executed 2.0"]


def _leaf_named(e: Path, v: float, install: str) -> None:
    H.cc(
        e / "libs",
        f"double r8leaf(void) {{ return {v}; }}\n",
        H.lib("r8leaf"),
        ["-install_name", install],
    )


@needs_cc
@darwin_only
@pytest.mark.parametrize("kind", ["loader_path", "absolute"])
def test_c2_install_name_forms_rebuilt_rerun(tmp_path, kind):
    def name(e):
        if kind == "loader_path":
            return "@loader_path/libs/" + H.lib("r8leaf")
        return str((e / "libs" / H.lib("r8leaf")).resolve())

    def b1(e):
        (e / "libs").mkdir()
        _leaf_named(e, 1.0, name(e))
        H.build_wrap(e, "r8lp", "r8leaf", ["-L", str(e / "libs"), "-lr8leaf"])

    got = _seq(tmp_path, [b1, lambda e: _leaf_named(e, 2.0, name(e))], "from r8lp import f", "f()")
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@darwin_only
def test_c3_other_file_with_the_same_base_name_loaded_first_is_not_keyed(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    H.cc(
        other,
        "double r8leaf(void) { return 9.0; }\n",
        H.lib("r8leaf"),
        ["-install_name", "/nonexistent/" + H.lib("r8leaf")],
    )

    def b1(e):
        H.build_leaf(e, 1.0)
        H.build_wrap(e, "r8c3", "r8leaf", ["-L", str(e), "-lr8leaf", f"-Wl,-rpath,{e}"])

    pre = f"import ctypes; ctypes.CDLL({str(other / H.lib('r8leaf'))!r})"
    got = _seq(tmp_path, [b1, lambda e: H.build_leaf(e, 2.0)], "from r8c3 import f", "f()", pre=pre)
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@darwin_only
def test_c4_weak_library_missing_at_run_time_stays_cacheable_and_keyed(tmp_path):
    def b(v):
        def build(e):
            (e / "libs").mkdir(exist_ok=True)
            H.build_leaf(e / "libs", 5.0)
            H.build_weak(e, v, e / "libs")
            os.unlink(e / "libs" / H.lib("r8leaf"))

        return build

    got = _seq(tmp_path, [b(1.0), b(2.0)], "from r8weak import f", "f()")
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@darwin_only
def test_c4_weak_library_present_rebuilt_reruns(tmp_path):
    def b1(e):
        (e / "libs").mkdir()
        H.build_leaf(e / "libs", 1.0)
        H.build_weak(e, 7.0, e / "libs")

    got = _seq(
        tmp_path, [b1, lambda e: H.build_leaf(e / "libs", 2.0)], "from r8weak import f", "f()"
    )
    assert got == ["executed 1.0", "executed 2.0"]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R8-3: glibc binds DT_NEEDED 'libx.so.1' to a loaded object whose DT_SONAME is "
    "'libx.so.1' (loaded first under another file name); when a different file named "
    "'libx.so.1' is also loaded, _resolve_linked matches by file name only and keys that "
    "other file, instead of reporting two candidates (checked in Docker gcc:14)",
)
def test_c5_soname_and_file_name_candidates_are_ambiguous(monkeypatch):
    bound, other = "/proj/build/libx.so.1.2", "/opt/other/libx.so.1"
    monkeypatch.setattr(node_mod, "_soname", lambda p: "libx.so.1")
    images = [(bound, 0x1000), (other, 0x2000)]
    try:
        got = node_mod._resolve_linked(
            "libx.so.1", "/proj/ext.so", {"format": "elf"}, images, "probe"
        )
    except node_mod.UnattributableCodeError:
        return  # two candidates: uncacheable (pass)
    assert got == (bound, 0x1000), got


# =========================================================================================
# F: key schema /8 and stability across processes and hash seeds
# =========================================================================================
STABLE = r"""
import json, math, struct, sys
import numpy as np
import amod, r8tw
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from aeroforge.graph.engine import KEY_SCHEMA
nan = struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000123))[0]
class K(AnalysisNode):
    type_id, version, produces = "r8.stable", "1", V.Val
    data = ({1, 2, "a"}, frozenset({"x", 3}), {"b": 1, "a": 2}, nan, complex(nan, -0.0),
            complex(1.5, -math.inf))
    fns = (len, np.add, amod.f, r8tw.f, np.float64, np.arange(3.0))
    def run(self, ctx):
        return V.Val(value=1.0)
doc = N._identity_doc(K, ())
print(json.dumps([KEY_SCHEMA, json.dumps([doc, N.implementation_identity(K)], sort_keys=True)]))
"""


@needs_cc
def test_f2_key_is_stable_across_processes_and_hash_seeds(tmp_path):
    H6.build_c(tmp_path, 1.0)
    H.build_leaf(tmp_path, 1.0)
    H.build_mid(tmp_path, tmp_path)
    H.build_wrap(
        tmp_path, "r8tw", "r8mid", ["-L", str(tmp_path), "-lr8mid", f"-Wl,-rpath,{tmp_path}"]
    )
    keys = set()
    for seed in ("0", "1", "random"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONDONTWRITEBYTECODE": "1"}
        env["PYTHONPATH"] = os.pathsep.join(
            [str(tmp_path), str(H6.HERE), env.get("PYTHONPATH", "")]
        )
        r = subprocess.run(
            [sys.executable, "-c", STABLE], capture_output=True, text=True, env=env, check=True
        )
        schema, ident = json.loads(r.stdout.strip().splitlines()[-1])
        assert schema == "aeroforge.graph.key/8"
        assert "links" in ident and "uncacheable" not in ident, ident[:300]
        keys.add(ident)
    assert len(keys) == 1
