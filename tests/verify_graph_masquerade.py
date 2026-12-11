"""Independent re-check of PR #52: objects that pass for modules (cffi ``Lib``, synthetic).

Every case runs in a fresh process (masquerading entries stay out of the test session).
The stale-key rule checked throughout: two runs whose implementation keys are equal must
give equal results; a node may instead be uncacheable, but only with a reason that names
what it could not key.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

import _verify_model_r6_helpers as H6
import pytest

HERE = Path(__file__).parent
needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")
DYLIB = ".dylib" if sys.platform == "darwin" else ".so"


def _py(script: str, paths: tuple[Path, ...] = ()) -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


def _cc(args: list[str]) -> None:
    subprocess.run(["cc", *args], check=True, capture_output=True)


def _assert_never_stale(runs: list[dict[str, Any]], what: str) -> None:
    """Equal keys imply equal results; uncacheable runs must say why."""
    for r in runs:
        if r["impl"].get("code") is None:
            assert r["impl"].get("uncacheable"), f"{what}: no key and no reason: {r}"
    keyed = [r for r in runs if r["impl"].get("code") is not None]
    for a in keyed:
        for b in keyed:
            if a["impl"]["code"] == b["impl"]["code"]:
                assert a["value"] == b["value"], f"{what}: STALE key {a['impl']['code']}"


# =========================================================================================
# E2: realistic imports that crashed on main (argon2-cffi, cryptography)
# =========================================================================================
REALISTIC = r"""
import json, sys, types
MODE = sys.argv[1] if len(sys.argv) > 1 else ""
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N

class Plain(AnalysisNode):
    type_id, version, produces = "vm.plain", "1", V.Val
    def run(self, ctx):
        return V.Val(value=1.0)

before = N.implementation_identity(Plain)
for name in IMPORTS:
    __import__(name)
masq = sorted(
    n for n, m in list(sys.modules.items())
    if isinstance(m, types.ModuleType) and not issubclass(type(m), types.ModuleType)
)
EXTRA
class Plain2(AnalysisNode):  # defined after the masquerading import: crashed on main
    type_id, version, produces = "vm.plain2", "1", V.Val
    def run(self, ctx):
        return V.Val(value=1.0)
