"""Local release pipeline (scripts/release.sh, scripts/release/*; docs/release.md).

Unit tests for the checks the pipeline relies on: version consistency between the tag and the
manifests, the gate-log contract with scripts/release/gate.sh, the SHA256SUMS logic, the minisign
signature check of SHA256SUMS, the issue #60 bundling-check detection, and the argument guards of
release.sh that keep test builds and publishing apart. No network, no Docker, no GitHub: the
publish path of release.sh is never executed here.

TEST ONLY: every key is a THROWAWAY Ed25519 key generated in memory per test.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("release_tools", REPO / "scripts/release/release_tools.py")
rt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rt)
_spec_mr = importlib.util.spec_from_file_location("make_release_for_tests", REPO / "desktop/scripts/make_release.py")
mr = importlib.util.module_from_spec(_spec_mr)
_spec_mr.loader.exec_module(mr)


# --- version consistency --------------------------------------------------------------------------


def _manifests(root: Path, *, version: str = "1.2.0", cargo: str | None = None,
               pyproject: str | None = None, tauri: str | None = None) -> Path:
    (root / "desktop" / "src-tauri").mkdir(parents=True, exist_ok=True)
    (root / "VERSION").write_text(version + "\n")
    (root / "Cargo.toml").write_text(
        f'[workspace]\nmembers = []\n\n[workspace.package]\nversion = "{cargo or version}"\n')
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "aeroforge"\nversion = "{pyproject or rt.pep440(version)}"\n')
    (root / "desktop" / "src-tauri" / "tauri.conf.json").write_text(
        json.dumps({"productName": "AeroForge", "version": tauri or version}))
    return root


def test_repository_tag_for_version_is_consistent() -> None:
    version = (REPO / "VERSION").read_text().strip()
    assert rt.version_errors(REPO, f"v{version}") == []
    assert rt.version_py_errors(REPO) == []


def test_consistent_manifests_pass(tmp_path: Path) -> None:
    assert rt.version_errors(_manifests(tmp_path), "v1.2.0") == []


def test_prerelease_uses_pep440_in_pyproject(tmp_path: Path) -> None:
    # SemVer 1.2.0-beta.3 is PEP 440 1.2.0b3 (scripts/version.py mapping, D-022)
    assert rt.version_errors(_manifests(tmp_path, version="1.2.0-beta.3"), "v1.2.0-beta.3") == []
    errs = rt.version_errors(_manifests(tmp_path, version="1.2.0-beta.3", pyproject="1.2.0-beta.3"),
                             "v1.2.0-beta.3")
    assert len(errs) == 1 and "pyproject.toml" in errs[0] and "'1.2.0b3'" in errs[0]


@pytest.mark.parametrize("tag", ["v1.2.1", "1.2.0", "v1.2.0-rc.1", "v1.2.0 ", "V1.2.0"])
def test_tag_must_be_v_plus_version(tmp_path: Path, tag: str) -> None:
    errs = rt.version_errors(_manifests(tmp_path), tag)
    assert len(errs) == 1 and "does not match VERSION" in errs[0]


@pytest.mark.parametrize(("field", "name"), [("cargo", "Cargo.toml"), ("pyproject", "pyproject.toml"),
                                             ("tauri", "tauri.conf.json")])
def test_each_manifest_mismatch_is_named(tmp_path: Path, field: str, name: str) -> None:
    errs = rt.version_errors(_manifests(tmp_path, **{field: "1.3.0"}), "v1.2.0")
    assert len(errs) == 1 and name in errs[0] and "1.3.0" in errs[0]


def test_unaccepted_version_form_is_refused(tmp_path: Path) -> None:
    errs = rt.version_errors(_manifests(tmp_path, version="1.2.0-dev.1", pyproject="1.2.0.dev1"),
                             "v1.2.0-dev.1")
    assert len(errs) == 1 and errs[0].startswith("VERSION:")


def test_version_py_check_catches_locations_the_direct_read_does_not(tmp_path: Path) -> None:
    """The direct read covers the three release manifests; version.py covers the lock files too."""
    for rel in ["VERSION", "scripts/version.py"] + [loc.path for loc in _version_locations()]:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO / rel, tmp_path / rel)
    assert rt.version_py_errors(tmp_path) == []
    lock = tmp_path / "desktop" / "package-lock.json"
    doc = json.loads(lock.read_text())
    doc["version"] = "9.9.9"
    lock.write_text(json.dumps(doc, indent=2) + "\n")
    errs = rt.version_py_errors(tmp_path)
    assert errs and any("package-lock.json" in e for e in errs)


def _version_locations():
    spec = importlib.util.spec_from_file_location("version_for_tests", REPO / "scripts/version.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses resolve their module through sys.modules
    spec.loader.exec_module(mod)
    return mod.locations()


# --- gate log --------------------------------------------------------------------------------


SHA = "0123456789abcdef0123456789abcdef01234567"


def _gate_log(commit: str = SHA, clean: str = "yes", mode: str = "full", body: str = "All checks passed.",
              exit_line: str = "EXIT=0") -> str:
    return (f"# aeroforge release gate\n# commit: {commit}\n# tree-clean: {clean}\n# mode: {mode}\n"
            f"# started: 2026-12-11T00:00:00Z\n\n==> cargo fmt\n{body}\n{exit_line}\n")


def test_passing_gate_log_is_accepted() -> None:
    assert rt.gate_log_errors(_gate_log(), SHA) == []


@pytest.mark.parametrize(("kwargs", "needle"), [
    ({"commit": "f" * 40}, "not '0123"),
    ({"clean": "no"}, "uncommitted"),
    ({"mode": "fast"}, "not 'full'"),
    ({"exit_line": "EXIT=1"}, "EXIT=0"),
    ({"body": "pytest: 1 failed"}, "All checks passed"),
])
def test_gate_log_refusals(kwargs: dict, needle: str) -> None:
    errs = rt.gate_log_errors(_gate_log(**kwargs), SHA)
    assert errs and any(needle in e for e in errs), errs


def test_appended_or_duplicated_gate_logs_are_refused() -> None:
    """Review of #71: a failing run with a passing run appended, or a duplicated header field,
    must not pass (gate.sh truncates its log, so these only arise from hand-edited logs)."""
    failing = _gate_log(exit_line="EXIT=1", body="pytest: 1 failed")
    assert any("more than one gate header" in e for e in rt.gate_log_errors(failing + _gate_log(), SHA))
    assert any("EXIT=" in e for e in rt.gate_log_errors(_gate_log(exit_line="EXIT=1\nEXIT=0"), SHA))
    dup = _gate_log().replace("# mode: full\n", "# mode: full\n# commit: " + SHA + "\n")
    assert any("more than once" in e for e in rt.gate_log_errors(dup, SHA))


def _meta(**over: str) -> str:
    fields = {"target": "x86_64-pc-windows-msvc", "version": "0.1.0", "test_key": "0",
              "commit": SHA, "tree_clean": "yes", "components_bundle": "yes", "host": "MINGW64 x86_64"}
    fields.update(over)
    return "".join(f"{k}={v}\n" for k, v in fields.items() if v != "<absent>")


def test_import_meta_accepts_a_clean_build_of_the_tag() -> None:
    assert rt.import_meta_errors(_meta(), "0.1.0", SHA, release=True) == []
    assert rt.import_meta_errors(_meta(tree_clean="archive"), "0.1.0", SHA, release=True) == []


@pytest.mark.parametrize(("over", "needle"), [
    ({"version": "0.0.9"}, "version"),
    ({"test_key": "1"}, "TEST build"),
    ({"commit": "f" * 40}, "not the tag's commit"),
    ({"commit": "<absent>"}, "not the tag's commit"),
    ({"commit": "unknown"}, "not the tag's commit"),
    ({"tree_clean": "no"}, "clean tree"),
    ({"tree_clean": "<absent>"}, "clean tree"),
    ({"tree_clean": "unknown"}, "clean tree"),
    ({"components_bundle": "no"}, "components bundle"),
])
def test_import_meta_refuses_stale_dirty_or_test_builds_in_a_release(over: dict, needle: str) -> None:
    """Review of #71 B1: an imported (Windows VM) build must come from the tag's commit, from a
    clean tree, with the components bundle; before the fix only version and test_key were checked."""
    errs = rt.import_meta_errors(_meta(**over), "0.1.0", SHA, release=True)
    assert errs and any(needle in e for e in errs), errs


def test_import_meta_in_a_test_build_checks_only_the_version() -> None:
    loose = _meta(test_key="1", commit="unknown", tree_clean="no", components_bundle="no")
    assert rt.import_meta_errors(loose, "0.1.0", SHA, release=False) == []
    assert rt.import_meta_errors(_meta(version="9.9.9"), "0.1.0", SHA, release=False)


def test_build_target_records_provenance_and_release_sh_checks_it() -> None:
    bt = (REPO / "scripts/release/build_target.sh").read_text(encoding="utf-8")
    assert 'echo "commit=$commit"' in bt and 'echo "tree_clean=$tree_clean"' in bt
    assert "git status --porcelain" in bt
    rs = (REPO / "scripts/release.sh").read_text(encoding="utf-8")
    assert 'import-meta --file "$bt" --version "$version" --commit "$commit"' in rs
    assert 'git archive --format=tar -o "$work/src.tar" "$commit"' in rs
    assert 'common=(--commit "$commit")' in rs


def test_build_target_bundles_from_an_empty_bundle_directory() -> None:
    """The bundler copies resources over a leftover AppDir/.app without deleting files that are
    no longer in desktop/runtime, so a file stripped by the licence policy would still ship (seen
    on Linux: a stale AppDir kept casadi plugins the runtime build had removed)."""
    bt = (REPO / "scripts/release/build_target.sh").read_text(encoding="utf-8")
    clean = bt.index('rm -rf "$bundle"')
    assert bt.index("bundle=desktop/src-tauri/target/$target/release/bundle") < clean
    assert clean < bt.index('tauri_build --bundles "$bundles"')


@pytest.mark.parametrize("bundles", ["appimage", "deb,appimage,rpm"])
def test_build_target_refuses_a_linux_appimage(tmp_path: Path, bundles: str) -> None:
    """linuxdeploy rewrites the bundled runtime's libraries (docs/release/third-party.md), so the
    Linux release is deb + rpm and an AppImage is refused before anything is built."""
    r = subprocess.run(["bash", "scripts/release/build_target.sh", "--target", "aarch64-unknown-linux-gnu",
                        "--out", str(tmp_path / "out"), "--bundles", bundles],
                       cwd=REPO, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "no AppImage for Linux" in r.stderr, r.stderr
    assert not (tmp_path / "out").exists()
    bt = (REPO / "scripts/release/build_target.sh").read_text(encoding="utf-8")
    assert 'os=linux; : "${bundles:=deb,rpm}"' in bt


def _package_updates(tmp_path: Path, kinds: list[str]) -> subprocess.CompletedProcess:
    b = tmp_path / "bundle"
    for kind in kinds:
        ext = "AppImage" if kind == "appimage" else kind
        (b / kind).mkdir(parents=True)
        (b / kind / f"AeroForge_0.1.0_arm64.{ext}").write_bytes(b"x")
    return subprocess.run([sys.executable, "desktop/scripts/package_updates.py", "--bundle-dir", str(b),
                           "--target", "aarch64-unknown-linux-gnu", "--version", "0.1.0",
                           "--out", str(tmp_path / "out")], cwd=REPO, capture_output=True, text=True,
                          timeout=60)


def test_package_updates_linux_deb_and_rpm_without_an_appimage(tmp_path: Path) -> None:
    r = _package_updates(tmp_path, ["deb", "rpm"])
    assert r.returncode == 0, r.stderr
    art = json.loads((tmp_path / "out" / "artifacts-aarch64-unknown-linux-gnu.json").read_text())
    assert {(f["file"], f["platform"]) for f in art["files"]} == {
        ("AeroForge_0.1.0_aarch64.deb", "linux-aarch64-deb"),
        ("AeroForge_0.1.0_aarch64.rpm", "linux-aarch64-rpm")}
    r = _package_updates(tmp_path / "with-appimage", ["appimage", "deb"])
    art = json.loads((tmp_path / "with-appimage" / "out" / "artifacts-aarch64-unknown-linux-gnu.json").read_text())
    assert {f["platform"] for f in art["files"]} == {"linux-aarch64", "linux-aarch64-deb"}
    r = _package_updates(tmp_path / "empty", [])
    assert r.returncode != 0 and "no installer or update artifact" in r.stderr


def test_build_target_reads_provenance_from_git(tmp_path: Path) -> None:
    """The provenance block, run on its own in a real checkout: clean, dirty and a wrong --commit."""
    bt = (REPO / "scripts/release/build_target.sh").read_text(encoding="utf-8")
    start = bt.index("# Provenance, read before anything is built")
    end = bt.index("\nfi\n", start) + 4
    block = "set -euo pipefail\ncommit=${1:-}\n" + bt[start:end] + 'echo "$commit $tree_clean"\n'
    script = tmp_path / "prov.sh"
    script.write_text(block)
    repo = tmp_path / "r"
    repo.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=repo, check=True, env=env)
    (repo / "f").write_text("x")
    subprocess.run([*git, "add", "f"], cwd=repo, check=True, env=env)
    subprocess.run([*git, "commit", "-qm", "c"], cwd=repo, check=True, env=env)
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, env=env,
                          capture_output=True, text=True).stdout.strip()
    run = lambda *a: subprocess.run(["bash", str(script), *a], cwd=repo, env=env,  # noqa: E731
                                    capture_output=True, text=True)
    assert run().stdout.split() == [head, "yes"]
    (repo / "untracked").write_text("y")
    assert run().stdout.split() == [head, "no"]
    bad = run("f" * 40)
    assert bad.returncode == 2 and "not this checkout's HEAD" in bad.stderr
    outside = tmp_path / "archive"
    outside.mkdir()
    r = subprocess.run(["bash", str(script), SHA], cwd=outside, env={**env, "GIT_CEILING_DIRECTORIES": str(tmp_path)},
                       capture_output=True, text=True)
    assert r.stdout.split() == [SHA, "archive"]


def test_plain_check_sh_output_is_not_a_release_gate_log() -> None:
    errs = rt.gate_log_errors("==> cargo fmt\nAll checks passed.\nEXIT=0\n", SHA)
    assert len(errs) == 1 and "not a release gate log" in errs[0]


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def gate_repo(tmp_path: Path) -> Path:
    """A throwaway git repo holding gate.sh and a stub scripts/check.sh."""
    (tmp_path / "scripts" / "release").mkdir(parents=True)
    shutil.copy2(REPO / "scripts/release/gate.sh", tmp_path / "scripts/release/gate.sh")
    (tmp_path / "scripts" / "check.sh").write_text(
        '#!/usr/bin/env bash\necho "==> stub"\n[[ -f FAIL ]] && exit 1\necho "All checks passed."\n')
    (tmp_path / ".gitignore").write_text("logs/\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "x")
    return tmp_path


def _run_gate(repo: Path) -> tuple[int, str]:
    log = repo / "logs" / "gate.log"
    p = subprocess.run(["bash", str(repo / "scripts/release/gate.sh"), str(log)], cwd=repo,
                       capture_output=True, text=True)
    return p.returncode, log.read_text()


def test_gate_sh_log_round_trip(gate_repo: Path) -> None:
    rc, text = _run_gate(gate_repo)
    head = _git(gate_repo, "rev-parse", "HEAD")
    assert rc == 0
    assert rt.gate_log_errors(text, head) == []
    assert rt.gate_log_errors(text, "0" * 40) != []


def test_gate_sh_records_a_dirty_tree(gate_repo: Path) -> None:
    (gate_repo / "untracked.txt").write_text("x")
    rc, text = _run_gate(gate_repo)
    errs = rt.gate_log_errors(text, _git(gate_repo, "rev-parse", "HEAD"))
    assert rc == 0 and any("uncommitted" in e for e in errs)


def test_gate_sh_records_a_failing_gate(gate_repo: Path) -> None:
    (gate_repo / "FAIL").write_text("")
    _git(gate_repo, "add", "-A")
    _git(gate_repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "f")
    rc, text = _run_gate(gate_repo)
    assert rc == 1 and text.rstrip().endswith("EXIT=1")
    assert rt.gate_log_errors(text, _git(gate_repo, "rev-parse", "HEAD")) != []


# --- checksums -------------------------------------------------------------------------------


def test_sha256_known_answer(tmp_path: Path) -> None:
    # FIPS 180-2, Appendix B.1: SHA-256("abc")
    (tmp_path / "abc").write_bytes(b"abc")
    assert rt.sha256_file(tmp_path / "abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


@pytest.fixture
def assets(tmp_path: Path) -> Path:
    d = tmp_path / "assets"
    d.mkdir()
    (d / "AeroForge_1.2.0_aarch64.dmg").write_bytes(os.urandom(70_000))  # > one 64 KiB read
    (d / "AeroForge_1.2.0_amd64.deb").write_bytes(b"deb")
    (d / "sbom-aarch64-apple-darwin.cdx.json").write_text("{}")
    (d / "empty.txt").write_bytes(b"")
    mr.write_sums(d)  # the writer the pipeline uses (desktop/scripts/make_release.py)
    return d


def test_make_release_sums_verify(assets: Path) -> None:
    assert rt.sums_errors(assets) == []


def test_sums_agree_with_an_independent_sha256sum(assets: Path) -> None:
    """Oracle: the system's shasum/sha256sum over the same files, in its own -c format."""
    tool = (["sha256sum"] if shutil.which("sha256sum") else ["shasum", "-a", "256"])
    if shutil.which(tool[0]) is None:
        pytest.fail("neither sha256sum nor shasum is available")  # both ship with macOS/Linux
    names = sorted(p.name for p in assets.iterdir() if p.name != "SHA256SUMS")
    out = subprocess.run([*tool, *names], cwd=assets, check=True, capture_output=True, text=True).stdout
    assert rt.parse_sums(out) == rt.parse_sums((assets / "SHA256SUMS").read_text())
    subprocess.run([*tool, "-c", "SHA256SUMS"], cwd=assets, check=True, capture_output=True)


