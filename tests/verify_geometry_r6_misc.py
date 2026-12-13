"""Round-6 verifier (§17): R5-G2 warning (W1), R5-G4 refusal (W2), R5-L1 licence walk (L1,
L2). Criteria fixed in §17.1 before running."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import license_audit as la
import pytest
import verify_geometry_r5_licence as R5L

import aeroforge.geometry.loft as loft_mod
from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode, MeshSettings, build_mesh
from aeroforge.geometry.properties import coarsened_settings, refined_settings
from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.testing import example_aircraft

ROOT = Path(__file__).resolve().parents[1]


# ============================================================================ W1 (R5-G2)
def _run(numerical_error="richardson"):
    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode),
                                NodeSpec("props", GeometryPropertiesNode,
                                         {"numerical_error": numerical_error})]), MemoryStore())  # fmt: skip
    ac = example_aircraft()
    eng.run(ac)
    return eng.result(ac, "mesh"), eng.result(ac, "props")


def _fake_invalid_on(monkeypatch, n_triangles: set[int]):
    """The loft's whole-wing check reports 7 crossings for a wing with exactly one of these
    triangle counts (selects one level of one wing), the real verdict otherwise."""
    real = loft_mod.checked_self_intersections

    def fake(v, t):
        return 7 if len(t) in n_triangles else real(v, t)

    monkeypatch.setattr(loft_mod, "checked_self_intersections", fake)


def _wing_triangles(settings) -> int:
    m = build_mesh(example_aircraft(), settings)
    return int(m.group("main_wing").sum())


@pytest.mark.parametrize("level", ["refined", "coarse"])
def test_w1_only_another_level_invalid_is_warned_and_named(monkeypatch, level):
    s = MeshSettings()
    other = refined_settings(s) if level == "refined" else coarsened_settings(s)[0]
    n_other, n_base = _wing_triangles(other), _wing_triangles(s)
    assert n_other != n_base
    _fake_invalid_on(monkeypatch, {n_other})
    _mesh_out, props = _run()
    w = [x for x in props.warnings if f"the {level} mesh is an invalid shell" in x]
    assert len(w) == 1 and w[0].startswith("main_wing:"), props.warnings
    row = next(r for r in props.outputs["components"] if r["name"] == "main_wing")
    assert row["watertight"] is True and row["volume"] is not None
    assert row["wetted_area_numerical_error"] is None
    assert props.outputs["total_wetted_area_numerical_error"] is None
    assert props.outputs["total_wetted_area_excluded"] == []


def test_w1_base_invalid_gets_the_invalid_shell_warning_not_the_level_warning(monkeypatch):
    s = MeshSettings()
    n = {_wing_triangles(x) for x in (s, refined_settings(s), coarsened_settings(s)[0])}
    _fake_invalid_on(monkeypatch, n)  # every level of the main wing
    _, props = _run()
    assert not any("mesh is an invalid shell" in x and x.startswith("main_wing") for x in
                   props.warnings)  # fmt: skip
    assert any(x.startswith("main_wing: invalid shell") for x in props.warnings), props.warnings
    assert props.outputs["total_wetted_area_excluded"] == ["main_wing"]


def test_w1_no_level_warning_when_the_estimate_is_off(monkeypatch):
    s = MeshSettings()
    _fake_invalid_on(monkeypatch, {_wing_triangles(refined_settings(s))})
    _, props = _run("off")
    assert not any("mesh is an invalid shell" in x for x in props.warnings)


# ============================================================================ W2 (R5-G4)
_W2 = r"""
import json, sys, warnings, math
sys.path[:0] = [sys.argv[1] + '/tests', sys.argv[1] + '/validation/scripts']
from pathlib import Path
import verify_geometry_r3_numerics as V, verify_geometry_r6_oracle as O, verify_geometry_r6_cad_obs as C
from aeroforge.geometry import cad
from aeroforge.geometry.nodes import export_geometry
from aeroforge.testing import example_aircraft
tmp = Path(sys.argv[2])
cases = {
  "crossing": V._model(V._secs_panels([(0, 3.0), (100, 0.4), (230, 1.0)], foil="0012"), False),
  "mirror": V._model(V._secs_panels([(30, 3.0)], foil="0012", root=(0.0, 0.02, 0.0)), True),
  "mitre_invalid": V._model(*C.CASES["X2 kink -150"]),
}
out = {}
for name, ac in cases.items():
    r = {}
    for how in ("write_step", "export_step", "export_stp"):
        p = tmp / f"{name}_{how}.{'stp' if how.endswith('stp') else 'step'}"
        try:
            if how == "write_step":
                cad.write_step(ac, p)
            else:
                export_geometry(ac, p, fmt=how.split('_')[1])
            r[how] = "no error"
        except cad.InvalidShellError as e:
            r[how] = "InvalidShellError: " + str(e)[:200]
        r[how + "_file"] = p.exists()
    p = tmp / f"{name}_allowed.step"
    with warnings.catch_warnings(record=True) as wl:
        warnings.simplefilter("always")
        export_geometry(ac, p, fmt="step", allow_invalid=True)
    r["allowed_file"] = p.exists() and p.stat().st_size > 0
    r["allowed_warnings"] = [w.category.__name__ for w in wl]
    out[name] = r
