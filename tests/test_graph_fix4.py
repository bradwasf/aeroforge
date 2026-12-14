"""Fix round 4 regression tests for the cache key (schema ``aeroforge.graph.key/4``).

R4-1  classes and modules reached in other modules are hashed by content (project code) or
      by origin (stdlib: interpreter version; installed distributions: name, version,
      ``RECORD`` hash and the module file's digest; AeroForge: its package-tree digest).
R4-2  enum and pydantic classes include methods, validators, serializers, default factories,
      computed fields, private attributes and nested models.
R4-3  values are tagged by exact type; subclasses of builtins and ``numpy.ndarray`` carry their
      class and state; dicts keep insertion order.

All checks are exact (key equality or inequality, outcome strings); no tolerance applies.
"""

from __future__ import annotations

import collections
import enum
import importlib
import os
import subprocess
import sys
from pathlib import Path
from typing import Annotated, Any, ClassVar, NamedTuple

import _verify_graph_nodes as V
import numpy as np
import pytest
from pydantic import BaseModel, Field, PrivateAttr, computed_field, field_validator

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, MemoryStore, NodeSpec
from aeroforge.graph import node as node_mod
from aeroforge.graph.engine import explain
from aeroforge.model.quantity import Q
from aeroforge.project import ResultStore

HERE = Path(__file__).parent


def _key(node: type[AnalysisNode]) -> str:
    return (
        Engine(AnalysisGraph([NodeSpec("n", node)]), model_loader=None)
        .compute_inputs({})[0]["n"]
        .key
    )


def _impl(node: type[AnalysisNode]) -> dict[str, Any]:
    return node_mod.implementation_identity(node)


def _holding(value: Any, tid: str = "fix4.hold") -> type[AnalysisNode]:
    class N(AnalysisNode):
        type_id, version, produces = tid, "1", V.Val
        data: ClassVar[Any] = value

        def run(self, ctx):
            return V.Val(value=1.0)

    return N


