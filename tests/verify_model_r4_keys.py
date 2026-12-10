"""Round-4 re-check: cache-key schema ``aeroforge.graph.key/3`` after fix round 3 (R1-R4).

Expectations, fixed in writing before the first run (also in the report, "Round-4 re-check"):

Q1  Two node classes whose outputs differ for the same model, settings and seed never share a
    key, and a change made after a result was stored is never served that result, unless
    ``docs/modules/graph.md`` lists the route under "Still not covered — bump ``version``".
    Each route carries 1.0 vs 2.0 (or an equivalent behavioural difference).
Q2  The documented contract matches what is hashed: every item graph.md says ``impl.code``
    hashes changes the key when only that item changes, and every route graph.md lists as
    not covered really leaves the key unchanged (the list is honest in both directions).

All checks are exact (key equality, outcome "cached"/"executed", output values).
A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report); each has a
passing ``…_pinned`` test asserting the current behaviour exactly.
"""

from __future__ import annotations

import collections
import dataclasses
import enum
import functools
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, ClassVar

import _verify_graph_nodes as V
import numpy as np
import pytest
from pydantic import BaseModel

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, MemoryStore, NodeSpec

HERE = Path(__file__).parent


def _key(node: type[AnalysisNode]) -> str:
    eng = Engine(AnalysisGraph([NodeSpec("n", node)]), model_loader=None)
    return eng.compute_inputs({})[0]["n"].key


def _served(a: type[AnalysisNode], b: type[AnalysisNode]) -> tuple[float, float, str]:
    """Run ``a`` then ``b`` on one store: (a's output, b's output, b's outcome)."""
    st = MemoryStore()
    ra = Engine(AnalysisGraph([NodeSpec("n", a)]), st, model_loader=None).run({})
    rb = Engine(AnalysisGraph([NodeSpec("n", b)]), st, model_loader=None).run({})
    return ra.records["n"].outputs["value"], rb.records["n"].outputs["value"], rb.outcomes["n"]


def _rerun_after(node: type[AnalysisNode], change: Any) -> tuple[float, float, str]:
    """Run ``node``, apply ``change()``, run again on the same store."""
    st = MemoryStore()
    eng = Engine(AnalysisGraph([NodeSpec("n", node)]), st, model_loader=None)
    r1 = eng.run({})
    change()
    r2 = eng.run({})
    return r1.records["n"].outputs["value"], r2.records["n"].outputs["value"], r2.outcomes["n"]


# =========================================================================================
# Q1: variants the round-3 fixes handle (pass)
# =========================================================================================
def f_partial_over_closure(k):
    def outer():
        def inner():
            return k

        return inner

    p = functools.partial(lambda f: f(), outer())

    class N(AnalysisNode):
        type_id, version, produces = "r4.partial_closure", "1", V.Val
        h = staticmethod(p)

        def run(self, ctx):
            return V.Val(value=self.h())

    return N


def f_nested_class_closure(k):
    class N(AnalysisNode):
        type_id, version, produces = "r4.nested_closure", "1", V.Val

        class Inner:
            def get(self):
                return k

        def run(self, ctx):
            return V.Val(value=self.Inner().get())

    return N


def f_descriptor_closure(k):
    class D:
        def __get__(self, obj, owner=None):
            return k

    class N(AnalysisNode):
        type_id, version, produces = "r4.descriptor", "1", V.Val
        d = D()

        def run(self, ctx):
            return V.Val(value=self.d)

    return N


def f_dataclass_default_factory(k):
    @dataclasses.dataclass
    class Cfg:
        xs: list = dataclasses.field(default_factory=lambda: [k])

    class N(AnalysisNode):
        type_id, version, produces = "r4.dc_factory", "1", V.Val
        cfg = Cfg

        def run(self, ctx):
            return V.Val(value=self.cfg().xs[0])

    return N


def f_exec_lambda_member(k):
    ns: dict[str, Any] = {"K": k}
    exec("g = lambda: K", ns)

    class N(AnalysisNode):
        type_id, version, produces = "r4.exec_member", "1", V.Val
        h = staticmethod(ns["g"])

        def run(self, ctx):
            return V.Val(value=self.h())

    return N


