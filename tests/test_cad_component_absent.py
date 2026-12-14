"""The ``cad`` extra as an on-demand component (project decision 2026-12-11; issue #60).

The base installer excludes the ``cad`` extra (cadquery-ocp + vtk). T23: never sacrifice
engineering functionality to reduce installer size, so the feature stays one consented
download away. Expectations, fixed before running:

C1 With OCP/vtk/cadquery_ocp unimportable, an empty component store and every non-loopback
   network connection refused (``tests/cad_absent_plugin.py``), the core workflows' own test
   files pass: airfoils, geometry lofting and mesh export (STL/OBJ/GLB), STL/glTF reference
   import, the graph's geometry nodes, aero adapters (AeroSandbox VLM/AeroBuildup/LiftingLine,
   NeuralFoil, the built-in VLM, aero databases), AVL/XFOIL when built, dynamics, control,
   estimation, projects, the service and reports. Only CAD tests skip, and they skip because
   OCP is absent.
C2 STEP export without the component raises ``CadUnavailableError``, a typed
   ``ComponentRequiredError`` naming the component, the feature and the install command, with
   a machine-readable offer that requires user action; nothing is downloaded (the store stays
   empty) and other exports in the same process still work.
C3 STEP/IGES import without it raises ``CadImportUnavailableError`` (a ``GeometryImportError``)
   with the same offer; ``aeroforge import x.step`` exits 3 and prints the install command.
C4 A ``cad`` component the user installed (signed index, verified install; throwaway test keys)
   is activated from the local store by ``cad_available()`` with no network access, and the
   STEP/IGES worker child process receives its site directory.
C5 ``aeroforge components`` is mounted on the umbrella CLI, so the offered command exists.
C6 The real component (``scripts/components/build_wheelset.py --component cad``; skipped until it
   is built locally): its test-signed index served over loopback HTTPS installs through the
   client, NOTICES/ lands in the installed tree as the manifest's ``notice_files`` say, and with
   the development venv's OCP/vtk hidden and the network refused, ``write_step`` exports a STEP
   file using the component's OCP.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"

# The core workflows' own test files (C1). AVL/XFOIL files skip unless the solvers are built.
CORE_FILES = [
    "test_airfoil_naca6.py", "test_airfoil_section.py",
    "test_geometry_mesh.py", "test_geometry_export.py", "test_geometry_nodes.py",
    "test_geometry_import_reference.py", "test_geometry_import_formats.py", "test_geometry_cad.py",
    "test_solvers_neuralfoil.py", "test_solvers_asb3d.py", "test_solvers_vlm.py",
    "test_solvers_database.py", "test_solvers_avl.py", "test_solvers_xfoil.py",
    "test_dynamics.py", "test_control_lti.py", "test_control_pid.py", "test_estimation_filters.py",
    "test_report.py", "test_service.py", "test_project.py",
]
# Tests that need OCP; in a cad-absent session each must skip because OCP is absent.
CAD_TESTS = ("test_geometry_cad.py", "test_geometry_import_reference.py")


def _env(store: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "COV_"))}
    env.update({"AEROFORGE_COMPONENTS_DIR": str(store), "PYTHONPATH": str(TESTS),
                "MPLCONFIGDIR": str(store.parent / "mpl"), "PYTHONDONTWRITEBYTECODE": "1"})
    return env


def _run_absent(tmp_path: Path, code: str) -> subprocess.CompletedProcess[str]:
    store = tmp_path / "store"
    store.mkdir()
    script = "import cad_absent_plugin\n" + textwrap.dedent(code)
    return subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=_env(store),
                          capture_output=True, text=True, timeout=300)


def test_c1_core_workflows_pass_offline_without_cad(tmp_path):
    store = tmp_path / "store"
    store.mkdir()
    files = [str(TESTS / f) for f in CORE_FILES]
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "cad_absent_plugin", "-p", "no:cacheprovider",
         "-q", "-rs", *files],
        cwd=REPO, env=_env(store), capture_output=True, text=True, timeout=1800)
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-6000:]
    summary = [ln for ln in out.splitlines() if " passed" in ln and " in " in ln][-1]
    assert "failed" not in summary and "error" not in summary, summary
    assert int(summary.split(" passed")[0].split()[-1]) >= 300, summary
    # every CAD test that ran was skipped, and for the right reason
    skips = [ln for ln in out.splitlines() if ln.startswith("SKIPPED")]
    for ln in skips:
        if any(f in ln for f in CAD_TESTS):
            assert "OCP" in ln or "'cad'" in ln, ln
    assert any("cad component absent" in ln or "'cad' extra" in ln for ln in skips), skips
    assert not any(store.iterdir()), "nothing may be downloaded or installed"
    assert "cad-absent session" in out and "(self-check passed)" in out, out[:2000]


@pytest.mark.parametrize("disable", ["check", "connect", "block"])
def test_c1_the_plugin_refuses_to_start_when_its_guards_are_disabled(tmp_path, disable):
    """Issue #94 item 5: C1's network refusal and import block check themselves, so a guard
    replaced by a no-op (or a connect restored to the real one) fails the session instead of
    passing silently."""
    store = tmp_path / "store"
    store.mkdir()
    sabotage = {
        "check": "plugin._check = lambda addr: None",
        "connect": "import socket\nsocket.socket.connect = plugin._real_connect\n"
        "socket.socket.connect_ex = plugin._real_connect_ex",
        "block": "import sys\nsys.meta_path[:] = [f for f in sys.meta_path "
        "if not isinstance(f, plugin._BlockCad)]",
    }[disable]
    code = (
        "import cad_absent_plugin as plugin\n" + sabotage + "\n"
        "try:\n    plugin.self_check()\nexcept RuntimeError as e:\n    print('REFUSED', e)\n"
        "else:\n    print('PASSED')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env=_env(store),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "REFUSED cad_absent_plugin self-check" in proc.stdout, proc.stdout + proc.stderr


def test_c2_step_export_offers_the_component_and_downloads_nothing(tmp_path):
    proc = _run_absent(tmp_path, """
        import json
        from pathlib import Path
        from aeroforge.geometry import export_geometry
        from aeroforge.geometry.cad import CadError, CadUnavailableError, cad_available
        from aeroforge.optional import ComponentRequiredError
        from aeroforge.testing import example_aircraft
        ac = example_aircraft()
        assert cad_available() is False
        try:
            export_geometry(ac, "plane.step")
        except CadUnavailableError as e:
            assert isinstance(e, CadError) and isinstance(e, ComponentRequiredError)
            print("OFFER", json.dumps(e.offer()))
            print("MSG", e)
        else:
            raise SystemExit("STEP export did not fail")
        assert not Path("plane.step").exists()
        for fmt in ("stl", "obj", "glb"):
            rec = export_geometry(ac, f"plane.{fmt}")
            assert rec.size_bytes > 0, fmt
        print("MESH-EXPORTS-OK")
    """)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    offer = json.loads(next(ln for ln in proc.stdout.splitlines() if ln.startswith("OFFER "))[6:])
    assert offer["error"] == "component_required" and offer["component"] == "cad"
    assert offer["feature"] == "STEP export" and offer["requires_user_action"] is True
    assert offer["install_command"] == "aeroforge components install cad"
    assert "STEP/IGES reference-geometry import" in offer["features"]
    msg = next(ln for ln in proc.stdout.splitlines() if ln.startswith("MSG "))
    assert "needs the optional 'cad' component" in msg and "nothing is downloaded" in msg
    assert "aeroforge components install cad" in msg and "uv sync --extra cad" in msg
    assert "MESH-EXPORTS-OK" in proc.stdout
    assert not any((tmp_path / "store").iterdir())


def test_c3_step_and_iges_import_offer_the_component(tmp_path):
    (tmp_path / "part.step").write_text("ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n")
    (tmp_path / "part.igs").write_text(" " * 72 + "S      1\n")
    proc = _run_absent(tmp_path, """
        import json
        from aeroforge.io import GeometryImportError, import_geometry
        from aeroforge.io.reference import CadImportUnavailableError
        for f, feature in (("part.step", "STEP import"), ("part.igs", "IGES import")):
            try:
                import_geometry(f, format=f.rsplit(".", 1)[1].replace("igs", "iges"))
            except CadImportUnavailableError as e:
                assert isinstance(e, GeometryImportError)
                assert e.offer()["feature"] == feature, e.offer()
                assert str(e).startswith(f), str(e)
                print("OK", f)
            else:
                raise SystemExit(f"{f}: import did not fail")
        from aeroforge.cli import main
        rc = main(["import", "part.step"])
        print("RC", rc)
    """)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "OK part.step" in proc.stdout and "OK part.igs" in proc.stdout
    assert "RC 3" in proc.stdout
    assert "aeroforge components install cad" in proc.stderr, proc.stderr
    assert not any((tmp_path / "store").iterdir())


_FAKE_OCP = '''"""Stand-in for the OCP package of a test cad component (no OpenCASCADE)."""
import importlib.machinery
import sys
import types

FAKE = "from the cad component"
for _n in ("BRepOffsetAPI", "STEPControl"):
    _m = types.ModuleType(f"OCP.{_n}")
    _m.__spec__ = importlib.machinery.ModuleSpec(f"OCP.{_n}", None)
    sys.modules[f"OCP.{_n}"] = _m
    setattr(sys.modules[__name__], _n, _m)
'''


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def test_c4_installed_component_is_activated_offline(tmp_path, ca):
    pub = Publisher(tmp_path)
    pub.add_wheelset("cad", dists=[("OCP", "0.0.1", _FAKE_OCP)])
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:  # the user's consented installation (signed index)
        m = pub.manager(store, srv, ca)
        m.refresh()
        m.install("cad")
    code = textwrap.dedent(f"""
        import importlib.abc, importlib.machinery, sys
        STORE = {str(store)!r}

        class StoreOnly(importlib.abc.MetaPathFinder):
            # hide the development venv's real OCP: only the component's copy may be found
            def find_spec(self, name, path=None, target=None):
                if name != "OCP":
                    return None
                spec = importlib.machinery.PathFinder.find_spec(
                    name, [p for p in sys.path if p.startswith(STORE)])
                if spec is None:
                    raise ModuleNotFoundError(name)
                return spec

        sys.meta_path.insert(0, StoreOnly())
        import socket
        def refuse(*a, **k):
            raise OSError("network access refused")
        socket.socket.connect = refuse
        socket.create_connection = refuse
        from aeroforge.geometry.cad import cad_available
        from aeroforge.optional import active_site_dirs
        assert cad_available() is True
        import OCP
        assert OCP.FAKE == "from the cad component", OCP.__file__
        assert OCP.__file__.startswith(STORE), OCP.__file__
        (site,) = active_site_dirs("cad")
        assert site.startswith(STORE) and site.endswith("site-packages"), site
        print("ACTIVATED", site)
    """)
    proc = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=_env(store),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "ACTIVATED" in proc.stdout


def test_c4_worker_receives_the_component_site(tmp_path, monkeypatch):
    import aeroforge.geometry.cad as cad
    import aeroforge.optional as optional
    from aeroforge.io import reference
    from aeroforge.io.common import ImportOptions
    from aeroforge.io.report import ImportReport
    from aeroforge.io.safety import GeometryImportError

    site = str(tmp_path / "objects" / "abc" / "site-packages")
    monkeypatch.setattr(cad, "cad_available", lambda: True)
    monkeypatch.setattr(optional, "active_site_dirs", lambda cid: [site] if cid == "cad" else [])
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 2, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    f = tmp_path / "x.step"
    f.write_text("ISO-10303-21;")
    with pytest.raises(GeometryImportError):
        reference.read_cad(f, "step", "x.step", ImportOptions(), ImportReport("step", "x.step"))
    (cmd,) = seen
    assert cmd[2:4] == ["-m", "aeroforge.io._cad_worker"] and cmd[-1] == site


def test_c4_worker_adds_the_site_dirs(tmp_path, monkeypatch):
    from aeroforge.io import _cad_worker

    extra = tmp_path / "component-site"
    extra.mkdir()
    monkeypatch.setattr(sys, "path", list(sys.path))
    out = tmp_path / "m.npz"
    _cad_worker.main(["step", str(tmp_path / "missing.step"), str(out), "10", "10", str(extra)])
    assert str(extra) in sys.path
    assert json.loads(Path(str(out) + ".json").read_text())["ok"] is False


def test_c5_components_cli_is_mounted(tmp_path):
    from aeroforge.cli import main

    env_store = tmp_path / "store"
    os.environ["AEROFORGE_COMPONENTS_DIR"] = str(env_store)
    try:
        assert main(["components", "list"]) == 0
        assert main(["components", "info", "cad"]) == 4  # not in any configured index here
    finally:
        del os.environ["AEROFORGE_COMPONENTS_DIR"]


RELEASE = REPO / ".tools" / "components-build" / "release"
FRAGMENT = REPO / "packaging" / "components" / "built" / "cad-macos-aarch64.json"


def _built_cad() -> dict | None:
    if not FRAGMENT.is_file():
        return None
    frag = json.loads(FRAGMENT.read_text())
    import hashlib

    for a in frag["artifacts"]:
        p = RELEASE / a["name"]
        if not p.is_file() or p.stat().st_size != a["size"]:
            return None
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != a["sha256"]:
            return None
    return frag


def test_c6_real_cad_component_installs_and_exports_step(tmp_path, ca):
    frag = _built_cad()
    if frag is None:
        pytest.skip("needs the built cad component (scripts/components/build_wheelset.py --component cad)")
    sys.path.insert(0, str(REPO / "scripts" / "components"))
    import make_index
    import sign_test

    from aeroforge.components.manager import ComponentManager

    built, out, store = tmp_path / "built", tmp_path / "out", tmp_path / "store"
    built.mkdir()
    (built / FRAGMENT.name).write_bytes(FRAGMENT.read_bytes())
    assert make_index.main(["--built", str(built), "--artifacts", str(RELEASE), "--out", str(out),
                            "--version", "1", "--test", "--only", "cad", "--urls", "relative"]) == 0
    assert sign_test.main([str(out)]) == 0
    index = json.loads((out / "index.json").read_text())
    with HttpsServer(out, ca) as srv:
        m = ComponentManager(store, trust_root=out / "test-trust-root.json", ssl_context=ca.client_context())
        m.add_source(index["source"], srv.url + "index.json")
        m.refresh()
        m.install("cad")
    (rec,) = [r for r in m.installed() if r["id"] == "cad"]
    trees = [p for p in store.rglob("NOTICES.md") if p.parent.name == "NOTICES"]
    assert trees, "NOTICES/NOTICES.md was not installed"
    notices = trees[0].read_text()
    assert "Open CASCADE Technology" in notices and "Corresponding source" in notices
    assert (trees[0].parent / "texts" / "occt-8.0.1" / "OCCT_LGPL_EXCEPTION.txt").is_file()
    assert rec["manifest"]["licence"]["notice_files"] == ["NOTICES/NOTICES.md"]
    code = textwrap.dedent(f"""
        import importlib.abc, importlib.machinery, os, sys
        STORE = {str(store)!r}
        HIDDEN = ("OCP", "vtkmodules", "cadquery_ocp", "vtk")

        class StoreOnly(importlib.abc.MetaPathFinder):
            # hide the development venv's OCP/vtk: only the component's copies may be found
            def find_spec(self, name, path=None, target=None):
                if name not in HIDDEN:
                    return None
                spec = importlib.machinery.PathFinder.find_spec(
                    name, [p for p in sys.path if p.startswith(STORE)])
                if spec is None:
                    raise ModuleNotFoundError(name)
                return spec

        sys.meta_path.insert(0, StoreOnly())
        import socket
        def refuse(*a, **k):
            raise OSError("network access refused")
        socket.socket.connect = refuse
        socket.create_connection = refuse
        from aeroforge.geometry import cad
        from geometry_cases import rect_wing
        assert cad.cad_available() is True
        import OCP
        assert OCP.__file__.startswith(STORE), OCP.__file__
        p = cad.write_step(rect_wing(2.0, 0.3), {str(tmp_path / "w.step")!r})
        with open(p) as fh:
            assert fh.read(13) == "ISO-10303-21;"
        print("STEP", os.path.getsize(p))
    """)
    proc = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=_env(store),
                          capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-3000:]
    assert "STEP " in proc.stdout