N.loaded_project_extension_files()
print(json.dumps({
    "masq": masq,
    "before": before,
    "after": N.implementation_identity(Plain),
    "plain2": N.implementation_identity(Plain2),
    "extra": extra(),
}))
"""


def _realistic(imports: list[str], extra: str = "def extra():\n    return None\n") -> Any:
    script = REALISTIC.replace("IMPORTS", repr(imports)).replace("EXTRA", extra)
    return _py(script)


def test_argon2_password_hashing_then_node_classes_and_keys():
    pytest.importorskip("argon2")
    extra = (
        "import argon2\n"
        "argon2.PasswordHasher().hash('pw')\n"
        "class Hashes(AnalysisNode):\n"
        "    type_id, version, produces = 'vm.argon', '1', V.Val\n"
        "    def run(self, ctx):\n"
        "        return V.Val(value=float(len(argon2.PasswordHasher().hash('pw'))))\n"
        "def extra():\n"
        "    return N.implementation_identity(Hashes)\n"
    )
    got = _realistic(["argon2"], extra)
    assert "_argon2_cffi_bindings._ffi.lib" in got["masq"]
    # an unrelated node's key does not depend on the masquerading import
    assert got["before"] == got["after"] and got["after"]["code"]
    assert got["plain2"]["code"]
    # a node using argon2 is keyed, or uncacheable with a named reason; never a crash
    assert got["extra"].get("code") or got["extra"].get("uncacheable")


def test_cryptography_openssl_lib_does_not_crash_and_key_covers_or_refuses():
    pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    extra = (
        "from cryptography.hazmat.primitives.asymmetric import ed25519\n"
        "from cryptography.hazmat.bindings._rust import _openssl\n"
        "olib = sys.modules['_openssl.lib']\n"
        "SEED = bytes(32)\n"
        "class Signs(AnalysisNode):\n"
        "    type_id, version, produces = 'vm.sign', '1', V.Val\n"
        "    def run(self, ctx):\n"
        "        k = ed25519.Ed25519PrivateKey.from_private_bytes(SEED)\n"
        "        return V.Val(value=float(k.sign(b'm')[0]))\n"
        "class CallsLib(AnalysisNode):\n"
        "    type_id, version, produces = 'vm.olib', '1', V.Val\n"
        "    def run(self, ctx):\n"
        "        return V.Val(value=float(olib.OPENSSL_VERSION_NUMBER))\n"
        "def extra():\n"
        "    out = {}\n"
        "    for c in (Signs, CallsLib):\n"
        "        out[c.__name__] = N.implementation_identity(c)\n"
        "        try:\n"
        "            out[c.__name__ + '_globals'] = json.loads(json.dumps(\n"
        "                N._identity_doc(c)['attrs']['run']['globals'], default=str))\n"
        "        except Exception as e:\n"
        "            out[c.__name__ + '_globals'] = repr(e)\n"
        "    return out\n"
    )
    got = _realistic(["cryptography.hazmat.primitives.asymmetric.ed25519"], extra)
    assert "_openssl.lib" in got["masq"]
    assert got["before"] == got["after"] and got["after"]["code"]
    assert got["plain2"]["code"]
    ex = got["extra"]
    for name in ("Signs", "CallsLib"):
        impl = ex[name]
        if impl.get("code") is None:
            assert impl.get("uncacheable"), (name, impl)
    # Signs is keyed through the installed distribution (the Rust binary that holds
    # ``_openssl``), or refused with a reason
    if ex["Signs"].get("code"):
        assert "cryptography" in json.dumps(ex["Signs_globals"]), ex["Signs_globals"]
    # CallsLib reaches ``_openssl.lib`` itself: its holder is a submodule of the Rust
    # binary, not a registered extension *file*; it must be refused with a named reason
    # (or keyed by a binary that names cryptography)
    if ex["CallsLib"].get("code") is None:
        assert "_openssl.lib" in ex["CallsLib"]["uncacheable"]
    else:
        assert "cryptography" in json.dumps(ex["CallsLib_globals"]), ex["CallsLib_globals"]


# =========================================================================================
# E3a: a project-built cffi module (API mode): a rebuild with a changed C body
# =========================================================================================
CFFI_NODE = r"""
import json
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from _vmc import lib
from _vmc.lib import f as imported_f
bound_f = lib.f

class ViaLib(AnalysisNode):
    type_id, version, produces = "vm.cffi.lib", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(lib.f(10)))

class ViaBound(AnalysisNode):
    type_id, version, produces = "vm.cffi.bound", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(bound_f(10)))

class ViaImported(AnalysisNode):
    type_id, version, produces = "vm.cffi.imp", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(imported_f(10)))

class ViaConst(AnalysisNode):
    type_id, version, produces = "vm.cffi.const", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(lib.K))

class Unrelated(AnalysisNode):  # reaches no cffi object at all
    type_id, version, produces = "vm.cffi.none", "1", V.Val
    def run(self, ctx):
        return V.Val(value=1.0)

out = {}
for c in (ViaLib, ViaBound, ViaImported, ViaConst, Unrelated):
    out[c.__name__] = {"impl": N.implementation_identity(c), "value": c().run(None).value}
