#!/usr/bin/env python3
"""Guard: AeroForge sends no telemetry (docs/release/privacy.md; T21 requirement 11).

The only network traffic the desktop app may start on its own is the update check and
download to the project's GitHub Releases (docs/release/privacy.md lists every request,
header and field). This check fails if

1. a dependency of any shipped part is a known telemetry, analytics or crash-reporting
   SDK (desktop ``Cargo.lock``, the root ``Cargo.lock``, ``uv.lock``, ``web/package-lock.json``,
   ``desktop/package-lock.json``);
2. desktop shell code outside its unit-test modules (every ``#[cfg(test)] mod … { … }`` block
   is cut out by brace matching; code after it is still scanned), its build script
   ``build.rs``, its ``tauri.conf.json`` or its splash UI contains a URL whose host is not
   loopback, a Tauri-internal origin, or the project's own GitHub Releases;
2b. the Python service (``python/aeroforge``, the sidecar every desktop user runs) contains a
   string literal, other than a docstring or a ``homepage=`` argument (provenance metadata),
   with a URL to any host but loopback; the two JSON Schema identifiers (``$id``/``$schema``,
   never fetched) and the project's own GitHub Releases (component downloads the user asks
   for, served from GitHub Releases; an f-string of module-level string names is checked as the URL it builds) are
   the only exceptions;
3. web UI source uses a beacon/analytics API (``navigator.sendBeacon``, a ``gtag``/``analytics``
   global) or a hard-coded absolute http(s) URL to a non-loopback host in a network call;
4. an update endpoint carries a template variable (``{{target}}``, ``{{current_version}}``,
   ...), which would send installation details to the server.

A text scan cannot see a URL assembled at run time (``format!("https://{}", host)``); the
measured request capture in ``tests/verify_desktop_live.py`` covers that. Standard library only. ``--root`` points it at another tree (its tests use that).
"""

from __future__ import annotations

import argparse
import ast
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
#: Python string literals that look like URLs but are identifiers, never requested.
PY_ALLOWED_PREFIXES = ("aeroforge.dev/schemas/", "json-schema.org/draft/")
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


_TEST_MOD = re.compile(r"#\[cfg\(test\)\]\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+\w+\s*([{;])")


_CHAR_LIT = re.compile(r"""'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]{1,6}\}|[nrt\\0'"])|[^\\'\n\r])'""")


def _is_ident(c: str) -> bool:
    return c == "_" or c.isalnum()


def _quoted_end(text: str, i: int) -> int:
    """Index just past the ``"`` closing the (escaped) string whose ``"`` is at ``i``."""
    n = len(text)
    i += 1
    while i < n and text[i] != '"':
        i += 2 if text[i] == "\\" else 1
    return min(i + 1, n)


def _skip_rust_token(text: str, i: int) -> int:
    """Index just past the comment, literal or identifier at ``i``; ``i + 1`` for any other
    character. Rust's lexical rules (DV-16): nested block comments; ``"…"``, ``b"…"`` and
    ``c"…"`` with escapes; raw ``r"…"``, ``br"…"``, ``cr"…"`` with any number of ``#``; char and
    byte literals as opposed to lifetimes and labels; raw identifiers."""
    n = len(text)
    if text.startswith("//", i):
        j = text.find("\n", i)
        return n if j < 0 else j
    if text.startswith("/*", i):
        depth, j = 1, i + 2
        while j < n and depth:
            if text.startswith("/*", j):
                depth, j = depth + 1, j + 2
            elif text.startswith("*/", j):
                depth, j = depth - 1, j + 2
            else:
                j += 1
        return j
    c = text[i]
    if c == '"':
        return _quoted_end(text, i)
    if c == "'":
        m = _CHAR_LIT.match(text, i)
        if m:
            return m.end()
        # a lifetime or label, read whole (DV-21: `'r"…"` is the lifetime `'r` and a string),
        # including a raw lifetime `'r#name`
        j = i + 1
        if text.startswith("r#", j) and j + 2 < n and _is_ident(text[j + 2]):
            j += 2
        while j < n and _is_ident(text[j]):
            j += 1
        return j
    if _is_ident(c) and not c.isdigit():
        j = i
        while j < n and _is_ident(text[j]):
            j += 1
        word = text[i:j]
        if word in ("r", "br", "cr"):
            k = j
            while k < n and text[k] == "#":
                k += 1
            if k < n and text[k] == '"':  # raw string: ends at " and the same number of #
                close = '"' + "#" * (k - j)
                e = text.find(close, k + 1)
                return n if e < 0 else e + len(close)
            if word == "r" and k == j + 1 and k < n and _is_ident(text[k]):
                # raw identifier r#name, read whole (DV-21: `r#r"…"` is `r#r` and a string)
                while k < n and _is_ident(text[k]):
                    k += 1
                return k
        if word in ("b", "c") and j < n and text[j] == '"':
            return _quoted_end(text, j)
        if word == "b" and j < n and text[j] == "'":
            m = _CHAR_LIT.match(text, j)
            return m.end() if m else j
        return j
    if c.isdigit():  # a number with its suffix (`1u8`, `0x7d`): never a literal prefix
        j = i
        while j < n and _is_ident(text[j]):
            j += 1
        return j
    return i + 1


