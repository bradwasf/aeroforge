"""No public text tells a user to edit a settings file or set an environment variable.

Every user setting is in Settings (the web screen, ``PUT /api/settings``, ``aeroforge settings
set``). This test scans what users read: the user documentation, the messages in the Python
package, and the strings of the web UI and the desktop shell, for instructions such as
"raise the quota in config.json", "set FOO in your environment" or "export FOO=…".

Maintainer documents (release process, licensing, design history, research) are allowed to
talk about files: each one is listed below with the reason.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# --- the patterns -------------------------------------------------------------------------
SET_ENV = re.compile(r"\b[Ss]et\s+`?\$?[A-Z][A-Z0-9_]{3,}\b")
FILES = r"(config\.json|desktop-settings\.json|sources\.json|[\w-]+\.toml)"
DOC_PATTERNS = [
    # an imperative near a settings file: "edit config.json", "raise it in ... config.json"
    re.compile(r"\b(edit|set|change|raise|add|put|write)\b[^.\n]{0,60}\b" + FILES + r"\b",
               re.I),
    # "in config.json" / "from `config.json`" / "the user's config.json"
    re.compile(r"\b(in|from|user's|your)\s+`?(<home>/)?config\.json`?", re.I),
    # "export FOO=..."
    re.compile(r"\bexport [A-Z][A-Z0-9_]*="),
    # "set AEROFORGE_TOOLS_DIR", "set `$FOO`": an environment variable as a user step
    SET_ENV,
    # "set the environment variable", "environment variable named ..."
    re.compile(r"\b(set|export|name[sd]?)\b[^.\n]{0,60}\benvironment variables?\b"
               r"|\benvironment variables?\b[^.\n]{0,60}\b(set|export|name[sd]?)\b", re.I),
]
CODE_PATTERNS = [
    re.compile(r"config\.json|desktop-settings\.json|sources\.json"),
    re.compile(r"\.toml\b"),
    re.compile(r"environment variable", re.I),
    re.compile(r"\bexport [A-Z_][A-Z0-9_]*="),
    SET_ENV,
]

# --- what is scanned, and the maintainer allow-list -----------------------------------------
#: Documents for maintainers or history, not instructions to users (path prefix: reason).
DOC_ALLOW: dict[str, str] = {
    "docs/design/": "design records for contributors (file formats, history), not user steps",
    "docs/research/": "background research notes",
    "docs/licensing-compliance.md": "maintainer process: licence policy files",
    "docs/release.md": "maintainer release process",
    "docs/release/process.md": "maintainer release process",
    "docs/release/key-management.md": "maintainer signing keys",
    "docs/release/code-signing.md": "maintainer signing process",
    "docs/release/third-party.md": "maintainer third-party review",
    "docs/release/sizes.md": "maintainer size budget",
    "docs/release/testing.md": "maintainer release testing",
    "docs/modules/desktop.md": "developer reference: building the desktop shell with a "
                               "throwaway test signing key",
    "docs/modules/airfoil-cfd-builds.md": "developer reference: compiler and OpenMP variables "
                                          "for building SU2 and Construct2D from source",
    "docs/modules/web.md": "developer reference: UI build-time origin and the end-to-end "
                           "test runner's options",
}
#: Python files whose messages are for packaging or developers (path: reason).
CODE_ALLOW: dict[str, str] = {
    "python/aeroforge/server/cli.py": "packaging and launch errors of the server process",
    "python/aeroforge/server/openapi.py": "developer tool that writes schemas/openapi.json",
    "python/aeroforge/project/datastore.py": "maintainer datastore tool (backups list files)",
    "python/aeroforge/components/": "component packaging and signing (maintainer manifests)",
}
#: Individual strings allowed anywhere (substring: reason).
STRING_ALLOW: dict[str, str] = {
    "the name of a variable in AeroForge's own process": "help of the managed-installation "
                                                         "option api_key_env (Advanced)",
}


def _allowed(rel: str, allow: dict[str, str]) -> bool:
    return any(rel == k or rel.startswith(k) for k in allow)


def doc_files() -> list[Path]:
    out = [ROOT / "README.md", ROOT / "SECURITY.md"]
    out += sorted((ROOT / "docs").rglob("*.md"))
    return [p for p in out if p.is_file()
            and not _allowed(p.relative_to(ROOT).as_posix(), DOC_ALLOW)]


def doc_hits(text: str) -> list[str]:
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        for pat in DOC_PATTERNS:
            m = pat.search(line)
            if m:
                hits.append(f"{n}: {m.group(0)!r}")
    return hits


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
        # attribute docstrings: a bare string expression statement anywhere
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            ids.add(id(node.value))
    return ids


def python_strings(source: str) -> list[tuple[int, str]]:
    """Every string constant and f-string literal part that is not a docstring and that
    contains whitespace (so it reads as a message, not a bare path such as "config.json")."""
    tree = ast.parse(source)
    docs = _docstring_nodes(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            if re.search(r"\s", node.value):
                out.append((node.lineno, node.value))
        elif isinstance(node, ast.JoinedStr):
            text = "".join(v.value for v in node.values
                           if isinstance(v, ast.Constant) and isinstance(v.value, str))
            if re.search(r"\s", text):
                out.append((node.lineno, text))
    return out


def code_hits(strings: list[tuple[int, str]]) -> list[str]:
    hits = []
    for n, s in strings:
        if any(a in s for a in STRING_ALLOW):
            continue
        for pat in CODE_PATTERNS:
            m = pat.search(s)
            if m:
                hits.append(f"{n}: {s[:120]!r}")
                break
    return hits


_JS_STRING = re.compile(r"""(["'`])((?:\\.|(?!\1).){3,}?)\1""")
_JSX_TEXT = re.compile(r">([^<>{}]*[A-Za-z][^<>{}]*)<")
_RS_STRING = re.compile(r'"((?:\\.|[^"\\])*)"')


def web_strings(source: str) -> list[tuple[int, str]]:
    out = []
    for n, line in enumerate(source.splitlines(), 1):
        if line.lstrip().startswith(("//", "*", "/*", "import ")):
            continue
        out += [(n, m.group(2)) for m in _JS_STRING.finditer(line)]
        out += [(n, m.group(1)) for m in _JSX_TEXT.finditer(line)]
    return [(n, s) for n, s in out if re.search(r"\s", s)]


def rust_strings(source: str) -> list[tuple[int, str]]:
    out = []
    in_tests = False
    for n, line in enumerate(source.splitlines(), 1):
        if line.strip().startswith("#[cfg(test)]"):
            in_tests = True  # unit tests at the end of the file never reach the UI
        if in_tests or line.lstrip().startswith("//"):
            continue
        out += [(n, m.group(1)) for m in _RS_STRING.finditer(line)]
    return [(n, s) for n, s in out if re.search(r"\s", s)]


# --- the tests ------------------------------------------------------------------------------
@pytest.mark.parametrize("path", doc_files(), ids=lambda p: p.relative_to(ROOT).as_posix())
def test_user_docs_never_say_edit_the_settings_file(path):
    hits = doc_hits(path.read_text(encoding="utf-8"))
    assert not hits, (f"{path.relative_to(ROOT)} tells users to edit a file or set an "
                      "environment variable; point to Settings instead:\n" + "\n".join(hits))


def _python_files() -> list[Path]:
    out = []
    for p in sorted((ROOT / "python" / "aeroforge").rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        if not _allowed(rel, CODE_ALLOW):
            out.append(p)
    return out


def test_python_messages_never_say_edit_the_settings_file():
    bad = {}
    for p in _python_files():
        hits = code_hits(python_strings(p.read_text(encoding="utf-8")))
        if hits:
            bad[p.relative_to(ROOT).as_posix()] = hits
    assert not bad, "messages that send users to a file or an environment variable:\n" + \
        "\n".join(f"{k}:\n  " + "\n  ".join(v) for k, v in bad.items())


def test_importer_messages_name_settings_not_limits_fields():
    # io/ is allow-listed above for file names; the limit messages it raises must still
    # name the setting, never a Python field
    for rel in ("python/aeroforge/io/reference.py", "python/aeroforge/io/_cad_worker.py"):
        for n, s in python_strings((ROOT / rel).read_text(encoding="utf-8")):
            assert "raise it explicitly" not in s and "Limits." not in s, f"{rel}:{n}: {s!r}"
            assert "environment variable" not in s.lower(), f"{rel}:{n}: {s!r}"


def test_web_and_desktop_strings_never_say_edit_the_settings_file():
    bad = {}
    web = [p for p in sorted((ROOT / "web" / "src").rglob("*.ts*"))
           if not p.name.endswith((".test.ts", ".test.tsx", ".gen.ts", ".d.ts"))]
    desk_ui = sorted((ROOT / "desktop" / "ui").glob("*.*"))
    for p in [*web, *desk_ui]:
        if p.suffix not in (".ts", ".tsx", ".js", ".html"):
            continue
        hits = code_hits(web_strings(p.read_text(encoding="utf-8")))
        if hits:
            bad[p.relative_to(ROOT).as_posix()] = hits
    for p in sorted((ROOT / "desktop" / "src-tauri" / "src").glob("*.rs")):
        hits = code_hits(rust_strings(p.read_text(encoding="utf-8")))
        if hits:
            bad[p.relative_to(ROOT).as_posix()] = hits
    assert not bad, "UI strings that send users to a file:\n" + \
        "\n".join(f"{k}:\n  " + "\n  ".join(v) for k, v in bad.items())


def test_every_allow_list_entry_has_a_reason_and_exists():
    for allow in (DOC_ALLOW, CODE_ALLOW, STRING_ALLOW):
        for k, why in allow.items():
            assert why.strip(), k
    for k in [*DOC_ALLOW, *CODE_ALLOW]:
        assert (ROOT / k).exists() or any(ROOT.glob(k.rstrip("/") + "*")), \
            f"allow-list entry {k} names nothing"


# --- the detector is not vacuous ---------------------------------------------------------------
def test_detectors_catch_the_old_wording():
    # the quota message as it was before Settings existed
    old_quota = ('_HOW = "a human can run it, or raise the quota in config.json '
                 '(section \\"agent\\")"\n')
    assert code_hits(python_strings(old_quota))
    old_custom = 'login = f"export {var}=…"\nmsg = "Environment variable MY_KEY is not set."\n'
    assert len(code_hits(python_strings(old_custom))) == 1  # the f-string has no export X=
    assert code_hits(python_strings('m = "Environment variable MY_KEY is not set."'))
    assert doc_hits("Only the user sets the quota, in `config.json`.")
    assert doc_hits("Policy is set in `<home>/config.json`:")
    assert doc_hits("raise the quota in config.json (section agent)")
    assert doc_hits("export AEROFORGE_HOME=/data/aeroforge")
    assert doc_hits("a custom endpoint names the environment variable holding its key")
    assert code_hits(web_strings('setError("edit config.json to fix it")'))
    # "set <ENV_VAR>" as a step (the AVL version message before this change)
    assert code_hits(python_strings(
        'r = f"build it with scripts/build_{n}.sh, or set AEROFORGE_TOOLS_DIR"\n'))
    assert doc_hits("Set `AEROFORGE_UI_ORIGIN` when the UI is served elsewhere.")
    assert not doc_hits("Set the theme in Settings.")
    assert not doc_hits("set CPU or GPU")  # too short to be a variable name
    # and lets ordinary text through
    assert not doc_hits("Open Settings → Advanced → AI agent limits.")
    assert not code_hits(python_strings('x = "config.json"\n'))  # a bare path, not a message
    assert not code_hits(python_strings('def f():\n    """Writes config.json."""\n'))
