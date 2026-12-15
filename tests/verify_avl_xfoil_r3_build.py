"""Round-3 re-check: Windows notes W1/W2, the aarch64 XFOIL build (W4) and cache-key
soundness of AVL/XFOIL results (new K1).

Expectations R3-6 and R3-8 were written before these checks ran. The W4 byte-identity check on
macOS arm64 and the -O0 rebuild were run by hand in scratch tools directories; they need a second build, so they
are not repeated here.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path

import pytest
from _bash import bash
from _same_program import same_program

from aeroforge.solvers import execute, execution
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter
from aeroforge.solvers.aero.xfoil import XfoilAdapter

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "scripts" / "build_xfoil.sh").read_text()
XF_CONFIG = ROOT / ".tools/build/xfoil/Xfoil/plotlib/config.make.gfortranDP"


class _Out:
    def __init__(self, s):
        self.stdout = s


# ============================================================================ W1, W2
@pytest.mark.parametrize("field,expected", [
    ("12,345 K", 12345 * 1024), ("12.345 K", 12345 * 1024), ("12 345 K", 12345 * 1024),
    ("12 345 K", 12345 * 1024), ("12 345 K", 12345 * 1024),
    ("N/A", None), ("", None),
])
def test_w1_tasklist_memory_field(monkeypatch, field, expected):
    monkeypatch.setattr(execution, "_IS_WINDOWS", True)
    monkeypatch.setattr(execution.subprocess, "run",
                        lambda *a, **k: _Out(f'"avl.exe","1234","Console","1","{field}"\r\n'))
    assert execution._rss_bytes(1234) == expected


@pytest.mark.parametrize("pathext", [".COM;.EXE;.BAT;.CMD", ".com;.exe", " .EXE ; .BAT "])
def test_w2_exe_found_before_the_bare_name(monkeypatch, tmp_path, pathext):
    (tmp_path / "bin").mkdir()
    for n in ("avl", "avl.exe"):
        p = tmp_path / "bin" / n
        p.write_text("x")
        p.chmod(0o755)
    monkeypatch.setattr(execution, "_IS_WINDOWS", True)
    monkeypatch.setattr(execution, "tools_dir", lambda: tmp_path)
    monkeypatch.setenv("PATHEXT", pathext)
    assert execution.find_executable("avl").name == "avl.exe"
    assert execution._exe_names("avl")[-1] == "avl"


# ============================================================================ W4
def _plotlib_flags(machine: str, target: str | None = None) -> tuple[str, str]:
    """Evaluate the script's MARCH/PLT_* lines with ``uname -m`` stubbed to ``machine`` and the
    C compiler's ``-dumpmachine`` to ``target`` (``None``: a compiler without that option)."""
    lines = [ln for ln in SCRIPT.splitlines()
             if ln.startswith(("case \"$(\"$CC\" -dumpmachine", "PLT_FFLAGS=", "PLT_CFLAGS="))]
    assert len(lines) == 3, lines
    cc = f'echo "{target}"' if target is not None else "return 1"
    prog = (f'uname() {{ echo "{machine}"; }}\ncc_stub() {{ {cc}; }}\nCC=cc_stub\n'
            + "\n".join(lines) + '\nprintf "%s\\n%s\\n" "$PLT_FFLAGS" "$PLT_CFLAGS"\n')
    out = subprocess.run([bash(), "-c", prog], capture_output=True, text=True, check=True)
    f, c = out.stdout.splitlines()
    return f, c


def _assert_flags(f: str, c: str, m64: bool) -> None:
    assert ("-m64" in f.split()) is m64 and ("-m64" in c.split()) is m64
    # numerical flags identical on every architecture: upstream's without -m64
    assert [t for t in f.split() if t != "-m64"] == ["-O2", "-fdefault-real-8"]
    assert [t for t in c.split() if t != "-m64"] == ["-O2", "-DUNDERSCORE", "-I/usr/X11/include"]


@pytest.mark.parametrize("target,m64", [
    ("x86_64-pc-linux-gnu", True), ("x86_64-apple-darwin25.2.0", True),
    ("x86_64-w64-mingw32", True), ("arm64-apple-darwin25.2.0", False),
    ("aarch64-linux-gnu", False), ("aarch64-w64-windows-gnu", False),
    ("i686-w64-mingw32", False)])
def test_w4_m64_only_for_an_x86_64_compiler_target(target, m64):
    # `uname -m` is stubbed to the other answer: the compiler's target decides
    _assert_flags(*_plotlib_flags("aarch64" if m64 else "x86_64", target), m64)


