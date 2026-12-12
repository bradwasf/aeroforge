"""Closed-loop analysis of a plant with an ``aeroforge.controller/1`` controller.

The plant is a :class:`~aeroforge.control.lti.LinearModel` in perturbation variables
(continuous models are discretised with a zero-order hold at the controller ``base_ts``,
which is exact for piecewise-constant actuator commands). The controller is its linear
discrete equivalent (:func:`~aeroforge.control.contract.controller_statespace`). Plant
outputs are wired to controller inputs and controller outputs to plant inputs **by name**.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import control as ct
import numpy as np

from aeroforge.control.contract import ACTUATOR_CHANNELS, controller_statespace
from aeroforge.control.exact import budget as exact_budget
from aeroforge.control.lti import (
    LinearModel,
    Margins,
    Mode,
    StepMetrics,
    loop_margins,
    modes_from_poles,
    step_metrics,
)


def discrete_plant(plant: LinearModel, ts: float) -> LinearModel:
    """ZOH-discretise a continuous plant at ``ts``; a discrete plant must already match."""
    if plant.is_discrete:
        if abs(plant.dt - ts) > 1e-12 * ts:
            raise ValueError(f"plant dt {plant.dt} != controller ts {ts}")
        return plant
    return plant.discretize(ts)


def prune_free_integrators(plant: LinearModel, keep_outputs: Sequence[str]) -> LinearModel:
    """Remove states that nothing depends on and that no kept output reads.

    A state ``j`` whose column ``A[:, j]`` is zero and that no kept output reads (e.g. ``h``
    or ``psi`` when the loop does not use them) only integrates other signals. It adds an
    unobservable pole at ``s = 0`` / ``z = 1`` that makes a well-damped loop look marginally
    stable and corrupts margin computations through exact pole-zero cancellation. Removing
    it is exact for every kept output; outputs that read a removed state are dropped too.
    Applied repeatedly until no such state remains.
    """
    model = plant
    while True:
        keep = [model.index("output", o) for o in keep_outputs]
        drop = [j for j in range(len(model.states))
                if not np.any(model.A[:, j]) and not np.any(model.C[keep, j])]
        if not drop:
            return model
        si = [j for j in range(len(model.states)) if j not in drop]
        oi = [i for i in range(len(model.outputs)) if not np.any(model.C[i, drop])]
        model = LinearModel(model.A[np.ix_(si, si)], model.B[si], model.C[np.ix_(oi, si)],
                            model.D[oi], tuple(model.states[j] for j in si), model.inputs,
                            tuple(model.outputs[i] for i in oi), model.dt, model.name)


def closed_loop(plant_d: LinearModel, ctrl: ct.StateSpace) -> ct.StateSpace:
    """Interconnect plant and controller by signal name.

    External inputs: controller inputs not produced by the plant (``cmd_*``, ``ref_*``)
    followed by plant inputs not driven by the controller. Outputs: plant outputs followed
    by controller outputs.
    """
    P = plant_d.to_ss()
    if np.any(plant_d.D[[plant_d.outputs.index(c) for c in ctrl.input_labels
                         if c in plant_d.outputs]] != 0):
        raise ValueError("measured plant outputs must have no direct feedthrough (D = 0)")
    ext = [c for c in ctrl.input_labels if c not in plant_d.outputs]
    ext += [u for u in plant_d.inputs if u not in ctrl.output_labels]
    outs = [*plant_d.outputs, *ctrl.output_labels]
    return ct.interconnect([P, ctrl], inplist=ext, outlist=outs, inputs=ext, outputs=outs,
                           name="closed_loop", check_unused=False)


def loop_at_input(plant_d: LinearModel, ctrl: ct.StateSpace, actuator: str) -> ct.StateSpace:
    """Loop transfer ``L`` broken at plant input ``actuator`` (all other loops closed).

    Negative-feedback convention: the signal returning to the break is ``-L`` times the
    injected one, so ``loop_margins(L)`` gives the classical input margins.
    """
    if actuator not in ctrl.output_labels:
        raise ValueError(f"controller does not drive {actuator!r}")
    brk = f"{actuator}_brk"
    outs = [brk if o == actuator else o for o in ctrl.output_labels]
    c2 = ct.ss(ctrl.A, ctrl.B, ctrl.C, ctrl.D, dt=ctrl.dt, inputs=list(ctrl.input_labels),
               outputs=outs, name="ctrl_brk")
    P = plant_d.to_ss()
    sys = ct.interconnect([P, c2], inplist=[actuator], outlist=[brk], inputs=[actuator],
                          outputs=[brk], name="loop", check_unused=False)
    return ct.ss(sys.A, sys.B, -sys.C, -sys.D, dt=sys.dt)


def check_channels(plant: LinearModel, ctrl: ct.StateSpace,
                   step_pairs: Sequence[tuple[str, str]] = ()) -> None:
    """Raise ``ValueError`` unless every channel resolves against the plant.

    * Every channel the controller reads from outside itself must be a plant output, a
      scenario command ``cmd_*`` or a constant/schedule reference ``ref_<id>``. A measured
      channel the plant does not produce (a typo, or ``nz`` on a model without it) would
      otherwise become an external input and silently leave that loop open.
    * Every actuator channel the controller writes must be a plant input (``sig_*``
      channels are internal).
    * Step pairs must name an external input of the closed loop (a controller reference
      or an undriven plant input) and a plant output.
    """
    missing = [c for c in ctrl.input_labels
               if c not in plant.outputs and not c.startswith(("cmd_", "ref_"))]
    if missing:
        raise ValueError(f"controller reads {missing}, which the plant does not output "
                         f"(plant outputs: {list(plant.outputs)})")
    undriven = [c for c in ctrl.output_labels
                if c in ACTUATOR_CHANNELS and c not in plant.inputs]
    if undriven:
        raise ValueError(f"controller writes actuator(s) {undriven}, which are not plant "
                         f"inputs (plant inputs: {list(plant.inputs)})")
    external = [c for c in ctrl.input_labels if c not in plant.outputs]
    external += [u for u in plant.inputs if u not in ctrl.output_labels]
    for inp, out in step_pairs:
        if inp not in external:
            raise ValueError(f"step input {inp!r} is not an external input of the closed "
                             f"loop (have {external})")
        if out not in plant.outputs:
            raise ValueError(f"step output {out!r} is not a plant output")


#: Trim headroom below which a ``trim_near_limit`` warning is raised: the smaller distance
#: from the trim to a limit, as a fraction of the limit range (educational heuristic).
TRIM_HEADROOM_FRACTION = 0.1


def _lim(x: Any, default: float) -> float:
    return default if x is None else float(x)


def trim_flags(spec: Mapping[str, Any],
               headroom: float = TRIM_HEADROOM_FRACTION) -> list[dict[str, Any]]:
    """Structured findings for outputs whose trim (bias/offset) is at or near a limit.

    The linear analysis ignores limits, so it is only meaningful while every output can
    move both ways from its trim. For each PID output (``output_bias``) and state-space
    output (``offset``) with limits ``[min, max]``:

    * ``trim_at_limit`` (severity ``"error"``): trim ``<= min`` or ``>= max``; the loop has
      no authority in one direction (e.g. the default throttle trim 0 with limits [0, 1]),
      so linear margins and poles do not describe the executed controller.
    * ``trim_near_limit`` (severity ``"warning"``): both limits finite and
      ``min(trim - min, max - trim) < headroom * (max - min)``.

    Each finding is ``{"code", "severity", "block", "channel", "trim", "limits", "message"}``.
    """
    out: list[dict[str, Any]] = []
    for b in spec["blocks"]:
        if b["type"] == "pid":
            lim = b.get("limits") or {}
            items = [(b["output"], float(b.get("output_bias", 0.0)),
                      _lim(lim.get("min"), -np.inf), _lim(lim.get("max"), np.inf))]
        else:
            items = [(o["channel"], float(o.get("offset", 0.0)), _lim(o.get("min"), -np.inf),
                      _lim(o.get("max"), np.inf)) for o in b["outputs"]]
        for ch, trim, lo, hi in items:
            base = {"block": b["id"], "channel": ch, "trim": trim, "limits": [lo, hi]}
            if trim <= lo or trim >= hi:
                side = "lower" if trim <= lo else "upper"
                out.append({**base, "code": "trim_at_limit", "severity": "error",
                            "message": f"{ch}: trim {trim:g} is at or beyond its {side} limit "
                                       f"[{lo:g}, {hi:g}]; the loop can only act in one "
                                       "direction, so the linear analysis does not apply; "
                                       f"pass the trim point (trim={{'{ch}': value}})"})
            elif np.isfinite(lo) and np.isfinite(hi) and \
                    min(trim - lo, hi - trim) < headroom * (hi - lo):
                out.append({**base, "code": "trim_near_limit", "severity": "warning",
                            "message": f"{ch}: trim {trim:g} is within {headroom:.0%} of a "
                                       f"limit [{lo:g}, {hi:g}]; small perturbations "
                                       "saturate"})
    return out


@dataclass
class ClosedLoopAnalysis:
    """Discrete closed-loop poles, input-loop margins and step metrics.

    Attributes
    ----------
    ts : float
        Sample time, s.
    poles_z : numpy.ndarray
        Closed-loop eigenvalues (z-plane).
    modes : list of Mode
        Continuous-equivalent ``s = ln(z)/ts`` with natural frequency and damping.
    stable : bool
        All ``|z| < 1``.
    margins : dict
        Actuator name -> :class:`~aeroforge.control.lti.Margins` of the loop broken there.
    step : dict
        ``"<output>/<input>"`` -> :class:`~aeroforge.control.lti.StepMetrics` (stable loops only).
    system : control.StateSpace
        Closed-loop system (inputs: references and undriven actuators).
    flags : list of dict
        D-015 findings: trim flags (:func:`trim_flags`) and the conditioning flags of each
        margin computation (:attr:`~aeroforge.control.lti.Margins.flags`, with ``channel``
        set to the actuator where the loop is broken).
    """

    ts: float
    poles_z: np.ndarray
    modes: list[Mode]
    stable: bool
    margins: dict[str, Margins]
    step: dict[str, StepMetrics]
    system: ct.StateSpace
    warnings: list[str] = field(default_factory=list)
    pruned_states: list[str] = field(default_factory=list)
    flags: list[dict[str, Any]] = field(default_factory=list)

    @property
    def status(self) -> str:
        """``"unvalidated"`` if any flag has severity ``"error"`` (DECISIONS D-015), else ``"ok"``."""
        return "unvalidated" if any(f["severity"] == "error" for f in self.flags) else "ok"

    def summary(self) -> dict[str, Any]:
        """JSON-friendly digest (rad/s, deg, dB, s)."""
        return {
            "ts": self.ts,
            "stable": self.stable,
            "max_abs_pole_z": float(np.max(np.abs(self.poles_z))) if self.poles_z.size else 0.0,
            "min_damping": float(min((m.zeta for m in self.modes), default=1.0)),
            "margins": {k: {"gm_db": m.gain_margin_db, "pm_deg": m.phase_margin_deg,
                            "delay_margin_s": m.delay_margin, "disk_alpha": m.disk.alpha,
                            "ms": m.ms, "mt": m.mt, "ms_upper": m.ms_upper,
                            "mt_upper": m.mt_upper, "eval_error": m.eval_error,
                            "status": m.status} for k, m in self.margins.items()},
            "step": {k: vars(v) for k, v in self.step.items()},
            "warnings": list(self.warnings),
            "pruned_states": list(self.pruned_states),
            "flags": [dict(f) for f in self.flags],
            "status": self.status,
        }


def analyse(plant: LinearModel, spec: Mapping[str, Any],
            step_pairs: Sequence[tuple[str, str]] = (),
            t_final: float | None = None, trim_policy: str = "warn") -> ClosedLoopAnalysis:
    """Analyse ``plant`` in closed loop with ``spec``.

    Parameters
    ----------
    plant : LinearModel
        Perturbation model whose output names include the channels the controller reads.
    spec : dict
        ``aeroforge.controller/1`` document (single-rate).
    step_pairs : sequence of (input, output)
        Closed-loop step responses to evaluate, e.g. ``[("cmd_theta", "theta")]``.
    t_final : float, optional
        Step-response horizon, s (python-control default if omitted).
    trim_policy : {"warn", "raise"}
        What to do when an output's trim is at a limit (:func:`trim_flags`): ``"warn"``
        (default) records the structured flag, adds a warning and marks the result
        ``status == "unvalidated"``; ``"raise"`` raises ``ValueError``.

    The margins of all actuator channels are computed under one exact-arithmetic budget
    (:func:`aeroforge.control.exact.budget`; N10): however many channels there are, the exact
    work stops at ``EXACT_TIME_BUDGET`` (plus the overshoot to the next budget check), and every
    loop not finished by then takes the flagged floating-point path.

    Raises
    ------
    ValueError
        Unknown channel (:func:`check_channels`), or a trim at a limit with
        ``trim_policy="raise"``.
    """
    if trim_policy not in ("warn", "raise"):
        raise ValueError("trim_policy must be 'warn' or 'raise'")
    ts = float(spec["base_ts"])
    ctrl = controller_statespace(spec)
    check_channels(plant, ctrl, step_pairs)
    needed = [c for c in ctrl.input_labels if c in plant.outputs] + [o for _, o in step_pairs]
    reduced = prune_free_integrators(plant, needed)
    pd = discrete_plant(reduced, ts)
    cl = closed_loop(pd, ctrl)
    poles = np.linalg.eigvals(cl.A) if cl.nstates else np.array([])
    stable = bool(np.all(np.abs(poles) < 1.0))
    warnings: list[str] = []
    flags = trim_flags(spec)
    if trim_policy == "raise" and any(f["severity"] == "error" for f in flags):
        raise ValueError("; ".join(f["message"] for f in flags if f["severity"] == "error"))
    warnings += [f["message"] for f in flags]
    if not stable:
        warnings.append("closed loop is unstable")
    # one exact budget for every loop of this call (N10; aeroforge.control.exact, "Budgets")
    with exact_budget():
        margins = {a: loop_margins(loop_at_input(pd, ctrl, a))
                   for a in ctrl.output_labels if a in pd.inputs}
    step: dict[str, StepMetrics] = {}
    if stable:
        for inp, out in step_pairs:
            g = cl[cl.output_labels.index(out), cl.input_labels.index(inp)]
            t = None if t_final is None else np.arange(0.0, t_final + ts / 2, ts)
            step[f"{out}/{inp}"] = step_metrics(g, t)
    for a, m in margins.items():
        for f in m.flags:  # conditioning of the margin computation (D-015)
            flags.append({**f, "block": None, "channel": a})
            warnings.append(f"{a}: {f['message']}")
        if abs(m.phase_margin_deg) < 30.0:
            warnings.append(f"{a}: phase margin {m.phase_margin_deg:.1f} deg < 30 deg")
        if abs(m.gain_margin_db) < 6.0:
            warnings.append(f"{a}: gain margin {m.gain_margin_db:.1f} dB < 6 dB")
    pruned = [s for s in plant.states if s not in reduced.states]
    return ClosedLoopAnalysis(ts, poles, modes_from_poles(poles, ts), stable, margins, step, cl,
                              warnings, pruned, flags)
