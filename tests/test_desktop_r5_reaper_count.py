"""Issue #92: how ``verify_desktop_r5`` counts reapers left behind (``_all_reapers``).

The R5-28 tests assert ``_all_reapers(mark) - before == set()`` once their services are gone. The
count used to take every reaper of this checkout's interpreter on the machine, so another
checkout's gate, or another test, starting a service meanwhile failed the test with a reaper it
never started. It now counts the reapers whose environment carries the test's own token.

This file shows, with live services (POSIX), that the new count still catches a real leak and no
longer counts anyone else's reaper:

* a reaper that really outlives its service (simulated: stopped with SIGSTOP, so it cannot exit
  when its service ends; then the service is SIGKILLed and the reaper is re-parented) is counted,
  and the R5-28 assertion fails on it;
* a live reaper of a service started with another token, by the same interpreter (what a
  concurrent test or checkout looks like, and what the old count took for a leak), is not.

Every process here is started by this test and ended in ``finally``.
"""

from __future__ import annotations

import os
import signal
import sys
import time

import psutil
import pytest
import verify_desktop_orphans as O
import verify_desktop_r4 as R4
import verify_desktop_r5 as R5

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX reaper")


@posix
@pytest.mark.serial  # starts live services; timing like the R5-28 tests it backs
def test_a_leaked_reaper_is_counted_and_another_tests_reaper_is_not(tmp_path):
    mark, other = R5._new_mark(), R5._new_mark()
    before = R5._all_reapers(mark)
    assert before == set()
    mine, state, port = R5._supervised(tmp_path, "mine", tmp_path / "home-mine", mark=mark)
    leaked = None
    try:
        O._wait_up(state, port)
        # started after `before`, like a concurrent checkout's service in the middle of a test
        theirs, state2, port2 = R5._supervised(tmp_path, "theirs", tmp_path / "home-theirs",
                                               mark=other)
        try:
            O._wait_up(state2, port2)
            leaked = R5._reaper_of(mine.server_pid)
            foreign = R5._reaper_of(theirs.server_pid)
            # what the old count matched on: the same interpreter runs both reapers
            assert psutil.Process(foreign).cmdline()[0] == sys.executable
            assert R5._all_reapers(mark) == {leaked}  # alive with its service: not a leak yet
            # the leak: the reaper cannot end with its service, then the service dies
            os.kill(leaked, signal.SIGSTOP)
            os.kill(mine.server_pid, signal.SIGKILL)
            assert O._wait_gone(mine.server_pid, R4.BOUND + 5) is not None
            time.sleep(1.5)  # longer than the R5-28 bound for a reaper to follow its service
            assert O._alive(leaked)
            assert psutil.Process(leaked).ppid() != mine.server_pid  # re-parented: no ancestry
            left = R5._all_reapers(mark) - before
            assert left == {leaked}  # the R5-28 assertion `left == set()` fails on it
            assert foreign not in R5._all_reapers(mark)
            assert R5._all_reapers(other) == {foreign}
        finally:
            theirs.close()
    finally:
        if leaked is not None and O._alive(leaked):
            os.kill(leaked, signal.SIGKILL)  # started by this test (its own service's reaper)
            O._wait_gone(leaked, 5)
        mine.close()
    assert R5._all_reapers(mark) == set()
