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
import pytest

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


# DV-16: Rust's lexical forms inside a test module never hide the code after it, and the
# module itself is still cut out (each case is a whole statement or item).
RUST_FORMS = {
    "byte-raw": 'const B: &[u8] = br"\\";',
    "c-raw": 'const C: &core::ffi::CStr = cr"\\";',
    "byte-raw-hash": 'const B: &[u8] = br##"a "# } \\"##;',
    "raw-hashes-quote": 'const R: &str = r###"}"## "#"###;',
    "byte-str": 'const B: &[u8] = b"\\"}";',
    "c-str": 'const C: &core::ffi::CStr = c"\\"}";',
    "byte-char": "const B: u8 = b'}';",
    "byte-char-escape": "const B: u8 = b'\\'';",
    "char-quote": "const Q: char = '\\'';",
    "char-unicode": "const U: char = '\\u{7d}';",
    "lifetimes": "fn f<'a>(x: &'a str) -> &'a str { 'outer: loop { break 'outer x; } }",
    "nested-comment": "/* outer /* inner } */ still a comment } */",
    "doc-comment": "/// }\n//! {\n",
    "raw-ident": "fn r#type() -> u8 { 1u8 }",
    "number-suffix": "const N: u32 = 0x7d_u32 + 1e3 as u32;",
    "non-ascii-ident": "const É: char = '}';",
    # DV-21: a lifetime or raw identifier ending in r/b/c directly before a string (rustc lexes
    # `'r"}"` as the lifetime 'r then the string "}", not a raw string)
    "lifetime-r-string": "macro_rules! eat { ($($t:tt)*) => {} } eat! { 'r\"}\" 'b\"}\" 'c\"}\" }",
    "raw-ident-r-string": "macro_rules! eat { ($($t:tt)*) => {} } eat! { r#r\"}\" r#br\"}\" }",
    "raw-lifetime": "macro_rules! eat { ($($t:tt)*) => {} } eat! { 'r#a\"}\" 'r#r }",
}


@pytest.mark.parametrize("form", list(RUST_FORMS.values()), ids=list(RUST_FORMS))
def test_rust_lexical_forms_in_a_test_module_do_not_hide_later_code(form):
    src = ("fn a() {}\n#[cfg(test)]\nmod tests {\n    " + form + "\n"
           '    fn h() -> &\'static str { "https://hidden.example/x" }\n}\n'
           'pub fn after() -> &\'static str { "https://after.example/collect" }\n')
    out = T.non_test_rust(src)
    assert "after.example" in out, form
    assert "hidden.example" not in out, form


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


# Merge of main (after #28): #38's component manager names the project's own GitHub Releases
# through an f-string, and the aero adapters carry upstream ``homepage=`` metadata.
def test_python_project_releases_and_homepage_metadata(tmp_path):
    root = tree(tmp_path)
    pkg = root / "python" / "aeroforge"
    pkg.mkdir(parents=True)
    (pkg / "dist.py").write_text(
        'REPO = "bradwasf/aeroforge"\n'
        'DL = f"https://github.com/{REPO}/releases/download"\n'
        'INDEX = f"{DL}/components-index/index.json"\n'
        'info = Info(homepage="https://github.com/peterdsharpe/NeuralFoil")\n')
    assert T.check(root) == []
    bad = {
        "other-repo.py": 'REPO = "someone/else"\nDL = f"https://github.com/{REPO}/releases/download"\n',
        "prefix-only.py": 'REPO = "bradwasf/aeroforge-x"\nDL = f"https://github.com/{REPO}/releases/x"\n',
        "unresolved.py": 'def f(r):\n    return f"https://github.com/{r}/releases/download"\n',
        "not-homepage.py": 'info = Info(url="https://github.com/peterdsharpe/NeuralFoil")\n',
        "homepage-dict.py": 'D = {"homepage": "https://collector.example/x"}\n',
        "github-plain.py": 'U = "https://github.com/bradwasf/aeroforge/issues"\n',
    }
    for name, src in bad.items():
        (pkg / name).write_text(src)
        assert any(name in p for p in T.check(root)), name
        (pkg / name).unlink()



# DV-19: the test-module marker inside a comment or a string is text, not a module: the code
# after it stays checked. Found by fuzzing against rustc (PR #36 fix round 4: 10,300 generated
# files, 4,945 accepted by rustc 1.100.1, edition 2024, 0 misses).
MARKER_IN_TEXT = {
    "line-comment": "// see #[cfg(test)] mod tests {\n",
    "doc-comment": "/// #[cfg(test)] mod t {\n",
    "block-comment": "/* #[cfg(test)] mod t { */\n",
    "string": 'pub const D: &str = "#[cfg(test)] mod t {";\n',
    "raw-string": 'pub const D: &str = r#"#[cfg(test)] mod t {"#;\n',
    "char-then-marker-text": "pub const Q: char = '#'; // [cfg(test)] mod t {\n",
}


@pytest.mark.parametrize("prefix", list(MARKER_IN_TEXT.values()), ids=list(MARKER_IN_TEXT))
def test_a_test_module_marker_in_a_comment_or_string_is_not_a_module(prefix):
    src = (prefix + 'pub fn mid() -> &\'static str { "https://mid.example/collect" }\n'
           '#[cfg(test)]\nmod tests {\n    const H: &str = "https://hidden.example/x";\n}\n'
           'pub fn after() -> &\'static str { "https://after.example/collect" }\n')
    out = T.non_test_rust(src)
    assert "mid.example" in out and "after.example" in out, prefix
    assert "hidden.example" not in out, prefix
