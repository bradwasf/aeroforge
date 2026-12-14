"""Engineering report: self-contained HTML, Markdown and a JSON evidence bundle.

Written to ``<project>/reports/<report id>/``::

    evidence.json   machine-readable evidence (schema ``aeroforge.evidence/1``)
    report.md       Markdown (plots referenced as plots/*.svg)
    report.html     single self-contained file (inline CSS, inline SVG plots)
    plots/*.svg     only if matplotlib is installed (extra ``report``); never placeholders

Determinism: everything that varies between two generations from identical inputs
(generation time, actor, analysis start times and wall times) is isolated in the
``volatile`` block of the evidence; ``content_sha256`` hashes the rest, so identical inputs
yield an identical hash. Plots are rendered with a fixed SVG hash salt and no date metadata.
"""

from __future__ import annotations

import decimal
import errno
import hashlib
import html
import importlib.metadata
import io
import json
import math
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aeroforge.model.aircraft import Aircraft
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.derived import (
    aspect_ratio,
    mean_aerodynamic_chord,
    planform_area,
    span,
)
from aeroforge.portable.files import change_time_ns
from aeroforge.project import Actor
from aeroforge.project.fsutil import (
    WRITE_ERRNOS,
    ProjectWriteError,
    as_write_error,
    atomic_write,
    open_regular_under,
    read_regular_under,
)
from aeroforge.service.errors import NotFoundError
from aeroforge.service.paths import repo_root, validate_id
from aeroforge.service.plugins import display_solver_version
from aeroforge.service.runs import JobCancelled

if TYPE_CHECKING:
    from aeroforge.service.service import AeroForgeService

__all__ = ["EVIDENCE_SCHEMA", "generate", "list_reports", "read_file", "strip_volatile"]

EVIDENCE_SCHEMA = "aeroforge.evidence/1"
_FILES = {"report.html": "text/html", "report.md": "text/markdown", "evidence.json": "application/json"}
_PLOT = re.compile(r"^plots/[a-z0-9_\-]{1,80}\.svg$")
_PACKAGES = ("aeroforge", "numpy", "scipy", "pydantic", "matplotlib", "pyarrow", "aerosandbox", "neuralfoil")


# =========================================================================================
# helpers
# =========================================================================================
def strip_volatile(evidence: dict[str, Any]) -> dict[str, Any]:
    """Evidence without the ``volatile`` block and the hash (the hashed content)."""
    return {k: v for k, v in evidence.items() if k not in ("volatile", "content_sha256")}


def _rev(info: dict[str, Any] | None) -> dict[str, Any] | None:
    if info is None:
        return None
    return {k: v for k, v in info.items() if k != "is_head"}


def _git() -> dict[str, Any]:
    root = repo_root()
    if root is None:
        return {"commit": None, "dirty": None, "note": "not running from a git checkout"}
    try:
        commit = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
        return {"commit": commit, "dirty": bool(dirty)}
    except (OSError, subprocess.SubprocessError) as e:
        return {"commit": None, "dirty": None, "note": f"git unavailable: {type(e).__name__}"}