def test_tampered_file_fails(assets: Path) -> None:
    (assets / "AeroForge_1.2.0_amd64.deb").write_bytes(b"deb!")
    assert rt.sums_errors(assets) == ["AeroForge_1.2.0_amd64.deb: SHA-256 differs from SHA256SUMS"]


def test_unlisted_and_missing_files_fail(assets: Path) -> None:
    (assets / "extra.exe").write_bytes(b"x")
    (assets / "empty.txt").unlink()
    errs = rt.sums_errors(assets)
    assert "extra.exe: not listed in SHA256SUMS" in errs
    assert "empty.txt: listed in SHA256SUMS but not in " + str(assets) in errs


def test_signature_file_is_exempt_but_nothing_else(assets: Path) -> None:
    (assets / "SHA256SUMS.minisig").write_text("sig")
    assert rt.sums_errors(assets) == []
    (assets / "SHA256SUMS.sig").write_text("sig")
    assert rt.sums_errors(assets) == ["SHA256SUMS.sig: not listed in SHA256SUMS"]


def test_subdirectories_and_symlinks_are_refused(assets: Path) -> None:
    (assets / "sub").mkdir()
    (assets / "link.dmg").symlink_to(assets / "AeroForge_1.2.0_aarch64.dmg")
    errs = rt.sums_errors(assets)
    assert any(e.startswith("sub: not a regular file") for e in errs)
    assert any(e.startswith("link.dmg: not a regular file") for e in errs)


