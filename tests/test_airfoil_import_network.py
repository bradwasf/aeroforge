"""Opt-in network test (T22-06): import a few files from the UIUC Airfoil Coordinates Database.

Skipped unless ``AEROFORGE_NETWORK_TESTS=1``. No UIUC file is committed (design §3: no bundled third-party coordinates);
the files are fetched at test time into a pytest temp dir and treated as **untrusted**: the
download is size-capped, the bytes are only ever passed to ``import_airfoil`` with its default
``ImportLimits``, and nothing in the download directory is executed or imported.

Expectations (fixed before running):

* ``coord_seligFmt/naca2412.dat`` (Selig) and ``coord/n0012.dat`` (Lednicer, doubled LE point)
  import cleanly; their maximum thickness and camber match AeroForge's own NACA generator within
  2e-3 c. Budget: the files list ordinates to 4–7 decimals (≤ 5e-5) at 17–66 stations per
  surface, and the thickness/camber maxima are found on a spline through those stations; the
  generator reference uses 200 stations. 2e-3 is ≈ 40× the rounding and covers spline
  interpolation between coarse stations.
* ``coord/clarky.dat`` (Lednicer) and ``coord_seligFmt/clarky.dat`` (Selig) hold the same
  ordinates in two formats, so both imports must give the same normalised coordinates to 1e-12.
* ``coord_seligFmt/e387.dat`` imports with a closed trailing edge.
"""

from __future__ import annotations

import os
import urllib.request

import numpy as np
import pytest

from aeroforge.airfoil import import_airfoil, normalise_coordinates
from aeroforge.airfoil.checks import geometry_properties
from aeroforge.geometry.airfoil import naca

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("AEROFORGE_NETWORK_TESTS") != "1",
        reason="network test: set AEROFORGE_NETWORK_TESTS=1 to fetch UIUC coordinate files",
    ),
]

BASE = "https://m-selig.ae.illinois.edu/ads/"
MAX_DOWNLOAD = 512 * 1024


def _fetch(rel: str, tmp_path) -> bytes:
    """Download ``BASE + rel`` (size-capped) into ``tmp_path`` and return the bytes."""
    with urllib.request.urlopen(BASE + rel, timeout=30) as resp:
        data = resp.read(MAX_DOWNLOAD + 1)
    assert len(data) <= MAX_DOWNLOAD, f"{rel}: larger than {MAX_DOWNLOAD} bytes"
    out = tmp_path / rel.replace("/", "_")
    out.write_bytes(data)
    return out.read_bytes()


def _naca_ref(code: str):
    c = normalise_coordinates(naca(code, 200).selig())[0]
    return geometry_properties(c)


@pytest.mark.parametrize(
    ("rel", "fmt", "code", "info"),
    [
        ("coord_seligFmt/naca2412.dat", "selig", "2412", set()),
        ("coord/n0012.dat", "lednicer", "0012", {"doubled_le_merged"}),
    ],
)
def test_uiuc_naca_files(rel, fmt, code, info, tmp_path):
    r = import_airfoil(_fetch(rel, tmp_path), name=rel)
    assert r.ok and r.format == fmt
    assert info <= set(r.codes())
    ref = _naca_ref(code)
    assert abs(r.properties.max_thickness - ref.max_thickness) <= 2e-3
    assert abs(r.properties.max_camber - ref.max_camber) <= 2e-3
    assert len(r.sha256) == 64


def test_uiuc_clarky_same_in_both_formats(tmp_path):
    led = import_airfoil(_fetch("coord/clarky.dat", tmp_path))
    sel = import_airfoil(_fetch("coord_seligFmt/clarky.dat", tmp_path))
    assert (led.format, sel.format) == ("lednicer", "selig")
    assert led.ok and sel.ok
    assert np.max(np.abs(np.asarray(led.coordinates) - np.asarray(sel.coordinates))) <= 1e-12


def test_uiuc_e387_closed_te(tmp_path):
    r = import_airfoil(_fetch("coord_seligFmt/e387.dat", tmp_path))
    assert r.ok and r.properties.te_closed
    assert "trailing_edge_closed" in r.codes()
