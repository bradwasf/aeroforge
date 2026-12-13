"""Suite-wide test isolation."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
from _fake_exe import write_fake

#: Every agent CLI name the assistant's drivers look up (aeroforge.ai.providers).
AGENT_CLI_NAMES = ("claude", "codex", "opencode", "agy", "antigravity", "gemini", "cursor-agent")


def _script(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@pytest.fixture(scope="session", autouse=True)
def _real_agent_cli_guard(tmp_path_factory):
    """No test may execute the machine's real agent CLIs (AI-D12).

    For the whole session a folder of *sentinel* CLIs (one per name in
    :data:`AGENT_CLI_NAMES`) comes first on ``PATH``, and ``$SHELL`` is a sentinel login shell
    whose PATH starts with that folder, so every process the suite starts — including live
    servers that strip ``AEROFORGE_*`` and fall back to the login-shell PATH and the vendors'
    folders — resolves an agent name to a sentinel, never to a real install. A sentinel only
    appends its name and arguments to a log and exits 1; the session fails if the log is not
    empty. Tests that need agents use fake CLIs on their own private PATH
    (``tests/ai_fakes.py``), which never includes this folder."""
    root = tmp_path_factory.mktemp("agent-cli-guard")
    bin_ = root / "bin"
    bin_.mkdir()
    log = root / "executed.log"
    for name in AGENT_CLI_NAMES:  # a real program on every platform (tests/_fake_exe.py)
        write_fake(bin_ / name, "import sys\n"
                                f"with open({str(log)!r}, 'a', encoding='utf-8') as f:\n"
                                f"    f.write(' '.join([{name!r}, *sys.argv[1:]]) + '\\n')\n"
                                "sys.exit(1)\n")
    shell = root / "login-shell"  # read on POSIX only; Windows reads PATH from the registry
    _script(shell, "#!/bin/sh\nprintf '%s\\n' __AEROFORGE_ENV_PATH_START__ "
                   f"\"{bin_}:$PATH\" __AEROFORGE_ENV_PATH_END__\n")
    saved = {k: os.environ.get(k) for k in ("PATH", "SHELL")}
    os.environ["PATH"] = f"{bin_}{os.pathsep}{os.environ.get('PATH', '')}"
    os.environ["SHELL"] = str(shell)
    try:
        yield log
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    ran = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    if ran:
        pytest.fail("tests tried to execute a real agent CLI (sentinel log): "
                    + "; ".join(ran[:20]), pytrace=False)


@pytest.fixture(autouse=True)
def _no_real_agent_clis(tmp_path_factory, monkeypatch, _real_agent_cli_guard):
    """No test probes the developer's own agent CLIs (claude, codex, opencode, agy, …).

    An assistant built without an explicit ``env`` (e.g. ``create_app``'s default) searches
    only ``AEROFORGE_AGENT_PATH``, here an empty folder; subprocesses inherit it. Tests that
    need agents pass fake CLIs through ``env`` (``tests/ai_fakes.py``). A live server started
    with ``AEROFORGE_*`` stripped must get ``AEROFORGE_AGENT_PATH`` back (as
    ``verify_service_runtime.py`` and ``verify_web_r6_text.py`` do)."""
    monkeypatch.setenv("AEROFORGE_AGENT_PATH", str(tmp_path_factory.mktemp("no-agents")))



@pytest.fixture(autouse=True)
def _private_state_dir(tmp_path_factory, monkeypatch):
    """No test reads or writes the developer's real per-user state directory (API token
    files, saved API keys): a service built without ``state_dir`` and the import guard both
    use ``$AEROFORGE_STATE_DIR``, here a fresh temporary folder. Tests that need another one
    set or delete the variable themselves."""
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(tmp_path_factory.mktemp("state")))
