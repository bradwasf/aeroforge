"""Where official components are distributed: GitHub Releases on ``bradwasf/aeroforge`` (D-050).

The owner decided (D-050) that the official index and every artifact it names are GitHub
Releases assets of the AeroForge repository, addressed in the release-asset URL form
``https://github.com/bradwasf/aeroforge/releases/download/<tag>/<asset>``. The repository
becomes public by the owner's action; until then (and until the maintainer commits the
production keyset, design §4.5) the official source cannot be used, and the client never
carries GitHub credentials.

Hosting changes nothing about trust: the client verifies the index's threshold signature
against the keyset read from configuration (the packaged ``trust/keyset.json``, or an explicit
``--trust-root``), and each artifact's size, SHA-256 and signature, exactly as for any other
source. GitHub answers a release-asset URL with a redirect to its asset host; the fetcher
follows only ``https://`` redirects.

Release layout (design §10.1; assembled by ``scripts/components/make_index.py``, which writes
``release-plan.json`` next to the index; uploading is the maintainer's step):

* ``components-index``: the rolling release the client reads. Assets: ``index.json``,
  ``index.json.minisig`` and every keyset transition record (``keyset-<N>.json`` and its
  ``.minisig``), which the client fetches next to the index. Its assets are replaced at each
  publication; rollback protection is the signed, strictly increasing index version.
* ``components-index-v<N>``: an immutable copy of index version ``N`` (same assets), for audit.
* ``components-<id>-<version>-r<revision>``: one immutable release per component revision with
  all its artifacts (payloads for every platform, source artifacts including the toolchain
  sources a GPL binary needs) and each artifact's ``.minisig``. An artifact's ``signature`` in
  the index is a name relative to its URL, so it resolves to the same release.
"""

from __future__ import annotations

import re
import urllib.parse

REPOSITORY = "bradwasf/aeroforge"
RELEASES_DOWNLOAD = f"https://github.com/{REPOSITORY}/releases/download"
OFFICIAL_SOURCE_ID = "aeroforge-official"
INDEX_TAG = "components-index"
OFFICIAL_INDEX_URL = f"{RELEASES_DOWNLOAD}/{INDEX_TAG}/index.json"

_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ASSET = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_ASSET_URL = re.compile(r"^" + re.escape(RELEASES_DOWNLOAD) + r"/([^/?#]+)/([^/?#]+)$")


def component_tag(cid: str, version: str, revision: int) -> str:
    """The release tag holding one component revision's artifacts."""
    tag = f"components-{cid}-{version}-r{revision}"
    if not _TAG.match(tag) or ".." in tag or tag.endswith((".", ".lock")):
        raise ValueError(f"not a valid release tag: {tag!r}")
    return tag


def index_snapshot_tag(version: int) -> str:
    """The immutable release keeping a copy of index version ``version``."""
    return f"{INDEX_TAG}-v{int(version)}"


def asset_url(tag: str, name: str) -> str:
    """``https://github.com/bradwasf/aeroforge/releases/download/<tag>/<name>``."""
    if not _TAG.match(tag) or ".." in tag:
        raise ValueError(f"not a valid release tag: {tag!r}")
    if not _ASSET.match(name):
        raise ValueError(f"not a valid release asset name: {name!r}")
    return f"{RELEASES_DOWNLOAD}/{tag}/{urllib.parse.quote(name, safe='._-')}"


def parse_asset_url(url: str) -> tuple[str, str] | None:
    """``(tag, asset name)`` of an official release-asset URL, else ``None``."""
    m = _ASSET_URL.match(url)
    if not m:
        return None
    return urllib.parse.unquote(m.group(1)), urllib.parse.unquote(m.group(2))