print(json.dumps(out))
"""


def _build_cffi(dest: Path, body: str, k: int, link: str | None = None) -> None:
    cffi = pytest.importorskip("cffi")
    ffi = cffi.FFI()
    ffi.cdef("int f(int);\n#define K ...")
    ffi.set_source("_vmc", body + f"\n#define K {k}\n")
    src = dest / "_vmc_src.c"
    ffi.emit_c_code(str(src))
    tmp = dest / "_vmc.tmp"
    args = ["-shared", "-fPIC", "-I", sysconfig.get_paths()["include"], "-o", str(tmp), str(src)]
    if sys.platform == "darwin":
        args += ["-undefined", "dynamic_lookup"]
    if link:
        args += ["-L", str(dest), f"-l{link}", f"-Wl,-rpath,{dest}"]
    _cc(args)
    src.unlink()
    os.replace(tmp, dest / ("_vmc" + H6.EXT))


@needs_cc
def test_project_cffi_rebuild_with_changed_c_body_changes_every_key(tmp_path: Path):
    runs = []
    for body, k in (
        ("static int f(int x) { return x + 1; }", 7),
        ("static int f(int x) { return x + 2; }", 7),  # only the function body
        ("static int f(int x) { return x + 2; }", 8),  # only the constant
    ):
        _build_cffi(tmp_path, body, k)
        runs.append(_py(CFFI_NODE, (tmp_path,)))
    for name in ("ViaLib", "ViaBound", "ViaImported", "ViaConst"):
        rs = [r[name] for r in runs]
        _assert_never_stale(rs, name)
        # with ffi declared, these must be cacheable (the fix's claim)
        assert all(r["impl"].get("code") for r in rs), (name, rs)
        # every rebuild changes the key (the binary is keyed)
        assert len({r["impl"]["code"] for r in rs}) == 3, (name, rs)
    assert [r["ViaLib"]["value"] for r in runs] == [11.0, 12.0, 12.0]
    assert [r["ViaConst"]["value"] for r in runs] == [7.0, 7.0, 8.0]


#: Blocking findings of this re-check, kept as strict xfails so the gate stays meaningful;
#: the fix round must make them pass and remove the marker (strict: an XPASS fails).
BLOCKING_CFFI_IMAGE = pytest.mark.xfail(
    strict=True,
    reason="BLOCKING (PR #52 re-check): cffi allocates its module's PyModuleDef on the heap, "
    "so module_def_address() -> address_info() is None for a cffi extension; "
    "_module_links() then returns [] and _check_loaded_module() 'cannot tell', silently. "
    "Same key, different result.",
)


@needs_cc
@BLOCKING_CFFI_IMAGE
def test_project_cffi_wrapping_a_project_library_rebuilt_alone(tmp_path: Path):
    """The cffi module links a project shared library; only the library is rebuilt.
    A plain C extension linking the same library is keyed with ``links`` (R7-4)."""
    lib = tmp_path / f"libvmcore{DYLIB}"
    runs = []
    for k in (1, 2):
        core = tmp_path / "core.c"
        core.write_text(f"int core(int x) {{ return x * {k}; }}\n")
        tmp = tmp_path / "core.tmp"
        args = ["-shared", "-fPIC", "-o", str(tmp), str(core)]
        if sys.platform == "darwin":
            args += ["-install_name", str(lib)]
        _cc(args)
        os.replace(tmp, lib)
        if k == 1:  # the cffi module is built once, against the first library
            _build_cffi(
                tmp_path,
                "int core(int);\nstatic int f(int x) { return core(x); }",
                7,
                link="vmcore",
            )
        runs.append(_py(CFFI_NODE, (tmp_path,)))
    for name in ("ViaLib", "ViaBound", "ViaImported"):
        rs = [r[name] for r in runs]
        assert [r["value"] for r in rs] == [10.0, 20.0]
        _assert_never_stale(rs, name)


REBUILT_AFTER_IMPORT = r"""
import json, os, sys
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from _vmc import lib
if sys.argv[-1] == "rebuild":  # a rebuild while the process (a notebook kernel) runs
    os.replace(NEXT, CUR)

class ViaLib(AnalysisNode):
    type_id, version, produces = "vm.cffi.r65", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(lib.f(10)))

print(json.dumps({"impl": N.implementation_identity(ViaLib), "value": ViaLib().run(None).value}))
"""


@needs_cc
@BLOCKING_CFFI_IMAGE
def test_project_cffi_rebuilt_after_import_is_not_stored_under_the_new_key(tmp_path: Path):
    """R6-5 for a cffi module: imported (v1), rebuilt on disk (v2), then keyed. A plain C
    extension is refused here ('the loaded binary ... is not the file on disk'); the cffi
    module must be refused too, or its key must differ from a fresh v2 process's."""
    cur = tmp_path / ("_vmc" + H6.EXT)
    nxt = tmp_path / "next"
    nxt.mkdir()
    _build_cffi(nxt, "static int f(int x) { return x + 2; }", 7)
    _build_cffi(tmp_path, "static int f(int x) { return x + 1; }", 7)
    script = REBUILT_AFTER_IMPORT.replace("NEXT", repr(str(nxt / cur.name))).replace(
        "CUR", repr(str(cur))
    )
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join([str(tmp_path), str(HERE), env.get("PYTHONPATH", "")])

    def run(*args: str) -> Any:
        r = subprocess.run(
            [sys.executable, "-c", script, *args], capture_output=True, text=True, env=env
        )
        assert r.returncode == 0, r.stderr[-3000:]
        return json.loads(r.stdout.strip().splitlines()[-1])

    a = run("rebuild")  # runs v1, file on disk is now v2
    b = run("fresh")  # a later process: v2
    assert [a["value"], b["value"]] == [11.0, 12.0]
    _assert_never_stale([a, b], "ViaLib")


