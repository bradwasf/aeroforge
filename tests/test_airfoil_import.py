"""Airfoil import (T22-06): corpus of every format and §2.2 edge case, API, CLI, service and
contract checks. Tolerances are stated next to each check (CONTRIBUTING.md, "Tolerances are
pre-registered")."""

from __future__ import annotations

import base64
import json
import math
from pathlib import Path

import jsonschema
import numpy as np
import pytest
from airfoil_import_corpus import CASES, FIXTURES, n0012, n2412, rows

from aeroforge.airfoil import (
    AirfoilImportError,
    ImportLimits,
    export_text,
    import_airfoil,
    normalise_coordinates,
    parse_text,
    sniff_format,
)
from aeroforge.airfoil.cli import main as cli_main
from aeroforge.airfoil.service import AirfoilServiceError, import_airfoil_use_case
from aeroforge.geometry.airfoil import AirfoilError, naca4, parse_dat, read_dat

REPO = Path(__file__).resolve().parents[1]
SNAPSHOT = REPO / "tests" / "fixtures" / "contracts" / "airfoil_definition-1.snapshot.schema.json"
LIVE_SCHEMA = REPO / "docs" / "contracts" / "schemas" / "airfoil_definition-1.schema.json"


# ======================================================================================
# corpus
# ======================================================================================
# Coordinates the generator computes with libm/NumPy elementary functions (cosine stations,
# sqrt, arctan, sin, cos of the camber slope), each within 4 ulp, through about 20 roundings
# with derivatives of size <= 2: within 52 u of the exact value on any platform, so two
# platforms agree within 2 * 52 u < 128 u (relative, absolute below 1).
_LIBM_TOL = 128 * 2.0**-53


def _assert_close_tree(disk, gen, where: str) -> None:
    assert type(disk) is type(gen), where
    if isinstance(disk, dict):
        assert list(disk) == list(gen), where
        for k in disk:
            _assert_close_tree(disk[k], gen[k], f"{where}.{k}")
    elif isinstance(disk, list):
        assert len(disk) == len(gen), where
        for i, (a, b) in enumerate(zip(disk, gen, strict=True)):
            _assert_close_tree(a, b, f"{where}[{i}]")
    elif isinstance(disk, float):
        assert abs(disk - gen) <= _LIBM_TOL * max(1.0, abs(disk)), (where, disk, gen)
    else:
        assert disk == gen, where


def test_corpus_files_are_reproducible():
    """Committed corpus files equal the generator output byte for byte (no hand edits, no
    third-party data). The two JSON files print coordinates with 17 digits, so their last bits
    follow the platform's libm (Windows CI: 1 ulp, #131); for them the committed file must be
    exactly the generator's serialisation of a document with the same structure, keys,
    strings and integers, and coordinates within ``_LIBM_TOL`` of the regenerated ones. Every
    other file prints at most 9 significant digits and must match byte for byte."""
    on_disk = {p.name for p in FIXTURES.iterdir() if p.is_file()}
    assert on_disk == {c.file for c in CASES}
    for c in CASES:
        disk = (FIXTURES / c.file).read_bytes()
        if c.file.endswith(".json") and disk != c.content:
            doc = json.loads(disk)
            assert (json.dumps(doc) + "\n").encode() == disk, c.file
            _assert_close_tree(doc, json.loads(c.content), c.file)
        else:
            assert disk == c.content, c.file


@pytest.mark.parametrize("case", CASES, ids=[c.file for c in CASES])
def test_corpus_case(case):
    path = FIXTURES / case.file
    if case.error:
        with pytest.raises(AirfoilImportError) as ei:
            import_airfoil(path, **case.kwargs)
        assert ei.value.code == case.error, ei.value
        assert ei.value.diagnostics[-1].severity == "error"
        return
    r = import_airfoil(path, **case.kwargs)
    assert r.ok
    if case.format:
        assert r.format == case.format
    for code in case.codes:
        assert code in r.codes(), (code, r.codes())
    assert r.source == case.file
    assert len(r.sha256) == 64
    # normalisation invariants (round-off of O(1) numbers: 1e-12)
    np.testing.assert_allclose(0.5 * (r.coordinates[0] + r.coordinates[-1]), [1.0, 0.0],
                               atol=1e-12)
    np.testing.assert_allclose(r.normalisation.apply(r.raw_coordinates), r.coordinates,
                               atol=1e-12)
    np.testing.assert_allclose(r.normalisation.invert(r.coordinates), r.raw_coordinates,
                               rtol=1e-12, atol=1e-12 * max(1.0, float(np.abs(r.raw_coordinates).max())))
    if case.reference is not None:
        ref = normalise_coordinates(np.asarray(case.reference(), dtype=float))[0]
        assert r.coordinates.shape == ref.shape
        assert float(np.max(np.abs(r.coordinates - ref))) <= case.tol