@pytest.mark.parametrize("line", [
    "abc  file",                                     # short digest
    "A" * 64 + "  file",                             # uppercase hex is not sha256sum output
    "a" * 64 + " file",                              # one space, no mode marker
    "a" * 64 + "  ../escape",                        # not a plain name
    "a" * 64 + "  dir/file",
    "a" * 64 + "  ..",
    "a" * 64 + "  name ",                            # trailing space
])
def test_malformed_sums_lines(line: str) -> None:
    with pytest.raises(rt.CheckError):
        rt.parse_sums(line + "\n")


def test_duplicate_and_empty_sums_are_refused() -> None:
    with pytest.raises(rt.CheckError, match="twice"):
        rt.parse_sums(f"{'a' * 64}  f\n{'b' * 64}  f\n")
    with pytest.raises(rt.CheckError, match="empty"):
        rt.parse_sums("")


def test_binary_mode_marker_is_accepted() -> None:
    assert rt.parse_sums(f"{'a' * 64} *f.exe\n") == {"f.exe": "a" * 64}


def test_summary_lists_every_asset_after_verifying(assets: Path) -> None:
    lines = rt.summary_lines(assets)
    names = [ln.split()[-1] for ln in lines]
    assert names == [*sorted(p.name for p in assets.iterdir() if p.name != "SHA256SUMS"), "SHA256SUMS"]
    deb = next(ln for ln in lines if ln.endswith("AeroForge_1.2.0_amd64.deb"))
    assert deb.split()[:2] == [hashlib.sha256(b"deb").hexdigest(), "3"]
    (assets / "empty.txt").write_bytes(b"changed")
    with pytest.raises(rt.CheckError):
        rt.summary_lines(assets)


