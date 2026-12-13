"""Where this installation keeps things, and how an MCP client starts its server: read-only
facts for Settings (``GET /api/settings`` ``context``), so nobody has to work them out or
assemble a client configuration by hand. No secrets: paths and a command line only.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path
from typing import Any


def components_dir() -> str | None:
    """The component store root (solvers and databases installed through Updates & Data)."""
    from aeroforge.components.errors import ComponentError
    from aeroforge.components.store import default_root

    try:
        return str(default_root())
    except ComponentError:
        return None


def tools_dir() -> str | None:
    """The folder searched first for solver programs (``<repo>/.tools`` in a source checkout)."""
    from aeroforge.solvers.execution import tools_dir as _tools_dir

    d = _tools_dir()
    return str(d) if d is not None else None


def _installed(name: str) -> bool:
    """Whether ``name`` can be imported, without importing it (an import hook or a broken
    install that raises counts as not installed)."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def mcp_client(home: Path) -> dict[str, Any]:
    """``command`` and ``args`` that start ``aeroforge-mcp`` for this installation and home.

    ``--home`` is always given: the client starts the server with its own environment, where
    ``AEROFORGE_HOME`` (or the working directory) may differ from this service's. The MCP server
    keeps no state of its own (it never reads the API token or the saved keys), so it needs no
    state directory. ``available`` is false when the ``mcp`` package is not installed.
    """
    from aeroforge.solvers.execution import repo_root

    home_args = ["--home", str(home)]
    available = _installed("mcp")
    repo = repo_root()
    if repo is not None:  # a source checkout: run it through uv, as the docs show
        return {"command": "uv",
                "args": ["--directory", str(repo), "run", "aeroforge-mcp", *home_args],
                "available": available}
    bindir = Path(sys.executable).parent
    for name in ("aeroforge-mcp.exe", "aeroforge-mcp") if os.name == "nt" else ("aeroforge-mcp",):
        script = bindir / name
        if script.is_file():
            return {"command": str(script), "args": home_args, "available": available}
    return {"command": sys.executable, "args": ["-m", "aeroforge.mcp.server", *home_args],
            "available": available}
