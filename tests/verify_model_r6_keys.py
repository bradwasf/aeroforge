"""Round-6 re-check: cache keys after fix round 5 (key schema ``/6``).

Expectations, fixed in writing before the first run (report, "Round-6 re-check", A/B/F/I):
a node whose behaviour changes between two key computations (in process, or an edit between
two processes sharing a persistent ``ResultStore``) is ``executed``, never ``cached``, unless
``docs/modules/graph.md`` lists the route under "Still not covered — bump ``version``"
(those routes are pinned by tests named ``..._documented``). Uncacheable is safe.
All checks are exact (outcome strings, key equality, output values).
A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report).
"""

from __future__ import annotations

import dataclasses
import functools
import math
import py_compile
import struct
import sys
import types
import warnings
from pathlib import Path
from typing import Any

import _verify_graph_nodes as V
import _verify_model_r6_helpers as H
import pytest

import aeroforge.graph.engine as engine_mod
from aeroforge.graph import AnalysisGraph, AnalysisNode, CacheWarning, Engine, MemoryStore, NodeSpec
from aeroforge.graph import node as node_mod
from aeroforge.project import CorruptResultError, ResultStore

needs_cc = pytest.mark.skipif(not H.have_cc(), reason="no C compiler (cc) on PATH")


def _two(paths: list[Path], modname: str, store: Path, edit: Any, pre: str = "") -> list[str]:
    first = H.run_node(paths, modname, "N", store, pre)
    edit()
    return [first, H.run_node(paths, modname, "N", store, pre)]


def _key(node: type[AnalysisNode]) -> str:
    return (
        Engine(AnalysisGraph([NodeSpec("n", node)]), model_loader=None)
        .compute_inputs({})[0]["n"]
        .key
    )


@pytest.fixture
def importable(tmp_path, monkeypatch):
    d = tmp_path / "imp"
    d.mkdir()
    monkeypatch.syspath_prepend(str(d))
    before = set(sys.modules)
    yield d
    for m in set(sys.modules) - before:
        del sys.modules[m]
    node_mod._origin_cache.clear()
    node_mod._module_digest_cache.clear()


# =========================================================================================
# A: R5-1, installed vs project
# =========================================================================================
MOD = "from {pkg} import helper\n\nclass K:\n    @staticmethod\n    def v():\n        return helper.VALUE * 1.0\n"


def _pkg_files(pkg: str, value: float) -> dict[str, str | bytes]:
    return {
        f"{pkg}/__init__.py": "",
        f"{pkg}/mod.py": MOD.format(pkg=pkg),
        f"{pkg}/helper.py": f"VALUE = {value!r}\n",
    }


def test_a1_hand_edited_sibling_of_an_installed_module_documented(tmp_path):
    """graph.md "Still not covered": a hand edit of *another* file of an installed
    distribution is not seen (its RECORD does not change). Pinned: stale."""
    target, nodes = tmp_path / "target", tmp_path / "nodes"
    nodes.mkdir()
    H.make_dist(target, "resid", "1.0", _pkg_files("resid", 1.0))
    H.node_module(nodes, "a1", "a1", "import resid.mod", "resid.mod.K.v()")
    got = _two(
        [nodes, target],
        "a1",
        tmp_path / "results",
        lambda: (target / "resid/helper.py").write_text("VALUE = 2.0\n"),
    )
    assert got == ["executed 1.0", "cached 1.0"]


def test_a1_hand_edited_module_reached_by_the_node_reruns(tmp_path):
    target, nodes = tmp_path / "target", tmp_path / "nodes"
    nodes.mkdir()
    H.make_dist(target, "resid2", "1.0", _pkg_files("resid2", 1.0))
    H.node_module(nodes, "a1b", "a1b", "import resid2.helper", "resid2.helper.VALUE * 1.0")
    got = _two(
        [nodes, target],
        "a1b",
        tmp_path / "results",
        lambda: (target / "resid2/helper.py").write_text("VALUE = 2.0\n"),
    )
    assert got == ["executed 1.0", "executed 2.0"]


def _origin_of(target: Path, modname: str, monkeypatch) -> Any:
    monkeypatch.syspath_prepend(str(target))
    importlib = __import__("importlib")
    importlib.invalidate_caches()
    mod = importlib.import_module(modname)
    try:
        return node_mod._module_origin(modname)
    finally:
        for m in [
            m
            for m in sys.modules
            if m == modname.partition(".")[0] or m.startswith(modname.partition(".")[0] + ".")
        ]:
            del sys.modules[m]
        del mod