# --- minisign signature of SHA256SUMS ------------------------------------------------------------


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


class _Key:
    """minisign files built from the format spec (https://jedisct1.github.io/minisign/)."""

    def __init__(self) -> None:
        self.sk = Ed25519PrivateKey.generate()
        self.kid = os.urandom(8)

    def pub(self) -> str:
        raw = b"Ed" + self.kid + self.sk.public_key().public_bytes_raw()
        return f"untrusted comment: THROWAWAY test key\n{_b64(raw)}\n"

    def sign(self, data: bytes, trusted: str) -> str:
        sig = self.sk.sign(hashlib.blake2b(data, digest_size=64).digest())
        glob = self.sk.sign(sig + trusted.encode())
        return (f"untrusted comment: test\n{_b64(b'ED' + self.kid + sig)}\n"
                f"trusted comment: {trusted}\n{_b64(glob)}\n")


def test_minisig_round_trip_and_tampering() -> None:
    k = _Key()
    data = b"a" * 64 + b"  AeroForge_1.2.0_aarch64.dmg\n"
    sig = k.sign(data, "aeroforge v1.2.0 commit x file SHA256SUMS")
    assert rt.verify_minisig(data, sig, k.pub()) == "aeroforge v1.2.0 commit x file SHA256SUMS"
    with pytest.raises(rt.CheckError):
        rt.verify_minisig(data + b"x", sig, k.pub())
    with pytest.raises(rt.CheckError, match="signed by key"):
        rt.verify_minisig(data, sig, _Key().pub())
    edited = sig.replace("commit x", "commit y")
    with pytest.raises(rt.CheckError):
        rt.verify_minisig(data, edited, k.pub())


