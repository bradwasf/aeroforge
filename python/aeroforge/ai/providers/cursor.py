"""Cursor's agent CLI (``cursor-agent``): detection only.

AeroForge finds the CLI and reports its version, but does not run turns with it: there is no
verified way to start it headlessly with its own file, shell and web tools switched off and
only AeroForge's MCP server attached, so it is listed as *unsupported* rather than run with
unbounded tools.
"""

from __future__ import annotations

from aeroforge.ai.probe import resolve_command
from aeroforge.ai.providers.base import DetectContext, Driver, ProviderStatus

__all__ = ["CursorDriver"]


class CursorDriver(Driver):
    id = "cursor"
    name = "Cursor agent"
    login_command = "cursor-agent login"
    tools_restricted = "none"
    turns_supported = False
    unsupported_reason = ("AeroForge cannot restrict the Cursor agent CLI to its own tools, so "
                          "it is detected but not used.")

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        st = self.base_status()
        path = ctx.binary_path or resolve_command("cursor-agent", ctx.env, ctx.platform)
        if path:
            st.found, st.path = True, path
            st.version = ctx.version_of("cursor-agent", path, timeout=10)
        else:
            st.message = "The Cursor agent CLI (`cursor-agent`) was not found."
        return st
