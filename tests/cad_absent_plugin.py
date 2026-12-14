"""pytest plugin: run a test session as if the on-demand ``cad`` component were absent.

Loaded with ``-p cad_absent_plugin`` by ``tests/test_cad_component_absent.py`` in a child
pytest process. At import time it

* makes ``OCP``, ``vtk``, ``vtkmodules`` and ``cadquery_ocp`` unimportable (a meta path finder
  that raises ``ModuleNotFoundError``), exactly as in an installed app whose base runtime
  excludes the ``cad`` extra (desktop/scripts/build_runtime.py ``EXCLUDED_EXTRAS``);
* requires ``AEROFORGE_COMPONENTS_DIR`` to point at an empty component store, so no installed
  ``cad`` component can be activated either;
* refuses every network connection that is not to a loopback address (local test servers
  still work), so a test that tried to download something would fail. The guard covers only
  ``connect``/``connect_ex`` on Python sockets in this process (and so ``create_connection``,
  ``urllib`` and ``http.client``). It does not cover datagrams sent without ``connect``
  (``sendto``, e.g. UDP), name resolution (``getaddrinfo`` uses the system resolver, which opens
  its own sockets in C), sockets opened by C extensions, or child processes.

It then checks itself (:func:`self_check`, issue #94 item 5): a connection to a non-loopback
address must be refused by this plugin (through ``socket.socket.connect``, ``connect_ex`` and
``socket.create_connection``) and ``OCP`` must not import; otherwise the session does not start.
A refusal that had been replaced by a no-op would otherwise pass silently. The session's report
header and terminal summary state that the plugin is active and that the self-check passed, so
the parent test can check that the run really was a cad-absent one.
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

#: TEST-NET-1 (RFC 5737, documentation only, never routed): the probe target of the self-check
PROBE = ("192.0.2.1", 9)
REFUSED = "network access refused in the cad-absent session"


def self_check() -> None:
    """Raise ``RuntimeError`` unless the plugin's refusals are in force (no network I/O happens
    when they are; a short timeout bounds the probe when they are not)."""
    probes = {
        "socket.connect": lambda s: s.connect(PROBE),
        "socket.connect_ex": lambda s: s.connect_ex(PROBE),
        "socket.create_connection": lambda s: socket.create_connection(PROBE, timeout=0.5),
    }
    for what, probe in probes.items():
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            probe(s)
        except OSError as e:
            if REFUSED not in str(e):
                raise RuntimeError(
                    f"cad_absent_plugin self-check: {what} to {PROBE} was not refused "
                    f"by the plugin ({e!r})"
                ) from None
        else:
            raise RuntimeError(f"cad_absent_plugin self-check: {what} to {PROBE} was not refused")
        finally:
            s.close()
    try:
        __import__("OCP")
    except ModuleNotFoundError as e:
        if "cad component absent" not in str(e):
            raise RuntimeError(
                f"cad_absent_plugin self-check: OCP not blocked by the plugin ({e!r})"
            ) from None
    else:
        raise RuntimeError("cad_absent_plugin self-check: OCP imports")


self_check()


BANNER = (
    "cad-absent session: OCP/vtk/cadquery_ocp blocked, empty component store, no network "
    "(self-check passed)"
)


def pytest_report_header(config):
    return BANNER


def pytest_terminal_summary(terminalreporter):
    # Also in the summary, which ``-q`` still prints (the header it does not).
    terminalreporter.write_line(BANNER)