# =========================================================================================
# E3b: synthetic pretend-modules whose class attribute changes between processes
# =========================================================================================
FAKE_NODE = r"""
import json, sys, types, dataclasses
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
import fakehelper  # holds GAIN; edited between processes (not the node's own module)

class Plain:
    gain = fakehelper.GAIN
    @property
    def __class__(self):
        return types.ModuleType

class Meth:
    def scale(self, x):
        return x * fakehelper.GAIN
    @property
    def __class__(self):
        return types.ModuleType

@dataclasses.dataclass(frozen=True)
class DC:
    a: float = 1.0
    G = fakehelper.GAIN  # class attribute, not a field
    def scale(self, x):
        return x * self.G
    @property
    def __class__(self):
        return types.ModuleType

class IntLike(int):
    G = fakehelper.GAIN
    @property
    def __class__(self):
        return types.ModuleType

plain, meth, dc, il = Plain(), Meth(), DC(), IntLike(3)
for n, o in (("vm_plain", plain), ("vm_meth", meth), ("vm_dc", dc), ("vm_int", il)):
    assert isinstance(o, types.ModuleType)
    sys.modules[n] = o
holder = types.ModuleType("vm_holder")
holder.fake = plain
sys.modules["vm_holder"] = holder
import vm_holder

class RPlain(AnalysisNode):
    type_id, version, produces = "vm.f.plain", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(plain.gain))

class RChain(AnalysisNode):  # through a real module: vm_holder.fake.gain
    type_id, version, produces = "vm.f.chain", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(vm_holder.fake.gain))

class RMeth(AnalysisNode):
    type_id, version, produces = "vm.f.meth", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(meth.scale(1.0)))

class RBound(AnalysisNode):
    type_id, version, produces = "vm.f.bound", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(sc(1.0)))

class RDC(AnalysisNode):
    type_id, version, produces = "vm.f.dc", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(dc.scale(1.0)))

class RInt(AnalysisNode):
    type_id, version, produces = "vm.f.int", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(il * il.G))

sc = meth.scale
out = {}
for c in (RPlain, RChain, RMeth, RBound, RDC, RInt):
    out[c.__name__] = {"impl": N.implementation_identity(c), "value": c().run(None).value}
out["registered"] = [N._registered_module(n) is None for n in ("vm_plain", "vm_dc", "vm_int")]
out["exts"] = [n for n, _ in N._loaded_extension_modules() if n.startswith("vm_")]
print(json.dumps(out))
"""


def test_pretend_modules_are_never_stale_when_a_class_attribute_changes(tmp_path: Path):
    runs = []
    for gain in (2.0, 3.0):
        (tmp_path / "fakehelper.py").write_text(f"GAIN = {gain}\n")
        runs.append(_py(FAKE_NODE, (tmp_path,)))
    for r in runs:
        assert r["registered"] == [True, True, True]
        assert r["exts"] == []
    for name in ("RPlain", "RChain", "RMeth", "RBound", "RDC", "RInt"):
        rs = [r[name] for r in runs]
        assert rs[0]["value"] != rs[1]["value"], name  # the case really changes the result
        _assert_never_stale(rs, name)


# =========================================================================================
# E3c: dlopen Libs are uncacheable with a named reason
# =========================================================================================
DLOPEN_NODE = r"""
import json
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
import cffi
inline = cffi.FFI()  # in-line ABI mode: a Python FFILibrary wrapper
inline.cdef("int core(int);")
dl = inline.dlopen(LIBPATH)
dfn = dl.core
from _vmabi import ffi as abi_ffi  # out-of-line ABI mode: a _cffi_backend.Lib
ol = abi_ffi.dlopen(LIBPATH)
ofn = ol.core

class ViaDl(AnalysisNode):
    type_id, version, produces = "vm.dl", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(dl.core(10)))

class ViaDlFn(AnalysisNode):
    type_id, version, produces = "vm.dlfn", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(dfn(10)))

class ViaOl(AnalysisNode):
    type_id, version, produces = "vm.ol", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(ol.core(10)))

class ViaOlFn(AnalysisNode):
    type_id, version, produces = "vm.olfn", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(ofn(10)))

out = {"ol_type": f"{type(ol).__module__}.{type(ol).__name__}"}
for c in (ViaDl, ViaDlFn, ViaOl, ViaOlFn):
    out[c.__name__] = {"impl": N.implementation_identity(c), "value": c().run(None).value}
print(json.dumps(out))
"""


