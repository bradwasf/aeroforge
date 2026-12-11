"""Aircraft control design on python-control (DECISIONS D-009).

Submodules
----------
lti
    Named linear models, subsystem extraction, transfer functions, responses, margins
    (classical, delay, Ms/Mt, disk), controllability/observability, pole placement, LQR, LQI.
pid
    Reference discrete PID (derivative filter, saturation, anti-windup, bumpless transfer).
contract
    ``aeroforge.controller/1`` validation, reference executor and linear equivalent.
analysis
    Closed-loop analysis of a plant with a controller document.
autopilot
    Educational civilian autopilot design workflows.
sysid
    ARX / output-error identification, residual tests, spectral FRF estimate.
robustness
    Parametric-uncertainty Monte Carlo.
"""

try:
    import control as _python_control  # noqa: F401
except ImportError as exc:  # pragma: no cover - exercised in a subprocess test
    raise ImportError(
        "aeroforge.control needs the optional 'control' extra (python-control). "
        "Install it with: pip install 'aeroforge[control]'  (DECISIONS D-021)"
    ) from exc

from aeroforge.control.analysis import ClosedLoopAnalysis, analyse
from aeroforge.control.contract import SCHEMA, ControllerExecutor, controller_statespace, validate
from aeroforge.control.lti import LinearModel, Margins, loop_margins
from aeroforge.control.pid import DiscretePID, PIDGains

__all__ = [
    "SCHEMA",
    "ClosedLoopAnalysis",
    "ControllerExecutor",
    "DiscretePID",
    "LinearModel",
    "Margins",
    "PIDGains",
    "analyse",
    "controller_statespace",
    "loop_margins",
    "validate",
]
