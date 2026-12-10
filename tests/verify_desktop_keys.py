"""Throwaway updater keys and the release-build refusal (report §1.1, E1.19/E1.20).

The design says release builds refuse test keys. The refusal keys on a marker in the public
key's *untrusted comment*, which ``desktop/scripts/testkeys.py`` adds only to the string it
returns; the ``<name>.key.pub`` file the Tauri CLI wrote next to the private key keeps Tauri's
own comment. ``pubkey.rs`` classifies a key without the marker as a production key (Rust fact
test ``desktop/src-tauri/tests/verify_policy.rs::verify_unmarked_tauri_key_is_production``),
so copying that file into ``desktop/updater/pubkey.txt`` passes ``build.rs``.

Keys here are THROWAWAY, generated in pytest's temporary directory, never printed, deleted.
"""

from __future__ import annotations

import base64
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "desktop" / "scripts"))
import testkeys  # noqa: E402

needs_cli = pytest.mark.skipif(
    shutil.which("node") is None or not (REPO / "desktop" / "node_modules" / ".bin" / "tauri").exists(),
    reason="needs desktop/node_modules (the gate runs `npm ci` in desktop/ first)")


def _comment(b64: str) -> str:
    return base64.b64decode(b64.strip()).decode().splitlines()[0]


@needs_cli
def test_returned_public_key_is_marked(tmp_path):
    try:
        _, marked = testkeys.generate(tmp_path / "k", "t")
        assert testkeys.MARK in _comment(marked)
    finally:
        shutil.rmtree(tmp_path / "k", ignore_errors=True)


@needs_cli
@pytest.mark.xfail(strict=True, reason="defect DV-4: testkeys.py leaves Tauri's UNMARKED `<name>.key.pub` "
                   "beside the throwaway private key (and lifecycle --keep keeps it); pubkey.rs classifies it "
                   "as a production key, so build.rs would embed a throwaway key in a release build")
def test_no_unmarked_public_key_file_is_left_on_disk(tmp_path):
    try:
        testkeys.generate(tmp_path / "k", "t")
        for pub in (tmp_path / "k").glob("*.pub"):
            assert testkeys.MARK in _comment(pub.read_text()), pub.name
    finally:
        shutil.rmtree(tmp_path / "k", ignore_errors=True)
