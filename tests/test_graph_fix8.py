"""Fix round 8: regression tests for R8-1 to R8-3 and the identity cache's memory (O-R8-d)
(implementer's tests; the verifier's reproducers are in ``verify_model_r8_keys.py``).

* R8-1: compiled code of a project extension carries the Python code its module namespace
  holds, followed as member code (the helpers' own globals too); a compiled class carries
  the Python functions in its own namespace. Installed extensions are covered by ``RECORD``.
* R8-2: every class reached carries its metaclass.
* R8-3: linked-library candidates by file name and by ``DT_SONAME`` are collected together
  and told apart by device and inode.
* O-R8-d: the identity caches hold nothing that keeps a collected type alive, and drop the
  entries of collected objects.
"""

from __future__ import annotations

import abc
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, ClassVar

import _verify_model_r6_helpers as H6
import _verify_model_r8_helpers as H8
import numpy as np
import pytest

from aeroforge.graph import _native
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


def _canon(v: Any) -> Any:
    return node_mod._canon(v, (), node_mod._Walk(), None)


# =========================================================================================
# R8-1: Python code reached from compiled code
# =========================================================================================
CB_DOCS = r"""
import json
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from r8cb import K, f

class NF(AnalysisNode):
    type_id, version, produces = "r8.f", "1", V.Val
    def run(self, ctx):
        return V.Val(value=f())

class NK(AnalysisNode):
    type_id, version, produces = "r8.k", "1", V.Val
    def run(self, ctx):
        return V.Val(value=K.h())

print(json.dumps({"f": N._identity_doc(NF), "K": N._identity_doc(NK)}))
"""


def _helpers(d: Path, value: float) -> None:
    """``r8helper.h`` calls ``k`` of a second project module, through a global."""
    (d / "r8helper.py").write_text("from r8helper2 import k\n\ndef h():\n    return k()\n")
    (d / "r8helper2.py").write_text(f"def k():\n    return {float(value)!r}\n")


@needs_cc
def test_r8_1_namespace_python_code_is_followed_transitively(tmp_path):
    _helpers(tmp_path, 1.0)
    H8.build_cb(tmp_path)
    a = _py(CB_DOCS, [tmp_path])
    assert _py(CB_DOCS, [tmp_path]) == a  # stable across processes
    for doc in (a["f"], a["K"]):
        (ext,) = doc["project_extensions"]  # every loaded project extension: here r8cb
        assert ext["module"] == "r8cb" and "binary" in ext["code"]
        assert [k for k, _ in ext["globals"]] == ["K", "h"]  # f is its own C function
    _helpers(tmp_path, 2.0)  # only the second helper module changes
    b = _py(CB_DOCS, [tmp_path])
    for n in ("f", "K"):
        old, new = a[n]["project_extensions"][0], b[n]["project_extensions"][0]
        assert old["code"] == new["code"]  # the binary is the same ...
        assert old["globals"] != new["globals"]  # ... the Python code it calls is not


def test_r8_1_installed_and_interpreter_code_reach_no_project_extension():
    for obj in (np.add, np.ndarray, math.sin, len, np.float64):
        w = node_mod._Walk()
        node_mod._canon(obj, (), w, None)
        assert not w.reached, obj


def test_r8_1_python_code_predicate():
    def f():
        return 1

    assert node_mod._is_python_code(f)
    assert node_mod._is_python_code(staticmethod(f)) and node_mod._is_python_code(classmethod(f))
    assert node_mod._is_python_code(property(f))
    import functools

    assert node_mod._is_python_code(functools.partial(f))
    assert not node_mod._is_python_code(len) and not node_mod._is_python_code(staticmethod(len))
    assert not node_mod._is_python_code(1.0)


# =========================================================================================
# R8-2: metaclasses of reached classes
# =========================================================================================
def _meta_class(ret: float) -> type:
    ns: dict[str, Any] = {}
    exec(
        f"class PM(type):\n    def __call__(cls):\n        return {ret!r}\n"
        "class X(metaclass=PM):\n    pass\n",
        ns,
    )
    return ns["X"]


def test_r8_2_metaclass_of_a_reached_class_is_keyed():
    a, b, a2 = _meta_class(1.0), _meta_class(2.0), _meta_class(1.0)
    assert _canon(a)["metaclass"]["class"].endswith("PM")
    assert _canon(a) != _canon(b)
    assert _canon(a) == _canon(a2)


def test_r8_2_metaclass_that_refers_to_its_class_terminates():
    class Reg(type):
        registry: ClassVar[list[type]] = []

    class X(metaclass=Reg):
        pass

    Reg.registry.append(X)
    Reg.me = Reg
    doc = _canon(X)
    assert "metaclass" in doc and "recursive" in json.dumps(doc)


