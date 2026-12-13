"""aeroforge.portable.files: replace and read that wait out a Windows sharing violation.

The retry is driven here by simulated errors that carry a ``winerror``, as Windows raises them,
so the logic runs on every platform; tests/test_windows_only.py repeats the central case with a
real open handle on Windows.
"""

from __future__ import annotations

import errno
import os
import time
from pathlib import Path

import pytest

from aeroforge.portable import files


def _sharing(winerror: int = 32) -> OSError:
    e = PermissionError(errno.EACCES, "The process cannot access the file")
    e.winerror = winerror  # type: ignore[attr-defined]  # as Windows sets it
    return e


def _flaky(monkeypatch: pytest.MonkeyPatch, name: str, fails: list[OSError]) -> list[int]:
    calls = [0]
    real = getattr(os, name) if name == "replace" else Path.read_bytes

    def fn(*a: object, **k: object) -> object:
        calls[0] += 1
        if fails:
            raise fails.pop(0)
        return real(*a, **k)  # type: ignore[operator]

    if name == "replace":
        monkeypatch.setattr(os, "replace", fn)
    else:
        monkeypatch.setattr(Path, "read_bytes", fn)
    return calls


@pytest.mark.parametrize("winerror", sorted(files.SHARING_WINERRORS))
def test_replace_retries_a_sharing_violation_until_it_clears(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int) -> None:
    src, dst = tmp_path / "new", tmp_path / "dst"
    src.write_text("new")
    dst.write_text("old")
    calls = _flaky(monkeypatch, "replace", [_sharing(winerror), _sharing(winerror)])
    files.replace(src, dst)
    assert calls[0] == 3 and dst.read_text() == "new" and not src.exists()


def test_replace_gives_up_after_the_timeout_with_the_last_error(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src, dst = tmp_path / "new", tmp_path / "dst"
    src.write_text("new")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(_sharing()))
    t0 = time.monotonic()
    with pytest.raises(PermissionError) as ei:
        files.replace(src, dst, timeout_s=0.2)
    assert files.is_sharing_violation(ei.value)
    assert 0.1 < time.monotonic() - t0 < 2.0
    assert src.read_text() == "new"  # nothing changed: the caller may try again


def test_other_errors_and_posix_errors_are_raised_at_once(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "new"
    src.write_text("x")
    monkeypatch.setattr(files, "_WINDOWS", False)
    # a POSIX permission error has no winerror: not a sharing violation, never retried
    calls = _flaky(monkeypatch, "replace", [PermissionError(errno.EACCES, "denied")] * 5)
    with pytest.raises(PermissionError):
        files.replace(src, tmp_path / "dst")
    assert calls[0] == 1
    monkeypatch.undo()
    monkeypatch.setattr(files, "_WINDOWS", False)
    other = OSError(errno.EIO, "I/O error")
    other.winerror = 1117  # type: ignore[attr-defined]  # ERROR_IO_DEVICE
    calls = _flaky(monkeypatch, "replace", [other])
    with pytest.raises(OSError, match="I/O error"):
        files.replace(src, tmp_path / "dst")
    assert calls[0] == 1


def test_read_bytes_retries_a_sharing_violation_but_not_a_missing_file(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "f"
    f.write_bytes(b"data")
    calls = _flaky(monkeypatch, "read_bytes", [_sharing(5)])  # delete pending: ERROR_ACCESS_DENIED
    assert files.read_bytes(f) == b"data" and calls[0] == 2
    monkeypatch.undo()
    calls = _flaky(monkeypatch, "read_bytes", [])
    with pytest.raises(FileNotFoundError):
        files.read_bytes(tmp_path / "missing")
    assert calls[0] == 1


def test_is_sharing_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(files, "_WINDOWS", False)  # POSIX first, on every platform
    assert files.is_sharing_violation(_sharing(32))
    assert not files.is_sharing_violation(_sharing(2))  # ERROR_FILE_NOT_FOUND
    assert not files.is_sharing_violation(PermissionError(errno.EACCES, "denied"))
    assert not files.is_sharing_violation(ValueError("x"))
    # on Windows open() reports a sharing violation through the C runtime: errno only
    monkeypatch.setattr(files, "_WINDOWS", True)
    assert files.is_sharing_violation(PermissionError(errno.EACCES, "Permission denied"))
    assert not files.is_sharing_violation(PermissionError(errno.EPERM, "not permitted"))
    assert not files.is_sharing_violation(FileNotFoundError(errno.ENOENT, "missing"))


def test_read_bytes_retries_the_errno_only_error_of_open_on_windows(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``PermissionError [Errno 13]`` (no ``winerror``) that reading ``store.json`` while
    another process replaced it raised on the Windows runners (#161)."""
    f = tmp_path / "store.json"
    f.write_bytes(b"{}")
    monkeypatch.setattr(files, "_WINDOWS", True)
    calls = _flaky(monkeypatch, "read_bytes", [PermissionError(errno.EACCES, "Permission denied")])
    assert files.read_bytes(f) == b"{}" and calls[0] == 2
