"""Round-7 re-check, part 2: the loaded-image check (R6-5), corrupt records (R6-6), owners
(R6-2) and key schema ``/7`` (inputs, stability). Reviewer's suite. Expectations:
``validation/reports/model-graph-verification.md``, "Round-7 re-check (fix round 6)"."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import textwrap
from pathlib import Path

import _verify_graph_nodes as V
import _verify_model_r6_helpers as H6
import pytest
from pydantic import BaseModel

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec, _native
from aeroforge.graph import engine as engine_mod
from aeroforge.project import CorruptResultError, ResultStore

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")
DARWIN = sys.platform == "darwin"
HERE = Path(__file__).parent


def _env(paths: list[Path], seed: str | None = None) -> dict[str, str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(HERE), env.get("PYTHONPATH", "")]
    )
    if seed is not None:
        env["PYTHONHASHSEED"] = seed
    return env


def _py(script: str, paths: list[Path], seed: str | None = None) -> str:
    r = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=_env(paths, seed),
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return r.stdout.strip().splitlines()[-1]


# =========================================================================================
# D1: rebuilt between import and first use, both directions
# =========================================================================================
@needs_cc
def test_d1_downgrade_between_import_and_first_use_never_serves_the_other_build(tmp_path):
    """The store holds the 1.0 build's result under its key. A process imports the 2.0 build,
    then the 1.0 build is restored on disk (same bytes, so the same digest and key) before
    the first key computation. Expected: ``executed 2.0 cw=1`` (the loaded 2.0 code runs,
    uncacheable), never ``cached 1.0``."""
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H6.build_c(ext, 1.0)
    d1 = (ext / f"amod{H6.EXT}").read_bytes()
    H6.node_module(nodes, "d1n", "r7.d1", "import amod", "amod.f()")
    store = tmp_path / "results"
    first = H6.run_node([nodes, ext], "d1n", "N", store)
    H6.build_c(ext, 2.0)
    pre = (
        "import amod, _verify_model_r6_helpers as H6\nfrom pathlib import Path\n"
        f"H6.build_c(Path({str(ext)!r}), 1.0)"
    )
    second = H6.run_node([nodes, ext], "d1n", "N", store, pre)
    assert (ext / f"amod{H6.EXT}").read_bytes() == d1  # the 1.0 key really is reached again
    third = H6.run_node([nodes, ext], "d1n", "N", store)
    assert [first, second, third] == ["executed 1.0", "executed 2.0 cw=1", "cached 1.0"]


SAME_PROCESS = r"""
import sys, warnings, _verify_graph_nodes as V, _verify_model_r6_helpers as H6
from pathlib import Path
sys.path.insert(0, sys.argv[1]); ext = Path(sys.argv[1]); store = Path(sys.argv[2])
import amod
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.project import ResultStore
def make():
    class N(AnalysisNode):
        type_id, version, produces = "r7.d2", "1", V.Val
        def run(self, ctx):
            return V.Val(value=amod.f())
    return N
out = []
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    N1 = make()
    run = lambda N: Engine(AnalysisGraph([NodeSpec("n", N)]), ResultStore(store), model_loader=None).run({})
    r = run(N1); out.append(f"{r.outcomes['n']} {r.records['n'].outputs['value']}")
    H6.build_c(ext, 2.0)                     # rebuilt after the first key computation
    r = run(N1); out.append(f"{r.outcomes['n']} {r.records['n'].outputs['value']}")
    r = run(make()); out.append(f"{r.outcomes['n']} {r.records['n'].outputs['value']}")