@pytest.mark.parametrize("shown", ["{p}/./mod.py", "{p}/sub/../mod.py", "./{p}/mod.py"])
def test_a2_record_paths_that_normalise_to_the_file_are_installed(shown, tmp_path, monkeypatch):
    """The same file under a non-normalised RECORD path: installed (same bytes, same hash)."""
    pkg = f"norm{abs(hash(shown)) % 10**6}"
    target = tmp_path / "target"
    H.make_dist(
        target,
        pkg,
        "1.0",
        _pkg_files(pkg, 1.0),
        record_names={f"{pkg}/mod.py": shown.format(p=pkg)},
    )
    origin = _origin_of(target, f"{pkg}.mod", monkeypatch)
    assert origin is not None and origin["dist"] == pkg


def test_a2_record_path_escaping_the_distribution_is_project_code(tmp_path, monkeypatch):
    """``../outside/esc/mod.py`` in RECORD names a file outside the distribution's base."""
    target, outside = tmp_path / "target", tmp_path / "outside"
    files = _pkg_files("esc", 1.0)
    for rel, text in files.items():
        (outside / rel).parent.mkdir(parents=True, exist_ok=True)
        (outside / rel).write_text(text)
    target.mkdir()
    # RECORD in target lists the outside files, by a relative path that leaves target
    for rel in files:
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
    H.make_dist(target, "esc", "1.0", {}, listed=[])
    di = next(target.glob("esc-*.dist-info"))
    lines = [f"../outside/{rel},{H.record_hash(outside / rel)}," for rel in files]
    (di / "RECORD").write_text("\n".join(lines) + "\n")
    monkeypatch.syspath_prepend(str(target))
    origin = _origin_of(outside, "esc.mod", monkeypatch)
    assert origin is None


def test_a2_case_changed_record_entry_is_project_code(tmp_path, monkeypatch):
    target = tmp_path / "target"
    H.make_dist(
        target,
        "casep",
        "1.0",
        _pkg_files("casep", 1.0),
        record_names={"casep/mod.py": "CaseP/Mod.py"},
    )
    assert _origin_of(target, "casep.mod", monkeypatch) is None


def test_a2_symlinked_development_install_is_project_code_and_reruns(tmp_path):
    """A ``flit install --symlink``-style layout: the package directory in the install
    location is a symlink to the project tree, and RECORD lists the files with their hashes
    at install time. Editing a sibling module of the linked tree re-runs."""
    target, proj, nodes = tmp_path / "target", tmp_path / "proj", tmp_path / "nodes"
    nodes.mkdir()
    H.make_dist(target, "symp", "1.0", _pkg_files("symp", 1.0))
    (target / "symp").rename(proj)
    (target / "symp").symlink_to(proj, target_is_directory=True)
    H.node_module(nodes, "a2s", "a2s", "import symp.mod", "symp.mod.K.v()")
    got = _two(
        [nodes, target],
        "a2s",
        tmp_path / "results",
        lambda: (proj / "helper.py").write_text("VALUE = 2.0\n"),
    )
    assert got == ["executed 1.0", "executed 2.0"]


def _sourceless(target: Path, pkg: str, value: float) -> None:
    target.mkdir(parents=True, exist_ok=True)
    src = target / f"{pkg}_src.py"
    src.write_text(f"VALUE = {value!r}\n")
    (target / pkg).mkdir(parents=True, exist_ok=True)
    py_compile.compile(str(src), cfile=str(target / pkg / "mod.pyc"), doraise=True)
    src.unlink()
    (target / pkg / "__init__.py").write_text("")


