"""Shared code for the experimental benchmark database (validation/benchmarks/).

Loading, schema validation, internal consistency checks, enumeration of individually
transcribed *entries* (the unit of the second-transcription sample), and parsing of the
first-read transcription files.

Values in case files are stored exactly as printed in the source (``as_printed``) and as numbers
(``value`` / ``rows``); the checks here guarantee the two agree, that printed derived columns
(e.g. l/d) are consistent with the transcribed columns, and that the case equals the
transcriber's first-read record. See docs/modules/benchmarks.md.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
BENCH_DIR = ROOT / "validation" / "benchmarks"
CASES_DIR = BENCH_DIR / "cases"
SCHEMA_PATH = BENCH_DIR / "schema" / "benchmark-case.schema.json"
SCHEMA_TAG = "aeroforge.benchmark-case/1"

#: Units accepted in case files (as printed in sources; conversion happens in the scorer).
KNOWN_UNITS = frozenset({"1", "deg", "rad", "1/deg", "1/rad", "%c", "m", "m^2", "ft", "ft^2", "in"})

_ANNOT = re.compile(r"^\[([^\]]+)\](.*)$")
_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)$")


class CaseError(ValueError):
    """A benchmark case failed validation (message lists every problem)."""


# ---- printed-number helpers -------------------------------------------------------------------


def split_annotation(text: str) -> tuple[str | None, str]:
    """Split ``"[A]1.66"`` into ``("A", "1.66")``; plain numbers give ``(None, text)``."""
    m = _ANNOT.match(text.strip())
    return (m.group(1), m.group(2)) if m else (None, text.strip())


def parse_printed(text: str) -> float:
    """Parse a number exactly as printed (``".0069"``, ``"-.4300"``, ``"1.0"``).

    Raises ``ValueError`` for anything that is not a plain decimal number, so OCR artefacts and
    typos cannot slip through as values.
    """
    t = text.strip()
    if not _NUM.match(t):
        raise ValueError(f"not a printed decimal number: {text!r}")
    return float(t)


def decimals(text: str) -> int:
    """Number of printed digits after the decimal point (0 if none)."""
    t = split_annotation(text)[1]
    return len(t.split(".", 1)[1]) if "." in t else 0


def half_unit(text: str) -> float:
    """Half a unit in the last printed digit: the rounding bound of a printed number."""
    return 0.5 * 10.0 ** (-decimals(text))


# ---- loading ----------------------------------------------------------------------------------


def load_case(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def case_paths(cases_dir: Path = CASES_DIR) -> list[Path]:
    return sorted(cases_dir.glob("*.json"))


def load_cases(cases_dir: Path = CASES_DIR) -> list[dict[str, Any]]:
    return [load_case(p) for p in case_paths(cases_dir)]


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open(encoding="utf-8") as f:
        return json.load(f)


# ---- entries ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One transcribed number (the unit sampled for the independent second read).

    ``locator`` tells a reader where to find the number in the source *without revealing it*.
    """

    case_id: str
    entry_id: str  # "<dataset id>/r<row>/<column quantity>" or "<dataset id>/<scalar name>"
    source_key: str
    as_printed: str
    locator: str

    @property
    def key(self) -> str:
        return f"{self.case_id}:{self.entry_id}"


def _loc_text(loc: dict[str, Any]) -> str:
    parts = []
    if "table" in loc:
        parts.append(f"Table {loc['table']}")
    if "figure" in loc:
        parts.append(f"Figure {loc['figure']}")
    parts.append(f"PDF page {loc['pdf_page']}")
    if "printed_page" in loc:
        parts.append(f"printed page {loc['printed_page']}")
    return ", ".join(parts)


def iter_entries(case: dict[str, Any]) -> Iterator[Entry]:
    """Yield every transcribed number of a case (polar cells and scalars; not references).

    Blank cells (``null``) are not entries. Locators identify a polar cell by the dataset's
    block heading, the 1-based data-row index within the block and the printed column label;
    a scalar by its dataset (row) heading and column label.
    """
    cid = case["id"]
    skey = case["source"]["key"]
    for ds in case["measurements"]:
        where = _loc_text(ds["location"])
        block = ds.get("block_label") or ds["location"].get("note") or ds["id"]
        if ds["kind"] == "polar":
            cols = ds["columns"]
            for i, row in enumerate(ds["as_printed_rows"]):
                for col, txt in zip(cols, row, strict=True):
                    if txt is None:
                        continue
                    yield Entry(cid, f"{ds['id']}/r{i + 1}/{col['quantity']}", skey, txt,
                                f"{where}; block '{block}'; data row {i + 1} of the block "
                                f"(1-based, header rows excluded); column '{col['name']}'")
        elif ds["kind"] == "scalars":
            for v in ds["values"]:
                yield Entry(cid, f"{ds['id']}/{v['name']}", skey, v["as_printed"],
                            f"{where}; row '{block}'; column '{v.get('label', v['name'])}' "
                            "(include any printed superscript/annotation)")