def test_w4_msys2_on_windows_arm64_gets_no_m64():
    # MSYS2 on Windows arm64: the MSYS runtime is x86_64 (`uname -m`), clang builds for aarch64
    _assert_flags(*_plotlib_flags("x86_64", "aarch64-w64-windows-gnu"), False)


@pytest.mark.parametrize("machine,m64", [("x86_64", True), ("amd64", True), ("AMD64", True),
                                         ("arm64", False), ("aarch64", False),
                                         ("i686", False)])
def test_w4_m64_only_on_x86_64(machine, m64):
    # a compiler without -dumpmachine: `uname -m` decides, as before
    _assert_flags(*_plotlib_flags(machine), m64)


def test_w4_xfoil_program_flags_are_not_overridden():
    # Only plotlib gets FFLAGS/CFLAGS on the command line; XFOIL's own Makefile_gfortran flags
    # (-O ... -fdefault-real-8) are untouched (the make line for bin/ passes CHK only).
    make_bin = SCRIPT[SCRIPT.index('( cd "$src/bin"'):]
    make_bin = make_bin[:make_bin.index(")")]
    assert "FFLAGS" not in make_bin and "CFLAGS" not in make_bin


@pytest.mark.skipif(not XF_CONFIG.exists(), reason="XFOIL build tree not present")
def test_w4_guard_matches_upstream_and_rejects_a_changed_line(tmp_path):
    guard = next(ln for ln in SCRIPT.splitlines() if "grep -q '^FFLAGS" in ln).strip()
    cfg = XF_CONFIG.read_text()

    def run(text):
        (tmp_path / "config.make").write_text(text)
        return subprocess.run([bash(), "-c", guard.rstrip(" \\") + " && echo OK || echo BAD"],
                              cwd=tmp_path, capture_output=True, text=True).stdout.strip()

    assert run(cfg) == "OK"
    upstream = "FFLAGS  = -m64 -O2 $(DP)"
    assert upstream in cfg
    assert run(cfg.replace(upstream, "FFLAGS  = -m64 -O3 $(DP)")) == "BAD"
    assert run(cfg.replace(upstream, "FFLAGS  = -O2 $(DP) -ffast-math")) == "BAD"


# ============================================================================ K1
def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


_K1 = ("K1 (low, latent): AVL/XFOIL results carry only the banner version ('3.52'/'6.99'); no "
       "digest of the executable, its build flags or AeroForge's XFOIL patch, and the AVL "
       "translation has no version. A rebuilt or patched binary, or a changed avl.py "
       "translation, leaves the aero-table inputs_hash and any SolverIdentity-based graph key "
       "unchanged")


@pytest.mark.skipif(not AvlAdapter().detect().available, reason="AVL binary not built")
def test_k1_avl_result_identifies_its_binary_and_translation():
    av = AvlAdapter().detect()
    o = execute(AvlAdapter(), _one_wing(), {
        "conditions": [FlightCondition(velocity=30.0, alpha=math.radians(2.0))],
        "derivatives": False, "convergence": False})
    blob = json.dumps(o.to_json_dict(), default=str)
    assert hasattr(avl, "TRANSLATION_VERSION")
    assert _sha(Path(av.location)) in blob


@pytest.mark.skipif(not XfoilAdapter().detect().available, reason="XFOIL binary not built")
def test_k1_xfoil_result_identifies_its_binary():
    av = XfoilAdapter().detect()
    o = execute(XfoilAdapter(), {"naca": "0012"},
                {"alpha": [0.0, math.radians(2.0)], "reynolds": 1e6, "mach": 0.0})
    assert _sha(Path(av.location)) in json.dumps(o.to_json_dict(), default=str)


@pytest.mark.skipif(not AvlAdapter().detect().available, reason="AVL binary not built")
def test_k1_aero_table_hash_changes_with_the_binary(monkeypatch, tmp_path):
    # Two executables with the same banner and the same results (the second is a wrapper that
    # starts the first) must not share an inputs_hash, since the key cannot know they agree.
    from aeroforge.solvers.aero.database import build_aero_table

    real = Path(AvlAdapter().detect().location)
    kw = dict(alpha=[0.0, math.radians(2.0)], beta=[0.0], mach=[0.1],
              options={"nchord": 4, "nspan": 8})
    h1 = build_aero_table("avl", _one_wing(), **kw)["provenance"]["inputs_hash"]
    (tmp_path / "bin").mkdir()
    wrapper = same_program(real, tmp_path / "bin", "avl")
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path))
    assert AvlAdapter().detect().location == str(wrapper)
    assert _sha(wrapper) != _sha(real)
    h2 = build_aero_table("avl", _one_wing(), **kw)["provenance"]["inputs_hash"]
    assert h1 != h2