HANDLED = [
    f_partial_over_closure,
    f_nested_class_closure,
    f_descriptor_closure,
    f_dataclass_default_factory,
    f_exec_lambda_member,
]


@pytest.mark.parametrize("factory", HANDLED, ids=lambda f: f.__name__[2:])
def test_handled_variants_never_share_results(factory):
    a, b = factory(1.0), factory(2.0)
    assert _key(a) != _key(b)
    assert _served(a, b) == (1.0, 2.0, "executed")


GLOBAL_SCALE = 1.0


class _PropGlobal(AnalysisNode):
    type_id, version, produces = "r4.prop_global", "1", V.Val

    @property
    def s(self):
        return GLOBAL_SCALE

    def run(self, ctx):
        return V.Val(value=self.s)


def test_module_global_rebound_after_keying_reaches_through_a_property(monkeypatch):
    def change():
        monkeypatch.setattr(sys.modules[__name__], "GLOBAL_SCALE", 2.0)

    assert _rerun_after(_PropGlobal, change) == (1.0, 2.0, "executed")


NOTEBOOK = r"""
import sys, dataclasses
sys.path.insert(0, sys.argv[1])
assert not hasattr(sys.modules["__main__"], "__file__")  # like a notebook / python -c
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec, MemoryStore
st = MemoryStore()
def show(N):
    r = Engine(AnalysisGraph([NodeSpec("n", N)]), st, model_loader=None).run({})
    print(r.outcomes["n"], r.records["n"].outputs["value"])
# cell 1
f = eval("lambda: 1.0")
@dataclasses.dataclass
class Cfg:
    k: float = 1.0
class N(AnalysisNode):
    type_id = "r4.notebook"; version = "1"; produces = V.Val
    def run(self, ctx):
        return V.Val(value=f() * Cfg().k)
show(N)
# cell 2: redefine the lambda
f = eval("lambda: 2.0")
show(N)
# cell 3: redefine the dataclass default
@dataclasses.dataclass
class Cfg:
    k: float = 3.0
show(N)
"""


def test_notebook_lambdas_and_dataclass_defaults_enter_the_key():
    out = subprocess.run(
        [sys.executable, "-c", NOTEBOOK, str(HERE)], capture_output=True, text=True, check=True
    ).stdout.split("\n")[:3]
    assert out == ["executed 1.0", "executed 2.0", "executed 6.0"]


# =========================================================================================
# R4-1: classes (and modules) reached in other modules are identified by name only
# =========================================================================================
HELPER_V1 = """
class Model:
    def compute(self):
        return 1.0


def compute():
    return 1.0
"""
NODES = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
import r4help


class ViaClass(AnalysisNode):
    type_id = "r4.via_class"; version = "1"; produces = V.Val
    def run(self, ctx):
        return V.Val(value=r4help.Model().compute())


class ViaFunction(AnalysisNode):
    type_id = "r4.via_function"; version = "1"; produces = V.Val
    def run(self, ctx):
        return V.Val(value=r4help.compute())
"""
PROC = """
import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
import r4nodes
node = getattr(r4nodes, sys.argv[3])
e = Engine(AnalysisGraph([NodeSpec("n", node)]), ResultStore(sys.argv[4]), model_loader=None)
r = e.run({})
print(r.outcomes["n"], r.records["n"].outputs["value"])
"""


def _edit_helper_between_processes(tmp_path: Path, node: str) -> list[str]:
    """A user runs a node, edits the helper module it uses, restarts and runs again (the
    persistent result store of a project). Returns both processes' (outcome, value)."""
    (tmp_path / "r4help.py").write_text(HELPER_V1)
    (tmp_path / "r4nodes.py").write_text(NODES)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    store = tmp_path / "results"

    def run() -> str:
        return subprocess.run(
            [sys.executable, "-c", PROC, str(tmp_path), str(HERE), node, str(store)],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        ).stdout.strip()

    first = run()
    (tmp_path / "r4help.py").write_text(HELPER_V1.replace("return 1.0", "return 2.0"))
    return [first, run()]