@needs_cc
def test_dlopen_lib_is_uncacheable_with_a_named_reason(tmp_path: Path):
    cffi = pytest.importorskip("cffi")
    ffi = cffi.FFI()
    ffi.cdef("int core(int);")
    ffi.set_source("_vmabi", None)
    ffi.emit_python_code(str(tmp_path / "_vmabi.py"))
    lib = tmp_path / f"libvmdl{DYLIB}"
    runs = []
    for k in (1, 2):
        core = tmp_path / "core.c"
        core.write_text(f"int core(int x) {{ return x * {k}; }}\n")
        tmp = tmp_path / "core.tmp"
        _cc(["-shared", "-fPIC", "-o", str(tmp), str(core)])
        os.replace(tmp, lib)
        runs.append(_py(DLOPEN_NODE.replace("LIBPATH", repr(str(lib))), (tmp_path,)))
    assert runs[0]["ol_type"] == "_cffi_backend.Lib"  # the masquerading case is exercised
    for name, held in (
        ("ViaDl", "'dl'"),
        ("ViaDlFn", "'dfn'"),
        ("ViaOl", "'ol'"),
        ("ViaOlFn", "'ofn'"),
    ):
        assert [r[name]["value"] for r in runs] == [10.0, 20.0]
        for r in runs:
            impl = r[name]["impl"]
            assert impl.get("code") is None, (name, impl)
            reason = impl["uncacheable"]
            if name == "ViaOl":  # the Lib itself: names the library (not the global: nit)
                assert "cffi library" in reason and "dlopen" in reason, reason
                assert "libvmdl" in reason, reason
            else:  # FFILibrary / CData function pointer: no canonical form, global named
                assert held in reason and "cannot canonicalise" in reason, (name, reason)


# =========================================================================================
# Follow-up probe (non-blocking): a C *variable* of an API-mode Lib set at run time
# =========================================================================================
CVAR_NODE = r"""
import json
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from _vmc import lib
import cvarhelper  # sets lib.gain at import; edited between processes

class ReadsVar(AnalysisNode):
    type_id, version, produces = "vm.cvar", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(lib.f(10)))

print(json.dumps({"impl": N.implementation_identity(ReadsVar), "value": ReadsVar().run(None).value}))
"""


@needs_cc
@pytest.mark.xfail(
    strict=True,
    reason="follow-up: a C global of a cffi Lib written from Python (lib.gain = ...) is "
    "run-time state the binary key does not cover; docs say the binary 'holds every ... "
    "variable' (non-blocking for PR #52; same class as 'values copied into C statics')",
)
def test_cffi_c_variable_set_from_python_is_not_stale(tmp_path: Path):
    cffi = pytest.importorskip("cffi")
    ffi = cffi.FFI()
    ffi.cdef("int f(int); int gain;\n#define K ...")
    ffi.set_source("_vmc", "int gain = 1;\nstatic int f(int x) { return x * gain; }\n#define K 7\n")
    src = tmp_path / "_vmc_src.c"
    ffi.emit_c_code(str(src))
    args = ["-shared", "-fPIC", "-I", sysconfig.get_paths()["include"]]
    if sys.platform == "darwin":
        args += ["-undefined", "dynamic_lookup"]
    _cc([*args, "-o", str(tmp_path / ("_vmc" + H6.EXT)), str(src)])
    runs = []
    for g in (2, 3):
        (tmp_path / "cvarhelper.py").write_text(f"from _vmc import lib\nlib.gain = {g}\n")
        runs.append(_py(CVAR_NODE, (tmp_path,)))
    assert [r["value"] for r in runs] == [20.0, 30.0]
    _assert_never_stale(runs, "ReadsVar")
