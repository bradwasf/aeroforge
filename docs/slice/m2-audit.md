# M2 vertical slice: audit

Branch `feat/m2-slice`, base `main` at 22d087d, audited 2026-12-11.

The question for each of the 12 ROADMAP M2 steps is: does it work end to end today, on a
public reference aircraft, and through which surfaces? The surfaces are the Python API
(`AeroForgeService`), HTTP (`aeroforge.server`), MCP (`aeroforge.service.tools` / `aeroforge-mcp`)
and the web IDE (`web/`).

"Plugin-level" means the code exists and is tested in isolation, but the service cannot run it
on a project: no node type wraps it, or no installed graph template offers it.

## Evidence commands (before)

```
uv run python <scratch>/probe_before.py           # service probe, output below
uv run python -c "from aeroforge.service import plugins; p=plugins.discover(); \
  print(p.node_types.ids(), list(p.templates), p.problems)"
```

Service probe output on 22d087d (`AeroForgeService` on a fresh home, TEST-ONLY fixture model):

```
node types: ['mass.buildup', 'performance.drag_polar', 'performance.envelope', 'performance.mission',
             'propulsion.table', 'sizing.constraints', 'stability.static']
templates: []
FAIL create_project template=auto: InvalidRequestError: template 'auto': 0 templates match vehicle
     class 'fixed_wing' ([]); choose one explicitly
OK   create_project no template            (graph definition: nodes [])
OK   run_analyses (empty graph)            (nothing to run)
OK   propose_change                        (new revision)
OK   compare_revisions                     (model diff only)
OK   generate_report                       (report with no analysis results)
```

Discovery registered 7 analyses node types and **no template**. The geometry nodes
(`geometry.mesh`, `geometry.properties`) are not registered, because discovery only scans
`aeroforge.analyses.nodes`. No node wraps an aero solver adapter or the Rust dynamics.

Web e2e C22 (`web/e2e/workflow.spec.ts`, "create → run → edit → stale → re-run → results"),
as documented in docs/modules/web.md: the NewProjectDialog finds no template, so the project
gets an empty graph and the spec fails at `expect(nodes.first()).toBeVisible()`. The cause is
the empty template registry, not a UI defect.

The Navion reference data already exists:
- `data/reference/navion/source-data.json`: 186 values from Suit NASA TN D-6643, Teper
  NASA CR-96008 (Section X) and Shivers NASA TN D-5857, each with its page and table.
- `validation/reports/navion-data-verification.md`: the independent re-transcription,
  184/184 numeric values matching.

There was **no canonical Navion aircraft model**, so no surface could load "the Navion". Two
other uses of the data exist:
- `tests/verify_dynamics_navion.py` and `crates/aeroforge-dynamics/tests/navion.rs` feed
  Teper's *published* derivatives into the 6-DOF. This is a code-to-code check.
- `tests/test_analyses_navion_reference.py` compares only the inertia estimate and the
  neutral point.

Note on the brief's sources: the repository's Teper report is **NASA CR-96008** (STI
TR-176-1, 1969). NASA CR-2144 (Heffley & Jewell, 1972) is a different report and is not in
the repository; it was not used. Nelson's and Roskam's textbook tables and McRuer, Ashkenas &
Graham were not available to read, so none of their numbers are used. Only the three NASA
reports above, already verified, plus Teper's Fig. X-1 three-view (see
`docs/slice/navion-model.md`) are used.

## Step table: before (main 22d087d)

| # | Step | Python API | HTTP | MCP | Web IDE | Evidence |
|---|---|---|---|---|---|---|
| 1 | Mission requirements | data only: `/requirements` in the model, `get_requirements`; no mission evaluation on a real project | `GET …/requirements` | `get_requirements` | Requirements panel | `tests/test_service.py`; probe |
| 2 | Parametric configuration | yes (canonical model, edits with units); **no Navion model** | yes | `get_model`, `propose_change` | Parameters panel | `tests/test_service.py`, e2e V2 |
| 3 | Geometry + 3-D view | plugin-level: `geometry.mesh` / `geometry.properties` nodes exist but are **not registered**; no mesh route | no mesh route | no | viewport shows "unavailable" (no `…/mesh` route in OpenAPI) | `tests/test_geometry_nodes.py`; docs/modules/web.md "Unavailable" |
| 4 | Aerodynamics | plugin-level: adapters `asb.*`, `avl` run via `solvers.execute`; **no graph node** | no | no | no | `tests/test_solvers_avl*.py`, `tests/test_solvers_asb3d.py` |
| 5 | Mass + propulsion | nodes registered (`mass.buildup`, `propulsion.table`); only a hand-written graph runs them; no template | same, via `PUT …/graph` | `set_graph` (agent tier) | graph editor | `tests/test_analyses_nodes.py` |
| 6 | Performance (mission, constraints) | nodes registered, but `performance.drag_polar` needs an `aero_sweep` that **no installed node produces** (only the test stub `tests/analyses_stub_aero.py`) | blocked | blocked | blocked | docs/modules/analyses.md "aero_sweep contract" |
| 7 | Stability (derivatives, trim, modes) | static: same blocker. Dynamic: `aeroforge.dynamics.trim/linearize` Python only, fed published Teper derivatives (code-to-code) | no | no | no | `tests/verify_dynamics_navion.py` |
| 8 | 6-DOF flight simulation | `aeroforge.dynamics.simulate`, Python only | no | no | no | `tests/test_dynamics.py` |
| 9 | Parameter change | yes (`propose_change`, units) | yes | `propose_change` (draft) / `apply_change` (agent tier) | yes | `tests/test_service.py`, e2e C22 (blocked later) |
| 10 | Automatic incremental recompute | engine yes (cache keys, staleness with reasons); no real analysis graph to recompute | `…/graph/status`, `…/impact` | `graph_status`, `impact_preview` | stale badges | `tests/test_graph_*.py` (toy nodes) |
| 11 | Revision comparison | `compare_revisions` (model diff; result diff only for fresh results) | `…/compare` | `compare_revisions` | Compare panel | `tests/test_service.py` |
| 12 | Report with provenance | `generate_report` works, but carries no analysis results for a real aircraft | `…/reports` | `generate_report` | Report panel | `tests/test_report.py`; probe |

