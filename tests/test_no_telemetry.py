"""No-telemetry guard (scripts/check_no_telemetry.py; T21 requirement 11).

Expectations, fixed before running: the repository passes; each kind of violation in a
synthetic tree is reported (telemetry SDK in each lock type, a foreign host or another GitHub
path in desktop code, a template variable in an endpoint, a beacon in web code, an
opentelemetry API package next to an SDK); URLs inside Rust unit tests are ignored.
"""

from __future__ import annotations

import json
from pathlib import Path

import check_no_telemetry as T

REPO = Path(__file__).resolve().parent.parent


def tree(tmp_path: Path, *, rs: str = "", uv: list[str] = (), npm: list[str] = (),
         web: str = "") -> Path:
    (tmp_path / "desktop" / "src-tauri" / "src").mkdir(parents=True)
    (tmp_path / "desktop" / "src-tauri" / "src" / "lib.rs").write_text(rs)
    (tmp_path / "uv.lock").write_text("".join(f'[[package]]\nname = "{n}"\n\n' for n in uv))
    (tmp_path / "web" / "src").mkdir(parents=True)
    (tmp_path / "web" / "src" / "x.ts").write_text(web)
    pkgs = {"": {}} | {f"node_modules/{n}": {} for n in npm}
    (tmp_path / "web" / "package-lock.json").write_text(json.dumps({"packages": pkgs}))
    return tmp_path


def test_repository_is_clean():
    assert T.check(REPO) == []


def test_clean_synthetic_tree(tmp_path):
    rs = ('const A: &str = "https://github.com/bradwasf/aeroforge/releases/latest/download/latest.json";\n'
          'const B: &str = "http://127.0.0.1:47610/";\n'
          '#[cfg(test)]\nmod tests { const X: &str = "https://evil.example/"; }\n')
    assert T.check(tree(tmp_path, rs=rs, uv=["numpy", "opentelemetry-api"], npm=["react"])) == []


def test_violations_are_reported(tmp_path):
    rs = ('const A: &str = "https://telemetry.example.com/v1";\n'
          'const B: &str = "https://github.com/someone/else/releases";\n'
          'const C: &str = "https://github.com/bradwasf/aeroforge/releases/{{target}}/latest.json";\n')
    web = "navigator.sendBeacon('/x');\nfetch('https://api.example.net/e');\n"
    probs = T.check(tree(tmp_path, rs=rs, uv=["sentry-sdk", "opentelemetry-api", "opentelemetry-sdk"],
                         npm=["@sentry/browser", "posthog-js"], web=web))
    text = "\n".join(probs)
    for needle in ("telemetry.example.com", "someone/else", "template variable", "sentry-sdk",
                   "@sentry/browser", "posthog-js", "sendBeacon", "api.example.net",
                   "'opentelemetry-api' together with ['opentelemetry-sdk']"):
        assert needle in text, needle


def test_only_the_test_module_block_is_cut_out_braces_in_strings_included():
    src = ("fn a() { let s = \"}\"; let c = '{'; /* } */ // }\n}\n"
           "#[cfg(test)]\nmod tests { fn x() { let u = \"https://hidden.example\"; let r = r#\"}\"#; } }\n"
           "fn after() -> &'static str { \"https://after.example/x\" }\n"
           "#[cfg(test)] mod other;\nfn z() {}\n")
    out = T.non_test_rust(src)
    assert "hidden.example" not in out and "after.example" in out and "fn z() {}" in out


def test_python_docstrings_and_schema_ids_are_not_endpoints(tmp_path):
    root = tree(tmp_path)
    pkg = root / "python" / "aeroforge"
    pkg.mkdir(parents=True)
    (pkg / "m.py").write_text(
        '"""See https://docs.example/x for background."""\n'
        'ID = "https://aeroforge.dev/schemas/aircraft/1.json"\n'
        'S = "https://json-schema.org/draft/2020-12/schema"\n'
        'LOCAL = "http://127.0.0.1:47610/api"\n'
        'def f():\n    """https://also.example in a docstring."""\n')
    assert T.check(root) == []
    (pkg / "n.py").write_text('URL = f"https://api.example/v1/{1}"\n')
    assert any("api.example" in p for p in T.check(root))
