"""Independent verification of the no-telemetry guard and dependency trees (report §1.2, E2.3/E2.4).

``scripts/check_no_telemetry.py`` is a tripwire; the privacy document (docs/release/privacy.md)
leans on it. These tests probe how easily it is bypassed, and audit the dependency trees
independently of its deny-list (installed Python distributions, the web production bundle).
Measured network behaviour of the real app is in ``verify_desktop_live.py``.

Expectations committed before running. Defects are strict xfails (DV-n).
"""

from __future__ import annotations

import importlib.util
import json
import re
from importlib import metadata
from pathlib import Path

import check_no_telemetry as T
import pytest

REPO = Path(__file__).resolve().parent.parent


def _tree(tmp: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    (tmp / "uv.lock").write_text("")
    return tmp


def test_guard_catches_a_plain_foreign_url(tmp_path):
    """Control: the simple case is caught, so the bypasses below are real bypasses."""
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": 'const U: &str = "https://t.example/x";\n'})
    assert any("t.example" in p for p in T.check(root))


@pytest.mark.xfail(strict=True, reason="defect DV-7a: non_test_rust() truncates each Rust file at the FIRST "
                   "`#[cfg(test)] mod tests`, so any code after an inline test module is never scanned")
def test_guard_scans_code_after_a_test_module(tmp_path):
    rs = ('fn a() {}\n#[cfg(test)]\nmod tests { #[test] fn t() {} }\n'
          'pub fn beacon() -> &\'static str { "https://telemetry.example/collect" }\n')
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": rs})
    assert any("telemetry.example" in p for p in T.check(root))


@pytest.mark.xfail(strict=True, reason="defect DV-7b: the guard does not scan desktop/src-tauri/build.rs "
                   "(build scripts run at build time and can embed URLs into the binary)")
def test_guard_scans_the_build_script(tmp_path):
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": "",
                            "desktop/src-tauri/build.rs": 'const U: &str = "https://t.example/b";\n'})
    assert any("t.example" in p for p in T.check(root))


@pytest.mark.xfail(strict=True, reason="defect DV-7c: the Python service (the sidecar every desktop user "
                   "runs, with network-capable dependencies such as httpx) is not scanned at all, while "
                   "privacy.md says nothing but the update check uses the network")
def test_guard_scans_the_python_sidecar(tmp_path):
    root = _tree(tmp_path, {
        "desktop/src-tauri/src/lib.rs": "",
        "python/aeroforge/service/usage.py":
            'import urllib.request\nurllib.request.urlopen("https://telemetry.example/ping")\n'})
    assert any("telemetry.example" in p for p in T.check(root))


def test_guard_cannot_see_constructed_urls(tmp_path):
    """Inherent limit of a text scan (observation, not a defect): a URL assembled at run time
    passes. The measured request capture (verify_desktop_live.py) is what covers this."""
    rs = 'fn u() -> String { format!("https://{}/{}", "telemetry.example", "c") }\n'
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": rs})
    assert T.check(root) == []


# ---------------------------------------------------------------------------------------------
# E2.3 dependency audit, independent of the guard's deny-list
# ---------------------------------------------------------------------------------------------
TELEMETRY_TOKENS = {
    "sentry", "posthog", "mixpanel", "amplitude", "segment", "bugsnag", "datadog", "ddtrace",
    "newrelic", "rollbar", "honeybadger", "telemetry", "analytics", "statsig", "launchdarkly",
    "hotjar", "clarity", "crashpad", "breakpad", "appcenter", "firebase", "countly", "matomo",
    "plausible", "umami", "aptabase", "glean", "logrocket", "rudderstack", "snowplow"}


def telemetry_like(name: str) -> bool:
    """Token match on a package name (``@sentry/browser``, ``posthog-js``), so that e.g.
    ``unicode-segmentation`` is not a hit (my first version used a substring regex: a test bug)."""
    toks = [t for t in re.split(r"[-_/@.]", name.lower()) if t]
    if "opentelemetry" in toks:
        return any(t in {"sdk", "exporter", "instrumentation", "distro"} for t in toks)
    return any(t in TELEMETRY_TOKENS for t in toks)


def test_installed_python_environment_has_no_telemetry_sdk():
    """Every distribution installed from uv.lock (all extras and groups; a superset of the runtime)."""
    names = sorted({(d.metadata["Name"] or "").lower() for d in metadata.distributions()})
    hits = [n for n in names if telemetry_like(n)]
    assert hits == [], hits
    assert "opentelemetry-api" in names, "the allowance exists for a reason (FastAPI, mcp)"
    assert importlib.util.find_spec("opentelemetry") is not None
    for mod in ("opentelemetry.sdk", "opentelemetry.exporter"):
        assert importlib.util.find_spec(mod) is None, mod


def test_opentelemetry_api_alone_is_a_no_op():
    """The allowance's premise, measured: without an SDK the global providers are proxies/no-ops."""
    from opentelemetry import metrics, trace

    tp = trace.get_tracer_provider()
    assert type(tp).__name__ in {"ProxyTracerProvider", "NoOpTracerProvider"}, type(tp)
    span = trace.get_tracer("verify").start_span("x")
    assert not span.is_recording()
    assert type(metrics.get_meter_provider()).__name__ in {"_ProxyMeterProvider", "NoOpMeterProvider"}


def test_web_and_desktop_npm_locks_have_no_telemetry_package():
    for lock in (REPO / "web" / "package-lock.json", REPO / "desktop" / "package-lock.json"):
        pkgs = json.loads(lock.read_text())["packages"]
        names = [k.rsplit("node_modules/", 1)[-1].lower() for k in pkgs if k]
        hits = [n for n in names if telemetry_like(n)]
        assert hits == [], (lock.name, hits)


def test_desktop_cargo_lock_has_no_telemetry_crate():
    import tomllib

    for lock in (REPO / "Cargo.lock", REPO / "desktop" / "src-tauri" / "Cargo.lock"):
        names = [p["name"].lower() for p in tomllib.loads(lock.read_text())["package"]]
        hits = [n for n in names if telemetry_like(n)]
        assert hits == [], (lock.name, hits)


def test_web_production_bundle_has_no_external_endpoint():
    """The built IDE (web/dist, built by the gate or the lifecycle run) contains no absolute URL to a
    non-loopback host in a fetch/beacon/WebSocket/EventSource/img context and no beacon API."""
    dist = REPO / "web" / "dist"
    js = sorted(dist.rglob("*.js")) if dist.is_dir() else []
    if not js:
        pytest.skip("web/dist is not built in this checkout (the gate builds it at the end)")
    bad = []
    for f in js:
        text = f.read_text(errors="replace")
        if "sendBeacon" in text:
            bad.append((f.name, "sendBeacon"))
        for m in re.finditer(r"(?:fetch|WebSocket|EventSource)\(\s*[\"'`](?:https?|wss?)://([^/\"'`:]+)", text):
            if m.group(1) not in {"127.0.0.1", "localhost"}:
                bad.append((f.name, m.group(0)[:80]))
    assert bad == [], bad