**Before, end to end on a reference aircraft: 0 of 12 steps.** Steps 2 and 9–12 work as
plumbing on the TEST-ONLY fixture. Steps 3–8 stop at plugin level or are blocked.

## Gaps and the smallest wiring that closes them

1. **Canonical Navion model** built from the verified source data, with every derived or
   assumed number labelled (`data/reference/navion/`, `docs/slice/navion-model.md`).
2. **Aero nodes over the existing adapters**: `aero.sweep` (α sweep → the existing
   `aero_sweep` contract) and `aero.derivatives` (AVL/AeroSandbox stability and control
   derivatives). The physics stays in the adapters.
3. **Dynamics nodes over the existing Rust core**: `stability.dynamic` (trim, linearise,
   modes) and `simulation.6dof` (`aeroforge.dynamics.simulate`). The node was registered as
   `simulation.six_dof`, because the type_id grammar requires each segment to start with a
   letter.
4. **Registration**: `aeroforge.analyses.nodes.register(plugins)` adds the analyses nodes, the
   geometry nodes and a `fixed_wing` graph template. The template is picked by `"auto"`, which
   fixes C22.
5. **Mesh route** `GET /api/projects/{project}/mesh` over `geometry.export.mesh_payload`, so the
   existing viewport shows the 3-D view.
6. Reports, incremental recompute and revision diff need no framework change: they work as soon
   as real nodes exist.

## Step table: after (feat/m2-slice)

All 12 steps run end to end on the Navion (`data/reference/navion/navion.aircraft.json`),
created with `template="auto"`.

| # | Step | Python API | HTTP | MCP | Web IDE | Evidence |
|---|---|---|---|---|---|---|
| 1 | Mission requirements | `get_requirements`; the mission node checks REQ-RANGE, `check_constraints` checks REQ-HQ | `GET …/requirements` | `get_requirements`, `check_constraints` | Requirements panel | `test_twelve_steps_through_the_python_api` |
| 2 | Parametric configuration | Navion model + `fixed_wing` template via `auto` | `POST /api/projects` (`template: auto`) | `list_templates`, `create_project` | New-project dialog → full graph | `test_fixed_wing_template_*`; e2e `navion_slice.spec.ts`, C22 |
| 3 | Geometry + 3-D view | `get_mesh`; `geometry.mesh` node | **new** `GET …/mesh` | `geometry` node results (`get_results`); no mesh tool | viewport: "10 components · N triangles" | HTTP test; e2e `navion_slice.spec.ts` |
| 4 | Aerodynamics | **new** `aero.sweep` (AeroBuildup), `aero.derivatives` (AVL) | runs, results | `run_analyses`, `get_results` | graph + Results panel | Python/HTTP/MCP tests; e2e |
| 5 | Mass + propulsion | `mass.buildup`, `propulsion.table` in the template | same | same | same | same |
| 6 | Performance | `performance.drag_polar` fed by `aero.sweep`; envelope, mission | same | same + `check_constraints` | same | same |
| 7 | Stability | `stability.static`; **new** `stability.dynamic` (trim, modes) | same | same | same | N1 (eigenvalues vs independent NumPy model) |
| 8 | 6-DOF simulation | **new** `simulation.six_dof` | same | same | same | N2; `flagged_samples = 0` |
| 9 | Parameter change | `propose_change` "4.3 ft" → 1.31064 m | `POST …/changes` | `impact_preview`, `propose_change` (draft; head unmoved) | Parameters panel, impact preview | N3; e2e |
| 10 | Incremental recompute | 9 nodes re-run, `mass` and `propulsion` cached | `POST …/runs` | `run_analyses` on the draft revision | stale badges; mass/propulsion stay fresh | N3 in all four surfaces |
| 11 | Revision comparison | `compare_revisions`: 1 model change, 9 invalidated, result deltas | `GET …/compare` | `compare_revisions` | Compare panel | N3 tests; e2e |
| 12 | Report with provenance | `generate_report` with solver ids/versions, `public_reference`, content hash | `POST …/reports` | `generate_report` | Report panel | N4; `test_report_carries_provenance`; e2e |

**After: 12 of 12 steps** through the Python API, HTTP and the web IDE. Through MCP, 11 of 12
have a tool: step 3 gives the geometry node's results, with no mesh tool.

Reproduction: `uv run python examples/navion_slice.py --out <dir>` (16 s wall time on this
host).

Framework changes:
- `AeroForgeService.get_mesh` and the `GET /api/projects/{project}/mesh` route;
- `register()` in `aeroforge.analyses.nodes`, which registers the geometry nodes and the
  template;
- `data-testid="q-value"` on the Results panel's value cell.
