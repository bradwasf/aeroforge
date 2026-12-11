"""Platform gate check: run in a container with an older glibc (see validation/reports/components.md).

Usage (from the repository root, after building and test-signing a release in
.tools/components-build/rel-test):

  docker run --rm --platform linux/arm64 -v "$PWD":/src:ro \
    -v "$PWD/.tools/components-build/rel-test":/rel:ro \
    python:3.13-slim-bookworm bash -c "pip install -q --target /tmp/deps cryptography installer; \
    mkdir -p /tmp/v/python/aeroforge /tmp/v/tests; touch /tmp/v/python/aeroforge/__init__.py; \
    cp -r /src/python/aeroforge/components /tmp/v/python/aeroforge/; \
    cp /src/tests/components_helpers.py /tmp/v/tests/; \
    PYTHONPATH=/tmp/deps python /src/validation/scripts/components_platform_gate.py"

Prints the host libc, the outcome of ``install xfoil`` and any xfoil artifact request the server
saw (there must be none: the refusal happens before download).
"""

from __future__ import annotations

import json
import platform
import sys
import tempfile
from pathlib import Path


def main() -> int:
    sys.path[:0] = ["/tmp/v/python", "/tmp/v/tests"]
    from aeroforge.components import ComponentManager
    from aeroforge.components.errors import ComponentError
    from components_helpers import HttpsServer, ThrowawayCA

    out: dict[str, object] = {"libc": platform.libc_ver()}
    with tempfile.TemporaryDirectory() as td:
        ca = ThrowawayCA(Path(td) / "ca")
        with HttpsServer(Path("/rel"), ca) as srv:
            m = ComponentManager(Path(td) / "s", trust_root="/rel/test-trust-root.json",
                                 ssl_context=ca.client_context())
            m.add_source("e2e", srv.url + "index.json")
            m.refresh()
            try:
                m.install("xfoil")
                out["xfoil"] = "INSTALLED (unexpected)"
            except ComponentError as e:
                out["xfoil"] = f"{type(e).__name__} (exit {e.exit_code}): {e}"
            out["requests_after_refusal"] = [r["path"] for r in srv.requests if "xfoil" in r["path"]]
    print(json.dumps(out, indent=1))
    return 0 if str(out["xfoil"]).startswith("PlatformError") and not out["requests_after_refusal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
