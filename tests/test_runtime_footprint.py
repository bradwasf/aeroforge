"""Exact runtime invariants. No machine-dependent timing or RAM limits in CI."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError

from aeroforge.graph import node
from aeroforge.model.quantity import Length, Mass, PosLength


def test_service_discovers_nodes_before_loading_scipy(tmp_path: Path) -> None:
    # A fresh interpreter prevents another test's imports from hiding an eager load.
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            """
import sys
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService

app = create_app(AeroForgeService("."))
health = app.state.service.health()
ids = {n["type_id"] for n in app.state.service.list_node_types()}
assert {"sizing.constraints", "performance.envelope", "performance.mission"} <= ids
assert health["solvers"] > 0
assert "scipy" not in sys.modules
from aeroforge.analyses.propulsion.propeller import actuator_disk_thrust_from_power
actuator_disk_thrust_from_power(100000., 30., 1.2, 2.5, 0.8)
assert "scipy.optimize" in sys.modules
""",
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr


def test_shared_conversion_preserves_field_constraints() -> None:
    length, positive, mass = map(TypeAdapter, (Length, PosLength, Mass))
    # Same SI dimension shares conversion only. Zero metres is valid only without gt=0.
    assert (
        length.core_schema["function"]["function"] is positive.core_schema["function"]["function"]
    )
    assert length.validate_python("0 m") == 0
    with pytest.raises(ValidationError):
        positive.validate_python("0 m")
    with pytest.raises(ValidationError):
        mass.validate_python("1 m")


def test_platform_tree_keeps_only_binary_signatures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Reconstruct the documented path-NUL-hex-LF stream independently. Only .py
    # normalizes CRLF. A bytecode cache must have no effect on the identity.
    files = {"a.py": b"x = 1\r\n", "b.json": b"{}\r\n", "c.so": b"binary"}
    expected = hashlib.sha256()
    for name, raw in files.items():
        (tmp_path / name).write_bytes(raw)
        data = b"x = 1\n" if name == "a.py" else raw
        expected.update(f"{name}\0{hashlib.sha256(data).hexdigest()}\n".encode())
    (tmp_path / "ignored.pyc").write_bytes(b"cache")
    monkeypatch.setattr(node, "_file_cache", {})
    monkeypatch.setattr(node, "_PLATFORM_PACKAGE", "sample_platform")
    monkeypatch.setitem(
        sys.modules, "sample_platform", SimpleNamespace(__file__=str(tmp_path / "a.py"))
    )
    # Bypass the process-wide lru_cache so this fixture cannot pollute other tests.
    ident, binaries = node._platform_tree.__wrapped__()
    assert ident["tree"] == expected.hexdigest()
    assert set(binaries) == {str((tmp_path / "c.so").resolve())}
    assert set(node._file_cache) == {str(tmp_path / "c.so")}


@pytest.mark.parametrize("windows", [False, True])
def test_footprint_counts_only_application_files(tmp_path: Path, windows: bool) -> None:
    import json

    script = Path(__file__).resolve().parents[1] / "desktop/scripts/app_footprint.py"
    runtime = tmp_path / "runtime"
    site = runtime / ("Lib" if windows else "lib/python3.13") / "site-packages"
    scripts = runtime / ("Scripts" if windows else "bin")
    web = tmp_path / "web"
    shell = tmp_path / "aeroforge-desktop"
    payload = {
        site / "aeroforge/__init__.py": b"# source",
        site / "aeroforge/__pycache__/demo.pyc": b"bytecode",
        site / "aeroforge-1.dist-info/entry_points.txt": b"[console_scripts]\naeroforge = app:main",
        scripts / ("aeroforge.exe" if windows else "aeroforge"): b"launcher",
        web / "index.html": b"page",
        shell: b"shell",
    }
    for path, data in payload.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def measure() -> dict:
        return json.loads(
            subprocess.check_output(
                [sys.executable, script, "files", runtime, web, shell], cwd=tmp_path
            )
        )

    # Exact byte counts from the fixture. External files must change neither metric.
    before = measure()
    assert before["total"]["installed_bytes"] == sum(map(len, payload.values()))
    assert before["total"]["tar_gz_bytes"] > 0
    (scripts / "python").write_bytes(b"interpreter")
    (site / "aeroforge_extra.py").write_bytes(b"other package")
    (scripts / "aeroforge-extra").write_bytes(b"other launcher")
    assert measure() == before


def test_health_count_avoids_detection_and_tracks_registry() -> None:
    from aeroforge.service.plugins import AdapterRegistryCatalog, Plugins
    from aeroforge.solvers.registry import Registry

    registry = Registry()
    constructed = []

    def unavailable():
        constructed.append(True)
        raise RuntimeError("missing solver")

    plugins = Plugins(solvers=AdapterRegistryCatalog(registry))
    assert plugins.solver_count() == 0
    registry.register(SimpleNamespace(id="example"), unavailable)
    assert plugins.solver_count() == 1
    assert not constructed
    # The full catalog must still probe availability and retain unavailable entries.
    entries = plugins.solvers.list()
    assert len(entries) == plugins.solver_count()
    assert constructed == [True] and not entries[0].available
