"""An AI agent's file import reads only files inside the folders approved in Settings, even
when the agent re-points paths while the import runs (review of PR #143, N1-N3).

Every file an import reads is judged on the open descriptor: the operating system says which
file is open (``aeroforge.io.safety.descriptor_path``), and the import rules apply to that file,
never to a path re-resolved after the open. These tests swap a path component between the
check and the open, around the open, and in a real race against a renaming process, for the
airfoil and the geometry importers, and require that no byte of an outside file comes back."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import service_toy_plugins as TP

import aeroforge.io.safety as safety
import aeroforge.service.service as service_mod
from aeroforge.io.safety import UnsafeInputError, read_limited, read_policy
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import PathNotAllowedError
from aeroforge.service.importing import import_read_policy
from aeroforge.service.tools import AgentGateway, AgentPermissions, load_agent_permissions, tighten

ROOT = Path(__file__).resolve().parents[1]
AVL = ROOT / "tests" / "data" / "geometry_import" / "avl"
AF = (AVL / "af4415.dat").read_bytes()
SECRET = b"SECRET-OUTSIDE"

posix_only = pytest.mark.skipif(os.name != "posix", reason="symbolic-link swaps need POSIX")
pytestmark = posix_only


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins(), state_dir=tmp_path / "state")


def _setup(svc, tmp_path):
    """``approved/sub/f.dat`` (approved in Settings) and ``Private/f.dat`` (outside, marked)."""
    approved = tmp_path / "approved"
    (approved / "sub").mkdir(parents=True)
    outside = tmp_path / "Private"
    outside.mkdir()
    (approved / "sub" / "f.dat").write_bytes(AF)
    (outside / "f.dat").write_bytes(AF.replace(b"NACA", SECRET))
    for n in ("trainer.avl", "trainer.mass", "af4415.dat"):
        (approved / "sub" / n).write_bytes((AVL / n).read_bytes())
        (outside / n).write_bytes((AVL / n).read_bytes().replace(b"NACA", SECRET))
    svc.apply_settings({"agent.import_roots": [str(approved)]}, by=svc.local_session(),
                       confirm_loosen=True)
    return approved, outside, AgentGateway(svc, svc.agent(), load_agent_permissions(svc.home))


def _to_outside(approved: Path, outside: Path) -> None:
    os.rename(approved / "sub", approved / "sub_x")
    os.symlink(outside, approved / "sub")


def _back(approved: Path) -> None:
    os.unlink(approved / "sub")
    os.rename(approved / "sub_x", approved / "sub")


# --- deterministic swaps --------------------------------------------------------------------
def test_airfoil_swap_between_the_check_and_the_open_is_refused(svc, tmp_path, monkeypatch):
    """N1: the airfoil import used to check the path and then open it unchecked."""
    approved, outside, gw = _setup(svc, tmp_path)
    real = service_mod.resolve_import_path

    def check_then_swap(*a, **k):
        out = real(*a, **k)
        _to_outside(approved, outside)
        return out

    monkeypatch.setattr(service_mod, "resolve_import_path", check_then_swap)
    with pytest.raises(PathNotAllowedError) as ei:
        gw.call("airfoil_import", {"path": str(approved / "sub" / "f.dat")})
    assert "SECRET" not in str(ei.value)


def test_geometry_swap_between_the_check_and_the_open_is_refused(svc, tmp_path, monkeypatch):
    approved, outside, gw = _setup(svc, tmp_path)
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(),
                             by=svc.local_session())["id"]
    before = len(svc.list_revisions(pid))
    real = service_mod.resolve_import_path

    def check_then_swap(*a, **k):
        out = real(*a, **k)
        _to_outside(approved, outside)
        return out

    monkeypatch.setattr(service_mod, "resolve_import_path", check_then_swap)
    with pytest.raises(Exception) as ei:
        gw.call("import_geometry", {"project": pid, "path": str(approved / "sub" / "trainer.avl")})
    assert "outside the project folder" in str(ei.value) and "SECRET" not in str(ei.value)
    assert len(svc.list_revisions(pid)) == before


def test_swap_out_before_the_open_and_back_before_the_check_is_refused(tmp_path, monkeypatch):
    """N2: the old check re-resolved the *path* after the open; a component pointed outside
    for the open and back inside for the check passed. The descriptor's own path does not."""
    approved, outside = tmp_path / "approved", tmp_path / "Private"
    (approved / "sub").mkdir(parents=True)
    outside.mkdir()
    (approved / "sub" / "f.stl").write_bytes(b"inside")
    (outside / "f.stl").write_bytes(b"OUTSIDE")
    real_open, real_path = os.open, safety.descriptor_path
    target = str((approved / "sub" / "f.stl").resolve())

    def open_after_swap(path, flags, *a, **k):
        if str(path) == target:
            _to_outside(approved, outside)
        return real_open(path, flags, *a, **k)

    def path_after_swap_back(fd):
        if (approved / "sub").is_symlink():
            _back(approved)
        return real_path(fd)

    monkeypatch.setattr(safety.os, "open", open_after_swap)
    monkeypatch.setattr(safety, "descriptor_path", path_after_swap_back)
    pol = import_read_policy([approved], bound=[approved], home=tmp_path / "home",
                             state_dir=tmp_path / "state")
    with read_policy(pol), pytest.raises(UnsafeInputError, match="outside"):
        read_limited(approved / "sub" / "f.stl", 100)
    assert (approved / "sub").is_dir() and not (approved / "sub").is_symlink()


