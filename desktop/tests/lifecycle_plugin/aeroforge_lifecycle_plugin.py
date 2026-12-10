"""TEST-ONLY AeroForge plugin for the desktop lifecycle test (docs/design/desktop-updater.md L6).

Never shipped: ``desktop/scripts/lifecycle_test.py`` packs this file into a wheel and passes it to
``build_runtime.py --extra-package`` for the throwaway-key test runtime only; the release
workflow refuses a runtime whose ``RUNTIME.json`` lists test-only packages.

It registers one node type, ``lifecycletest.hold``, that keeps a graph run active until the file
named by ``AEROFORGE_TEST_HOLD_RELEASE`` exists (at most 10 minutes), so the test can check that an
update is deferred while a real service job runs. It computes nothing.
"""

from __future__ import annotations

import os
import time
from typing import Annotated

from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

MAX_HOLD_S = 600.0


class HoldOut(BaseModel):
    held: Annotated[float, Q("s")]


class HoldNode(AnalysisNode):
    """Holds a run open until a release file appears (lifecycle test only)."""

    type_id = "lifecycletest.hold"
    version = "1"
    produces = HoldOut

    def run(self, ctx: NodeContext) -> HoldOut:
        release = os.environ.get("AEROFORGE_TEST_HOLD_RELEASE", "")
        t0 = time.monotonic()
        while release and not os.path.exists(release) and time.monotonic() - t0 < MAX_HOLD_S:
            ctx.check_cancelled()
            time.sleep(0.1)
        return HoldOut(held=time.monotonic() - t0)


def register(plugins) -> None:
    plugins.node_types.register(HoldNode)
