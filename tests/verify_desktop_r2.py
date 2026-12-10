"""Verifier, round 2 (validation/reports/desktop-verification.md §3.1 A, C, D): re-checks of the
round-1 fixes beyond the implementer's tests and the round-1 verifier tests.

Expectations were committed before any of these ran. Defects are strict xfails (DV-n);
observations are plain tests that pin today's behaviour and say so in their names.
Keys: in-memory throwaway Ed25519 keys only (``ThrowawayKey`` from the round-1 tests).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "desktop" / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "release"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_no_telemetry as T  # noqa: E402  (scripts/ is on pytest's pythonpath)
import make_release  # noqa: E402
import sign_release  # noqa: E402
import verify_desktop_datastore as VD  # noqa: E402
import verify_release  # noqa: E402
from verify_desktop_release import ThrowawayKey  # noqa: E402

from aeroforge.project import datastore as DS  # noqa: E402

V = "0.2.0"
BASE = f"https://github.com/bradwasf/aeroforge/releases/download/v{V}/"
NAME = f"AeroForge_{V}_aarch64.app.tar.gz"


# =============================================================================================
# R-DV9: interrupted migration whose backup is missing or damaged
# =============================================================================================
def _interrupted(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    home = VD._v1_home(tmp_path)
    backups = VD._kill_mid_migration(tmp_path, home)
    assert (home / DS.JOURNAL_NAME).is_file(), "the journal marks the interrupted migration"
    return home, backups, VD._tree(home)


@pytest.mark.parametrize("damage", ["missing", "damaged-file", "damaged-manifest"])
def test_dv9_unusable_backup_means_nothing_is_migrated_and_the_home_is_untouched(tmp_path, damage):
    home, backups, interrupted = _interrupted(tmp_path)
    (b,) = [p for p in backups.iterdir() if (p / "manifest.json").is_file()]
    if damage == "missing":
        import shutil

        shutil.rmtree(b)
    elif damage == "damaged-file":
        f = b / "files" / "config.json"
        f.write_bytes(f.read_bytes() + b" ")
    else:
        (b / "manifest.json").write_text("{not json")
    for _ in range(2):  # and again on the next start: still nothing migrated
        with pytest.raises(DS.MigrationFailed) as ei:
            DS.migrate(home, backups, migrations=VD.CHAIN_OK, target=2)
        assert ei.value.restored is False
        assert VD._tree(home) == interrupted, "the home changed although nothing could be undone"
        assert (home / DS.JOURNAL_NAME).is_file()
        assert DS.read_data_version(home) == 1


def test_dv9_cli_reports_the_unusable_backup_with_a_failure_exit(tmp_path):
    import subprocess

    home, backups, _ = _interrupted(tmp_path)
    for b in backups.iterdir():
        if (b / "manifest.json").is_file():
            (b / "manifest.json").write_text("{}")
    r = subprocess.run([sys.executable, "-m", "aeroforge.project.datastore", "--json", "migrate",
                        "--home", str(home), "--backups", str(backups), "--app-version", "t"],
                       capture_output=True, text=True)
    doc = json.loads(r.stdout.strip().splitlines()[-1])
    assert r.returncode == 1 and doc["error"] == "migration_failed" and doc["restored"] is False, (r, doc)


# =============================================================================================
# R-DV3 / C: verify_release.py, further forms
# =============================================================================================
def _rel(tmp: Path, key: ThrowawayKey, trusted: str, *, manifest: dict | None = None) -> Path:
    d = tmp / "rel"
    d.mkdir()
    art = d / NAME
    art.write_bytes(os.urandom(4096))
    sig = key.sign(art.read_bytes(), trusted)
    (d / f"{NAME}.sig").write_text(sig)
    m = manifest or {"version": V, "notes": "x", "pub_date": "2026-12-10T00:00:00Z",
                     "platforms": {"darwin-aarch64": {"url": BASE + NAME, "signature": sig}}}
    (d / "latest.json").write_text(json.dumps(m))
    sums = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}" for f in sorted(d.iterdir())]
    (d / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    return d


@pytest.mark.parametrize("trusted", [
    f"timestamp:1\tfile:{NAME}",                                   # no version field at all
    f"timestamp:1\tfile:{NAME}\tversion:{V}\tversion:{V}",          # two version fields
    f"timestamp:1\tfile:{NAME}\tversion:{V} ",                     # trailing space
    f"timestamp:1\tfile:{NAME}\tversion:{V}+build.1",              # build metadata
    f"timestamp:1\tfile:{NAME}\tversion:v{V}",                     # v-prefixed
    f"timestamp:1\tfile:{NAME} version:{V}",                       # not a separate field
], ids=["none", "twice", "space", "build", "v", "nofield"])
def test_dv3_only_one_exact_version_field_verifies(tmp_path, trusted):
    k = ThrowawayKey()
    d = _rel(tmp_path, k, trusted)
    errs = verify_release.verify_dir(d, V, BASE, k.pubkey_text())
    assert any("does not name version" in e for e in errs), errs


def test_dv3_positive_control(tmp_path):
    k = ThrowawayKey()
    d = _rel(tmp_path, k, f"timestamp:1\tfile:{NAME}\tversion:{V}")
    assert verify_release.verify_dir(d, V, BASE, k.pubkey_text()) == []


def test_verify_release_rejects_a_manifest_url_on_another_host_or_scheme(tmp_path):
    k = ThrowawayKey()
    d = _rel(tmp_path, k, f"timestamp:1\tfile:{NAME}\tversion:{V}")
    m = json.loads((d / "latest.json").read_text())
    for url in ("http://github.com/bradwasf/aeroforge/releases/download/v0.2.0/" + NAME,
                "https://github.com.evil.example/bradwasf/aeroforge/releases/download/v0.2.0/" + NAME,
                "https://github.com/bradwasf/aeroforge/releases/download/v0.2.1/" + NAME):
        m["platforms"]["darwin-aarch64"]["url"] = url
        (d / "latest.json").write_text(json.dumps(m))
        make_release.write_sums(d)
        errs = verify_release.verify_dir(d, V, BASE, k.pubkey_text())
        assert any("is not under" in e for e in errs), (url, errs)


def test_observation_verify_release_accepts_a_manifest_with_no_platforms(tmp_path):
    """Observation (not a security defect: it offers nothing): ``"platforms": {}`` verifies."""
    k = ThrowawayKey()
    d = _rel(tmp_path, k, f"timestamp:1\tfile:{NAME}\tversion:{V}",
             manifest={"version": V, "notes": "", "pub_date": "x", "platforms": {}})
    assert verify_release.verify_dir(d, V, BASE, k.pubkey_text()) == []


def test_observation_verify_release_accepts_dot_dot_under_the_base_url(tmp_path):
    """Observation: the prefix test accepts ``<base>../v0.1.0/<name>``. Harmless because the
    client verifies the artifact against the manifest signature, which binds 0.2.0."""
    k = ThrowawayKey()
    d = _rel(tmp_path, k, f"timestamp:1\tfile:{NAME}\tversion:{V}")
    m = json.loads((d / "latest.json").read_text())
    m["platforms"]["darwin-aarch64"]["url"] = BASE + "../v0.1.0/" + NAME
    (d / "latest.json").write_text(json.dumps(m))
    make_release.write_sums(d)
    assert verify_release.verify_dir(d, V, BASE, k.pubkey_text()) == []


# =============================================================================================
# C: sign_release.check_draft, further forms of a damaged draft (no keys needed)
# =============================================================================================
def _draft(tmp: Path) -> Path:
    d = tmp / "draft"
    d.mkdir()
    (d / NAME).write_bytes(os.urandom(8192))
    (d / f"AeroForge_{V}_aarch64.dmg").write_bytes(os.urandom(512))
    (d / "artifacts-aarch64-apple-darwin.json").write_text(json.dumps({"version": V, "files": [
        {"file": NAME, "role": "update", "platform": "darwin-aarch64"},
        {"file": f"AeroForge_{V}_aarch64.dmg", "role": "installer", "platform": None}]}))
    make_release.write_template(d, V, "notes", BASE)
    (d / "artifacts-aarch64-apple-darwin.json").unlink()
    make_release.write_sums(d)
    assert sign_release.check_draft(d, V)["version"] == V  # positive control
    return d


def _resum(d: Path) -> None:
    make_release.write_sums(d)


@pytest.mark.parametrize("damage", ["symlink", "missing", "dup-line", "slash-name", "tpl-sha",
                                    "tpl-url", "no-platforms", "latest-json", "sums-only-tamper"])
def test_check_draft_refuses(tmp_path, damage):
    d = _draft(tmp_path)
    tpl_p = d / make_release.TEMPLATE
    tpl = json.loads(tpl_p.read_text())
    sums = d / "SHA256SUMS"
    if damage == "symlink":
        (d / "x.lnk").symlink_to(d / NAME)
        _resum(d)
    elif damage == "missing":
        (d / f"AeroForge_{V}_aarch64.dmg").unlink()
    elif damage == "dup-line":
        sums.write_text(sums.read_text() + sums.read_text().splitlines()[0] + "\n")
    elif damage == "slash-name":
        sums.write_text(sums.read_text() + f"{'0' * 64}  ../outside\n")
    elif damage == "tpl-sha":
        tpl["platforms"]["darwin-aarch64"]["sha256"] = "0" * 64
        tpl_p.write_text(json.dumps(tpl))
        _resum(d)
    elif damage == "tpl-url":
        tpl["platforms"]["darwin-aarch64"]["url"] = "https://github.com/bradwasf/aeroforge/releases/download/v0.1.0/" + NAME
        tpl_p.write_text(json.dumps(tpl))
        _resum(d)
    elif damage == "no-platforms":
        tpl["platforms"] = {}
        tpl_p.write_text(json.dumps(tpl))
        _resum(d)
    elif damage == "latest-json":
        (d / "latest.json").write_text("{}")
        _resum(d)
    elif damage == "sums-only-tamper":
        lines = sums.read_text().splitlines()
        lines[0] = "f" * 64 + lines[0][64:]
        sums.write_text("\n".join(lines) + "\n")
    with pytest.raises(sign_release.ReleaseError):
        sign_release.check_draft(d, V)


@pytest.mark.parametrize("tag", ["v0.2.0\n", "0.2.0", "v0.2", "v0.2.0+b1", "v0.2.0 ", pytest.param(
    "v\u0660.2.0", marks=pytest.mark.xfail(strict=True, reason="defect DV-17 (Nit): TAG_RE uses \\d, which "
                                         "in Python matches any Unicode digit, so 'v\u0660.2.0' (ARABIC-INDIC "
                                         "DIGIT ZERO) is accepted as a release tag; use [0-9] or re.ASCII. "
                                         "Every later comparison is exact, so it fails later, not silently"))])
def test_sign_release_refuses_a_malformed_tag(tag):
    assert not sign_release.TAG_RE.match(tag)


def test_observation_sign_release_has_no_prerelease_or_downgrade_or_size_check():
    """Observation (report §3.2 C): the signer checks neither that a pre-release draft is marked
    pre-release (so it can never become GitHub's "latest", the stable endpoint), nor that the
    version is newer than the published one, nor asset sizes. The client refuses all three
    (DV-5, newer-only comparator, DV-11), so these are defence-in-depth gaps only."""
    src = (REPO / "scripts" / "release" / "sign_release.py").read_text()
    assert "isPrerelease" not in src
    assert "releases/latest" not in src and "st_size" not in src


# =============================================================================================
# R-DV7: telemetry guard, further bypass attempts
# =============================================================================================
def _tree(tmp: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return tmp


BEACON = 'pub fn beacon() -> &\'static str { "https://telemetry.example/collect" }\n'


@pytest.mark.parametrize("inner", [
    'const S: &str = "}";',
    "const C: char = '}';",
    'const R: &str = r#"}"#;',
    "// }\n",
    "/* } */",
    "const U: char = '\\u{7d}';",
    'const Q: &str = "\\"}";',
], ids=["str", "char", "raw", "line-comment", "block-comment", "unicode-char", "escaped-quote"])
def test_dv7_braces_inside_a_test_module_do_not_hide_later_code(tmp_path, inner):
    rs = f"fn a() {{}}\n#[cfg(test)]\nmod tests {{\n    {inner}\n    #[test] fn t() {{}}\n}}\n{BEACON}"
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": rs})
    assert any("telemetry.example" in p for p in T.check(root))


@pytest.mark.xfail(strict=True, reason="defect DV-16 (Low): the brace matcher recognises raw strings only "
                   "when `r` is not preceded by a letter, so a raw BYTE string `br\"\\\"` (or C string "
                   "`cr\"\\\"`) inside a test module is read as an ordinary string whose `\\\"` escapes the "
                   "closing quote; the block then never closes and every line after the test module, "
                   "non-test code included, is cut from the scan")
@pytest.mark.parametrize("lit", ['br"\\"', 'cr"\\"', 'br#"\\"#'], ids=["br", "cr", "br-hash"])
def test_dv16_raw_byte_or_c_string_in_a_test_module_hides_later_code(tmp_path, lit):
    rs = f"fn a() {{}}\n#[cfg(test)]\nmod tests {{\n    const B: &[u8] = {lit};\n}}\n{BEACON}"
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": rs})
    assert any("telemetry.example" in p for p in T.check(root))


def test_dv7c_python_fstring_and_concatenated_literals_are_scanned(tmp_path):
    py = ('import httpx\nHOST = "x"\n'
          'def a(): return httpx.get(f"https://t1.example/{HOST}")\n'
          'def b(): return httpx.get("https://" "t2.example/p")\n')
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": "", "python/aeroforge/x.py": py})
    probs = T.check(root)
    assert any("t1.example" in p for p in probs) and any("t2.example" in p for p in probs), probs


def test_observation_python_bytes_literal_url_is_not_scanned(tmp_path):
    """Observation (documented text-scan limit, like run-time assembled URLs): a ``bytes``
    literal is not a ``str`` constant."""
    py = 'import urllib.request\ndef a(): return urllib.request.urlopen(b"https://t3.example/".decode())\n'
    root = _tree(tmp_path, {"desktop/src-tauri/src/lib.rs": "", "python/aeroforge/x.py": py})
    assert not any("t3.example" in p for p in T.check(root))


def test_the_real_tree_passes_the_guard():
    assert T.check(REPO) == []
