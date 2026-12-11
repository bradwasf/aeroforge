"""Exports: model JSON, results JSON/CSV/Parquet, experiment tables. Each returns
``(bytes, media type, file name)``. Parquet needs the optional ``pyarrow`` (extra ``io``)."""

from __future__ import annotations

import csv
import io
import json
from typing import TYPE_CHECKING, Any

from aeroforge.model.canonical import canonical_json
from aeroforge.service.errors import InvalidRequestError, UnavailableError

if TYPE_CHECKING:
    from aeroforge.service.service import AeroForgeService

__all__ = ["experiment", "model", "results"]

RESULT_COLUMNS = [
    "node",
    "node_type",
    "path",
    "value",
    "unit",
    "provenance",
    "fidelity",
    "solver_id",
    "solver_version",
    "key",
    "input_hash",
]


def model(svc: AeroForgeService, project_id: str, revision: str | None) -> tuple[bytes, str, str]:
    m = svc.get_model(project_id, revision)
    rid = m["revision"]["id"]
    return (
        (canonical_json(m["model"]) + "\n").encode("utf-8"),
        "application/json",
        f"{project_id}-{rid[:12]}-aircraft.json",
    )


def _result_rows(res: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for r in res["results"]:
        for q in r["quantities"]:
            solver = r.get("solver") or {}
            rows.append(
                {
                    "node": r["node"],
                    "node_type": r["node_type"],
                    "path": q["path"],
                    "value": q["value"],
                    "unit": q["unit"],
                    "provenance": q["provenance"],
                    "fidelity": r.get("fidelity"),
                    "solver_id": solver.get("id"),
                    "solver_version": solver.get("version"),
                    "key": r["key"],
                    "input_hash": r.get("input_hash"),
                }
            )
    return rows


def _csv(rows: list[dict[str, Any]], columns: list[str]) -> bytes:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(
            {k: json.dumps(v) if isinstance(v, list | dict) else v for k, v in r.items()}
        )
    return buf.getvalue().encode("utf-8")


def _parquet(rows: list[dict[str, Any]], columns: list[str], meta: dict[str, str]) -> bytes:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise UnavailableError(
            "Parquet export needs pyarrow (install the 'io' extra: uv sync --extra io)"
        ) from None
    data = {
        c: [json.dumps(r.get(c)) if isinstance(r.get(c), list | dict) else r.get(c) for r in rows]
        for c in columns
    }
    # numeric 'value' column only if every value is a scalar number
    table = pa.table(
        {
            c: pa.array(v, type=pa.float64())
            if c == "value" and all(isinstance(x, int | float) for x in v)
            else pa.array([None if x is None else str(x) for x in v], type=pa.string())
            for c, v in data.items()
        }
    )
    table = table.replace_schema_metadata({k.encode(): v.encode() for k, v in meta.items()})
    buf = io.BytesIO()
    pq.write_table(table, buf)
    return buf.getvalue()


def results(
    svc: AeroForgeService, project_id: str, revision: str | None, fmt: str
) -> tuple[bytes, str, str]:
    res = svc.get_results(project_id, revision)
    rid = res["revision"]
    stem = f"{project_id}-{rid[:12]}-results"
    if fmt == "json":
        return (canonical_json(res) + "\n").encode("utf-8"), "application/json", f"{stem}.json"
    rows = _result_rows(res)
    if fmt == "csv":
        return _csv(rows, RESULT_COLUMNS), "text/csv", f"{stem}.csv"
    if fmt == "parquet":
        meta = {"aeroforge.revision": rid, "aeroforge.project": project_id}
        return _parquet(rows, RESULT_COLUMNS, meta), "application/vnd.apache.parquet", f"{stem}.parquet"
    raise InvalidRequestError(f"unknown export format {fmt!r} (json, csv, parquet)")


def experiment(
    svc: AeroForgeService, project_id: str, exp_id: str, fmt: str
) -> tuple[bytes, str, str]:
    exp = svc.get_experiment(project_id, exp_id)
    res = exp["results"]
    if res is None:
        raise InvalidRequestError(f"experiment {exp_id} has no results yet; run it first")
    stem = f"{project_id}-{exp_id}"
    if fmt == "json":
        return (canonical_json(res) + "\n").encode("utf-8"), "application/json", f"{stem}.json"
    columns = ["case", "status"]
    for c in res["columns"]:
        if c["kind"] == "parameter":
            columns.append(f"{c['name']} [{c['unit']}]")
    outs = [c["name"] for c in res["columns"] if c["kind"] == "output"]
    # output units are per row (same analysis -> same unit); take the first defined
    out_units = {
        o: next((r["outputs"][o].get("unit") for r in res["rows"] if r["outputs"].get(o, {}).get("unit")), None)
        for o in outs
    }
    for o in outs:
        columns += [f"{o} [{out_units[o]}]", f"{o} provenance"]
    rows = []
    for r in res["rows"]:
        row: dict[str, Any] = {"case": r["case"], "status": r["status"]}
        for c in res["columns"]:
            if c["kind"] == "parameter":
                row[f"{c['name']} [{c['unit']}]"] = r["parameters"].get(c["name"], {}).get("value")
        for o in outs:
            q = r["outputs"].get(o, {})
            row[f"{o} [{out_units[o]}]"] = q.get("value")
            row[f"{o} provenance"] = q.get("provenance")
        rows.append(row)
    if fmt == "csv":
        return _csv(rows, columns), "text/csv", f"{stem}.csv"
    if fmt == "parquet":
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError:
            raise UnavailableError("Parquet export needs pyarrow (extra 'io')") from None
        table = pa.table({c: [row.get(c) for row in rows] for c in columns})
        table = table.replace_schema_metadata(
            {b"aeroforge.experiment": exp_id.encode(), b"aeroforge.revision": res["revision"].encode()}
        )
        buf = io.BytesIO()
        pq.write_table(table, buf)
        return buf.getvalue(), "application/vnd.apache.parquet", f"{stem}.parquet"
    raise InvalidRequestError(f"unknown export format {fmt!r} (json, csv, parquet)")
