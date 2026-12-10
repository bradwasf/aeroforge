"""``aeroforge-server``: serve the API with uvicorn on 127.0.0.1 only."""

from __future__ import annotations

import argparse
import socket
import sys

from aeroforge.server import HOST, PORT

__all__ = ["main", "port_is_free"]


def port_is_free(port: int, host: str = HOST) -> bool:
    """True if nothing listens on ``host:port`` and it can be bound (portable: no
    SO_REUSEADDR, so a port held by another process fails to bind on every OS)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="aeroforge-server", description=__doc__)
    ap.add_argument("--port", type=int, default=PORT, help=f"TCP port on {HOST} (default {PORT})")
    ap.add_argument("--home", help="AeroForge home (default: $AEROFORGE_HOME or <repo>/.aeroforge)")
    ap.add_argument("--workers", type=int, default=None,
                    help="concurrent analysis nodes per run for this process (default: the "
                    "execution settings, see GET/PUT /api/settings)")
    args = ap.parse_args(argv)
    if not port_is_free(args.port):
        sys.exit(f"aeroforge-server: {HOST}:{args.port} is already in use")
    import uvicorn

    from aeroforge.server.app import create_app
    from aeroforge.service import AeroForgeService

    app = create_app(AeroForgeService(args.home, max_workers=args.workers))
    uvicorn.run(app, host=HOST, port=args.port, log_level="info")


if __name__ == "__main__":  # pragma: no cover
    main()
