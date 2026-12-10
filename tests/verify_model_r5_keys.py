"""Round-5 re-check: cache keys after fix round 4 and O-R4-d (key schema ``/5``).

Expectations, fixed in writing before the first run (report, "Round-5 re-check", K/P/T/V):
a node whose behaviour changes between two key computations (in process, or an edit between
two processes sharing a persistent ``ResultStore``) is ``executed``, never ``cached``, unless
``docs/modules/graph.md`` lists the route under "Still not covered — bump ``version``".
All checks are exact (outcome strings, key equality, output values).
A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report).
"""

from __future__ import annotations

import enum
import functools
import importlib
import math
import struct
import sys
import types
from pathlib import Path
from typing import Any, Generic, TypeVar

import _verify_graph_nodes as V
import _verify_model_r5_keys as H
import numpy as np
import pytest
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, MemoryStore, NodeSpec
from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H.have_cc(), reason="no C compiler (cc) on PATH")

NODE_TEMPLATE = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
{imports}

class N(AnalysisNode):
    type_id, version, produces = "r5.{tid}", "1", V.Val
{body}
    def run(self, ctx):
        return V.Val(value={expr})
"""


def _node_module(d: Path, name: str, tid: str, imports: str, expr: str, body: str = "") -> None:
    (d / f"{name}.py").write_text(
        NODE_TEMPLATE.format(imports=imports, tid=tid, expr=expr, body=body)
    )


def _two_processes(paths: list[Path], modname: str, store: Path, edit: Any) -> list[str]:
    first = H.run_in_process(paths, modname, "N", store)
    edit()
    return [first, H.run_in_process(paths, modname, "N", store)]


def _key(node: type[AnalysisNode]) -> str:
    return (
        Engine(AnalysisGraph([NodeSpec("n", node)]), model_loader=None)
        .compute_inputs({})[0]["n"]
        .key
    )


def _rerun_after(node: type[AnalysisNode], change: Any) -> tuple[float, float, str]:
    st = MemoryStore()
    eng = Engine(AnalysisGraph([NodeSpec("n", node)]), st, model_loader=None)
    r1 = eng.run({})
    change()
    r2 = eng.run({})
    return r1.records["n"].outputs["value"], r2.records["n"].outputs["value"], r2.outcomes["n"]


@pytest.fixture
def importable(tmp_path, monkeypatch):
    d = tmp_path / "imp"
    d.mkdir()
    monkeypatch.syspath_prepend(str(d))
    before = set(sys.modules)
    yield d
    for m in set(sys.modules) - before:
        del sys.modules[m]


# =========================================================================================
# K1 / K6: PEP 660 editable install (RECORD lists only the .pth), .pth-added path
# =========================================================================================
def test_k1_pep660_editable_install_is_project_code(tmp_path):
    site = tmp_path / "site"
    proj = tmp_path / "proj"
    (proj / "edpkg").mkdir(parents=True)
    site.mkdir()
    (proj / "edpkg" / "__init__.py").write_text("")
    (proj / "edpkg" / "util.py").write_text("def k():\n    return 1.0\n")
    (proj / "edpkg" / "core.py").write_text(
        "from edpkg import util\n\nclass Helper:\n    def get(self):\n        return util.k()\n"
    )
    di = site / "edpkg-0.1.dist-info"
    di.mkdir()
    (di / "METADATA").write_text("Metadata-Version: 2.1\nName: edpkg\nVersion: 0.1\n")
    (site / "_edpkg.pth").write_text(str(proj) + "\n")
    (di / "RECORD").write_text(
        "_edpkg.pth,,\nedpkg-0.1.dist-info/METADATA,,\nedpkg-0.1.dist-info/RECORD,,\n"
    )
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    _node_module(nodes, "k1nodes", "k1", "from edpkg.core import Helper", "Helper().get()")
    util = proj / "edpkg" / "util.py"
    got = _two_processes(
        [nodes, site, proj],
        "k1nodes",
        tmp_path / "results",
        lambda: util.write_text("def k():\n    return 2.0\n"),
    )
    assert got == ["executed 1.0", "executed 2.0"]


# =========================================================================================
# K2: legacy ``setup.py develop`` layout: <pkg>.egg-info with SOURCES.txt and no RECORD
# =========================================================================================
def _legacy_develop(root: Path) -> Path:
    """A flat-layout project after ``python setup.py develop`` / ``egg_info`` (the egg-info
    directory lies next to the package; ``SOURCES.txt`` lists the package files)."""
    pkg = root / "legpkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "util.py").write_text("def k():\n    return 1.0\n")
    (pkg / "core.py").write_text(
        "from legpkg import util\n\nclass Helper:\n    def get(self):\n        return util.k()\n"
    )
    egg = root / "legpkg.egg-info"
    egg.mkdir()
    (egg / "PKG-INFO").write_text("Metadata-Version: 2.1\nName: legpkg\nVersion: 0.1\n")
    (egg / "top_level.txt").write_text("legpkg\n")
    (egg / "SOURCES.txt").write_text(
        "legpkg/__init__.py\nlegpkg/core.py\nlegpkg/util.py\nlegpkg.egg-info/PKG-INFO\n"
        "legpkg.egg-info/SOURCES.txt\nlegpkg.egg-info/top_level.txt\n"
    )
    return pkg


def test_k2_origin_of_a_legacy_develop_install_evidence(importable):
    """Evidence for K2: the module's origin is a distribution identity (so its classes are
    keyed by origin, not hashed by content), with ``record`` None."""
    _legacy_develop(importable)
    importlib.import_module("legpkg.core")
    origin = node_mod._module_origin("legpkg.core")
    assert origin is not None and origin["dist"] == "legpkg" and origin["record"] is None


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-1: a legacy develop/egg-info install (SOURCES.txt, no RECORD) is keyed by "
    "origin, so an edit of a sibling module between processes serves the stale result",
)
def test_k2_legacy_develop_install_edited_between_processes_reruns(tmp_path):
    proj = tmp_path / "proj"
    pkg = _legacy_develop(proj)
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    _node_module(nodes, "k2nodes", "k2", "from legpkg.core import Helper", "Helper().get()")
    got = _two_processes(
        [nodes, proj],
        "k2nodes",
        tmp_path / "results",
        lambda: (pkg / "util.py").write_text("def k():\n    return 2.0\n"),
    )
    assert got == ["executed 1.0", "executed 2.0"]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-1: a project class under a legacy develop install is keyed by origin, so "
    "replacing its method at run time is served the stale result",
)
def test_k2_legacy_develop_install_patched_at_run_time_reruns(importable):
    _legacy_develop(importable)
    core = importlib.import_module("legpkg.core")

    class N(AnalysisNode):
        type_id, version, produces = "r5.k2rt", "1", V.Val

        def run(self, ctx):
            return V.Val(value=core.Helper().get())

    def patch():
        core.Helper.get = lambda self: 2.0

    assert _rerun_after(N, patch) == (1.0, 2.0, "executed")


# =========================================================================================
# K3: namespace packages
# =========================================================================================
def test_k3_namespace_package_is_project_code(tmp_path):
    proj = tmp_path / "proj"
    (proj / "nspkg").mkdir(parents=True)  # no __init__.py: a namespace package
    (proj / "nspkg" / "sub.py").write_text(
        "class Helper:\n    def get(self):\n        return 1.0\n"
    )
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    _node_module(
        nodes,
        "k3nodes",
        "k3",
        "import nspkg.sub\nimport nspkg",
        "self.pkg.sub.Helper().get()",
        body="    pkg = nspkg\n",
    )
    sub = proj / "nspkg" / "sub.py"
    got = _two_processes(
        [nodes, proj],
        "k3nodes",
        tmp_path / "results",
        lambda: sub.write_text("class Helper:\n    def get(self):\n        return 2.0\n"),
    )
    assert got == ["executed 1.0", "executed 2.0"]


# =========================================================================================
# K4 / K5: C extensions (project-built; installed in a --target directory with RECORD)
# =========================================================================================
def _k4(tmp_path: Path, expr: str, tid: str) -> list[str]:
    ext = tmp_path / "ext"
    ext.mkdir()
    H.build_extension(ext, "projext", 1.0)
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    _node_module(nodes, f"k4{tid}", f"k4{tid}", "import projext", expr)
    return _two_processes(
        [nodes, ext],
        f"k4{tid}",
        tmp_path / "results",
        lambda: H.build_extension(ext, "projext", 2.0),
    )


@needs_cc
def test_k4_project_c_extension_static_type_rebuilt_reruns(tmp_path):
    assert _k4(tmp_path, "projext.SGain().get()", "s") == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-2: a heap type of a project C extension (PyType_FromSpec, as PyO3/nanobind/"
    "pybind11 make) lacks Py_TPFLAGS_IMMUTABLETYPE and is walked by method names, not keyed "
    "by its binary, so a rebuild serves the stale result",
)
def test_k4_project_c_extension_heap_type_rebuilt_reruns(tmp_path):
    assert _k4(tmp_path, "projext.HGain().get()", "h") == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-2: a module-level C function of a project extension is identified by its "
    "qualified name only, so a rebuild serves the stale result",
)
def test_k4_project_c_extension_function_rebuilt_reruns(tmp_path):
    assert _k4(tmp_path, "projext.factor()", "f") == ["executed 1.0", "executed 2.0"]


def _installed_ext(target: Path, version: str, value: float) -> None:
    import base64
    import hashlib

    so = H.build_extension(target, "instext", value)
    for old in target.glob("instext-*.dist-info"):
        for f in old.iterdir():
            f.unlink()
        old.rmdir()
    di = target / f"instext-{version}.dist-info"
    di.mkdir()
    (di / "METADATA").write_text(f"Metadata-Version: 2.1\nName: instext\nVersion: {version}\n")
    digest = base64.urlsafe_b64encode(hashlib.sha256(so.read_bytes()).digest()).rstrip(b"=")
    (di / "RECORD").write_text(
        f"{so.name},sha256={digest.decode()},{so.stat().st_size}\n"
        f"instext-{version}.dist-info/METADATA,,\ninstext-{version}.dist-info/RECORD,,\n"
    )


def _k5(tmp_path: Path, expr: str, tid: str) -> list[str]:
    target = tmp_path / "target"
    target.mkdir()
    _installed_ext(target, "1.0", 1.0)
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    _node_module(nodes, f"k5{tid}", f"k5{tid}", "import instext", expr)
    return _two_processes(
        [nodes, target],
        f"k5{tid}",
        tmp_path / "results",
        lambda: _installed_ext(target, "2.0", 2.0),
    )


@needs_cc
def test_k5_installed_c_extension_static_type_upgraded_reruns(tmp_path):
    assert _k5(tmp_path, "instext.SGain().get()", "s") == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-2: a C function of an installed distribution is identified by its qualified "
    "name only (no origin), so upgrading the distribution serves the stale result",
)
def test_k5_installed_c_extension_function_upgraded_reruns(tmp_path):
    assert _k5(tmp_path, "instext.factor()", "f") == ["executed 1.0", "executed 2.0"]


# =========================================================================================
# K7-K10: run-time changes in other project modules (in process)
# =========================================================================================
def test_k7_run_time_changes_in_other_project_modules_rerun(importable):
    (importable / "k7a.py").write_text(
        "class Base:\n"
        "    def __init_subclass__(cls, **kw):\n"
        "        super().__init_subclass__(**kw)\n"
        "        cls.hooked = lambda self: cls.K\n"
        "class Sub(Base):\n"
        "    K = 1.0\n"
        "class Meta(type):\n"
        "    def __new__(m, name, bases, ns):\n"
        "        ns.setdefault('injected', 1.0)\n"
        "        return super().__new__(m, name, bases, ns)\n"
        "class WithMeta(metaclass=Meta):\n"
        "    pass\n"
        "Built = type('Built', (), {'get': lambda self: 1.0})\n"
        "class Plain:\n"
        "    def get(self):\n"
        "        return 1.0\n"
    )
    (importable / "k7b.py").write_text(
        "import k7a\n\ndef patch():\n    k7a.Plain.get = lambda self: 2.0\n"
    )
    a = importlib.import_module("k7a")
    b = importlib.import_module("k7b")

    def node(tid: str, f: Any) -> type[AnalysisNode]:
        class N(AnalysisNode):
            type_id, version, produces = f"r5.k7{tid}", "1", V.Val

            def run(self, ctx):
                return V.Val(value=f())

        return N

    cases = {
        "patched from a third module": (node("p", lambda: a.Plain().get()), b.patch),
        "__init_subclass__ hook value": (
            node("h", lambda: a.Sub().hooked()),
            lambda: setattr(a.Sub, "K", 2.0),
        ),
        "metaclass-injected attribute": (
            node("m", lambda: a.WithMeta.injected),
            lambda: setattr(a.WithMeta, "injected", 2.0),
        ),
        "type()-built class method": (
            node("t", lambda: a.Built().get()),
            lambda: setattr(a.Built, "get", lambda self: 2.0),
        ),
    }
    got = {k: _rerun_after(n, c) for k, (n, c) in cases.items()}
    assert got == dict.fromkeys(cases, (1.0, 2.0, "executed"))


def test_k8_reload_after_an_edit_reruns(importable):
    (importable / "k8m.py").write_text("class Helper:\n    def get(self):\n        return 1.0\n")
    import k8m  # noqa: F401  (imported so that it is in sys.modules)

    class N(AnalysisNode):
        type_id, version, produces = "r5.k8", "1", V.Val

        def run(self, ctx):
            return V.Val(value=sys.modules["k8m"].Helper().get())

    # reached through sys.modules: dynamic (documented as not covered) -- so reach it
    # through a module global instead, rebinding after the reload as user code does
    class M(AnalysisNode):
        type_id, version, produces = "r5.k8g", "1", V.Val
        mod = sys.modules["k8m"]

        def run(self, ctx):
            return V.Val(value=self.mod.Helper().get())

    def edit_and_reload():
        # a different length and no __pycache__: a same-second, same-size rewrite would let
        # the import system reuse the stale .pyc (its check is mtime + size)
        import shutil

        shutil.rmtree(importable / "__pycache__", ignore_errors=True)
        (importable / "k8m.py").write_text(
            "class Helper:\n    def get(self):\n        return 2.0  # edited\n"
        )
        importlib.reload(sys.modules["k8m"])

    assert _rerun_after(M, edit_and_reload) == (1.0, 2.0, "executed")


def test_k9_functools_cache_helper_constant_changes_rerun(importable):
    (importable / "k9m.py").write_text(
        "import functools\n"
        "K = 1.0\n"
        "@functools.cache\n"
        "def k():\n    return K\n"
        "class Helper:\n    def get(self):\n        return k()\n"
    )
    m = importlib.import_module("k9m")

    class N(AnalysisNode):
        type_id, version, produces = "r5.k9", "1", V.Val

        def run(self, ctx):
            return V.Val(value=m.Helper().get())

    def change():
        m.K = 2.0
        m.k.cache_clear()

    assert _rerun_after(N, change) == (1.0, 2.0, "executed")


K10_MODELS = """
from typing import Annotated
from pydantic import BaseModel, field_validator
from aeroforge.model.quantity import Q
M_PER_FT = 0.3