@pytest.fixture
def importable(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for m in [m for m in sys.modules if m.startswith("fix4")]:
        del sys.modules[m]


# --- R4-1: origins ------------------------------------------------------------------------
def test_origins_of_stdlib_platform_distribution_and_project_code():
    py = node_mod._module_origin("collections")
    assert py == {"python": node_mod._python_identity()}
    assert node_mod._module_origin("builtins") == py
    plat = node_mod._module_origin("aeroforge.graph.node")
    assert plat == node_mod._platform_identity() and plat["platform"] == "aeroforge"
    dist = node_mod._module_origin("numpy")
    assert dist is not None
    assert (dist["dist"], dist["version"]) == ("numpy", np.__version__)
    assert len(dist["record"]) == 64 and len(dist["file"]) == 64
    assert node_mod._module_origin("_verify_graph_nodes") is None  # project code
    assert node_mod._class_origin(collections.OrderedDict) == py
    assert node_mod._class_origin(np.ma.MaskedArray)["dist"] == "numpy"
    assert node_mod._class_origin(V.Val) is None


def test_exec_class_claiming_a_stdlib_module_is_hashed_by_content():
    """A class made by ``exec`` with no ``__name__`` reports ``__module__ == "builtins"``; it is
    not what ``builtins`` exposes, so it must not be identified by the interpreter version."""

    def make(k: float) -> type:
        ns: dict[str, Any] = {}
        exec(f"class Helper:\n    def get(self):\n        return {k}\n", ns)
        assert ns["Helper"].__module__ == "builtins"
        return ns["Helper"]

    assert node_mod._class_origin(make(1.0)) is None

    def node(helper: type) -> type[AnalysisNode]:
        class N(AnalysisNode):
            type_id, version, produces = "fix4.exec_class", "1", V.Val
            h = helper

            def run(self, ctx):
                return V.Val(value=self.h().get())

        return N

    assert _key(node(make(1.0))) != _key(node(make(2.0)))


def _record_hash(path: Path) -> str:
    import base64
    import hashlib

    digest = hashlib.sha256(path.read_bytes()).digest()
    return "sha256=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _dist_layout(site: Path, version: str, body: str, *, hashed: bool = True) -> None:
    """A minimal installed distribution ``fix4dist`` in ``site`` (wheel layout). Its
    ``RECORD`` lists the module with its hash, as pip and uv write it (``hashed=False``:
    listed without a hash)."""
    pkg = site / "fix4dist"
    pkg.mkdir(exist_ok=True)
    init = pkg / "__init__.py"
    init.write_text(body)
    info = site / f"fix4dist-{version}.dist-info"
    for old in site.glob("fix4dist-*.dist-info"):
        for f in old.iterdir():
            f.unlink()
        old.rmdir()
    info.mkdir()
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: fix4dist\nVersion: {version}\n")
    h = _record_hash(init) if hashed else ""
    (info / "RECORD").write_text(
        f"fix4dist/__init__.py,{h},\nfix4dist-{version}.dist-info/METADATA,,\n"
        f"fix4dist-{version}.dist-info/RECORD,,\n"
    )


def _clear_origin_caches() -> None:
    node_mod._site_dirs.cache_clear()
    node_mod._dist_dir_cache.clear()
    node_mod._dist_meta_cache.clear()
    node_mod._origin_cache.clear()
    node_mod._module_digest_cache.clear()
    node_mod._file_cache.clear()
    node_mod._record_index_cache.clear()
    node_mod._definer_cache.clear()
    node_mod._identity_cache.clear()
    node_mod._links_cache.clear()
    node_mod._lib_info_cache.clear()
    node_mod._project_ext_cache.clear()  # derived from origins (round 8)
    node_mod._soname_cache.clear()


@pytest.fixture(autouse=True)
def _isolated_origin_caches():
    """Tests below patch the origin machinery; no cached origin may leak into other tests."""
    _clear_origin_caches()
    yield
    _clear_origin_caches()


def _fresh_process_caches() -> None:
    """What a restart does: forget every per-process origin cache and re-import. The fake
    installation lies outside the site directories, on sys.path (like ``pip --target``):
    it is recognised through its ``RECORD``."""
    _clear_origin_caches()
    sys.modules.pop("fix4dist", None)
    importlib.invalidate_caches()


def _dist_node() -> type[AnalysisNode]:
    import fix4dist

    class N(AnalysisNode):
        type_id, version, produces = "fix4.dist", "1", V.Val

        def run(self, ctx):
            return V.Val(value=fix4dist.Model().compute())

    return N


def test_installed_distribution_classes_are_keyed_by_version_record_and_file(tmp_path, monkeypatch):
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.syspath_prepend(str(site))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    src = "class Model:\n    def compute(self):\n        return {}\n"
    keys = []
    for version, value in [("1.0", 1.0), ("1.0", 1.0), ("2.0", 1.0), ("2.0", 2.0)]:
        _dist_layout(site, version, src.format(value))
        _fresh_process_caches()
        n = _dist_node()
        ident = node_mod._class_origin(sys.modules["fix4dist"].Model)
        assert ident is not None and ident["dist"] == "fix4dist" and ident["version"] == version
        assert node_mod.implementation_identity(n)["code"] is not None
        keys.append(_key(n))
    # same install: same key; an upgrade changes it; a rebuild of the file changes it
    assert keys[0] == keys[1] and len({keys[1], keys[2], keys[3]}) == 3
    # a hand edit after installation (the RECORD hash no longer matches) makes the module
    # project code, hashed by content (R5-1); so does a RECORD entry without a hash
    init = site / "fix4dist" / "__init__.py"
    init.write_text(src.format(4.0))
    _fresh_process_caches()
    n = _dist_node()
    assert node_mod._class_origin(sys.modules["fix4dist"].Model) is None
    assert _key(n) not in keys
    _dist_layout(site, "2.0", src.format(2.0), hashed=False)
    _fresh_process_caches()
    n = _dist_node()
    assert node_mod._class_origin(sys.modules["fix4dist"].Model) is None
    # documented: run-time patching of an installed class is not seen (keyed by origin)
    _dist_layout(site, "2.0", src.format(2.0))
    _fresh_process_caches()
    n = _dist_node()
    k = _key(n)
    monkeypatch.setattr(sys.modules["fix4dist"].Model, "compute", lambda self: 3.0)
    assert _key(n) == k
    sys.modules.pop("fix4dist", None)


def test_stdlib_and_platform_identities_enter_the_key(monkeypatch):
    class UsesStdlib(AnalysisNode):
        type_id, version, produces = "fix4.stdlib", "1", V.Val
        d = collections.OrderedDict

        def run(self, ctx):
            return V.Val(value=float(len(self.d())))

    class UsesPlatform(AnalysisNode):
        type_id, version, produces = "fix4.platform", "1", V.Val
        h = AnalysisGraph

        def run(self, ctx):
            return V.Val(value=1.0)

    k1, k2 = _key(UsesStdlib), _key(UsesPlatform)
    monkeypatch.setattr(node_mod, "_python_identity", lambda: "cpython-9.9.9-final0")
    node_mod._origin_cache.clear()
    node_mod._identity_cache.clear()  # per-object compiled-code identities (round 7)
    assert _key(UsesStdlib) != k1
    plat = dict(node_mod._platform_identity())
    monkeypatch.setattr(node_mod, "_platform_identity", lambda: {**plat, "tree": "0" * 64})
    node_mod._origin_cache.clear()
    assert _key(UsesPlatform) != k2
    node_mod._origin_cache.clear()


def test_platform_classes_do_not_make_nodes_uncacheable():
    """AeroForge's internals hold registries (e.g. the type-id owner table) that change as
    classes are created; reaching them by value would make keys non-deterministic. They are
    identified by the platform digest instead."""

    class UsesFramework(AnalysisNode):
        type_id, version, produces = "fix4.framework", "1", V.Val

        def run(self, ctx):
            return V.Val(value=float(issubclass(type(self), AnalysisNode)))

    k = _key(UsesFramework)
    assert _impl(UsesFramework)["code"] is not None

    class Another(AnalysisNode):  # adds an entry to the registry
        type_id, version, produces = "fix4.another", "1", V.Val

    assert _key(UsesFramework) == k


def test_other_module_class_reached_through_a_chain_is_hashed_by_content(importable):
    (importable / "fix4help.py").write_text(
        "LIMIT = 1.0\n\n"
        "class Model:\n"
        "    def compute(self):\n"
        "        return helper()\n\n"
        "def helper():\n"
        "    return LIMIT\n"
    )
    h = importlib.import_module("fix4help")

    class N(AnalysisNode):
        type_id, version, produces = "fix4.chain", "1", V.Val

        def run(self, ctx):
            return V.Val(value=h.Model().compute())

    st = MemoryStore()
    eng = Engine(AnalysisGraph([NodeSpec("n", N)]), st, model_loader=None)
    assert eng.run({}).outcomes["n"] == "executed"
    assert eng.run({}).outcomes["n"] == "cached"
    h.LIMIT = 2.0  # a global of the module, reached through the class's method
    r = eng.run({})
    assert (r.outcomes["n"], r.records["n"].outputs["value"]) == ("executed", 2.0)


# --- R4-2: enum and pydantic classes --------------------------------------------------------
def test_enum_member_state_and_custom_hooks_enter_the_key():
    def make(mass: float, missing: float) -> type:
        class Kind(enum.Enum):
            A = ("a", mass)

            def __init__(self, code, m):
                self.m = m

            @classmethod
            def _missing_(cls, value):
                return missing

        return Kind

    def node(kind: type) -> type[AnalysisNode]:
        return _holding(kind, "fix4.enum_state")

    base = _key(node(make(1.0, 0.0)))
    assert base == _key(node(make(1.0, 0.0)))
    assert base != _key(node(make(2.0, 0.0)))  # per-member state set in __init__
    assert base != _key(node(make(1.0, 1.0)))  # _missing_ hook


def test_int_enum_member_is_not_the_int():
    class Level(enum.IntEnum):
        ONE = 1

    assert _key(_holding(1, "fix4.intenum")) != _key(_holding(Level.ONE, "fix4.intenum"))


def _model_variant(**kw: Any) -> type[BaseModel]:
    factor = kw.get("factor", 0.3)
    default = kw.get("default", 1.0)
    dbl = kw.get("dbl", 2.0)
    private = kw.get("private", 0.0)
    nested = kw.get("nested", 1.0)

    class Inner(BaseModel):
        z: Annotated[float, Q("m")] = 0.0

        @field_validator("z")
        @classmethod
        def scale(cls, v):
            return v * nested

    class Out(BaseModel):
        value: Annotated[float, Q("m")] = Field(default_factory=lambda: default)
        inner: Inner | None = None
        _cache: float = PrivateAttr(default=private)

        @field_validator("value")
        @classmethod
        def ft_to_m(cls, v):
            return v * factor

        @computed_field
        @property
        def twice(self) -> Annotated[float, Q("m")]:
            return self.value * dbl

    return Out


@pytest.mark.parametrize("change", ["factor", "default", "dbl", "private", "nested"])
def test_pydantic_output_model_behaviour_enters_the_key(change):
    def node(model: type[BaseModel]) -> type[AnalysisNode]:
        class N(AnalysisNode):
            type_id, version, produces = "fix4.pyd", "1", model

            def run(self, ctx):
                return {"value": 1.0}

        return N

    base = _key(node(_model_variant()))
    assert base == _key(node(_model_variant()))
    assert base != _key(node(_model_variant(**{change: 7.0})))


def test_pydantic_keys_are_identical_across_processes():
    """The core schema carries ``ref`` strings with object addresses; they are stripped."""
    code = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "import test_graph_fix4 as T\n"
        "from aeroforge.graph import AnalysisNode\n"
        "class N(AnalysisNode):\n"
        "    type_id = 'fix4.proc'; version = '1'; produces = T._model_variant()\n"
        "    def run(self, ctx):\n"
        "        return {'value': 1.0}\n"
        "print(T._key(N))\n"
    )
    outs = {
        subprocess.run(
            [sys.executable, "-c", code, str(HERE)],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        ).stdout.strip()
        for seed in ("1", "2")
    }
    assert len(outs) == 1 and len(next(iter(outs))) == 64


