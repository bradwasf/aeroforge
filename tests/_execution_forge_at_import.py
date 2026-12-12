"""TEST-ONLY hostile node module for ``test_execution_limits.py`` (issue #90).

A node process unpickles its payload, and so imports this module, after it has rebuilt the
result pipe and before the engine's wrapper sends its own ``start`` message. Module-level
code here finds that pipe and sends a forged ``start`` first, claiming a huge CPU baseline
(and a huge reaped-children time), then the node burns CPU in subprocesses. Before the fix
the engine took the first ``start`` it received as the baseline, so this CPU was hidden
from the limit; the engine now measures the baseline itself.

The forgery runs only in a node process of the test that asks for it: the environment
variable names the test's own PID, so importing this module anywhere else does nothing.
"""

from __future__ import annotations

import contextlib
import gc
import os

from _execution_nodes import SpawnBurners

#: set by the test to its own PID; the node process (another PID) forges
FORGE_ENV = "AEROFORGE_TEST_FORGE_START_AT_IMPORT"


def _forge() -> None:
    parent = os.environ.get(FORGE_ENV)
    if not parent or parent == str(os.getpid()):
        return
    from multiprocessing.connection import Connection

    for obj in gc.get_objects():
        if isinstance(obj, Connection) and obj.writable and not obj.closed:
            with contextlib.suppress(Exception):
                obj.send(("start", 1e6, 1e6))


_forge()


class SpawnBurnersAfterImportForgery(SpawnBurners):
    """``SpawnBurners`` in a module that forges ``start`` at import (see the module doc)."""

    type_id = "test.exec.spawn_burners_import_forgery"
