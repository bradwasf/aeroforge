"""Graph node: mass, CG and inertia buildup per loading case (with Monte Carlo spread)."""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import Field

from aeroforge.analyses.accuracy import Validity, estimate, estimate_type, sample_uncertain
from aeroforge.analyses.mass_properties import RADII_OF_GYRATION_EVIDENCE, MassItemData, combine
from aeroforge.analyses.nodes._common import KG, Frozen, flag_range
from aeroforge.graph import AnalysisNode, NodeContext

EstKg = estimate_type("kg")
EstM = estimate_type("m")
EstI = estimate_type("kg*m^2")
_EPS = float(np.finfo(float).eps)


class LoadingCase(Frozen):
    name: str
    exclude_items: list[str] = Field(default_factory=list)
    """Mass-item ids left out (e.g. payload items for a ferry case)."""
    fuel_fraction: float = Field(1.0, ge=0.0, le=1.0)
    """Scales every mass item of category ``fuel``."""
    add_tank_fuel: bool = False
    """Add usable tank fuel (volume × density × fuel_fraction) at each tank centroid — use only
    when fuel is not already listed as a mass item."""


class MassSettings(Frozen):
    cases: list[LoadingCase] = Field(
        default_factory=lambda: [
            LoadingCase(name="all_items"),
            LoadingCase(name="zero_fuel", fuel_fraction=0.0),
        ]
    )
    mc_samples: int = Field(500, ge=0)
    """Monte Carlo samples over ``/uncertainty`` parameters under ``/mass`` or
    ``/propulsion/energy`` (0 disables)."""


class CaseResult(Frozen):
    name: str
    mass: EstKg  # type: ignore[valid-type]
    cg_x: EstM  # type: ignore[valid-type]
    cg_y: EstM  # type: ignore[valid-type]
    cg_z: EstM  # type: ignore[valid-type]
    ixx: EstI  # type: ignore[valid-type]
    iyy: EstI  # type: ignore[valid-type]
    izz: EstI  # type: ignore[valid-type]
    ixy: EstI  # type: ignore[valid-type]
    ixz: EstI  # type: ignore[valid-type]
    iyz: EstI  # type: ignore[valid-type]
    """Inertia tensor about the case CG, structural axes (product integrals), with D-015
    metadata."""
    breakdown: dict[str, KG]


class MassOutput(Frozen):
    cases: list[CaseResult]
    items_without_inertia: list[str]
    method: str
    model_uncertainty_basis: str