def test_a_final_component_swapped_for_a_link_is_not_followed(tmp_path, monkeypatch):
    """Under a read policy the resolved path is opened with O_NOFOLLOW: a link swapped in
    after the resolution (to a device, a FIFO or a secret) is refused, not opened."""
    approved = tmp_path / "approved"
    approved.mkdir()
    (approved / "f.stl").write_bytes(b"inside")
    secret = tmp_path / "secret.stl"
    secret.write_bytes(b"OUTSIDE")
    real_open = os.open

    def swap_leaf(path, flags, *a, **k):
        if Path(path).name == "f.stl" and not Path(path).is_symlink():
            os.unlink(path)
            os.symlink(secret, path)
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(safety.os, "open", swap_leaf)
    pol = import_read_policy([approved], bound=[approved], home=tmp_path / "home")
    with read_policy(pol), pytest.raises(UnsafeInputError, match="changed while it was being"):
        read_limited(approved / "f.stl", 100)


def test_the_saved_key_cannot_be_read_through_a_late_link(svc, tmp_path, monkeypatch):
    approved, _outside, gw = _setup(svc, tmp_path)
    svc.apply_settings({"assistant.custom.base_url": "https://llm.example/v1",
                        "assistant.custom.model": "m", "assistant.custom.api_key": "sk-TOP-1"},
                       by=svc.local_session())
    secret = next((svc.state_dir / "secrets").rglob("*.json"))
    real = service_mod.resolve_import_path

    def check_then_link(*a, **k):
        out = real(*a, **k)
        os.rename(approved / "sub", approved / "sub_x")
        (approved / "sub").mkdir()
        os.symlink(secret, approved / "sub" / "f.dat")
        return out

    monkeypatch.setattr(service_mod, "resolve_import_path", check_then_link)
    with pytest.raises(PathNotAllowedError) as ei:
        gw.call("airfoil_import", {"path": str(approved / "sub" / "f.dat")})
    assert "sk-TOP" not in str(ei.value)


def test_without_a_descriptor_path_agents_are_refused_and_uploads_still_work(svc, tmp_path,
                                                                           monkeypatch):
    approved, _outside, gw = _setup(svc, tmp_path)
    pid = svc.create_project("P", project_id="p", model=TP.model_dict(),
                             by=svc.local_session())["id"]
    monkeypatch.setattr(safety, "descriptor_path", lambda fd: None)
    with pytest.raises(Exception, match="cannot confirm which file was opened"):
        gw.call("airfoil_import", {"path": str(approved / "sub" / "f.dat")})
    with pytest.raises(Exception, match="cannot confirm which file was opened"):
        gw.call("import_geometry", {"project": pid, "path": str(approved / "sub" / "trainer.avl")})
    files = [{"name": n, "text": (AVL / n).read_text()}
             for n in ("trainer.avl", "trainer.mass", "af4415.dat")]
    out = gw.call("import_geometry", {"project": pid, "files": files})
    assert out["report"]


def test_descriptor_path_names_the_open_file_not_the_link(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "f").write_bytes(b"x")
    (tmp_path / "l").symlink_to(real)
    fd = os.open(tmp_path / "l" / "f", os.O_RDONLY)
    try:
        got = safety.descriptor_path(fd)
    finally:
        os.close(fd)
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        assert got is not None and os.path.samefile(got, real / "f")
        assert got == (real / "f").resolve()  # the target's own path, not via the link


# --- the CAD child and format sniffing read only checked bytes --------------------------------
def test_the_cad_child_gets_a_copy_of_the_checked_bytes(tmp_path, monkeypatch):
    import aeroforge.geometry.cad as cad
    from aeroforge.io import reference
    from aeroforge.io.report import ImportReport
    from aeroforge.io.safety import GeometryImportError

    src = tmp_path / "part.step"
    src.write_bytes(b"ISO-10303-21; original")
    seen = {}

    def fake_run(cmd, **kw):
        given = Path(cmd[cmd.index("aeroforge.io._cad_worker") + 2])
        seen["path"], seen["bytes"] = given, given.read_bytes()
        seen["mode"] = given.stat().st_mode & 0o777
        return subprocess.CompletedProcess(cmd, 1, b"", b"")

    monkeypatch.setattr(cad, "cad_available", lambda: True)
    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(GeometryImportError):
        reference.read_cad(src, "step", src.name, reference.ImportOptions(),
                           ImportReport("step", str(src)), b"ISO-10303-21; checked")
    assert seen["bytes"] == b"ISO-10303-21; checked" and seen["path"] != src
    assert seen["mode"] == 0o600