def _one_wing():
    from aero_canonical import rectangular_wing
    return rectangular_wing()


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="premise superseded: #31 added a resolver (service/plugins.py "
                          "AdapterRegistryCatalog); K1 is fixed there, see "
                          "test_r8_k1_same_banner_different_executables_get_different_keys")
def test_k1_no_graph_or_store_consumer_keys_avl_or_xfoil_yet():
    # Basis of K1's "latent" severity (R3-8): on this branch nothing caches AVL/XFOIL results;
    # the aero table records inputs_hash as provenance only.
    src = {p: p.read_text() for p in (ROOT / "python/aeroforge").rglob("*.py")}
    readers = [str(p.relative_to(ROOT)) for p, t in src.items()
               if re.search(r"\binputs_hash\b", t) and ("load" in t or "lookup" in t)
               and p.name not in ("database.py", "base.py", "registry.py")]
    # implementations of graph.node.SolverResolver (the Protocol itself lives in node.py)
    resolvers = [str(p.relative_to(ROOT)) for p, t in src.items()
                 if re.search(r"def resolve\(self, capability", t) and p.name != "node.py"]
    assert not resolvers, resolvers
    assert not readers, readers


# ---------------------------------------------------------------------------------------------
# R8 (maintainer ruling at the merge of main, 2026-12-11): since #31 the service's registry
# resolver serves AVL/XFOIL to graph nodes, so K1 is live. The resolver now puts the executable's
# SHA-256 into SolverIdentity.version. Two executables that print the same banner must give
# different identities, and so different node cache keys.
# ---------------------------------------------------------------------------------------------
def _wrapper(tmp_path: Path, tag: str, target: str) -> Path:
    d = tmp_path / tag / "bin"
    d.mkdir(parents=True)
    return same_program(target, d, "avl", tag)


def test_r8_k1_same_banner_different_executables_get_different_keys(monkeypatch, tmp_path):
    from typing import Annotated

    from pydantic import BaseModel

    from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
    from aeroforge.model import Aircraft
    from aeroforge.model.quantity import Q
    from aeroforge.service.plugins import AdapterRegistryCatalog
    from aeroforge.solvers import default_registry
    from aeroforge.testing import example_aircraft_dict

    real = AvlAdapter().detect()
    if not real.available:
        pytest.skip("AVL binary not built")

    class Out(BaseModel):
        cl: Annotated[float, Q("1")]

    class AvlUser(AnalysisNode):
        type_id = "test.r8_k1_avl_user"
        version = "1"
        produces = Out
        solver = "aero_coefficients"

        def run(self, ctx):  # never executed: only keys are computed
            raise AssertionError("not run")

    resolver = AdapterRegistryCatalog(default_registry()).resolver()
    graph = AnalysisGraph([NodeSpec("n", AvlUser, solver="avl")])
    model = Aircraft.model_validate(example_aircraft_dict())
    ident, keys = {}, {}
    for tag in ("a", "b"):  # same program and banner; the files differ in one comment
        w = _wrapper(tmp_path, tag, str(real.location))
        monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path / tag))
        av = AvlAdapter().detect()
        assert av.location == str(w) and av.version == real.version  # same banner
        r = resolver.resolve("aero_coefficients", "avl")
        ident[tag] = r.identity
        keys[tag] = Engine(graph, solvers=resolver).compute_inputs(model)[0]["n"].key
        digest = hashlib.sha256(w.read_bytes()).hexdigest()
        assert r.identity == type(r.identity)("avl", f"{real.version}+sha256:{digest}")
    assert ident["a"].version != ident["b"].version
    assert keys["a"] != keys["b"]
    # stable for one executable: resolving the same build again gives the same key
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path / "a"))
    assert Engine(graph, solvers=resolver).compute_inputs(model)[0]["n"].key == keys["a"]


def test_r8_k1_in_process_solvers_keep_the_bare_banner():
    from aeroforge.service.plugins import (
        AdapterRegistryCatalog,
        display_solver_version,
        solver_identity_version,
    )
    from aeroforge.solvers import default_registry

    cat = AdapterRegistryCatalog(default_registry())
    if not cat.registry.get("asb.vlm").detect().available:
        pytest.skip("aero extra not installed")
    r = cat.resolve("aero_coefficients", "asb.vlm")
    assert "+sha256:" not in r.identity.version
    assert r.identity.version == cat.registry.get("asb.vlm").detect().version
    v = solver_identity_version("3.52", "0123456789abcdef" * 4)
    assert v == "3.52+sha256:" + "0123456789abcdef" * 4
    assert display_solver_version(v) == "3.52+sha256:0123456789ab…"
    assert display_solver_version("4.2.10") == "4.2.10"