out.append(f"cw={sum(1 for w in caught if w.category.__name__ == 'CacheWarning')}")
print(" | ".join(out))
"""


@needs_cc
def test_d2_rebuild_after_first_use_stays_consistent_with_the_loaded_code(tmp_path):
    """After the first key computation the digest is kept per module object: the same and a
    new node class keep the old key and are served the loaded (old) code's result; the next
    process runs the new binary."""
    ext = tmp_path / "ext"
    ext.mkdir()
    H6.build_c(ext, 1.0)
    store = tmp_path / "results"
    r = subprocess.run(
        [sys.executable, "-c", SAME_PROCESS, str(ext), str(store)],
        capture_output=True,
        text=True,
        env=_env([]),
        check=True,
    )
    got = r.stdout.strip().splitlines()[-1]
    assert got == "executed 1.0 | cached 1.0 | cached 1.0 | cw=0"
    H6.node_module(tmp_path, "d2n", "r7.d2", "import amod", "amod.f()")
    nxt = H6.run_node([tmp_path, ext], "d2n", "N", store)
    assert nxt == "executed 2.0"


# =========================================================================================
# D3: Mach-O LC_UUID
# =========================================================================================
def _uuid(path: Path) -> bytes | None:
    data = path.read_bytes()
    info = _native._macho(lambda o, n: data[o : o + n], 0)
    return None if info is None else info["uuid"]


DATA_ONLY = "double v = VAL;\ndouble get(void) { return v; }\n"


@needs_cc
@pytest.mark.skipif(not DARWIN, reason="Mach-O")
def test_d3_macho_uuid_differs_for_a_data_only_change_and_is_reproducible(tmp_path):
    import _verify_model_r7_helpers as H

    a = H.cc(tmp_path, DATA_ONLY.replace("VAL", "1.5"), "liba.dylib")
    ua, ba = _uuid(a), a.read_bytes()
    b = H.cc(tmp_path, DATA_ONLY.replace("VAL", "2.5"), "liba.dylib")
    ub = _uuid(b)
    c = H.cc(tmp_path, DATA_ONLY.replace("VAL", "1.5"), "liba.dylib")
    assert ua and ub and ua != ub  # writable data enters the content-derived UUID
    assert c.read_bytes() == ba and _uuid(c) == ua


@needs_cc
@pytest.mark.skipif(not DARWIN, reason="Mach-O")
def test_d3_macho_without_lc_uuid_is_not_loaded(tmp_path):
    """graph.md: "current macOS loads no binary without one"."""
    import ctypes

    import _verify_model_r7_helpers as H

    p = H.cc(tmp_path, DATA_ONLY.replace("VAL", "1.5"), "libn.dylib", ["-Wl,-no_uuid"])
    assert _uuid(p) is None
    with pytest.raises(OSError):
        ctypes.CDLL(str(p))


# =========================================================================================
# D4: ELF without a build-id: the executable segment alone is compared
# =========================================================================================
def _tiny_elf(data_value: bytes) -> bytes:
    """A minimal ELF64 LE image: PT_LOAD R+X over [0, 0x100) (headers, padding) and PT_LOAD
    RW over [0x100, 0x108) holding ``data_value``; no PT_NOTE (no build-id)."""
    eh = bytearray(64)
    eh[:4] = b"\x7fELF"
    eh[4], eh[5], eh[6] = 2, 1, 1
    struct.pack_into("<HHIQQQIHHHHHH", eh, 16, 3, 183, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 0x100, 0x100, 0x1000)
    ph += struct.pack("<IIQQQQQQ", 1, 6, 0x100, 0x1100, 0x1100, 8, 8, 0x1000)
    img = bytes(eh) + ph
    return img + b"\0" * (0x100 - len(img)) + data_value


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-6: an ELF image without a GNU build-id is identified by its first executable "
    "segment only; two builds differing in .data (or .rodata under -z separate-code) get the "
    "same identity, so the R6-5 check passes a stale loaded image",
)
def test_d4_elf_without_build_id_two_builds_differing_in_data_collide():
    a, b = _tiny_elf(struct.pack("<d", 1.5)), _tiny_elf(struct.pack("<d", 2.5))
    assert a != b
    ia = _native.image_id_of_bytes(a, "elf-text:")
    ib = _native.image_id_of_bytes(b, "elf-text:")
    assert ia is not None and ia.startswith("elf-text:")
    assert ia != ib, ia


# =========================================================================================
# C2: corrupt records (R6-6)
# =========================================================================================
def _stored(tmp_path: Path) -> tuple[ResultStore, str, Path]:
    st = ResultStore(tmp_path / "results")
    key = "cd" + "0" * 62
    st.put(key, {"key": key, "x": 1.5, "y": [1, 2]})
    return st, key, tmp_path / "results" / key[:2] / f"{key}.json"


@pytest.mark.parametrize(
    "edit",
    ["NaN", "Infinity", "-Infinity", "1e999", "-1e999", "bigint", "bad_utf8"],
)
def test_c2_corrupt_record_raises_corrupt_result_error(tmp_path, edit):
    st, key, p = _stored(tmp_path)
    raw = p.read_bytes()
    if edit == "bigint":
        raw = raw.replace(b"1.5", b"1" * 5000, 1)
    elif edit == "bad_utf8":
        raw = raw.replace(b"1.5", b'"\xff\xfe"', 1)
    else:
        raw = raw.replace(b"1.5", edit.encode(), 1)
    p.write_bytes(raw)
    with pytest.raises(CorruptResultError):
        st.get(key)


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-7: a deeply nested stored record raises RecursionError from json.loads, not "
    "CorruptResultError (loud; wrong exception type, as R6-6 was)",
)
def test_c2_deeply_nested_record_raises_corrupt_result_error(tmp_path):
    st, key, p = _stored(tmp_path)
    p.write_bytes(p.read_bytes().replace(b"1.5", b"[" * 100_000 + b"]" * 100_000, 1))
    try:
        st.get(key)
    except CorruptResultError:
        return
    except RecursionError as e:
        raise AssertionError(f"RecursionError escaped: {e}") from None
    raise AssertionError("served")


# =========================================================================================
# B: owners (R6-2)
# =========================================================================================
def _ovl(v: float) -> dict[str, str | bytes]:
    return {
        "ovl7/__init__.py": "",
        "ovl7/mod.py": "from ovl7.helper import V\n",
        "ovl7/helper.py": f"V = {v}\n",
    }


def test_b1_either_of_two_owners_upgraded_between_processes_reruns(tmp_path):
    target, nodes = tmp_path / "t", tmp_path / "nodes"
    nodes.mkdir()
    H6.make_dist(target, "ovl7", "1.0", _ovl(1.0))
    H6.make_dist(target, "ovl7extra", "1.0", _ovl(1.0))
    H6.node_module(nodes, "b1n", "r7.b1", "import ovl7.mod", "ovl7.mod.V")
    store = tmp_path / "results"
    got = [H6.run_node([nodes, target], "b1n", "N", store)]
    H6.make_dist(target, "ovl7", "2.0", _ovl(2.0))  # the first owner upgraded
    got.append(H6.run_node([nodes, target], "b1n", "N", store))
    H6.make_dist(target, "ovl7extra", "3.0", _ovl(3.0))  # then the second
    got.append(H6.run_node([nodes, target], "b1n", "N", store))
    assert got == ["executed 1.0", "executed 2.0", "executed 3.0"]


MID_PROCESS = r"""
import importlib, json, sys
from pathlib import Path
import _verify_model_r6_helpers as H6
t = Path(sys.argv[1]); sys.path.insert(0, str(t))
from aeroforge.graph import node as N
files = {"ovl7/__init__.py": "", "ovl7/a.py": "X = 1\n", "ovl7/b.py": "Y = 2\n"}
H6.make_dist(t, "ovl7", "1.0", files)
importlib.import_module("ovl7.a")
o1 = N._module_origin("ovl7.a")                    # indexes the directory
H6.make_dist(t, "ovl7extra", "1.0", files)          # a second owner installed mid-process
importlib.invalidate_caches()
importlib.import_module("ovl7.b")                   # first imported after that
o2 = N._module_origin("ovl7.b")
print(json.dumps([sorted(o[0] for o in o1.get("owners", [[o1["dist"]]])),
                  sorted(o[0] for o in o2.get("owners", [[o2["dist"]]]))]))
