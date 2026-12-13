"""AeroForge benchmark harness (hardware scalability and measured requirements, ARCHITECTURE §8).

Measures workloads as subprocesses (wall time, CPU time, peak RSS of the process tree, output
disk usage), records the machine, software versions, git commit and host load, and writes one
JSON document per run to ``benchmarks/results/<machine-id>/<timestamp>.json`` (schema:
``benchmarks/schema/result.schema.json``).

Rules enforced here, not left to the operator:

* every run records 1-min load average before, during (sampled) and after; if any sample exceeds
  ``0.5 x logical cores`` the run is flagged ``host_loaded = true`` and is excluded from
  requirements and cost-model calibration unless explicitly allowed (and then labelled);
* workloads that cannot run yet are registered as stubs (``runnable = False``) and never produce
  numbers.
"""

SCHEMA_VERSION = 1
LOAD_THRESHOLD_FRACTION = 0.5