def _block_end(text: str, open_at: int) -> int:
    """Index just past the ``}`` matching the ``{`` at ``open_at``; comments and literals are
    skipped by Rust's lexical rules (:func:`_skip_rust_token`). Returns ``len(text)`` if it
    never closes."""
    depth, i, n = 0, open_at, len(text)
    while i < n:
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        else:
            i = _skip_rust_token(text, i)
            continue
        i += 1
    return n


def non_test_rust(text: str) -> str:
    """Rust source without its unit-test modules (``#[cfg(test)] mod name { … }`` or ``;``).

    The file is walked token by token (:func:`_skip_rust_token`), so a module head is only
    recognised in code: the same characters inside a comment, string or raw string start
    nothing (DV-19). Only the module's own brace-balanced block is removed: code after it is
    kept and scanned (DV-7a). An unterminated block removes the rest of the file, which only
    ever happens for source that does not compile.
    """
    out, pos, i, n = [], 0, 0, len(text)
    while i < n:
        if text[i] == "#" and (m := _TEST_MOD.match(text, i)):
            out.append(text[pos:i])
            i = pos = m.end() if m.group(1) == ";" else _block_end(text, m.end() - 1)
            continue
        i = _skip_rust_token(text, i)
    out.append(text[pos:])
    return "".join(out)


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Module-level ``NAME = "text"`` (or an f-string of such names) assignments."""
    names: dict[str, str] = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            value = _resolve(node.value, names)
            if value is not None:
                names[node.targets[0].id] = value
    return names


def _resolve(node: ast.AST, names: dict[str, str]) -> str | None:
    """The text of a string constant, or of an f-string whose every placeholder is a plain
    name bound to a module-level string; else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif (isinstance(v, ast.FormattedValue) and v.conversion == -1 and v.format_spec is None
                  and isinstance(v.value, ast.Name) and v.value.id in names):
                parts.append(names[v.value.id])
            else:
                return None
        return "".join(parts)
    return None


def python_strings(source: str) -> list[tuple[int, str]]:
    """(line, value) of every string literal in ``source`` except docstrings and bare string
    statements (which are comments in effect) and ``homepage=`` arguments (provenance metadata
    shown to the user, never requested by AeroForge). An f-string whose placeholders are all
    module-level string names is checked whole, as the URL it builds; any other f-string is
    checked piece by piece."""
    tree = ast.parse(source)
    names = _module_strings(tree)
    skip: set[int] = set()
    out: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            skip.add(id(node.value))
        elif (isinstance(node, ast.keyword) and node.arg == "homepage"
              and isinstance(node.value, ast.Constant)):
            skip.add(id(node.value))
        elif isinstance(node, ast.JoinedStr) and (whole := _resolve(node, names)) is not None:
            out.append((node.lineno, whole))
            skip.update(id(v) for v in node.values)
    out += [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in skip]
    return sorted(out)


def _url_problems(where: str, text: str) -> list[str]:
    problems = []
    for m in URL.finditer(text):
        host, path = m.group(1).lower(), m.group(2) or ""
        if host not in ALLOWED_HOSTS:
            problems.append(f"{where}: URL to non-allowed host {m.group(0)!r}")
        elif host == "github.com" and not (host + path).startswith(ALLOWED_GITHUB_PREFIX):
            problems.append(f"{where}: GitHub URL outside the project's releases {m.group(0)!r}")
        if "{{" in path:
            problems.append(f"{where}: template variable in an endpoint {m.group(0)!r}")
    return problems


def check_python(root: Path) -> list[str]:
    """DV-7c: the sidecar may only name loopback URLs, the schema identifiers, and the
    project's own GitHub Releases (the component manager's downloads; run only when the
    user asks for a component)."""
    problems = []
    pkg = root / "python" / "aeroforge"
    for f in sorted(pkg.rglob("*.py")):
        rel = f.relative_to(root)
        try:
            strings = python_strings(f.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError as e:
            problems.append(f"{rel}: cannot parse for the telemetry scan ({e.msg})")
            continue
        for line, value in strings:
            for m in URL.finditer(value):
                host, path = m.group(1).lower(), m.group(2) or ""
                if host in {"127.0.0.1", "localhost"}:
                    continue
                if any((host + path).startswith(p) for p in PY_ALLOWED_PREFIXES):
                    continue
                if host == "github.com" and (host + path).startswith(ALLOWED_GITHUB_PREFIX + "/"):
                    continue
                problems.append(f"{rel}:{line}: URL to non-loopback host {m.group(0)!r}")
    return problems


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
    tauri = root / "desktop" / "src-tauri"
    files = list((tauri / "src").rglob("*.rs")) + list((root / "desktop" / "ui").rglob("*.[jh]*"))
    for extra in (tauri / "tauri.conf.json", tauri / "build.rs"):  # build.rs: DV-7b
        if extra.is_file():
            files.append(extra)
    for f in files:
        text = f.read_text(errors="replace")
        if f.suffix == ".rs":
            text = non_test_rust(text)
        problems += _url_problems(str(f.relative_to(root)), text)
    problems += check_python(root)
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