def test_r8_2_metaclass_keyed_once():
    """A metaclass already keyed with a base (``abc.ABC``'s stdlib origin covers ``ABCMeta``;
    pydantic's ``BaseModel`` covers ``ModelMetaclass``) is not repeated; a project metaclass
    deriving from it is keyed by content."""

    class A(abc.ABC):
        @abc.abstractmethod
        def f(self) -> None: ...

    doc = _canon(A)
    assert "metaclass" not in doc
    assert {"class": "abc.ABC", "origin": _canon(abc.ABC)["origin"]} in doc["attrs"][
        "__bases_by_origin__"
    ]

    class PM(abc.ABCMeta):
        def __call__(cls):
            return 1.0

    class B(abc.ABC, metaclass=PM):
        pass

    assert _canon(B)["metaclass"]["class"].endswith("PM")
    assert "metaclass" not in _canon(int) and "metaclass" not in _canon(np.ndarray)
    from pydantic import BaseModel

    class M(BaseModel):
        x: float = 1.0

    assert "metaclass" not in _canon(M)


# =========================================================================================
# R8-3: linked-library candidates by file
# =========================================================================================
@pytest.mark.skipif(os.name == "nt", reason="the glibc/dyld rules of _resolve_linked; on Windows it "
                    "takes another path (the loader reuses a module by base name: "
                    "_resolve_by_base_name)")
def test_r8_3_two_names_of_one_file_are_one_candidate(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    real = tmp_path / "a" / "libx.so.1.2"
    real.write_bytes(b"\x7fELF")
    link = tmp_path / "b" / "libx.so.1"
    os.link(real, link)  # a hard link: another name, the same device and inode
    monkeypatch.setattr(node_mod, "_soname", lambda p: "libx.so.1")
    elf = {"format": "elf", "needed": [], "rpaths": []}
    images = [(str(real), 0x1000), (str(link), 0x1000)]
    got = node_mod._resolve_linked("libx.so.1", "/e/ext.so", elf, images, "w")
    assert got == (os.path.realpath(real), 0x1000)
    other = tmp_path / "b" / "libother.so"
    other.write_bytes(b"\x7fELF\x00")
    with pytest.raises(node_mod.UnattributableCodeError, match="several loaded images"):
        node_mod._resolve_linked(
            "libx.so.1", "/e/ext.so", elf, [(str(real), 0x1000), (str(other), 0x2000)], "w"
        )


def test_r8_3_soname_reads_the_dynamic_section_once_per_file_version(tmp_path, monkeypatch):
    f = tmp_path / "libq.so"
    f.write_bytes(b"\x7fELF" + b"\0" * 60)
    calls = []
    real = _native.linked_libraries

    def counting(read, like):
        calls.append(like)
        return real(read, like)

    monkeypatch.setattr(_native, "linked_libraries", counting)
    node_mod._soname_cache.clear()
    assert node_mod._soname(str(f)) is None
    assert node_mod._soname(str(f)) is None
    assert len(calls) == 1
    os.utime(f, ns=(1, 1))  # a new file version is read again
    node_mod._soname(str(f))
    assert len(calls) == 2


# =========================================================================================
# O-R8-d: the identity caches do not keep types alive
# =========================================================================================
CLAIMED = r"""
import gc, json, weakref
import amod
from aeroforge.graph import node as N
gc.collect()
before = len(N._identity_cache), len(N._type_code_cache)
refs = []
for i in range(300):
    t = type(f"T{i}", (), {"__module__": "amod", "g": staticmethod(amod.f)})
    assert N._is_c_type(t)  # it claims an extension file: a compiled heap type
    N._canon(t, (), N._Walk(), None)
    refs.append(weakref.ref(t))
    del t
gc.collect()
after = len(N._identity_cache), len(N._type_code_cache)
print(json.dumps([sum(r() is not None for r in refs), before == after]))
"""


@needs_cc
def test_o_r8_d_keyed_heap_types_are_collected_and_their_entries_dropped(tmp_path):
    """Classes claiming a real extension file (compiled here, so the test holds on every
    interpreter: ``math`` is built into some, R9-5)."""
    H6.build_c(tmp_path, 1.0)
    assert _py(CLAIMED, [tmp_path]) == [0, True]


def test_o_r8_d_snapshot_without_strong_descriptors_still_sees_changes():
    t = type("T", (), {"__module__": "math", "g": staticmethod(math.sin)})
    snap = node_mod._snapshot(t)
    assert any(type(x) is node_mod._Bound for x in snap)  # __dict__, __weakref__ getsets
    assert node_mod._same_snapshot(snap, t)
    t.g = staticmethod(math.cos)
    assert not node_mod._same_snapshot(snap, t)
    snap = node_mod._snapshot(t)
    del t.__weakref__
    assert not node_mod._same_snapshot(snap, t)