# --- R4-3: exact types ----------------------------------------------------------------------
class _Point(NamedTuple):
    x: float
    y: float


class _Swapped(NamedTuple):
    y: float
    x: float


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (collections.defaultdict(float), collections.defaultdict(int)),
        (collections.OrderedDict(a=1, b=2), collections.OrderedDict(b=2, a=1)),
        ({"a": 1.0, "b": 2.0}, {"b": 2.0, "a": 1.0}),  # iteration order is behaviour
        ({"a": 1}, collections.Counter(a=1)),
        (1.5, np.float64(1.5)),
        (np.float32(1.5), np.float64(1.5)),
        (np.ma.array([1.0, 2.0], fill_value=1.0), np.ma.array([1.0, 2.0], fill_value=2.0)),
        (np.zeros(2), np.zeros(2).view(np.recarray)),
        (_Point(1.0, 2.0), _Swapped(1.0, 2.0)),
        ((1.0, 2.0), _Point(1.0, 2.0)),
        (collections.deque([1, 2], maxlen=2), collections.deque([1, 2], maxlen=3)),
    ],
    ids=[
        "defaultdict-factory",
        "ordereddict-order",
        "dict-order",
        "counter-vs-dict",
        "float-vs-float64",
        "float32-vs-float64",
        "masked-fill-value",
        "recarray-vs-ndarray",
        "namedtuple-fields",
        "tuple-vs-namedtuple",
        "deque-maxlen",
    ],
)
def test_values_that_behave_differently_have_different_keys(a, b):
    na, nb = _holding(a, "fix4.values"), _holding(b, "fix4.values")
    assert _impl(na)["code"] is not None and _impl(nb)["code"] is not None
    assert _key(na) != _key(nb)