def test_raw_file_hash_is_reproducible():
    import hashlib

    p = FIXTURES / "selig_naca2412.dat"
    assert import_airfoil(p).sha256 == hashlib.sha256(p.read_bytes()).hexdigest()
    # text, bytes and path inputs hash the same bytes
    assert import_airfoil(p.read_bytes()).sha256 == import_airfoil(p).sha256
    assert import_airfoil(p.read_text()).sha256 == import_airfoil(p).sha256


def test_mses_reports_all_elements():
    r = import_airfoil(FIXTURES / "mses_two_element.dat")
    assert [(e.index, e.imported) for e in r.elements] == [(1, True), (2, False)]
    assert r.elements[0].n_points == len(n2412()) and r.elements[1].n_points == len(n0012())
    assert r.extras["domain"] == [-2.0, 3.0, -2.5, 3.0]
    with pytest.raises(AirfoilImportError, match="element 3"):
        import_airfoil(FIXTURES / "mses_two_element.dat", element=3)


def test_closed_and_open_te_gap_recorded():
    # NACA 2412 open TE: gap 2·y_t(1)·cos θ… measured on the normalised data; the NACA value
    # 2·y_t(1) = 0.00252 (t = 0.12) to 1e-5 (TE rotation by the derotation is O(1e-3) rad).
    r = import_airfoil(FIXTURES / "selig_naca2412.dat")
    assert not r.properties.te_closed
    assert r.properties.te_gap == pytest.approx(2 * 0.12 / 0.2 * 0.00105 * 2, abs=1e-5)
    c = import_airfoil(FIXTURES / "closed_te.dat")
    assert c.properties.te_closed and c.properties.te_gap == 0.0


def test_formats_sniffed_and_overridden():
    a = n2412()
    sel = export_text(a, "NACA 2412", "selig", 10)
    assert sniff_format(sel) == "selig"
    assert sniff_format(export_text(a, "", "xfoil_plain", 10)) == "xfoil_plain"
    assert sniff_format(export_text(a, "x", "lednicer", 10)) == "lednicer"
    assert sniff_format(export_text(a, "", "table", 10)) == "table"
    assert sniff_format('{"coordinates": []}') == "json"
    # explicit format and aliases
    for f in ("selig", "xfoil", "xfoil_labelled"):
        assert import_airfoil(sel, f).format == "selig"
    assert import_airfoil(sel, "csv").format == "table"
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(sel, "lednicer")
    assert ei.value.code == "lednicer_counts"
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(sel, "nonsense")
    assert ei.value.code == "unknown_format"
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(export_text(a, "x", "lednicer"), "xfoil")
    assert ei.value.code == "format_mismatch"


