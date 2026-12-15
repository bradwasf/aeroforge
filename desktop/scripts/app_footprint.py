"""Measure desktop application files or probe the service in a fresh bundled interpreter.

    python app_footprint.py files RUNTIME WEB_DIST SHELL
    RUNTIME/bin/python3 -I -B app_footprint.py service [--trace]

The file comparison excludes separately packaged dependencies. Native and web artifacts
are counted whole, including linked code. The normalized tar.gz is a compression proxy.
Tracing and timing run separately to keep tracer overhead out of RSS and timings.
"""

from __future__ import annotations

import argparse
import gc
import gzip
import hashlib
import io
import json
import tarfile
import time
from pathlib import Path


def _sizes(files: dict[str, Path]) -> dict[str, int]:
    """Count logical bytes and a reproducible gzip tar with normalized metadata."""
    buf = io.BytesIO()
    total = 0
    with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=9, mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w") as archive:
            for name, path in sorted(files.items()):
                entry = tarfile.TarInfo(name)
                entry.size = path.stat().st_size
                total += entry.size
                with path.open("rb") as src:
                    archive.addfile(entry, src)
    return {"installed_bytes": total, "tar_gz_bytes": buf.tell()}


def files(runtime: Path, web: Path, shell: Path) -> dict[str, dict[str, int]]:
    """Measure a built shell, web bundle, AeroForge wheel tree and its entry points."""
    from runtime_sizes import site_packages

    site = site_packages(runtime)
    (info,) = site.glob("aeroforge-*.dist-info")
    if not (site / "aeroforge/__init__.py").is_file() or not (web / "index.html").is_file():
        raise ValueError("expected an installed AeroForge distribution and built web UI")
    # Use the wheel's own console script names to avoid counting unrelated launchers.
    import configparser

    config = configparser.ConfigParser()
    config.read(info / "entry_points.txt", encoding="utf-8")
    launchers = [
        runtime / folder / (name + suffix)
        for name in config["console_scripts"]
        for folder, suffix in (("bin", ""), ("Scripts", ".exe"))
    ]
    package = {
        "runtime/" + f.relative_to(runtime).as_posix(): f
        for f in [*(site / "aeroforge").rglob("*"), *info.rglob("*"), *launchers]
        if not f.is_symlink() and f.is_file()
    }
    ui = {
        "web/" + f.relative_to(web).as_posix(): f
        for f in web.rglob("*")
        if not f.is_symlink() and f.is_file()
    }
    native = {shell.name: shell}
    return {
        "python": _sizes(package),
        "web": _sizes(ui),
        "shell": _sizes(native),
        "total": _sizes(package | ui | native),
    }


def service(trace: bool) -> dict[str, int | float | str]:
    """Measure service initialization and a fixed sweep, or live Python allocations."""
    import psutil

    proc = psutil.Process()
    if trace:
        import tracemalloc

        tracemalloc.start()
    start = time.perf_counter()
    from aeroforge.server.app import create_app

    app = create_app()
    health = app.state.service.health()  # Desktop checks this before opening the IDE.
    ready = time.perf_counter()
    gc.collect()
    if trace:
        # Only the allocating frame, excluding import machinery and native allocations.
        snapshot = tracemalloc.take_snapshot().filter_traces(
            [tracemalloc.Filter(True, "*/site-packages/aeroforge/*")]
        )
        return {"live_bytes": sum(stat.size for stat in snapshot.statistics("filename"))}
    rss = proc.memory_info().rss
    first = time.perf_counter()
    from aeroforge.analyses.propulsion.propeller import actuator_disk_thrust_from_power

    def sweep() -> list[float]:
        # Synthetic inputs in W, m/s, kg/m³, m² and dimensionless loss factor.
        return [actuator_disk_thrust_from_power(100000.0, v, 1.2, 2.5, 0.8) for v in range(1, 101)]

    outputs = sweep()
    solved = time.perf_counter()
    gc.collect()
    loaded = proc.memory_info().rss
    warm = time.perf_counter()
    for _ in range(200):
        sweep()
    end = time.perf_counter()
    return {
        "ready_ms": 1000 * (ready - start),
        "rss": rss,
        "first_ms": 1000 * (solved - first),
        "combined_ms": 1000 * (ready - start + solved - first),
        "loaded_rss": loaded,
        "warm_ms": 1000 * (end - warm),
        "sha": hashlib.sha256(repr(outputs).encode()).hexdigest(),
        "nodes": health["node_types"],
        "solvers": health["solvers"],
    }


def main() -> None:
    """Print a machine-readable sample for the chosen workload."""
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    tree = modes.add_parser("files")
    for name in ("runtime", "web", "shell"):
        tree.add_argument(name, type=Path)
    modes.add_parser("service").add_argument("--trace", action="store_true")
    args = parser.parse_args()
    result = (
        service(args.trace) if args.mode == "service" else files(args.runtime, args.web, args.shell)
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
