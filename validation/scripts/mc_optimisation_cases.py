# Measured values of the pre-registered Monte Carlo and optimisation cases
# (validation/reports/mc-optimisation-preregistration.md). Run from the repository root:
#   uv run python validation/scripts/mc_optimisation_cases.py validation/reports/mc-optimisation-results.json
# The tests (tests/test_mc_statistics.py, test_optimiser_core.py, test_mc_optimisation_service.py,
# test_optimisation_openmdao_oracle.py) assert the tolerances on the same case functions.
import json
import sys
import tempfile
import warnings
from pathlib import Path

sys.path.insert(0, "tests")
warnings.filterwarnings("ignore", category=UserWarning)

import _mc_cases as C  # noqa: E402
import _optim_nodes as N  # noqa: E402
import service_toy_plugins as TP  # noqa: E402
import test_mc_optimisation_service as S  # noqa: E402
import test_mc_statistics as MS  # noqa: E402
import test_optimisation_openmdao_oracle as OR  # noqa: E402
import test_optimiser_core as OC  # noqa: E402

from aeroforge.service import AeroForgeService  # noqa: E402

out = {}
out["M1"] = C.m1()
out["M2"] = C.m2()
out["M3_mismatches"] = MS.oracle_mismatches()
lo, hi = C.nist_interval(C.production_multiplier(C.NIST["n"]))
out["M4"] = {"lower": lo, "upper": hi, "printed": [C.NIST["lower"], C.NIST["upper"]],
             "dlower": abs(lo - C.NIST["lower"]), "dupper": abs(hi - C.NIST["upper"])}
out["M5"] = {s: C.m5(s) for s in ("lhs", "sobol")}
out["O0"] = {"central": OC.fd_errors("central"), "forward": OC.fd_errors("forward")}
out["O1"] = {m: OC.o1(m) for m in OC.O1_DRIVERS}
out["O2"] = {m: OC.o2(m) for m in OC.O2_DRIVERS}

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    svc = AeroForgeService(tmp / "toy", plugins=N.plugins())
    me = svc.local_session("alice")
    pid = svc.create_project("Demo", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, N.GRAPH, by=me)
    out["M7"] = S.m7(svc, me, pid)
    _, res = S.run_opt(svc, me, pid, S.ROSEN_DEF)
    out["O1_graph"] = {"x": [v["value"] for v in res["optimum"]["variables"]],
                       "f": res["optimum"]["objective"]["value"], "kkt": res["kkt"]["status"],
                       "evaluations": res["evaluations"]}
    out["O3"] = S.o3(svc, me, pid)
    out["O3_oracle"] = OR.o3_oracle(tmp / "oracle")
    nav = AeroForgeService(tmp / "nav")
    nm = nav.local_session("alice")
    out["O4"] = S.o4(nav, nm, S.navion_project(nav, nm))

json.dump(out, open(sys.argv[1], "w"), indent=1, default=str)
print(json.dumps(out, indent=1, default=str)[:6000])
