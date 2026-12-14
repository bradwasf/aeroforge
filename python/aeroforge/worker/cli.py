"""``aeroforge-worker``: the remote compute worker (status: experimental).

Commands::

    aeroforge-worker init-token [--token-file PATH]   create a new owner-only token file
    aeroforge-worker serve-stdio [--token-file PATH] [--store DIR] [--plugins MOD:ATTR]

``serve-stdio`` speaks ``aeroforge.worker/1`` on stdin/stdout and opens no network socket.
Run it on another machine through SSH (``ssh -T host aeroforge-worker serve-stdio``). The
token is never printed. Defaults: token file ``<state dir>/worker/worker-token``, store
``<state dir>/worker/store`` (state dir as for the API token, docs/api.md).
"""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

__all__ = ["main"]


def _state() -> Path:
    from aeroforge.server.security import state_dir

    return state_dir() / "worker"


def _plugins(spec: str | None):  # type: ignore[no-untyped-def]
    if spec is None:
        from aeroforge.service.plugins import discover

        return discover()
    mod, _, attr = spec.partition(":")
    obj = getattr(importlib.import_module(mod), attr or "plugins")
    return obj() if callable(obj) else obj


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aeroforge-worker", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    it = sub.add_parser("init-token", help="create a new owner-only worker token file")
    it.add_argument("--token-file", type=Path, default=None)
    sv = sub.add_parser("serve-stdio", help="serve aeroforge.worker/1 on stdin/stdout")
    sv.add_argument("--token-file", type=Path, default=None)
    sv.add_argument("--store", type=Path, default=None,
                    help="results, checkpoints and scratch (default <state dir>/worker/store)")
    sv.add_argument("--plugins", default=None,
                    help="MODULE:ATTR returning the node types and solvers to serve "
                         "(default: installed plugins)")
    a = ap.parse_args(argv)
    token_file = a.token_file or _state() / "worker-token"
    if a.cmd == "init-token":
        from aeroforge.server.security import new_token, write_token_file

        try:  # a --token-file directory keeps its mode (issue #186)
            write_token_file(token_file, new_token(), private_dir=a.token_file is None)
        except OSError as e:
            print(f"aeroforge-worker: cannot write the token file: {e}", file=sys.stderr)
            return 2
        print(f"aeroforge-worker: wrote a new token to {token_file} (mode 0600)")
        return 0
    from aeroforge.worker.client import read_token_file
    from aeroforge.worker.server import Worker, serve_stdio

    try:
        token = read_token_file(token_file)
    except (OSError, ValueError) as e:
        print(f"aeroforge-worker: cannot use the token file: {e}", file=sys.stderr)
        return 2
    worker = Worker(token, _plugins(a.plugins), a.store or _state() / "store")
    return serve_stdio(worker)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
