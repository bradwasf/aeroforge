"""pytest plugin: run a test session as if the on-demand ``cad`` component were absent.

Loaded with ``-p cad_absent_plugin`` by ``tests/test_cad_component_absent.py`` in a child
pytest process. At import time it

* makes ``OCP``, ``vtk``, ``vtkmodules`` and ``cadquery_ocp`` unimportable (a meta path finder
  that raises ``ModuleNotFoundError``), exactly as in an installed app whose base runtime
  excludes the ``cad`` extra (desktop/scripts/build_runtime.py ``EXCLUDED_EXTRAS``);
* requires ``AEROFORGE_COMPONENTS_DIR`` to point at an empty component store, so no installed
  ``cad`` component can be activated either;
* refuses every network connection that is not to a loopback address (local test servers
  still work), so a test that tried to download something would fail.

The session's report header states that the plugin is active, so the parent test can check
that the run really was a cad-absent one.
"""

from __future__ import annotations

import importlib.abc
import ipaddress
import os
import socket
import sys
from pathlib import Path

BLOCKED = ("OCP", "vtk", "vtkmodules", "cadquery_ocp")


class _BlockCad(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split(".", 1)[0] in BLOCKED:
            raise ModuleNotFoundError(f"No module named {name!r} (cad component absent)", name=name)
        return None


_store = os.environ.get("AEROFORGE_COMPONENTS_DIR")
if not _store or (Path(_store).exists() and any(Path(_store).iterdir())):
    raise RuntimeError("cad_absent_plugin needs AEROFORGE_COMPONENTS_DIR set to an empty directory")
for _m in [m for m in sys.modules if m.split(".", 1)[0] in BLOCKED]:
    raise RuntimeError(f"{_m} was imported before the cad-absent plugin")
sys.meta_path.insert(0, _BlockCad())

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _check(addr) -> None:
    if isinstance(addr, tuple) and addr:
        host = addr[0]
        try:
            ok = ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
        except ValueError:
            ok = host == "localhost"
        if not ok:
            raise OSError(f"network access refused in the cad-absent session: {addr!r}")


def _connect(self, addr):
    _check(addr)
    return _real_connect(self, addr)


def _connect_ex(self, addr):
    _check(addr)
    return _real_connect_ex(self, addr)


socket.socket.connect = _connect  # type: ignore[method-assign]
socket.socket.connect_ex = _connect_ex  # type: ignore[method-assign]


def pytest_report_header(config):
    return "cad-absent session: OCP/vtk/cadquery_ocp blocked, empty component store, no network"
