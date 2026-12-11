"""TEST-ONLY stub aero node producing an analytic α sweep (not a product feature).

Linear lift, parabolic drag and linear pitching moment with round made-up coefficients, so the
downstream analyses can be checked against closed forms. Importable module (not a test file).
"""

from __future__ import annotations

import math

from aeroforge.analyses.nodes.aero import AeroSweepOutput
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model import Wing, mac_leading_edge, mean_aerodynamic_chord, planform_area

CL_ALPHA, ALPHA0 = 5.0, -0.035  # 1/rad, rad
CD0, K = 0.027, 0.05
CM0, CM_ALPHA = 0.04, -0.9  # about moment_ref_x
REF_X_FRACTION = 0.25  # moment reference at 25 % MAC


class StubAeroSweep(AnalysisNode):
    type_id = "test.stub_aero_sweep"
    version = "1"
    reads = ("/geometry/wings/main_wing",)
    produces = AeroSweepOutput
    provenance = "ai_hypothesis"  # synthetic numbers, explicitly not a solver

    def run(self, ctx: NodeContext) -> AeroSweepOutput:
        w = Wing.model_validate(ctx.read("/geometry/wings/main_wing"))
        mac = mean_aerodynamic_chord(w)
        x_ref = mac_leading_edge(w)[0] + REF_X_FRACTION * mac
        alpha = [math.radians(a) for a in range(-4, 11)]
        cl = [CL_ALPHA * (a - ALPHA0) for a in alpha]
        return AeroSweepOutput(
            alpha=alpha,
            CL=cl,
            CD=[CD0 + K * c * c for c in cl],
            Cm=[CM0 + CM_ALPHA * a for a in alpha],
            moment_ref_x=x_ref,
            reference_area=planform_area(w),
            mac=mac,
            solver="stub",
        )