def test_a2_sourceless_pyc_listed_is_installed_and_an_edited_pyc_is_not(tmp_path, monkeypatch):
    t1, t2 = tmp_path / "t1", tmp_path / "t2"
    _sourceless(t1, "pycp", 1.0)
    H.make_dist(t1, "pycp", "1.0", {}, listed=["pycp/__init__.py", "pycp/mod.pyc"])
    origin = _origin_of(t1, "pycp.mod", monkeypatch)
    assert origin is not None and origin["dist"] == "pycp"
    # the same layout, with the .pyc replaced after installation (RECORD left as it was)
    _sourceless(t2, "pycq", 1.0)
    H.make_dist(t2, "pycq", "1.0", {}, listed=["pycq/__init__.py", "pycq/mod.pyc"])
    _sourceless(t2, "pycq", 2.0)
    assert _origin_of(t2, "pycq.mod", monkeypatch) is None


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-2: overlapping distributions")
def test_a3_upgrade_of_a_second_distribution_owning_the_same_files_reruns(tmp_path):
    """Two distributions own ``ovl/`` (as ``opencv-python`` and ``opencv-contrib-python``
    both own ``cv2/``). Upgrading the second rewrites ``ovl/helper.py`` and its own RECORD;
    the first's RECORD is left as it was (pip does not touch it)."""
    target, nodes = tmp_path / "target", tmp_path / "nodes"
    nodes.mkdir()
    H.make_dist(target, "ovl", "1.0", _pkg_files("ovl", 1.0))
    H.make_dist(target, "ovlextra", "1.0", _pkg_files("ovl", 1.0))
    H.node_module(nodes, "a3", "a3", "import ovl.mod", "ovl.mod.K.v()")
    got = _two(
        [nodes, target],
        "a3",
        tmp_path / "results",
        lambda: H.make_dist(target, "ovlextra", "2.0", _pkg_files("ovl", 2.0)),
    )
    assert got == ["executed 1.0", "executed 2.0"]


def test_a4_namespace_package_split_across_installed_and_project_code(tmp_path):
    target, proj, nodes = tmp_path / "target", tmp_path / "proj", tmp_path / "nodes"
    nodes.mkdir()
    H.make_dist(target, "nsx", "1.0", {"nsx/inst.py": "def f():\n    return 1.0\n"})
    (proj / "nsx").mkdir(parents=True)
    (proj / "nsx/proj.py").write_text(
        "from nsx import inst\n\nclass C:\n    @staticmethod\n    def v():\n        return inst.f() * 1.0\n"
    )
    H.node_module(nodes, "a4", "a4", "import nsx.proj", "nsx.proj.C.v()")
    paths = [nodes, proj, target]
    store = tmp_path / "results"
    got = _two(
        paths,
        "a4",
        store,
        lambda: (proj / "nsx/proj.py").write_text(
            (proj / "nsx/proj.py").read_text().replace("* 1.0", "* 2.0")
        ),
    )
    # an upgrade of the installed portion re-runs too
    H.make_dist(target, "nsx", "2.0", {"nsx/inst.py": "def f():\n    return 3.0\n"})
    got.append(H.run_node(paths, "a4", "N", store))
    assert got == ["executed 1.0", "executed 2.0", "executed 6.0"]


def test_a5_pth_added_directory_with_stale_dist_info_follows_the_record_rules(tmp_path):
    """A ``.pth`` file (processed by ``site.addsitedir``) adds a project directory that
    holds a stale ``*.dist-info`` whose RECORD matches the files: installed until the file
    itself is edited; then project code (re-runs)."""
    proj, sited, nodes = tmp_path / "proj", tmp_path / "sited", tmp_path / "nodes"
    nodes.mkdir()
    sited.mkdir()
    H.make_dist(proj, "pthp", "1.0", _pkg_files("pthp", 1.0))
    (sited / "proj.pth").write_text(str(proj) + "\n")
    H.node_module(nodes, "a5", "a5", "import pthp.mod", "pthp.mod.K.v() + pthp.helper.VALUE")
    pre = f"import site; site.addsitedir({str(sited)!r})"
    got = _two(
        [nodes],
        "a5",
        tmp_path / "results",
        lambda: (proj / "pthp/helper.py").write_text("VALUE = 2.0\n"),
        pre,
    )
    assert got == ["executed 2.0", "executed 4.0"]


