"""External solver detection accepts only the versions the adapters were verified with.

Found by the post-merge gate on main (2026-12-11): a fresh checkout without the project-local AVL
build picked up an AVL 3.32 on PATH, ``detect()`` reported it available, and every AVL run then
failed with "* Option not recognized" (225 failures, 89 errors). An unsupported version must be
reported unavailable, with the version and the fix named, so callers and tests skip cleanly.
"""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

from aeroforge.solvers.aero import avl, xfoil

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell fakes")

AVL_BANNER = " Athena Vortex Lattice  Program      Version  {v}\n Copyright (C) 2002 M. Drela\n"
XFOIL_BANNER = "  XFOIL Version {v}\n  Copyright (C) 2000 Mark Drela\n"


def _fake(tools: Path, name: str, banner: str) -> Path:
    exe = tools / "bin" / name
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("#!/bin/sh\ncat <<'EOF'\n" + banner + "EOF\ncat >/dev/null\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path))
    monkeypatch.setattr(avl, "_DETECT_CACHE", {})
    return tmp_path


@pytest.mark.parametrize(("adapter", "name", "banner", "good", "bad"), [
    (avl.AvlAdapter, "avl", AVL_BANNER, "3.52", "3.32"),
    (xfoil.XfoilAdapter, "xfoil", XFOIL_BANNER, "6.99", "6.97"),
])
def test_unsupported_version_is_unavailable_and_named(tools, adapter, name, banner, good, bad):
    exe = _fake(tools, name, banner.format(v=bad))
    av = adapter().detect()
    assert not av.available
    assert av.version == bad and av.location == str(exe.resolve())
    assert bad in av.reason and good in av.reason and f"build_{name}.sh" in av.reason
    assert av.executable_sha256 is None


@pytest.mark.parametrize(("adapter", "name", "banner", "good"), [
    (avl.AvlAdapter, "avl", AVL_BANNER, "3.52"),
    (xfoil.XfoilAdapter, "xfoil", XFOIL_BANNER, "6.99"),
])
def test_supported_version_is_available(tools, adapter, name, banner, good):
    _fake(tools, name, banner.format(v=good))
    av = adapter().detect()
    assert av.available, av.reason
    assert av.version == good and av.executable_sha256


def test_supported_versions_are_the_verified_ones():
    assert avl.SUPPORTED_VERSIONS == ("3.52",)
    assert xfoil.SUPPORTED_VERSIONS == ("6.99",)


def test_replacing_the_binary_redetects(tools):
    """The detection cache is keyed by the file's stat, so swapping a bad build for a good one
    is picked up without restarting the process."""
    exe = _fake(tools, "avl", AVL_BANNER.format(v="3.32"))
    assert not avl.AvlAdapter().detect().available
    exe.unlink()
    _fake(tools, "avl", AVL_BANNER.format(v="3.52"))
    os.utime(exe, ns=(1, 1))  # a different mtime even within the filesystem's time resolution
    assert avl.AvlAdapter().detect().available