def test_helper_function_in_another_module_edited_between_processes_reruns(tmp_path):
    """Documented route (graph.md: ``helpers.f()`` hashes ``helpers.f`` by its code)."""
    assert _edit_helper_between_processes(tmp_path, "ViaFunction") == [
        "executed 1.0",
        "executed 2.0",
    ]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-1: a class reached in another module is hashed by "
    "its qualified name only, so editing its methods serves the stale result",
)
def test_helper_class_in_another_module_edited_between_processes_reruns(tmp_path):
    assert _edit_helper_between_processes(tmp_path, "ViaClass") == ["executed 1.0", "executed 2.0"]


def test_helper_class_in_another_module_pinned(tmp_path):
    assert _edit_helper_between_processes(tmp_path, "ViaClass") == ["executed 1.0", "cached 1.0"]


def _other_module_class_cases(importable: Path) -> dict[str, tuple[float, float, str]]:
    (importable / "r4help_rt.py").write_text(
        "class Model:\n    K = 1.0\n    def compute(self):\n        return 1.0\n"
    )
    import importlib

    h = importlib.import_module("r4help_rt")

    class ByMethod(AnalysisNode):
        type_id, version, produces = "r4.rt_method", "1", V.Val

        def run(self, ctx):
            return V.Val(value=h.Model().compute())

    class ByAttr(AnalysisNode):
        type_id, version, produces = "r4.rt_attr", "1", V.Val

        def run(self, ctx):
            return V.Val(value=h.Model.K)

    class ByMember(AnalysisNode):  # a module held in a class attribute
        type_id, version, produces = "r4.rt_member", "1", V.Val
        lib = h

        def run(self, ctx):
            return V.Val(value=self.lib.Model.K * 1.0)

    out = {}
    out["method replaced"] = _rerun_after(
        ByMethod, lambda: setattr(h.Model, "compute", lambda self: 2.0)
    )
    h.Model.compute = lambda self: 1.0
    out["class attribute rebound"] = _rerun_after(ByAttr, lambda: setattr(h.Model, "K", 2.0))
    h.Model.K = 1.0
    out["module as class attribute"] = _rerun_after(ByMember, lambda: setattr(h.Model, "K", 2.0))
    return out


@pytest.fixture
def importable(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for m in [m for m in sys.modules if m.startswith("r4help")]:
        del sys.modules[m]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-1: other-module classes and modules held as values "
    "are hashed by name only; run-time changes to them are served stale results",
)
def test_other_module_classes_changed_at_run_time_rerun(importable):
    assert all(v == (1.0, 2.0, "executed") for v in _other_module_class_cases(importable).values())


def test_other_module_classes_changed_at_run_time_pinned(importable):
    assert _other_module_class_cases(importable) == {
        "method replaced": (1.0, 1.0, "cached"),
        "class attribute rebound": (1.0, 1.0, "cached"),
        "module as class attribute": (1.0, 1.0, "cached"),
    }


# =========================================================================================
# R4-2: enum and pydantic classes are hashed by members / JSON Schema only
# =========================================================================================
def _enum_and_pydantic_cases() -> dict[str, tuple[float, float, str]]:
    class Mode(enum.Enum):
        A = 1

        def factor(self):
            return 1.0

    class Cfg(BaseModel):
        k: float = 1.0

        def scaled(self):
            return self.k

    class ByEnum(AnalysisNode):
        type_id, version, produces = "r4.enum_method", "1", V.Val

        def run(self, ctx):
            return V.Val(value=Mode.A.factor())

    class ByModel(AnalysisNode):
        type_id, version, produces = "r4.pyd_method", "1", V.Val

        def run(self, ctx):
            return V.Val(value=Cfg().scaled())

    out = {
        "enum method replaced": _rerun_after(
            ByEnum, lambda: setattr(Mode, "factor", lambda s: 2.0)
        ),
        "pydantic method replaced": _rerun_after(
            ByModel, lambda: setattr(Cfg, "scaled", lambda s: 2.0 * s.k)
        ),
    }
    return out


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-2: enum classes are hashed by member values and "
    "pydantic classes by JSON Schema only; their methods never enter the key",
)
def test_enum_and_pydantic_helper_methods_enter_the_key():
    assert all(v == (1.0, 2.0, "executed") for v in _enum_and_pydantic_cases().values())


