"""Per-agent compute quota for runs an AI agent starts (issue #96).

The server caps every study (``experiments.MAX_CASES`` = 10 000 cases,
``optimisations.MAX_EVALUATIONS`` = 10 000 evaluations), but those caps bound one
definition, not what an agent may spend: without a quota an ``execute``-tier agent could
start any number of background jobs of up to 10 000 graph runs each. The quota bounds, for
**agent principals only** (a human session is never limited by it):

* ``max_cases_per_run``: the cases of one ``run_experiment`` (every case is a graph run);
* ``max_evaluations_per_run``: an optimisation's ``max_evaluations`` (the cap on every
  graph evaluation of one ``run_optimisation``: driver, finite-difference gradient and KKT
  check together);
* ``max_nodes_per_run``: the analysis nodes one graph run may select (issue #101): a
  ``run_analyses`` (its targets and their ancestors; every node of the graph without
  targets), and each graph run of an experiment case or optimisation evaluation (the nodes
  of its outputs and their ancestors). Counted before the run, cached nodes included, so the
  check does not depend on what the cache holds;
* ``max_concurrent_jobs``: background jobs (``run_analyses``, ``run_experiment``,
  ``run_optimisation``) an agent principal may have running at once. Jobs are counted per
  principal name (the MCP server's agents act as ``ai-agent``, the built-in assistant's chats
  as ``assistant``) and the check is atomic with registering the job.

A run over the quota is refused with ``quota_exceeded`` before anything runs; nothing is
shortened or downgraded to fit. A per-run cap (cases, evaluations, nodes) is answered with
status 409: retrying the same request can never succeed, only a smaller
run or a human-raised quota can. Only the concurrency cap is answered with 429: it clears
once one of the agent's runs finishes (issue #101). Only a person sets the quota, in Settings →
Advanced → AI agent limits (the ``agent.*`` settings, see docs/mcp.md); no agent tool can change it.

Defaults, chosen from what the repository's own studies and tests need:

* 1000 cases: the largest experiment run through the service in the tests or the validation
  is M7's 400 samples (others: 3–64); 1000 leaves 2.5x headroom and is a tenth of the
  server cap.
* 1000 evaluations: the default ``max_evaluations`` of an SLSQP, COBYLA or differential
  evolution definition, so such a definition that does not set it is accepted. Gradient-based
  validation runs need 25–579 evaluations (O4 25, O3 49, O1 SLSQP 193, O1 trust-constr 579).
  Differential evolution on the 2-variable Rosenbrock needed 3765: a human runs it, or
  raises the quota. A trust-constr definition defaults to 10 000 (``optimiser.DEFAULT_LIMITS``:
  it runs until its barrier parameter is below tolerance), so an agent with this quota sets
  ``max_evaluations`` ≤ 1000 for it, or a human raises the quota.
* 100 nodes per graph run: the largest built-in graph, the ``fixed_wing`` template
  (``analyses/nodes/templates.py``), has 11 nodes; 100 leaves 9x headroom for hand-built
  graphs. Nodes are a separate quota, not counted against ``max_cases_per_run``: a case is
  one graph run, so counting nodes as cases would refuse every graph larger than the case
  cap (with ``max_cases_per_run=3``, any 4-node graph) and would mix two units in one key.
* 2 concurrent jobs: one analysis run and one study at a time. Agents wait for their runs
  (``wait_s``); the tests and the assistant never need more than one at once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from aeroforge.service.errors import ConcurrencyQuotaError, QuotaExceededError

__all__ = [
    "DEFAULT_MAX_CASES_PER_RUN",
    "DEFAULT_MAX_CONCURRENT_JOBS",
    "DEFAULT_MAX_EVALUATIONS_PER_RUN",
    "DEFAULT_MAX_NODES_PER_RUN",
    "AgentQuota",
]

DEFAULT_MAX_CASES_PER_RUN = 1000
DEFAULT_MAX_EVALUATIONS_PER_RUN = 1000
DEFAULT_MAX_CONCURRENT_JOBS = 2
DEFAULT_MAX_NODES_PER_RUN = 100

_HOW = "a person can run it, or raise the limit in Settings → Advanced → AI agent limits"


@dataclass(frozen=True)
class AgentQuota:
    """The compute quota of one agent principal (see the module docstring)."""

    max_cases_per_run: int = DEFAULT_MAX_CASES_PER_RUN
    max_evaluations_per_run: int = DEFAULT_MAX_EVALUATIONS_PER_RUN
    max_concurrent_jobs: int = DEFAULT_MAX_CONCURRENT_JOBS
    max_nodes_per_run: int = DEFAULT_MAX_NODES_PER_RUN

    def __post_init__(self) -> None:
        for f in ("max_cases_per_run", "max_evaluations_per_run", "max_concurrent_jobs",
                  "max_nodes_per_run"):
            v = getattr(self, f)
            if not (isinstance(v, int) and not isinstance(v, bool) and v >= 1):
                raise ValueError(f"{f} must be an int >= 1, got {v!r}")

    def check_cases(self, n: int) -> None:
        if n > self.max_cases_per_run:
            raise QuotaExceededError(
                f"the experiment has {n} cases; this agent may run at most "
                f"{self.max_cases_per_run} per run (max_cases_per_run): {_HOW}")

    def check_evaluations(self, n: int) -> None:
        if n > self.max_evaluations_per_run:
            raise QuotaExceededError(
                f"the optimisation allows {n} evaluations (max_evaluations); this agent may "
                f"run at most {self.max_evaluations_per_run} per run "
                f"(max_evaluations_per_run): lower max_evaluations, or {_HOW}")

    def check_nodes(self, n: int) -> None:
        if n > self.max_nodes_per_run:
            raise QuotaExceededError(
                f"the run selects {n} nodes (the targets and their ancestors); this agent may "
                f"run at most {self.max_nodes_per_run} per graph run (max_nodes_per_run): "
                f"select fewer targets, or {_HOW}")

    def admission(self, actor: str) -> Callable[[Iterable[Any]], None]:
        """A check for :meth:`~aeroforge.service.runs.JobManager.start` (run under its
        lock): refuses a new job while ``actor`` already has ``max_concurrent_jobs``
        agent jobs running."""
        limit = self.max_concurrent_jobs

        def admit(running: Iterable[Any]) -> None:
            n = sum(1 for j in running if j.actor_kind == "ai_agent" and j.actor == actor)
            if n >= limit:
                raise ConcurrencyQuotaError(
                    f"this agent already has {n} run(s) in progress; at most {limit} may run "
                    "at once (max_concurrent_jobs): wait for one to finish (get_run), or "
                    f"{_HOW}")

        return admit