def all_entries(cases: list[dict[str, Any]]) -> list[Entry]:
    return [e for c in cases for e in iter_entries(c)]


# ---- first-read transcription files ----------------------------------------------------------


def parse_first_read(path: Path) -> dict[str, list[list[str]]]:
    """Parse a first-read file into ``{dataset id: [token rows]}``.

    Format: ``#`` comments, ``@table ...`` context lines, ``@dataset <id>`` starts a block, then
    one whitespace-separated row per printed row. ``-`` marks a blank cell.
    """
    out: dict[str, list[list[str]]] = {}
    cur: list[list[str]] | None = None
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("@table"):
            continue
        if line.startswith("@dataset"):
            did = line.split(maxsplit=1)[1].strip()
            if did in out:
                raise CaseError(f"{path.name}: dataset {did!r} appears twice")
            cur = out[did] = []
            continue
        if cur is None:
            raise CaseError(f"{path.name}: data line before any @dataset: {line!r}")
        cur.append(line.split())
    return out


# ---- validation -------------------------------------------------------------------------------


def _schema_errors(case: dict[str, Any]) -> list[str]:
    import jsonschema

    validator = jsonschema.Draft202012Validator(
        load_schema(), format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER
    )
    return [
        f"schema: {'/'.join(str(p) for p in e.absolute_path) or '<root>'}: {e.message}"
        for e in sorted(validator.iter_errors(case), key=lambda e: list(e.absolute_path))
    ]


def _derived_errors(ds: dict[str, Any]) -> list[str]:
    """Check printed derived columns (``derived: "a/b"``) against the transcribed operands.

    Tolerance = propagated rounding bound of the operands (half a unit in each operand's last
    printed digit, first-order) + half a unit in the derived value's last printed digit. A
    printed l/d that disagrees beyond that bound means a misread digit in l, d or l/d.
    """
    errs: list[str] = []
    q = {c["quantity"]: i for i, c in enumerate(ds["columns"])}
    for j, col in enumerate(ds["columns"]):
        expr = col.get("derived")
        if not expr:
            continue
        m = re.fullmatch(r"\s*(\w+)\s*/\s*(\w+)\s*", expr)
        if not m or m.group(1) not in q or m.group(2) not in q:
            errs.append(f"{ds['id']}: unsupported derived expression {expr!r}")
            continue
        a, b = q[m.group(1)], q[m.group(2)]
        for i, row in enumerate(ds["as_printed_rows"]):
            ta, tb, tr = row[a], row[b], row[j]
            if ta is None or tb is None or tr is None:
                continue
            va, vb, vr = parse_printed(ta), parse_printed(tb), parse_printed(tr)
            if vb == 0:
                continue
            ratio = va / vb
            tol = abs(ratio) * (half_unit(ta) / max(abs(va), 1e-300) + half_unit(tb) / abs(vb))
            tol += half_unit(tr)
            if not abs(ratio - vr) <= tol * (1 + 1e-9):
                errs.append(f"{ds['id']} row {i + 1}: printed {col['name']}={tr} but "
                            f"{ta}/{tb}={ratio:.4f} (tolerance {tol:.4f})")
    return errs


def _resolve_ref(ref: str, root: Path) -> tuple[bool, str]:
    path, _, entry = ref.partition("#")
    p = root / path
    if not p.is_file():
        return False, f"reference file {path} not found"
    data = json.loads(p.read_text(encoding="utf-8"))
    for v in data.get("values", []):
        if v.get("id") == entry:
            if not isinstance(v.get("value"), (int, float)):
                return False, f"{ref}: value is not numeric"
            return True, ""
    return False, f"{ref}: entry id not found"