def test_a6_spoofed_file_attribute_is_keyed_as_installed_observation(tmp_path, monkeypatch):
    """O-R6-a: code ``exec``'d into a module object whose ``__file__`` is set to an
    installed file (matching RECORD hash) of the same top-level package is keyed by that
    distribution, so its own code is not hashed. Needs deliberate in-process misreporting."""
    target = tmp_path / "target"
    H.make_dist(target, "spf", "1.0", _pkg_files("spf", 1.0))
    monkeypatch.syspath_prepend(str(target))
    import spf  # noqa: F401

    keys = []
    for k in (1.0, 2.0):
        m = types.ModuleType("spf.extra")
        m.__file__ = str(target / "spf/mod.py")
        sys.modules["spf.extra"] = m
        node_mod._origin_cache.pop("spf.extra", None)
        exec(f"class Helper:\n    def v(self):\n        return {k!r}\n", m.__dict__)

        class N(AnalysisNode):
            type_id, version, produces = "r6.a6", "1", V.Val
            Helper = m.Helper

            def run(self, ctx):
                return V.Val(value=self.Helper().v())

        keys.append(_key(N))
    for name in [n for n in sys.modules if n == "spf" or n.startswith("spf.")]:
        del sys.modules[name]
    assert keys[0] == keys[1]  # the edited code is not seen (observation O-R6-a)


# =========================================================================================
# B: R5-2, compiled code keyed by the defining binary
# =========================================================================================
def _ext_two(
    tmp_path: Path,
    tid: str,
    expr: str,
    imports: str = "import amod",
    reexport: bool = False,
    pre: str = "",
) -> list[str]:
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H.build_c(ext, 1.0)
    if reexport:
        H.build_reexporter(ext)
    H.node_module(nodes, f"b{tid}", tid, imports, expr)
    return _two([nodes, ext], f"b{tid}", tmp_path / "results", lambda: H.build_c(ext, 2.0), pre)


@needs_cc
def test_b0_control_honest_static_heap_and_function_rebuilt_rerun(tmp_path):
    got = _ext_two(tmp_path, "b0", "amod.S().get() + amod.U().get() + amod.f()")
    assert got == ["executed 3.0", "executed 6.0"]


@needs_cc
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-1: __module__ 'builtins'")
def test_b1_static_type_whose_tp_name_has_no_dot_rebuilt_reruns(tmp_path):
    """A static type named ``SB`` reports ``__module__ == 'builtins'``."""
    assert _ext_two(tmp_path, "b1s", "amod.SB().get()") == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-1: PyO3 default module")
def test_b1_pyo3_default_heap_type_builtins_rebuilt_reruns(tmp_path):
    """PyO3 0.30 names a ``#[pyclass]`` without ``module = ...`` ``builtins.<Name>``
    (``pyo3/src/pyclass/create_type_object.rs``, ``py_class_qualified_name``)."""
    assert _ext_two(tmp_path, "b1h", "amod.HB().get()") == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-1: reassigned __module__")
def test_b1_heap_type_module_reassigned_to_stdlib_rebuilt_reruns(tmp_path):
    got = _ext_two(
        tmp_path, "b1r", "amod.R().get()", imports="import amod\namod.R.__module__ = 'math'"
    )
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-4: no __module__ crashes")
def test_b1_heap_type_without_module_attribute_can_be_reached(tmp_path):
    """``PyType_FromSpec`` with an undotted name gives a heap type with no ``__module__``;
    reaching it makes node class creation raise ``AttributeError`` (pre-existing)."""
    try:
        got = _ext_two(tmp_path, "b1n", "amod.HN().get()")
    except RuntimeError as e:
        raise AssertionError(str(e).strip().splitlines()[-1]) from e
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
def test_b2_reexported_types_with_honest_names_rebuilt_rerun(tmp_path):
    got = _ext_two(
        tmp_path, "b2h", "bmod.S().get() + bmod.U().get()", imports="import bmod", reexport=True
    )
    assert got == ["executed 2.0", "executed 4.0"]


@needs_cc
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-1: name claims re-exporter")
def test_b2_type_named_after_the_reexporting_binary_rebuilt_reruns(tmp_path):
    """``amod`` defines a heap type named ``bmod.T``; ``bmod`` (not rebuilt) re-exports it."""
    got = _ext_two(tmp_path, "b2t", "bmod.T().get()", imports="import bmod", reexport=True)
    assert got == ["executed 1.0", "executed 2.0"]


def test_b3_frompyfunc_is_uncacheable_warns_once_and_never_served(tmp_path):
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    H.node_module(
        nodes,
        "b3",
        "b3",
        "import numpy as np\nUF = np.frompyfunc(lambda x: x * 1.0, 1, 1)",
        "float(UF(1.0))",
    )
    got = _two([nodes], "b3", tmp_path / "results", lambda: None)
    assert got == ["executed 1.0 cw=1", "executed 1.0 cw=1"]