def test_surface_order_override():
    a = n2412()
    up, lo = a[: len(a) // 2 + 1][::-1], a[len(a) // 2:]
    split = rows(np.vstack([up, lo])) + "\n"
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(split, surface_order="loop")
    assert ei.value.code == "surface_order_conflict"
    r = import_airfoil(split, surface_order="split")
    assert "order_split_surfaces" in r.codes()
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(rows(a) + "\n", surface_order="split")
    assert ei.value.code == "ambiguous_order"


def test_limits_refuse_oversized_input(tmp_path):
    lim = ImportLimits(max_bytes=1000, max_lines=50, max_points=30, max_line_length=80)
    sel = export_text(n2412(), "x", "selig", 8)
    for kw in ({"max_bytes": 1000}, {"max_lines": 50}, {"max_points": 30},
               {"max_line_length": 10}):
        with pytest.raises(AirfoilImportError) as ei:
            import_airfoil(sel.encode(), limits=ImportLimits(**kw))
        assert ei.value.code == "limit_exceeded", kw
    big = tmp_path / "big.dat"
    big.write_bytes(b"x\n" + b"0 0\n" * 2000)
    with pytest.raises(AirfoilImportError, match="limit"):
        import_airfoil(big, limits=lim)


def test_refuses_non_regular_files(tmp_path):
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(tmp_path)
    assert ei.value.code == "not_a_file"
    with pytest.raises(AirfoilImportError) as ei:
        import_airfoil(str(tmp_path / "missing.dat"))
    assert ei.value.code == "file_not_found"
    import os

    fifo = tmp_path / "pipe"
    if hasattr(os, "mkfifo"):
        os.mkfifo(fifo)  # reading a FIFO would block: it must be refused before opening
        with pytest.raises(AirfoilImportError) as ei:
            import_airfoil(fifo)
        assert ei.value.code == "not_a_file"


def test_raise_on_error_false_reports_errors():
    r = import_airfoil(FIXTURES / "self_intersection.dat", raise_on_error=False)
    assert not r.ok and r.errors[0].code == "self_intersection"


def test_xfoil_norm_mode_keeps_rotation():
    """``xfoil_norm`` (XFOIL NORM behaviour): shift and scale by the x-chord, no rotation."""
    a = n2412()
    moved = np.column_stack([a[:, 0], a[:, 1] + 0.05 * a[:, 0]])  # sheared: chord tilted
    r = import_airfoil(export_text(moved, "tilted"), normalise_mode="xfoil_norm")
    assert r.normalisation.rotation == 0.0
    te = 0.5 * (r.coordinates[0] + r.coordinates[-1])
    assert te[0] == pytest.approx(1.0, abs=1e-12) and te[1] > 0.04


def test_export_round_trip_exact_with_17_digits():
    a = n2412()
    for f in ("selig", "xfoil_plain", "lednicer", "table"):
        r = import_airfoil(export_text(a, "NACA 2412", f), normalise=False)
        # 17 significant digits round-trip doubles exactly
        np.testing.assert_array_equal(r.raw_coordinates, a)


def test_definition_matches_contract_schema():
    """The import output is a valid AirfoilDefinition (family "coordinates", provenance
    "imported"); schema snapshot from origin/feat/airfoil-families 86dd43b (see README)."""
    schema = json.loads(SNAPSHOT.read_text())
    schemas = [schema] + ([json.loads(LIVE_SCHEMA.read_text())] if LIVE_SCHEMA.exists() else [])
    r = import_airfoil(FIXTURES / "mm_rotated_offset.dat", repanel_points=121)
    defs = [r.to_definition(), import_airfoil(FIXTURES / "lednicer_naca2412.dat").to_definition(),
            r.to_definition(provenance_kind="database", dataset={
                "id": "uiuc-coord", "url": "https://example.invalid/x.dat",
                "retrieved": "2026-12-10T00:00:00Z", "sha256": r.sha256,
                "licence_record": "licenses/data-and-models.md#uiuc"})]
    for s in schemas:
        for d in defs:
            jsonschema.validate(d, s, format_checker=jsonschema.FormatChecker())
            json.dumps(d, allow_nan=False)
    d = defs[0]
    assert d["generator"]["params"]["normalisation"]["source_sha256"] == r.sha256
    assert len(d["generator"]["params"]["data"]) == 121
    with pytest.raises(ValueError, match="dataset"):
        r.to_definition(provenance_kind="database")
    # importing the definition back gives the same coordinates (JSON floats are exact)
    back = import_airfoil(json.dumps(defs[1]))
    np.testing.assert_allclose(back.coordinates, defs[1]["generator"]["params"]["data"],
                               atol=1e-12)


def test_edit_ops_validate_against_contract_edit_schema():
    from aeroforge.airfoil.edits import EDIT_OPS

    schema = json.loads(SNAPSHOT.read_text())
    edit_schema = {"$defs": schema["$defs"], **schema["$defs"]["edit"]}
    assert set(EDIT_OPS) == set(schema["$defs"]["edit"]["properties"]["op"]["enum"])
    samples = [{"op": "scale_thickness", "factor": 1.1}, {"op": "set_te_gap", "gap": 0.002,
               "blend": 0.8}, {"op": "rotate", "angle": 0.1}, {"op": "translate", "dx": 1,
               "dy": 0}, {"op": "derotate"}, {"op": "set_le_radius", "factor": 2, "blend": 0.5}]
    for e in samples:
        jsonschema.validate(e, edit_schema)


# ======================================================================================
# legacy wrappers (feat/geometry API)
# ======================================================================================
def test_parse_dat_and_read_dat_still_work(tmp_path):
    p = FIXTURES / "lednicer_naca2412.dat"
    n, c, f = read_dat(p)
    assert (n, f) == ("NACA 2412", "lednicer")
    _, c2, f2 = parse_dat((FIXTURES / "selig_naca2412.dat").read_text())
    assert f2 == "selig" and np.array_equal(c, c2)
    # strict: extra columns and trailing text stay errors in the legacy API
    with pytest.raises(AirfoilError):
        parse_dat((FIXTURES / "trailing_junk.dat").read_text())


# ======================================================================================
# CLI and service
# ======================================================================================
def test_cli_import_human_and_json(tmp_path, capsys):
    p = FIXTURES / "lednicer_naca2412.dat"
    assert cli_main(["airfoil", "import", str(p)]) == 0
    out = capsys.readouterr().out
    assert "NACA 2412" in out and "lednicer" in out and "doubled_le_merged" in out
    assert cli_main(["airfoil", "import", str(p), "--json"]) == 0
    resp = json.loads(capsys.readouterr().out)
    assert resp["schema"] == "aeroforge.airfoil_import/1"
    assert resp["definition"]["generator"]["family"] == "coordinates"
    dfn, dat = tmp_path / "def.json", tmp_path / "out.dat"
    assert cli_main(["airfoil", "import", str(p), "--repanel", "121", "--definition-out",
                     str(dfn), "--export", str(dat)]) == 0
    capsys.readouterr()
    assert len(json.loads(dfn.read_text())["generator"]["params"]["data"]) == 121
    assert import_airfoil(dat).format == "selig"
    # refuses to overwrite without --force
    assert cli_main(["airfoil", "import", str(p), "--export", str(dat)]) == 2
    assert cli_main(["airfoil", "import", str(p), "--export", str(dat), "--force"]) == 0


def test_cli_refusal_exit_code(capsys):
    assert cli_main(["airfoil", "import", str(FIXTURES / "ambiguous_order.txt")]) == 1
    err = capsys.readouterr().err
    assert "ambiguous_order" in err
    assert cli_main(["airfoil", "formats"]) == 0
    assert "lednicer" in capsys.readouterr().out
    with pytest.raises(SystemExit) as ei:
        cli_main(["airfoil", "import"])
    assert ei.value.code == 2


def test_cli_stdin(monkeypatch, capsys):
    import io
    import sys

    data = (FIXTURES / "selig_naca2412.dat").read_bytes()
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert cli_main(["airfoil", "import", "-", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["result"]["source"] == "<stdin>"


def test_service_use_case():
    text = (FIXTURES / "selig_naca2412.dat").read_text()
    resp = import_airfoil_use_case({"text": text, "repanel_points": 101,
                                    "include_coordinates": False})
    assert resp["result"]["format"] == "selig" and "coordinates" not in resp["result"]
    b64 = base64.b64encode((FIXTURES / "utf16le_bom.dat").read_bytes()).decode()
    assert import_airfoil_use_case({"content_base64": b64})["result"]["name"] == "NACA 2412"
    # paths only when the caller allows them (CLI), never from HTTP/MCP
    with pytest.raises(AirfoilServiceError, match="path"):
        import_airfoil_use_case({"path": str(FIXTURES / "selig_naca2412.dat")})
    assert import_airfoil_use_case({"path": str(FIXTURES / "selig_naca2412.dat")},
                                   allow_paths=True)["result"]["ok"]
    for bad in ({}, {"text": "a", "path": "b"}, {"text": text, "unknown": 1},
                {"content_base64": "%%%"}, {"text": text, "element": 0}):
        with pytest.raises(AirfoilServiceError) as ei:
            import_airfoil_use_case(bad)
        assert ei.value.code == "invalid_request" and ei.value.status == 422
    with pytest.raises(AirfoilServiceError) as ei:
        import_airfoil_use_case({"text": (FIXTURES / "nan.dat").read_text()})
    assert ei.value.details["import_code"] == "non_finite"
    json.dumps(ei.value.to_dict(), allow_nan=False)


def test_parse_text_strict_and_lenient():
    t = (FIXTURES / "trailing_junk.dat").read_text()
    with pytest.raises(AirfoilImportError):
        parse_text(t, "selig", strict=True)
    pf = parse_text(t, "selig")
    assert pf.name == "NACA 2412" and len(pf.blocks[0]) == len(n2412())


def test_name_is_sanitised():
    r = import_airfoil(b"bad\x07name" + b"x" * 500 + b"\n" + rows(n0012()).encode() + b"\n")
    assert "\x07" not in r.name and len(r.name) <= ImportLimits().max_name_length


def test_rotated_45_degrees_is_refused_or_correct():
    """Stated rule: the chord must lie roughly along +x. A 30° rotation still imports
    correctly (to the 17-digit round trip, 1e-9); a 90° rotation is refused, not misread."""
    a = naca4("2412", 60).selig()
    for deg, ok in ((30.0, True), (90.0, False)):
        t = math.radians(deg)
        rr = a @ np.array([[math.cos(t), -math.sin(t)], [math.sin(t), math.cos(t)]]).T
        if ok:
            r = import_airfoil(export_text(rr, "rot"))
            ref = normalise_coordinates(a)[0]
            assert float(np.max(np.abs(r.coordinates - ref))) <= 1e-9
        else:
            with pytest.raises(AirfoilImportError):
                import_airfoil(export_text(rr, "rot"))
