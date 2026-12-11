"""Export the OpenAPI schema: ``uv run python -m aeroforge.server.openapi`` writes
``schemas/openapi.json`` (a test fails when the committed file is out of date)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

__all__ = ["openapi_document", "render"]


def openapi_document() -> dict[str, Any]:
    import tempfile

    from aeroforge.server.app import create_app
    from aeroforge.service import AeroForgeService, Plugins

    with tempfile.TemporaryDirectory() as home:
        svc = AeroForgeService(home, plugins=Plugins())  # schema does not depend on plugins
        return create_app(svc).openapi()


def render() -> str:
    return json.dumps(openapi_document(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3] / "schemas" / "openapi.json"
    out.write_text(render(), encoding="utf-8")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
