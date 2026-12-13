"""TEST-ONLY: tests that need the component build host.

``scripts/components/build_solver.py`` builds on a macOS host or in the Linux build container
(``--docker``) and refuses any other host; Windows payloads are not built
(docs/design/component-manager.md). ``scripts/components/ccwrap`` is a POSIX ``sh`` script that
runs only there, around the ld64 or GNU ld links whose maps ``linkcheck.py`` reads. Run from
Windows through Git Bash, the MSYS runtime re-parses the arguments and rewrites the paths it is
given, and the C toolchain on the runner (MinGW gcc/ld/nm) links PE executables, not the ELF or
Mach-O files these checks are about. ``linkcheck`` reads the paths in those logs with POSIX
rules (``posixpath``), so a log naming Windows paths (an absolute ``C:\\...`` map, response file
or ``-L`` directory) is not one a build writes. The rest of ``linkcheck`` still runs on Windows.
"""

from __future__ import annotations

import os

import pytest

REASON = (
    "component builds run on macOS or in the Linux build container (build_solver.py refuses "
    "other hosts): ccwrap (POSIX sh), the ld64/GNU ld links it wraps and the POSIX paths "
    "linkcheck reads in their logs exist only there"
)

build_host_only = pytest.mark.skipif(os.name == "nt", reason=REASON)
