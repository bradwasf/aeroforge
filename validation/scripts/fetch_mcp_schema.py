"""Fetch the official MCP JSON Schema (protocol revision 2025-11-25) used by
``tests/verify_store_service_mcp.py``.

The schema is published in the ``modelcontextprotocol/modelcontextprotocol`` repository
(``schema/2025-11-25/schema.json``, licensed Apache-2.0 / MIT by that project). It is not
vendored into AeroForge; this script downloads it at a pinned commit and checks its SHA-256,
then prints the path to export::

    uv run python validation/scripts/fetch_mcp_schema.py [DEST]
    AEROFORGE_MCP_SCHEMA=<printed path> uv run pytest tests/verify_store_service_mcp.py

The file is JSON data only: it is parsed, never executed.
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

COMMIT = "c4c367f9f58296a7053f5c78a52fd02bfbb56a49"
URL = ("https://raw.githubusercontent.com/modelcontextprotocol/modelcontextprotocol/"
       f"{COMMIT}/schema/2025-11-25/schema.json")
SHA256 = "268a5f82ba70fd7e4b6dc4aa1e64f116f74b4d0edcb69dc046829c79dd4e97e7"
DEFAULT_DEST = Path.home() / ".cache" / "aeroforge" / "mcp-schema-2025-11-25.json"


def fetch(dest: Path = DEFAULT_DEST) -> Path:
    if dest.is_file() and hashlib.sha256(dest.read_bytes()).hexdigest() == SHA256:
        return dest
    with urllib.request.urlopen(URL, timeout=60) as r:
        data = r.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != SHA256:
        raise SystemExit(f"unexpected SHA-256 {digest} for {URL}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return dest


if __name__ == "__main__":
    print(fetch(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DEST))
