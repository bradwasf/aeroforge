"""TEST-ONLY node module for ``test_execution_limits.py`` (issue #90): burns 1.5 s of CPU
while it is imported in a node process (the test sets the environment variable to its own
PID, so importing it anywhere else costs nothing). CPU used before the engine's ``start``
is start-up, not the node's: it must not count towards the node's CPU limit."""

from __future__ import annotations

import os
import time

from _execution_nodes import BurnCPU

#: set by the test to its own PID; the node process (another PID) burns at import
SLOW_ENV = "AEROFORGE_TEST_SLOW_IMPORT"

if os.environ.get(SLOW_ENV) not in (None, "", str(os.getpid())):
    _t = time.process_time()
    while time.process_time() - _t < 1.5:
        pass


class BurnAfterSlowImport(BurnCPU):
    """``BurnCPU`` in a module that burns CPU at import (see the module doc)."""

    type_id = "test.exec.burn_after_slow_import"