class Feet(BaseModel):
    value: Annotated[float, Q("m")]

    @field_validator("value")
    @classmethod
    def ft_to_m(cls, v):
        return v * M_PER_FT
"""


def test_k10_validator_module_constant_changed_at_run_time_reruns(importable):
    (importable / "k10m.py").write_text(K10_MODELS)
    m = importlib.import_module("k10m")

    class N(AnalysisNode):
        type_id, version, produces = "r5.k10", "1", m.Feet

        def run(self, ctx):
            return {"value": 10.0}

    st = MemoryStore()
    eng = Engine(AnalysisGraph([NodeSpec("n", N)]), st, model_loader=None)
    r1 = eng.run({})
    m.M_PER_FT = 0.3048
    r2 = eng.run({})
    assert (r1.records["n"].outputs["value"], r2.outcomes["n"]) == (3.0, "executed")
    assert r2.records["n"].outputs["value"] == 10.0 * 0.3048


def test_k10_validator_module_constant_edited_between_processes_reruns(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "k10p.py").write_text(K10_MODELS)
    (proj / "k10n.py").write_text(
        "import k10p\nfrom aeroforge.graph import AnalysisNode\n"
        "class N(AnalysisNode):\n"
        "    type_id, version, produces = 'r5.k10p', '1', k10p.Feet\n"
        "    def run(self, ctx):\n        return {'value': 10.0}\n"
    )
    got = _two_processes(
        [proj],
        "k10n",
        tmp_path / "results",
        lambda: (proj / "k10p.py").write_text(K10_MODELS.replace("0.3\n", "0.3048\n")),
    )
    assert got == ["executed 3.0", f"executed {10.0 * 0.3048!r}"]


# =========================================================================================
# P: R4-2 -- pydantic and enum classes (in process; each pair differs in one item only)
# =========================================================================================
T = TypeVar("T")


def _pkeys(make: Any) -> tuple[str, str]:
    def node(model: type[BaseModel], tid: str) -> type[AnalysisNode]:
        class N(AnalysisNode):
            type_id, version, produces = "r5.p", "1", V.Val
            helper = model

            def run(self, ctx):
                return V.Val(value=1.0)

        return N

    return _key(node(make(1), "a")), _key(node(make(2), "b"))


def _p_cases() -> dict[str, Any]:
    def validator(k):
        class M(BaseModel):
            x: float

            @field_validator("x")
            @classmethod
            def v(cls, x):
                return x * k

        return M

    def model_val(k):
        class M(BaseModel):
            x: float

            @model_validator(mode="after")
            def v(self):
                object.__setattr__(self, "x", self.x * k)
                return self

        return M

    def serializer(k):
        class M(BaseModel):
            x: float

            @field_serializer("x")
            def s(self, x):
                return x * k

        return M

    def factory(k):
        class M(BaseModel):
            x: list[float] = Field(default_factory=lambda: [float(k)])

        return M

    def computed(k):
        class M(BaseModel):
            x: float

            @computed_field
            @property
            def y(self) -> float:
                return self.x * k

        return M

    def config_strip(k):
        class M(BaseModel):
            model_config = ConfigDict(str_strip_whitespace=k == 1)
            s: str

        return M

    def config_inf(k):
        class M(BaseModel):
            model_config = ConfigDict(ser_json_inf_nan="null" if k == 1 else "constants")
            x: float

        return M

    def config_frozen(k):
        class M(BaseModel):
            model_config = ConfigDict(frozen=k == 1)
            x: float

        return M

    def config_assign(k):
        class M(BaseModel):
            model_config = ConfigDict(validate_assignment=k == 1)
            x: float

        return M

    class G(BaseModel, Generic[T]):
        x: T

    def generic_param(k):
        return G[int] if k == 1 else G[float]

    def generic_inner_validator(k):
        class Inner(BaseModel):
            x: float

            @field_validator("x")
            @classmethod
            def v(cls, x):
                return x * k

        return G[Inner]

    def enum_method(k):
        class E(enum.Enum):
            A = 1

            def f(self):
                return k

        return E

    def enum_missing(k):
        class E(enum.Enum):
            A = 1

            @classmethod
            def _missing_(cls, value):
                return cls.A if k == 1 else None

        return E

    return {
        "field_validator body": validator,
        "model_validator body": model_val,
        "field_serializer body": serializer,
        "default_factory": factory,
        "computed_field body": computed,
        "model_config str_strip_whitespace": config_strip,
        "model_config ser_json_inf_nan": config_inf,
        "model_config frozen": config_frozen,
        "model_config validate_assignment": config_assign,
        "generic parameter": generic_param,
        "generic type-parameter validator": generic_inner_validator,
        "enum method": enum_method,
        "enum _missing_": enum_missing,
    }


def test_p_pydantic_and_enum_items_change_the_key():
    shared = {name: a == b for name, (a, b) in ((n, _pkeys(f)) for n, f in _p_cases().items())}
    assert shared == dict.fromkeys(shared, False)


# =========================================================================================
# T: R4-3 -- exact-type tagging
# =========================================================================================
class _I(int):
    pass


class _F(float):
    pass


class _S(str):
    pass


class _Tu(tuple):
    pass


class _L(list):
    pass


class _D(dict):
    pass


class _F64(np.float64):
    pass


class _Arr(np.ndarray):
    pass


def _nan(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def _tkey(v: Any, tid: str) -> str:
    class N(AnalysisNode):
        type_id, version, produces = "r5.t", "1", V.Val
        c = v

        def run(self, ctx):
            return V.Val(value=1.0)

    return _key(N)


T_PAIRS: dict[str, tuple[Any, Any]] = {
    "int subclass": (1, _I(1)),
    "float subclass": (1.5, _F(1.5)),
    "str subclass": ("a", _S("a")),
    "tuple subclass": ((1,), _Tu((1,))),
    "list subclass": ([1], _L([1])),
    "dict subclass": ({"a": 1}, _D(a=1)),
    "numpy float64 subclass": (np.float64(1.5), _F64(1.5)),
    "ndarray subclass": (np.zeros(2), np.zeros(2).view(_Arr)),
    "dict insertion order": ({"a": 1, "b": 2}, {"b": 2, "a": 1}),
    "0.0 vs -0.0": (0.0, -0.0),
    "0.0 vs -0.0 in a list": ([0.0], [-0.0]),
    "int 1 vs float 1.0": (1, 1.0),
}
#: pairs whose values behave differently but whose tag the contract does not spell out
T_PAIRS_EXACT_TYPE: dict[str, tuple[Any, Any]] = {
    "set vs frozenset": ({1, 2}, frozenset({1, 2})),
    "dict vs mappingproxy": ({"a": 1}, types.MappingProxyType({"a": 1})),
    "nan vs -nan": (math.nan, -math.nan),
    "NaN payloads": (_nan(0x7FF8000000000001), _nan(0x7FF8000000000002)),
}


def test_t_exact_type_pairs_get_different_keys():
    shared = {n: _tkey(a, "a") == _tkey(b, "b") for n, (a, b) in T_PAIRS.items()}
    assert shared == dict.fromkeys(shared, False)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R5-5: set and frozenset share the tag 'set', dict and mappingproxy share "
    "'dict', and nan and -nan share 'nan' (float.hex drops the sign of a NaN); graph.md "
    "says data is hashed by value and exact type",
)
def test_t_set_frozenset_mappingproxy_and_nan_sign_are_tagged_exactly():
    shared = {
        n: _tkey(a, "a") == _tkey(b, "b")
        for n, (a, b) in T_PAIRS_EXACT_TYPE.items()
        if n != "NaN payloads"
    }
    assert shared == dict.fromkeys(shared, False)


def test_t_behaviour_of_the_shared_pairs():
    """What the shared tags lose: a frozenset is hashable (usable as a dict key) and a set is
    not; a mappingproxy is read-only. NaN payloads share a key (``float.hex`` prints 'nan')
    although ``struct.pack`` tells them apart: an observation, no ordinary node output
    depends on a NaN payload, and a NaN output is rejected by the engine anyway."""
    s, fs = T_PAIRS_EXACT_TYPE["set vs frozenset"]
    assert {fs: 1}[fs] == 1
    with pytest.raises(TypeError):
        {s: 1}  # noqa: B018
    n, mn = T_PAIRS_EXACT_TYPE["nan vs -nan"]
    assert math.copysign(1.0, n) != math.copysign(1.0, mn)
    a, b = T_PAIRS_EXACT_TYPE["NaN payloads"]
    assert struct.pack("<d", a) != struct.pack("<d", b)
    assert _tkey(a, "a") == _tkey(b, "b")


def test_t_sign_of_zero_changes_outputs():
    """Why 0.0 vs -0.0 must not share a key: ``atan2`` and ``copysign`` tell them apart."""
    assert math.atan2(0.0, -1.0) != math.atan2(-0.0, -1.0)


def test_t_control_equal_values_share_a_key():
    """Control: two classes built by ``_tkey`` from equal values share a key (same
    qualname), so the pairs above differ by value and type, not by construction."""
    assert _tkey(1.5, "a") == _tkey(1.5, "b")


__all__ = ["functools"]