def test_enum_and_pydantic_helper_methods_pinned():
    assert _enum_and_pydantic_cases() == {
        "enum method replaced": (1.0, 1.0, "cached"),
        "pydantic method replaced": (1.0, 1.0, "cached"),
    }


NOTEBOOK_R42 = r"""
import sys
sys.path.insert(0, sys.argv[1])
import _verify_graph_nodes as V
from typing import Annotated
from pydantic import BaseModel, field_validator
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec, MemoryStore
from aeroforge.model.quantity import Q
st = MemoryStore()
def show(N):
    r = Engine(AnalysisGraph([NodeSpec("n", N)]), st, model_loader=None).run({})
    print(r.outcomes["n"], r.records["n"].outputs["value"])
# cell 1: the output model converts feet to metres in a validator
class Out(BaseModel):
    value: Annotated[float, Q("m")]
    @field_validator("value")
    @classmethod
    def ft_to_m(cls, v):
        return v * 0.3
class N(AnalysisNode):
    type_id = "r4.nb_validator"; version = "1"; produces = Out
    def run(self, ctx):
        return {"value": 10.0}  # a mapping: validated once, by the engine
show(N)
# cell 2: the user corrects the factor (exact: 0.3048 m/ft) and re-runs
class Out(BaseModel):
    value: Annotated[float, Q("m")]
    @field_validator("value")
    @classmethod
    def ft_to_m(cls, v):
        return v * 0.3048
class N(AnalysisNode):
    type_id = "r4.nb_validator"; version = "1"; produces = Out
    def run(self, ctx):
        return {"value": 10.0}  # a mapping: validated once, by the engine
show(N)
"""


def _notebook_validator() -> list[str]:
    return subprocess.run(
        [sys.executable, "-c", NOTEBOOK_R42, str(HERE)], capture_output=True, text=True, check=True
    ).stdout.split("\n")[:2]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-2: a produces model is hashed by its JSON Schema only; "
    "a corrected validator in a notebook is served the stale stored output",
)
def test_notebook_output_validator_change_reruns():
    # 10 ft * 0.3048 = 3.048 m exactly in decimal; repr of the float product
    assert _notebook_validator() == ["executed 3.0", f"executed {10.0 * 0.3048!r}"]


def test_notebook_output_validator_change_pinned():
    # the second run is a cache hit on the record computed with the old factor
    assert _notebook_validator() == ["executed 3.0", "cached 3.0"]


SCHEMAS = """
from typing import Annotated
from pydantic import BaseModel, field_validator
from aeroforge.model.quantity import Q


class Out(BaseModel):
    value: Annotated[float, Q("m")]

    @field_validator("value")
    @classmethod
    def ft_to_m(cls, v):
        return v * 0.3
"""
SCHEMA_NODE = """
from aeroforge.graph import AnalysisNode
from r4schemas import Out


class N(AnalysisNode):
    type_id = "r4.sep_schema"; version = "1"; produces = Out
    def run(self, ctx):
        return {"value": 10.0}
"""
SCHEMA_PROC = """
import sys; sys.path.insert(0, sys.argv[1])
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.project import ResultStore
import r4snode
e = Engine(AnalysisGraph([NodeSpec("n", r4snode.N)]), ResultStore(sys.argv[2]), model_loader=None)
r = e.run({})
print(r.outcomes["n"], r.records["n"].outputs["value"])
"""