def test_format_sniffing_reads_through_the_policy_and_never_waits_on_a_fifo(tmp_path):
    from aeroforge.io.sniff import sniff_format

    fifo = tmp_path / "pipe.unknown"
    os.mkfifo(fifo)
    with pytest.raises(UnsafeInputError, match="not a regular file"):
        sniff_format(fifo)  # returns at once: the open does not block
    f = tmp_path / "x.unknown"
    f.write_bytes(b"solid x\n")
    refused = []

    def pol(path, st, fd):
        refused.append(path)
        raise UnsafeInputError("refused by policy")

    with read_policy(pol), pytest.raises(UnsafeInputError, match="refused by policy"):
        sniff_format(f)
    assert refused


# --- nested approved folders (N3) -----------------------------------------------------------
def test_nested_approved_folders_are_refused(svc, tmp_path):
    from aeroforge.service.settings_manager import InvalidSettingsError

    work = tmp_path / "work"
    (work / "data").mkdir(parents=True)
    me = svc.local_session()
    for roots in ([work, work / "data"], [work / "data", work], [work, work]):
        with pytest.raises(InvalidSettingsError, match=r"inside|listed twice") as ei:
            svc.apply_settings({"agent.import_roots": [str(r) for r in roots]}, by=me,
                               confirm_loosen=True)
        assert ei.value.details["fields"][0]["field"] == "agent.import_roots"
    with pytest.raises(ValueError, match="inside"):
        AgentPermissions(import_roots=[str(work), str(work / "data")])
    sibling = tmp_path / "work-data"
    sibling.mkdir()
    AgentPermissions(import_roots=[str(work), str(sibling)])  # a prefix is not nesting


def test_tighten_keeps_the_outer_of_nested_flags(tmp_path):
    work = tmp_path / "work"
    (work / "a" / "b").mkdir(parents=True)
    p = AgentPermissions(import_roots=[str(work)])
    eff, notes = tighten(p, import_roots=[str(work / "a" / "b"), str(work / "a"),
                                          str(work / "a")])
    assert eff.import_roots == [str((work / "a").resolve())] and notes == []


# --- bounded real races -----------------------------------------------------------------------
_FLIPPER = """
import os, sys
a, o, stop = sys.argv[1], sys.argv[2], sys.argv[3]
while not os.path.exists(stop):
    try:
        os.rename(a + '/sub', a + '/sub_x'); os.symlink(o, a + '/sub')
        os.unlink(a + '/sub'); os.rename(a + '/sub_x', a + '/sub')
    except OSError:
        pass
"""


def _race(tmp_path, approved, outside, attempt, seconds=2.0) -> tuple[int, int]:
    stop = tmp_path / "stop"
    p = subprocess.Popen([sys.executable, "-c", _FLIPPER, str(approved), str(outside),
                          str(stop)])
    escapes = tries = 0
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            tries += 1
            escapes += attempt()
    finally:
        stop.write_text("x")
        p.wait(timeout=30)
        if (approved / "sub").is_symlink():
            _back(approved)
    return escapes, tries


def test_real_race_policy_reads_never_escape(tmp_path):
    approved, outside = tmp_path / "approved", tmp_path / "Private"
    (approved / "sub").mkdir(parents=True)
    outside.mkdir()
    (approved / "sub" / "f.stl").write_bytes(b"inside")
    (outside / "f.stl").write_bytes(b"OUTSIDE")
    pol = import_read_policy([approved], bound=[approved], home=tmp_path / "home",
                             state_dir=tmp_path / "state")

    def attempt() -> int:
        try:
            with read_policy(pol):
                return int(read_limited(approved / "sub" / "f.stl", 100) == b"OUTSIDE")
        except Exception:
            return 0

    escapes, tries = _race(tmp_path, approved, outside, attempt)
    assert escapes == 0, f"{escapes} outside reads in {tries} attempts"
    assert tries > 100


def test_real_race_agent_airfoil_imports_never_escape(svc, tmp_path):
    approved, outside, gw = _setup(svc, tmp_path)

    def attempt() -> int:
        try:
            out = gw.call("airfoil_import", {"path": str(approved / "sub" / "f.dat")})
        except Exception as e:
            return int("SECRET" in str(e))
        return int("SECRET" in str(out))

    escapes, tries = _race(tmp_path, approved, outside, attempt)
    assert escapes == 0, f"{escapes} outside reads in {tries} attempts"
    assert tries > 20