def test_b3_cache_warning_once_per_process_and_reason_in_status_and_record():
    import numpy as np

    uf = np.frompyfunc(lambda x: x * 1.0, 1, 1)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")

        class N(AnalysisNode):
            type_id, version, produces = "r6.b3s", "1", V.Val

            def run(self, ctx):
                return V.Val(value=float(uf(1.0)))

        eng = Engine(AnalysisGraph([NodeSpec("n", N)]), MemoryStore(), model_loader=None)
        r1, r2 = eng.run({}), eng.run({})
        st = eng.status({})["n"]
    cw = [w for w in caught if issubclass(w.category, CacheWarning)]
    assert len(cw) == 1 and "uncacheable" in str(cw[0].message)
    assert (r1.outcomes["n"], r2.outcomes["n"]) == ("executed", "executed")
    assert r1.records["n"].key != r2.records["n"].key
    assert (
        r2.records["n"].uncacheable and "no loaded extension module" in r2.records["n"].uncacheable
    )
    assert st.state == "stale" and [x.kind for x in st.reasons] == ["uncacheable"]
    assert "no loaded extension module" in (st.reasons[0].detail or "")


@needs_cc
@pytest.mark.parametrize("kind", ["ctypes", "cffi"])
def test_b4_ctypes_and_cffi_functions_rebuilt_rerun(kind, tmp_path):
    if kind == "cffi":
        pytest.importorskip("cffi")
    lib = tmp_path / "lib"
    lib.mkdir()
    path = lib / H.plain_lib_name()
    H.build_plain_lib(lib, 1.0)
    if kind == "ctypes":
        imports = (
            f"import ctypes\nF = ctypes.CDLL({str(path)!r}).get\n"
            "F.restype = ctypes.c_double\nF.argtypes = []"
        )
        expr = "F()"
    else:
        imports = (
            "import cffi\nFFI = cffi.FFI()\nFFI.cdef('double get(void);')\n"
            f"LIB = FFI.dlopen({str(path)!r})"
        )
        expr = "LIB.get()"
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    H.node_module(nodes, f"b4{kind}", f"b4{kind}", imports, expr)
    got = _two([nodes], f"b4{kind}", tmp_path / "results", lambda: H.build_plain_lib(lib, 2.0))
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.parametrize(
    "case",
    ["method_type", "class_attribute", "partial", "partial_of_np_multiply"],
)
def test_b5_bound_and_partial_c_functions_rebuilt_rerun(case, tmp_path):
    imports = {
        "method_type": (
            "import amod, dataclasses, types\n@dataclasses.dataclass\nclass Holder:\n    k: int = 1\n"
            "M = types.MethodType(amod.g, Holder())"
        ),
        "class_attribute": "import amod\nclass C:\n    f = amod.f",
        "partial": "import amod, functools\nP = functools.partial(amod.f)",
        "partial_of_np_multiply": (
            "import amod, functools, numpy as np\nP = functools.partial(np.multiply, 1.0)\nG = amod.f"
        ),
    }[case]
    expr = {
        "method_type": "M()",
        "class_attribute": "C.f()",
        "partial": "P()",
        "partial_of_np_multiply": "float(P(G()))",
    }[case]
    assert _ext_two(tmp_path, f"b5{case[:4]}", expr, imports=imports) == [
        "executed 1.0",
        "executed 2.0",
    ]


@needs_cc
def test_b7_extension_rebuilt_between_import_and_first_use_documented(tmp_path):
    """graph.md "Still not covered": a binary rebuilt between its import and its first use.
    Pinned: the old code's result is stored under the *new* binary's key, so a later
    process running the new code is served it (graph.md says "the next process sees the new
    binary"; see the report, R6-5)."""
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H.build_c(ext, 1.0)
    H.node_module(nodes, "b7", "b7", "import amod", "amod.f()")
    pre = (
        "import amod, _verify_model_r6_helpers as H6\nfrom pathlib import Path\n"
        f"H6.build_c(Path({str(ext)!r}), 2.0)"
    )
    store = tmp_path / "results"
    first = H.run_node([nodes, ext], "b7", "N", store, pre)
    later = H.run_node([nodes, ext], "b7", "N", store)
    fresh_store = H.run_node([nodes, ext], "b7", "N", tmp_path / "other")
    assert (first, later, fresh_store) == ("executed 1.0", "cached 1.0", "executed 2.0")