def test_minisig_from_the_project_signer_verifies() -> None:
    """Cross-check with the components' minisign implementation (aeroforge.components.signing)."""
    from aeroforge.components import signing

    kp = signing.generate_keypair()
    data = b"b" * 64 + b"  x\n"
    block = signing.sign(data, kp, "aeroforge test")
    assert rt.verify_minisig(data, block.to_text(), kp.public.to_text()) == "aeroforge test"


def test_verify_release_accepts_the_sums_signature_beside_sums(tmp_path: Path) -> None:
    """desktop/scripts/verify_release.py must not call SHA256SUMS.minisig an uncovered asset."""
    spec = importlib.util.spec_from_file_location("verify_release_for_tests",
                                                  REPO / "desktop/scripts/verify_release.py")
    vr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vr)
    (tmp_path / "a.bin").write_bytes(b"a")
    (tmp_path / "latest.json").write_text(json.dumps({"version": "1.2.0", "platforms": {}}))
    mr.write_sums(tmp_path)
    (tmp_path / "SHA256SUMS.minisig").write_text("sig")
    errs = vr.verify_dir(tmp_path, "1.2.0", "https://example.invalid/", _b64(_Key().pub().encode()))
    assert not any("does not cover" in e for e in errs), errs
    (tmp_path / "other.bin").write_bytes(b"o")
    errs = vr.verify_dir(tmp_path, "1.2.0", "https://example.invalid/", _b64(_Key().pub().encode()))
    assert any("does not cover: ['other.bin']" in e for e in errs), errs