def _versions() -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for pkg in _PACKAGES:
        try:
            out[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            out[pkg] = None
    return out


def _fmt_dir(v: Any, rounding: str) -> str:
    """6 significant digits rounded in a fixed direction (``decimal.ROUND_FLOOR`` for lower
    interval ends, ``ROUND_CEILING`` for upper ends and half-widths), so a printed enclosure or
    error bar is never narrower than the computed one. The float is
    converted exactly (``Decimal(float)``) before rounding."""
    if not isinstance(v, int | float) or isinstance(v, bool) or not math.isfinite(v):
        return _fmt(v)
    d = decimal.Context(prec=6, rounding=rounding).create_decimal(decimal.Decimal(v))
    if d.is_zero():
        return "0"
    exp = d.adjusted()
    if -4 <= exp < 6:  # where "%g" uses fixed notation
        text = format(d, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    mant, _, e = f"{d:e}".partition("e")
    mant = mant.rstrip("0").rstrip(".") if "." in mant else mant
    return f"{mant}e{int(e):+03d}"


def _lo(v: Any) -> str:
    return _fmt_dir(v, decimal.ROUND_FLOOR)


def _up(v: Any) -> str:
    return _fmt_dir(v, decimal.ROUND_CEILING)


def _fmt(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int | float):
        return f"{v:.6g}"
    if isinstance(v, list):
        nums = [x for x in v if isinstance(x, int | float)]
        if nums and len(nums) == len(v):
            return f"array[{len(v)}] {min(nums):.4g} … {max(nums):.4g}"
        return f"list[{len(v)}]"
    return str(v)


def _q(d: dict[str, Any] | None) -> str:
    """``value ± U unit`` for a quantity dict (``uncertainty`` key; absent/None: no ±)."""
    if not d:
        return "—"
    pm = ""
    if "uncertainty" in d:
        pm = " ± unquantified" if d["uncertainty"] is None else f" ± {_up(d['uncertainty'])}"
    return f"{_fmt(d.get('value'))}{pm} {d.get('unit', '')}".strip()


def _cq(c: dict[str, Any], key: str) -> str:
    """Constraint value/margin: nominal, rigorous interval enclosure and centred half-width."""
    d = c.get(key)
    if not d:
        return "—"
    unit = d.get("unit", "")
    iv = d.get("interval")
    if iv is not None:
        return (f"{_fmt(d['value'])} ± {_up(d['uncertainty'])} {unit} "
                f"(enclosure [{_lo(iv[0])}, {_up(iv[1])}])").replace("  ", " ")
    if c.get("basis") == "within_uncertainty":
        return f"{_fmt(d['value'])} ± unbounded {unit}".strip()
    return _q(d)


def _cnote(c: dict[str, Any]) -> str:
    note = c.get("reason", "") or ""
    lin = c.get("linearised_estimate")
    if lin:
        extra = f"linearised estimate ± {_fmt(lin['uncertainty'])} {lin['unit']} (not a bound)"
        note = f"{note}; {extra}" if note else extra
    return note


def _qv(q: dict[str, Any]) -> str:
    """Analysis quantity as ``value ± total`` (or ``± unquantified``)."""
    t = q.get("total_uncertainty")
    pm = f" ± {_up(t)}" if t is not None else " ± unquantified"
    return f"{_fmt(q['value'])}{pm}"


def _errs(q: dict[str, Any]) -> tuple[str, str]:
    ne = q.get("numerical_error")
    mu = q.get("model_uncertainty")
    a = "unquantified" if ne is None else f"{_fmt(ne)} ({q.get('numerical_error_method', '')})"
    b = "unquantified" if mu is None else f"{_fmt(mu)} ({q.get('model_uncertainty_source', '')})"
    return a, b


def _benchmark_root() -> Path | None:
    env = os.environ.get("AEROFORGE_BENCHMARKS")
    if env:
        return Path(env)
    root = repo_root()
    return None if root is None else root / "validation" / "benchmarks" / "results"


_SOLVER_KEYS = ("solver", "solver_id", "adapter", "adapter_id")


def _benchmarks_for(solver_id: str) -> list[dict[str, Any]]:
    """Benchmark result files whose structured metadata names exactly ``solver_id``.

    Only JSON documents count, and only through an exact match of one of the fields
    ``solver`` / ``solver_id`` / ``adapter`` / ``adapter_id`` (a string, or an object with an
    ``id``). File and directory names are never used for attribution: a path such as
    ``not-toy-solver-v2/…`` must not be linked as evidence for ``toy-solver``.
    """
    root = _benchmark_root()
    if root is None or not root.is_dir():
        return []
    out = []
    for f in sorted(root.rglob("*.json")):
        if not f.is_file():
            continue
        data = f.read_bytes()
        try:
            doc = json.loads(data)
        except ValueError:
            continue
        if not isinstance(doc, dict):
            continue
        ids = set()
        for k in _SOLVER_KEYS:
            v = doc.get(k)
            if isinstance(v, dict):
                v = v.get("id")
            if isinstance(v, str):
                ids.add(v)
        if solver_id not in ids:
            continue
        summary = {
            k: v for k, v in sorted(doc.items())
            if isinstance(v, str | int | float | bool) or v is None
        }
        out.append({
            "path": f.relative_to(root).as_posix(),
            "sha256": hashlib.sha256(data).hexdigest(),
            "summary": dict(list(summary.items())[:20]),
        })
        if len(out) >= 50:
            break
    return out


def _validation_evidence(svc: Any, analyses: list[dict[str, Any]]) -> dict[str, Any]:
    catalog = {s["id"]: s for s in svc.list_solvers()}
    root = _benchmark_root()
    solvers = []
    for sid in sorted({a["solver"]["id"] for a in analyses if a.get("solver")}):
        m = (catalog.get(sid) or {}).get("manifest") or {}
        bench = _benchmarks_for(sid)
        solvers.append(
            {
                "solver": sid,
                "versions": sorted({a["solver"]["version"] for a in analyses if (a.get("solver") or {}).get("id") == sid}),
                "nodes": sorted(a["node"] for a in analyses if (a.get("solver") or {}).get("id") == sid),
                "validation_status": m.get("validation_status"),
                "valid_domain": m.get("valid_domain"),
                "known_limitations": m.get("known_limitations"),
                "benchmarks": bench,
                "note": "" if bench else "no benchmark results found for this solver",
            }
        )
    analytical = sorted(
        {a["node_type"] for a in analyses if a["state"] == "fresh" and not a.get("solver")}
    )
    return {
        "benchmarks_root": None if root is None else (
            root.relative_to(repo_root()).as_posix() if repo_root() and root.is_relative_to(repo_root()) else str(root)
        ),
        "benchmarks_present": bool(root is not None and root.is_dir()),
        "solvers": solvers,
        "analytical_node_types": analytical,
        "analytical_note": "In-process analytical methods: methods and sources are in "
        "docs/modules/*.md of the implementing module.",
    }


def _configuration(a: Aircraft) -> dict[str, Any]:
    m = a.meta
    wings = []
    for wid in sorted(a.geometry.wings):
        w = a.geometry.wings[wid]
        wings.append(
            {
                "id": wid,
                "role": w.role,
                "sections": len(w.sections),
                "derived": [
                    {"name": "span", "value": span(w), "unit": "m"},
                    {"name": "planform_area", "value": planform_area(w), "unit": "m^2"},
                    {"name": "aspect_ratio", "value": aspect_ratio(w), "unit": "1"},
                    {"name": "mean_aerodynamic_chord", "value": mean_aerodynamic_chord(w), "unit": "m"},
                ],
            }
        )
    for w in wings:
        for d in w["derived"]:
            d["provenance"] = "analytical"
    return {
        "name": m.name,
        "description": m.description,
        "vehicle_class": m.vehicle_class,
        "data_status": m.data_status,
        "sources": [s.model_dump() for s in m.sources],
        "components": {
            "wings": len(a.geometry.wings),
            "bodies": len(a.geometry.bodies),
            "rotors": len(a.geometry.rotors),
            "engines": len(a.propulsion.engines),
            "mass_items": len(a.mass.items),
            "operating_conditions": len(a.operating_conditions),
            "constraints": len(a.constraints),
            "requirements": len(a.requirements),
        },
        "engines": {k: e.type for k, e in sorted(a.propulsion.engines.items())},
        "wings": wings,
        "derived_note": "Planform quantities computed from the model geometry by "
        "aeroforge.model.derived (provenance: analytical).",
    }


def _analysis_entry(r: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """(deterministic part, volatile timing part)."""
    keep = {
        k: r.get(k)
        for k in (
            "node", "node_type", "node_version", "state", "key", "detail", "error",
            "provenance", "fidelity", "solver", "input_hash", "seed", "warnings",
            "validity", "quantities",
        )
    }
    if keep.get("error"):
        keep["error"] = {k: v for k, v in keep["error"].items() if k != "traceback"}
    keep["reasons"] = r.get("reasons", [])
    timing = None
    if r.get("started_at") is not None:
        timing = {"started_at": r["started_at"], "wall_time_s": r["wall_time_s"]}
    return keep, timing


# =========================================================================================
# plots (optional matplotlib)
# =========================================================================================
def _plots(evidence: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    try:
        import matplotlib
        from matplotlib.backends.backend_svg import FigureCanvasSVG
        from matplotlib.figure import Figure
    except ImportError:
        return [], {}
    files: dict[str, str] = {}
    meta: list[dict[str, Any]] = []

    def save(fig: Any, name: str, title: str, source: str) -> None:
        buf = io.StringIO()
        with matplotlib.rc_context({"svg.hashsalt": "aeroforge", "svg.fonttype": "none"}):
            FigureCanvasSVG(fig)
            fig.savefig(buf, format="svg", metadata={"Date": None})
        svg = buf.getvalue()
        path = f"plots/{name}.svg"
        files[path] = svg
        meta.append({"file": path, "title": title, "source": source, "sha256": sha256_hex(svg)})

    cons = [
        c for c in evidence["compliance"]["constraints"]
        if c["status"] in ("met", "violated", "indeterminate") and c["bound"]["value"] != 0
    ]
    if cons:
        fig = Figure(figsize=(7, 0.6 + 0.45 * len(cons)))
        ax = fig.add_subplot()
        vals = [c["margin"]["value"] / abs(c["bound"]["value"]) for c in cons]
        # asymmetric error bars: the rigorous enclosure (none if unquantified or unbounded)
        lows, highs = [], []
        for c, v in zip(cons, vals, strict=True):
            iv = c["margin"].get("interval")
            scale = abs(c["bound"]["value"])
            lows.append(0.0 if iv is None else max(v - iv[0] / scale, 0.0))
            highs.append(0.0 if iv is None else max(iv[1] / scale - v, 0.0))
        palette = {"met": "#2b8a3e", "violated": "#c92a2a", "indeterminate": "#d9822b"}
        colors = [palette[c["status"]] for c in cons]
        ax.barh([c["id"] for c in cons], vals, xerr=[lows, highs], color=colors, capsize=3)
        ax.axvline(0, color="black", linewidth=0.8)
        ax.set_xlabel("margin / |bound|  [1]  (error bars: rigorous enclosure; none if "
                      "unquantified or unbounded)")
        ax.set_title("Constraint margins (≥ 0 satisfied)")
        fig.tight_layout()
        save(fig, "constraint-margins", "Constraint margins normalised by |bound|", "compliance")

    for a in evidence["analyses"]:
        arrays = [
            q for q in a.get("quantities") or []
            if isinstance(q["value"], list) and len(q["value"]) >= 3 and q["path"].count("/") == 1
        ]
        if len(arrays) < 2:
            continue
        x = arrays[0]
        ys = [q for q in arrays[1:] if len(q["value"]) == len(x["value"])]
        if not ys:
            continue
        fig = Figure(figsize=(7, 4))
        ax = fig.add_subplot()
        for y in ys:
            ax.plot(x["value"], y["value"], marker=".", label=f"{y['path'][1:]} [{y['unit']}]")
        ax.set_xlabel(f"{x['path'][1:]} [{x['unit']}]")
        ax.set_title(f"{a['node']} ({a['node_type']}) — provenance: {a['provenance']}")
        ax.grid(True, linewidth=0.3)
        ax.legend(fontsize=8)
        fig.tight_layout()
        safe = re.sub(r"[^a-z0-9_\-]", "-", a["node"].lower())[:60]
        save(fig, f"analysis-{safe}", f"{a['node']} array outputs", a["node"])
    return meta, files


# =========================================================================================
# rendering
# =========================================================================================
def _markdown(ev: dict[str, Any]) -> str:
    L: list[str] = []
    rev = ev["revision"]
    cfg = ev["configuration"]
    L.append(f"# Engineering report — {ev['project']['name']}")
    L.append("")
    if cfg["data_status"] == "test_fixture":
        L.append("> **TEST FIXTURE** — this model contains made-up numbers for software tests. "
                 "Nothing in this report describes a real aircraft.")
        L.append("")
    L.append(f"- Revision: `{rev['id']}` ({rev['status']}), author {rev['author']} "
             f"({rev['author_kind']}), {rev['timestamp']}")
    L.append(f"- Message: {rev['message']}")
    if ev["compare_to"]:
        c = ev["compare_to"]
        L.append(f"- Compared with: `{c['id']}` ({c['status']}), {c['message']}")
    unrev = ev.get("agent_applied_unreviewed") or []
    if unrev:
        L.append(f"- **Agent-applied, not reviewed by a human:** {len(unrev)} revision(s) in "
                 "this history were applied by an AI agent and are unreviewed: "
                 + ", ".join(f"`{r['id'][:12]}` ({r['message']})" for r in unrev))
    L.append(f"- Evidence content hash: `{ev['content_sha256']}`")
    gb = ev["volatile"]["generated_by"]
    L.append(f"- Generated: {ev['volatile']['generated_at']} by {gb['name']} ({gb['kind']})")
    L.append("")
    L.append("Provenance classes: `analytical`, `solver_output`, `experimental_data`, "
             "`validated`, `human_approved`, `ai_hypothesis`. Values that are not fresh for "
             "this revision are shown as — and are never substituted.")
    L.append("")
    L.append("## Requirements and compliance")
    L.append("")
    L.append("Compliance accounts for numerical and model-form uncertainty. Each margin is enclosed by "
             "outward-rounded interval arithmetic over the input uncertainty box (a rigorous "
             "bound; Moore, Kearfott & Cloud 2009): **met** if the whole enclosure is ≥ 0, "
             "**violated** if it is entirely < 0, else **indeterminate**. The *linearised "
             "estimate* in the notes is first-order, not a bound, and never decides a status. "
             "Basis `nominal_only` means some input uncertainty is unquantified.")
    L.append("")
    L.append("| Requirement | Kind | Target | Status | Basis | Validity | Constraints |")
    L.append("|---|---|---|---|---|---|---|")
    for r in ev["compliance"]["requirements"]:
        tgt = f"{r['comparator'] or ''} {_q(r['target'])}".strip()
        L.append(f"| {r['id']} — {r['title']} | {r['kind']} | {tgt} | **{r['status']}** | "
                 f"{r.get('basis') or '—'} | {r['validity']} | {', '.join(r['constraints']) or '—'} |")
    L.append("")
    L.append("| Constraint | Expression | Bound | Value | Margin | Status | Basis | Validity | Provenance | Note |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for c in ev["compliance"]["constraints"]:
        prov = ", ".join(c["value"]["provenance"]) if c.get("value") else "—"
        L.append(
            f"| {c['id']} | `{c['expression']}` | {c['comparator']} {_q(c['bound'])} | "
            f"{_cq(c, 'value')} | {_cq(c, 'margin')} | **{c['status']}** | "
            f"{c.get('basis') or '—'} | {c.get('validity') or '—'} | {prov} | {_cnote(c)} |"
        )
    L.append("")
    L.append("## Configuration")
    L.append("")
    L.append(f"{cfg['name']} — vehicle class `{cfg['vehicle_class']}`, data status "
             f"`{cfg['data_status']}`.")
    L.append("")
    L.append("| Component | Count |")
    L.append("|---|---|")
    for k, v in cfg["components"].items():
        L.append(f"| {k} | {v} |")
    L.append("")
    for w in cfg["wings"]:
        L.append(f"**{w['id']}** ({w['role']}): " + ", ".join(
            f"{d['name']} = {_fmt(d['value'])} {d['unit']}" for d in w["derived"]
        ) + " — provenance `analytical`.")
        L.append("")
    L.append("## Analyses")
    L.append("")
    for a in ev["analyses"]:
        L.append(f"### {a['node']} — `{a['node_type']}`")
        L.append("")
        solver = a.get("solver")
        L.append(f"- State: **{a['state']}**" + (f" ({a['detail']})" if a.get("detail") else ""))
        if a["state"] == "fresh":
            L.append(f"- Provenance: `{a['provenance']}`, fidelity `{a['fidelity']}`, "
                     f"node version {a['node_version']}")
            L.append("- Solver: " + (solver["id"] + " " + display_solver_version(solver["version"])
                                     if solver else "none (in-process analysis)"))
            L.append(f"- Inputs hash: `{a['input_hash']}`; cache key `{a['key']}`"
                     + (f"; seed {a['seed']}" if a.get("seed") is not None else ""))
            for w in a.get("warnings") or []:
                L.append(f"- Warning: {w}")
            for v in a.get("validity") or []:
                L.append(f"- Validity ({v['severity']}): {v['message']}")
            L.append("")
            L.append("| Output | Value ± U | Unit | Numerical error | Model uncertainty | Validity |")
            L.append("|---|---|---|---|---|---|")
            for q in a["quantities"]:
                ne, mu = _errs(q)
                L.append(f"| `{q['path']}` | {_qv(q)} | {q['unit']} | {ne} | {mu} | "
                         f"{q['validity']} {q['validity_basis']} |")
        else:
            if a.get("error"):
                L.append(f"- Error: {a['error'].get('type')}: {a['error'].get('message')}")
            for r in a.get("reasons") or []:
                L.append(f"- Stale reason: {r['kind']} {r.get('detail', '')} {', '.join(r.get('paths', []))}".rstrip())
        L.append("")
    for p in ev["plots"]:
        L.append(f"![{p['title']}]({p['file']})")
        L.append("")
    if not ev["plots"]:
        L.append("_No plots: matplotlib is not installed (extra `report`) or there was "
                 "nothing to plot._")
        L.append("")
    L.append("## Revision diff")
    L.append("")
    d = ev["diff"]
    if d is None:
        L.append("Initial revision — no parent to compare with.")
    else:
        L.append(f"From `{d['from']}` to `{d['to']}`: {len(d['changes'])} change(s).")
        L.append("")
        if d["changes"]:
            L.append("| Path | Kind | Old | New | Unit |")
            L.append("|---|---|---|---|---|")
            for c in d["changes"]:
                L.append(f"| `{c['path']}` | {c['kind']} | {_fmt(c['old'])} | {_fmt(c['new'])} | {c['unit'] or ''} |")
    L.append("")
    if ev["comparison"] is not None:
        L.append("### Result deltas")
        L.append("")
        L.append("| Node | Output | A | B | Δ | Unit |")
        L.append("|---|---|---|---|---|---|")
        for n in ev["comparison"]["result_deltas"]:
            for o in n["outputs"]:
                L.append(f"| {n['node']} | `{o['path']}` | {_fmt(o['a'])} | {_fmt(o['b'])} | "
                         f"{_fmt(o.get('delta'))} | {o['unit']} |")
        L.append("")
    ve = ev["validation_evidence"]
    L.append("## Validation evidence")
    L.append("")
    L.append(f"Benchmark results directory: `{ve['benchmarks_root']}` "
             f"({'present' if ve['benchmarks_present'] else 'not present'}).")
    L.append("")
    for sv in ve["solvers"]:
        L.append(f"- **{sv['solver']}** {', '.join(sv['versions'])} (nodes: {', '.join(sv['nodes'])}); "
                 f"manifest validation status: `{sv['validation_status']}`")
        for b in sv["benchmarks"]:
            L.append(f"  - `{b['path']}` (sha256 `{b['sha256'][:16]}…`)"
                     + (": " + ", ".join(f"{k}={v}" for k, v in b["summary"].items()) if b["summary"] else ""))
        if sv["note"]:
            L.append(f"  - {sv['note']}")
    if not ve["solvers"]:
        L.append("- No external solver was used by fresh analyses.")
    if ve["analytical_node_types"]:
        L.append(f"- Analytical node types: {', '.join(ve['analytical_node_types'])}. {ve['analytical_note']}")
    L.append("")
    rp = ev["reproducibility"]
    L.append("## Reproducibility")
    L.append("")
    L.append(f"- Git commit: `{rp['git'].get('commit')}`" + (" (working tree has uncommitted changes)" if rp["git"].get("dirty") else ""))
    L.append(f"- Python {rp['python']} on {rp['platform']}")
    L.append("- Packages: " + ", ".join(f"{k} {v}" for k, v in rp["packages"].items() if v))
    L.append(f"- Graph base seed: {rp['base_seed']}; per-node seeds: "
             + (", ".join(f"{k}={v}" for k, v in rp["node_seeds"].items()) or "none"))
    L.append(f"- Model hash: `{ev['model_hash']}`")
    L.append("- Re-run:")
    L.append("")
    L.append("```")
    L.extend(rp["rerun"])
    L.append("```")
    L.append("")
    return "\n".join(L)


_CSS = """
:root{--fg:#1d2125;--bg:#fff;--mut:#5c6670;--line:#d8dde2;--ok:#2b8a3e;--bad:#c92a2a;--warn:#b35c00}
@media (prefers-color-scheme:dark){:root{--fg:#e6e8ea;--bg:#15181b;--mut:#9aa4ad;--line:#2e343a}}
body{font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--fg);background:var(--bg);
max-width:1100px;margin:0 auto;padding:24px 16px}
h1{font-size:24px}h2{font-size:19px;border-bottom:1px solid var(--line);padding-bottom:4px;margin-top:32px}
h3{font-size:15px;margin-top:20px}code{font:12px ui-monospace,Menlo,monospace}
table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px;display:block;overflow-x:auto}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
th{background:rgba(127,127,127,.08)}
.met{color:var(--ok);font-weight:600}.violated,.error{color:var(--bad);font-weight:600}
.indeterminate,.unknown,.unverified,.no_constraint{color:var(--warn);font-weight:600}
.banner{border:2px solid var(--bad);padding:8px 12px;margin:12px 0;font-weight:600}
.mut{color:var(--mut)}figure{margin:12px 0}figure svg{max-width:100%;height:auto;background:#fff}
pre{background:rgba(127,127,127,.08);padding:8px;overflow-x:auto}
"""


#: Policy embedded in ``report.html`` itself, so it also holds when the exported file is
#: opened from disk (no HTTP header there). No script, no network, no forms; inline styles
#: only (the page's own ``<style>`` and matplotlib's SVG attributes); images only as data:.
#: ``sandbox`` and ``frame-ancestors`` cannot be set from a meta tag; the API adds them as a
#: header when it serves the file (``aeroforge.server.app.REPORT_HEADERS``).
REPORT_FILE_CSP = ("default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
                   "base-uri 'none'; form-action 'none'")


def _html(ev: dict[str, Any], svgs: dict[str, str]) -> str:
    e = html.escape
    rev = ev["revision"]
    cfg = ev["configuration"]
    o: list[str] = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f'<meta http-equiv="Content-Security-Policy" content="{REPORT_FILE_CSP}">',
        "<meta name='referrer' content='no-referrer'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>{e(ev['project']['name'])} — engineering report</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>Engineering report — {e(ev['project']['name'])}</h1>",
    ]
    if cfg["data_status"] == "test_fixture":
        o.append("<div class='banner'>TEST FIXTURE — made-up numbers for software tests. "
                 "Nothing here describes a real aircraft.</div>")
    o.append("<p class='mut'>")
    o.append(f"Revision <code>{e(rev['id'])}</code> ({e(rev['status'])}) by {e(rev['author'])} "
             f"({e(rev['author_kind'])}), {e(rev['timestamp'])} — {e(rev['message'])}<br>")
    if ev["compare_to"]:
        c = ev["compare_to"]
        o.append(f"Compared with <code>{e(c['id'])}</code> ({e(c['status'])}) — {e(c['message'])}<br>")
    unrev = ev.get("agent_applied_unreviewed") or []
    if unrev:
        o.append("<strong>Agent-applied, not reviewed by a human:</strong> "
                 f"{len(unrev)} revision(s) in this history were applied by an AI agent and "
                 "are unreviewed: " + ", ".join(
                     f"<code>{e(r['id'][:12])}</code> ({e(r['message'])})" for r in unrev)
                 + "<br>")
    o.append(f"Evidence hash <code>{e(ev['content_sha256'])}</code>; generated "
             f"{e(ev['volatile']['generated_at'])} by {e(ev['volatile']['generated_by']['name'])} "
             f"({e(ev['volatile']['generated_by']['kind'])})</p>")
    o.append("<p class='mut'>Every number carries its unit and provenance class. Values that "
             "are not fresh for this revision are shown as — and never substituted.</p>")

    o.append("<h2>Requirements and compliance</h2><p class='mut'>Uncertainty-aware: "
             "each margin is enclosed by outward-rounded interval arithmetic over the input "
             "uncertainty box (a rigorous bound). <b>met</b> if the whole enclosure is ≥ 0, "
             "<b>violated</b> if it is entirely &lt; 0, else <b>indeterminate</b>. The "
             "linearised estimate in the notes is first-order, not a bound, and never decides a "
             "status. Basis <code>nominal_only</code>: some input uncertainty is "
             "unquantified.</p><table><tr><th>Requirement</th><th>Kind</th>"
             "<th>Target</th><th>Status</th><th>Basis</th><th>Validity</th><th>Constraints</th></tr>")
    for r in ev["compliance"]["requirements"]:
        tgt = f"{r['comparator'] or ''} {_q(r['target'])}"
        o.append(f"<tr><td>{e(r['id'])} — {e(r['title'])}</td><td>{e(r['kind'])}</td>"
                 f"<td>{e(tgt)}</td><td class='{e(r['status'])}'>{e(r['status'])}</td>"
                 f"<td>{e(r.get('basis') or '—')}</td><td>{e(r['validity'])}</td>"
                 f"<td>{e(', '.join(r['constraints']) or '—')}</td></tr>")
    o.append("</table><table><tr><th>Constraint</th><th>Expression</th><th>Bound</th><th>Value</th>"
             "<th>Margin</th><th>Status</th><th>Basis</th><th>Validity</th><th>Provenance</th>"
             "<th>Note</th></tr>")
    for c in ev["compliance"]["constraints"]:
        prov = ", ".join(c["value"]["provenance"]) if c.get("value") else "—"
        o.append(f"<tr><td>{e(c['id'])}</td><td><code>{e(c['expression'])}</code></td>"
                 f"<td>{e(c['comparator'])} {e(_q(c['bound']))}</td><td>{e(_cq(c, 'value'))}</td>"
                 f"<td>{e(_cq(c, 'margin'))}</td><td class='{e(c['status'])}'>{e(c['status'])}</td>"
                 f"<td>{e(c.get('basis') or '—')}</td><td>{e(c.get('validity') or '—')}</td>"
                 f"<td>{e(prov)}</td><td>{e(_cnote(c))}</td></tr>")
    o.append("</table>")

    o.append("<h2>Configuration</h2>")
    o.append(f"<p>{e(cfg['name'])} — vehicle class <code>{e(cfg['vehicle_class'])}</code>, "
             f"data status <code>{e(cfg['data_status'])}</code>.</p><table><tr><th>Component</th>"
             "<th>Count</th></tr>")
    for k, v in cfg["components"].items():
        o.append(f"<tr><td>{e(k)}</td><td>{v}</td></tr>")
    o.append("</table>")
    for w in cfg["wings"]:
        o.append(f"<p><b>{e(w['id'])}</b> ({e(w['role'])}): " + ", ".join(
            f"{e(d['name'])} = {e(_fmt(d['value']))} {e(d['unit'])}" for d in w["derived"]
        ) + " — provenance <code>analytical</code>.</p>")

    o.append("<h2>Analyses</h2>")
    for a in ev["analyses"]:
        o.append(f"<h3>{e(a['node'])} — <code>{e(a['node_type'])}</code></h3><ul>")
        o.append(f"<li>State: <b>{e(a['state'])}</b> {e(a.get('detail') or '')}</li>")
        if a["state"] == "fresh":
            s = a.get("solver")
            o.append(f"<li>Provenance <code>{e(a['provenance'])}</code>, fidelity "
                     f"<code>{e(a['fidelity'])}</code>, node version {e(str(a['node_version']))}</li>")
            o.append(f"<li>Solver: {e(s['id'] + ' ' + s['version']) if s else 'none (in-process analysis)'}</li>")
            o.append(f"<li>Inputs hash <code>{e(a['input_hash'])}</code></li>")
            for w in a.get("warnings") or []:
                o.append(f"<li class='unknown'>Warning: {e(w)}</li>")
            for v in a.get("validity") or []:
                o.append(f"<li class='unknown'>Validity ({e(v['severity'])}): {e(v['message'])}</li>")
            o.append("</ul><table><tr><th>Output</th><th>Value ± U</th><th>Unit</th>"
                     "<th>Numerical error</th><th>Model uncertainty</th><th>Validity</th></tr>")
            for q in a["quantities"]:
                ne, mu = _errs(q)
                o.append(f"<tr><td><code>{e(q['path'])}</code></td><td>{e(_qv(q))}</td>"
                         f"<td>{e(q['unit'])}</td><td>{e(ne)}</td><td>{e(mu)}</td>"
                         f"<td>{e(q['validity'])} {e(q['validity_basis'])}</td></tr>")
            o.append("</table>")
        else:
            if a.get("error"):
                o.append(f"<li class='fail'>Error: {e(str(a['error'].get('type')))}: "
                         f"{e(str(a['error'].get('message')))}</li>")
            for r in a.get("reasons") or []:
                o.append(f"<li>Stale: {e(r['kind'])} {e(r.get('detail', ''))} "
                         f"{e(', '.join(r.get('paths', [])))}</li>")
            o.append("</ul>")
    for p in ev["plots"]:
        svg = svgs[p["file"]]
        svg = svg[svg.find("<svg"):]
        o.append(f"<figure>{svg}<figcaption class='mut'>{e(p['title'])}</figcaption></figure>")
    if not ev["plots"]:
        o.append("<p class='mut'>No plots: matplotlib is not installed (extra <code>report</code>) "
                 "or there was nothing to plot.</p>")

    o.append("<h2>Revision diff</h2>")
    d = ev["diff"]
    if d is None:
        o.append("<p>Initial revision — no parent to compare with.</p>")
    else:
        o.append(f"<p>From <code>{e(d['from'])}</code> to <code>{e(d['to'])}</code>: "
                 f"{len(d['changes'])} change(s).</p>")
        if d["changes"]:
            o.append("<table><tr><th>Path</th><th>Kind</th><th>Old</th><th>New</th><th>Unit</th></tr>")
            for c in d["changes"]:
                o.append(f"<tr><td><code>{e(c['path'])}</code></td><td>{e(c['kind'])}</td>"
                         f"<td>{e(_fmt(c['old']))}</td><td>{e(_fmt(c['new']))}</td>"
                         f"<td>{e(c['unit'] or '')}</td></tr>")
            o.append("</table>")
    if ev["comparison"] is not None:
        o.append("<h3>Result deltas</h3><table><tr><th>Node</th><th>Output</th><th>A</th><th>B</th>"
                 "<th>Δ</th><th>Unit</th></tr>")
        for n in ev["comparison"]["result_deltas"]:
            for x in n["outputs"]:
                o.append(f"<tr><td>{e(n['node'])}</td><td><code>{e(x['path'])}</code></td>"
                         f"<td>{e(_fmt(x['a']))}</td><td>{e(_fmt(x['b']))}</td>"
                         f"<td>{e(_fmt(x.get('delta')))}</td><td>{e(str(x['unit']))}</td></tr>")
        o.append("</table>")

    ve = ev["validation_evidence"]
    o.append("<h2>Validation evidence</h2>")
    o.append(f"<p class='mut'>Benchmark results directory <code>{e(str(ve['benchmarks_root']))}</code> "
             f"({'present' if ve['benchmarks_present'] else 'not present'}).</p><ul>")
    for sv in ve["solvers"]:
        o.append(f"<li><b>{e(sv['solver'])}</b> {e(', '.join(sv['versions']))} (nodes "
                 f"{e(', '.join(sv['nodes']))}); manifest validation status "
                 f"<code>{e(str(sv['validation_status']))}</code><ul>")
        for b in sv["benchmarks"]:
            summ = ", ".join(f"{k}={v}" for k, v in b["summary"].items())
            o.append(f"<li><code>{e(b['path'])}</code> {e(summ)}</li>")
        if sv["note"]:
            o.append(f"<li class='unknown'>{e(sv['note'])}</li>")
        o.append("</ul></li>")
    if not ve["solvers"]:
        o.append("<li>No external solver was used by fresh analyses.</li>")
    if ve["analytical_node_types"]:
        o.append(f"<li>Analytical node types: {e(', '.join(ve['analytical_node_types']))}. "
                 f"{e(ve['analytical_note'])}</li>")
    o.append("</ul>")
    rp = ev["reproducibility"]
    o.append("<h2>Reproducibility</h2><ul>")
    o.append(f"<li>Git commit <code>{e(str(rp['git'].get('commit')))}</code>"
             + (" (uncommitted changes present)" if rp["git"].get("dirty") else "") + "</li>")
    o.append(f"<li>Python {e(rp['python'])} on {e(rp['platform'])}</li>")
    o.append("<li>Packages: " + e(", ".join(f"{k} {v}" for k, v in rp["packages"].items() if v)) + "</li>")
    o.append(f"<li>Graph base seed {rp['base_seed']}; per-node seeds: "
             + e(", ".join(f"{k}={v}" for k, v in rp["node_seeds"].items()) or "none") + "</li>")
    o.append(f"<li>Model hash <code>{e(ev['model_hash'])}</code></li></ul>")
    o.append("<pre>" + e("\n".join(rp["rerun"])) + "</pre>")
    o.append("</body></html>\n")
    return "\n".join(o)


# =========================================================================================
# entry points
# =========================================================================================
def generate(
    svc: AeroForgeService,
    project_id: str,
    revision: str | None,
    compare_to: str | None,
    actor: Actor,
    cancel: threading.Event | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    def stage(name: str) -> None:
        if cancel is not None and cancel.is_set():
            raise JobCancelled(f"report cancelled before {name}")
        if progress is not None:
            progress(name)

    stage("collect")
    p = svc._open(project_id)
    rid = svc._resolve(p, revision)
    cmp_id = None if compare_to is None else svc._resolve(p, compare_to)
    aircraft = p.model(rid)
    model = aircraft.to_canonical_dict()
    built = svc._graph(p)
    recs = svc._node_records(p, built, model)
    rev_info = svc.get_revision(project_id, rid)

    analyses, timings = [], {}
    for name in built.names:
        entry, timing = _analysis_entry(svc._result_entry(recs[name]))
        analyses.append(entry)
        if timing is not None:
            timings[name] = timing
    stage("compliance")
    compliance = svc._constraints_for(aircraft, recs)

    comparison = None
    if cmp_id is not None:
        cmp = svc.compare_revisions(project_id, cmp_id, rid)
        comparison = {k: cmp[k] for k in ("invalidated", "result_deltas", "constraints")}
        diff = {"from": cmp_id, "to": rid, "changes": cmp["changes"]}
    elif rev_info["parent"] is not None:
        diff = {
            "from": rev_info["parent"],
            "to": rid,
            "changes": [c.to_dict() for c in p.diff(rev_info["parent"], rid)],
        }
    else:
        diff = None

    seeds = {a["node"]: a["seed"] for a in analyses if a.get("seed") is not None}
    short = rid[:12]
    rerun = [
        f"aeroforge run {project_id} --revision {rid}",
        f"aeroforge report {project_id} --revision {rid}"
        + (f" --compare-to {cmp_id}" if cmp_id else ""),
        "# results are content-addressed: identical inputs reuse the stored results",
    ]
    evidence: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "project": {"id": project_id, "name": p.name},
        "revision": _rev(rev_info),
        "compare_to": _rev(svc.get_revision(project_id, cmp_id)) if cmp_id else None,
        # Revisions in this revision's history that an AI agent applied and no human
        # has reviewed yet (the report must say so)
        "agent_applied_unreviewed": [
            {"id": r["id"], "author": r["author"], "message": r["message"],
             "session": (r.get("agent_applied") or {}).get("session")}
            for r in svc.history(project_id, rid) if r["status"] == "agent_applied"],
        "model_hash": sha256_hex(model),
        "graph": {
            "definition_sha256": sha256_hex(built.definition.model_dump(mode="json")),
            "template": built.definition.template,
            "order": built.graph.order,
            "unavailable": built.excluded,
        },
        "configuration": _configuration(aircraft),
        "compliance": compliance,
        "analyses": analyses,
        "diff": diff,
        "comparison": comparison,
        "reproducibility": {
            "git": _git(),
            "python": platform.python_version(),
            "platform": f"{sys.platform}-{platform.machine()}",
            "packages": _versions(),
            "solvers": sorted(
                {f"{a['solver']['id']} {a['solver']['version']}" for a in analyses if a.get("solver")}
            ),
            "base_seed": built.definition.base_seed,
            "node_seeds": seeds,
            "rerun": rerun,
        },
        "plots": [],
    }
    stage("validation_evidence")
    evidence["validation_evidence"] = _validation_evidence(svc, analyses)
    stage("plots")
    plot_meta, svgs = _plots(evidence)
    evidence["plots"] = plot_meta
    evidence["content_sha256"] = sha256_hex(json.loads(canonical_json(strip_volatile(evidence))))
    evidence["volatile"] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "generated_by": {"name": actor.name, "kind": actor.kind},
        "timings": timings,
    }

    stage("write")
    report_id = short if cmp_id is None else f"{short}-vs-{cmp_id[:12]}"
    reports = p.root / "reports"
    if reports.is_symlink():  # reports are written (and served) only inside the project
        raise ProjectWriteError(errno.ELOOP, "the project's reports directory is a symlink")
    reports.mkdir(exist_ok=True)
    out = reports / report_id
    # the whole report is built in a hidden directory and swapped in under the project
    # lock, so a reader sees the old complete set or the new one, never a mix, and two
    # regenerations of one report cannot interleave their files. A crash while building leaves
    # only the hidden directory (never listed).
    build = reports / f".build-{report_id}-{secrets.token_hex(8)}"
    try:
        (build / "plots").mkdir(parents=True)
        for f, svg in svgs.items():
            atomic_write(build / f, svg.encode("utf-8"))
        atomic_write(
            build / "evidence.json",
            (json.dumps(evidence, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
            .encode("utf-8"),
        )
        atomic_write(build / "report.md", _markdown(evidence).encode("utf-8"))
        atomic_write(build / "report.html", _html(evidence, svgs).encode("utf-8"))
        with p._lock():
            for stale in reports.glob(f".old-{report_id}-*"):  # left by a crash mid-swap
                shutil.rmtree(stale, ignore_errors=True)

            # write-ahead (the store's protocol): the event is appended first and the swap
            # runs inside its announcement window, so a failed append means no swap.
            # The store's swap intent (#51): a crash mid-swap is completed by recovery; a
            # failed second rename puts the previous report back and is recorded.
            p.swap_logged(build, out, "report_generated", report=report_id, revision=rid,
                          actor=actor.name)
    except BaseException as e:
        shutil.rmtree(build, ignore_errors=True)
        if isinstance(e, OSError) and e.errno in WRITE_ERRNOS:
            # a read-only or full reports/: typed, and the job's error names no path
            raise as_write_error(e) from None
        raise
    svc.bus.publish("report.generated", project=project_id, data={"report": report_id})
    return {
        "id": report_id,
        "revision": rid,
        "compare_to": cmp_id,
        "content_sha256": evidence["content_sha256"],
        "files": sorted(["report.html", "report.md", "evidence.json", *svgs]),
        "path": str(out),
        "compliance_counts": compliance["counts"],
    }


def _read_report_file(root: Path, report_id: str, name: str) -> bytes:
    """``reports/<report_id>/<name>`` of the project at ``root``, read through
    descriptors that never follow a symlink below ``root`` (``read_regular_under``): a
    ``reports/``, report directory, ``plots/`` or file that is a symlink is not served, even
    one swapped in while it is read."""
    return read_regular_under(root, "reports", report_id, *name.split("/"))


def _report_root(svc: AeroForgeService, project_id: str, report_id: str) -> Path:
    """The project root of an existing report (``NotFoundError`` if none)."""
    validate_id(report_id, kind="report id")
    root = svc._open(project_id, need_head=False).root
    try:
        _read_report_file(root, report_id, "evidence.json")
    except OSError:
        raise NotFoundError(f"report {report_id!r} not found") from None
    return root


def list_reports(svc: AeroForgeService, project_id: str) -> list[dict[str, Any]]:
    """One row per report. Runs without the project lock; a report that looks incomplete or
    vanished is checked again under it, because a regeneration's swap (which holds the
    lock) may have moved the directory aside between the reads (event-log reads
    are checked again under the lock the same way). If the directory shows a swap's ``.old-*`` name, the whole listing is taken under
    the lock, because a report whose new version is not yet in place is not listed at all.
    So is a listing during which the directory changed (its mtime or ctime moved):
    in a large directory APFS ``readdir`` can miss an entry renamed while it runs under both
    of its names, so the ``.old-*`` name is no reliable sign of a swap. Without the lock
    (e.g. a read-only project) the lock-free answer stands."""
    p = svc._open(project_id, need_head=False)
    root = p.root / "reports"
    if root.is_symlink():  # nothing is listed through a symlinked reports/ (see read_file)
        return []
    before = _dir_stamp(root)
    entries = sorted(root.iterdir()) if root.is_dir() else []
    if before != _dir_stamp(root) or any(d.name.startswith(".old-") for d in entries):
        try:
            with p._lock():
                return [r for d in sorted(root.iterdir()) if not d.name.startswith(".")
                        and isinstance(r := _report_row(d), dict)]
        except OSError:
            pass
    out = []
    for d in entries:
        if d.name.startswith("."):
            continue  # a report being built or swapped
        row = _report_row(d)
        # gone, incomplete, or no evidence.json seen (a swap and the old copy's rmtree
        # between the two lookups): check again under the lock the swap holds
        if row is None or row is _GONE or (isinstance(row, dict) and row["missing"]):
            try:
                with p._lock():
                    row = _report_row(d)
            except OSError:
                pass
        if isinstance(row, dict):
            out.append(row)
    return out


_GONE = object()  # the directory or its evidence.json disappeared while it was being read


def _dir_stamp(d: Path) -> tuple[int, int, int] | None:
    try:
        st = os.stat(d)
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, change_time_ns(d, st))


def _report_row(d: Path) -> dict[str, Any] | object | None:
    """The listing row of report directory ``d``; None if it holds no ``evidence.json`` or
    one that does not parse into a report's fields (one damaged report is left out of
    the listing instead of failing it; it is checked again under the lock like any other
    row that looks incomplete)."""
    try:
        raw = _read_report_file(d.parent.parent, d.name, "evidence.json")
    except (FileNotFoundError, NotADirectoryError):
        return None if os.path.lexists(d) else _GONE  # moved aside by a swap, or deleted
    except (OSError, ValueError):
        return None  # a symlink or not a regular file: not a report
    try:
        ev = json.loads(raw)
        compare_to = ev.get("compare_to") or {}
        row = {
            "id": d.name,
            "revision": ev["revision"]["id"],
            "compare_to": compare_to.get("id"),
            "content_sha256": ev["content_sha256"],
            "generated_at": ev["volatile"]["generated_at"],
        }
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None
    if not (all(isinstance(row[k], str) for k in ("revision", "content_sha256", "generated_at"))
            and (row["compare_to"] is None or isinstance(row["compare_to"], str))):
        return None
    missing = _missing_files(d, ev)
    return {**row, "complete": not missing, "missing": missing}


def _missing_files(d: Path, evidence: dict[str, Any]) -> list[str]:
    """The files of a report that are not there. Reports are swapped in whole, so
    this flags damage after the fact. Only plot names the read path would serve
    (``plots/<name>.svg``) are probed; anything else in ``evidence.json`` is ignored, so a
    crafted entry can neither probe paths outside the report nor break the listing."""
    plots = evidence.get("plots")
    names = ["report.md", "report.html"]
    for m in plots if isinstance(plots, list) else []:
        f = m.get("file") if isinstance(m, dict) else None
        if isinstance(f, str) and _PLOT.match(f):
            names.append(f)
    missing = []
    for n in names:
        try:
            os.close(open_regular_under(d.parent.parent, "reports", d.name, *n.split("/")))
        except OSError:
            missing.append(n)
    return missing


def read_file(
    svc: AeroForgeService, project_id: str, report_id: str, name: str
) -> tuple[bytes, str]:
    root = _report_root(svc, project_id, report_id)
    if name in _FILES:
        media = _FILES[name]
    elif _PLOT.match(name):
        media = "image/svg+xml"
    else:
        raise NotFoundError(f"no report file {name!r}")
    try:
        return _read_report_file(root, report_id, name), media
    except FileNotFoundError:
        raise NotFoundError(f"report {report_id!r} has no file {name!r}: it is incomplete "
                            "(the job writing it stopped); generate the report again") from None
    except OSError:  # a symlink, a FIFO, a directory: not a report file
        raise NotFoundError(f"no report file {name!r}") from None