# =========================================================================================
# F: R5-5, exact tags and NaN
# =========================================================================================
def _nan(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def _tkey(v: Any, tid: str) -> str:
    class N(AnalysisNode):
        type_id, version, produces = tid, "1", V.Val
        X = v

        def run(self, ctx):
            return V.Val(value=0.0)

    return _key(N)


class _F(float):
    pass


PAIRS = {
    "set vs frozenset": ({1, 2}, frozenset({1, 2})),
    "dict vs mappingproxy": ({"a": 1}, types.MappingProxyType({"a": 1})),
    "nan vs -nan": (math.nan, -math.nan),
    "[nan] vs [-nan]": ([math.nan], [-math.nan]),
    "{k: nan} vs {k: -nan}": ({"k": math.nan}, {"k": -math.nan}),
    "float-subclass nan vs -nan": (_F(math.nan), _F(-math.nan)),
    "tuple(set) vs tuple(frozenset)": (({1},), (frozenset({1}),)),
}


@pytest.mark.parametrize("name", list(PAIRS))
def test_f_exact_tags_give_distinct_keys(name):
    a, b = PAIRS[name]
    assert _tkey(a, "r6.fa") != _tkey(b, "r6.fa")


def _payload_node(bits: int) -> type[AnalysisNode]:
    class N(AnalysisNode):
        type_id, version, produces = "r6.fpay", "1", V.Val
        X = _nan(bits)

        def run(self, ctx):
            low = struct.unpack("<Q", struct.pack("<d", self.X))[0] & 0xFF
            return V.Val(value=float(low))  # a finite output that depends on the payload

    return N


def test_f_nan_payload_changes_a_finite_output():
    outs = [
        Engine(AnalysisGraph([NodeSpec("n", _payload_node(b))]), model_loader=None)
        .run({})
        .records["n"]
        .outputs["value"]
        for b in (0x7FF8000000000001, 0x7FF8000000000002)
    ]
    assert outs == [1.0, 2.0]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="R6-3: NaN payload")
def test_f_nan_payloads_that_change_an_output_get_distinct_keys():
    k1 = _key(_payload_node(0x7FF8000000000001))
    k2 = _key(_payload_node(0x7FF8000000000002))
    assert k1 != k2


def test_f_numpy_nan_payloads_are_distinct_control():
    import numpy as np

    a = np.array([_nan(0x7FF8000000000001)])
    b = np.array([_nan(0x7FF8000000000002)])
    assert _tkey(a, "r6.fnp") != _tkey(b, "r6.fnp")


# =========================================================================================
# I: key schema /6; /5 never served
# =========================================================================================
class _ReadsX(AnalysisNode):
    type_id, version, produces, reads = "r6.readsx", "1", V.Val, ("/value",)

    def run(self, ctx):
        return V.Val(value=ctx.read("/value"))


def test_i_schema_5_record_is_not_served_under_its_key_or_copied_to_the_6_key(
    tmp_path, monkeypatch
):
    root = tmp_path / "results"
    g = AnalysisGraph([NodeSpec("r", _ReadsX)])
    monkeypatch.setattr(engine_mod, "KEY_SCHEMA", "aeroforge.graph.key/5")
    k5 = Engine(g, ResultStore(root), model_loader=None).run({"value": 1.0}).records["r"].key
    monkeypatch.undo()
    assert engine_mod.KEY_SCHEMA == "aeroforge.graph.key/6"
    eng = Engine(g, ResultStore(root), model_loader=None)
    k6 = eng.compute_inputs({"value": 1.0})[0]["r"].key
    assert k6 != k5
    # copy the /5 record to the /6 key's file, editing only the envelope key text
    p5, p6 = root / k5[:2] / f"{k5}.json", root / k6[:2] / f"{k6}.json"
    p6.parent.mkdir(parents=True, exist_ok=True)
    p6.write_text(p5.read_text().replace(f'"key":"{k5}"', f'"key":"{k6}"', 1))
    with pytest.raises(CorruptResultError):
        eng.run({"value": 1.0})
    with pytest.raises(CorruptResultError):
        eng.result({"value": 1.0}, "r")
    with pytest.raises(CorruptResultError):
        eng.status({"value": 1.0})
    p6.unlink()
    r = eng.run({"value": 1.0})
    assert (r.outcomes["r"], r.records["r"].key) == ("executed", k6)


__all__ = ["dataclasses", "functools"]