def _schema_module_edited_between_processes(tmp_path: Path) -> list[str]:
    """The output model lives in its own module (a common layout); the user corrects its
    unit-conversion validator on disk and restarts (persistent result store)."""
    (tmp_path / "r4schemas.py").write_text(SCHEMAS)
    (tmp_path / "r4snode.py").write_text(SCHEMA_NODE)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}

    def run() -> str:
        return subprocess.run(
            [sys.executable, "-c", SCHEMA_PROC, str(tmp_path), str(tmp_path / "results")],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        ).stdout.strip()

    first = run()
    (tmp_path / "r4schemas.py").write_text(SCHEMAS.replace("v * 0.3", "v * 0.3048"))
    return [first, run()]


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-2: an output model in another module is hashed by its JSON Schema only; a "
    "corrected validator is served the stale stored output after a restart",
)
def test_output_model_validator_edited_in_its_own_module_reruns(tmp_path):
    assert _schema_module_edited_between_processes(tmp_path) == [
        "executed 3.0",
        f"executed {10.0 * 0.3048!r}",
    ]


def test_output_model_validator_edited_in_its_own_module_pinned(tmp_path):
    assert _schema_module_edited_between_processes(tmp_path) == ["executed 3.0", "cached 3.0"]


# =========================================================================================
# R4-3: subclasses of builtin containers, scalars and numpy arrays hash as the base type
# =========================================================================================
class _Twice(int):
    def __mul__(self, o):
        return int(self) * o * 2


_M = [[1.0, 0.5], [0.0, 1.0]]


@pytest.fixture(autouse=True)
def _no_matrix_warning():
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", PendingDeprecationWarning)  # numpy.matrix is the route
        yield


def _subclass_pairs() -> dict[str, tuple[Any, Any]]:
    return {
        "defaultdict default": (
            collections.defaultdict(lambda: 1.0),
            collections.defaultdict(lambda: 2.0),
        ),
        "numpy.matrix vs ndarray": (np.array(_M), np.asmatrix(np.array(_M))),
        "masked array mask": (
            np.ma.array([1.0, 3.0], mask=[0, 1]),
            np.ma.array([1.0, 3.0], mask=[0, 0]),
        ),
        "int subclass": (1, _Twice(1)),
    }


def _use(name: str, v: Any) -> float:
    if name == "defaultdict default":
        return v["missing"]
    if name == "numpy.matrix vs ndarray":
        return float(np.asarray(v * v)[0, 1])  # elementwise 0.25, matrix product 1.0
    if name == "masked array mask":
        return float(v.mean())  # 1.0 vs 2.0
    return float(v * 1)  # 1 vs 2


def _subclass_cases() -> dict[str, tuple[bool, float, float]]:
    out = {}
    for name, (a, b) in _subclass_pairs().items():

        def mk(val, name=name):
            class N(AnalysisNode):
                type_id, version, produces = "r4.subclass", "1", V.Val
                data = val

                def run(self, ctx):
                    return V.Val(value=_use(name, type(self).data))

            return N

        na, nb = mk(a), mk(b)
        out[name] = (_key(na) == _key(nb), _use(name, a), _use(name, b))
    return out


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R4-3: subclasses of dict/int/ndarray are hashed as the "
    "base type (default_factory, matrix semantics and masks are lost)",
)
def test_container_and_array_subclasses_are_hashed_by_behaviour():
    assert not any(same for same, _, _ in _subclass_cases().values())


def test_container_and_array_subclasses_pinned():
    got = _subclass_cases()
    assert all(same for same, _, _ in got.values())  # every pair shares one key ...
    assert all(x != y for _, x, y in got.values())  # ... although the outputs differ


# =========================================================================================
# Q2: contract — documented items change the key; documented exclusions do not
# =========================================================================================
def _covered_changes() -> dict[str, bool]:
    """Each item graph.md lists as hashed, changed alone: does the key change?"""

    class Meta(type(AnalysisNode)):
        K = 1.0

    class Base(AnalysisNode, metaclass=Meta):
        __abstract__ = True

    class N(Base):
        type_id, version, produces = "r4.contract", "1", V.Val
        runtime_state = frozenset({"COUNTER"})
        COUNTER: ClassVar[list[int]] = [0]
        CONST = (1.0,)

        def run(self, ctx, scale=1.0):
            return V.Val(value=self.CONST[0] * scale)

    out = {}
    k0 = _key(N)
    Meta.K = 2.0
    out["metaclass attribute"] = _key(N) != k0
    k0 = _key(N)
    N.CONST = (2.0,)
    out["class-level value"] = _key(N) != k0
    k0 = _key(N)
    N.run.__defaults__ = (2.0,)
    out["default value"] = _key(N) != k0
    k0 = _key(N)
    N.COUNTER.append(1)
    out["runtime_state value (must NOT change)"] = _key(N) == k0
    k0 = _key(N)
    N.runtime_state = frozenset({"COUNTER", "X"})
    out["runtime_state declaration"] = _key(N) != k0
    return out