def test_equal_values_of_the_same_type_share_a_key():
    for make in (
        lambda: collections.defaultdict(float, {"a": 1.0}),
        lambda: np.ma.array([1.0, 2.0], mask=[0, 1]),
        lambda: _Point(1.0, 2.0),
        lambda: collections.deque([1, 2]),
    ):
        assert _key(_holding(make(), "fix4.same")) == _key(_holding(make(), "fix4.same"))


def test_builtin_subclass_overrides_are_not_called_while_hashing():
    class Evil(list):
        def __iter__(self):
            raise AssertionError("the identity walk must read the list through list's slots")

    assert _impl(_holding(Evil([1, 2]), "fix4.evil"))["code"] is not None


# --- key schema ---------------------------------------------------------------------------
def test_v3_records_are_explained_and_not_reused(tmp_path):
    st = ResultStore(tmp_path / "results")
    eng = Engine(AnalysisGraph([NodeSpec("n", V.Const)]), st)
    from aeroforge.model import Aircraft
    from aeroforge.testing import example_aircraft_dict

    canon = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")
    cur = eng.compute_inputs(canon)[0]["n"].doc
    assert cur["schema"] == "aeroforge.graph.key/13"  # O-R4-d: /5; round 5: /6; round 6: /7; round 7: /8; round 8: /9; round 9: /10; round 10: /11; #50: /12; #185: /13
    # a /3 record: older schema and an implementation identity computed the /3 way
    prev = {**cur, "schema": "aeroforge.graph.key/3", "impl": {**cur["impl"], "code": "0" * 64}}
    assert "implementation" in [r.kind for r in explain(prev, cur)]
    assert eng.run(canon).outcomes["n"] == "executed"
