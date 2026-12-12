"""TEST-ONLY node module for ``test_execution_limits.py`` (issue #101): in a node process it
burns CPU while it is imported, for ever (until the engine kills the process), so the
engine's wrapper never gets to send ``start``. Before the fix the CPU baseline stayed
``None`` and such a node had no CPU limit at all: it was bounded only by its wall-clock
timeout and the memory limit.

The burn runs only in a node process of the test that asks for it: the environment variable
names the test's own PID, so importing this module anywhere else does nothing.
"""

from __future__ import annotations

import os
import time

from _execution_nodes import BurnCPU

#: set by the test to its own PID; the node process (another PID) burns at import
NO_START_ENV = "AEROFORGE_TEST_NO_START"

if os.environ.get(NO_START_ENV) not in (None, "", str(os.getpid())):
    _t = time.monotonic()
    _x = 0
    while time.monotonic() - _t < 120:  # the test kills it long before: a bound, not a wait
        for _ in range(200_000):
            _x += 1


class BurnWithoutStart(BurnCPU):
    """``BurnCPU`` in a module whose import never returns in a node process."""

    type_id = "test.exec.burn_without_start"