p = tmp / "valid.step"
with warnings.catch_warnings(record=True) as wl:
    warnings.simplefilter("always")
    cad.write_step(example_aircraft(), p)
out["valid"] = {"file": p.exists(), "warnings": [w.category.__name__ for w in wl]}
print("W2JSON " + json.dumps(out), flush=True)
"""


@pytest.fixture(scope="module")
def w2(tmp_path_factory):
    if importlib.util.find_spec("OCP") is None:
        pytest.skip("no OCP")
    tmp = tmp_path_factory.mktemp("w2")
    r = subprocess.run([sys.executable, "-I", "-c", _W2, str(ROOT), str(tmp)],
                       capture_output=True, text=True, timeout=900)  # fmt: skip
    assert r.returncode == 0, (r.returncode, r.stderr[-2000:])  # 139 = OCP crash
    # OCCT writes its own progress lines to the C stdout: pick ours
    (line,) = [x for x in r.stdout.splitlines() if x.startswith("W2JSON ")]
    return json.loads(line[len("W2JSON "):])


@pytest.mark.parametrize("kind", ["crossing", "mirror", "mitre_invalid"])
def test_w2_invalid_shells_are_refused_and_no_file_is_left(w2, kind):
    r = w2[kind]
    for how in ("write_step", "export_step", "export_stp"):
        assert r[how].startswith("InvalidShellError: invalid shell(s) not exported: w:"), r
        assert r[how + "_file"] is False
    if kind == "mirror":
        assert "mirror plane" in r["write_step"]
    assert r["allowed_file"] and "InvalidShellExportWarning" in r["allowed_warnings"]


def test_w2_valid_aircraft_exports_without_warning(w2):
    assert w2["valid"] == {"file": True, "warnings": []}


# ============================================================================ L1 / L2
site = R5L.site


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits: chmod cannot make a "
                    "directory unlistable on Windows (access there is an ACL)")
def test_l1_unlistable_directories_at_any_depth_are_reported(site):
    s, di, _ = site
    deep = s / "some_pkg/lib/a/b"
    deep.mkdir(parents=True)
    (deep / "libx.dylib").write_bytes(b"x")
    (s / "some_pkg/lib/a").chmod(0o300)  # traversable, not listable, two levels down
    shut = s / "some_pkg/shut"
    shut.mkdir()
    (shut / "liby.dylib").write_bytes(b"y")
    shut.chmod(0o000)  # neither
    p = R5L._problems(di)
    assert any("some_pkg/lib/a: directory cannot be listed" in x for x in p), p
    assert any("some_pkg/shut: directory cannot be listed" in x for x in p), p


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits: chmod cannot make a "
                    "directory unlistable on Windows (access there is an ACL)")
def test_l1_unlistable_top_level_package_directory_is_reported(site):
    s, di, _ = site
    (s / "some_pkg").chmod(0o300)
    p = R5L._problems(di)
    assert any("some_pkg: directory cannot be listed" in x for x in p), p


def _old_license_audit(tmp_path: Path):
    try:
        src = subprocess.run(["git", "-C", str(ROOT), "show", "1d19e5a:scripts/license_audit.py"],
                             capture_output=True, check=True).stdout  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("commit 1d19e5a not available")
    f = tmp_path / "license_audit_1d19e5a.py"
    f.write_bytes(src)
    spec = importlib.util.spec_from_file_location("license_audit_1d19e5a", f)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # its dataclasses resolve annotations through sys.modules
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.modules.pop(spec.name, None)
    return mod


def test_l2_inverted_assertion_is_stricter(site, tmp_path):
    """The implementer's inverted assertion ('the top-level link is named') fails on
    1d19e5a's licence walk and passes on 6f9054c's; the other assertion holds on both."""
    s, di, _ = site
    copy = tmp_path / "copy"
    os.rename(s / "some_pkg", copy)
    os.symlink(copy, s / "some_pkg")
    (copy / "lib" / "libevil.dylib").write_bytes(b"evil")
    old = _old_license_audit(tmp_path).check_installed_record(di, max_problems=100).problems
    new = la.check_installed_record(di, max_problems=100).problems
    for p in (old, new):
        assert any("libevil.dylib: not in RECORD" in x for x in p), p
    assert not any("some_pkg: symlinked directory" in x for x in old), old
    assert any(f"some_pkg: symlinked directory (-> {os.path.realpath(copy)})" in x for x in new)