# --- bundling check (issue #60) ----------------------------------------------------------------


@pytest.mark.parametrize(("la", "notices", "ok"), [
    ("def audit():\n    pass\n", "la.audit()\n", False),
    ("def bundle_blockers(r, e=()):\n    return []\n", "la.audit()\n", False),
    ("def audit():\n    pass\n", "la.bundle_blockers(r)\n", False),
    ("def bundle_blockers(r, e=()):\n    return []\n", "x = la.bundle_blockers(r, [])\n", True),
    # a mention in a comment or string is not a call
    ("def bundle_blockers(r):\n    return []\n", "# bundle_blockers(r)\ns = 'bundle_blockers()'\n", False),
])
def test_bundling_check_detection(tmp_path: Path, la: str, notices: str, ok: bool) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "desktop" / "scripts").mkdir(parents=True)
    (tmp_path / "scripts" / "license_audit.py").write_text(la)
    (tmp_path / "desktop" / "scripts" / "installer_notices.py").write_text(notices)
    assert rt.bundling_check_status(tmp_path)[0] is ok


def test_bundling_check_missing_files(tmp_path: Path) -> None:
    assert rt.bundling_check_status(tmp_path) == (
        False, "scripts/license_audit.py or desktop/scripts/installer_notices.py is missing")


