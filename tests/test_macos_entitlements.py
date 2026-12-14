"""The bundled Python's hardened-runtime entitlements (issue #94 item 8).

Signing with the hardened runtime turns on library validation, which would stop the bundled
interpreter from loading component extension modules and user-rebuilt replacements of LGPL
libraries. ``desktop/macos/runtime.entitlements`` relaxes exactly that, and the signing guide
says to sign the interpreter with it.
"""

from __future__ import annotations

import plistlib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ENTITLEMENTS = REPO / "desktop" / "macos" / "runtime.entitlements"


def test_runtime_entitlements_disable_library_validation_only():
    ent = plistlib.loads(ENTITLEMENTS.read_bytes())
    assert ent == {"com.apple.security.cs.disable-library-validation": True}


def test_signing_guide_signs_the_interpreter_with_them():
    guide = " ".join((REPO / "docs" / "release" / "code-signing.md").read_text().split())
    assert "--options runtime" in guide
    assert "--entitlements desktop/macos/runtime.entitlements" in guide
    assert "com.apple.security.cs.disable-library-validation" in guide


def test_no_signing_step_re_signs_the_interpreter_with_deep():
    for doc in ("docs/release/code-signing.md", "docs/release.md"):
        text = " ".join((REPO / doc).read_text().split())
        assert "codesign --deep" not in text, doc
        assert "runtime.entitlements" in text, doc