"""


def test_b2_owner_installed_mid_process_enters_later_origins(tmp_path):
    target = tmp_path / "t"
    target.mkdir()
    r = subprocess.run(
        [sys.executable, "-c", MID_PROCESS, str(target)],
        capture_output=True,
        text=True,
        env=_env([]),
        check=True,
    )
    assert json.loads(r.stdout.strip().splitlines()[-1]) == [["ovl7"], ["ovl7", "ovl7extra"]]


# =========================================================================================
# E: key schema /7
# =========================================================================================
class _S(BaseModel):
    a: float = 1.0


def _node(version: str = "1", k: float = 1.0) -> type[AnalysisNode]:
    class N(AnalysisNode):
        type_id, produces, settings_model = "r7.e", V.Val, _S
        K = k
        locals()["version"] = version

        def run(self, ctx):
            return V.Val(value=self.K)

    return N


def _k(n: type[AnalysisNode], settings: dict | None = None) -> str:
    eng = Engine(AnalysisGraph([NodeSpec("n", n, settings=settings or {})]), model_loader=None)
    return eng.compute_inputs({})[0]["n"].key


def test_e2_each_input_class_changes_the_key(monkeypatch):
    base = _k(_node())
    assert _k(_node()) == base
    assert _k(_node(), {"a": 2.0}) != base  # parameter
    assert _k(_node(k=2.0)) != base  # node code / constants
    assert _k(_node(version="2")) != base  # declared version
    monkeypatch.setattr(engine_mod, "KEY_SCHEMA", "aeroforge.graph.key/6")
    assert _k(_node()) != base  # schema


_G = "from ovl7.helper import V\n\ndef g():\n    return V\n"


@needs_cc
def test_e2_binary_and_owner_record_change_the_key(tmp_path):
    """A reached project extension's bytes and an owning distribution's RECORD enter the key
    (computed in fresh processes)."""
    ext, nodes, target = tmp_path / "ext", tmp_path / "nodes", tmp_path / "t"
    ext.mkdir()
    nodes.mkdir()
    H6.build_c(ext, 1.0)
    H6.make_dist(target, "ovl7", "1.0", {**_ovl(1.0), "ovl7/mod.py": _G})
    (nodes / "e2n.py").write_text(
        textwrap.dedent("""
        import _verify_graph_nodes as V, amod, ovl7.mod
        from aeroforge.graph import AnalysisNode
        class N(AnalysisNode):
            type_id, version, produces = "r7.e2", "1", V.Val
            def run(self, ctx):
                return V.Val(value=amod.f() + ovl7.mod.g())
    """)
    )
    script = (
        "import e2n\nfrom aeroforge.graph import AnalysisGraph, Engine, NodeSpec\n"
        "print(Engine(AnalysisGraph([NodeSpec('n', e2n.N)]), model_loader=None)"
        ".compute_inputs({})[0]['n'].key)"
    )
    k0 = _py(script, [nodes, ext, target])
    assert _py(script, [nodes, ext, target]) == k0
    H6.build_c(ext, 2.0)
    k1 = _py(script, [nodes, ext, target])
    # RECORD changes, file bytes identical (a re-packaged wheel): METADATA version only
    H6.make_dist(target, "ovl7", "1.0.post1", {**_ovl(1.0), "ovl7/mod.py": _G})
    k2 = _py(script, [nodes, ext, target])
    assert len({k0, k1, k2}) == 3


STABLE = r"""
import math, struct, functools, numpy as np, amod, _verify_graph_nodes as V
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
NANP = struct.unpack("<d", struct.pack("<Q", 0x7FF8000000000003))[0]
class N(AnalysisNode):
    type_id, version, produces = "r7.e3", "1", V.Val
    S = {"b", "a", 3, (1, "x"), frozenset({"q", "p"})}
    F = frozenset({1.5, -0.0, "z", None})
    D = {"z": 1, "a": [NANP, -math.nan, math.inf]}
    C = (len, np.add, amod.f, functools.partial(np.multiply, 2.0), np.float64)
    A = np.arange(5.0)
    def run(self, ctx):
        return V.Val(value=0.0)
print(Engine(AnalysisGraph([NodeSpec("n", N)]), model_loader=None).compute_inputs({})[0]["n"].key)
"""


@needs_cc
def test_e3_key_is_stable_across_processes_and_hash_seeds(tmp_path):
    H6.build_c(tmp_path, 1.0)
    keys = {_py(STABLE, [tmp_path], seed) for seed in ("0", "1", "random", "12345")}
    assert len(keys) == 1, keys