# --- release.sh guards -------------------------------------------------------------------------


def _release_sh(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", str(REPO / "scripts/release.sh"), *args], cwd=REPO,
                          capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)


@pytest.mark.parametrize(("args", "needle"), [
    (["--no-gate"], "--no-gate is allowed only with --test-key"),
    (["--publish", "--test-key"], "--publish refuses a --test-key build"),
    (["--publish", "--plan"], "exclude each other"),
    (["--bogus"], "unknown argument --bogus"),
])
def test_release_sh_argument_guards(args: list[str], needle: str) -> None:
    """Refused before any preflight step runs (no git, uv, Docker or network)."""
    p = _release_sh(*args)
    assert p.returncode == 2 and needle in p.stderr, (p.stdout, p.stderr)


def test_release_scripts_parse_with_bash_3_2_syntax() -> None:
    for f in ["scripts/release.sh", *sorted(str(p.relative_to(REPO)) for p in (REPO / "scripts/release").glob("*.sh"))]:
        subprocess.run(["bash", "-n", str(REPO / f)], check=True)


def _code_lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text().splitlines() if not ln.lstrip().startswith("#")]


def test_release_sh_publish_is_draft_only_and_never_tags() -> None:
    """Source guards: one `gh release create`, always --draft --verify-tag; no tag creation or
    push, no publishing of a draft, no shell tracing that could echo values."""
    code = _code_lines(REPO / "scripts/release.sh")
    creates = [ln for ln in code if "gh release create" in ln]
    assert len(creates) == 1 and "--draft" in creates[0] and "--verify-tag" in creates[0]
    command = re.compile(r"(^|[;&|(`]|\$\()\s*(git\s+(push|tag)|gh\s+(api|release\s+(edit|delete|upload)))\b")
    for ln in code:
        assert not command.search(ln), ln
        assert "--draft=false" not in ln and "set -x" not in ln, ln
    assert any('read -r -p "Type the tag' in ln for ln in code)


def test_release_sh_passes_key_files_only_as_paths() -> None:
    """Key files are handed to the signing tools as paths; this script never reads, prints or
    copies their contents."""
    allowed = re.compile(r'(-[fnz] "\$(updater|minisign)_key"|--key "\$updater_key"|-s "\$minisign_key"|'
                         r'\$\{minisign_key%\.\*\}|(updater|minisign)_key=)')
    for ln in _code_lines(REPO / "scripts/release.sh"):
        for var in ("$updater_key", "$minisign_key", "${minisign_key"):
            if var in ln:
                assert allowed.search(ln), ln
