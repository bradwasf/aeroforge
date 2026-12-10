#!/usr/bin/env python3
"""Guard: AeroForge sends no telemetry (docs/release/privacy.md; T21 requirement 11).

The only network traffic the desktop app may start on its own is the update check and
download to the project's GitHub Releases (docs/release/privacy.md lists every request,
header and field). This check fails if

1. a dependency of any shipped part is a known telemetry, analytics or crash-reporting
   SDK (desktop ``Cargo.lock``, the root ``Cargo.lock``, ``uv.lock``, ``web/package-lock.json``,
   ``desktop/package-lock.json``);
2. desktop shell code outside its unit tests contains a URL whose host is not loopback, a
   Tauri-internal origin, or the project's own GitHub Releases;
3. web UI source uses a beacon/analytics API (``navigator.sendBeacon``, a ``gtag``/``analytics``
   global) or a hard-coded absolute http(s) URL to a non-loopback host in a network call;
4. an update endpoint carries a template variable (``{{target}}``, ``{{current_version}}``,
   ...), which would send installation details to the server.

Standard library only. ``--root`` points it at another tree (its tests use that).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# lowercase name prefixes of telemetry / analytics / crash-reporting packages
FORBIDDEN_PACKAGES = (
    "sentry", "@sentry/", "opentelemetry", "@opentelemetry/", "tracing-opentelemetry",
    "posthog", "mixpanel", "amplitude", "@amplitude/", "segment-analytics", "analytics-node",
    "@segment/", "datadog", "ddtrace", "dd-trace", "@datadog/", "bugsnag", "@bugsnag/", "rollbar",
    "newrelic", "honeybadger", "aptabase", "tauri-plugin-aptabase", "tauri-plugin-sentry",
    "applicationinsights", "@microsoft/applicationinsights", "logrocket", "@vercel/analytics",
    "react-ga", "plausible", "countly", "heap-api", "snowplow", "@snowplow/", "matomo", "umami",
    "rudder-sdk", "@rudderstack/", "telemetry", "glean-core", "crashpad", "breakpad",
)
# Instrumentation *APIs* that cannot send anything by themselves. Allowed only while no SDK or
# exporter is in the same lock: ``opentelemetry-api`` (a dependency of FastAPI >= 0.166 and of
# mcp) is a no-op without ``opentelemetry-sdk`` and an ``opentelemetry-exporter-*`` package, and
# FastAPI's built-in export additionally needs FASTAPI_OTEL_AUTO_CONFIGURE=true and an OTLP
# endpoint (fastapi/telemetry/_runtime.py). The desktop shell also strips those variables.
API_ONLY = {"opentelemetry-api": ("opentelemetry-sdk", "opentelemetry-exporter")}
ALLOWED_HOSTS = {
    "127.0.0.1", "localhost", "tauri.localhost", "ipc.localhost", "github.com",
    "objects.githubusercontent.com", "release-assets.githubusercontent.com",
}
ALLOWED_GITHUB_PREFIX = "github.com/bradwasf/aeroforge/releases"
URL = re.compile(r"\bhttps?://([A-Za-z0-9.-]+)(?::[0-9{}]+)?(/[^\s\"'`)<>]*)?")
WEB_FORBIDDEN = re.compile(r"navigator\.sendBeacon|\bgtag\(|window\.analytics|\bdataLayer\.push")


def forbidden(name: str) -> bool:
    n = name.lower()
    return any(n == p or n.startswith(p) or n.startswith(p.rstrip("/") + "-") for p in FORBIDDEN_PACKAGES)


def lock_packages(root: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for lock in (root / "Cargo.lock", root / "desktop" / "src-tauri" / "Cargo.lock", root / "uv.lock"):
        if lock.is_file():
            data = tomllib.loads(lock.read_text())
            out[str(lock.relative_to(root))] = [p["name"] for p in data.get("package", [])]
    for lock in (root / "web" / "package-lock.json", root / "desktop" / "package-lock.json"):
        if lock.is_file():
            pkgs = json.loads(lock.read_text()).get("packages", {})
            out[str(lock.relative_to(root))] = [k.rsplit("node_modules/", 1)[-1] for k in pkgs if k]
    return out


def non_test_rust(text: str) -> str:
    """Source before the unit-test module (``#[cfg(test)]`` + ``mod tests``)."""
    m = re.search(r"#\[cfg\(test\)\]\s*mod tests", text)
    return text[: m.start()] if m else text


def check(root: Path) -> list[str]:
    problems = []
    for lock, names in lock_packages(root).items():
        names = sorted(set(names))
        for n in names:
            if n in API_ONLY:
                enablers = [m for m in names if m.startswith(API_ONLY[n])]
                if enablers:
                    problems.append(f"{lock}: {n!r} together with {enablers} could export telemetry")
            elif forbidden(n):
                problems.append(f"{lock}: telemetry/analytics package {n!r}")
    src = root / "desktop" / "src-tauri" / "src"
    files = list(src.rglob("*.rs")) + list((root / "desktop" / "ui").rglob("*.[jh]*"))
    conf = root / "desktop" / "src-tauri" / "tauri.conf.json"
    if conf.is_file():
        files.append(conf)
    for f in files:
        text = f.read_text(errors="replace")
        if f.suffix == ".rs":
            text = non_test_rust(text)
        for m in URL.finditer(text):
            host, path = m.group(1).lower(), m.group(2) or ""
            if host not in ALLOWED_HOSTS:
                problems.append(f"{f.relative_to(root)}: URL to non-allowed host {m.group(0)!r}")
            elif host == "github.com" and not (host + path).startswith(ALLOWED_GITHUB_PREFIX):
                problems.append(f"{f.relative_to(root)}: GitHub URL outside the project's releases {m.group(0)!r}")
            if "{{" in path:
                problems.append(f"{f.relative_to(root)}: template variable in an endpoint {m.group(0)!r}")
    web = root / "web" / "src"
    for f in list(web.rglob("*.ts")) + list(web.rglob("*.tsx")):
        if ".test." in f.name:
            continue
        text = f.read_text(errors="replace")
        for m in WEB_FORBIDDEN.finditer(text):
            problems.append(f"{f.relative_to(root)}: analytics/beacon API {m.group(0)!r}")
        for m in re.finditer(r"(?:fetch|WebSocket|EventSource|XMLHttpRequest)\s*\(\s*['\"`](https?|wss?)://([A-Za-z0-9.-]+)", text):
            if m.group(2).lower() not in {"127.0.0.1", "localhost"}:
                problems.append(f"{f.relative_to(root)}: network call to {m.group(2)!r}")
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args()
    problems = check(args.root.resolve())
    for p in problems:
        print(f"telemetry check: {p}")
    if not problems:
        print("telemetry check: no telemetry, analytics or unexpected endpoints found")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