def _case(mass_doc: dict[str, Any], tanks: dict[str, Any], case: LoadingCase) -> dict[str, Any]:
    items = mass_doc.get("items", {})
    data = []
    for k, v in sorted(items.items()):
        if k in case.exclude_items:
            continue
        f = case.fuel_fraction if v["category"] == "fuel" else 1.0
        i = v.get("inertia")
        inert = (
            None
            if i is None
            else tuple(f * i[c] for c in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz"))
        )
        data.append(MassItemData(k, f * v["mass"], tuple(v["cg"]), inert, v["category"]))  # type: ignore[arg-type]
    if case.add_tank_fuel:
        for tid, t in sorted(tanks.items()):
            data.append(
                MassItemData(
                    f"tank:{tid}",
                    case.fuel_fraction * t["usable_volume"] * t["density"],
                    tuple(t["centroid"]),
                    None,
                    "fuel",
                )
            )  # type: ignore[arg-type]
    mp = combine(data)
    out = mp.as_dict()
    out["n_items"] = len(data)
    out["inertia_error_bound"] = _inertia_rounding_bound(data, mp.cg)
    return out


def _inertia_rounding_bound(data: list[MassItemData], cg: np.ndarray) -> float:
    """First-order floating-point rounding bound (kg·m²) for every inertia component.

    The parallel-axis sum ``Σ I_i + Σ m_i (|d|² 1 − d dᵀ)`` with ``d = r_i − r_cg``: the CG
    carries a summation error ≤ 2nε·max|r|, each ``d`` adds ε|r_i|, so a term
    ``m_i d²`` errs by ≤ 2 m_i |d_i| |δd_i| + 3ε m_i d_i²; the final sums add 2nε Σ|terms|.
    """
    n = len(data)
    eps = _EPS
    r_max = max(float(np.max(np.abs(it.cg))) for it in data)
    total = 0.0
    sum_abs = 0.0
    for it in data:
        d = float(np.linalg.norm(np.asarray(it.cg, float) - cg))
        dd = eps * float(np.max(np.abs(it.cg))) + 2 * n * eps * r_max
        own = 0.0 if it.inertia is None else float(np.max(np.abs(it.inertia)))
        total += 2 * it.mass * d * dd + 3 * eps * it.mass * d * d
        sum_abs += own + it.mass * d * d
    return total + 2 * n * eps * sum_abs


class MassBuildupNode(AnalysisNode):
    """Σ mass, CG moment balance and parallel-axis inertia in the structural frame."""

    type_id = "mass.buildup"
    version = "4"
    reads = ("/mass", "/propulsion/energy", "/uncertainty")
    produces = MassOutput
    fidelity = "empirical"
    provenance = "analytical"
    settings_model = MassSettings
    uses_seed = True

    def run(self, ctx: NodeContext) -> MassOutput:
        st = MassSettings.model_validate(ctx.settings)
        mass = ctx.read("/mass")
        items: dict[str, Any] = mass.get("items", {})
        if not items:
            raise ValueError("model has no mass items")
        energy = ctx.read("/propulsion/energy") or {}
        tanks = energy.get("fuel_tanks", {})
        unc = ctx.read("/uncertainty") or {}
        no_inertia = sorted(k for k, v in items.items() if v.get("inertia") is None)
        if no_inertia:
            ctx.warn(
                f"{len(no_inertia)} mass items have no own inertia (treated as point masses; "
                "inertia is underestimated)"
            )
        estimated = sorted(k for k, v in items.items() if v["basis"] == "estimated")
        basis = (
            "item masses as given in the model; their uncertainty is carried only by the "
            "model's uncertainty section"
            + (f"; estimated items {estimated}: unquantified" if estimated else "")
        )
        n_items = len(items)
        inertia_basis = (
            "unquantified: rigid-body parallel-axis sum is exact for the given items, but "
            + (
                f"{len(no_inertia)} of {n_items} items carry no own inertia (point masses), so "
                "their own moments are missing and the totals are low by Σ I_own; "
                if no_inertia
                else ""
            )
            + "item inertias are taken as given (method and accuracy per item source). "
            + "If items' inertias come from estimate_inertia_radii_of_gyration: "
            + RADII_OF_GYRATION_EVIDENCE
        )
        samples = []
        if st.mc_samples and unc:
            rng = np.random.default_rng(ctx.seed)
            samples = sample_uncertain(
                unc, {"/mass": mass, "/propulsion/energy": energy}, rng, st.mc_samples
            )
        out = []
        for case in st.cases:
            unknown = set(case.exclude_items) - set(items)
            if unknown:
                raise ValueError(f"case {case.name!r}: unknown items {sorted(unknown)}")
            mp = _case(mass, tanks, case)
            mc = [
                _case(s["/mass"], s["/propulsion/energy"].get("fuel_tanks", {}), case)
                for s in samples
            ]
            mtom = mass.get("max_takeoff_mass")
            # D-015 §3 (defect R4): a case heavier than MTOM is outside the node's domain, and
            # every estimate of that case (mass, CG, inertia) is marked outside_domain
            in_domain = True
            if mtom is not None:
                in_domain = flag_range(
                    ctx,
                    f"{case.name}.mass",
                    mp["mass"],
                    None,
                    mtom,
                    message=f"case {case.name!r} mass {mp['mass']:.1f} kg exceeds MTOM {mtom:.1f} kg",
                )
            validity: Validity = "unvalidated" if in_domain else "outside_domain"
            n = mp["n_items"]
            err_m = 2 * n * _EPS * mp["mass"]  # summation rounding bound

            def est(
                unit: str,
                val: float,
                mcv: list[float],
                n: int = n,
                val_scale: float = 1.0,
                validity: Validity = validity,
            ) -> Any:
                return estimate(
                    unit,
                    val,
                    numerical_error=2 * n * _EPS * max(abs(val), val_scale),
                    method="exact arithmetic; floating-point summation bound 2nε|x|",
                    basis=basis,
                    validity=validity,
                    mc=mcv or None,
                )

            cg = mp["cg"]
            scale = max(abs(c) for c in cg) + 1.0
            out.append(
                CaseResult(
                    name=case.name,
                    mass=estimate(
                        "kg",
                        mp["mass"],
                        numerical_error=err_m,
                        method="exact arithmetic; floating-point summation bound 2nε|x|",
                        basis=basis,
                        validity=validity,
                        mc=[s["mass"] for s in mc] or None,
                    ),
                    cg_x=est("m", cg[0], [s["cg"][0] for s in mc], val_scale=scale),
                    cg_y=est("m", cg[1], [s["cg"][1] for s in mc], val_scale=scale),
                    cg_z=est("m", cg[2], [s["cg"][2] for s in mc], val_scale=scale),
                    **{
                        c: estimate(
                            "kg*m^2",
                            mp[c],
                            numerical_error=mp["inertia_error_bound"],
                            method="exact arithmetic; first-order floating-point rounding bound "
                            "of the parallel-axis sum",
                            basis=inertia_basis,
                            validity=validity,
                            mc=[s[c] for s in mc] or None,
                        )
                        for c in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz")
                    },
                    breakdown=mp["breakdown"],
                )
            )
        return MassOutput(
            cases=out,
            items_without_inertia=no_inertia,
            method="rigid-body buildup (Σm, moment balance, parallel-axis theorem)",
            model_uncertainty_basis=basis,
        )