def validate_case(case: dict[str, Any], path: Path | None = None, *, root: Path = ROOT,
                  sources_text: str | None = None) -> list[str]:
    """Return a list of problems (empty = valid). See module docstring for the checks."""
    errs = _schema_errors(case)
    if errs:
        return errs  # structural problems make the semantic checks meaningless
    cid = case["id"]
    if path is not None and path.stem != cid:
        errs.append(f"file name {path.name} must be {cid}.json")
    if sources_text is None:
        sp = root / "SOURCES.md"
        sources_text = sp.read_text(encoding="utf-8") if sp.is_file() else ""
    for src in [case["source"], *case.get("related_sources", [])]:
        if f"[{src['key']}]" not in sources_text:
            errs.append(f"source key [{src['key']}] is not registered in SOURCES.md")
    ids = [ds["id"] for ds in case["measurements"]]
    if len(ids) != len(set(ids)):
        errs.append("duplicate dataset ids")
    for ds in case["measurements"]:
        if ds["kind"] == "polar":
            ncol = len(ds["columns"])
            for c in ds["columns"]:
                if c["unit"] not in KNOWN_UNITS:
                    errs.append(f"{ds['id']}: unknown unit {c['unit']!r}")
            if len(ds["rows"]) != len(ds["as_printed_rows"]):
                errs.append(f"{ds['id']}: rows and as_printed_rows differ in length")
            for i, (row, txt) in enumerate(zip(ds["rows"], ds["as_printed_rows"], strict=False)):
                if len(row) != ncol or len(txt) != ncol:
                    errs.append(f"{ds['id']} row {i + 1}: expected {ncol} cells")
                    continue
                for v, t in zip(row, txt, strict=True):
                    if (v is None) != (t is None):
                        errs.append(f"{ds['id']} row {i + 1}: blank mismatch {v!r} vs {t!r}")
                    elif t is not None:
                        try:
                            if parse_printed(t) != v:
                                errs.append(f"{ds['id']} row {i + 1}: value {v!r} != printed {t!r}")
                        except ValueError as e:
                            errs.append(f"{ds['id']} row {i + 1}: {e}")
            if not errs:
                errs += _derived_errors(ds)
        elif ds["kind"] == "scalars":
            names = [v["name"] for v in ds["values"]]
            if len(names) != len(set(names)):
                errs.append(f"{ds['id']}: duplicate scalar names")
            for v in ds["values"]:
                if v["unit"] not in KNOWN_UNITS:
                    errs.append(f"{ds['id']}/{v['name']}: unknown unit {v['unit']!r}")
                ann, num = split_annotation(v["as_printed"])
                try:
                    if parse_printed(num) != v["value"]:
                        errs.append(f"{ds['id']}/{v['name']}: value {v['value']!r} != printed "
                                    f"{v['as_printed']!r}")
                except ValueError as e:
                    errs.append(f"{ds['id']}/{v['name']}: {e}")
                if ann != v.get("annotation"):
                    errs.append(f"{ds['id']}/{v['name']}: annotation field {v.get('annotation')!r} "
                                f"!= printed annotation {ann!r}")
        elif ds["kind"] == "references":
            for r in ds["refs"]:
                ok, msg = _resolve_ref(r["ref"], root)
                if not ok:
                    errs.append(f"{ds['id']}/{r['name']}: {msg}")
    tr = case["transcription"]
    if tr.get("first_read_file"):
        errs += _first_read_errors(case, root / tr["first_read_file"])
    if tr.get("second_read_file"):
        sp2 = root / tr["second_read_file"]
        if not sp2.is_file():
            errs.append(f"second_read_file {tr['second_read_file']} not found")
        else:
            known = {e.key for e in iter_entries(case)}
            data = json.loads(sp2.read_text(encoding="utf-8"))
            for item in data.get("entries", []):
                if item["entry"].startswith(cid + ":") and item["entry"] not in known:
                    errs.append(f"second read refers to unknown entry {item['entry']}")
    return errs


def _first_read_errors(case: dict[str, Any], path: Path) -> list[str]:
    """The case must equal the transcriber's first-read record, token for token."""
    if not path.is_file():
        return [f"first_read_file {path} not found"]
    fr = parse_first_read(path)
    errs: list[str] = []
    for ds in case["measurements"]:
        if ds["kind"] == "references":
            continue
        if ds["id"] not in fr:
            errs.append(f"{ds['id']}: not in first-read file {path.name}")
            continue
        rows = fr[ds["id"]]
        if ds["kind"] == "polar":
            want = [[t if t is not None else "-" for t in r] for r in ds["as_printed_rows"]]
            if rows != want:
                errs.append(f"{ds['id']}: differs from first-read file {path.name}")
        else:
            got = {r[0]: " ".join(r[1:]) for r in rows}
            want_s = {v["name"]: v["as_printed"] for v in ds["values"]}
            if got != want_s:
                errs.append(f"{ds['id']}: differs from first-read file {path.name}")
    return errs


def validate_all(cases_dir: Path = CASES_DIR, *, root: Path = ROOT) -> dict[str, list[str]]:
    """Validate every case file; also enforce globally unique case ids."""
    sp = root / "SOURCES.md"
    sources_text = sp.read_text(encoding="utf-8") if sp.is_file() else ""
    out: dict[str, list[str]] = {}
    seen: dict[str, str] = {}
    for p in case_paths(cases_dir):
        try:
            case = load_case(p)
        except json.JSONDecodeError as e:
            out[p.name] = [f"invalid JSON: {e}"]
            continue
        errs = validate_case(case, p, root=root, sources_text=sources_text)
        cid = case.get("id")
        if isinstance(cid, str):
            if cid in seen:
                errs.append(f"duplicate case id (also in {seen[cid]})")
            seen[cid] = p.name
        out[p.name] = errs
    return out


def finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
