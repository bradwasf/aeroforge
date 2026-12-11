"""Suite-wide test isolation."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_real_agent_clis(tmp_path_factory, monkeypatch):
    """No test probes the developer's own agent CLIs (claude, codex, opencode, agy, …).

    An assistant built without an explicit ``env`` (e.g. ``create_app``'s default) searches
    only ``AEROFORGE_AGENT_PATH``, here an empty folder; subprocesses inherit it. Tests that
    need agents pass fake CLIs through ``env`` (``tests/ai_fakes.py``)."""
    monkeypatch.setenv("AEROFORGE_AGENT_PATH", str(tmp_path_factory.mktemp("no-agents")))