def test_documented_hashed_items_change_the_key():
    assert _covered_changes() == {
        "metaclass attribute": True,
        "class-level value": True,
        "default value": True,
        "runtime_state value (must NOT change)": True,
        "runtime_state declaration": True,
    }


def test_documented_exclusions_really_are_not_covered(importable):
    """graph.md "Still not covered — bump version": the globals of functions defined in other
    modules (an ``exec`` namespace counts as another module), imports inside function bodies
    and dynamic access leave the key unchanged. The list is honest for these routes."""
    (importable / "r4help_doc.py").write_text("K = 1.0\n\ndef f():\n    return K\n")
    import importlib

    h = importlib.import_module("r4help_doc")
    ns: dict[str, Any] = {"K": 1.0}
    exec("g = lambda: K", ns)
    g = ns["g"]

    class OtherGlobals(AnalysisNode):
        type_id, version, produces = "r4.doc_other_globals", "1", V.Val

        def run(self, ctx):
            return V.Val(value=h.f())

    class ExecGlobal(AnalysisNode):
        type_id, version, produces = "r4.doc_exec_global", "1", V.Val

        def run(self, ctx):
            return V.Val(value=g())

    class InnerImport(AnalysisNode):
        type_id, version, produces = "r4.doc_inner_import", "1", V.Val

        def run(self, ctx):
            import r4help_doc

            return V.Val(value=r4help_doc.K)

    class Dynamic(AnalysisNode):
        type_id, version, produces = "r4.doc_dynamic", "1", V.Val

        def run(self, ctx):
            return V.Val(value=getattr(h, "K"))  # noqa: B009

    def bump_k():
        h.K = 2.0

    def bump_ns():
        ns["K"] = 2.0

    got = {
        "other-module function's global": _rerun_after(OtherGlobals, bump_k)[2],
        "exec lambda's global": _rerun_after(ExecGlobal, bump_ns)[2],
    }
    h.K = 1.0
    got["import inside run"] = _rerun_after(InnerImport, bump_k)[2]
    h.K = 1.0
    got["getattr"] = _rerun_after(Dynamic, bump_k)[2]
    assert got == dict.fromkeys(got, "cached")


# =========================================================================================
# The kept strict xfail (R4 of round 3): its rationale
# =========================================================================================
def test_kept_xfail_rationale_still_holds():
    """``verify_recheck2_keys.py::test_foreign_model_instances_go_through_the_model_loader``
    stays xfail(strict, raises=ValueError). The rationale: the loose, incomplete payload is
    rejected by the model loader with ValueError before any node runs, and nothing reaches a
    node as a raw string. Checked: the exception type and origin, and that no node ran."""
    from pydantic import ConfigDict

    from aeroforge.model.migrations import load_aircraft

    class Loose(BaseModel):
        model_config = ConfigDict(extra="allow")

    ran: list[int] = []

    class Spy(AnalysisNode):
        type_id, version, produces = "r4.spy", "1", V.Val
        reads = ("/mass/items/pilot/mass",)
        runtime_state = frozenset({"ran"})

        def run(self, ctx):
            ran.append(1)
            return V.Val(value=float(ctx.read("/mass/items/pilot/mass")))

    eng = Engine(AnalysisGraph([NodeSpec("m", Spy)]), MemoryStore())
    payload = Loose(mass={"items": {"pilot": {"mass": "80 kg"}}})
    with pytest.raises(ValueError, match="schema_version") as ei:
        eng.run(payload)
    with pytest.raises(type(ei.value)):  # the same error the loader itself raises
        load_aircraft(payload.model_dump(mode="json"))
    assert ran == []
    with pytest.raises(ValueError):
        eng.status(payload)
