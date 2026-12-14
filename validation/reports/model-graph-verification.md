# Independent verification: `aeroforge.model`, `aeroforge.project`, `aeroforge.graph`

Reviewer: independent verification agent (not the implementer). Branch `verify/model`, based on
PR #18 head `9528072`. Date 2026-12-10. Environment: macOS 27.2.1 arm64, CPython 3.13.7,
pydantic 2.14.4, hypothesis 6.170.40.

The implementer's docs, reports and tests were not used as references. Every expected value
comes from exact definitions, closed-form derivations shown in the test docstrings, an
independent algorithm executed in the test (shoelace, Gauss–Legendre, polar quadrature,
rational arithmetic), or a NIST SP 811 page read during this review. Tolerances were fixed in
the test source before the first run.

Suites added: `tests/verify_model_units.py`, `verify_model_geometry.py`,
`verify_model_canonical.py`, `verify_model_project.py`, `verify_graph_keys.py`,
`verify_graph_engine.py`, plus helpers in `tests/_verify_graph_nodes.py`. `pyproject.toml` now
collects `verify_*.py`.

Result (copied from `uv run pytest -q tests/verify_*.py`): **175 passed, 8 xfailed in 4.97 s**.
Full suite: **288 passed, 8 xfailed**. Every xfail is `strict=True` and stands for an open
defect listed below.

## Decisions this report relies on

- **Active vehicle-class scope:** Active scope is fixed-wing airplanes (civil and military, including gliders) and quadcopters (`multirotor`). `rotorcraft`, `tiltrotor`, `lift_cruise_evtol`, and `lighter_than_air` remain in the canonical model schema and structural checks as *schema only* (no dedicated analyses, not validated).
- **Canonical model schema choices:** Named collections are maps keyed by id so JSON-pointer paths stay stable for invalidation and diffs; `meta.vehicle_class` is required; propellers are rotors with role `propeller`; plane angle is its own dimension and affine temperatures (°C/°F) are rejected.
- **Accuracy policy:** Cached or restored outputs must never silently serve stale or altered values (such as reordered dicts or uninvalidated code edits) that disagree with what a fresh run produces.
- **Approval integrity threat model and log recovery (`docs/modules/graph.md`):**
  - *In scope:* actors using AeroForge APIs, MCP tools, or normal project file operations (read/write/copy/rename/symlink/text-edit, copying files or log lines from another project).
  - *Out of scope:* arbitrary code executing under the same OS account as the human-facing process (which can mint capabilities, reset in-process state, or compute SHA-256 to rebuild the unkeyed hash chain). Real separation requires running the agent under a separate OS user without write access to project files.
  - *Implementation and crash recovery:* each project has a random `id` in `project.json` included in every log event hash and approval record; `project.json` `name`, `created`, and `head` must match the log; approvals are valid only with a matching chain-verified `revision_approved` log entry (write-ahead, fsynced); `log_event()` refuses store-reserved event names and non-exact-`str` names; agent context is process-latched; refused approval attempts are logged. Before every append, `log.head` announces the new line's hash (`<tip> <next>`); recovery adopts only announced, chained, disk-consistent lines (never `log_resealed`); `Project.create` stages via `log.creating`; repairs and reseals are write-ahead (reseal keeps the *kept prefix's tip* as its first token); every revision file must have a `revision_created` event (checked case-insensitively); any other damage fails closed until a human reseals the log.
  - *Known limits (unkeyed, unanchored chain):* trailing non-revision event truncation with matching `log.head` rewrite, deleting logs of a revision-less project, whole-directory replacement, byte-copied project twins exchanging non-head-moving lines, rollbacks, re-announcing existing lines (noise only), and inserted blank lines.

## Defects

Line numbers refer to the branch head after the fix commits.

### Open

| # | Severity | Location | Defect | Recommended fix | Test (strict xfail) |
|---|---|---|---|---|---|
| C1 | **critical** | `graph/engine.py:563-575`, `graph/node.py:228` | Node identity in the cache key is only `(type_id, version)`. Two different node classes that share a `type_id` (a plugin, a copy-paste, a refactor) serve each other's cached results: class `Second` (returns 2.0) received `First`'s stored 1.0 as `cached`. The same mechanism serves stale results whenever node code changes without a manual `version` bump. | Keep a registry of type_ids and reject a duplicate type_id from a different `module.qualname` in `__init_subclass__`. Put `module.qualname` in the key document. Consider also hashing the node source or `produces` schema, or at least a CI check that the version changes when the code does. | `verify_graph_keys.py::test_distinct_node_classes_never_share_cached_results` |
| M1 | major | `graph/engine.py:772`, `graph/node.py:319` | Thread nodes receive the cache-key document's own dicts (the copy is shallow). A node that mutates `ctx.read()` output rewrites the stored record: `inputs` stops hashing to `key`, `input_hash` is computed from the mutated data, and the provenance shows a pilot mass the model never had (80 → 160 kg). `status()` still reports `fresh`. | Give nodes deep copies or read-only views, e.g. `copy.deepcopy` in `NodeContext` or freezing to `MappingProxyType`/tuples. Compute `input_hash` and the record before `run`. | `verify_graph_engine.py::test_record_inputs_cannot_be_altered_by_node` |
| M2 | major | `graph/engine.py:773` | Upstream outputs are shared, mutable pydantic instances. One consumer mutating `ctx.input()` changes what its siblings see. `b_read` stored 1080 under a key that implies 80, and that wrong value is persisted and served from cache. | Pass each consumer `outputs[u].model_copy(deep=True)`, or re-validate from the stored JSON, or require `produces` models to be `frozen=True`. Deep copy is still needed for nested containers. | `verify_graph_engine.py::test_consumers_cannot_corrupt_shared_upstream_outputs` |
| M3 | major | `graph/engine.py:536-537` | `Engine.run/status/compute_inputs` accept an unvalidated `Mapping`. Read slices are then raw user input: a node receives the string `"80 kg"`, and the same aircraft gets a different cache key than when passed as a model. The model's "SI only" guarantee no longer reaches the nodes. | Accept only `Aircraft`, or run `load_aircraft` on mappings before computing keys. | `verify_graph_keys.py::test_same_aircraft_as_dict_or_model_gives_same_keys_and_si_values` |
| M4 | major | `model/aircraft.py:238`, `:246-253` | `Wing.symmetric` defaults to `True`, and a surface lying entirely in the symmetry plane (every section at y = 0, i.e. a vertical tail) is accepted and mirrored onto itself. A user who forgets `symmetric: false` on a fin silently gets twice the span and area (4.0 m² instead of 2.0). | Reject `symmetric=True` when every section has y = 0, or make `symmetric` required for `vertical_tail`. | `verify_model_geometry.py::test_surface_in_symmetry_plane_cannot_be_mirrored` |
| M5 | major (design) | `project/store.py:291-293` | The approval boundary is caller-asserted. Any in-process caller can build `Actor(name="bot", kind="human")` and approve an `ai_agent` revision. The approval record does not store the approver's kind and is not content-addressed. Inside the library this is unavoidable, but nothing in the code enforces that the service/MCP layer must never let an agent choose `Actor`. | The service layer must derive `Actor` from an authenticated session, and MCP tools must never take an actor kind as a parameter. Store `approved_by_kind` and a hash of the revision id in the approval record. Consider a hash-chained or signed approval log. | `verify_model_project.py::test_actor_kind_is_self_asserted_trust_boundary` (pins the current behaviour) |
| m1 | minor | `model/pointer.py:50` | RFC 6901 array indices must be ASCII `%x30-39`, but `str.isdigit` accepts `'١'` (resolves to index 1), and `'²'` raises `ValueError` instead of `KeyError`, which `match()` does not catch. Not a soundness hole, because reads stay inside the declared subtree. | Use `re.fullmatch(r"0\|[1-9][0-9]*", seg)`. | `verify_graph_keys.py::test_array_index_ascii_digits_only` |
| m2 | minor | `model/quantity.py:126` | `kg/m*s` and `m/s/s` are accepted and read left to right (kg·s/m, m/s²). A human reader can take them to mean something else. | Reject a solidus followed by `*` or `/` without parentheses. | `verify_model_units.py::test_ambiguous_solidus_rejected[...]` (2 cases) |
| m3 | minor | `project/store.py:333` | `log.jsonl` is append-only by convention but not tamper-evident. Editing a past `author_kind` goes undetected. | Hash-chain the log lines (each line carries the sha256 of the previous one). | `verify_model_project.py::test_log_is_not_tamper_evident_documented` (pins) |
| m4 | minor | `project/store.py:263` | Any `*.json` file in `revisions/` whose name is not a hash (an editor backup, a sync-conflict copy) makes `revisions()` raise. | Skip non-hash names and report them. | `verify_model_project.py::test_stray_file_in_revisions_breaks_listing_documented` (pins) |
| m5 | minor (docs) | `model/derived.py:62` | Span and area exclude the distance from the centreline to the first section: a tail rooted at y = 0.3 m reports b = 2(y_tip − 0.3). This matches AeroSandbox's default, but the module doc only says "b = k·s_tip". | State the convention explicitly, and provide a tip-to-tip span if reference values ever use it. | `verify_model_geometry.py::test_root_offset_from_centreline_is_excluded_from_span` (characterisation) |
| m6 | minor | `graph/engine.py:697` | The heads ref (used only for staleness *explanations*) is a read-modify-write without a cross-process lock, so concurrent engines can lose each other's heads. Cached results themselves are unaffected. Found by inspection, not tested. | Merge under the project lock, or keep one ref per node. | — |
| m7 | minor | `model/migrations.py:49` | `load_aircraft(str)` treats any string not starting with `{` as a file path. If a service ever forwards user text, this is an arbitrary-file-read footgun. Found by inspection, not tested. | Use separate `load_aircraft_file(Path)` and `load_aircraft_json(str)` functions. | — |

### Fixed in this branch (trivial, separate commits)

| # | Severity | Commit | Defect | Regression test |
|---|---|---|---|---|
| F1 | major | `cc30b22` | `__abstract__` was inherited through `getattr`, so every concrete subclass of an abstract node base skipped all class checks. Such a node could claim `provenance = "human_approved"` or an invalid `type_id`, and the engine crashed with `AttributeError: _units` after running it. | `verify_graph_keys.py::test_concrete_subclass_of_abstract_base_is_validated` |
| F2 | major | `a0d253a` | `Project.approval()` did not check that the approval record's `revision` field matches the requested id. Copying an approval file onto another revision's name made that revision `approved`. | `verify_model_project.py::test_approval_record_bound_to_its_revision` |
| F3 | minor | `ab5a8f1` | Compound-unit quantities skipped the finiteness check and ignored extra keys, so `Quantity("1e308 km*km")` stored `inf`. | `verify_model_units.py::test_generic_quantity_rejects_overflow_and_extra_keys` |
| F4 | minor | `8a84203` | A process node that died without sending a result (e.g. `os._exit(7)`) was reported as an empty `EOFError`, because `poll()` is also true at EOF. It now reports "node process exited with code 7". | `verify_graph_engine.py::test_process_crash_and_exception_are_structured_failures` |

## Checks performed

### 1. Invalidation soundness (graph)

| Check | Reference / oracle | Tolerance | Result |
|---|---|---|---|
| A node can only observe the slices it declared. Each of 5 probe nodes tries `ctx.read` on **every** leaf of the example model. | Expected set = leaves covered by the node's patterns (RFC 6901 prefix semantics) | exact set equality | pass. Nodes get only declared slices, not the full model. |
| No reference to the full model in the node context | data outside the slice is absent from `repr(vars(ctx))` | exact | pass |
| Key changes ⇔ a covered leaf changes (hypothesis, 150 examples over all numeric leaves × 5 nodes) | `covers(pattern, leaf)` | exact | pass |
| Adding or removing subtrees under a wildcard invalidates. Adding or removing elsewhere does not. | derivation | exact | pass |
| Reordering list elements invalidates | pointer keys contain indices | exact | pass |
| Upstream keys propagate transitively; unrelated nodes are unaffected | key definition | exact | pass |
| Settings, seed (`base_seed`, node name), solver version and node version each enter the key. Settings dict order does not. | key definition | exact | pass |
| Distinct classes with the same `type_id` | — | — | **fail → C1** |
| Raw mapping vs validated model | — | — | **fail → M3** |
| RFC 6901 §5 example document, `~01` decode order, invalid indices (`01`, `-`, `+1`, `1e0`, out of range) | RFC 6901 | exact | pass |
| Pointer round trip and self-match for arbitrary keys containing `/ ~ ~0 ~1`, NFC/NFD, astral characters (hypothesis, 300 examples) | RFC 6901 | exact | pass. A literal `*` key cannot be addressed in patterns; this cannot happen in the model because ids are regex-restricted. |
| `ctx.read` with escaped keys; the prefix of an escaped key must not match | RFC 6901 | exact | pass |
| Placeholder injection (`{wing}` = `a/../b`, `*`) | rejected | — | pass |
| Non-ASCII digit indices | — | — | **fail → m1** |

### 2. Canonical JSON and hashing

| Check | Reference | Result |
|---|---|---|
| `json.loads(canonical_json(x))` re-hashes identically (hypothesis, 400 nested docs incl. 70-bit ints, subnormals) | identity | pass |
| Dict insertion order independence | identity | pass |
| `-0.0` → `0.0`; NaN/±inf rejected (`ValueError`); non-str keys and sets rejected (`TypeError`) | conventions in `canonical.py` | pass |
| Shortest round-trip float repr (0.1, 1/3, 5e-324, 1.797…e308, 1e16) | IEEE 754 round trip | pass |
| Same hash in fresh interpreters with `PYTHONHASHSEED` = 0, 1, 12345, with reversed key order and non-ASCII text | in-process hash | pass |
| `"5.5 m"`, `5.5`, `{"value":5.5,"unit":"m"}`, `"550 cm"` give an identical model hash | exact unit conversion | pass |
| NFC `é` vs NFD `é` hash differently | — | observation, not a defect: free text only; ids are ASCII |

Cross-platform: the hash depends only on Python's `float.__repr__` (shortest round-trip, platform-independent), on sorted keys and on UTF-8. Lone surrogates raise `UnicodeEncodeError`, a `ValueError` subclass. A second OS was not tested.

### 3. Units

| Check | Reference | Tolerance (justification) | Result |
|---|---|---|---|
| 37 factors vs exact rational derivations from the defining values (ft, in, mi, nmi, lb, g_n, hp = 550 ft·lbf/s, gal = 231 in³, °R = 5/9 K, W·h = 3600 J) | `fractions.Fraction` | rel 1e-15 (≤ 5 rounded float ops) | pass |
| 18 factors vs NIST SP 811 App. B.9 printed values (knot 5.144444E-01, lb 4.535924E-01, lbf 4.448222E+00, slug 1.459390E+01, lbf/ft² 4.788026E+01, psi 6.894757E+03, hp 7.456999E+02, gal 3.785412E-03, ° 1.745329E-02, °R 5.555556E-01, lb/h 1.259979E-04, lb/(hp·h) 1.689659E-07; exact: ft, in, mi, nmi, ft/min 5.08E-03, W·h 3.6E+03). Pages B.8/B.9 read 2026-12-10 at nist.gov. | NIST SP 811 [NIST-SP811] | rel 5e-7 (half a unit in the 7th digit) | pass |
| Compound expression algebra `a^p*b^q*…` (hypothesis, 300 examples over 12 atoms, powers −3…3) | rational factor and summed exponent vectors | rel 1e-14 | pass |
| Quotients and parentheses (`lbf*s^2/ft` = slug, `kg/(N*s)`, `lb/(lbf*h)`, `rad/(rad/s)`, `slug*ft^2`) | exact | rel 1e-15 | pass |
| Angle as its own dimension: deg ↛ ratio, % ↛ angle, Hz ↛ rad/s, `1/deg` = 180/π rad⁻¹, rpm = 2π/60 rad/s | definition | rel 1e-15 | pass |
| Rejection: unknown or malformed units (13), wrong dimension, NaN/inf/overflow, bool or string values, extra keys, thousands separators, degC/°F | — | — | pass (after F3) |
| Round trip value → SI → value for every unit symbol (hypothesis, 300) | identity | rel 1e-15 | pass |
| Ambiguous solidus | — | — | **fail → m2** |

### 4. Geometry-derived quantities

| Check | Oracle | Tolerance | Result |
|---|---|---|---|
| Trapezoid S, c̄, ȳ_MAC, x̄_LE, AR, η (hypothesis 200: c_r 0.2–10, λ 0.05–2, s 0.5–40, Λ −1…1.2 rad, offsets) | closed forms derived in the test | rel 1e-12 | pass |
| Cranked planar wings, 2–6 sections, random sweep and taper (hypothesis 200) | shoelace outline area; 3-point Gauss–Legendre per panel for ∫c, ∫c², ∫c·x, ∫c·y | rel 1e-11 | pass |
| Two-panel MAC = Σ S_i c̄_i / Σ S_i | additivity | rel 1e-12 | pass |
| Inscribed elliptic planform, n = 3, 10, 57, 400; θ_tip = 0.6, 1.2, 0.95·π/2 | exact fan-of-triangles area S = c0 b[(n/2) sin(θ_tip/n) + ½ sin θ_tip cos θ_tip] (no truncation error) | rel 1e-12 | pass |
| 30° dihedral: b = 2L along the y–z trace; MAC point on the LE line at the chord-weighted station; z up | derivation | rel 1e-12 | pass |
| Vertical tail (`symmetric=false`): span = height, z̄_MAC | trapezoid formula in z | rel 1e-12 | pass |
| Port-side sections rejected for symmetric surfaces (y right) | conventions.md | — | pass |
| Symmetric surface lying in the symmetry plane | — | — | **fail → M4** |
| Box and elliptic frustum volume (hypothesis 200, centre offsets) | L[w0h0 + (w0Δh + h0Δw)/2 + ΔwΔh/3] | rel 1e-12 | pass |
| Cone π D² L/12, offset cylinder | closed form | rel 1e-13 | pass |
| Superellipse section factor, n = 1, 1.5, 2, 2.5, 4, 10 | polar integral ½∮r² dθ, periodic trapezoid with 20 000 points | rel 1e-6 | pass |

### 5. Revision store

| Check | Result |
|---|---|
| Revision id = sha256(canonical stored doc); `model_hash` = sha256(model) | pass |
| Tampering with model, author_kind, parent or a float in the last ulp is detected by `revision`, `model` and `model_dict` | pass |
| Revision file copied under another id is detected | pass |
| Path traversal through revision ids (7 forms × 6 APIs), result keys and ref names (8 forms) is rejected, with no files written | pass |
| `ai_agent` actor approving, or `commit(approve=True)` by an agent, is refused; status stays draft | pass |
| Self-asserted `Actor(kind="human")` | **M5** (design) |
| Approval file copied onto another revision | fail before F2, pass after |
| CAS race: 8 spawned processes commit concurrently (barrier) with the same parent → exactly 1 winner, 7 `HeadConflictError`, head parent correct. Ran 5 more times: all pass. | pass |
| 4 processes × 5 commits with `parent="head"` → 21-revision linear history, no lost update, every log line parses, 21 `revision_created` and 21 `head_moved` events | pass |
| `atomic_write` failing at `os.replace` leaves the old file and no temp file; a failed CAS leaves `project.json` byte-identical | pass |
| Log tamper evidence | **m3** |
| Stray file in `revisions/` | **m4** |

### 6. Engine execution

| Check | Result |
|---|---|
| Failure → descendants `blocked` (with `blocked_by`), unrelated nodes still cached. `result()` and `status()` never return the previous model's value. Returning to the old model reuses everything. | pass |
| Non-finite output → `failed`, no outputs | pass |
| Failure records are retried and never served from cache | pass |
| Process node with 1 s timeout (sleeps 120 s): `failed`/`TimeoutError`, downstream `blocked`, child process gone. Measured test time 1.06 s; bound fixed at < 15 s. | pass |
| Cancel after 1.5 s: running process node and pending downstream `cancelled`, child killed, nothing stored. Measured 1.57 s. | pass |
| Process crash (`os._exit(7)`) and exception (`KeyError`, traceback preserved) are structured failures | pass after F4 |
| A process node reads the same slice as a thread node | pass |
| 32 nodes with max_workers = 1, 3, 8 give identical outputs; 16 seeded nodes give 16 distinct values; derived values are exact | pass |
| `targets` runs only ancestors | pass |
| Persistence: a new `Project` and `Engine` on the same directory → all `cached` with identical outputs; staleness reason names `/mass/items/pilot/mass` | pass |
| A tampered result file raises `CorruptResultError` and is never served | pass |
| Self-loop, 3-cycle (cycle path reported), unknown upstream, duplicate or invalid node names | pass |
| Record integrity against node mutation | **M1** |
| Shared upstream outputs | **M2** |

Not tested: Windows locking (`fcntl` is absent there, so only the in-process lock applies, as `fsutil.py` documents); NFS; uncooperative *thread* nodes after timeout. graph.md says thread nodes are cancelled cooperatively, so such a thread keeps running after the node is marked failed.

## Recommended statuses

| Module | Status | Condition |
|---|---|---|
| `model.units` / `model.quantity` | **numerically verified** | m2 open (minor) |
| `model.derived` (planform, body volume) | **numerically verified** | Formulas correct; m5 is documentation only |
| `model.aircraft` (canonical model validation) | **implemented** | M4 must be fixed first |
| `model.canonical`, `model.pointer` | **numerically verified** | m1 open (minor) |
| `project` (revision and result store) | **implemented** | Integrity, CAS and traversal verified. M5 needs service-layer enforcement before AI agents get write access. |
| `graph` (engine) | **implemented** — not verified | C1, M1, M2 and M3 must be fixed before cached results can be trusted |

## Resolution (implementer, PR #18 fix round)

All open findings fixed; every former strict-xfail test now passes without the marker
(`uv run pytest -q`: 301 passed).

| # | Fix | Commit |
|---|---|---|
| C1 | `impl` (module.qualname + source/schema hash) in the cache key; duplicate `type_id` from a different class → `GraphError` | see `graph: key node implementations…` |
| M1, M2 | deep-copied read slices and upstream outputs per context; input hash taken before run | same |
| M3 | mappings validated via `load_aircraft` at the engine boundary (`model_loader=None` opt-out used by the raw-document key-mechanics tests) | same |
| m6 | heads ref merged under thread lock + `flock` (`update_ref`) | same |
| M4, m1, m2, m5, m7 | self-mirrored surfaces rejected; ASCII-only indices; ambiguous solidus rejected; span convention documented; `load_aircraft` / `_json` / `_file` split | `model: reject self-mirrored surfaces…` |
| M5, m3, m4 | `HumanApprovalCapability` required for approval (records store kind/session); hash-chained log with `log.head`; stray revision files skipped and reported. The pinned tests now assert the fixed behaviour. | `project: capability-gated approval…` |

## Re-check of fix round

Reviewer: independent verification agent (not the implementer). PR #18 at merge `9f73d74`
(fix commits `f4b814f`, `934b878`, `b2ed65f`). Date 2026-12-10. Environment: macOS 27.2.1
arm64, CPython 3.13.7, pydantic 2.14.4. New suite: `tests/verify_recheck_fixes.py` (plus a
spawn-safe stress helper in `tests/_verify_graph_nodes.py`).

Result (copied from `uv run pytest -q tests/verify_*.py`): **194 passed, 6 xfailed**.
`tests/verify_recheck_fixes.py` alone: **11 passed, 6 xfailed**. `scripts/check.sh --fast`:
**362 passed, 6 xfailed; "All checks passed."** Every xfail is `strict=True` and is an open
defect listed below.

### Edits the implementer made to the reviewer's tests

| File / test | Edit | Assessment |
|---|---|---|
| 8 strict xfail markers (C1, M1, M2, M3, M4, m1, m2 ×2) | marker removed, body unchanged | **OK.** The assertions are the original ones and now pass. |
| `verify_graph_keys.py::test_key_changes_iff_a_covered_leaf_changes`, `::test_structural_change_under_wildcard_invalidates` | `Engine(..., model_loader=None)` | **OK, justified.** I removed the opt-out and re-ran: both fail inside `load_aircraft`, because hypothesis perturbations and the copied `canard` are not valid aircraft (for example, the duplicate control-surface id `elevator`). The tests check key mechanics on canonical documents (`CANON` is already a validated dump), so the opt-out does not weaken them. M3 itself is still covered by the unchanged `test_same_aircraft_as_dict_or_model_gives_same_keys_and_si_values`, which uses the default loader. |
| `verify_graph_keys.py::test_ctx_read_with_escaped_keys_in_declared_subtree` | `model_loader=None` | **OK.** The test uses a generic, non-aircraft document by design. |
| `verify_model_project.py::test_actor_kind_is_self_asserted_trust_boundary` | the pinned behaviour (Actor approves) is now asserted refused, plus a capability flow and a subprocess check that minting fails in agent context | **OK, stronger.** The original test pinned the defect so that a fix would show up. |
| `verify_model_project.py::test_approval_record_bound_to_its_revision` | `approve=True` → `approve=mint_human_approval_capability(...)` | **OK.** API change only, and the copy-attack assertion is unchanged. |
| `verify_model_project.py::test_log_is_not_tamper_evident_documented` | now asserts `LogIntegrityError` on an edited line | **OK** (the pin was converted to the fix). The test name is now misleading, which is cosmetic. |
| `verify_model_project.py::test_stray_file_in_revisions_breaks_listing_documented` | now asserts the file is skipped and reported | **OK** (same reasoning; the name is stale). |

No test was weakened. No tolerance changed.

### Verdict per original defect

| # | Verdict | Evidence (this re-check) | Recommended status |
|---|---|---|---|
| C1 | **Fixed for the reported case; residual open (major).** Distinct named classes, the same qualname in different modules (rejected with `GraphError`), and class-body edits are all keyed correctly. Still served stale or foreign results: (a) **factory-made classes** (`def make(k): class N…`) share `module.qualname` and source, closure values are not hashed, the duplicate check (keyed on qualname) passes, and the second class received the first's cached `1.0` instead of `2.0`. (b) `type()`-built classes that differ only in `run` collide, because callables are excluded from the fallback hash. (c) Replacing `run` after class creation keeps the old hash and serves the old result. (d) Edits to helper modules or non-`AnalysisNode` mixins are not hashed. This is documented and still requires a `version` bump. (e) Process nodes use `spawn` and re-import from disk, so a source edit made after the parent imported the class runs new code under the old key (by inspection). The docs claimed "stale code can never serve cached results". Corrected in this branch to list (a)–(d). | `test_factory_made_classes_…` (xfail), `test_type_built_classes_…` (xfail), `test_monkeypatched_run_…` (xfail); `test_same_qualname_in_different_modules_…`, `test_class_body_edit_changes_key` (pass) | graph: **implemented**, not "numerically verified", until (a) is fixed. Suggested fix: hash `run`'s and every own function's `__code__` (co_code, co_consts recursively) plus closure-cell values (canonical JSON, else reject), computed when the graph is built; or reject `<locals>` classes. |
| M1 | **Fixed.** Read slices are deep-copied and `input_hash` is computed before the run. **New, same class (fixed here):** `ctx.settings` was a *shallow* copy of `graph.settings`. A node appending to a nested setting changed the graph's settings for every later run, giving a new key and read patterns derived from the old settings. Fixed in `node.py` (deep copy) with a regression test. | `test_node_cannot_mutate_graph_settings` (fails before the fix, passes after) | closed |
| M2 | **Fixed.** `model_copy(deep=True)` isolates nested containers too. Producer outputs are re-validated from JSON (`_validate_outputs`), so a producer keeps no alias. Process nodes get pickled copies. | `test_nested_upstream_containers_are_isolated` (pass) | closed |
| M3 | **Fixed for mappings; residual (minor).** `model_loader=None` is a library-level opt-out. No service layer exists yet (no HTTP or MCP module in `python/aeroforge`), and `Engine.for_project` does not set it, so it is not reachable from a service today. Future services must never forward caller kwargs to `Engine`. Residual: `BaseModel` inputs are dumped without validation, so `Aircraft.model_construct(**raw)` still delivers `"80 kg"` to nodes (the node failed with a unit error). | `test_unvalidated_model_instance_cannot_reach_nodes` (xfail) | open-minor. Fix: re-validate `Aircraft` dumps through `model_loader`. |
| M4 | **Fixed for the reported case; residual fixed here.** Only surfaces with *all* sections at y = 0 were rejected. A symmetric wing with one in-plane panel, LE (0,0,0)→(0,0,1)→(0,2,1) with c = 1, reported S = 6 m² instead of the physical 5 m². Now rejected (any two consecutive sections at y = 0). Remaining by design: near-zero offsets (y = 1e-9) are accepted, because no tolerance separates a fin from a narrow twin-fin pair. | `test_symmetric_surface_with_an_in_plane_segment_is_rejected` (fails before, passes after) | closed |
| M5 | **Partially fixed (major, design, open).** Closed: self-asserted `Actor`, direct construction, pickling, minting in agent context, `object.__new__` and subclass forgeries in an agent process, and a capability minted before `fork` and used after the child enters agent context. All of these are refused, and records now store kind and session. **Not protected:** (1) **a hand-written `approvals/<rev>.json` is honoured**. `status()` does not cross-check the `revision_approved` event and `approval_sha256` in the log, so any agent with project file-write access approves without a capability. (2) Agent context is a module flag plus an env variable that in-process code can clear; after that it mints normally (pinned as a characterisation). `importlib.reload` with the env set to `0` also works. (3) In a human-facing process, `object.__new__` forgery satisfies `isinstance`, so minting is the only gate (documented as out of scope). Docs claimed "irreversibly" and "AI tools can never obtain one". Corrected in this branch. | `test_approval_file_written_directly_is_not_honoured` (xfail); `test_forged_capability_refused_in_agent_context[*]`, `test_capability_minted_before_fork_…`, `test_agent_context_is_not_irreversible_in_process` (pass) | open (design). Minimum: require a matching verified log event for `approved`. Real fix: an HMAC key held only by the human-facing service, or OS permissions on `approvals/`. |
| m1 | Fixed (`is_index`; no `isdigit` left in `model/`, `graph/`, `project/`). | original test passes | closed |
| m2 | Fixed. `kg/(m*s)`, `m/(s/s)`, `(kg/m)*s` accepted; `kg / m * s`, `N*m/rad/s` rejected. | original tests pass | closed |
| m3 | **Fixed with limits; new robustness defect (major).** Edits are detected. Not detected: tail truncation *plus* a `log.head` rewrite (5 of 7 events left, `verify_log()` passes), deleting both files (passes with 0 events), and any full recomputation, because the hashes are unkeyed. These limits are now documented. **New:** a crash between `append_line` and the `log.head` update leaves the head stale. The next `_log` chains onto the stale head, so the chain forks permanently: `events()` raises `LogIntegrityError` forever while commits keep succeeding. | `test_log_tail_truncation_detected_unless_head_also_rewritten` (characterisation, pass); `test_crash_between_append_and_head_update_does_not_brick_the_log` (xfail) | open-major (robustness). Fix: `_log` should verify head == sha(last line) and refuse (or record an explicit `log_repaired` event) instead of writing onto a broken chain. |
| m4 | Fixed (`stray_revision_files`). | original test passes | closed |
| m5 | Fixed (docs). | — | closed |
| m6 | **Fixed.** Stress test: 8 spawned processes × 60 `update_ref` calls → 480/480 entries. A control with the old unlocked read-modify-write lost 401 of 480. Engine-level: 8 processes × 15 `Engine.run` on one persistent store → every node name present in heads. | `test_heads_ref_survives_concurrent_engines_in_many_processes` (pass) | closed |
| m7 | Fixed (`load_aircraft` takes a mapping only; `load_aircraft_json` and `load_aircraft_file(Path)` are separate). | inspection; no remaining `str` callers | closed |

### Fixed in this branch (trivial, separate commits)

| Defect | Fix | Regression test |
|---|---|---|
| `ctx.settings` shallow copy (M1 class) | `copy.deepcopy` in `NodeContext` | `test_node_cannot_mutate_graph_settings` |
| In-plane panel on a symmetric surface counted twice (M4 residual) | reject two consecutive sections at y = 0 | `test_symmetric_surface_with_an_in_plane_segment_is_rejected` |
| Docs overclaimed (C1 "can never", M5 "irreversibly / never obtain", log "detects removed") | stated the limits in `docs/modules/graph.md` and `authority.py` | — |

### Recommended module statuses

`aeroforge.model`: **implemented**. It could become numerically verified after this round, because its open items are closed. `aeroforge.graph`: **implemented**. C1 residual (a) is a cache-soundness hole. `aeroforge.project`: **implemented**, because M5 (file-written approvals) and the log-crash defect are open. Do not label approvals as a security boundary until M5 is closed.

## Resolution of the re-check (implementer, fix round 2)

Branch `feat/model-graph`. Commits: `018bebc` (graph), `223d5cc` (project), the notices
regeneration, and the docs commit. Threat model for approvals: the approval-integrity threat model summarized above (`docs/modules/graph.md`).
Environment: macOS arm64, CPython 3.13.7.

Results (copied from test output): `uv run pytest -q`: **405 passed**, 0 xfailed.
`tests/verify_*.py`: **200 passed**. `tests/verify_recheck_fixes.py`: **17 passed**; all 6
former strict xfails pass with the marker removed and their bodies unchanged. New suites:
`tests/test_graph_key3.py` (13) and `tests/test_project_log_recovery.py` (24).
`scripts/check.sh` (full, at `4aa2b75`) passed: cargo fmt, clippy and test; ruff "All checks passed!"; pytest "405 passed"; cargo deny; Python licences; notices "up to date (69 crates, 17 Python packages)"; pip-audit "No known vulnerabilities found"; final line "All checks passed.". The Rust `ignored` tests in that run are pre-existing core defects (e.g. D6, `core-verification.md`) and are not part of this branch's scope.

### Open items after this round

| # | Status | Fix | Regression tests |
|---|---|---|---|
| C1 (a)–(c) | **fixed** | Key schema `aeroforge.graph.key/3`. `implementation_identity()` is recomputed whenever keys are computed. It covers methods resolved across the MRO up to `AnalysisNode` (mixins included), hashed by canonical code-object digest (bytecode, constants and nested code recursively, names, flags, exception table) plus defaults, kw-defaults and closure-cell values. It also covers framework attributes, immutable class data, the `produces`/`settings_model` schemas, and the source of each defining module as loaded. A value that cannot be canonicalised makes the node **uncacheable**: it always runs under a one-off nonce key, and its record carries `uncacheable`. | the 3 former xfails; `test_graph_key3.py` (defaults, nested-code constants, closure functions, mixins, monkeypatch explanation, `super()`, hash-seed independence in fresh interpreters, module digest, uncacheable closure and default) |
| C1 (d) | **narrowed, documented** | Mixins and same-module helpers and constants are now covered (module digest). Still requires a `version` bump: code in *other* modules reached by attribute access, mutable class-level state, and solver internals. | `test_module_level_constants_and_helpers_are_covered_by_the_module_digest`, `test_mixin_methods_outside_the_framework_hierarchy_enter_the_key` |
| C1 (e) | **fixed** | A spawned process node recomputes its identity after re-importing and refuses to run if it differs from the key's. The module digest describes the source as loaded, not the current file. | `test_spawned_child_refuses_code_that_differs_from_the_key` |
| Log crash (major) | **fixed** | Write-ahead order (event fsynced before `log.head` and before the effect). Recovery on open, read and write under the lock: roll `head` forward for a complete chained tail; truncate an unterminated, unparsable tail (verified first); both recorded as `log_recovered`. All other damage makes writes fail closed, with `recover_log()`/`reseal_log()` and `python -m aeroforge.project {verify-log,recover-log,reseal-log}` for recovery. | former xfail; `test_project_log_recovery.py`: a crash before the append, a torn append (3 cut points), an unterminated complete line, a crash between append and head (via open and via the next writer), between event and revision file, between `head_moved` and `project.json`, and between the approval event and the approval file; fail-closed checks; non-chaining tails not truncated; reseal; CLI; read-only verification |
| M5 | **fixed within threat model** | Approvals are valid only with a matching `revision_approved` entry (carrying the full record) in the verified log; hand-written, copied or edited files raise `ApprovalIntegrityError`. `log_event()` refuses store-reserved events. Agent context is latched (env clearing, module flag and reload no longer leave it). Refusals are logged. Out of scope and documented: code running as the owner (can reset the private latch, rebuild the unkeyed chain). Deployment with a separate OS user is documented in `docs/modules/graph.md`. | former xfail; `test_hand_written_approval_…`, `test_edited_approval_record_…`, `test_legacy_approval_entries_still_verify`, `test_refused_approvals_are_recorded`, `test_reserved_events_cannot_be_forged_…`; `test_agent_context_is_not_irreversible_in_process` (updated, see below) |
| M3 residual | **fixed** | `BaseModel` inputs are dumped and re-validated through their own class (`"80 kg"` → 80.0; invalid values are rejected). | former xfail; `test_model_construct_instance_is_revalidated_or_rejected` |
| m3 | **mitigated, documented** | Every revision file needs a `revision_created` event (or adoption by a reseal), so truncation with a `log.head` rewrite, or deleting both files, is detected whenever it removes such an event. Still undetected: dropping trailing non-revision events with a head rewrite; deleting the log of a project without revisions; any rebuild of the unkeyed chain by code running as the owner (out of scope of the threat model). | `test_log_tail_truncation_detected_unless_head_also_rewritten` (updated) |

### Edits to the reviewer's tests in this round

| Test | Edit | Why |
|---|---|---|
| 6 strict xfails in `verify_recheck_fixes.py` | marker removed, body unchanged | fixed |
| `verify_recheck_fixes.py::test_agent_context_is_not_irreversible_in_process` | It pinned that clearing the env variable and the module flag re-enables minting. It now asserts refusal, asserts that reload keeps the latch (separate interpreter: reload replaces the capability class), and pins the remaining bypass (`object.__setattr__` on the private latch). | The pinned weakness was closed. Strengthened. |
| `verify_recheck_fixes.py::test_log_tail_truncation_detected_unless_head_also_rewritten` | Two cases it pinned as undetected are now asserted detected; it pins what remains undetected. | m3 mitigation. Strengthened. |
| `verify_graph_engine.py::test_failure_record_is_retried_not_cached` | The call counter moved from a closure list to a class attribute; assertions unchanged. | A closure over mutable state now enters the key (by design: closure values are hashed), so the old form got a new key on every run. Class-level mutable state is runtime state, not identity. |

### Recommended statuses after this round

`aeroforge.graph`: C1 is closed for the reported cases. The remaining limits are documented
and need a `version` bump. Ready for an independent re-check towards **numerically
verified**. `aeroforge.project`: M5 is closed within the approval-integrity threat model, and the log is
crash-consistent and fails closed. Approvals may be described as a boundary against
API, MCP and file-level actors, **not** against code running as the owner. The Windows
`msvcrt` lock path has not been tested (no Windows runner). (Update 2026-12-13: it has since
passed on Windows x64 and arm64, [run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476); see the status section below.)

## Re-check round 3 (fix round 2)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-fixes2`,
based on `feat/model-graph` at `eee930b` (PR #18). Date 2026-12-10. Environment: macOS 27.2
arm64, CPython 3.13.7, pydantic 2.14.4, numpy 2.5.5. New suites:
`tests/verify_recheck2_keys.py` (C1, M3), `tests/verify_recheck2_crash.py` and the helper
`tests/_verify_recheck2_crash.py` (crash consistency), `tests/verify_recheck2_approvals.py`
(M5 under the approval-integrity threat model). No implementation file was changed in this round.

Result (copied from `uv run pytest -q tests/verify_recheck2_*.py`): **86 passed, 18 xfailed**.
Every xfail is `strict=True` and stands for a defect below. Each defect also has a passing
"pinned" characterisation test that asserts the current wrong behaviour exactly, so that a fix,
or a new failure mode hiding behind the xfail, shows up. Full gate: see the end of this section.

### Expectations (fixed in writing before each check)

The expectations are stated in each suite's module docstring (K1–K5 and M1 in `…_keys.py`,
E1–E7 in `…_crash.py`, A1–A7 in `…_approvals.py`). They are paraphrased here.
* **C1.** Two classes that behave differently never share a key, unless `graph.md` lists the
  route under "still not covered — bump `version`" (K1). A change made after a result was
  stored is never served that result, with the same proviso (K2). Keys do not depend on
  process or `PYTHONHASHSEED` (K3). `KEY_SCHEMA` enters every key (K4).
  `compute_inputs` for a 32-node graph takes less than 50 ms (K5). Measured 3.4 ms; the bound
  is about 15 times that, a regression guard and not a benchmark.
* **Crash consistency.** These hold after a crash at any write step: the project opens (E1).
  A crash never causes damage that needs a human (E2). No effect is visible without its
  event (E3). No fully written event is lost (E4). No valid line is truncated, and reseal
  keeps what its documented rule keeps (E5). Removed bytes are recorded (E6). The store is
  writable again (E7). All checks are exact.
* **M5.** No `log_event` name or payload approves (A1). Approval files that are written,
  copied or symlinked are rejected (A2). Copied or replayed log entries are not adopted and
  do not approve (A3), per the threat model: "any other damage makes every write fail closed".
  Reordering is detected (A4). Reseal is refused in agent context (A5). Capabilities cannot
  be pickled or copied (A6). Every refused approval attempt is logged (A7).
* **M3.** Whatever route built the input, nodes see only canonical SI values (M1).

### C1 bypass table

Method: two factory-made classes with identical source and the same `module.qualname`,
differing only in the value the route carries (1.0 vs 2.0), run on one store. "Handled" means
the keys differ and the second class ran. A route that changes after storing was also tried.

| Route | Verdict | Evidence |
|---|---|---|
| `functools.partial` (class attribute) | **handled** | `test_handled_routes_never_share_results[partial]` |
| `staticmethod` / `classmethod` | **handled** | `[static]`, `[classmethod]` |
| `property` | **handled** | `[property]` |
| `__call__` (method) | **handled** | `[dunder_call]` |
| lambda in class body | **handled** | `[lambda]` |
| instance attributes set in `__init__` | **handled** (the engine calls `node()` with no arguments; `__init__` is hashed) | `[instance_attr]` |
| generator methods | **handled** | `[generator]` |
| C builtins (`math.sin` vs `math.cos`) | **handled** (qualified name) | `[builtin]` |
| nested classes in the class body | **handled** | `[nested_class]` |
| closures over mutable objects mutated after definition | **handled** (current value hashed) | `test_mutating_a_closed_over_container_changes_the_key` |
| frozensets/sets/dicts in closures, defaults and constants | **handled**, deterministic | `[frozenset]`, K3 |
| immutable class attribute rebound after definition | **handled** | `test_rebinding_an_immutable_class_attribute_changes_the_key` |
| `importlib.reload` after editing the source | **handled** | `test_reload_after_editing_the_source_reruns` |
| source edited on disk, not reloaded | **handled** in process (key keeps the loaded identity). In a spawned child: refused, which the existing `test_spawned_child_refuses_…` shows. | `test_editing_the_source_without_reload_keeps_the_loaded_identity` |
| global read by `run`, other module | **documented** (bump `version`) | — |
| mutable class attribute (list/dict) *mutated or rebound after definition* | **documented** ("mutable class-level state") | `test_mutable_class_state_is_documented_as_not_covered` |
| global read by `run`, same module, **rebound or mutated at run time** | **documented, imprecisely**: graph.md says the digest "covers module-level constants" and that a global is covered "only through its own module's source". A configuration dict mutated at run time is served stale results. Docs fix requested (O4). | `test_runtime_changes_to_module_globals_are_not_seen` |
| list / dict class attribute in a **factory** | **hole → R1** | `test_factory_classes_differing_in_class_level_objects_never_share_results[list_attr, dict_attr]` |
| callable object (`__call__` instance) as class attribute | **hole → R1** | `[callable_object]` |
| custom descriptor | **hole → R1** | `[descriptor]` |
| `functools.cached_property` / `lru_cache` methods | **hole → R1**. The method's code is never hashed, so replacing a `cached_property` after a run is also served the old result. | `[cached_property]`, `[lru_cache]`, `test_replacing_a_cached_property_is_not_served_the_old_result` |
| metaclass attributes | **hole → R1**. The metaclass is outside `cls.__mro__`. | `[metaclass]` |
| numpy ufunc (C-extension callable that is not a builtin function) | **hole → R1** | `[ufunc]` |
| nodes defined in `__main__` of a notebook, `python -c` or `exec` | **hole → R2**. No `.py` file means no module digest, so redefining a helper or a constant is served the stale result. | `test_notebook_helpers_and_constants_enter_the_key` |
| mixin/base module edited on disk between its import and a subclass's creation | **hole → R3** | `test_mixin_digest_describes_the_code_that_ran` |

**Determinism (K3): pass.** A module with frozensets in code constants, sets and dicts in
closure values and defaults, and mixed-type set elements was run in fresh interpreters with
`PYTHONHASHSEED` = 0, 1, 2, 12345 and `random`. All five gave identical identities and keys,
and both nodes stayed cacheable.

**False-invalidation cost (K5): acceptable.** `compute_inputs` on 32 nodes took 3.4 ms, and
`implementation_identity` takes 0.08 ms per class. Module sources are read once per module
load. Costs that are accepted and documented: editing any line of a module (comments and
docstrings included) re-runs every node defined there, and a Python minor upgrade re-runs
everything. A closure or default holding any non-plain object makes the node uncacheable,
even a frozen pydantic instance, a frozen dataclass or a numpy array, so it always runs
(`test_false_invalidation_values_that_make_a_node_uncacheable`). Observation O3: every run of
an uncacheable node persists one record under a one-off key that is never read again, so a
project's `results/` grows without bound (`test_uncacheable_results_accumulate_in_a_persistent_store`).

**KEY_SCHEMA (K4): pass.** The schema string is in the key document and the key is its
SHA-256. Patching `KEY_SCHEMA` to `/2` changes the key. A `/2`-shaped previous record is
explained as `implementation` and the node re-runs.

### Crash-injection results

The harness wraps the four write primitives the store calls (`append_line`, `atomic_write`,
`write_once`, `truncate_file`). At step *i* it crashes in one of four ways: *before* the step;
*after* it (completed and fsynced); with a *torn* line (half the bytes, `append_line` only); or
with a complete line missing only its newline (*nonl*). Every combination was run twice:
in-process (an exception) and in a spawned interpreter that calls `os._exit(0)` at the step.
The two modes flagged exactly the same crash points
(`test_repair_crash_windows_with_os_exit_match_in_process`). Total: 102 crash points × 2 modes = 204 runs.

| Operation (precondition) | Crash points | Result |
|---|---|---|
| `commit` (ai_agent, head update) | 16 | **E1–E7 hold** |
| `commit(approve=capability)` | 24 | **E1–E7 hold** |
| `approve` | 8 | **E1–E7 hold** |
| `log_event` | 6 | **E1–E7 hold** |
| `recover_log` (line appended, head not moved) | 8 | **E1–E7 hold** |
| `recover_log` (complete line without newline) | 8 | **E1–E7 hold** (the raw `b"\n"` write inside `_recover_log` is not injectable; untested) |
| `recover_log` (torn tail) | 8 | **E6 violated at 3 points → R6.** Crash after `truncate_file`, or before or during the `log_recovered` append: the torn bytes are gone and nothing records them. |
| `reseal_log` (edited middle line) | 12 | **E5 violated at 5 points → R6.** The log is rewritten before `log_resealed` is appended. After a crash, the dropped events are referenced by no event (the archive file exists but is orphaned). If the crash comes after the log rewrite but before the `log.head` rewrite, the human's retry drops one more, **valid** line (`head_moved`), after which `project.json` names a head that no event moved to. |
| `reseal_log` (two lines beyond `log.head`) | 12 | **E5 violated at 5 points → R6.** After the crash the log verifies clean and the two dropped events have vanished without a record. |

Every expectation in the docs held for ordinary operations: write-ahead order, roll-forward,
torn-tail truncation, fail-closed on damage, the read-only fallback, and E4 (no fully written
event was ever lost). Recovery never truncated a chained line (E5) outside reseal.

**Concurrency: pass.** For each of three crash states (head behind, torn tail,
unterminated line), 6 spawned processes opened the project behind a barrier and each committed
once. Exactly one `log_recovered` event appeared, all pre-crash lines and all 6 commits were
present, and the log verified.

**fsync: pass.** `append_line` fsyncs the file, and the directory when it creates the file;
`atomic_write` fsyncs the temporary file and the directory; `truncate_file` fsyncs
(`test_durability_calls`). Not checked: the parent directory of a newly created project root
(a crash there loses the whole new project, which is consistent). `atomic_write` leaves
`.<name>.*.tmp` files behind after an `os._exit` between `mkstemp` and `replace`. They are
harmless, and those in `revisions/` are listed by `stray_revision_files()`. Windows
`msvcrt` locking: not exercised, as stated.

### M5 attack results (threat-model scope)

| Attack | Result |
|---|---|
| `log_event` with 11 name variants: case, leading/trailing space, `\n`, NUL, zero-width space, Cyrillic `а`, fullwidth `ｒ`, U+2010 hyphen, combining accent. Each carried a correct `approval` record and `approval_sha256`. | **Refused as approvals.** Each is stored verbatim, never normalised, and the revision stays draft. O1: names are not restricted, so a log viewer can be shown a look-alike `revision_approved`. |
| `event=` keyword collision, `prev=`, nested `{"event": "revision_approved", …}` payloads | **Refused** or harmless |
| `str` subclass with a different `__hash__` passed as the event name | **Bypasses `RESERVED_EVENTS` and approves** (O2). This needs in-process code, which is out of scope of the threat model (such code can mint a capability anyway). One-line hardening: `type(event) is str`. |
| Hand-written approval file; copied revision + approval files; approval renamed onto another revision; symlinked approval | **Rejected** (`ApprovalIntegrityError`, or `LogIntegrityError` through the m3 cross-check) |
| **Copying a revision and its `revision_created` / `revision_approved` lines from project A (approved there by a human) into project B.** The attack uses only text edits: set `prev` to B's readable `log.head`, append one line at a time, and let any open run recovery. | **Revision becomes `approved` in B with no damage reported → R5.** Each appended line is adopted as a crash leftover (`roll_head_forward`). |
| Appending a forged store-only event (`log_resealed` "by ana") the same way | **Adopted as genuine → R5** |
| Two lines appended at once; reordering two entries | **Detected.** Writes fail closed. |
| `recover-log` CLI in agent context | Runs. It only repairs crash leftovers and refuses a broken chain. |
| `reseal_log` in agent context with a capability minted *before* entering it | **Refused**, no archive written |
| Pickling a capability (protocols 0–5, `ForkingPickler`); `copy`/`deepcopy`; attribute assignment | **Refused** (copies return the same object) |
| Refusals in `approve()` (non-capability, agent context) | **Logged** |
| Refusals in `commit(approve=…)` (non-capability; `ai_agent` author with a real capability) | **Not logged → R7** |

### Regressions

* Tests the implementer edited in fix round 2 (diff `33c8888..eee930b`):
  * Six strict-xfail markers were removed with the bodies unchanged. **OK.**
  * `test_agent_context_is_not_irreversible_in_process` now asserts refusal, the reload
    latch, and the remaining private-latch bypass. **OK, stronger.** It still assigns the
    removed `auth._agent_context` flag; that is dead but harmless.
  * `test_log_tail_truncation_detected_unless_head_also_rewritten` now asserts the m3
    detection and pins what stays undetected. **OK, stronger.**
  * `verify_graph_engine.py::test_failure_record_is_retried_not_cached`: the counter moved
    from a closure list to a class attribute and the assertions are unchanged. **OK,
    valid.** Closure values are hashed by current value, so a closure counter changes the
    key on every run. Note the coupling: the test now relies on class-level lists being
    "runtime state", which is the mechanism behind R1. A fix for R1 that hashes class
    containers by value would need this counter moved to a module-level object.
* `THIRD_PARTY_NOTICES.md` (`31ea133`): **correct.** `pydantic>=2.9` is in
  `[project].dependencies` (`pyproject.toml:16`). pydantic, pydantic_core, annotated-types
  and typing-inspection (pydantic's dependencies) are now `runtime`, and typing_extensions
  gained `runtime`. No version changed. The gate's "notices up to date" step passes.

### Defects

| # | Severity | Location | Defect | Recommended fix | Test (strict xfail) / pin |
|---|---|---|---|---|---|
| R1 | **major** (C1 residual) | `graph/node.py:405-431` (`:430`) | Class-level values that are neither immutable plain data nor a recognised callable type are recorded **by type only**, on the stated assumption that "their *definition* is still covered by the module digest". Factory-made classes share that source. So lists, dicts, callable objects, descriptors, `cached_property`/`lru_cache` methods (code never hashed), metaclass attributes and numpy ufuncs let two differently behaving classes share one key, and the second is served the first's result. A `cached_property` replaced after a run is served the old result (C1 (c) was fixed for plain methods only). | Canonicalise every class-level value by its current value, as closures are, and make the node uncacheable when that fails instead of recording `{"state": type}`. Unwrap `cached_property.func` and `__wrapped__`. Include the metaclass MRO (up to `type`). Give runtime counters an explicit opt-out (e.g. a declared `runtime_state` name set). | `verify_recheck2_keys.py::test_factory_classes_differing_in_class_level_objects_never_share_results` (8 cases), `::test_replacing_a_cached_property_is_not_served_the_old_result` / `::test_class_level_object_holes_pinned` |
| R2 | **major** (C1 residual, undocumented) | `graph/node.py:434-463`, `:474` | For a module with no readable `.py` (a notebook's `__main__`, `python -c`, `exec`), the module digest is `None`. Same-module helpers and constants, which graph.md says the digest covers, are then not covered at all. Redefining a helper or a constant in a later notebook cell is served the stale result. | If a defining module has no source, hash the globals that the hashed code objects reference (`co_names` resolved in `__globals__`, recursively through `_canon`), or make the node uncacheable. Document it either way. | `::test_notebook_helpers_and_constants_enter_the_key` / `::test_notebook_hole_pinned` |
| R3 | minor (C1 residual) | `graph/node.py:434-463` | The digest is taken the first time a node class needs it, not when the module was loaded. A mixin or base module edited on disk between its import and a subclass's creation gets the edited file's digest while the old code runs. A fresh process running the new code then computes the same key and is served the old result. graph.md says "as loaded". | Record the source digest at import time (an import hook, or `loader.get_source` checked against the file's `stat` at load), or compare the file's `mtime_ns`/size with the values at load and treat a mismatch as uncacheable. | `::test_mixin_digest_describes_the_code_that_ran` / `::test_mixin_digest_hole_pinned` |
| R4 | minor (M3 residual) | `graph/engine.py:595-597` | A `BaseModel` that is not the engine's model type is re-validated only through its own class, bypassing `model_loader` (default `load_aircraft`). Any pydantic object delivers raw strings such as `"80 kg"` to nodes. `model_copy(update=…)`, attribute assignment, dicts and `load_aircraft_json` are all handled. | When `model_loader` is set, pass the dump of *any* model through `model_loader`, or require `isinstance(model, Aircraft)`. | `::test_foreign_model_instances_go_through_the_model_loader` / `::test_foreign_model_instance_hole_pinned` |
| R5 | **major** (M5 / approval integrity) | `project/store.py:576-603` (`:598-599`), `:432-451` | Crash recovery rolls `log.head` forward over **any** complete last line whose `prev` equals `log.head`, and `log.head` is readable. A file-level actor (in scope) can therefore append arbitrary events one at a time without computing a hash, and each is adopted as a crash leftover. Log entries and approval records are not bound to a project. Copying a human-approved revision and its two log lines from project A into project B makes it `approved` in B, where no human approved anything, and `verify_log()` reports no damage. Forged store-only events (`log_resealed` "by ana") are adopted the same way. This contradicts the threat model ("any other damage makes every write fail closed"; integrity "holds against … copying files"). | (a) Two-phase head: before appending, record the hash of the line about to be written (e.g. `log.head` = `<tip> <next>`), and roll forward only to that announced hash. A file-level actor would then have to compute SHA-256, which is out of scope. (b) Bind the chain and approvals to the project: a random project id in the genesis `project_created` line and in every approval record and `revision_approved` entry, cross-checked against `project.json`. | `verify_recheck2_approvals.py::test_approval_copied_from_another_project_is_not_honoured`, `::test_hand_appended_store_event_is_not_adopted` / `::test_cross_project_transplant_pinned`, `::test_hand_appended_store_event_pinned` |
| R6 | minor (robustness) | `project/store.py:605-627` (`:616` before `:626`), `:759-776` | Repairs are not write-ahead. `_recover_log` truncates a torn tail, and `reseal_log` rewrites `log.jsonl`/`log.head`, *before* appending the `log_recovered` / `log_resealed` event. A crash in between leaves the repair unrecorded. For reseal, the dropped events disappear from the chain (the archive is orphaned), and a retry after a crash between the log and head rewrites drops a further, valid `head_moved` line. graph.md says "a crash can leave an event without its effect, never the reverse". | Journal the repair: atomically write an intent file (plan, archive name, torn digest, the event to append) before mutating; replay or complete it on open; delete it after the event is appended. | `verify_recheck2_crash.py::test_repairs_survive_a_crash_at_every_step` (3 ops) / `::test_repair_crash_windows_pinned` |
| R7 | minor (M5 / threat-model docs) | `project/store.py:283-286` | `commit(approve=…)` refuses a non-capability, or an `ai_agent` author, before anything is logged, so these refused approval attempts leave no `approval_refused` event. The threat model says refused attempts are logged. | Call `_log_refusal` (with `revision: null` and the reason) before raising, or route through `approve()`. | `verify_recheck2_approvals.py::test_refusals_in_commit_are_logged` / `::test_commit_refusals_pinned` |

Observations (not defects):
* **O1.** `log_event` accepts any name, including look-alikes of reserved names. Restrict
  names to `^[a-z][a-z0-9_.]{0,63}$`.
* **O2.** A `str` subclass bypasses the reserved-name check. This is out of scope; the
  one-line hardening is above.
* **O3.** Uncacheable records accumulate in the store.
* **O4.** Run-time changes to module globals are not covered. Say so explicitly in graph.md.
* **O5.** By inspection only, not tested: `append_line` and `_scan_log` follow a symlinked
  `log.jsonl` (no `O_NOFOLLOW`). That gives one more way to splice another project's log, in
  the same class as R5.
* **O6.** `approve()` on a nonexistent revision raises before logging, which is acceptable.

### Docs honesty

| Claim | Verdict |
|---|---|
| graph.md: the module digest "covers module-level constants and same-module helpers" | **Not true** for modules without a source file (R2) or for run-time rebinding (O4) |
| graph.md: class-level objects' "*definition* is still covered by the module digest" | **Not true** for factory-made classes and post-definition assignment (R1) |
| graph.md: digest "as loaded" | **Imprecise** (R3); the `_module_source_digest` docstring states the real rule |
| graph.md, store docstring: "a crash can leave an event without its effect, never the reverse" | **True for ordinary writes; not for recover/reseal** (R6) |
| Threat model: "crash leftovers are repaired and recorded, any other damage makes every write fail closed"; integrity holds against copying files | **Not true** for single appended lines and cross-project copies (R5) |
| Threat model: "Refused approval attempts are logged" | **Partly** (R7) |
| Threat model / graph.md: `log_event` cannot write the store's own event names; agent context latched; reseal human-only | **True** (A1, A5, and the existing tests) |
| Report "Resolution of the re-check": C1 (a)–(c), (e) fixed; M3 fixed; M5 fixed within threat model | (a)–(c) and (e) **fixed as reported**, with new residuals R1–R3. M3 fixed for `Aircraft` (R4 residual). M5 **not** fully fixed within the threat model (R5). The test counts quoted (13, 24, 17) match collection. |

### Recommendation

**Do not merge PR #18 as is, and do not raise any module status.** The round-2 fixes are real
and introduced no regressions: crash consistency of ordinary writes held at all 204 injected
crash points, closures, `type()`-built classes and replaced methods are now keyed correctly,
and file-written approvals are rejected. Three major defects remain, though.
* **R1 and R2** are cache-soundness holes: wrong results are served silently. R2 affects the
  notebook workflow directly.
* **R5** breaks the approval-integrity claim for file-level actors.

Fix R1, R2 and R5, or at minimum correct graph.md and the threat-model documentation to state them as limits and keep
`graph` and `project` at **implemented**, then merge. R3, R4, R6 and R7 are minor and can
follow. Approvals must not be described as a boundary against file-level actors until R5 is
fixed.

**Full gate.** `scripts/check.sh` (full, this branch) passed. Copied from its output:
cargo fmt, clippy and test ok; ruff "All checks passed!"; pytest "491 passed, 18 xfailed in
28.88s"; cargo deny; Python licences; notices "THIRD_PARTY_NOTICES.md is up to date (69
crates, 17 Python packages)"; pip-audit "No known vulnerabilities found"; final line "All
checks passed.".

## Resolution of re-check round 3 (implementer, fix round 3)

Branch `feat/model-graph`, based on the verifier's `ca4e624`. Environment: macOS arm64,
CPython 3.13.7. Threat model: approval-integrity threat model (updated in this round).

Results (copied from test output): `uv run pytest -q tests/verify_recheck2_*.py`: **89
passed, 1 xfailed** (was 86 passed, 18 xfailed). `tests/verify_*.py`: **289 passed, 1
xfailed**. New regression suites `tests/test_graph_fix3.py` and `tests/test_project_fix3.py`:
**19 passed**. `scripts/check.sh` (full) passed: cargo fmt, clippy and test ok; ruff "All
checks passed!"; pytest "513 passed, 1 xfailed in 39.15s"; cargo deny "advisories ok, bans
ok, licenses ok, sources ok"; notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17
Python packages)"; pip-audit "No known vulnerabilities found"; final line "All checks
passed.". K5: `compute_inputs` on the 32-node graph now takes 5.3 ms (bound 50 ms).

| # | Status | Fix | Tests |
|---|---|---|---|
| R1 | **fixed** | Every class-level value across the MRO, and across the metaclass's MRO up to `type`, is canonicalised by current value. Nothing is recorded by type only any more. Functions are hashed by code, closures, defaults and referenced globals. `staticmethod`/`classmethod`/`property`/`cached_property`/`lru_cache`/`partial`/`partialmethod`/`functools.wraps` are hashed through their wrapped functions. Python-defined callable objects and descriptors are hashed by their class's attributes plus instance state. numpy arrays are hashed by dtype, shape and a SHA-256 of their bytes, and numpy's own ufuncs by name. Dataclass fields are hashed too. Anything else makes the node uncacheable. New `AnalysisNode.runtime_state` (frozenset of names) is the documented opt-out for counters, caches, locks and loggers; it is recorded by name only. | 8 former xfail cases and `test_replacing_a_cached_property…` (marker removed, bodies unchanged); `test_graph_fix3.py` |
| R2 | **fixed** | The globals each hashed function loads (`LOAD_GLOBAL` in its bytecode, nested code included) are resolved in its `__globals__` and hashed by value. Functions and classes defined in the same namespace (including unregistered `exec` namespaces) are followed recursively. Module attribute chains are **resolved**, so `helpers.f()` hashes `helpers.f`. This covers globals rebound or mutated at run time, and the result is deterministic (K3 passes). Still needs a `version` bump: globals of functions defined in *other* modules, imports inside function bodies, and dynamic access. | `test_notebook_helpers_and_constants_enter_the_key` (marker removed); `test_runtime_changes_to_module_globals_are_seen` (pin inverted); `test_graph_fix3.py` (exec, chains, same-module classes) |
| R3 | **fixed for code reached through names; residual documented** | The code that ran is identified by its code objects and referenced globals (R2), so the mixin's constant enters the key. The module source digest is still read from disk at first use, not at import time. It is now supplementary, and graph.md states precisely what that leaves uncovered (dynamic access within a module edited between its import and first use). | `test_mixin_digest_describes_the_code_that_ran` (marker removed) |
| R4 | **fixed** | When `model_loader` is set, a model instance is re-validated through its own class and then passed through the loader. A model of any other class is validated as the engine's model type or rejected. | `test_foreign_model_instances_are_validated_as_the_engine_model_type`; the verifier's test is **kept xfail**, see below |
| R5 | **fixed** | (a) Each project has a random id in `project.json` (`id`). Every event carries it (`"project"`, inside the chained hash input), and every approval record carries it; both are verified. (b) Before each append, `log.head` announces the new line's hash (`<tip> <next>`). Recovery adopts only announced lines that chain, belong to this project and are consistent with the disk (`revision_created`, `head_moved`, `revision_approved` and `project_created` effect checks). It never adopts `log_resealed`. A line appended by file edits alone is therefore damage, because announcing it needs SHA-256, which is out of scope of the threat model. | both former xfails (markers removed); `test_project_fix3.py` (transplant with text-edited ids, an inconsistent announced line, a consistent one adopted) |
| R6 | **fixed** | Torn-tail removal and completion of an unterminated line are written together with their `log_recovered` record in one atomic replacement of `log.jsonl` (via `atomic_write`, so injectable), after announcing the record. The raw `b"\n"` write and `truncate_file` are gone. Reseal is write-ahead: archive, then announce while keeping the old first token (a retry keeps the same prefix, so the `head_moved` window is closed), then atomic log replacement, then `log.head`. A reseal interrupted before its last step is completed by the next `reseal-log`. | 3 former xfail cases (marker removed), and the os._exit variant now compares empty sets; `test_log_resealed_is_never_adopted…` |
| R7 | **fixed** | `commit(approve=…)` logs `approval_refused` (with `revision: null` and the reason) before raising. | former xfail (marker removed); `test_commit_refusals_record_the_reason` |
| O2 | **fixed** | `log_event` requires `type(event) is str` (and str field names), and reserves `project`. | `test_str_subclass_is_refused_as_an_event_name` (pin inverted) |

### Edits to the reviewer's tests in this round

| Test | Edit | Why |
|---|---|---|
| R1/R2/R3/R5/R6/R7 strict xfails (17 cases) | marker removed, body unchanged | fixed |
| `test_class_level_object_holes_pinned`, `test_notebook_hole_pinned`, `test_mixin_digest_hole_pinned`, `test_cross_project_transplant_pinned`, `test_hand_appended_store_event_pinned`, `test_repair_crash_windows_pinned`, `test_commit_refusals_pinned` | removed | They asserted the defects' wrong behaviour, which no longer occurs; the former xfails now assert the right behaviour. |
| `test_mutable_class_state_is_documented_as_not_covered` → `test_mutable_class_state_changes_the_key` | asserts that rebinding and mutating a class list change the key | R1: class state is hashed by value. Stronger. |
| `test_runtime_changes_to_module_globals_are_not_seen` → `…_are_seen` | asserts re-execution with the new values, and a cache hit after reverting | R2. Stronger. |
| `test_str_subclass_bypasses…` → `test_str_subclass_is_refused_as_an_event_name` | asserts `TypeError` and that the revision stays a draft | O2 hardening applied. |
| `test_foreign_model_instances_go_through_the_model_loader` | **kept xfail** (strict, `raises=ValueError`), with a new reason | The fix routes the foreign model through `model_loader` as the test name asks. Its payload is not an aircraft document, so the loader rejects it before any node runs, whereas the body expects `{"value": 80.0}`. Rejection is the required behaviour. The new test covers both a complete document (converted) and this incomplete one (rejected). |
| `test_foreign_model_instance_hole_pinned` | replaced by `test_foreign_model_instances_are_validated_as_the_engine_model_type` | R4 fixed. |
| `test_write_sequences_are_what_the_docs_describe` | expected sequences now include the announce step; the reseal check names the file written at each step | The write protocol changed (R5, R6). The test still checks write-ahead order. |
| `_verify_recheck2_crash.py` | `_append_chained` writes the project id and, for crash states, the `log.head` announcement the store writes before every append. `setup_extended` uses `announce=False`, so it stays a non-crash state. `truncate_file` is dropped from `PRIMITIVES` (the store no longer imports it). | The harness "plays the store" and must follow its protocol; without these changes, its crash states would not be crash states. |
| `verify_graph_engine.py::test_failure_record_is_retried_not_cached` | the counter is a module-level `itertools.count` declared in `runtime_state`; assertions unchanged | It relied on class-level lists being ignored (the R1 mechanism). It now uses the documented route. |

## Round-4 re-check (fix round 3)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-graph-r4`,
based on `feat/model-graph` at `de99880` (fix round 3: `02fba75`, `7b6748a`, `de99880`).
Date 2026-12-10. No implementation file is changed in this round. New suites:
`tests/verify_model_r4_keys.py`, `tests/verify_model_r4_recovery.py`,
`tests/verify_model_r4_crash.py` (helper `tests/_verify_model_r4_crash.py`).

### Expectations (written before any check was run)

All checks are exact (key equality, set equality of log lines, exceptions raised or not), so
no numerical tolerance applies. The one timing figure re-used from earlier rounds (K5 < 50 ms)
is not re-derived here.

**Keys (contract: graph.md "Cache key", key schema `aeroforge.graph.key/3`).**
* **Q1 — no shared keys.** Two node classes whose outputs differ for the same model, settings
  and seed never share a key, and a change made after a result was stored is never served that
  result, unless graph.md lists the route under "Still not covered — bump `version`". Routes
  tried (each with 1.0 vs 2.0 carried by the route): the round-3 R1/R2 routes re-run by the
  existing suites, plus nested classes in factories, closures over closures, `functools.partial`
  over a closure, module globals mutated after keying, descriptors and properties reaching
  globals, dataclass `default` / `default_factory` on helper dataclasses, lambdas made by
  `exec` (as class attributes and as module globals), notebooks without `__file__`, enum and
  pydantic helper classes defined in the same namespace (methods and validators changed),
  subclasses of builtin containers and of `numpy.ndarray` (`defaultdict` factory,
  `numpy.matrix`, masked arrays), and helper classes imported from another module.
* **Q2 — contract matches what is hashed.** Each item graph.md says `impl.code` hashes changes
  the key when (only) that item changes; each item graph.md lists as *not covered* indeed does
  not (so the list is honest in both directions).

**Recovery (contract: approval-integrity threat model, "announced hash" design).**
* **A — in-scope attacks** (file edits, copies, renames, symlinks, lines copied from other
  projects; never computing a hash). Every attack either makes reads raise
  (`LogIntegrityError` / `ApprovalIntegrityError`) and writes fail closed, and never reports
  an approval no human gave in *this* project, **or** it is one of the cases in the threat model's "Known
  limits (m3)". Anything else is a defect. Attacks: transplanting lines between two projects
  that share an id because one directory was copied from the other; making an empty project
  carry another project's log by editing `project.json` `id`; editing `project.json` `head`;
  a case-variant revision file name; symlinking `log.jsonl`/`log.head` to another project;
  rewinding `log.head` and re-announcing lines with hashes read from `prev` fields;
  re-splicing lines from a reseal archive; blank lines; truncation disguised as a torn tail.
* **C — crash consistency at every write step**, with faults injected at the system-call
  level inside `fsutil` (each `os.write` (none, partial, all but the newline, all), between
  `fsync` and `os.replace` (temporary file left behind), after `os.replace` before the
  directory `fsync`, and a power-loss variant in which that last rename is lost), for
  `create`, `commit`, `commit(approve=)`, `approve`, `set_head`, `log_event`, the three
  recovery repairs and both reseal cases. After each crash:
  * **C1** recovery adopts nothing outside the crash window: the reopened log is the pre-crash
    log plus a prefix of the lines the interrupted operation was writing, plus
    `log_recovered` records, and nothing else;
  * **C2** no effect without its event: every revision file has its `revision_created`,
    `project.json` `head` is the target of a logged `head_moved` (or still the old head), and
    no approval is reported without its `revision_approved`;
  * **C3** no unrecorded repair: if the bytes of `log.jsonl` differ from the crash state by
    more than appended lines, a `log_recovered` (or `log_resealed`) event records it;
  * **C4** after an ordinary write or a recovery the project opens and is writable with no
    human step; after a crash inside `reseal-log`, one more `reseal-log` completes it.
* **L — Known limits (m3) are complete and honest**: every undetected attack in **A** is on the
  list, and every listed limit really is undetected (and nothing more is possible than the
  list says).

**Kept xfail.** `verify_recheck2_keys.py::test_foreign_model_instances_go_through_the_model_loader`
stays a strict xfail (`raises=ValueError`) by design. The rationale holds if (i) the loose
payload is rejected with `ValueError` *before any node runs*, (ii) a complete aircraft document
wrapped in a foreign model reaches nodes as canonical SI, and (iii) no other exception type
or a node-level error is what makes it fail.

**Docs.** Every behavioural claim in graph.md (cache key, store, recovery), the approval-integrity threat model, and the
"Resolution of re-check round 3" table is checked against the behaviour observed above.

### Results

Environment: macOS 27.2 arm64 (APFS, case-insensitive), CPython 3.13.7, pydantic 2.14.4,
numpy 2.5.5. Result (copied from `uv run pytest -q tests/verify_model_r4_*.py`): see the
gate line at the end of this section. Every xfail is `strict=True, raises=AssertionError`
(the assertion of the correct behaviour fails, nothing else) and has a passing `…_pinned`
test that asserts the current behaviour exactly.

#### R1–R7 (fix round 3), re-verified

| # | Verdict | Evidence |
|---|---|---|
| R1 | **fixed for the round-3 routes**; new residuals R4-1, R4-3 | round-3 suites pass (`verify_recheck2_keys.py`, `test_graph_fix3.py`); new variants pass: `partial` over a closure, nested class with a closure, Python descriptor, dataclass `default_factory`, `exec` lambda as class attribute (`test_handled_variants_never_share_results`), a module global rebound after keying and read through a property |
| R2 | **fixed for functions, constants, lambdas and dataclasses in notebooks**; residual R4-2 | `test_notebook_lambdas_and_dataclass_defaults_enter_the_key` (`python -c`, no `__file__`): `executed 1.0 / 2.0 / 6.0` |
| R3 | **fixed as documented** (residual stated in graph.md) | `test_mixin_digest_describes_the_code_that_ran` passes |
| R4 | **fixed**; the kept strict xfail is justified | `test_kept_xfail_rationale_still_holds`: the loose payload raises the loader's own `ValidationError` (a `ValueError`, message names `schema_version`) from `run()` and `status()`, and the spy node never ran |
| R5 | **fixed for projects with distinct ids**; residual R4-4 (shared or edited id), and the Known-limits list misses R4-5 and R4-7 | round-3 transplant tests pass; `verify_model_r4_recovery.py` |
| R6 | **fixed** | 180 first-crash states and 483 crash-during-recovery states: no unrecorded repair, no lost or changed line |
| R7 | **fixed** | `test_refusals_in_commit_are_logged` passes |

#### Q: cache keys

| Route (1.0 vs 2.0 unless stated) | Verdict | Test |
|---|---|---|
| `partial` over a closure; nested class with a closure; descriptor; dataclass `default_factory`; `exec` lambda as a class attribute | **handled** | `test_handled_variants_never_share_results` |
| module global rebound after keying, read through a property | **handled** | `test_module_global_rebound_after_keying_reaches_through_a_property` |
| notebook (`python -c`): lambda redefined, dataclass default redefined | **handled** | `test_notebook_lambdas_and_dataclass_defaults_enter_the_key` |
| helper **function** in another module, edited on disk between two processes | **handled** (documented) | `test_helper_function_in_another_module_edited_between_processes_reruns` |
| helper **class** in another module, edited on disk between two processes (persistent `ResultStore`) | **hole → R4-1**: second process `cached 1.0` | `test_helper_class_in_another_module_edited_between_processes_reruns` |
| other-module class: method replaced, class attribute rebound, module held in a class attribute (run time) | **hole → R4-1**: all `cached 1.0` | `test_other_module_classes_changed_at_run_time_rerun` |
| enum method / pydantic helper method replaced (same namespace) | **hole → R4-2** | `test_enum_and_pydantic_helper_methods_enter_the_key` |
| `produces` validator corrected in a notebook; in its own module across a restart (0.3 → 0.3048 m/ft) | **hole → R4-2**: `cached 3.0` | `test_notebook_output_validator_change_reruns`, `test_output_model_validator_edited_in_its_own_module_reruns` |
| `defaultdict` factory; `numpy.matrix` vs `ndarray`; masked-array mask; `int` subclass with `__mul__` | **hole → R4-3**: each pair shares a key, outputs differ | `test_container_and_array_subclasses_are_hashed_by_behaviour` |
| Q2: metaclass attribute, class-level value, default value, `runtime_state` declaration change the key; a `runtime_state` value does not | **as documented** | `test_documented_hashed_items_change_the_key` |
| Q2: globals of another module's function, an `exec` lambda's globals, `import` inside `run`, `getattr` | **not covered, as documented** (list honest) | `test_documented_exclusions_really_are_not_covered` |

The documented key contract (`aeroforge.graph.key/3`) matches the key document built in
`Engine.compute_inputs` (`schema`, `node_type`, `version`, `impl`, `solver`, `settings`,
`reads`, `needs`, `seed`; `impl.nonce` for uncacheable nodes). It does not match the
`impl.code` claims in three places: R4-1, R4-2, R4-3 (see "Docs" below).

#### A / L: recovery attacks (in-scope actor, no hash computed)

| Attack | Result |
|---|---|
| Duplicated project (`cp -r A B`); later a human approves r in A; A's new lines appended to B, A's `log.head` and r's file copied | **B reports r `approved`, no damage → R4-4** (not in Known limits) |
| Empty project B: `project.json` `id` text-edited to A's, A's `log.jsonl`/`log.head`/revision copied | **B (still named "b") reports A's r `approved` → R4-4** (Known limits cover replacing the whole directory, `project.json` included, and say "nothing is transplanted") |
| `project.json` `head` text-edited to another revision | **undetected, writable; no `head_moved` → R4-5** (not listed) |
| Foreign revision file copied in under an upper-case name (case-insensitive FS) | **readable, becomes head through `set_head`, never reported by the m3 check → R4-7** (not listed) |
| `log.jsonl`/`log.head` symlinked to another project's | detected |
| `log.head` rewound and the last lines re-announced with hashes read from `prev` | re-adopted with a `log_recovered` record; no line changes, no approval (O-R4-a) |
| Lines from a reseal archive spliced back after `log_resealed` with the old `log.head` | detected |
| Blank lines inserted | ignored; events unchanged (O-R4-b) |
| Last line (an approval) cut to a fragment, `log.head` rewound to its `prev` | removed as a torn tail **and recorded** (`torn_bytes` 20); approval invalid (safe direction) |
| `log.head` deleted | detected |
| Known limits: trailing events dropped with a head rewrite; log of a revision-less project deleted; rollback; deleted approval copy (still approved, `approve()` restores it); deleted revision file (not reported, read fails) | **undetected exactly as listed**; truncation that removes a `revision_created` **is detected** as documented |

#### C: crash injection

| Operation (precondition) | Crash states | Result |
|---|---|---|
| `create` (empty dir) | 14 | **C2 violated at 7 → R4-6**: `project.json` exists without `project_created` (`0:after`, `1:before/tmp/after`, `2:before/b1/half`). Opens, verifies, writable. |
| `commit` (ai_agent, multi-byte message) | 29 | **C1–C4 hold** |
| `commit(approve=)` | 43 | **C1–C4 hold** |
| `approve` | 15 | **C1–C4 hold** |
| `set_head` | 14 | **C1–C4 hold** |
| `log_event` | 12 | **C1–C4 hold** |
| `recover_log` (torn tail / unterminated line / line not rolled) | 9 / 9 / 11 | **C1–C4 hold** |
| `reseal_log` (edited line / two unannounced lines) | 12 / 12 | **C1, C3, C4 hold**: one more `reseal-log` always completes, the kept prefix equals the uninterrupted reseal's, the archive holds the damaged log byte for byte |
| a second crash during the recovery of every crash state of `commit(approve=)`, `approve`, `log_event`, `recover_torn`, `recover_unterminated` | 189 + 69 + 69 + 78 + 78 = 483 | **C1–C4 hold** |
| `os._exit` at 6 points vs the in-process simulation | 6 | identical files, temporary files included |

`test_oracle_detects_planted_violations` shows the oracle is not vacuous (a hand-removed torn
tail and a hand-moved head are reported). The trace test confirms the documented protocol
(announce, append, move for each event; event before effect).

### Defects

| ID | Severity | Location | Defect | Recommended fix | Test (strict xfail) / pin |
|---|---|---|---|---|---|
| R4-1 | **major** (C1 residual, undocumented) | `graph/node.py:538-545` (`_canon_class`: `{"class": qualname}` for classes neither local nor in the walked namespace), `:434-435` (modules by name) | A Python class reached in another module (through a global, an attribute chain or a module held as a value) is hashed by its qualified name only. Editing its methods on disk and restarting serves the stale result from the project's persistent store; replacing a method or rebinding a class attribute at run time does too. graph.md says other modules' *functions* reached this way are hashed by their code and lists nothing for classes; the round-3 resolution says "nothing is recorded by type only any more". | Hash Python-defined classes from any module by their attributes (`_class_attrs`, as for same-namespace classes), keeping name-only for C types; or list "classes and modules reached in other modules: by name only" under "Still not covered". | `verify_model_r4_keys.py::test_helper_class_in_another_module_edited_between_processes_reruns`, `::test_other_module_classes_changed_at_run_time_rerun` / `…_pinned` |
| R4-2 | **major** (C1 residual) | `graph/node.py:529-537` | Enum classes are hashed by member values and pydantic classes by JSON Schema only; methods and validators never enter the key, even in the same namespace (graph.md: same-namespace classes are "followed recursively"). A `produces` model whose unit-conversion validator is corrected (0.3 → 0.3048 m/ft) is served the stale stored 3.0 m, in a notebook and across a restart when the model lives in its own module. | Hash these classes' attributes as well as their schema/members (validators are functions in the class namespace); or document it under "Still not covered". | `::test_enum_and_pydantic_helper_methods_enter_the_key`, `::test_notebook_output_validator_change_reruns`, `::test_output_model_validator_edited_in_its_own_module_reruns` / `…_pinned` |
| R4-3 | minor (C1 residual) | `graph/node.py:374-398`, `:456-462` | Subclasses of `int`/`str`/`float`/`list`/`tuple`/`dict`/`set` and of `numpy.ndarray` are hashed as the base type: a `defaultdict`'s factory, `numpy.matrix` semantics (`*` is a matrix product) and a masked array's mask are lost, so classes that differ only there share a key. graph.md: "data is hashed by value". | Tag values with their exact type; hash subclass instances through `_canon_object` (class attributes plus state, including `default_factory` and `mask`), or make them uncacheable. | `::test_container_and_array_subclasses_are_hashed_by_behaviour` / `…_pinned` |
| R4-4 | minor (threat-model completeness) | `project/store.py:599-629` (the project-id check is the only cross-project guard), threat-model "Known limits" | Two projects with the same id, from a copied directory or a text-edited `id` in a project without revisions, accept each other's log lines. Copying the lines and `log.head` makes a human approval given in A report `approved` in B with no damage. The threat model says lines of another project do not verify, and the listed limit (replacing the whole directory, `project.json` included) says nothing is transplanted; here B keeps its own `project.json` (name, head). Impact is limited: the revision is the content-identical one a human approved in a project of the same identity, and B must have no revision of its own outside A's log. | List it under Known limits ("projects sharing an id are one project; copy a project with a command that assigns a new id"). Cheap detection: compare `project.json` `name` with the `project_created` event and `head` with the last `head_moved` (see R4-5); both differ in the two attacks. | `verify_model_r4_recovery.py::test_lines_copied_from_a_duplicated_project_are_not_adopted`, `::test_empty_project_cannot_take_another_projects_log_by_an_id_edit` / `::test_shared_id_transplants_pinned` |
| R4-5 | minor (threat-model completeness) | `project/store.py:787-798` (`_verified_state` never compares `project.json` `head` with the log; only `_adoptable`, `:666-672`, does) | Text-editing `project.json` `head` moves the project head with no `head_moved` event; `verify_log()` passes and writes continue. Not on the Known-limits list. Approvals are unaffected (status is per revision). | Verify that `head` equals the last `head_moved` target (or, inside the crash window, its `previous`); or list it as a limit. | `::test_head_edited_in_project_json_is_detected` / `::test_head_edit_pinned` |
| R4-6 | minor (crash consistency, `create` only) | `project/store.py:246-247` | `Project.create` writes `project.json` before the `project_created` event, so a crash between them leaves the project without that event (7 of 14 crash states; the torn cases start the log with `log_recovered`). Threat model: "a crash during an ordinary write can leave an event without its effect, never the reverse". The project still opens, verifies and is writable. | Write the log first (the id can be generated before `project.json`), or have recovery append `project_created` to an empty log; or state the exception in the threat model. | `verify_model_r4_crash.py::test_create_is_write_ahead` / `::test_create_crash_states_pinned` |
| R4-7 | minor (m3 bypass, case-insensitive file systems) | `project/store.py:811-824` (`_unlogged_revisions` matches lower-case stems) vs `:346-352` (lookup by path) | On a case-insensitive file system (macOS default, Windows) a revision file copied in under an upper-case name is skipped by the m3 check but found by `revision()`/`model()`/`set_head()`, so it becomes the head without any `revision_created` (and a foreign revision can carry another project's author metadata). Threat model / graph.md: "every revision file must have a `revision_created` event". | Match stems case-insensitively in the m3 check and treat any non-canonical name that resolves to a revision id as damage (or open revision files only through a directory listing). | `verify_model_r4_recovery.py::test_revision_file_without_its_event_is_never_usable` (xfail when the FS is case-insensitive) / `::test_case_variant_pinned` |

Observations (not defects):
* **O-R4-a.** `log.head` can be rewound and the last lines re-announced with hashes read from
  `prev` fields; recovery re-adopts the same lines and writes a `log_recovered` record. Noise
  only: no line changes and nothing is approved.
* **O-R4-b.** Blank or whitespace-only lines in `log.jsonl` are skipped by the parser, so they
  can be added without a record. Events are unchanged.
* **O-R4-c.** graph.md and the threat model say the reseal announcement keeps "the old first token". It
  keeps the *kept prefix's tip*, which differs when the chain is broken. A reseal retried after
  a crash at that step keeps the same prefix (the crash suite checks this) but records
  `old_head` = the kept tip rather than the value the first attempt saw
  (`test_reseal_retry_after_a_crash_records_a_different_old_head`).
* **O-R4-d.** A node that returns a model instance has its `produces` validators applied again
  by `_validate_outputs` (`graph/engine.py:420`), so a value-transforming validator is applied
  twice (seen while building the R4-2 notebook test: 10 → 3 → 0.9). Not a key issue.

### Docs

| Claim | Verdict |
|---|---|
| graph.md: key document fields and `aeroforge.graph.key/3` | **True** (matches `compute_inputs`) |
| graph.md: functions and classes in the same namespace are followed recursively | **Not true for enum and pydantic classes** (R4-2) |
| graph.md: data is hashed by value (lists, dicts, …, numpy arrays) | **Not true for subclasses** (R4-3) |
| graph.md: other modules' functions reached through a global are hashed by their code; "still not covered" list | **True for functions**; the list omits classes and modules from other modules (R4-1). The listed exclusions are real (Q2). |
| Report (fix round 3): R1 "nothing is recorded by type only any more" | **Not quite**: classes by name, subclasses by base type (R4-1, R4-3) |
| Threat model / graph.md: announce-append-move protocol, event before effect, write-ahead repairs, `log_resealed` never adopted, fail closed | **True** (C suites, 663 crash states) |
| Threat model: "a crash during an ordinary write can leave an event without its effect, never the reverse" | **True except `Project.create`** (R4-6) |
| Threat model: lines or records of another project do not verify; integrity holds against copying log lines from another project | **Not true for projects sharing an id** (R4-4) |
| Threat model Known limits (m3) | **Honest** (each listed item is real; documented detections happen) but **incomplete**: R4-4, R4-5, R4-7 |
| graph.md / threat model: reseal announcement "keeps the old first token" | **Imprecise** (O-R4-c) |
| Threat model / graph.md: every revision file must have a `revision_created` event | **Not on case-insensitive file systems** (R4-7) |

### Recommendation

**Status:** keep `graph` and `project` at **implemented**.

**PR #18: do not merge as is.** Fix round 3 is real. R5–R7 are closed for the stated approval-integrity threat model,
the announced-hash recovery held at every one of 663 injected crash states (including
crashes during recovery), and no regression was found in the earlier suites. Two cache-soundness
holes remain, though, and both serve stale results silently in ordinary layouts, which conflicts
with AeroForge's accuracy policy:
* **R4-1**: a helper class kept in another module;
* **R4-2**: an output or helper model whose validator or method changes.

Merge once R4-1 and R4-2 are fixed, or listed under "Still not covered — bump `version`" in
graph.md (the same option the previous round offered), and once R4-4, R4-5 and R4-7 are added
to the threat model's Known limits. The code fixes for R4-3 to R4-7 are small and can follow the merge.

**Suite and gate results.** `uv run pytest -q tests/verify_model_r4_*.py`: **56 passed, 11
xfailed** (in 8.87 s). `scripts/check.sh` (full, this branch, at `9c24663`) passed. Copied
from its output: cargo fmt, clippy and tests ok; ruff "All checks passed!"; pytest "569 passed,
12 xfailed in 40.31s" (the 11 new strict xfails plus the kept round-3 xfail); cargo deny
"advisories ok, bans ok, licenses ok, sources ok"; notices "THIRD_PARTY_NOTICES.md is up to
date (69 crates, 17 Python packages)."; pip-audit "No known vulnerabilities found"; final line
"All checks passed.".

## Implementer resolution of round 4 (fix round 4)

Branch `feat/model-graph`, based on the verifier's `993f52e` (merged fast-forward).
Environment: macOS 27.2 arm64 (APFS, case-insensitive), CPython 3.13.7, pydantic 2.14.4,
numpy 2.5.5. Threat model: approval-integrity threat model (updated in this round). Cache-key schema:
`aeroforge.graph.key/4`. All results below are copied from test output.

Results:
* `uv run pytest -q tests/verify_model_r4_*.py`: **57 passed** (was 56 passed, 11 xfailed).
  All 11 strict xfails now pass. Their markers and the 10 `…_pinned` defect pins were
  removed; see the table of edits.
* `tests/verify_*.py`: **346 passed, 1 xfailed**. The xfail is the kept round-3 one.
* New regression suites `tests/test_graph_fix4.py`, `tests/test_project_fix4.py` and
  `tests/test_model_fix4.py`: **51 passed**.
* Whole suite: **621 passed, 1 xfailed**.
* K5: `compute_inputs` on the 32-node graph takes **11.8 ms**, median of 20 runs (bound
  50 ms; `/3` took 5.3 ms).
* Gate: see the last line of this section.

| # | Status | Fix | Tests |
|---|---|---|---|
| R4-1 | **fixed** | Classes and modules reached from a node, in any module, are hashed **by content** when they are project code: attributes across the MRO, and methods with their referenced globals, recursively, by the same machinery as local classes. A module held as a value is hashed by its source digest and every public global. Code that is not the project's is hashed **by origin**: the stdlib by interpreter version; a file listed in an installed distribution's `RECORD` by distribution name, version, SHA-256 of `RECORD` and the digest of the module's own file, so upgrades and hand edits invalidate; AeroForge itself by a SHA-256 of its package tree, because its registries would otherwise make keys non-deterministic. A class not exposed by its module under its qualified name is project code. That covers local classes, notebook redefinitions, and `exec` classes that report `builtins`. | both former xfails (`…_edited_between_processes_reruns`, `…_changed_at_run_time_rerun`); `test_graph_fix4.py`: origins, `exec` class, installed distribution (version change, hand edit, run-time patch documented as not seen), stdlib/platform identities, platform registries keep keys stable, a module global reached through another module's class |
| R4-2 | **fixed** | Enum classes: member values, per-member state, hooks (`_missing_`) and methods. Pydantic classes: JSON Schema, user-written attributes, private-attribute defaults, and the **core schema**. The core schema holds every validator, serializer, default factory, computed field and nested model. Its `metadata` (JSON-Schema hooks) and the `:<id>` suffix of `ref` strings are removed, so keys are identical across processes. The 0.3 → 0.3048 m/ft validator change re-runs, in a notebook and across a restart. | 3 former xfails; `test_graph_fix4.py`: 5 pydantic variants, cross-process key equality, enum state, `IntEnum` vs `int` |
| R4-3 | **fixed** | Values are tagged by exact type. Subclasses of builtin types and of `numpy.ndarray` are hashed by their class (content or origin), their base value read through the base type's own slots (overrides are not called), and their instance state, including `defaultdict.default_factory`, the masked-array mask and fill value, and the `numpy.matrix` type. numpy scalars are not Python floats. `deque` and `numpy.dtype` are supported. Dicts keep insertion order, because iteration order is behaviour. | former xfail; `test_graph_fix4.py` (11 pairs that behave differently, equal values of the same type, an `__iter__` override not called) |
| R4-4 | **fixed where detectable; rest listed** | `project.json` `name` and `created` must equal the `project_created` event's `name` and `ts`, or those restated by the last `log_resealed`. Lines that move the head must agree with `project.json` (R4-5). Both verifier attacks are now detected. Undetectable without a keyed secret: byte-copied twins exchanging lines that move no head. This is now in the threat model's Known limits and pinned by a test. | both former xfails; `test_project_fix4.py` (edited `name`/`created`, the known-limit pin) |
| R4-5 | **fixed** | `project.json` `head` must equal the head the log last recorded (`head_moved`, a `log_recovered` that completed a move, `log_resealed`, or `null` after `project_created`). To tell a crash from an edit, the head write now lies **inside** the announcement window: announce, append `head_moved`, write `project.json`, then move `log.head`. Only a pending `head_moved` may leave `project.json` on its `previous`; recovery completes the move and records `complete_head_move`. Any other mismatch is damage. `log_resealed` records `name`, `created` and `head`, so a reseal makes a deliberate head change verifiable. | former xfail; `test_project_fix4.py` (three head edits, reseal after an edit, trace, 105 nested crash states for `set_head`) |
| R4-6 | **fixed** | `Project.create` is write-ahead. It writes the staged `project_created` line to `log.creating`, then `project.json`, then announces the line in `log.head`, writes `log.jsonl`, moves `log.head` and deletes the staged file. Recovery completes a creation interrupted after `project.json` and records `complete_creation`. `create` refuses a directory holding `log.jsonl`/`log.head` without `project.json`. A staged record that is not this project's creation is damage. | former xfail (15 crash states, oracle unchanged); `test_project_fix4.py` (trace, refusal, foreign staged record, recorded completion, **87 nested crash states**: a crash at every step of the recovery of every create crash state) |
| R4-7 | **fixed** | Names in `revisions/` that differ from a canonical revision file name only by case (`<ID>.json`, `<id>.JSON`, mixed) are damage on every file system. The directory listing is compared, so behaviour does not depend on the file system. | former xfail (conditional on the file system); `test_project_fix4.py` (3 variants; stray non-revision names stay ignored) |
| O-R4-c | **docs corrected** | graph.md and the threat model now say the reseal announcement keeps the *kept prefix's tip*, which a retry after a crash records as `old_head`. | `test_reseal_retry_after_a_crash_records_a_different_old_head` (unchanged, passes) |
| O-R4-a, O-R4-b | **listed** | Re-announcing existing lines (noise only) and blank lines (no record) are now in the threat model's Known limits. | existing verifier tests (unchanged) |
| O-R4-d | **fixed** (after acceptance, see the next section) | Output validators run exactly once on every path; key schema `/5`. | `test_graph_fix4d.py` (26 tests) |

Also in this round:
* **Truncation.** Dropping the trailing `head_moved` that `project.json` reflects, together
  with a `log.head` rewrite, is now detected. The m3 check is reported before the head and
  identity checks, so a truncated log still names the missing `revision_created`.
* **Model follow-up (PR #20, R1).** The model already rejected a symmetric surface lying
  exactly in y = 0 (round 1, M4). Two changes now apply:
  * a `vertical_tail` that omits `symmetric` and lies within 1e-6 chord of y = 0 is set to
    `symmetric: false`, a centre-line fin, while twin fins keep the default;
  * a symmetric surface within that tolerance but not exactly in the plane emits
    `ModelWarning`.

  The repository's example and test data set `symmetric: false` on centre-line fins
  explicitly, so they are unchanged (`test_model_fix4.py`, 4 passed;
  `verify_model_geometry.py::test_surface_in_symmetry_plane_cannot_be_mirrored` passes on its
  "physical fin area" branch).
* **docs/modules/model.md**: `rotorcraft`, `tiltrotor`, `lift_cruise_evtol` and
  `lighter_than_air` are documented as *schema only* (active-scope amendment). Active scope is
  airplanes (`fixed_wing`, `glider`) and quadcopters (`multirotor`).
* **graph.md "Still not covered"** now lists four limits:
  * run-time patching of stdlib, AeroForge or installed-distribution code (keyed by origin);
  * distributions without file metadata (hashed as project code, which may make nodes
    uncacheable);
  * the global-chain route to other project modules' function globals;
  * dynamic access.

### Edits to the reviewer's tests in this round

| Test | Edit | Why |
|---|---|---|
| 11 strict xfails in `verify_model_r4_keys.py` (6), `verify_model_r4_recovery.py` (4), `verify_model_r4_crash.py` (1) | marker removed, body unchanged | fixed |
| `test_helper_class_in_another_module_pinned`, `test_other_module_classes_changed_at_run_time_pinned`, `test_enum_and_pydantic_helper_methods_pinned`, `test_notebook_output_validator_change_pinned`, `test_output_model_validator_edited_in_its_own_module_pinned`, `test_container_and_array_subclasses_pinned`, `test_shared_id_transplants_pinned`, `test_head_edit_pinned`, `test_case_variant_pinned`, `test_create_crash_states_pinned` | removed | They asserted the defects' behaviour, which no longer occurs; the former xfails assert the right behaviour. |
| `verify_model_r4_keys.py::test_documented_exclusions_really_are_not_covered` | The two routes through a module captured in a closure now expect `executed`. Added: the same function route through a module **global** (`cached`) and `globals()[...]` (`cached`). | R4-1 hashes a module held as a value by content, and graph.md says so. The added cases keep checking that the remaining documented exclusions are real. |
| `verify_model_r4_crash.py::test_crash_points_cover_every_write` | the head move's expected file order is `log.head`, `log.jsonl`, `project.json`, `log.head` | R4-5 moves the head write inside the announcement window; the test still checks the documented order. |
| `verify_model_r4_crash.py::test_oracle_detects_planted_violations` | The hand-moved head is now expected to be reported by the store (`C4 open/verify: project.json head …`). The oracle's C2 head branch is exercised by passing a pre-operation head the project never had. | The store detects the planted state itself (R4-5), so it no longer reaches the oracle's C2 check. The oracle's non-vacuity is still shown for both branches. |
| `verify_recheck2_keys.py::test_key_schema_enters_every_key` | expected schema `/4` | key schema bump |
| `verify_recheck_fixes.py::test_log_tail_truncation_detected_unless_head_also_rewritten` | Dropping the last `head_moved` with a `log.head` rewrite now expects `LogIntegrityError`. The "still undetected" case uses a trailing service event instead. | R4-5 detects the former case; the characterisation of the remaining limit is kept. |
| (implementer's) `test_graph_key3.py::test_key_schema_is_v4`, `test_project_log_recovery.py::test_crash_after_head_event_before_project_json` | `/4`; recovery now completes the interrupted head move and records it | protocol change (R4-5) |

**Gate.** `bash scripts/check.sh` (full, this branch, at `604dae9`) passed. Copied from its
output:
* cargo fmt, clippy and test ok;
* ruff "All checks passed!";
* pytest "621 passed, 1 xfailed in 43.87s";
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

### O-R4-d: output validators run exactly once (fixed after the round was accepted)

**Defect, measured at `3069fab`.** A `produces` model converts feet to metres in a
`field_validator` (`v * 0.3048`). The node returns 10 ft; the right value is
`10.0 * 0.3048 = 3.048`. The scratch script runs a fresh run, then a cache hit (upstream
cached, consumer re-run). Every validator call is counted in a file, so calls in spawned
children count too:

| Node returns | Engine | Stored | Consumer saw | Validator calls (fresh, cache hit) |
|---|---|---|---|---|
| instance (thread) | `3069fab` (`/4`) | 0.9290304 | 0.28316846592 | 3, +1 |
| mapping (thread) | `3069fab` | 3.048 | 0.9290304 | 2, +1 |
| instance (`executor="process"`) | `3069fab` | 0.9290304 | 0.28316846592 | 3, +1 |
| instance (thread) | fixed (`/5`) | 3.048 | 3.048 | 1, +0 |
| mapping (thread) | fixed | 3.048 | 3.048 | 1, +0 |
| instance (`executor="process"`) | fixed | 3.048 | 3.048 | 1 (in the child), +0 |

The old engine validated in four places:
1. at construction, by the node;
2. in `_validate_outputs`, which validated the instance's dump again;
3. in `_finish`, which built the upstream instance with `produces.model_validate`;
4. on every cache hit, again with `produces.model_validate`.

So even a mapping return reached consumers transformed twice.

**Mechanism and why.**
* **Validate once at the boundary.** A mapping goes through `produces.model_validate`. A
  returned instance is taken as it is, because it was validated when the node built it.
  This is pydantic's own rule: `revalidate_instances='never'` is the default. The record
  stores the instance's JSON dump; the stored format is unchanged.
* **Rebuild every later instance from that JSON with `restore_outputs`.** This covers
  consumers, cache hits, restarts, process results and `result()`. `restore_outputs`
  compiles the `produces` core schema without user-written before/after/wrap validators.
  pydantic's own conversions and stdlib callables are kept: `Path`, enums,
  `use_enum_values`, tuples and nested models. `model` nodes become a typed-dict, which
  keeps each model's own config such as `extra`, followed by `model_construct`.
  * Evidence for this step: a first version kept the `model` nodes, and the 0.3 validator
    still ran. pydantic-core reuses a complete class's prebuilt validator for `model` and
    `dataclass` nodes, whatever schema it is given.
  * The alternatives I rejected, and why:
    * pickling instances would load untrusted data;
    * a plain shallow `model_construct` leaves nested models as dicts and JSON forms
      unconverted;
    * re-running `model_validate` was the bug itself.
* **Two exactness checks fail loudly instead of serving a wrong value:**
  1. the rebuilt instance must dump to exactly the stored JSON;
  2. at the node boundary it must also equal the returned instance: same types and values
     at every level, including private attributes.

  A failure raises `OutputRoundTripError`, the node fails, and no record is written.
  Keeping or stripping a validator by its module is therefore safe even when the guess is
  wrong: a kept transform or a lost type conversion fails the node.
* **Tampered records are validated or rejected.** An edit without re-hashing still raises
  `CorruptResultError` from the content hash. A re-hashed edit is validated against
  `produces`: types, constraints, `extra` and exact round-trip. A failure raises
  `CorruptResultError` on run and on `result()`. There is a documented limit (graph.md):
  a re-hashed value that passes the schema is served, because user validators are not
  re-run on stored outputs. The store has no secret to sign with.
* **Key schema `/4` → `/5`.** The key document is unchanged, but `/4` records may hold
  doubly-validated outputs, so none may be reused.
* **Same defect on the input path, also fixed.** With `model_loader=None`, `_model_dict`
  re-validated a pydantic input instance through its own class. A validated `x = 3.048`
  reached the node as 0.9290304 (measured). That instance is now checked with
  `restore_outputs` instead.

  With a loader (the default), the loader is the only validation. It replaces the former
  own-class re-validation before the loader. For a validated `Aircraft` it re-runs
  validators whose canonical dump is a fixed point; `test_aircraft_validation_is_idempotent_on_its_canonical_dump`
  checks this.

**Tests** (`tests/test_graph_fix4d.py`, 26 passed; nodes in `tests/_fix4d_nodes.py`; exact
comparisons, no tolerance). The call counter is a file named by an environment variable.
A module-level list would be a global reached from the node, so R4-1 would put its contents
into the cache key and every call would change the key.

| Path | Assertion |
|---|---|
| fresh run, instance and mapping | 1 call; stored and consumer value `3.048` |
| process executor | 1 call, in the child; parent 0; values `3.048` |
| cache hit (persistent store), instance and mapping | 0 further calls; consumer and `result()` `3.048` |
| restart (3 processes, one store) | `executed executed 3.048 1`, then `cached executed 3.048 1`, then `cached cached 3.048 1` (cumulative count) |
| notebook (classes in `__main__`, `python -c`) | `executed executed 3.048 1`, then `cached executed 3.048 1` |
| tampered and re-hashed record: raw string, `ge=0` violated, extra field, missing field, `null` | `CorruptResultError` on run and on `result()` |
| tampered, re-hashed, schema-valid (5.0) | served as 5.0 with 0 calls (documented limit, pinned) |
| edited without re-hashing | `CorruptResultError` (integrity) |
| non-idempotent plain validator; private state set by a validator; `model_construct` with a raw string | node fails, no outputs |
| `use_enum_values`, nested models with `extra="forbid"`, `Path`, tuple, the full `Aircraft` schema | rebuilt equal, types kept, 0 validator calls |
| input instance with `model_loader=None` | node reads `3.048`; 1 call in total |

**Whole suite:** 647 passed, 1 xfailed (621 + the 26 new tests). The verifier r4 suites still pass unchanged:
`test_notebook_output_validator_change_reruns` and
`test_output_model_validator_edited_in_its_own_module_reruns` print `executed 3.048`.

**Edits to tests.**
* `verify_recheck2_keys.py::test_key_schema_enters_every_key` now expects `/5`.
* `test_graph_key3.py::test_key_schema_is_v4` is renamed `…_is_v5`.
* `test_graph_fix4.py::test_v3_records_are_explained_and_not_reused` now expects `/5`.

All three are version bumps only. The comment in
`verify_recheck2_keys.py::test_foreign_model_instances_are_validated_as_the_engine_model_type`
("models still re-validate through their own class") is now out of date. I left the
verifier's test unchanged; its assertions pass.

**Gate (O-R4-d).** `bash scripts/check.sh` (full, this branch, at `cfc6dd6`) passed. Copied
from its output:
* cargo fmt, clippy and test ok;
* ruff "All checks passed!";
* pytest "647 passed, 1 xfailed in 51.34s";
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

## Round-5 re-check (fix round 4 and O-R4-d)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-graph-r5`,
based on `feat/model-graph` at `7f84d08` (fix round 4: `327ee5a`, `5f55969`, `bcfac4e`,
`604dae9`; O-R4-d: `cfc6dd6`). Date 2026-12-10. No implementation file is changed in this
round. New suites: `tests/verify_model_r5_*.py` (helpers `tests/_verify_model_r5_*.py`).

### Expectations (written before any check was run)

All checks are exact: key equality, `executed`/`cached` outcomes, exception types, set
equality of log lines, and `type()`/`repr()`/bit-pattern equality of values. No numerical
tolerance applies, except the model's own in-plane tolerance of 1e-6 chord (`IN_PLANE_REL_TOL`),
which is probed at 0.5e-6 and 2e-6 chord, a factor of 2 on each side. The factor 2 keeps
both probes clear of rounding: chord × 1e-6 is exact to about 1e-22 m here.

**K: cache keys, R4-1 (contract: graph.md "Cache key", key schema `/5`).** A node whose
behaviour changes between two key computations (in-process change, or an edit between two
processes sharing a persistent `ResultStore`) is `executed`, never `cached`. The only
exceptions are routes graph.md lists under "Still not covered — bump `version`". Routes:
* **K1 PEP 660 editable install:** a `.pth` path plus a dist-info whose `RECORD` lists only
  the `.pth`. Expected: project code, so an edit of a sibling module between processes re-runs.
* **K2 legacy `setup.py develop` layout:** `<pkg>.egg-info` with `SOURCES.txt` and no
  `RECORD`, flat layout, the project root on `sys.path`. graph.md says editable installs and
  "distributions whose metadata lists no files" are project code. Expected: re-run after an
  edit of a sibling module between processes, and after a method is replaced at run time.
* **K3 namespace package** (no `__init__.py`): a class in it, and the package held as a value.
  Expected: project code, re-runs.
* **K4 C extension built in the project:**
  * a static type: "keyed by the digest of its binary", so a rebuild re-runs;
  * a heap type (`PyType_FromSpec`, as PyO3, nanobind and pybind11 make): same expectation;
  * a module-level C function: same expectation, because "upgrading an installed package that
    a node reaches re-runs it" and project code is not keyed by name.
* **K5 installed distribution** (a `--target` directory with `RECORD`), upgraded between
  processes (version and `RECORD` change): its Python class re-runs, and so does its C function.
* **K6 module on a `.pth`-added path** (no `RECORD`): project code, re-runs.
* **K7 run-time changes in other project modules:** a method replaced on the class by a third
  module; a method installed by an `__init_subclass__` hook; a `type()`-built class; a class
  with a metaclass that injects an attribute. Each re-runs.
* **K8 `importlib.reload`** of a project module after an on-disk edit, in the same process:
  re-runs.
* **K9 `functools.cache`:** a cached helper in another project module, reached through a
  helper class, whose referenced module constant changes: re-runs.
* **K10 pydantic validator:** a validator reading a module constant in the model's own module
  (`M_PER_FT`-style), with the constant changed at run time and between processes: re-runs.

**P: R4-2.** For a `produces` or helper pydantic model, each of the following changes the key:
* the body of a `field_validator` / `model_validator`;
* the body of a `field_serializer` / `model_serializer`;
* a `default_factory`;
* the body of a `computed_field`;
* a `model_config` entry (`str_strip_whitespace`, `ser_json_inf_nan`, `frozen`,
  `validate_assignment`);
* a generic model's parameter (`M[int]` vs `M[float]`);
* a validator of the type parameter of a generic model.

For an enum: a method body and `_missing_` each change the key.

**T: R4-3, exact-type tagging.** Each pair below gets different keys:
* subclasses of `int`, `float`, `str`, `tuple`, `list`, `dict` vs their base;
* a subclass of `numpy.float64` vs `numpy.float64`;
* a subclass of `ndarray` vs `ndarray`;
* `set` vs `frozenset`;
* `dict` vs `types.MappingProxyType`;
* the same dict with a different insertion order;
* `0.0` vs `-0.0`, as a class attribute and inside a container;
* `nan` vs `-nan` (`math.copysign` differs);
* NaN payloads that `struct.pack` tells apart, inside a Python float.

A pair is a defect when the node's output differs between the two values and the key does
not. A NaN payload that changes no output the test can produce is reported as an
observation, not a defect.

**S: store integrity, R4-4 to R4-7 (contract: approval-integrity threat model).**
* **S1 crash injection with my own fault points.** A new harness interposes on the real
  `os` calls made by the unmodified `fsutil` and store code. The round-4 harness instead
  re-implemented the primitives. Fault points:
  * `os.replace`: before and after;
  * `os.unlink` (the staged `log.creating`): before and after;
  * `os.write` on the append descriptor: before, 1 byte, half, all but the newline, after.

  Operations: `create`, `set_head`, `approve` and `reseal_log` (edited line). Also a second
  crash at every fault point of the recovery of every `create` and `set_head` crash state.
  Oracle: the round-4 C1–C4. Expected: no violation.
* **S2 `log.creating`.** A staged record crafted by text edits (all its fields are readable
  from `project.json`; no hash is computed) and dropped into a project:
  * with a log: never changes an event, a head or an approval;
  * in a project whose log and `log.head` were deleted: detected when the project has
    revisions or a head; otherwise the existing Known limit (deleted log of a revision-less
    project).
* **S3 head in the announced window.** A file-edit attack that leaves `project.json` naming
  the `previous` of the last `head_moved`, with `log.head` re-announcing that line (hashes
  read from `prev` fields), is restored to the logged head with a `log_recovered` record
  (noise, O-R4-a). It never moves the head without a `head_moved` event.
* **S4 Known limits.** Every attack above, and the round-4 attacks re-run by the existing
  suites, either is detected or is on the threat model's "Known limits" list. Every listed limit is
  undetected as described.

**O: O-R4-d, validators run exactly once.**
* **O1 call counts.** A value-transforming validator runs exactly once per produced output on
  every path: fresh run (thread and process executors; mapping and instance returns), the
  downstream input, a cache hit, a restart, a notebook (`python -c`), `result()`, and a
  `model_loader=None` input instance. Consumers, cache hits and `result()` see the produced
  value (`10 ft → 3.048 m`).
* **O2 rebuild soundness.** For each `produces` variant, the outcome is one of two:
  * the node fails at the boundary (`OutputRoundTripError` or pydantic `ValidationError`) and
    no record is written;
  * every later instance (consumer, cache hit in a new process, `result()`) is identical to
    the instance the node returned, judged by a check stricter than the engine's `_same`:
    `type()` at every level, `repr()`, `math.copysign` of floats, and `tzinfo` and
    `utcoffset()` of datetimes after adding 180 days.

  Variants:
  * nested models; plain, smart and discriminated unions (string and callable
    discriminators); `Optional`; aliases (`alias`, `validation_alias`, `serialization_alias`,
    `serialize_by_alias`);
  * `model_config` with `validate_assignment`, `frozen`, `extra="forbid"` and
    `extra="allow"`;
  * private attributes; non-invertible `field_serializer` / `model_serializer`;
    `computed_field`; `Field(exclude=True)`;
  * `datetime` (naive, UTC, fixed offset, `ZoneInfo`), `Decimal`, `Path`, `bytes`;
  * float round-trip (`0.1 + 0.2`, `5e-324`, `1.7976931348623157e308`, `-0.0`);
  * generic models.

  A wrong value served without an error is a defect.
* **O3 tampered results.** A record edited without re-hashing raises `CorruptResultError`. A
  record edited and re-hashed with a schema-valid value is served: the documented limit in
  graph.md "Limits". Any other undetected tamper that needs no hash computation, and so is
  in scope by the threat model's own criterion, is a defect.

**V: key schema `/4` → `/5`.** A record stored by an engine keyed `/4`, in a persistent store,
is never served to a `/5` engine: that engine executes the node. `status()` explains the
record as stale.

**M: model.**
* A `vertical_tail` that omits `symmetric`, with every section within 1e-6 chord of y = 0
  (probed at 0 and at 0.5e-6 chord), loads with `symmetric is False`: one fin with the
  single-fin area.
* Twin fins (y = 0.3 chord, and an outboard pair) keep `symmetric is True` and mirror.
* An explicit `symmetric: true`:
  * at 0.5e-6 chord emits exactly one `ModelWarning`;
  * at 2e-6 chord emits none;
  * at exactly y = 0 is rejected.
* `v_tail` and `other` on the centre line without `symmetric` are not silently made single.
* The canonical dump is a fixed point.
* `docs/modules/model.md` carries the "schema only" active-scope paragraph.

**E: test edits.** Each edit listed in "Edits to the reviewer's tests in this round" and in
the O-R4-d "Edits to tests" matches `git diff 993f52e..7f84d08 -- tests`. No other verifier
test changed. Each change follows from a fixed defect or a documented protocol change, and
no assertion of a still-open limit was weakened.

### Results

Environment: macOS 27.2 arm64 (APFS, case-insensitive), CPython 3.13.18 (uv-managed),
pydantic 2.14.4, numpy 2.5.5, Apple clang 21.0.0 (for the C-extension routes). Suite result
(copied from `uv run pytest -q tests/verify_model_r5_*.py`): **76 passed, 13 xfailed in
9.62 s**. Every xfail is `strict=True, raises=AssertionError` and names its defect. For each
one, the value its assertion fails on was read from a `--runxfail` run and is quoted below.
Where useful, a passing `…_evidence` test pins the current behaviour.

#### K: cache keys (R4-1)

| Route | Expected | Result | Test (`verify_model_r5_keys.py`) |
|---|---|---|---|
| K1 PEP 660 editable install (`.pth` path; `RECORD` lists only the `.pth`); K6 `.pth`-added path | re-run | **pass** `executed 1.0`, `executed 2.0` | `test_k1_pep660_editable_install_is_project_code` |
| K2 legacy `setup.py develop` / `egg_info` layout: `legpkg.egg-info/SOURCES.txt` beside the package, no `RECORD`; sibling module edited between processes | re-run | **hole → R5-1**: `executed 1.0`, `cached 1.0`. Origin `{"dist": "legpkg", "record": null, "file": …}` | `test_k2_legacy_develop_install_edited_between_processes_reruns`, `test_k2_origin_of_a_legacy_develop_install_evidence` |
| K2, a method replaced at run time | re-run | **hole → R5-1**: `(1.0, 1.0, 'cached')` | `test_k2_legacy_develop_install_patched_at_run_time_reruns` |
| K3 namespace package (class in it; the package held as a value) | re-run | **pass** | `test_k3_namespace_package_is_project_code` |
| K4 project C extension, static type, rebuilt | re-run | **pass** (binary digest) | `test_k4_project_c_extension_static_type_rebuilt_reruns` |
| K4 project C extension, heap type (`PyType_FromSpec`), rebuilt | re-run | **hole → R5-2**: `executed 1.0`, `cached 1.0` | `test_k4_project_c_extension_heap_type_rebuilt_reruns` |
| K4 project C extension, module-level C function, rebuilt | re-run | **hole → R5-2**: `executed 1.0`, `cached 1.0` | `test_k4_project_c_extension_function_rebuilt_reruns` |
| K5 installed distribution (`--target` directory, `RECORD`), static type, upgraded 1.0 → 2.0 | re-run | **pass** | `test_k5_installed_c_extension_static_type_upgraded_reruns` |
| K5, C function, upgraded | re-run | **hole → R5-2**: `executed 1.0`, `cached 1.0` | `test_k5_installed_c_extension_function_upgraded_reruns` |
| K7 a method patched from a third module; an `__init_subclass__` hook value; a metaclass-injected attribute; a `type()`-built class | re-run | **pass** (all four) | `test_k7_run_time_changes_in_other_project_modules_rerun` |
| K8 `importlib.reload` after an on-disk edit | re-run | **pass** (see the note below the table) | `test_k8_reload_after_an_edit_reruns` |
| K9 `functools.cache` helper whose module constant changes | re-run | **pass** | `test_k9_functools_cache_helper_constant_changes_rerun` |
| K10 validator module constant (0.3 → 0.3048), at run time and between processes | re-run | **pass**: `executed 3.0`, `executed 3.048` | `test_k10_*` (2 tests) |

Note on K8 (a defect of the test, fixed). The first final-gate run failed once with
`(1.0, 1.0, 'executed')`. The rewrite had the same length and the same mtime second, so
`importlib.reload` loaded the stale `.pyc`: the import system checks only mtime and size. The
key still changed, because the module digest is re-read, so the engine behaved correctly.
The test now removes `__pycache__` and changes the length, and it passed 5 consecutive runs.
The cross-process tests run with `PYTHONDONTWRITEBYTECODE=1`, so they are not exposed to this.

Probes (key documents printed with `node._canon`): `math.fsum` → `{"builtin": "math.fsum"}`
and `pydantic_core.to_json` → `{"builtin": "pydantic_core._pydantic_core.to_json"}`. Neither
carries an origin, whereas a Python stdlib function carries
`{"python": "cpython-3.13.18-final0"}`. `pydantic_core.SchemaValidator.__flags__` lacks
`Py_TPFLAGS_IMMUTABLETYPE`: PyO3 classes are mutable heap types. `aeroforge` reads no file
outside its package directory at run time (`model/schema.py` only *writes*
`schemas/aircraft.schema.json`), so the package-tree digest is complete.

**Is "packages whose install lists no files are hashed as project code" sound?** Only when
there is no file metadata at all. `importlib.metadata.Distribution.files` falls back from
`RECORD` to `installed-files.txt` and then to `SOURCES.txt`. A distribution without `RECORD`
can therefore still "list" files, and those files are keyed by origin with `record: null`
(R5-1). The case needs no installation: a stale `<pkg>.egg-info` beside a flat-layout
package suffices, with the project root on `sys.path` (the current directory for notebooks
and `python -c`).

#### P: pydantic and enum (R4-2): all pass

Each of these 13 items changes the key:
* `field_validator`, `model_validator` and `field_serializer` bodies;
* `default_factory`;
* `computed_field` body;
* `model_config` entries `str_strip_whitespace`, `ser_json_inf_nan`, `frozen` and
  `validate_assignment`;
* a generic parameter;
* a validator of a generic's type parameter;
* an enum method and `_missing_`.

Test: `test_p_pydantic_and_enum_items_change_the_key`.

#### T: exact-type tagging (R4-3)

| Pair | Result |
|---|---|
| subclasses of `int`, `float`, `str`, `tuple`, `list`, `dict`, `numpy.float64` and `ndarray` vs their bases; dict insertion order; `0.0` vs `-0.0` (alone and in a list); `1` vs `1.0` | **different keys** (`test_t_exact_type_pairs_get_different_keys`) |
| `set` vs `frozenset`; `dict` vs `MappingProxyType`; `nan` vs `-nan` | **shared key → R5-5**. Behaviour differs: a frozenset is hashable and a set is not; `math.copysign(1, -nan) = -1` |
| NaN payloads `0x7FF8000000000001` vs `…02` | shared key. Observation only: `struct.pack` differs, but no node output can carry a NaN (outputs must be finite) |

#### S: store integrity (R4-4 to R4-7, approval-integrity threat model)

| Check | Result |
|---|---|
| S1: the harness sees the real protocol | `create` = `.lock` created, then `replace log.creating`, `replace project.json`, `replace log.head` (announce), `replace log.jsonl`, `replace log.head` (move), `unlink log.creating`; `set_head` = announce, `write log.jsonl`, `replace project.json`, move (R4-5 window) |
| S1: crash at every os-level fault point | **C1–C4 hold** for `create` (13 states), `set_head` (11), `approve` (11) and `reseal_log` (8). Every `reseal_log` state completes with one more reseal, keeps the uninterrupted prefix, and its archive equals the damaged log |
| S1: a second crash at every fault point of the recovery of each first crash | **C1–C4 hold**: `create` 58 states, `set_head` 60 states |
| S1: the oracle is not vacuous with this injector | planted states (staged record removed by hand; announced `head_moved` line cut while `project.json` already moved) are reported |
| S2: crafted `log.creating` in a project with a log | events, head and approvals unchanged; the file is removed on open without a record (O-R5-e) |
| S2: crafted stage with another name | `LogIntegrityError`, writes fail closed |
| S2: log and `log.head` deleted, crafted stage, project with a revision | detected |
| S2: the same in a revision-less project | rebuilt as `project_created` + `log_recovered`, head `null`: the existing Known limit (deleted log of a project with no revisions and no head) |
| S3: `project.json` head set to the last `head_moved`'s `previous`; `log.head` re-announces that line (0 or 2 trailing events, hashes read from `prev` fields) | restored to the logged head, with one `log_recovered` (`complete_head_move`) and no other change (noise, as O-R4-a) |
| S3: head edit without re-announcing | detected |
| S4: Known limits | No new undetectable attack was found. The listed limits are still undetected: the round-4 suites, re-run by the gate, still pass, and so does the implementer's twin-copy pin. Nothing listed is detected. |

In total: 161 os-level crash states, with no violation.

#### O: O-R4-d

**O1: call counts (all pass, exact).**
* Fresh run: `instance`, `mapping` and `executor="process"` returns.
* Cache hit with the consumer re-run, and `result()`: stored 3.048, consumer 3.048,
  validator calls `1` on every path. For the process run, the call is in the child.
* Restart across 3 processes: `executed executed 3.048 1`, `cached executed 3.048 1`,
  `cached cached 3.048 1`.
* Notebook (`python -c`): `executed executed 3.048 3.048 2`, then
  `cached executed 3.048 3.048 3`. That is one producer call plus one call per consumer run;
  the consumer validates its own mapping.
* `model_loader=None` input instance: the node reads 3.048, with 1 call in total, also after
  `status()`.

**O2: rebuild.** Outcome per variant, copied from `test_o2_outcomes_table`:

| Variant | Outcome |
|---|---|
| nested model, list, `Optional`; discriminated union (string, callable); aliases; `serialize_by_alias`; `validate_assignment`; `extra="allow"`; `computed_field`; `model_serializer` adding a key; `str`/`Path`/`bytes`/naive `datetime`/float extremes (`0.1+0.2`, `5e-324`, `1.7976931348623157e308`); generic | **identical**: consumer, cache hit and `result()` match the produced instance exactly (type, order, bits, `repr`) |
| smart union of same-shape models; private `threading.Lock`; non-invertible `field_serializer`; scaling `model_serializer`; `Field(exclude=True)` set by the node | **boundary error** `OutputRoundTripError` (loud, no record) |
| `extra="forbid"` + `computed_field` | **boundary error** `ValidationError` (loud; the computed key is "extra" on restore) |
| `dict[str, float]` output `{"z": 1e16, "y": -1e16, "a": 1.0}` | **wrong order served → R5-3a**. The fresh consumer sees `z, y, a`; the cache-hit consumer and `result()` see `a, y, z`. A left-to-right sum gives 1.0 fresh and ≠ 1.0 on the hit. No error. |
| `-0.0` | **R5-3b**: served as `0.0` on every path (`/x: float -0.0 != 0.0`) |
| `ZoneInfo("Europe/Paris")` datetime | **R5-3b**: served as `TzInfo(3600)`. A UTC offset taken 180 days later differs |
| fixed-offset datetime (+05:30) | **R5-3b**: served as `TzInfo(19800)`; `tzname()` changes from `UTC+05:30` to `+05:30` |

Two ordinary models also make a node uncacheable (R5-6), so they never reach a cache hit.
`implementation_identity` reports:
* `frozen=True`: "cannot canonicalise a operator.itemgetter" (pydantic's generated `__hash__`);
* `PrivateAttr(default_factory=dict)` with derived state in `model_post_init`, the pattern
  graph.md recommends: "cannot canonicalise a pydantic_core._pydantic_core.PydanticUndefinedType".

**Can a wrong value be served without `OutputRoundTripError`?** Yes (R5-3). The boundary
check `_same` compares with `==`, so `-0.0 == 0.0` and two datetimes at the same instant pass,
and canonical JSON itself normalises `-0.0`. The cache-hit path checks only that the dump
round-trips, and the persistent store writes sorted keys, so dict order changes after a hit.
Every other variant is either identical or fails loudly at the boundary.

**O3: tampering.**
* An edit without re-hashing raises `CorruptResultError` (pass).
* A re-hashed schema-valid value (5.0) is served: the documented limit, pinned (pass).
* **Not the only gap → R5-4.** Copy record A's file over record B's, and change only the
  envelope's `"key"` text from A's key to B's. No hash is computed: both keys are readable
  from the file names, `refs/` and the records. Model B is then served A's output
  (`('cached', 1.0)` for input 2.0). `content_sha256` covers `record` but not the envelope
  `key`, and neither `ResultStore._read` nor the engine compares `record.key` (which *is*
  hashed) with the key requested.

**V: `/4` → `/5`.** A record written by a `/4` engine into a persistent store is not served
to the `/5` engine: `status()` is `stale` with a different key, `run()` executes it, and
`result()` returns the `/5` record (`test_v_schema_4_records_are_not_reused`, pass).

#### M: model (all pass, `verify_model_r5_model.py`, 11 tests)

* A `vertical_tail` without `symmetric` at y = 0 and at 0.5e-6 chord is loaded as
  `symmetric=False`, with no warning and the single-fin area.
* Twin fins at y = 0.3 chord stay symmetric, with exactly twice the half area.
* Explicit `symmetric: true`:
  * at 0.5e-6 chord: exactly 1 `ModelWarning`;
  * at 2e-6 chord: 0;
  * at y = 0: rejected.
* The tolerance uses the largest chord (0.8e-6 × root chord: single).
* `v_tail` and `other` on the centre line are rejected, not silently made single.
* The canonical dump is a fixed point (`symmetric: false` written).
* `docs/modules/model.md` has the active-scope paragraph with the four schema-only classes.

#### E: test edits

`git diff 993f52e..7f84d08 -- tests` touches five verifier files:
`verify_model_r4_keys.py`, `verify_model_r4_recovery.py`, `verify_model_r4_crash.py`,
`verify_recheck2_keys.py` and `verify_recheck_fixes.py`. No `_verify_*` helper changed.
* **11 xfail markers removed** (keys 6, recovery 4, crash 1), with bodies unchanged. Each test
  now passes in the gate. **Legitimate.**
* **10 `…_pinned` tests removed** (keys 6, recovery 3, crash 1). They asserted the defect
  behaviour; the former xfails assert the fix. **Legitimate.**
* **`test_documented_exclusions_really_are_not_covered`:**
  * The two module-in-closure routes now expect `executed`, because a module held as a value
    is hashed by content, as graph.md says.
  * The exclusions are still checked through a module *global* chain and through
    `globals()[...]`, and both are `cached`, as documented.
  * **Legitimate.** One residual: `getattr` on an object the walk does not otherwise reach
    is no longer exercised (O-R5-f).
* **`test_crash_points_cover_every_write`:** the head move's file order now follows the
  documented R4-5 window. **Legitimate.**
* **`test_oracle_detects_planted_violations`:** the store now detects the planted head move
  itself. The oracle's C2 branch is still shown non-vacuous, through a pre-head the project
  never had. **Legitimate**; my S1 oracle check plants an independent head violation as well.
* **`test_key_schema_enters_every_key`** (`/5`), **`test_graph_key3.py::test_key_schema_is_v5`**
  and **`test_graph_fix4.py::test_v3_records_are_explained_and_not_reused`**: version bumps
  only. **Legitimate.** The last one uses an empty store, so it shows the explanation, not
  non-reuse. V above checks non-reuse.
* **`test_log_tail_truncation_detected_unless_head_also_rewritten`:**
  * the former limit case is now expected to raise;
  * the remaining limit is still characterised, with a trailing service event;
  * matches the threat model's revised wording. **Legitimate.**
* **`test_project_log_recovery.py::test_crash_after_head_event_before_project_json`:**
  recovery now completes the move and records it. **Legitimate** (protocol change).
* **Stale comment (O-R5-c):** `verify_recheck2_keys.py` lines 831–832 say "models still
  re-validate through their own class". Since O-R4-d they are checked by `restore_outputs`
  instead; the assertions are unaffected.

### Defects

| ID | Severity | Location | Defect | Recommended fix | Test (strict xfail) / evidence |
|---|---|---|---|---|---|
| R5-1 | **major** (C1 residual; stale results in an ordinary layout) | `graph/node.py:528-531` (`_compute_origin` → `_dist_of_file`, which trusts `Distribution.files`; that falls back to `SOURCES.txt` / `installed-files.txt`) | Project code beside an `*.egg-info` without `RECORD` (a flat layout after `setup.py develop`, `egg_info` or an old `pip install -e`) is keyed by origin. The key covers only the class's own file digest, and `record` is `null`. A sibling module edited between processes, or a method replaced at run time, serves the stale result. graph.md says editable installs and "distributions whose metadata lists no files" are project code. | Key a module by origin only when its distribution has a `RECORD` and the file lies in a site or `--target` directory; anything else is project code. Also list "hand edits of *other* files of an installed distribution" under "Still not covered" (`RECORD` does not change on a hand edit). | `verify_model_r5_keys.py::test_k2_legacy_develop_install_edited_between_processes_reruns`, `::test_k2_legacy_develop_install_patched_at_run_time_reruns` / `::test_k2_origin_of_a_legacy_develop_install_evidence` |
| R5-2 | **major** for project extensions, minor for installed and stdlib ones (C1 residual; docs contradict) | `graph/node.py:706-713` (`BuiltinFunctionType` → qualified name only; ufuncs likewise, `:738-742`), `:348-349` and `:911-916` (C-ness decided by `Py_TPFLAGS_IMMUTABLETYPE`) | C functions and numpy ufuncs are identified by name with no origin. Rebuilding a project extension, upgrading an installed distribution (version and `RECORD` change) or a Python patch release leaves the key unchanged. Heap types from `PyType_FromSpec` (PyO3, nanobind, pybind11) in a project extension are walked like Python classes: their C methods are hashed by name, and the binary digest graph.md promises for "a C type of project code" is never taken. graph.md says "Upgrading an installed package that a node reaches re-runs it". | Add the origin of `fn.__module__` (project code: the module's binary digest) to builtin functions and ufuncs. Treat classes whose methods are all C descriptors, or whose module file is an extension, as C types. Or list these routes under "Still not covered". | `::test_k4_project_c_extension_heap_type_rebuilt_reruns`, `::test_k4_project_c_extension_function_rebuilt_reruns`, `::test_k5_installed_c_extension_function_upgraded_reruns` |
| R5-3a | **major** (O-R4-d invariant; reproducibility) | `project/results.py:51-53` (envelope is canonical JSON, keys sorted) vs `graph/engine.py:1142` (fresh: insertion order); `restore_outputs` compares normalised dumps order-insensitively (`engine.py:556-557`) | Dict-valued outputs reach consumers in the produced order on a fresh run, but in sorted key order after a persistent-store hit and from `result()`, with no error. graph.md (R4-3) itself says iteration order is behaviour. Downstream results therefore differ between a fresh and a cached run (left-to-right sum 1.0 vs ≠ 1.0). Invariant 8 ("consumers, cache hits and `result()` all see the instance the node produced") fails. `MemoryStore` keeps the order, so only projects are affected. | Make the stored outputs order-preserving: hash a canonical copy but store `outputs` unsorted, or store dicts as pair lists. Alternatively require and check sorted keys at the boundary, so that an unsorted dict output fails with `OutputRoundTripError`. | `verify_model_r5_outputs.py::test_o2_wrong_value_is_never_served[dict key order]` / `::test_o2_served_value_differs_from_the_produced_one_evidence[dict key order]` |
| R5-3b | minor | `graph/engine.py:566-586` (`_same` uses `==` for floats and datetimes); `model/canonical.py` (`-0.0` → `0.0`) | `-0.0` is served as `0.0`. A `ZoneInfo` datetime is served with a fixed offset (different UTC offset 180 days later). Fixed-offset and `timezone.utc` tzinfo become pydantic `TzInfo`, whose `tzname()` differs. No error on any path. | Compare floats by bit pattern and datetimes by tzinfo type and offset in `_same`, so these fail loudly; or document them under "Limits". | `::test_o2_wrong_value_is_never_served[-0.0 / ZoneInfo datetime / fixed-offset datetime (tzname)]` |
| R5-4 | minor (integrity claim; in scope by the threat model's own criterion, since no hash is computed) | `project/results.py:57-63` (`content_sha256` covers `record` only); `engine.run` / `result` never compare `record.key` | A record copied over another key's file, with only the envelope `"key"` text edited, is served for that key: the result of different inputs. graph.md "Limits" says an edit without re-hashing is detected, and Invariant 3 says `result()` never returns a value computed for different inputs. | Check `rec["key"] == key` in `ResultStore._read`: the record's key is inside the hashed content. A one-line fix. | `::test_o3_record_moved_to_another_key_is_rejected` / `::test_o3_record_moved_to_another_key_evidence` |
| R5-5 | minor | `graph/node.py:656-678` | `set`/`frozenset` share the tag `set`, `dict`/`MappingProxyType` share `dict`, and `nan`/`-nan` share `nan` (`float.hex` drops a NaN's sign). graph.md says data is hashed "by value and exact type". | Tag `frozenset` and `mappingproxy` separately, and hash NaN by its bit pattern. | `verify_model_r5_keys.py::test_t_set_frozenset_mappingproxy_and_nan_sign_are_tagged_exactly` |
| R5-6 | minor (never a wrong value; always re-runs) | `graph/node.py:925-932` (private-attribute defaults: `PydanticUndefined`); `_class_attrs` reaching a frozen model's generated `__hash__` (`operator.itemgetter`) | A `produces` or reached model with `frozen=True`, or with a `PrivateAttr(default_factory=…)` (graph.md's recommended home for derived state), makes every node that reaches it uncacheable, together with its descendants. | Canonicalise `PydanticUndefined` as a sentinel, and `operator.itemgetter`/`attrgetter` by their arguments, or skip pydantic-generated `__hash__`. | `verify_model_r5_outputs.py::test_r5_6_ordinary_produces_models_are_cacheable[2]` / `::test_r5_6_uncacheable_reasons_evidence` |

Observations (not defects):
* **O-R5-a.** A dataclass instance used as a class attribute or global (a frozen config
  object, for example) makes the node uncacheable ("cannot canonicalise a `…Cfg`"). It is
  covered by graph.md's "an arbitrary object", so it is safe. Hashing dataclass instances by
  class and fields would make a common pattern cacheable.
* **O-R5-b.** Some models cannot be produced at all; they fail loudly at the boundary, which
  is safe:
  * `extra="forbid"` plus a `computed_field` (`ValidationError`);
  * a private `threading.Lock` (`OutputRoundTripError`: `_same` compares locks by identity).
* **O-R5-c.** Stale comment in `verify_recheck2_keys.py:831-832`; see E.
* **O-R5-d.** NaN payloads share a key; no output can carry a NaN.
* **O-R5-e.** A crafted `log.creating` in a project that has a log is deleted on open without
  a record. No event, head or approval changes.
* **O-R5-f.** `test_documented_exclusions_really_are_not_covered` no longer exercises
  `getattr` on an unreached object. The `globals()[...]` case still covers dynamic access.
* **O-R5-g (environment).** This worktree's `.venv` was built by `uv sync` with a uv-managed
  CPython 3.13.18 found under another worktree's cache
  (`.worktrees/desktop/desktop/.cache/python/`). Deleting that worktree would break this
  venv. This does not affect the code.

### Docs

| Claim | Verdict |
|---|---|
| graph.md: other modules' classes hashed by content; stdlib, platform and distributions by origin; editable installs are project code | **True** for PEP 660 editable installs, namespace packages, `.pth` paths, reloads, run-time patches, metaclasses, hooks and `type()` classes. **Not true** for egg-info layouts without `RECORD` (R5-1) |
| graph.md: a distribution whose metadata lists no files is hashed as project code (sound) | **Sound only without any file metadata**; `SOURCES.txt` / `installed-files.txt` count as file lists (R5-1) |
| graph.md: a C type of project code is keyed by its binary; upgrading an installed package re-runs | **True for static types**; **not true** for heap types and C functions or ufuncs (R5-2) |
| graph.md: pydantic core schema (validators, serializers, default factories, computed fields, config, generics) and enum hooks enter the key | **True** (P, K10) |
| graph.md: data by value and exact type | **True** for builtin and numpy subclasses, `-0.0` and dict order; **not** for `set`/`frozenset`, `dict`/`mappingproxy` or the NaN sign (R5-5) |
| graph.md: outputs validated exactly once; Invariant 8 | **Call counts true** on every path (O1); "consumers, cache hits and `result()` all see the instance the node produced" **not true** for dict order after a persistent hit, `-0.0` or tzinfo (R5-3) |
| graph.md "Limits": a re-hashed value is served; edits without re-hashing are detected | **Re-hashed: true**. **Not the only gap**: a record moved to another key with an edited envelope key is served (R5-4) |
| graph.md: `/4` records are not reused | **True** (V) |
| Threat model: announce, append, move; create write-ahead via `log.creating`; head move inside the window; recovery adopts only crash leftovers | **True**: 161 os-level crash states (S1); S2; S3 |
| Threat model Known limits | **Complete and honest** for every attack tried this round (S2 and S3 add none). Each listed item is still undetected (round-4 suites pass in the gate) and nothing listed is detected |
| model.md: centre-line fin, `ModelWarning` band, active-scope "schema only" | **True** (M) |

### Recommendation

**Statuses.**
* **`model`:** no open defect. The centre-line-fin follow-up and the `ModelWarning` band are
  verified independently (M). `model.aircraft` can move to **numerically verified**, since M4
  and its follow-up are closed.
* **`project` (revision store and log):** across rounds 3–5, independent harnesses checked:
  * 663 crash states with re-implemented primitives;
  * 161 crash states at the real `os` calls;
  * the approval-integrity attack set.

  The Known limits are complete and honest. **Numerically verified** for the revision store
  and log within the approval-integrity threat model. Two conditions:
  * the Windows `msvcrt` lock path is still untested (update 2026-12-13: it has since passed on
    Windows x64 and arm64 in [run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476): `msvcrt` exclusion between processes,
    a blocking wait and release by a killed holder in `tests/test_windows_only.py`, and the
    project-store tests, which take the project lock through it; this report's status is
    unchanged);
  * R5-4 (minor) is open in the result store (`project/results.py`).
* **`graph`:** stays **implemented** until R5-1, R5-2 and R5-3a are resolved. Then it is
  eligible for numerically verified, with R5-3b, R5-5 and R5-6 listed as minor.

**PR #18: do not merge as is.** Fix round 4 and O-R4-d are real:
* R4-1 to R4-7 are fixed for every route tried in round 4;
* validators run exactly once on every path;
* `/4` records are not reused;
* the store held at every injected crash and against every file-edit attack.

Three new holes do the thing round 4 blocked on: they serve a result that differs from what
the current code would produce, silently, in ordinary situations (violating AeroForge's accuracy policy). Each needs the fix
named in the table, or, where stated, documentation instead:
1. **R5-1** (fix; about five lines). A stale `*.egg-info` beside a flat-layout package makes
   project code "installed", so sibling edits and run-time patches are served stale results.
   graph.md promises the opposite, so documentation is not an option here.
2. **R5-2** (fix, or list under "Still not covered — bump `version`", the option round 4
   accepted). This covers rebuilt project extensions (PyO3/nanobind heap types, C functions)
   and C functions or ufuncs of upgraded distributions. It also corrects graph.md's "a C type
   of project code is keyed by its binary" and "upgrading an installed package re-runs it".
3. **R5-3a** (fix, or at least make it loud). Dict-valued outputs change iteration order after
   a persistent cache hit, so cached and fresh runs give different downstream results. A
   minimum acceptable change is a boundary check that fails dict outputs the store cannot
   reproduce in order, with `OutputRoundTripError`, plus a graph.md note.

R5-4 is a one-line fix and should go in the same round, but it does not block: it needs a
deliberate edit of `results/`. R5-3b, R5-5 and R5-6 are minor and can follow the merge. A fix
for R5-1, R5-2 or R5-5 changes `impl.code` and should bump the key schema to `/6`. `/5`
results are then recomputed once.

**What #18 gates (#20, #27, #29, #31, #28, #32, #34).** No open defect changes a public API:
`AnalysisNode`, `NodeSpec`, `Engine`, `Project` and the model schema stay as they are. The
fixes are internal to `graph/node.py`, `graph/engine.py` and `project/results.py`.
* **Can proceed now:** review of all seven PRs against #18's current API, and rebases onto
  #18 after its fix round, with no code changes expected.
* **Must not merge before #18:** all seven, which build on #18.
* **Additional condition for #29 (analyses) and #31 (service):** if their nodes emit
  dict-valued outputs that other nodes iterate (component breakdowns keyed by id, following the
  canonical id-keyed map schema), they must not rely on cached results until R5-3a is fixed. Otherwise
  fresh and cached runs disagree.
* **#20 and #34 (solver adapters):** they reach AeroSandbox and NeuralFoil as Python code,
  which is keyed by distribution version, and external solvers through the solver id and
  version, so R5-2 touches them only where a node calls a numpy ufunc or a C function
  directly.
* **#27, #28 and #32:** affected only by the merge order.

The critical path is one small fix round on #18, then a targeted re-check of R5-1, R5-2 and
R5-3a: the existing strict xfails become passing tests.

**Gate.** `bash scripts/check.sh` (full, this branch, at `6c714b3`) passed. A re-run at
`37c6a48` failed once, on the K8 test defect described under K; it was fixed in the next
commit. The final gate result is recorded in the commit that follows this report. Copied from its output:
* cargo fmt, clippy and test ok;
* ruff "All checks passed!";
* pytest "723 passed, 14 xfailed in 50.79s": 647 + 76 new passed; the 13 new strict xfails
  plus the kept round-3 xfail;
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

**Final gate.** `bash scripts/check.sh` (full, this branch, at `c8f515d`) passed. Copied from
its output:
* cargo fmt, clippy and test ok;
* ruff "All checks passed!";
* pytest "723 passed, 14 xfailed in 41.87s";
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

This commit changes only this report.

## Implementer resolution of round 5 (fix round 5)

Branch `feat/model-graph`, with the verifier's `verify/model-graph-r5` (`eca0d38`) merged.
Environment: macOS 27.2 arm64 (APFS, case-insensitive), CPython 3.13.7, pydantic 2.14.4,
numpy 2.5.5, SciPy, Apple clang 21.0.0 (for the C-extension routes). Cache-key schema:
`aeroforge.graph.key/6`. Every number below is copied from test or script output.

Results:
* `uv run pytest -q tests/verify_model_r5_*.py`: **82 passed** (was 76 passed, 13 xfailed).
  All 13 strict xfails now pass; their markers were removed with bodies unchanged. The 7
  evidence tests that asserted the defects' behaviour were removed (see the table of edits).
* `tests/verify_*.py`: **428 passed, 1 xfailed** (the kept round-3 xfail).
* New regression suite `tests/test_graph_fix5.py` (helper `tests/_fix5_nodes.py`): **26 passed**.
* Whole suite: **755 passed, 1 xfailed**.
* Gate: see the last line of this section.

| # | Status | Fix | Tests |
|---|---|---|---|
| R5-1 (major) | **fixed** | A module counts as installed only if a distribution on `sys.path` has a `RECORD` that lists the module's file **with a hash its current content matches** (`_dist_of_file`, which reads `RECORD` itself instead of `Distribution.files`, which falls back to `SOURCES.txt` / `installed-files.txt`). Anything else is project code, hashed by content: a stale `*.egg-info` beside a flat layout, an editable install, an entry without a hash, a hand-edited installed file. graph.md says so, and lists hand edits of *other* files of an installed distribution under "Still not covered". | both former xfails (`test_k2_legacy_develop_install_edited_between_processes_reruns`, `…_patched_at_run_time_reruns`); `test_graph_fix5.py::test_stale_egg_info_without_record_is_project_code`; `test_graph_fix4.py::test_installed_distribution_classes_are_keyed_by_version_record_and_file` (now also a hand edit after installation and an entry without a hash: both project code) |
| R5-2 (major) | **fixed** | Compiled code is keyed by the **binary that defines it**. The defining module is found from the object: a C function's `__self__` module; for a static C type, the binary whose data segment holds the type object (`dladdr`; `GetModuleHandleExW` on Windows, not exercised here); the extension module a heap type names; otherwise every loaded extension module that holds the object, matched by identity (same top-level package first). Its identity is the interpreter version and implementation (builtins, stdlib), AeroForge's package tree (contains its PyO3 binary), the distribution's name, version, `RECORD` hash and the binary's digest, which must match `RECORD` (installed), or the binary's SHA-256 (project). Heap types (PyO3, nanobind, pybind11) are recognised as compiled by C descriptors bound to them, a C `__new__`, or an extension module as their module. Cython and pybind11 functions are attributed the same way. **Unattributable compiled code makes the node uncacheable with a one-time `CacheWarning`**: chosen over an environment fingerprint on the census below. | the 3 former xfails (`test_k4_…_heap_type_rebuilt_reruns`, `test_k4_…_function_rebuilt_reruns`, `test_k5_…_function_upgraded_reruns`); `test_graph_fix5.py`: numpy types, ufuncs (public and private) and functions keyed by numpy's binary; heap-type detection (a PyO3 class yes; slotted, plain and frozen-pydantic classes no); unattributable code is uncacheable with exactly one warning; Cython and pybind11 functions keyed by SciPy's binaries; no lazily loaded module is imported by a key computation |
| R5-3a (major) | **fixed** | Stored outputs keep their produced form: the result envelope is written in the exact JSON form (`exact_json`: insertion order, `-0.0` kept) and its `content_sha256` covers that exact text, so key order is bound by the hash. Sorting stays only in the canonical form used for keys and ids. `restore_outputs` compares the stored and rebuilt JSON exactly (key order and sign of zero), and the boundary check `_same` compares float bits and dict order. Records written before this round (sorted keys, no `-0.0`) have identical exact and canonical text, so they still verify; they are never served anyway (`/6`). | former xfail `test_o2_wrong_value_is_never_served[dict key order]`; `test_graph_fix5.py`: **bit-identical downstream results fresh, on a cache hit, after a restart in a new process and from `result()`**, for a flat dict, nested dicts, a dict in a nested model, dicts in a list and `extra` fields (left-to-right sums compared by `float.hex`); the stored file holds the produced order; a reordered or sign-flipped stored value raises `CorruptResultError` |
| R5-4 (minor) | **fixed** | Every `ResultStore` read checks, against the key asked for, the envelope key, the record's own `key` field (inside the hashed content) and the hash. The engine checks `record.key` again for every store, `MemoryStore` included, in `run()`, `result()` and `status()`. A failed check raises `CorruptResultError`. | former xfail `test_o3_record_moved_to_another_key_is_rejected`; `test_graph_fix5.py`: `MemoryStore` swap (run, result, status), `ResultStore` key check |
| R5-3b (minor) | **fixed** | `-0.0` is stored and restored exactly. `_same` requires the same time-zone object (type and value), wall fields and `fold`. JSON restores a pydantic `TzInfo`, so a `ZoneInfo` or `datetime.timezone` datetime now **fails at the boundary** with `OutputRoundTripError` instead of being served changed. A zone is not representable in the stored ISO string, so outputs carrying one are refused loudly. Naive datetimes and `TzInfo` datetimes (parsed from ISO strings) round-trip exactly. No AeroForge output model has a datetime field. | former xfails `test_o2_wrong_value_is_never_served[-0.0 / ZoneInfo datetime / fixed-offset datetime (tzname)]`; `test_graph_fix5.py` (`-0.0`; `ZoneInfo`, `timezone.utc`, fixed offset refused; `+05:30`, `Z` and naive served identically) |
| R5-5 (minor) | **fixed** | Exact tags: `frozenset` vs `set`, `mappingproxy` vs `dict`. A NaN keeps its sign (`nan` / `-nan`) in values, float subclasses and code constants. NaN payload bits beyond the sign are not kept: the brief allowed "sign or payload bits", and the verifier's passing `test_t_behaviour_of_the_shared_pairs` pins payload sharing as observation O-R5-d (no output can carry a NaN). | former xfail `test_t_set_frozenset_mappingproxy_and_nan_sign_are_tagged_exactly`; `test_graph_fix5.py::test_exact_tags_for_sets_mappings_and_nan_sign` |
| R5-6 (minor) | **fixed** | `PydanticUndefined` is hashed as a sentinel; `operator.itemgetter`, `attrgetter` and `methodcaller` (a frozen model's generated `__hash__`) by their arguments. Restoring a model runs `model_construct`, which runs `model_post_init` once per instance, so private state it derives is re-derived on every restore, while validators still run exactly once (O-R4-d). Frozen models restore the same way. | both former xfails (`test_r5_6_ordinary_produces_models_are_cacheable[…]`); `test_graph_fix5.py`: frozen and `PrivateAttr(default_factory)` producers executed, then cached, and restored identical (`repr` and private state); one `model_post_init` per instance; `frozen` and the factory still enter the key |
| Key schema | **`/6`** | `/5` keys could be shared by code that behaves differently (R5-1, R5-2, R5-5), and `/5` records may hold sorted dicts and `0.0` for `-0.0` (R5-3). | `test_graph_fix4d.py::test_key_schema_is_v6_and_older_records_are_never_served` (extended): a `/5` engine fills a persistent store; the `/6` engine reports both nodes stale, executes both, caches nothing, and `result()` returns `/6` records |
| O-R5-c | **fixed** | The stale comment at `verify_recheck2_keys.py:831-832` now says a model instance is checked by `restore_outputs` against its own schema, without re-running its validators. Comment only. | — |
| O-R5-a | **improved** | Dataclass instances (a frozen config object) are hashed by class and fields instead of making the node uncacheable. | `test_graph_fix5.py::test_dataclass_instances_are_cacheable_and_value_sensitive` |

**Compiled-code census (evidence for the uncacheable choice).** A script imported numpy,
SciPy (`special`, `linalg`, `integrate`, `optimize`), pydantic, pydantic-core, AeroForge,
AeroSandbox, NeuralFoil, CasADi and matplotlib, 1456 modules in all. It then canonicalised
every compiled object found in a module namespace:

| Kind | Attributed to a file | Unattributable | Uncacheable for another reason |
|---|---|---|---|
| C functions | 2735 | 12 | 13 |
| C types | 963 | 46 | 0 |
| numpy ufuncs | 481 | 0 | 0 |
| Cython functions | 941 | 0 | 1 |

The 58 unattributable objects:
* the six codec error handlers (`codecs.strict_errors`, …), which name no module;
* six SciPy `_uarray` backend functions;
* the 46 `numpy.dtypes.*DType` classes, which numpy creates at run time.

Node code rarely reaches any of them. Keying them by an environment fingerprint would re-run
such nodes after any unrelated install. Making them uncacheable, with a warning, keeps every
key exact at little cost.

The 14 "other" objects are methods bound to stateful objects (a `random.Random`, a compiled
regex) and one Cython function whose default is a pyarrow `DataType`. All were uncacheable
before this round too.

**Hashing cost** (median of 15 fresh processes, warm OS page cache):

| Item | Size (bytes) | First digest in a process | Cached lookup |
|---|---|---|---|
| AeroForge PyO3 binary `_core.abi3.so` | 443 584 | 0.23 ms | 10.9 µs |
| numpy `_multiarray_umath` binary | 3 932 232 | 1.62 ms | 12.4 µs |
| identity of `np.add` (metadata lookup, `RECORD` parse and verification, binary digest) | — | 7.9 ms | 2.7 µs |
| AeroForge package-tree digest (includes `_core.abi3.so`) | — | 1.87 ms | (once per process) |

Digests are cached per process by `(path, inode, device, size, mtime_ns, ctime_ns)`, read
with `fstat` on the descriptor that is hashed.

`compute_inputs` on the 32-node test graph took a median of 9.65 ms on this branch, against
8.95 ms for `7f84d08` (key schema `/5`). Each figure is the median of the per-process medians
of 8 interleaved process pairs, each process making 20 calls; load average 11–22.
`test_identity_cost_is_small` (bound 50 ms) passes.

**Store format.** Records are now written with keys in insertion order (they were sorted).
A `results/` file that is not valid JSON now raises `CorruptResultError`; it used to raise
`json.JSONDecodeError`.

### Edits to the reviewer's tests in this round

| Test | Edit | Why |
|---|---|---|
| 13 strict xfails: `verify_model_r5_keys.py` (6) and `verify_model_r5_outputs.py` (7, under 3 markers) | marker removed, body unchanged | fixed |
| `verify_model_r5_keys.py::test_k2_origin_of_a_legacy_develop_install_evidence`; `verify_model_r5_outputs.py::test_o2_served_value_differs_from_the_produced_one_evidence` (4 cases), `::test_r5_6_uncacheable_reasons_evidence`, `::test_o3_record_moved_to_another_key_evidence` | removed, with the import of `node_mod` that only the first used | They assert the defects' behaviour (an origin with `record: null`; a changed value served; the two uncacheable reasons; B served A's result), which no longer occurs. Their strict-xfail counterparts assert the fix and pass. Keeping them would fail the gate. This follows the round-4 precedent for `…_pinned` tests. The brief said to change only markers; no test was found to be wrong, but these could not be kept passing once the defects were fixed. |
| `verify_model_r5_outputs.py::test_v_schema_4_records_are_not_reused` | expected `KEY_SCHEMA` `/5` → `/6` | key schema bump (the brief asked for `/6`) |
| `verify_recheck2_keys.py::test_key_schema_enters_every_key` | expected `/5` → `/6` | key schema bump |
| `verify_recheck2_keys.py` lines 831–832 | comment only (O-R5-c) | stale since O-R4-d |
| (implementer's) `test_graph_key3.py::test_key_schema_is_v6`, `test_graph_fix4.py::test_v3_records_are_explained_and_not_reused` | `/6` | key schema bump |
| (implementer's) `test_graph_fix4.py` | The fake installed distribution's `RECORD` now carries the module's hash, as pip and uv write it. Two cases added: a hand edit and a hashless entry (both project code). The origin-cache reset names the new caches. | R5-1 |
| (implementer's) `test_graph_fix4d.py::test_key_schema_is_v5_and_v4_records_are_not_reused` → `test_key_schema_is_v6_and_older_records_are_never_served` | extended with a persistent `/5` → `/6` run | asked for in the brief |
| (implementer's) `test_graph_fix3.py::test_object_arrays_and_runtime_ufuncs_are_uncacheable` | expects the new `CacheWarning` | R5-2 |

No verifier test is believed wrong. `test_t_behaviour_of_the_shared_pairs` still asserts that
NaN payloads share a key, which matches the sign-only choice for R5-5.

### graph.md "Still not covered" after this round

* globals of other project modules' functions reached through an attribute chain;
* imports inside function bodies;
* dynamic access;
* run-time patching of stdlib, AeroForge, installed-distribution **or compiled** code
  (keyed by origin or binary);
* **new:** hand edits of *other* files of an installed distribution (`RECORD` does not
  change on a hand edit);
* **new, made explicit:** a binary or module edited on disk between its import and its first
  use (the R3 window; extension modules cannot be reloaded);
* **new, made explicit:** a rewrite that keeps path, inode, device, size, `mtime_ns` and
  `ctime_ns`, seen only by the next process;
* distributions with no `RECORD`, or entries without hashes: sound (project code), but may
  make nodes uncacheable;
* solver internals.

The item "a distribution whose metadata lists no files … is hashed as project code" was
reworded: R5-1 showed it held only without any file list.

**Gate (fix round 5).** `bash scripts/check.sh` on `6fda45c`, macOS arm64, exit code 0:
cargo fmt clean; clippy clean with `-D warnings`; cargo test 92 passed, 0 failed, 8 ignored
(the documented core defects); ruff "All checks passed!"; pytest
`755 passed, 1 xfailed in 92.30s`; cargo deny "advisories ok, bans ok, licenses ok, sources
ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
notices up to date (69 crates, 17 Python packages); pip-audit "No known vulnerabilities
found"; final line "All checks passed." This commit changes only this report.

## Round-6 re-check (fix round 5)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-graph-r6`,
based on `feat/model-graph` at `8d9a1f4` (fix round 5: `6fda45c`; gate record `8d9a1f4`),
compared against `7f84d08`. Date 2026-12-10. No implementation file is changed in this round.
New suites: `tests/verify_model_r6_*.py` (helpers `tests/_verify_model_r6_*.py`).

### Expectations (written and committed before any check was run)

All checks are exact: outcome strings, key equality, exception types, `type()`, `repr()`,
`float.hex` and dict key order. No numerical tolerance applies. A route that serves a result
the current code would not produce, without an error, is a defect unless graph.md lists it
under "Still not covered". A route that makes a node uncacheable is safe.

**A: R5-1, installed vs project (contract: graph.md "installed third-party distributions").**
* **A1 documented residual.** A `--target` distribution whose `RECORD` lists `mod.py` and
  `helper.py` with matching hashes; `helper.py` is hand-edited between processes; the node
  reaches only `mod.py`. Expected: `cached` (stale), exactly as "Still not covered" says. The
  same edit when the node reaches `helper` itself: re-run.
* **A2 path tricks.** `RECORD` entries `pkg/./mod.py` and `pkg/sub/../mod.py` naming the real
  file with its real hash: installed (same file, acceptable). An entry with `..` that leaves
  the distribution's base: never makes the file installed. A case-changed entry on APFS
  (case-insensitive): project code. A symlinked package directory (a `flit install
  --symlink`-style development install) whose `RECORD` lists the files with their hashes at
  install time: graph.md calls development installs project code, so editing a sibling
  module of the linked tree must re-run. `.pyc` vs `.py`: a sourceless module listed by its
  `.pyc` with a matching hash is installed; an edited `.pyc` (hash mismatch) is project code.
* **A3 two distributions claiming the same files.** Both `RECORD`s list `mod.py` and
  `helper.py`; one distribution is upgraded (its `helper.py` and `RECORD` change, the other's
  `RECORD` is left stale, as pip does when two distributions overlap). graph.md: "upgrading
  an installed package that a node reaches re-runs it". Expected: re-run.
* **A4 namespace package split** across a `RECORD`-installed portion and a project portion:
  the project portion is hashed by content (edit re-runs); the installed portion by origin.
* **A5 `.pth`-injected path** whose directory holds a stale `*.dist-info` with `RECORD`:
  follows the same rules as A1/A2 (no new hole).
* **A6 `__file__` spoofing.** A project module whose `__file__` is set to an installed file
  with a matching hash. Expected: project code. If it is keyed as installed, it is judged as
  deliberate in-process misreporting (observation), unless a common tool does it.

**B: R5-2, compiled code keyed by the defining binary (graph.md "Compiled code").**
Each case is a project extension rebuilt (value 1.0 → 2.0) between two processes sharing a
`ResultStore`. Expected: `executed 1.0`, `executed 2.0`, or uncacheable (always executed).
`cached` is a defect.
* **B1 lying `__module__`:** (a) a heap type whose `PyType_FromSpec` name has no dot, so
  `__module__` reads `builtins` (PyO3's default when `#[pyclass(module=...)]` is omitted);
  (b) the same for a static type; (c) a heap type whose `__module__` is reassigned to a
  stdlib module at run time.
* **B2** a type defined in binary A and re-exported from binary B; A rebuilt.
* **B3** `np.frompyfunc` ufunc: uncacheable, exactly one `CacheWarning` per process, never
  `cached`, also across processes.
* **B4** ctypes function from a project shared library, and a cffi ABI-mode function;
  library rebuilt. numba: run if installed, otherwise reported as not installed.
* **B5** a C function bound as a method (`types.MethodType`, class attribute) and
  `functools.partial` of a C function and of `np.add`.
* **B6 surfacing.** The uncacheable reason is visible without Python warnings: in
  `ResultRecord.uncacheable`, in `status()` (`StaleReason(kind="uncacheable")`), and on
  `origin/feat/service` in what the API returns. Absent from the API: a defect of #31 (not
  #18), reported as such.
* **B7 cost.** `np.add` identity re-measured in fresh processes (min of N; the host is
  loaded, so only ranges are reported). The per-process digest cache: count, over many
  same-size in-place rewrites on APFS, how often `(inode, device, size, mtime_ns,
  ctime_ns)` is unchanged (expected 0). Quantify the notebook scenario: extension imported,
  rebuilt on disk, then first used in a key. Expected per graph.md ("edited between its
  import and its first use"): the new digest is keyed with the old code, so the next process
  is served the old code's result. This is documented; the report states how easy it is.

**C: R5-3a, output order.** Fresh run, consumer, cache hit, restart in a new process and
`result()` give bit-identical outputs (`exact_json` text, `type()` at every level, sums by
`float.hex`) for nested dicts, `OrderedDict` fields and a dict-subclass field, or the node
fails at the boundary. The integrity hash covers the exact text: a stored file with keys
reordered, a zero's sign flipped, or a non-finite token inserted, without re-hashing,
raises `CorruptResultError`.

**D: R5-4, key binding.** A record moved to another key's file with the envelope key edited
is rejected on every path: `ResultStore.get`, `get_failure`, engine `run`, `result`,
`status`, with `MemoryStore` and `ResultStore`. #18 has no bulk export, import or migration
of `results/` (to be confirmed by search). On `origin/feat/service` every read of the store
goes through `ResultStore.get`/`get_failure` with the key asked for (read only, not merged).

**E: R5-3b.** `-0.0` is restored on every path. `ZoneInfo`, `timezone.utc` and fixed-offset
`timezone` datetimes fail with `OutputRoundTripError` on the thread and process executors,
leave no file under `results/<kk>/`, and are reported as failed by `status()` (and by the
service's status on `origin/feat/service`, read from its code).

**F: R5-5.** Distinct keys for `set`/`frozenset`, `dict`/`mappingproxy`, `nan`/`-nan` (class
attribute, inside containers, as a code constant source, in a float subclass). NaN payload:
a node whose *finite* output depends on a NaN payload (read with `struct`) shares a key with
the other payload. If so, judged on soundness: graph.md's reason ("only `struct` can observe
a payload") does not by itself make it unreachable.

**G: R5-6.** Frozen models and `PrivateAttr(default_factory)` producers are executed, then
cached, and restored identical (`repr`, private state), with validators run exactly once, for:
private attributes derived from other private attributes; a `model_post_init` with a side
effect (counted: once per instance built, documented); nested frozen models; a
discriminated union of frozen models with private state.

**H: removed tests.** Each of the 7 removed evidence tests (in `git diff 7f84d08..8d9a1f4`)
asserted only the defect's behaviour, and a passing positive test covers the same route.

**I: key schema `/6`.** A `/5` record is never served: neither under its own key nor copied
to the `/6` key's file.

**J: "Still not covered".** Every hole found above that is not on the list, or a listed item
that is wrongly described, is a docs defect.

### Results

Environment: macOS 27.2 arm64 (APFS, case-insensitive), CPython 3.13.18 (uv-managed),
pydantic 2.14.4, numpy 2.5.5, cffi 2.1.1, Apple clang 21.0.0. numba is **not installed**, so no
numba route was run. Fresh `.venv` built in this worktree (`uv sync --locked --all-extras
--all-groups`). Load average 13–35 during the runs.

Suite result (copied from `uv run pytest -q tests/verify_model_r6_*.py`, run per file):
`verify_model_r6_keys.py` **33 passed, 7 xfailed**; `verify_model_r6_outputs.py` **21 passed,
1 xfailed**. Every xfail is `strict=True, raises=AssertionError` and names its defect. With
`--runxfail`, exactly those 8 fail, on the values quoted below.

#### A: R5-1, installed vs project

| Check | Expected | Result | Test (`verify_model_r6_keys.py`) |
|---|---|---|---|
| A1 sibling of an installed module hand-edited; node reaches only `mod.py` | `cached` (documented) | **as documented**: `executed 1.0`, `cached 1.0` | `test_a1_hand_edited_sibling_of_an_installed_module_documented` |
| A1 the hand-edited module reached by the node itself | re-run | **pass** | `test_a1_hand_edited_module_reached_by_the_node_reruns` |
| A2 `pkg/./mod.py`, `pkg/sub/../mod.py`, `./pkg/mod.py` in `RECORD` | installed | **pass** (same file, same hash) | `test_a2_record_paths_that_normalise_to_the_file_are_installed` |
| A2 `../outside/esc/mod.py` (leaves the distribution's base) | project | **pass** | `test_a2_record_path_escaping_the_distribution_is_project_code` |
| A2 case-changed entry (`CaseP/Mod.py`) on APFS | project | **pass** | `test_a2_case_changed_record_entry_is_project_code` |
| A2 symlinked package directory (`flit --symlink` style), sibling edited | re-run | **pass** (`realpath` leaves the install base, so project code) | `test_a2_symlinked_development_install_is_project_code_and_reruns` |
| A2 sourceless `.pyc` listed with its hash; the same `.pyc` replaced | installed; project | **pass** | `test_a2_sourceless_pyc_listed_is_installed_and_an_edited_pyc_is_not` |
| A3 two distributions own `ovl/`; the second is upgraded (`helper.py` and its `RECORD` change; the first `RECORD` is stale) | re-run | **hole → R6-2**: `executed 1.0`, `cached 1.0` | `test_a3_upgrade_of_a_second_distribution_owning_the_same_files_reruns` |
| A4 namespace package split across a `RECORD` portion and a project portion | project edit and installed upgrade re-run | **pass**: `executed 1.0`, `executed 2.0`, `executed 6.0` | `test_a4_namespace_package_split_across_installed_and_project_code` |
| A5 `.pth` (via `site.addsitedir`) adding a directory with a stale `*.dist-info` | per the `RECORD` rules | **pass**: an edit of a reached file re-runs | `test_a5_pth_added_directory_with_stale_dist_info_follows_the_record_rules` |
| A6 `__file__` set to an installed file (matching hash), code `exec`'d into that module | project | **keyed as installed** (observation O-R6-a: needs deliberate in-process misreporting) | `test_a6_spoofed_file_attribute_is_keyed_as_installed_observation` |

R6-2 cause: `_candidate_dists` (`graph/node.py:529`) tries the distribution named like the
top-level package first and returns the first one whose `RECORD` matches the module's own
file (`_dist_of_file`, `:538`). The other owner's `RECORD`, the one that changed, never enters
the key. Real pairs that own one package: `opencv-python` / `opencv-contrib-python` (`cv2/`).

#### B: R5-2, compiled code

Each row: a project extension rebuilt 1.0 → 2.0 between two processes sharing a `ResultStore`.

| Route | Expected | Result | Test |
|---|---|---|---|
| control: static `amod.S`, heap `amod.U`, module function `amod.f` | re-run | **pass**: `executed 3.0`, `executed 6.0` | `test_b0_…` |
| B1 static type named `SB` (no dot: `__module__ == 'builtins'`) | re-run | **hole → R6-1**: `executed 1.0`, `cached 1.0` | `test_b1_static_type_whose_tp_name_has_no_dot_rebuilt_reruns` |
| B1 heap type `builtins.HB`: **PyO3's default** (`pyo3-0.30.1/src/pyclass/create_type_object.rs`, `py_class_qualified_name`: `module_name.unwrap_or("builtins")`; 0.30.1 is the version in `Cargo.lock`) | re-run | **hole → R6-1**: `executed 1.0`, `cached 1.0` | `test_b1_pyo3_default_heap_type_builtins_rebuilt_reruns` |
| B1 heap type whose `__module__` is reassigned to `'math'` | re-run | **hole → R6-1**: `executed 1.0`, `cached 1.0` | `test_b1_heap_type_module_reassigned_to_stdlib_rebuilt_reruns` |
| B1 heap type named `HN` (no dot: no `__module__` at all) | re-run or uncacheable | **R6-4**: node class creation raises `AttributeError: __module__` (`_qualname`, `node.py:1406`; loud, pre-existing) | `test_b1_heap_type_without_module_attribute_can_be_reached` |
| B2 static and heap types defined in `amod`, re-exported by `bmod` (honest names) | re-run | **pass**: `executed 2.0`, `executed 4.0` | `test_b2_reexported_types_with_honest_names_rebuilt_rerun` |
| B2 heap type defined in `amod` but named `bmod.T` (the re-exporter, not rebuilt) | re-run | **hole → R6-1**: `executed 1.0`, `cached 1.0` | `test_b2_type_named_after_the_reexporting_binary_rebuilt_reruns` |
| B3 `np.frompyfunc` ufunc | uncacheable, one `CacheWarning`, never served | **pass**: `executed 1.0 cw=1` in both processes; in one process two runs give one warning, two different keys | `test_b3_*` (2 tests) |
| B4 ctypes `CDLL(...).get`; cffi `ffi.dlopen(...).get` | re-run or uncacheable | **pass**: uncacheable ("cannot canonicalise a `ctypes.CDLL.__init__.<locals>._FuncPtr`" / "`…FFILibrary`"), so always executed; no `CacheWarning` (the generic "arbitrary object" reason) | `test_b4_ctypes_and_cffi_functions_rebuilt_rerun[*]` |
| B4 numba | — | **not run: numba is not installed** | — |
| B5 `types.MethodType(amod.g, obj)`, class attribute `f = amod.f`, `partial(amod.f)`, `partial(np.multiply, 1.0)` | re-run | **pass** (all four) | `test_b5_bound_and_partial_c_functions_rebuilt_rerun[*]` |

R6-1 cause: `_c_code_identity` (`node.py:944-949`) trusts the module an object *names*. If
`sys.modules[claimed]` is a builtin or stdlib module, it returns the interpreter identity
before any other check, so `dladdr` (static types) and the exposing-module search never run. A
heap type naming another extension module is keyed by that module's binary
(`node.py:951-952`), whether or not that binary defines it. This was already the case at `/5`
for these three routes (the R5-2 fix did not reach them).

**B6: surfacing (pass).** The reason reaches users without Python warnings:
`ResultRecord.uncacheable` holds it; `status()` returns `state="stale"` with
`StaleReason(kind="uncacheable", detail=<reason>)` (`engine.py:288-289`); `result()` returns
`None` for an uncacheable node (`engine.py:943`); the key carries a `secrets.token_hex(16)`
nonce (`engine.py:876-879`). On `origin/feat/service` (`4af2b20`, read, not merged),
`graph_status` returns each node's `reasons` with `detail`, and `get_results` returns fresh
records only, so an uncacheable node shows "stale (uncacheable: …)" and is never served.
Observation O-R6-d (#31, not #18): `get_results` therefore never shows an uncacheable node's
outputs, even right after a run; `CacheWarning` itself only reaches the server's stderr.

**B7: cost and digest cache.**
* `np.add` identity (`_c_code_identity`), 15 fresh processes: first call **6.34–8.64 ms**
  (median 7.61); claim 7.9 ms, consistent. A single second call takes 7.75–10.54 µs; in a
  tight loop (min of 9 × 2000 calls, 5 processes) **0.93–0.97 µs**. The claim of 2.7 µs lies
  between the two; it is the right order of magnitude.
* Digest cache key `(path, inode, device, size, mtime_ns, ctime_ns)`: **0 of 40 000**
  same-size in-place rewrites on APFS kept the signature (`mtime_ns` changed every time);
  restoring `mtime` with `os.utime` still changes `ctime_ns`. Rebuilds by cargo, maturin
  and pip write a new file and rename it (new inode). Hitting the documented residual on
  APFS needs a file system with coarse timestamps; I could not produce it here.
* **The real in-process hazard is the R3 window, and it is easy to hit (R6-5).** Import an
  extension, rebuild it, then make the first key computation that reaches it (in a notebook:
  `import myext`; `maturin develop` in a terminal; then define the node cell). The key takes
  the new binary's digest, the code that runs is the old one, and its result is stored under
  the new key. Every later process runs the new code but is served the old result (`executed
  1.0`, then `cached 1.0` while the code returns 2.0; a fresh store gives `executed 2.0`,
  `test_b7_extension_rebuilt_between_import_and_first_use_documented`). Once a node has
  reached the extension in that process, the digest is cached per module object and stays
  consistent with the loaded code, so a rebuild *after* first use is safe. graph.md lists
  the window. Its advice "restart after rebuilding one; the next process sees the new binary"
  is wrong for this case: the poisoned record survives the restart.

#### C: R5-3a, output order (all pass)

Paths: fresh consumer (thread), fresh consumer in a process node, cache-hit consumer,
consumer in a restarted process, `result()` in this process and after the restart. Each path's
signature (types at every level, key order, `float.hex`, private state, `extra`) and
left-to-right total equals the produced instance's, for:
* nested dicts, dicts in a list, a dict of models (`z, y, a` with `1e16, -1e16, 1.0`: total
  1.0, sorted 0.0);
* `OrderedDict` and `defaultdict` fields.

Test: `verify_model_r6_outputs.py::test_c_g_outputs_are_bit_identical_on_every_path[*]`.

A `dict` subclass field cannot be produced at all: it needs `arbitrary_types_allowed`, has no
JSON Schema, and the node class fails at creation (`test_c_dict_subclass_output_field_cannot_be_declared`).

Integrity: a stored file with nested keys reordered, `-0.0` → `0.0` or `0.0` → `-0.0`, without
re-hashing, raises `CorruptResultError` (pass). A `NaN` token raises **`ValueError: canonical
JSON cannot contain NaN or infinity`** from `_content_sha256` (`results.py:86`), not
`CorruptResultError` → **R6-6** (loud; wrong type). The hash covers `exact_json` of the
*parsed* record, not the bytes: added whitespace is accepted (O-R6-c, no value can change
that way).

#### D: R5-4, key binding (all pass)

A success record moved to another key's file (envelope key edited) raises
`CorruptResultError` from `run()`, `result()`, `status()` and `ResultStore.get`. A moved
failure record raises it from `get_failure`. `MemoryStore` swaps are covered by
`test_graph_fix5.py`. #18 has no bulk export, import or migration of `results/` (only
`engine.py` and `project/store.py` reach `ResultStore`). On `origin/feat/service`, every read
of the store goes through `p.results.get(st.key)` / `get_failure(st.key)` with the key
`status()` computed (`service.py:637-639`), so the binding holds there too. Export
(`service/export.py`) works from those entries. The service does not catch
`CorruptResultError` specially.

#### E: R5-3b (all pass)

`-0.0` (scalar, in a list, in a dict) is identical on every path (variant `negzero` above).
A `ZoneInfo`, UTC or `+05:30` `timezone` datetime fails with `OutputRoundTripError` on the
thread and the process executor. In each of the 6 cases:
* no file exists under `results/??/`;
* `get(key)` is `None` and a failure record exists;
* `status()` says `failed`;
* `result()` is `None`.

On `origin/feat/service`, `graph_status` returns `state="failed"` with the failure record's
`error`. Side observation O-R6-b: a node that reaches the constant `datetime.UTC` is
uncacheable ("cannot canonicalise a datetime.timezone"), which is safe.

#### F: R5-5

`set`/`frozenset`, `dict`/`mappingproxy`, `nan`/`-nan` (alone, in a list, in a dict, in a
float subclass) and `(set,)`/`(frozenset,)` get distinct keys (pass, 7 pairs). NaN payload: a
node whose **finite** output is the payload's low byte (`struct`) returns 1.0 and 2.0 for
payloads `…01` and `…02`, with **the same key** → **R6-3**. graph.md's justification ("no node
output can carry a NaN and only `struct` can observe a payload") does not hold: `struct` is
ordinary node code, and the output is finite. numpy arrays keep payloads (hashed by bytes;
control passes), so Python floats are the only exception. The sharing is therefore not sound
as argued. It is minor in practice (payload NaNs in node constants are rare), and the fix is
one line (hash a NaN by `struct.pack("<d", v).hex()`).

#### G: R5-6 (all pass)

Executed, then cached, and identical (signature includes private state) on every path for:
* private attributes derived from other private attributes (`PrivDep`, frozen, with a
  value-transforming validator);
* nested frozen models with private state, including a tuple of them;
* a discriminated union of frozen models with `PrivateAttr(default_factory)` state.

Validator calls (cumulative): fresh 1, cache hit 1, `result()` 1, restart 1, so exactly once.
`model_post_init` calls (cumulative): fresh 3, hit 4, `result()` 5, restart 8, one per
instance built (producer, boundary check, each restore), as documented. A `model_post_init`
side effect (here a file append) therefore repeats on every restore; graph.md says private
state is re-derived on every rebuild, which implies this.

#### H: removed tests (pass)

`git diff eca0d38..6fda45c -- tests/verify_*` removes exactly 7 tests and otherwise changes
only markers, `/5` → `/6` and one comment:
* `test_k2_origin_of_a_legacy_develop_install_evidence`: asserted `record is None`;
* `test_o2_served_value_differs_from_the_produced_one_evidence` ×4 (dict order, `-0.0`,
  `ZoneInfo`, `tzname`): asserted a differing served value;
* `test_r5_6_uncacheable_reasons_evidence`: asserted the two uncacheable reasons;
* `test_o3_record_moved_to_another_key_evidence`: asserted B was served A's result.

Each asserted only the defect. Each has a positive counterpart that passes in the gate:
* `test_k2_*` ×2 and `test_graph_fix5.py::test_stale_egg_info_without_record_is_project_code`;
* `test_o2_wrong_value_is_never_served[*]` ×4;
* `test_r5_6_ordinary_produces_models_are_cacheable[*]`;
* `test_o3_record_moved_to_another_key_is_rejected`.

The 13 former xfails' bodies are unchanged.

#### I: key schema `/6` (pass)

A `/5` record is not served under its own key, and a `/5` record copied to the `/6` key's
file (envelope key edited) raises `CorruptResultError` from `run`, `result` and `status`.
After removal the node executes under the `/6` key
(`test_i_schema_5_record_is_not_served_under_its_key_or_copied_to_the_6_key`).

### Defects

| ID | Severity | Location | Defect | Recommended fix | Test (strict xfail) |
|---|---|---|---|---|---|
| R6-1 | **major** (R5-2 residual; stale results from a rebuilt project extension; contradicts graph.md "keyed by the binary that defines them") | `graph/node.py:944-952` (`_c_code_identity` trusts the module the object names) | A C type whose `__module__` reads `builtins` or a stdlib module is keyed by the interpreter version; a heap type naming another extension module is keyed by that module's binary. This covers **every PyO3 `#[pyclass]` without `module = ...`** (PyO3 0.30.1 names it `builtins.<Name>`), static types whose `tp_name` has no dot, a reassigned `__module__`, and a type named after its re-exporter. Rebuilding the extension serves the old result. | Trust a claimed module only if it exposes the object (`sys.modules[claimed].__dict__.get(name) is obj`; for static types use `dladdr` first). Otherwise key by **every** loaded extension module that exposes the object, across all packages. If nothing does, the node is uncacheable. Or list the route under "Still not covered" and tell PyO3 users to set `module=`. | `verify_model_r6_keys.py::test_b1_static_type_whose_tp_name_has_no_dot_rebuilt_reruns`, `::test_b1_pyo3_default_heap_type_builtins_rebuilt_reruns`, `::test_b1_heap_type_module_reassigned_to_stdlib_rebuilt_reruns`, `::test_b2_type_named_after_the_reexporting_binary_rebuilt_reruns` |
| R6-2 | minor (needs overlapping distributions) | `graph/node.py:529-576` (`_candidate_dists`, `_dist_of_file`: first matching distribution wins) | When two distributions own one package, upgrading the one not checked first changes a sibling file but no `RECORD` that enters the key, so the node is served the stale result. graph.md: "Upgrading an installed package that a node reaches re-runs it". | Hash the `RECORD` of every distribution whose `RECORD` lists the file, or list the case under "Still not covered". | `::test_a3_upgrade_of_a_second_distribution_owning_the_same_files_reruns` |
| R6-3 | minor (rare) | `graph/node.py:307-313` (`_float_hex`) | Python-float NaN payloads share a key although a finite output can depend on them (`struct`). graph.md's reason for this is wrong. | Hash NaN by its bit pattern (one line), or correct graph.md's reasoning and list it. | `::test_f_nan_payloads_that_change_an_output_get_distinct_keys` |
| R6-4 | minor (loud; pre-existing) | `graph/node.py:1406` (`_qualname`) | A heap type without `__module__` (`PyType_FromSpec` with an undotted name) makes node class creation raise `AttributeError`. | `getattr(t, "__module__", None)`, then attribute the type as above or make the node uncacheable. | `::test_b1_heap_type_without_module_attribute_can_be_reached` |
| R6-5 | minor (docs; the route itself is listed) | `docs/modules/graph.md:240-245` | "Restart after rebuilding one; the next process sees the new binary" is wrong when the rebuild falls between import and first use. The old code's result is stored under the new key and served to every later process. A restart does not help; only a version bump or deleting `results/` does. Easy to hit in a notebook (B7). | Correct the text. Better: at first use, if the binary's `ctime` is later than the module's import, make the node uncacheable for that process. The import time is not recorded today; the module digest could be taken from an import hook. | (documented-route pin) `::test_b7_extension_rebuilt_between_import_and_first_use_documented` |
| R6-6 | minor (loud; wrong exception type) | `project/results.py:86` (`_content_sha256` → `normalize` raises `ValueError`) | A `NaN`/`Infinity` token in a stored record raises `ValueError`, not `CorruptResultError` as graph.md "Limits" states. | Catch `ValueError`/`TypeError` around the hash in `_read` and raise `CorruptResultError`. | `verify_model_r6_outputs.py::test_c_non_finite_token_without_rehash_raises_corrupt_result_error` |

Observations (not defects):
* **O-R6-a.** Code `exec`'d into a module object whose `__file__` is set to an installed file
  with a matching hash is keyed as that distribution (A6). This needs deliberate in-process
  misreporting.
* **O-R6-b.** A node reaching the constant `datetime.UTC` is uncacheable (safe).
* **O-R6-c.** The result hash covers `exact_json` of the parsed record, not the raw bytes.
  Whitespace is accepted, and no value can change.
* **O-R6-d (#31).** The service's `get_results` never shows an uncacheable node's outputs.
  Its status shows the reason.
* **O-R6-e.** ctypes and cffi functions make a node uncacheable through the generic
  "arbitrary object" reason, without a `CacheWarning`. This is safe, but a user is not told
  why the node always runs, unless they read `status()`.

### Docs: "Still not covered" and related claims

| Claim | Verdict |
|---|---|
| Compiled code is "keyed by the binary that defines them, never by name" | **Not true** for types whose `__module__` names builtins, a stdlib module or another binary (R6-1, including PyO3's default) |
| "Upgrading an installed package that a node reaches re-runs it" | **True** for single owners (K5, A4); **not** for overlapping distributions (R6-2) |
| NaN payloads: "only `struct` can observe a payload" | **True, but not a reason**: `struct` in node code makes a finite output depend on it (R6-3) |
| R3 window: "restart …; the next process sees the new binary" | **Misleading**: the poisoned record survives the restart (R6-5) |
| Hand edits of other installed files | **Complete and honest** (A1) |
| Digest cache `(path, inode, …, ctime_ns)` | **Honest**: 0 / 40 000 collisions on APFS |
| Unattributable compiled code is uncacheable with a one-time `CacheWarning`, never served | **True** (B3, B6) |
| R5-3a / R5-3b / R5-4 / R5-6 / `/6` | **True** (C, D, E, G, I), except the exception type of R6-6 |

The list is otherwise complete for every route tried. R6-1 and R6-2 are missing from it, and
R6-3 and R6-5 are described wrongly.

### Recommendation

**Statuses.** `model` and `project`: unchanged from round 5. R5-4 is now fixed, so `project`
is **numerically verified** within the approval-integrity threat model; R6-6 is minor, and the Windows `msvcrt` lock path is
still untested. `graph`: stays **implemented** until R6-1 is resolved. Then it is eligible
for numerically verified, with R6-2 to R6-6 listed as minor.

**PR #18: do not merge as is; one small fix round.** Fix round 5 is real:
* R5-1 holds against every path trick, symlinks, sourceless `.pyc`, namespace splits and
  `.pth` paths;
* R5-3a/b, R5-4, R5-5 and R5-6 hold on every path, process executor and restart included;
* `/5` is never served;
* the 7 removed tests were legitimate;
* the cost claims are confirmed.

One hole still serves stale results silently in an ordinary layout:
1. **R6-1** (fix, about 10 lines in `_c_code_identity`, or "Still not covered" plus a PyO3
   `module=` note, the option rounds 4 and 5 accepted). It covers the default PyO3 class
   layout, the very case R5-2 named. A fix changes `impl.code` and needs key schema `/7`.
2. **R6-5** (docs only): correct the "next process" sentence.

R6-2, R6-3, R6-4 and R6-6 are minor and can follow the merge (R6-3, R6-4 and R6-6 are one to
three lines each).

**What #18 gates (#20, #27, #28, #29, #31, #32, #34).** No public API changes. The fixes are
internal to `graph/node.py` and `project/results.py`.
* Review and rebases can proceed now.
* All seven must not merge before #18.
* #31 (service): after rebasing it gets the key binding and the time-zone refusal unchanged
  (it reads the store only through `ResultStore.get`/`get_failure`). See O-R6-d.
* #20 and #34 (solver adapters): affected by R6-1 only if they reach PyO3 classes without
  `module=` from a project extension. AeroForge's own `_core` defines no `#[pyclass]` and is
  keyed by its package tree.

**Gate.** `bash scripts/check.sh` (full, this branch, at `a75bb50`: all round-6 tests; the
later commits change only this report), macOS arm64, exit code 0. Copied from its output:
* cargo fmt clean; clippy clean with `-D warnings`; cargo test 92 passed, 0 failed, 8 ignored;
* ruff "All checks passed!";
* pytest "809 passed, 9 xfailed in 88.09s": 755 + 54 new passed; the 8 new strict xfails plus
  the kept round-3 xfail;
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

## Implementer resolution of round 6 (fix round 6)

Branch `feat/model-graph`, with the verifier's `verify/model-graph-r6` (`b7d178a`) merged.
Environment: macOS 27.2 arm64 (APFS), CPython 3.13.7, numpy 2.5.5, Apple clang 21.0.0; the
ELF code paths were also run on linux/arm64 (Docker `gcc:14`, Debian CPython 3.13.5,
offline). Cache-key schema: `aeroforge.graph.key/7`. Every number below is copied from test
or script output.

Results:
* `uv run pytest -q tests/verify_model_r6_keys.py`: **39 passed, 1 xfailed** (was 33 passed,
  7 xfailed); `tests/verify_model_r6_outputs.py`: **22 passed** (was 21 passed, 1 xfailed).
  All 8 strict xfails now pass; their markers were removed with bodies unchanged. The one
  xfail left is the R6-5 pin, explained under "Edits to the reviewer's tests" below.
* `tests/verify_*.py`: **488 passed, 3 xfailed** (the kept round-3 xfail, and the two
  conflicts below).
* New regression suite `tests/test_graph_fix6.py`: **13 passed**.
* Gate: see the last line of this section.

| # | Status | Fix | Tests |
|---|---|---|---|
| R6-1 (major) | **fixed** | Compiled code is keyed by the binaries that **hold its code, read from the object**; `__module__` is never trusted on its own (new `graph/_native.py`, `_code_files`, `_binary_identity`, `_c_code_identity`). A C function's `PyMethodDef` function, a slot wrapper's slot function, a getset's getter and setter, and a static type object's own address are mapped to the loaded image's file with `dladdr` (`GetModuleHandleExW` on Windows). A C type is keyed by every binary holding the code of its own C methods, slots and getsets. Pointers are read only from objects whose exact CPython type fixes the layout, each read checked against the object's name. Cython functions are keyed by the module whose namespace is their read-only `__globals__`. Without code pointers (ufuncs, C types with no C code of their own): the interpreter only if the named builtin/stdlib module **exposes the object**, plus every loaded extension module that exposes it; otherwise uncacheable. A binary is the interpreter when its image base is the interpreter's (glibc reports the main program as `python3`). | the 4 former xfails (`test_b1_static_type_whose_tp_name_has_no_dot_rebuilt_reruns`, `test_b1_pyo3_default_heap_type_builtins_rebuilt_reruns`, `test_b1_heap_type_module_reassigned_to_stdlib_rebuilt_reruns`, `test_b2_type_named_after_the_reexporting_binary_rebuilt_reruns`); `test_graph_fix6.py`: `S`, `SB`, `U`, `HB`, `bmod.T`, `HN`, `R` (reassigned to `math`), `f`, `g` all keyed by `amod`'s binary (plus the interpreter where a static type uses its slots); an immutable `builtins.Q6` without code of its own keyed by its exposing module; an unexposed one unattributable; a Cython function with `__module__` reassigned keeps its key; `len`, `int`, `dict`, `math.sin` keyed by the interpreter |
| R6-2 (minor) | **fixed** | Every distribution whose `RECORD` lists the file enters the origin (`owners`: name, version, `RECORD` hash of each), so upgrading either of two overlapping distributions re-runs the node. Owners are found among the `*.dist-info` directories of the `sys.path` directory holding the file, indexed once per process and directory version (`mtime_ns`) by the top-level names their `RECORD`s list. A file is installed if any owner's hash matches. | former xfail `test_a3_upgrade_of_a_second_distribution_owning_the_same_files_reruns`; `test_graph_fix6.py::test_r6_2_every_distribution_listing_the_file_enters_the_origin` |
| R6-3 (minor) | **fixed** | A NaN is keyed by its exact 64-bit pattern (`nan:7ff8000000000001`), sign and payload; graph.md's reasoning is corrected: node code can read the bits and return a finite output that depends on them. | former xfail `test_f_nan_payloads_that_change_an_output_get_distinct_keys`; `test_graph_fix6.py::test_r6_3_nan_is_keyed_by_its_exact_bit_pattern`. Conflict with a round-5 test: see below |
| R6-4 (minor) | **fixed** | `__module__` is read with `getattr` everywhere a class is named (`_modname`), and such a type is attributed by its code pointers like any other. | former xfail `test_b1_heap_type_without_module_attribute_can_be_reached`; `HN` in `test_graph_fix6.py` |
| R6-5 (docs + behaviour) | **fixed** | When a binary's digest is taken, the **loaded image is compared with the file version that was hashed** (same `fstat` signature): Mach-O `LC_UUID`; ELF GNU build-id, or a SHA-256 of the executable segment in memory and on disk when there is none; PE time stamp, image size and checksum on Windows (not exercised). The module's own `PyModuleDef`, which lies in its binary, locates the image. On a mismatch every node reaching that binary is uncacheable in that process, with one `CacheWarning`. This applies to project extensions, extensions installed by `RECORD`, and AeroForge's own extension modules, which are compared with the versions hashed into the package-tree digest (including one imported after the digest was taken). graph.md's "restart … the next process sees the new binary" sentence is replaced. The remaining window, Python modules keyed by origin (an installed package upgraded in a running process, an AeroForge source edit), is listed precisely, including that a restart *afterwards* does not remove the stored record. | `test_graph_fix6.py`: project extension rebuilt between import and first use gives `executed 1.0 cw=1`, `executed 2.0`, `cached 2.0`; installed extension upgraded the same way gives `executed 1.0 cw=1`, `executed 2.0`; the AeroForge binary check; loaded image id equals the file's for numpy, pydantic-core and AeroForge's `_core`. Linux (Docker): a library rebuilt with and without a build-id is detected; `_ctypes`' build-id matches its file |
| R6-6 (minor) | **fixed** | `ResultStore` parses with `parse_constant` refusing `NaN`, `Infinity` and `-Infinity` (no stored record can contain them) and turns any error computing the content hash into `CorruptResultError`. | former xfail `test_c_non_finite_token_without_rehash_raises_corrupt_result_error`; `test_graph_fix6.py::test_r6_6_non_finite_tokens_in_a_stored_record_are_corrupt` (3 tokens) |
| docs | **done** | graph.md: a `model_post_init` side effect repeats on every rebuild (cache hit, consumer copy, restart, `result()`). | — |
| Key schema | **`/7`** | `/6` keys could be shared by code that behaves differently (R6-1, R6-2, R6-3). | `test_graph_fix4d.py::test_key_schema_is_v7_and_older_records_are_never_served[/5, /6]`: an engine at each older schema fills a persistent store; the `/7` engine reports both nodes stale, executes both, caches nothing, and `result()` returns `/7` records |

**Census (evidence for the uncacheable rule, re-run).** Same environment as round 5 (1457
modules loaded). 5153 compiled objects are attributed to a file (2747 C functions, 984 C
types, 481 ufuncs, 941 Cython functions) and **25** are not, down from 58. The 25 are
`numpy.dtypes.*DType` classes that numpy creates at run time with no C code of their own
and that only a Python module exposes. Code pointers now attribute the six codec error
handlers, SciPy's six `_uarray` functions (their module calls itself `uarray._uarray` but is
registered as `scipy._lib._uarray._uarray`; the registered name is now used) and 21 DType
classes. The 14 objects uncacheable for other reasons are unchanged.

**Cost** (Apple silicon, warm OS page cache; 15 fresh processes, min / median, load average
19–38):

| Item | Cost |
|---|---|
| first identity of `np.add` in a process | 21.0 / 23.7 ms |
| … of which the one-off `RECORD` index of site-packages (152 distributions; R6-2) | 10.1 / 11.1 ms |
| … of which the loaded-image check: the file version's id / the in-memory id | 0.27–0.60 ms / 15–29 µs |
| `np.add` identity, cached | 3.5 / 3.9 µs |
| `numpy.ndarray` identity (162 code pointers), first / cached | 1.8 / 2.0 ms; 1.9 / 2.2 µs |

Interleaved with the round-5 code (`b7d178a`) in 8 process pairs (load average 21–82), the
first `np.add` took 26–31 ms against 9–16 ms. `compute_inputs` on the 32-node test graph is
unchanged. Minimum of 30 calls: 9.78–10.76 ms against 9.67–10.77 ms. Median: 10.64–12.76 ms
against 10.39–14.06 ms (8 interleaved pairs, load average 17–33).

### Edits to the reviewer's tests in this round

| Test | Edit | Why |
|---|---|---|
| 8 strict xfails in `verify_model_r6_keys.py` (7) and `verify_model_r6_outputs.py` (1) | marker removed, body unchanged | fixed |
| `verify_model_r6_keys.py::test_i_schema_5_record_is_not_served_under_its_key_or_copied_to_the_6_key` | expected `KEY_SCHEMA` `/6` → `/7` (one line) | key schema bump |
| `verify_model_r5_outputs.py::test_v_schema_4_records_are_not_reused`, `verify_recheck2_keys.py::test_key_schema_enters_every_key` | expected `/6` → `/7` | key schema bump |
| `verify_model_r6_keys.py::test_b7_extension_rebuilt_between_import_and_first_use_documented` | **strict xfail marker added**, body unchanged | It pins the R6-5 defect (`executed 1.0`, `cached 1.0`). With the fix the first run is `executed 1.0 cw=1`, so its first assertion fails by design. The positive counterpart is `test_graph_fix6.py::test_r6_5_extension_rebuilt_between_import_and_first_use`. Marked, not removed, so the body stays as written. |
| `verify_model_r5_keys.py::test_t_behaviour_of_the_shared_pairs` | **strict xfail marker added**, body unchanged | **Conflict between the round-5 and round-6 verifiers.** Its last assertion (`_tkey(a) == _tkey(b)` for NaNs differing only in payload) pins the round-5 sharing. The round-6 verifier showed that premise wrong ("`struct` is ordinary node code, and the output is finite") and asked for distinct keys (R6-3). The maintainer ruled that the current verifier's view prevails. The test's other assertions (frozenset hashable, set not, NaN signs differ, `struct` tells payloads apart) still hold but are not run separately. |
| (implementer's) `test_graph_fix5.py` | NaN-payload control inverted (now distinct); numpy identities may be a list (numpy's binary plus the interpreter for `float64`) | R6-3, R6-1 |
| (implementer's) `test_graph_fix4.py` | the origin-cache reset names the new caches; `/7` | R6-2 |
| (implementer's) `test_graph_fix4d.py::test_key_schema_is_v6_…` → `test_key_schema_is_v7_and_older_records_are_never_served[/5, /6]` | parametrised over `/5` and `/6` persistent stores | asked for in the brief |
| (implementer's) `test_graph_key3.py::test_key_schema_is_v6` | `/7` | key schema bump |

### graph.md "Still not covered" after this round

* globals of other project modules' functions reached through an attribute chain;
* imports inside function bodies;
* dynamic access;
* run-time patching of stdlib, AeroForge, installed-distribution or compiled code (keyed by
  origin or binaries);
* hand edits of *other* files of an installed distribution;
* **changed:** a Python module keyed by origin and changed on disk between its import and
  the first key computation that reaches it: an installed package upgraded in a running
  process, or an AeroForge source edit. The stored record survives a restart; restart
  before computing keys, or bump `version` or delete `results/`. The loaded-image check
  does not run where the image cannot be read (not CPython; not Mach-O, ELF or PE).
  Extension binaries are no longer in this item (R6-5);
* the `(path, inode, device, size, mtime_ns, ctime_ns)` stat-key limitation;
* **new:** a distribution installed into or removed from a `sys.path` directory within a
  process is seen only if the directory's `mtime_ns` changed (installers change it);
* no `RECORD` or hashless entries: sound, may make nodes uncacheable;
* solver internals.

Also new in graph.md: a `RECORD` entry that reaches a package only through `..` makes no
file installed (project code, sound), and `model_post_init` side effects repeat on every
rebuild.

**Gate (fix round 6).** `bash scripts/check.sh` on `8471636`, macOS arm64, exit code 0. Copied
from its output:
* cargo fmt clean; clippy clean with `-D warnings`; cargo test 92 passed, 0 failed, 8 ignored
  (the documented core defects);
* ruff "All checks passed!";
* pytest `829 passed, 3 xfailed in 104.50s`: the kept round-3 xfail, plus the two
  marked conflicts above;
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* notices up to date (69 crates, 17 Python packages);
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

This commit changes only this report.

## Round-7 re-check (fix round 6)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-r7`,
based on `feat/model-graph` at `9614990` (fix round 6: `8471636`; gate record `9614990`),
compared against `b7d178a` (round-6 verifier tip, the code before fix round 6). Date
2026-12-10. No implementation file is changed in this round. New suites:
`tests/verify_model_r7_*.py` (helpers `tests/_verify_model_r7_*.py`).

### Expectations (written and committed before any check was run)

Rule, as in rounds 5 and 6: a route that serves a result the code now loaded would not
produce, without an error, is a **defect** unless graph.md lists it under "Still not covered"
(then: documented). A route that makes a node uncacheable is **safe**. Every check is exact
(outcome strings, key equality, exception types); no numerical tolerance applies except in
the cost section (G), whose thresholds are stated there. Each defect gets a strict xfail
(`strict=True, raises=AssertionError`) with a minimal reproducer.

Unless stated otherwise, "rebuilt" means: a project extension built with value 1.0, a node
run in process 1 (`executed 1.0`), the binary rebuilt with value 2.0 (new inode, as
compilers write), the node run in process 2 against the same `ResultStore`. Pass:
`executed 2.0` or uncacheable. Fail: `cached 1.0`.

**A: R6-1, compiled code keyed by the binary that holds its code.**
* A1 controls (expected pass): module function `f`, method descriptor `amod.U.get`, bound
  C method `amod.U().get`, class attribute `f = amod.f`, `functools.partial(amod.f)`,
  `functools.partial(amod.U().get)`, a builtin function whose `__module__` is reassigned to
  `"math"`, a static type and a heap type named `builtins.X` (PyO3's default), a type
  re-exported by a second extension under another name. All re-run after a rebuild.
* A2 **a C type defined in extension A and subclassed in extension B**
  (`PyType_FromSpecWithBases`, B adds code of its own; the node calls a method B inherits
  from A); A rebuilt, B not. Expected: re-run or uncacheable. Hypothesis from reading
  `_canon_class` (a C type is keyed by `_c_code_identity` alone; bases are not walked):
  `cached 1.0` (defect).
* A3 **a heap type whose own code pointers all lie in the interpreter** (e.g.
  `Py_tp_getattro = PyObject_GenericGetAttr`, as the CPython tutorial writes it) while its
  behaviour comes from A's `tp_new` and `PyMemberDef` entries, which `_code_files` does not
  read (`__new__` is a `builtin_function_or_method` bound to `tp_new_wrapper`; member
  descriptors are not read). Expected: re-run or uncacheable. Hypothesis: keyed by the
  interpreter only, `cached 1.0` (defect).
* A4 **two images of one path in one process**: a multi-phase (PEP 489) extension imported,
  a function of it kept in a project global, the binary rebuilt, the module re-imported
  (`importlib.reload` or `del sys.modules[...]; import`), then the node reaching the *old*
  function makes its first key computation. Expected: uncacheable, or keyed by the old
  image's file version. Hypothesis: `_binary_identity` maps the path to the new module and
  ignores the image base, so the key names the new binary while the old code runs
  (defect, not documented).
* A5 **a project extension that calls a separately built project shared library**
  (`amod.so` linked to `libcore`); only `libcore` rebuilt. Expected: re-run, or the route
  listed in "Still not covered". Hypothesis: `cached 1.0` and not listed (defect).
* A6 ufuncs: `np.add` keyed by numpy's binary (pass); a ufunc made by a project extension
  and exposed by it, rebuilt: re-run; the same ufunc exposed only by a Python module:
  uncacheable with exactly one `CacheWarning` per process, never served.
* A7 the 25 unattributable `numpy.dtypes.*DType` classes: a node reaching one is
  uncacheable (`executed` in two processes), never mis-keyed. Census: every compiled
  object whose identity is the interpreter alone is either exposed by a builtin or stdlib
  module or has every code pointer in the interpreter's image (otherwise a defect).
* A8 Cython: covered by the implementer for scipy; re-run only the `__module__` lie on a
  second Cython function from another scipy binary (pass expected). No project Cython
  build if Cython is not installed (reported as not run).

**B: R6-2, owners and the per-directory index.**
* B1 two owners, each upgraded in turn between processes: re-run both times.
* B2 an owner installed (new `*.dist-info`) mid-process, after the index of that directory
  was built, then a module of the package first imported: its origin lists both owners
  (the directory's `mtime_ns` changed).
* B3 a `RECORD` rewritten in place mid-process (directory `mtime_ns` unchanged; no common
  installer does this): stale index. Judged on whether a stale result can be served; at
  most an observation.

**C: R6-3 / R6-6.**
* C1 NaN payloads keyed distinctly: alone, in a list/dict/tuple, as a code constant, in a
  float subclass, as the real or imaginary part of a `complex`, signalling NaN
  (`0x7ff0000000000001`), negative payload NaN. Same bits, same key.
* C2 corrupt records raise `CorruptResultError` from `ResultStore.get`: `NaN`, `Infinity`,
  `-Infinity` tokens, `1e999` (parses to infinity without a constant token), a 5000-digit
  integer (int-parsing limit), invalid UTF-8, and a record nested 100 000 levels deep.
  Hypothesis for the last: `RecursionError` escapes (wrong type; loud).

**D: R6-5, the loaded-image check.**
* D1 project extension rebuilt between import and first use, **both directions**: upgrade
  (1.0 → 2.0, store empty) and downgrade (2.0 → 1.0 when the store already holds the 1.0
  build's result under the 1.0 key). Expected: `executed <loaded value> cw=1` in the
  rebuilding process; never `cached <other value>`.
* D2 rebuild *after* first use in the same process: the key stays the old binary's and the
  value stays consistent with the loaded code (old value, cached or executed).
* D3 Mach-O: `LC_UUID` of two builds differing only in a writable global (`__DATA`) and
  only in a constant differ; two builds of identical source give identical files.
* D4 ELF on linux/arm64 (Docker `gcc:14`, offline, `--network none`, own container name,
  nothing else touched), with `_native.py` alone: with a build-id, a data-only change gives
  a different id (pass). **Without a build-id** the executable segment is compared:
  hypothesis: a change confined to `.data` (and, with `-z separate-code`, to `.rodata`)
  gives an equal id, so the check passes a stale image (defect if reachable; severity by
  how common build-id-less ELF builds are). Also `--build-id=0x…` fixed ids collide
  (deliberate configuration: observation).
* D5 graph.md's remaining window ("a Python module keyed by origin …") is stated
  precisely, and A4/A5 are the only undocumented windows found (any other is a defect).

**E: key schema `/7`.**
* E1 a `/5` and a `/6` record, under their own key and copied to the `/7` key's file, are
  never served.
* E2 completeness: each input class changes the key: a setting/parameter, node code, a
  reached project extension's bytes, an owning distribution's `RECORD`, `KEY_SCHEMA`.
* E3 stability: one node graph reaching sets, frozensets, dicts, NaNs, C functions, numpy
  and a project extension gives the same key in 3 fresh processes with `PYTHONHASHSEED`
  0, 1 and random.

**F: test-edit decisions.**
* F1 `verify_model_r6_keys.py::test_b7_…_documented` (strict xfail added): legitimate if
  its body pins only the defect and it now fails on its first assertion with
  `executed 1.0 cw=1`.
* F2 `verify_model_r5_keys.py::test_t_behaviour_of_the_shared_pairs` (strict xfail added):
  legitimate only if the conflicting assertion is the last one and the other assertions
  are still guarded somewhere that runs; otherwise coverage was lost (defect in the tests,
  minor).
* F3 mutation check: reverting each fix locally (never committed) makes at least one test of
  `tests/test_graph_fix6.py` or a former xfail fail: R6-1 (trust a builtin/stdlib
  `__module__` again), R6-2 (only the first owner), R6-3 (NaN by sign only), R6-4
  (`t.__module__`), R6-5 (no image check), R6-6 (no `parse_constant`, no conversion),
  schema `/7` → `/6`.

**G: cost.** Interleaved min-of-9 A/B, `b7d178a` vs `9614990`, 4 rounds, fresh processes,
ratios only. Thresholds (set now): first key computation reaching `np.add` costs at most
40 ms more than before (claim: about 11–15 ms more); steady-state `compute_inputs` on the
32-node test graph within ratio 1.10 (claim: unchanged). Above either: a finding (cost
disproportionate), not a correctness defect.

**H: gate.** `bash scripts/check.sh` on this branch, exit 0.

### Results

Environment: macOS 27.2 arm64 (APFS), CPython 3.13.18 (uv-managed), numpy 2.5.5, Apple clang;
fresh `.venv` built in this worktree (`uv sync --all-extras --all-groups`). Linux: Docker
`gcc:14` (linux/arm64, Debian CPython 3.13.5, GCC 14), `--network none`, container names
`af-r7-*`, `--rm`; no other container or image touched. Cython is **not installed**, so no
project Cython module was built (the Cython shape is reproduced in C, A3). Load average
19–32 during the runs.

Suites (copied from `uv run pytest -q`): `tests/verify_model_r7_keys.py` **28 passed, 9 xfailed**;
`tests/verify_model_r7_image_store.py` **16 passed, 2 xfailed**. Every xfail is `strict=True,
raises=AssertionError` and names its defect; with `--runxfail` exactly those fail.

#### A: R6-1, compiled-code attribution

Each rebuild row: value 1.0 → 2.0 between two processes sharing a `ResultStore`.

| Check | Expected | Result | Test (`verify_model_r7_keys.py`) |
|---|---|---|---|
| A1 module function, method descriptor, class attribute, `partial(f)`, `partial(U().get)`, `builtins.HB`, undotted static `SB`, function with `__module__ = 'math'` | re-run | **pass** (8) | `test_a1_*` |
| A2 control: `r7base.Base().get()`, base rebuilt | re-run | **pass** | `test_a2_control_*` |
| A2 `r7sub.Sub` (own C method) and `r7sub.Bare` (none) subclass `r7base.Base` (`PyType_FromSpecWithBases`); only `r7base` rebuilt | re-run | **fail → R7-3**: `executed 1.0`, `cached 1.0` (also at `b7d178a`: pre-existing) | `test_a2_subclass_in_another_extension_base_rebuilt_reruns[Sub, Bare]` |
| A3 heap type: custom `tp_new` + `PyMemberDef` + `tp_getattro = PyObject_GenericGetAttr` | re-run | **fail → R7-1**: `executed 1.0`, `cached 1.0`; at `b7d178a`: `executed 2.0` (**regression**) | `test_a3_…[generic_getattr]` |
| A3 Python-style class made by `type()` inside an extension (the shape of every Cython-compiled Python class) | re-run | **fail → R7-1**: `cached 1.0`; at `b7d178a`: `executed 2.0` (**regression**) | `test_a3_…[cython_shape]` |
| A3 installed: `numpy.random.bit_generator.ISeedSequence` | keyed by numpy | **fail → R7-1**: keyed `{"python": …}` only; at `b7d178a`: numpy's name, version, `RECORD` | `test_a3_installed_cython_class_is_keyed_by_its_distribution` |
| A4 `hold4.f = r7mp.f`; `r7mp` (PEP 489) rebuilt and re-imported; node reaches the old `f` | uncacheable | **fail → R7-2**: `executed 1.0` stored under the 2.0 binary's key; a fresh process running 2.0 gets `cached 1.0` | `test_a4_old_image_function_after_reimport_is_not_keyed_by_the_new_file` |
| A5 `r7wrap.so` calls `libr7core` (a project library it links); only the library rebuilt | re-run, or listed | **fail → R7-4**: `cached 1.0`; not in graph.md (pre-existing, also at `b7d178a`) | `test_a5_dependent_project_library_rebuilt_reruns` |
| A6 project ufunc exposed by its extension, rebuilt | re-run | **pass** | `test_a6_project_ufunc_exposed_by_its_extension_rebuilt_reruns` |
| A6 the same ufunc exposed only by a Python module | uncacheable, one `CacheWarning` per process | **pass**: `executed 1.0 cw=1` twice | `test_a6_project_ufunc_exposed_only_by_a_python_module_is_uncacheable` |
| A7 an unattributable `numpy.dtypes.*DType` reached by a node | uncacheable in every process | **pass** | `test_a7_unattributable_numpy_dtype_classes_make_nodes_uncacheable` |
| A8 a second scipy Cython binary with a lying `__module__` | — | **not run separately** (the implementer's `test_r6_1_cython_function_…` passes in the gate) | — |

**R7-1 cause and size (regression of fix round 6).** `_code_files` (`graph/node.py:1112`)
collects code pointers from a type's own namespace. A heap type made by `type()` (every
Cython-compiled Python class, `pyarrow` option classes, `ABCMeta` classes in Cython modules)
owns `__dict__`/`__weakref__` getset descriptors whose functions are the interpreter's
(`subtype_dict`); a C type with `tp_getattro = PyObject_GenericGetAttr` owns a
`__getattribute__` slot wrapper pointing into the interpreter. Neither `__new__` (a
`builtin_function_or_method` bound to the interpreter's `tp_new_wrapper`), member
descriptors, nor Cython functions are read. So `files == {interpreter}`, `_c_code_identity`
returns `{"python": …}` at step 1, and the binary that holds the behaviour never enters the
key. Round 5 keyed these types by the (honest) module that exposes them. Census
(`census.py`, all third-party extension modules' namespaces after importing numpy, scipy,
pandas, pyarrow, pydantic, matplotlib, casadi, AeroSandbox, NeuralFoil, AeroForge):
compiled objects keyed by the interpreter alone although only a non-stdlib module exposes
them: **95 at `/7`, 4 at `b7d178a`** (numpy `ISeedSequence`, pandas offsets such as
`YearEnd`, `CustomBusinessMonthEnd`, 60+ `pyarrow._compute.*Options`, `pyarrow.lib.Arrow*`).
Upgrading pandas or pyarrow, or rebuilding a project Cython module, therefore serves stale
results to nodes reaching those classes.

**R7-2 (R6-5 window not closed).** `_binary_identity(path, base, …)` maps a code address's
image *path* to the extension module now registered for that path and keys that module's
current file; the image *base* is not compared with the module's own image. A re-import
after a rebuild loads a second image of the same path when the path asked for is not the
first image's recorded one: on macOS through any symlinked directory (`/tmp`, `/var`, a
symlinked project), on Linux through another path string to the rebuilt file (checked in
Docker: same string → the old image is reused, other string → a second image). PEP 489
modules (Cython's default) re-execute on re-import; single-phase modules (PyO3) do not.
The old function, kept in any global, is then keyed by the new binary.

#### B: R6-2, owners

| Check | Expected | Result | Test (`verify_model_r7_image_store.py`) |
|---|---|---|---|
| B1 two owners, the first then the second upgraded between processes | re-run twice | **pass**: `executed 1.0`, `executed 2.0`, `executed 3.0` | `test_b1_either_of_two_owners_upgraded_between_processes_reruns` |
| B2 a second owner installed mid-process after the directory was indexed; a module first imported afterwards | both owners | **pass** | `test_b2_owner_installed_mid_process_enters_later_origins` |
| B3 `RECORD` rewritten in place mid-process | observation | **not run**; by reading: `_dist_records` caches the `RECORD` *text* per directory `mtime_ns`, so an in-place rewrite (no common installer does it) is unseen until the directory changes (O-R7-c) | — |

#### C: R6-3 / R6-6

| Check | Expected | Result | Test |
|---|---|---|---|
| C1 NaN payloads (quiet, signalling, sign) alone, in a list, tuple, dict, float subclass; same bits same key | distinct; equal | **pass** (15) | `test_c1_nan_payloads_get_distinct_keys_and_equal_bits_equal_keys` |
| C1 NaN payload as a code constant | distinct | **pass** | `test_c1_nan_payload_in_a_code_constant` |
| C1 NaN sign/payload as the real or imaginary part of a `complex` | distinct | **fail → R7-5**: `complex` is keyed by `repr()`, which prints every NaN as `nan` | `test_c1_complex_nan_sign_and_payload_get_distinct_keys[real, imag]` |
| C2 `NaN`, `Infinity`, `-Infinity`, `1e999`, `-1e999`, a 5000-digit integer, invalid UTF-8 | `CorruptResultError` | **pass** (7) | `test_c2_corrupt_record_raises_corrupt_result_error` |
| C2 a record nested 100 000 deep | `CorruptResultError` | **fail → R7-7**: `RecursionError` escapes `json.loads` (loud) | `test_c2_deeply_nested_record_raises_corrupt_result_error` |

#### D: R6-5, the loaded-image check

| Check | Expected | Result | Test |
|---|---|---|---|
| D1 upgrade between import and first use | `executed 1.0 cw=1`, then `executed 2.0` | **pass** (implementer's test, in the gate) | `test_graph_fix6.py::test_r6_5_*` |
| D1 **downgrade**: store holds the 1.0 build's result; a process imports 2.0, the identical 1.0 bytes are restored before the first key | `executed 2.0 cw=1`, never `cached 1.0` | **pass**: `executed 1.0`, `executed 2.0 cw=1`, `cached 1.0` (third run loads 1.0) | `test_d1_downgrade_…` |
| D2 rebuild after first use, same and a new node class, then a new process | consistent with loaded code | **pass**: `executed 1.0 \| cached 1.0 \| cached 1.0 \| cw=0`, then `executed 2.0` | `test_d2_…` |
| D3 Mach-O: `LC_UUID` of a `__DATA`-only change differs; identical source gives identical bytes | as stated | **pass** | `test_d3_macho_uuid_…` |
| D3 a dylib linked with `-no_uuid` | not loadable (graph.md) | **pass**: `dlopen` refuses it | `test_d3_macho_without_lc_uuid_is_not_loaded` |
| D4 ELF without build-id: two images differing only in `.data` | different identity | **fail → R7-6**: equal (`elf-text` covers the first executable `PT_LOAD` only) | `test_d4_elf_without_build_id_two_builds_differing_in_data_collide` |

D4 on linux/arm64 (`tests/_verify_model_r7_elf_probe.py`, `_native.py` alone, a library
loaded with `ctypes`, rebuilt on disk at a new inode, then the loaded identity compared with
the rebuilt file's):

| Build (GCC 14, `-O2`) | Identity kind | Rebuilt file collides with the loaded image |
|---|---|---|
| code change, default flags | `elf-text` | no |
| **`.data` change, default flags** | **`elf-text`** | **yes** |
| `.data` change, `--build-id=none` | `elf-text` | yes |
| `.rodata` change, `--build-id=none` (aarch64 default: no separate code) | `elf-text` | no |
| `.rodata` change, `--build-id=none -z separate-code` (x86-64 default) | `elf-text` | yes |
| `.data` change, `--build-id=0x1234abcd` (fixed id) | `elf-uuid` | yes (deliberate; O-R7-a) |

The `gcc:14` image's default link has **no GNU build-id** (upstream GCC passes `--build-id`
only when configured with `--enable-linker-build-id`; distribution compilers usually are), so
the `elf-text` fallback is the ordinary case for upstream GCC and LLVM toolchains. Bytes
compared without a build-id: the file range `[p_offset, p_offset + p_filesz)` of the first
`PF_X` `PT_LOAD` against the same range in memory (`p_vaddr − bias`). Initialised writable
data (`.data`, e.g. a coefficient table) and, under `-z separate-code`, all read-only data
lie outside it. In the R6-5 window such a rebuild keys the old code with the new digest.
In every case the loaded image matched its own file (no false alarm).

**Windows in graph.md.** The listed window (a Python module keyed by origin, changed between
import and first key computation) is stated precisely. Not listed: R7-2 (second image of one
path) and R7-6 (ELF without build-id); graph.md says "Extension binaries are checked against
the loaded image", which overstates both. R7-4 (dependent libraries) is a key-completeness
hole, not an R6-5 window, and is also not listed.

#### E: key schema `/7`

| Check | Result | Test |
|---|---|---|
| E1 `/5` and `/6` records never served (own key; copied with the envelope key edited) | **pass** by the existing `test_graph_fix4d.py::test_key_schema_is_v7_…[/5, /6]` and `verify_model_r6_keys.py::test_i_…`; the schema mutation (F3) shows both are real guards. No separate test written | — |
| E2 setting, node constant, declared version, `KEY_SCHEMA` each change the key | **pass** | `test_e2_each_input_class_changes_the_key` |
| E2 a reached project binary's bytes and an owning distribution's `RECORD` (file bytes unchanged) change the key, across processes | **pass** (3 distinct keys) | `test_e2_binary_and_owner_record_change_the_key` |
| E3 sets, frozensets, dicts, payload NaN, `-nan`, `inf`, `len`, `np.add`, a project C function, `partial(np.multiply)`, `np.float64`, an array: same key with `PYTHONHASHSEED` 0, 1, 12345, random | **pass** (1 key) | `test_e3_key_is_stable_across_processes_and_hash_seeds` |

#### F: test-edit decisions

* **F1 `verify_model_r6_keys.py::test_b7_…_documented`: legitimate.** Its body asserts only
  the defect (`executed 1.0`, `cached 1.0`, `executed 2.0`); with `--runxfail` it fails on
  its first element, `'executed 1.0 cw=1' != 'executed 1.0'`, which is the fix.
  `test_graph_fix6.py::test_r6_5_extension_rebuilt_between_import_and_first_use` is the
  positive guard.
* **F2 `verify_model_r5_keys.py::test_t_behaviour_of_the_shared_pairs`: legitimate.** The
  conflicting assertion (`_tkey(a) == _tkey(b)`) is the last; with `--runxfail` it fails
  there. The other assertions are facts about Python (a frozenset is hashable, a set is
  not, `copysign`, `struct.pack`), not about AeroForge, so no product coverage is lost.
  Splitting the test would have been cleaner (O-R7-d).
* **F3 mutation check (each fix reverted locally, never committed; tree clean after):**

| Reverted | Failing tests (`test_graph_fix6.py` / former xfails and verifier suites) |
|---|---|
| R6-1 (trust a builtin/stdlib or extension `__module__` first) | 2 / 4 (`test_b1_*` ×3, `test_b2_type_named_after_…`) |
| R6-2 (only the first owner) | 1 / 1 (`test_a3_upgrade_of_a_second_distribution_…`) |
| R6-3 (NaN by sign only) | 1 / 1 (`test_f_nan_payloads_…`) |
| R6-4 (`t.__module__`) | 1 / 1 (`test_b1_heap_type_without_module_attribute_…`) |
| R6-5 (no image check) | 3 / 1 (`test_b7` XPASS(strict)) |
| R6-6 (no `parse_constant`, no conversion) | 3 / 1 |
| `/7` → `/6` | 0 / 3 (`test_i_…`, `test_key_schema_is_v7_…[/5, /6]`) |

  Every fix is guarded; the replacement tests are real.

#### G: cost (interleaved min-of-9, `b7d178a` vs `9614990`)

Same `_core` binary in both trees (copied), `git archive` of each `python/aeroforge`, one
fresh process per sample, 9 per variant per round, 4 rounds, variants alternating; load
average 19–23. A 32-node chain whose every node holds `(np.add, np.multiply, math.sin,
len)` and calls `np.add`.

| Round | First key (class creation + first `compute_inputs`), new − old | Steady `compute_inputs` (min of 9 calls), new / old |
|---|---|---|
| 1 | +0.7 ms | 1.169 |
| 2 | −0.1 ms | 1.142 |
| 3 | +0.8 ms | 1.182 |
| 4 | +0.7 ms | 1.165 |

Control, same graph without compiled objects (2 rounds): steady ratio 0.961–1.011.
* First key: within the 40 ms threshold (pass). I did not see the claimed ~11 ms one-off
  `RECORD` index in this measurement; it may be paid earlier (at import) here.
* Steady state: **above the 1.10 threshold** when nodes reach compiled code: +1.3 to
  +1.6 ms per `compute_inputs` of this graph (≈14–18 %); unchanged without compiled code.
  `_code_files` caches per type but re-reads pointers and calls `dladdr` for every C
  function on every identity. The claim "`compute_inputs` cost is unchanged" holds only
  for graphs without compiled references (O-R7-b). In absolute terms (about 10 µs per
  compiled reference) the cost is proportionate; caching function attributions by `id`
  with an identity check, as for types, would remove it.

### Defects

| ID | Severity | New / pre-existing | Location | Defect | Recommended fix | Reproducer (strict xfail) |
|---|---|---|---|---|---|---|
| R7-1 | **major** | **new: regression of fix round 6** (round 5 keyed these correctly) | `graph/node.py:1112-1146` (`_code_files`), `:1171-1192` (`_c_code_identity` step 1) | A type whose own readable code pointers all lie in the interpreter (`__dict__`/`__weakref__` getsets of every `type()`-made class, hence every Cython-compiled Python class; a generic `tp_getattro`) is keyed by the interpreter alone; its `tp_new`, members and Cython methods in its own binary never enter the key. 95 installed objects affected here (numpy, pandas, pyarrow); project Cython classes and such C types serve stale results after a rebuild or upgrade. | Treat interpreter addresses of a *heap* type as "no code of its own" (fall through to step 2, exposure), or always add the exposing extension modules to the code-pointer binaries; also read `tp_new`/`tp_init`/`tp_call` from the type object. Needs key schema `/8`. | `verify_model_r7_keys.py::test_a3_type_whose_own_code_pointers_are_the_interpreters_rebuilt_reruns[generic_getattr, cython_shape]`, `::test_a3_installed_cython_class_is_keyed_by_its_distribution` |
| R7-2 | minor (needs a re-import after a rebuild in a live process; poisons the store for later processes) | new (an R6-5 window not documented) | `graph/node.py:1086-1100` (`_binary_identity` ignores `base` when a module is registered for the path) | A function of an old image, kept across a re-import of a rebuilt PEP 489 extension, is keyed by the new file's digest. | Require the code address's image base to equal the registered module's image base (`module_def_address` → `address_info`); otherwise uncacheable. About 5 lines. | `::test_a4_old_image_function_after_reimport_is_not_keyed_by_the_new_file` |
| R7-3 | major (ordinary for multi-module pybind11/nanobind/C projects) | pre-existing (since R5-2; same at `b7d178a`), not reported before | `graph/node.py:1619-1622` (`_canon_class`: a C type is keyed by `_c_code_identity` alone; bases are not walked) | A C type subclassing a C type of another extension is keyed by its own binary; rebuilding or upgrading the base's binary serves stale results. | Add each C base in `__mro__` (excluding `object`) with its own identity, or list in "Still not covered". | `::test_a2_subclass_in_another_extension_base_rebuilt_reruns[Sub, Bare]` |
| R7-4 | major (ordinary CMake layout: a core library plus a bindings module) | pre-existing, not reported before | `graph/node.py` (no route keys an extension's linked libraries); graph.md silent | A project shared library that a project extension links to is not in the key; rebuilding only that library (the bindings relink byte-identically) serves stale results. | Key the non-system libraries in each project extension's load commands (`LC_LOAD_DYLIB` / `DT_NEEDED`, resolved among loaded images), or list in "Still not covered" (advise bumping `version`). | `::test_a5_dependent_project_library_rebuilt_reruns` |
| R7-5 | minor (rare) | pre-existing class; R6-3's fix covers `float` only | `graph/node.py:1322` (`_canon`: `complex` → `repr`), `:331` (`_const_repr`) | The sign and payload of NaN parts of a `complex` share a key. | Key `complex` as `[_float_hex(real), _float_hex(imag)]` (also in `_const_repr`). | `::test_c1_complex_nan_sign_and_payload_get_distinct_keys[real, imag]` |
| R7-6 | minor (needs the R6-5 window, an ELF without build-id, and a data-only change) | new (R6-5 fix) | `graph/_native.py` (`_elf`, `_id_string`: `elf-text` hashes the first executable segment only) | Two ELF builds differing only in `.data` (or `.rodata` with `-z separate-code`) get the same identity, so a stale loaded image passes the check. Upstream GCC (the `gcc:14` image) links without build-id by default. | On Linux compare the loaded mapping's device and inode (`/proc/self/maps`) with the hashed file's signature, which needs no build-id; or treat a missing build-id as "cannot tell → uncacheable when the file's `ctime` is after the import"; at minimum, document. | `verify_model_r7_image_store.py::test_d4_elf_without_build_id_two_builds_differing_in_data_collide`; Docker evidence above |
| R7-7 | minor (loud; wrong exception type, as R6-6 was) | pre-existing | `project/results.py:84-86` (`_read` catches `ValueError` only) | A deeply nested stored record raises `RecursionError`, not `CorruptResultError`. | Catch `RecursionError` with `ValueError` there. | `::test_c2_deeply_nested_record_raises_corrupt_result_error` |

Observations (not defects):
* **O-R7-a.** A fixed ELF build-id (`--build-id=0x…`) makes every build look identical to
  the check; a deliberate configuration.
* **O-R7-b.** Steady-state `compute_inputs` is 14–18 % slower when nodes reach compiled code
  (G); the PR's "unchanged" claim is true only without compiled references.
* **O-R7-c.** The per-directory owner index keeps `RECORD` text until the directory's
  `mtime_ns` changes; an in-place `RECORD` rewrite (no common installer) is unseen within
  the process.
* **O-R7-d.** F2's re-marked test would read better split (its Python-fact assertions then
  keep running).

### Docs: graph.md claims

| Claim | Verdict |
|---|---|
| Compiled code is keyed by "the binaries that hold their code" | **Not true** for R7-1 (regression), R7-3 and R7-4 |
| "The module an object names is never trusted on its own" | True (A1, and the R6-1 routes) |
| "Extension binaries are checked against the loaded image" (R6-5) | **Overstated**: R7-2 (second image of one path) and R7-6 (ELF without build-id) |
| Mach-O: "current macOS loads no binary without [`LC_UUID`]" | True (D3) |
| Remaining window, Python modules keyed by origin | Precise |
| Unattributable compiled code is uncacheable, never mis-keyed | True for the DType classes and run-time ufuncs (A6, A7); R7-1/R7-2 are mis-keyed, not unattributable |
| Owners, mid-process installs | True (B1, B2) |
| NaN keyed by its bit pattern | True for `float`; not for `complex` (R7-5) |
| `NaN`/`Infinity` records raise `CorruptResultError` | True; deep nesting raises `RecursionError` (R7-7) |
| `compute_inputs` cost unchanged | Only without compiled references (O-R7-b) |

### Recommendation

**Statuses.** `model` and `project`: unchanged from round 6 (`project` numerically verified
within the approval-integrity threat model; R7-7 is minor). `graph`: stays **implemented**.

**PR #18: do not merge yet; one more small fix round.** Fix round 6 is real for what it
names: R6-1's four routes, R6-2, R6-3 (float), R6-4, R6-5 (upgrade and downgrade, after-use
consistency, Mach-O) and R6-6 hold, every fix is guarded by a test that fails when the fix
is reverted, the two re-marked verifier tests are legitimate, and keys are stable across
hash seeds. But the R6-1 rewrite introduced a regression that serves stale results:
1. **R7-1 (must fix):** keyed-by-interpreter types, including every Cython-compiled Python
   class and installed numpy/pandas/pyarrow classes. About 10 lines in `_code_files` /
   `_c_code_identity`; schema `/8`.
2. **R7-2 (should fix, about 5 lines)** and **R7-3** (fix by walking C bases, about 5
   lines, or list it).
3. **R7-4 and R7-6:** list in graph.md "Still not covered" (or fix as suggested); correct
   the "checked against the loaded image" sentence.
4. R7-5 and R7-7 are one-liners and may follow the merge.

**What #18 gates.** No public API change is needed for any of these; #20, #27, #28, #29,
#31, #32 and #34 can keep rebasing. R7-1 matters to any adapter that reaches Cython-compiled
classes (scipy, pandas, pyarrow) through node code.

**Gate.** `bash scripts/check.sh` on this branch at `20693fc` (all round-7 tests; the next
commit changes only this report), macOS arm64, exit code 0. Copied from its output:
* cargo fmt clean; clippy clean with `-D warnings`; cargo test 92 passed, 0 failed, 8 ignored;
* ruff "All checks passed!";
* pytest "873 passed, 14 xfailed in 130.62s": 829 + 44 new passed; the 11 new strict xfails
  plus the 3 kept before;
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages (149 pass, 2 needs-review, 2 not-installed, as before);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

A first gate run failed at ruff on the new suites (12 lint errors, no test run affected);
fixed in `20693fc` before this run.

## Implementer resolution of round 7 (fix round 7)

Implementer: fix agent. Base: `verify/model-r7` at `648e738` merged into `feat/model-graph`.
All seven defects are fixed (none moved to "Still not covered"); the key schema is
`aeroforge.graph.key/8`. Each of the eight strict xfails of `verify_model_r7_*.py` now passes
with only its marker removed (bodies unchanged). New tests: `tests/test_graph_fix7.py`
(19 tests).

| Defect | Fix | Tests |
|---|---|---|
| R7-1 heap types keyed by the interpreter | A heap type is keyed by the images of its *own* code: the type slots it does not inherit (24 function slots read from the type object, each slot address validated against `tp_basicsize`/`tp_itemsize`/`tp_flags`/`tp_base`/`tp_weaklistoffset`/`tp_dictoffset`), its own C descriptors, its `PyMemberDef` names (the `d_member` name pointer is located in an image), and the compiled functions in its own namespace (C functions by their `PyMethodDef`, Cython functions by their `__globals__` module). If none: the module it honestly claims (stdlib → `python`; an extension module → that module), else the extension modules that expose it, else uncacheable. The interpreter is never added to a heap type's key. Static types and C functions keep their code-pointer images plus `python` when interpreter code is present. | `verify_model_r7_keys.py::test_a3_…[generic_getattr, cython_shape]`, `::test_a3_installed_cython_class_is_keyed_by_its_distribution`; `test_graph_fix7.py::test_r7_1_*` (5) |
| R7-2 old image after a re-import | `_check_module_image`: the code address's image base must equal the image base of the registered module's `PyModuleDef` (the module is found by the realpath of the image's file); the loaded image must then match the hashed file (`LC_UUID`/build-id; on Linux without build-id the mapping's device and inode, R7-6). Otherwise uncacheable ("code of another image of …"). | `::test_a4_old_image_function_after_reimport_is_not_keyed_by_the_new_file`; `test_r7_2_type_of_the_old_image_after_reimport_is_uncacheable` |
| R7-3 C bases | `_canon_class` of a C type adds `"bases": [_canon_class(b) for b in __bases__ if b is not object]` (recursive, so the whole C MRO). | `::test_a2_subclass_in_another_extension_base_rebuilt_reruns[Sub, Bare]`; `test_r7_3_c_type_key_includes_its_bases` |
| R7-4 linked project libraries | Each keyed binary's load commands are parsed from the hashed file (`LC_LOAD_DYLIB`/`LC_LOAD_WEAK_DYLIB`/`LC_REEXPORT_DYLIB`/`LC_LOAD_UPWARD_DYLIB` + `LC_RPATH`; `DT_NEEDED`; PE imports) and resolved among the **loaded** images (macOS `_dyld_*` with the in-memory `LC_ID_DYLIB` or `@rpath`/`@loader_path`/`@executable_path` expansion; Linux `dl_iterate_phdr` by path, then by `DT_SONAME`; Windows `GetModuleHandleW`). Exactly one match is keyed (its file identity, with the same loaded-image check), transitively; two or more is ambiguous → uncacheable (no search-order tie-break: dyld reuses a copy already loaded under the same install name, checked); a non-weak dependency with no loaded match → uncacheable. Skipped: OS libraries; libraries covered by the extension's distribution `RECORD` (sha in the set) or under the platform package root. | `::test_a5_dependent_project_library_rebuilt_reruns`; `test_r7_4_*` (6) |
| R7-5 `complex` | Keyed by the bits of both parts (`float.hex` of each, NaN sign and payload included) in `_canon`, `_const_repr` and the base view of a `complex` subclass. | `::test_c1_…[real, imag]`; `test_r7_5_complex_is_keyed_by_the_bits_of_both_parts` |
| R7-6 ELF without build-id | The in-memory id comes from `/proc/self/maps` (device, inode, path of the mapping at the image base). It is `elf-text:<sha256 of every PT_LOAD's file bytes>` only when that device and inode are the hashed file's and every read-only segment in memory equals the file's bytes; otherwise `elf-stale:…` (never equal to a file id) → uncacheable. Without `/proc/self/maps`: `elf-ro:` over read-only segments. The file id hashes every `PT_LOAD`. | `verify_model_r7_image_store.py::test_d4_elf_without_build_id_two_builds_differing_in_data_collide`; `test_r7_6_elf_identity_covers_every_loaded_segment`; Docker below |
| R7-7 deep nesting | `results.MAX_DEPTH = 200`. A linear-time scan (strings stripped, brackets only) bounds nesting: `put` refuses a deeper result (`ValueError`), `_read` raises `CorruptResultError`; `RecursionError` is also mapped to `CorruptResultError`. A 4 MB record scans in 46 ms, the 100 000-deep attack input in 95 ms. | `::test_c2_deeply_nested_record_raises_corrupt_result_error`; `test_r7_7_*` (2) |

**Census** (`census7.py`: every non-stdlib module namespace after importing numpy, scipy,
pandas, pyarrow, pydantic, matplotlib, casadi, AeroSandbox, NeuralFoil and aeroforge;
1459 modules; each compiled object's identity classified):

| | attributed to a distribution/project image | interpreter only | unattributable (uncacheable) | other |
|---|---|---|---|---|
| fix round 6 (`9614990`) | 4169 | 91 | 25 | 9 |
| fix round 7 | 4260 (2031 C functions, 807 C types, 481 ufuncs, 941 Cython functions) | 1 (`dill`'s `PyCapsuleType`, which is `type(capsule)`, the interpreter's own) | 24 (numpy's run-time DType classes) | 9 |

Spot checks: `ISeedSequence` → numpy, `YearEnd` → pandas, `CastOptions` → pyarrow,
`scipy…_vode.error` → scipy, `functools.partial` → python; casadi's 1551 C functions were
unattributable until `@loader_path` without a trailing path was expanded.

**Linux (Docker `gcc:14`, linux/arm64, `--network none`, offline).** R7-6: upstream gcc
links without build-id, giving `elf-text`; the loaded image equals its file; after a
`.data`-only rebuild (new inode) the check gives `elf-stale` → uncacheable. An in-place
overwrite (same inode) passes the check with or without build-id (documented below).
`loaded_images` bases equal `dladdr` bases. R7-1/R7-3: P, K, M, `Sub`, `Bare` keyed by
their own binaries. R7-2: old function and old type uncacheable, the new ones keyed.
R7-4: plain → keyed by the library; other copy first → ambiguous (glibc loads its own copy
when the library has no `SONAME`); both loaded → ambiguous; rebuilt → "not the file on
disk"; `SONAME` match keyed.

**Cost** (verifier round 7: round-6 steady state 1.14–1.18× with compiled references; the
round-6 "unchanged" statement is withdrawn in graph.md). Round 7 caches each compiled
object's identity (by `id`, weakly; invalidated when the module it depends on is
re-registered or replaced, or a heap type's bases or namespace change). Interleaved
fresh processes, 32 nodes each holding `np.add`, `np.multiply`, `math.sin`, `len`, min of
9 per variant per round, load average 108–118 (noise about ±10 %):

| round | steady r5 (`b7d178a`) | r6 (`9614990`) | r7 | r7/r5 | r6/r5 | first key r5 / r6 / r7 |
|---|---|---|---|---|---|---|
| 1 | 12.53 ms | 14.04 | 13.02 | 1.040 | 1.121 | 47.0 / 58.0 / 96.9 ms |
| 2 | 12.98 | 14.99 | 12.33 | 0.950 | 1.155 | 41.7 / 90.6 / 76.1 |
| 3 | 11.54 | 14.24 | 12.33 | 1.068 | 1.234 | 42.2 / 86.3 / 45.0 |
| 4 | 11.89 | 12.01 | 11.08 | 0.932 | 1.010 | 42.5 / 48.9 / 43.8 |
| control 1 (no compiled refs) | 10.24 | 10.93 | 10.70 | 1.045 | 1.067 | 33.0 / 35.3 / 33.4 |
| control 2 | 10.15 | 10.88 | 11.31 | 1.114 | 1.071 | 33.2 / 32.1 / 35.2 |

Steady state: r7 is within noise of round 5 (0.93–1.07). The first key in a process pays
the one-off `RECORD` index (152 distributions), loaded-image enumeration and link checks:
first `np.add` identity 70–92 ms in fresh processes (r6 and r7 alike, against 9–34 ms in
round 5), then cached.

**Test edits.** Markers removed: the six in `verify_model_r7_keys.py` and the two in
`verify_model_r7_image_store.py` (bodies unchanged). Schema literal `/7` → `/8`:
`test_graph_key3.py`, `verify_model_r5_outputs.py:659`, `test_graph_fix4.py:472`,
`verify_model_r6_keys.py:605`, `verify_recheck2_keys.py:690` (precedent of rounds 4–6).
`test_graph_fix4d.py`: the schema test renamed and parametrised over `/5`, `/6`, `/7`.
`test_graph_fix4.py`: `_clear_origin_caches` also clears the new identity, link and
library caches; the stdlib test clears the identity cache after monkeypatching
`_python_identity` (the cached identity would otherwise hide the patch).

**Still not covered (additions to graph.md this round):** a loaded binary overwritten in
place (same inode); libraries opened at run time (`dlopen`, ctypes), weak dependencies not
loaded, and operating-system libraries; a `RECORD`-listed bundled library hand-edited;
linked libraries where the loaded images cannot be listed (not CPython).

**Design notes.** Approval-integrity threat model
scope unchanged. Key schema `/8` (every `/7` record re-runs once). `MAX_DEPTH = 200` for
stored results. Ambiguous library resolution is uncacheable rather than tie-broken.

## Round-8 re-check (fix round 7)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-r8`,
based on `feat/model-graph` at `0fc58e0` (fix round 7, key schema `/8`), compared against
`648e738` (round-7 verifier tip, the code before fix round 7). Date 2026-12-10. No
implementation file is changed in this round. New suites: `tests/verify_model_r8_*.py`
(helpers `tests/_verify_model_r8_*.py`).

### Expectations (written and committed before any check was run)

Rule, as in rounds 5 to 7: a route that serves a result the code now loaded would not
produce, without an error, is a **defect** unless graph.md lists it under "Still not covered"
(then: documented). A route that makes a node uncacheable is **safe**. Every check is exact
(outcome strings, key equality, exception types); no numerical tolerance applies except in
the cost section (H). Each defect gets a strict xfail (`strict=True, raises=AssertionError`)
with a minimal reproducer. "Rebuilt" has round 7's meaning (value 1.0, then 2.0 at a new
inode, two processes sharing a `ResultStore`; pass `executed 2.0` or uncacheable, fail
`cached 1.0`).

**A: R7-1, heap-type identity, beyond the round-7 reproducers.**
* A1 a class made at run time by `type()` in *project* code holding a C function of a
  project extension (as a plain attribute, `staticmethod`, `classmethod`), once with a
  project `__module__` and once claiming the extension's name: the extension rebuilt → re-run.
* A2 slots: a heap subclass in extension B of a heap type of extension A that **overrides**
  a slot A defines (`tp_call`), and one that **inherits** it; rebuilding the binary whose
  slot runs re-runs the node (B for the override, A for the inherited slot).
* A3 metaclasses: a C heap metaclass of extension A with its own `tp_call`; a class made with
  it by project code (`class X(metaclass=M)`) and one made inside extension B; rebuilding A
  re-runs a node that calls `X()`.
* A4 `__slots__`: a `type()`-made class claiming an extension, with `__slots__` and a C
  method: keyed by that extension (member names on the heap are skipped, not a reason to be
  uncacheable); rebuilt → re-run.
* A5 methods reassigned after creation, before the first key (`K.get = staticmethod(B.g)`):
  keyed by B's binary. After the first key in the same process: the key follows the new
  namespace (snapshot), or the route is "run-time patching of a compiled type" (documented).
  Also `staticmethod.__init__` re-initialised in place (same object, new callable):
  hypothesis: the snapshot cannot see it (observation if documented by the run-time
  patching item).
* A6 **compiled code that reaches project Python code**: an extension whose module namespace
  holds a project Python function it calls (Cython's shape for `from helper import h` in a
  `.pyx`), and a `type()`-made class of an extension holding a project Python function as a
  class attribute. The helper's source edited between processes. Hypothesis: keyed by the
  binary only, `cached 1.0`; not listed in graph.md → defect (pre-existing if the same at
  `648e738`).
* A7 census (own script): with numpy, scipy, pandas, pyarrow, pydantic, matplotlib, casadi,
  AeroSandbox, NeuralFoil, dill and AeroForge imported, every compiled object in non-stdlib
  namespaces classified. Claim to confirm: exactly one interpreter-only object
  (`dill`'s `PyCapsuleType`) and 24 unattributable (numpy `DType` classes). Pass: same
  counts, or every difference explained and harmless.
* pybind11/nanobind: run only if installed (they are not expected to be).

**B: the per-object identity cache (`_cached_identity`): can it serve a stale identity?**
Pass in every case: the cached identity equals what the same computation returns with every
identity cache cleared in the same process state (differential check), or the node is
uncacheable; never a key naming code that does not run.
* B1 `importlib.reload` of a rebuilt PEP 489 extension through a symlinked directory (a
  second image): old functions/types kept in globals → uncacheable; new ones keyed by the
  new binary; keys computed before the reload are not reused for the old objects after it
  with a different meaning.
* B2 `del sys.modules[name]` and re-import; B3 a different module object registered under
  the same name (`sys.modules[name] = other`), then restored.
* B4 a mutable heap type's method replaced after the first key: same-process key follows
  the namespace (differential check).
* B5 `id()` reuse: objects with identities computed, deleted, and new objects created until
  one gets an old `id` (types made by `type()`, C functions made at run time): the new
  object's identity is its own. Non-weak-referenceable objects are not cached.
* B6 threads: 16 threads computing keys of graphs reaching compiled code, concurrently with
  a thread reloading/re-registering modules: every key equals the single-threaded key for
  the same state; no exception other than the documented uncacheable ones.

**C: R7-4, linked libraries.** macOS natively, linux/arm64 in the existing `gcc:14` image
(offline, `--network none`, own container names `af-r8-*`, `--rm`, nothing else touched).
* C1 transitive: extension → `libA` → `libB`; only `libB` rebuilt → re-run.
* C2 resolution: `@rpath` (through the extension's `LC_RPATH`), `@loader_path`, a library
  with an absolute install name; Linux `DT_RUNPATH` with `$ORIGIN`, and `DT_SONAME` differing
  from the file name. Each keyed (rebuilt → re-run).
* C3 two loaded copies of one library (another copy loaded first by `ctypes`, or both
  loaded): uncacheable or keyed by the copy that the extension really calls (checked by its
  value).
* C4 a weak library (`-weak_library`) absent at run time: the node stays cacheable and keyed
  by the extension; present: keyed and rebuilt → re-run.
* C5 Linux: a library loaded by another name whose `DT_SONAME` the extension's `DT_NEEDED`
  names, while a *different* file whose base name equals that `DT_NEEDED` is also loaded.
  Hypothesis from reading `_resolve_linked` (file name first, `DT_SONAME` only if no file
  name matches): the wrong file is keyed (defect if reachable in a plausible layout).

**D: R7-6, ELF without build-id** (Docker): `.data`-only rebuild at a new inode → `elf-stale`
(uncacheable); in-place overwrite (same inode) → passes, as graph.md now lists; device and
inode of `/proc/self/maps` agree with `stat` for files on the container's overlay root and on
a bind mount (otherwise: false alarms → observation).

**E: "Still not covered".** Each item checked against the code for precision; any further
window found is a defect (or an observation if it cannot serve a stale result).

**F: key schema `/8`.** F1 `/5`, `/6`, `/7` records (own key; copied to the `/8` key file) are
never served. F2 one graph reaching sets, dicts, NaNs, `complex`, C functions, numpy, a
project extension and a linked project library gives one key in 3 fresh processes with
`PYTHONHASHSEED` 0, 1 and random.

**G: test integrity.** AST diff of every test file between `648e738` and `0fc58e0`: the only
changes are the removed xfail markers, the `/7` → `/8` literals, the `test_graph_fix4d.py`
parametrisation, and the cache clears in `test_graph_fix4.py`. Each cache clear judged:
legitimate only if the test it is in would otherwise observe a value the production code
would also return (not a stale-cache defect).

**H: cost.** Interleaved min-of-9, fresh processes, 4 rounds, `b7d178a` (round 5) vs
`0fc58e0`, the round-7 32-node graph. Thresholds (set now): steady `compute_inputs` ratio
≤ 1.10 (claim 0.93–1.07); first key in a process ≤ 60 ms above round 5 (claim 44–97 ms vs
42–47 ms). Above either: a finding (cost), not a correctness defect.

**I: gate.** `bash scripts/check.sh` on this branch, exit 0.

### Results

Environment: macOS 27.2 arm64 (APFS), CPython 3.13.18 (uv-managed), numpy 2.5.5, Apple clang;
fresh `.venv` built in this worktree (`uv sync --all-extras --all-groups`). Linux: the existing
Docker `gcc:14` image (linux/arm64, Debian CPython 3.13.5, GCC 14), `--network none`, `--rm`,
container names `af-r8-*`; no other container or image touched. Cython, pybind11 and nanobind
are **not installed**, so their shapes are reproduced in C (a `type()`-made class claiming an
extension is exactly what Cython emits for a Python class). Load average 50–110 during the runs.
Old code for "new or pre-existing" was run from `git archive` copies of `648e738` and
`b7d178a` on `PYTHONPATH` (same `_core` binary), never from another worktree.

Suite (copied from `uv run pytest -q`): `tests/verify_model_r8_keys.py` **25 passed, 5
xfailed**. Every xfail is `strict=True, raises=AssertionError` and names its defect.
Evidence scripts: `tests/_verify_model_r8_linux_probe.py` (+ `.sh`, run in Docker with
`_native.py` and `node.py` mounted read-only), `tests/_verify_model_r8_census.py`.

#### A: R7-1 heap types, beyond the round-7 reproducers

| Check | Expected | Result | Test (`verify_model_r8_keys.py`) |
|---|---|---|---|
| A1 `type()` class made at run time in project code holding `amod.f` (plain, `staticmethod`), claiming `amod` (with and without `amod.T = T`), `classmethod(amod.g)`; `amod` rebuilt | re-run | **pass** (5) | `test_a1_*` |
| A2 `r8sb.Over` overrides `tp_call` of `r8sa.Base`; `r8sb` rebuilt | re-run | **pass** | `test_a2_overriding_*` |
| A2 `r8sb.Inh` inherits `tp_call`; `r8sa` rebuilt | re-run | **pass** | `test_a2_inherited_*` |
| A3 `r8meta.Y`, made by C metaclass `M` inside the same extension | re-run | **pass** | `test_a3_class_made_by_a_c_metaclass_*` |
| A3 project `class X(metaclass=r8meta.M)`; node calls `X()` (`M.tp_call`); `r8meta` rebuilt | re-run | **fail → R8-2**: `executed 1.0`, `cached 1.0` (same at `648e738` and `b7d178a`) | `test_a3_project_class_with_a_c_metaclass_*` |
| A3 project Python metaclass `PM.__call__` edited (no compiled code at all) | re-run | **fail → R8-2**: `cached 1.0` (same at `648e738`, `b7d178a`) | `test_a3_project_class_with_a_python_metaclass_*` |
| A4 `type()` class of an extension with `__slots__ = ("a", "b")` and a C `staticmethod`, as `K.get()` and on an instance | re-run (heap-located member names skipped, not unattributable) | **pass** (2) | `test_a4_*` |
| A5 `K.get = staticmethod(amod.f)` before the first key; `amod` rebuilt | re-run | **pass** | `test_a5_*` |
| A6 control: the project helper reached directly; the extension module held as a value | re-run | **pass** (2) | `test_a6_control_*` |
| A6 `r8cb.f` (C) calls `h`, a project Python function held in `r8cb`'s namespace (Cython's `from r8helper import h`); `r8helper.py` edited | re-run | **fail → R8-1**: `cached 1.0` (same at `648e738`, `b7d178a`) | `test_a6_c_function_calling_*` |
| A6 `r8cb.K` (`type()` class claiming `r8cb`) holding `staticmethod(h)`; helper edited | re-run | **fail → R8-1**: `cached 1.0` (same at `648e738` and `b7d178a`) | `test_a6_compiled_class_holding_*` |
| pybind11 / nanobind | — | **not run** (not installed) | — |

**A7 census** (`_verify_model_r8_census.py`; numpy, scipy, pandas, pyarrow, pydantic,
matplotlib, casadi, AeroSandbox, NeuralFoil, dill, AeroForge imported; 1212 non-stdlib modules,
fewer than the implementer's 1459 because fewer submodules were imported). Each object
classified by its full canonical form (`_canon`, so C bases are included):

| attributed | interpreter only, no stdlib module exposes it | stdlib objects re-exported (interpreter, correct) | unattributable | other |
|---|---|---|---|---|
| 4128 (1992 C functions, 714 C types, 481 ufuncs, 941 Cython functions) | **1**: `dill._dill.PyCapsuleType` (= `type(capsule)`) | 119 (`itertools.chain` in pydantic, `bisect` in scipy, ...) | **26**: the 24 `numpy.dtypes.*DType` classes, plus `numpy.ctypeslib._ctypeslib._ndptr_base` (`ctypes.c_void_p`) and `scipy._lib._ccallback.PyCFuncPtr` (`_ctypes.CFuncPtr`) | 1 (`pyarrow.json_`, a `DataType` default: uncacheable as before) |

The claim holds for each object's own identity: exactly one interpreter-only object
(`PyCapsuleType`), and the 24 DType classes are uncacheable. The two extra unattributable
objects come from R7-3's base walk: their base `_ctypes._CData` is a heap type that `_ctypes`
does not expose and that has no code of its own outside the interpreter, so every ctypes
`Structure`, `Union`, `c_void_p` or `CFuncPtr` reached by a node is now uncacheable (at
`648e738`: keyed by the interpreter). Safe, loud (one `CacheWarning`), but a cacheability
regression not stated in graph.md (O-R8-c).

#### B: the per-object identity cache

Method: a differential check. After each operation the identity served (cache in use) is
compared with the identity computed with `_identity_cache` and `_type_code_cache` cleared in
the same process state.

| Check | Expected | Result | Test |
|---|---|---|---|
| B1 `amod` (single-phase), `r7mp` (PEP 489), `r7cls.K` (`type()` class) rebuilt and re-imported through a symlinked directory (second images): old objects | uncacheable, never the new key | **pass**: all four old objects uncacheable; cached = fresh; values 1.0 (old) / 2.0 (new) | `test_b1_to_b4_cached_identity_equals_a_fresh_computation` |
| B1 new objects; then `importlib.reload(r7mp)` (new spec object) | keyed by the new binary; cached = fresh | **pass** | same |
| B2/B3 `sys.modules["amod"]` replaced by another module object, then restored | cached = fresh | **pass** while replaced; after restoring, the entry computed while replaced keeps the `{"library": d}` form where a fresh computation gives `{"binary": d}`, **same digest**: a key miss, never stale (O-R8-e) | same (+ probe) |
| B4 `K.get` replaced, then deleted, after the first key | follows the namespace | **pass** | same |
| B4 `staticmethod` object in `K`'s namespace re-initialised in place (`K.__dict__["z"].__init__(amod.f)`) | documented ("run-time patching of a compiled type") | snapshot unchanged, cached identity names `r7cls`'s binary while `K.z()` runs `amod`'s code: **documented route** (O-R8-a) | probe only |
| B5 `id()` reuse: 3000 run-time types and 24 re-imported C functions, one alive at a time | no stale identity | **no reuse occurred**: the snapshot holds the type's own `__dict__`/`__weakref__` getsets, which reference the type, so every keyed mutable heap type stays alive (O-R8-d); re-imported single-phase modules stay alive in the interpreter's extension cache. The guard itself: a planted entry with a dead weak reference under a live object's `id` is recomputed | `test_b5_an_entry_whose_object_died_is_never_served` |
| B5 objects that cannot be weakly referenced (`np.add`, every ufunc) | not cached | **pass** (recomputed on each call) | probe |
| B6 16 threads × 10 passes over 16 node classes (numpy, `math`, `amod.f`, `amod.U`, `r7cls.K`, `r7sub.Sub`) while a thread replaces and restores the modules in `sys.modules` | single-threaded keys, no exception | **pass**: 0 wrong keys, 0 errors | `test_b6_threads_compute_the_single_threaded_keys` |

Mutation check (each guard of `_cached_identity` removed in a scratch copy of the tree, never
committed): no snapshot → `test_r7_1_identity_follows_a_changed_namespace…` and `test_b1…`
fail; no module-dependency check → `test_cost_identity_cache_is_invalidated…` and `test_b1…`
fail; no weak-reference check → only `test_b5…` (new this round) fails. Every guard is real;
the weak-reference guard had no test before this round.

**No path was found on which the cache serves a stale identity** (B4's in-place re-init is the
documented run-time patching of a compiled type).

#### C: R7-4, linked libraries

| Check | Expected | Result | Test / evidence |
|---|---|---|---|
| C1 ext → `libr8mid` → `libr8leaf`; leaf rebuilt (macOS) | re-run | **pass** | `test_c1_transitive_library_rebuilt_reruns` |
| C1 `libr8mid` without `LC_RPATH`, its `@rpath/libr8leaf` resolved through the extension's run paths (macOS) | re-run | **pass** | `test_c1_rpath_of_the_loader_chain_*` |
| C2 `@loader_path/libs/…` and an absolute install name (macOS) | re-run | **pass** (2) | `test_c2_install_name_forms_*` |
| C3 another file with the same base name, other install name, loaded first by ctypes | the extension's copy keyed | **pass** (`executed 1.0`, `executed 2.0`; not 9.0) | `test_c3_*` |
| C4 weak library absent at run time; extension rebuilt | cacheable, re-run | **pass** | `test_c4_weak_library_missing_*` |
| C4 weak library present; library rebuilt | re-run | **pass** | `test_c4_weak_library_present_*` |
| Linux: transitive `DT_RUNPATH $ORIGIN`, both libraries keyed with the right digests; leaf rebuilt in the same process → "not the file on disk" | as stated | **pass** | Docker, mode `transitive` |
| Linux: `DT_NEEDED libr8leaf.so.1` bound by `DT_SONAME` to `libr8leaf.so.1.2` (loaded first under that name) | keyed by that file | **pass** | Docker, mode `soname` |
| **C5** Linux: as above, plus a *different* file `other/libr8leaf.so.1` (same `DT_SONAME`) loaded | ambiguous (uncacheable) or the bound file | **fail → R8-3**: `f() == 1.0` (bound to `libr8leaf.so.1.2`, digest `47dd59f8…`) but the key names `other/libr8leaf.so.1` (`403542ae…`) | `test_c5_soname_and_file_name_candidates_are_ambiguous`; Docker, mode `soname_other_basename` |

#### D: R7-6, ELF without build-id (Docker, upstream GCC default: no build-id)

| Check | Overlay root (`/w`) | Bind mount from macOS (`-v …:/bind`) |
|---|---|---|
| `/proc/self/maps` device/inode vs `stat` of the file | equal (`0:73`, same inode) | **device differs** (`0:52` vs `0:50`), inode equal |
| freshly loaded, unchanged library: in-memory id = file id | **yes** (`elf-text:`) | **no** (`elf-stale:`): uncacheable although nothing changed (O-R8-b) |
| `.data`-only rebuild at a new inode | `elf-stale:` ≠ file id → uncacheable (pass) | uncacheable |
| in-place overwrite (same inode, `.data` 1 → 7) | check **passes** while the process still returns 1.0: exactly the window graph.md now lists | (fails, false alarm) |

`tmpfs` (`/dev/shm`) is `noexec` in the image: not testable. The in-place window is listed
honestly and precisely ("read-only pages show the new bytes, writable pages already copied
keep the old ones").

#### E: "Still not covered"

Every listed item was checked against the code and is stated precisely (the in-place
overwrite and the weak/run-time/OS library items were also reproduced above). Not listed,
and each serving a stale result:
* **R8-1** compiled code calling project Python code (module globals of a Cython/C/PyO3
  extension, or Python functions held by a compiled class);
* **R8-2** the metaclass of a reached class (only the node class's own metaclass is keyed,
  `_identity_doc`);
* **R8-3** (Linux) a `DT_SONAME` candidate hidden by a file-name candidate.

Not windows but worth a line in graph.md: ctypes types are now uncacheable (O-R8-c); on
Docker Desktop bind mounts (and file systems whose `stat` device differs from the mapping's,
e.g. btrfs subvolumes) every ELF without build-id is uncacheable (O-R8-b).

#### F: key schema `/8`

| Check | Result | Test |
|---|---|---|
| F1 `/5`, `/6`, `/7` records (own key; key document re-hashed with the old schema) never served; status explains them | **pass** in the gate | `test_graph_fix4d.py::test_key_schema_is_v8_and_older_records_are_never_served[/5,/6,/7]`, `verify_model_r6_keys.py::test_i_…` |
| F2 a node holding sets, frozensets, a dict, a payload NaN, `complex(nan, -0.0)`, `complex(1.5, -inf)`, `len`, `np.add`, `amod.f`, `r8tw.f` (with its two linked project libraries), `np.float64`, an array: one identity document and digest in 3 processes, `PYTHONHASHSEED` 0, 1, random; `links` present | **pass** | `test_f2_key_is_stable_across_processes_and_hash_seeds` |
| R7-5 extra: `0j`/`-0j` imaginary, `-0.0` real, NaN payload in the imaginary part, `complex` subclass base view, inside a tuple, `±inf`; same bits same key; code constants | **pass** (all distinct, equal bits equal) | probe |
| R7-7 extra: depth 198 stored, 199 refused; strings holding `\\`, `\"[[[[`, 10 000 `[`/`{`, escaped quotes before brackets stored and read back; a 100 000-deep file → `CorruptResultError` | **pass** | probe |

#### G: test integrity (AST diff `648e738` → `0fc58e0`, every changed test file)

* Changed bodies are exactly: the `/7` → `/8` literals (`test_graph_key3.py`,
  `verify_model_r5_outputs.py`, `verify_model_r6_keys.py`, `verify_recheck2_keys.py`,
  `test_graph_fix4.py::test_v3_…`), the renamed and parametrised
  `test_graph_fix4d.py::test_key_schema_is_v8_…` (`/7` added to the old schemas), and the
  cache clears in `test_graph_fix4.py`. Removed decorators: exactly the eight strict xfail
  markers of `verify_model_r7_*.py`; no body changed. `test_graph_fix7.py` is new.
* **Cache clears: legitimate.** Removing all three new clears from `_clear_origin_caches`
  (an autouse fixture, also used to simulate a restart) fails exactly one test,
  `test_stdlib_and_platform_identities_enter_the_key`, which monkeypatches
  `_python_identity` to simulate an interpreter upgrade, impossible within a process; the
  cleared cache then holds the old interpreter's identity for `OrderedDict`, as a real
  process would. No other test depends on them, so they hide no stale-cache behaviour.

#### H: cost (interleaved, fresh processes, `b7d178a` vs `0fc58e0`)

32 nodes each holding `np.add`, `np.multiply`, `math.sin`, `len` and calling `np.add`
("compiled"), and the same without compiled references ("control"). Same `_core` binary in
both trees; variants alternate in each pair; 4 rounds. Ratios only.

| Round | steady, min of 9 calls, 9 processes (load 58–66) | steady, min of 50 calls, 7 processes (load 50–62) | first key (class creation + first `compute_inputs`), min of 50-call run, r8 − r5 |
|---|---|---|---|
| 1 | 1.269 (control 1.044) | 1.036 (control 1.053) | +1.1 ms |
| 2 | 1.215 (control 1.110) | 1.075 (control 0.970) | −0.7 ms |
| 3 | 1.037 (control 1.011) | 1.183 (control 0.999) | +2.7 ms |
| 4 | 0.990 (control 1.025) | 1.060 (control 1.018) | +2.5 ms |

* First key: within the 60 ms threshold in every round (−21 to +27 ms in the noisier run):
  **pass**.
* Steady state with compiled references: 1.04–1.18 in the steadier run (3 of 4 rounds ≤ 1.08),
  control 0.97–1.05. Above the 1.10 threshold in one round of each run. The claim "within
  noise of round 5 (0.93–1.07)" is about right but slightly optimistic: a residual of roughly
  4–8 % (≈ 0.4–0.7 ms per call of this graph) is likely. In absolute terms this is
  proportionate (O-R8-f), and far below round 6's 1.14–1.18.

### Defects

| ID | Severity | New / pre-existing | Location | Defect | Recommended fix | Reproducer (strict xfail) |
|---|---|---|---|---|---|---|
| R8-1 | **major** (any project Cython module that imports a project helper, the ordinary layout; also C/PyO3 code calling back into Python) | pre-existing (same at `648e738` and `b7d178a`), not reported before | `graph/node.py` `_module_code_identity` (a project binary is keyed by its digest only), `_type_code` (Python functions in a compiled class's namespace are not read) | Compiled code is keyed by its binary; the project Python code it calls, through its module namespace or a compiled class's attributes, never enters the key. Editing that helper serves the old result. | For a project extension module, key its namespace as `_canon_module` already does when the module is held as a value (its Python functions and classes by content); key Python functions in a compiled class's own namespace. List the rest (imports inside compiled code, `PyImport_*` calls) in "Still not covered". | `verify_model_r8_keys.py::test_a6_c_function_calling_a_project_python_function_helper_edited_reruns`, `::test_a6_compiled_class_holding_a_project_python_function_helper_edited_reruns` |
| R8-2 | **major** (silent stale result from a plain project Python edit; fix ≈ 5 lines) | pre-existing (same at `648e738` and `b7d178a`) | `graph/node.py` `_canon_class` (project classes: `_class_attrs` over the MRO only; C types: code and bases only) | The metaclass of a class a node reaches is not keyed. Editing a project metaclass's `__call__` (or rebuilding the extension of a C metaclass) serves the old result. The node class's own metaclass is keyed (`_identity_doc`), so the rule exists but is not applied to reached classes. | In `_canon_class`, add `type(v)` when it is not `type`, as `_identity_doc` does (by origin/C identity, or by content up to `type`). | `::test_a3_project_class_with_a_c_metaclass_metaclass_rebuilt_reruns`, `::test_a3_project_class_with_a_python_metaclass_edited_reruns` |
| R8-3 | minor (Linux; two different files with one `DT_SONAME` loaded, one under another file name) | new (R7-4 code) | `graph/node.py` `_resolve_linked` (ELF branch: `DT_SONAME` candidates are consulted only if no file name matches) | glibc binds `DT_NEEDED` to the first loaded object whose `DT_SONAME` matches; the code keys a different loaded file whose base name equals the name, so the bound library's rebuild is not seen. graph.md promises "several matches → uncacheable". | Collect file-name and `DT_SONAME` matches together; more than one → `UnattributableCodeError`. | `::test_c5_soname_and_file_name_candidates_are_ambiguous`; Docker mode `soname_other_basename` |

Observations (not defects):
* **O-R8-a.** A `staticmethod`/`classmethod` object in a compiled heap type's namespace,
  re-initialised in place (`__init__` again), changes behaviour without changing the
  snapshot; covered by "run-time patching of a compiled type".
* **O-R8-b.** ELF without build-id where the mapping's device differs from `stat`'s (Docker
  Desktop bind mounts, measured; btrfs subvolumes are known to behave the same): every such
  binary is `elf-stale`, so every node reaching it is uncacheable. Safe; comparing with
  `os.stat("/proc/self/map_files/<range>")` (same `st_dev` convention as `stat`) or
  documenting it would avoid the surprise.
* **O-R8-c.** `_ctypes._CData` is unattributable since R7-3 walks C bases, so ctypes
  `Structure`/`Union`/`c_void_p`/`CFuncPtr` make nodes uncacheable (keyed by the interpreter
  at `648e738`). Safe; key heap types of stdlib extension modules by the interpreter, or
  document. The census "24 unattributable" is per object; with bases it is 26 here.
* **O-R8-d.** Each keyed mutable heap type is kept alive for the process by its snapshot
  (its own getsets reference it), and entries of dead objects are never pruned: unbounded
  growth for programs that create compiled-claiming classes at run time. Also what makes
  `id()` reuse unreachable for types.
* **O-R8-e.** A key computed while a module is momentarily replaced in `sys.modules`
  caches the binary as `{"library": d}` (no dependency) and keeps it after the module is
  restored, where a fresh computation gives `{"binary": d}`: same digest, a key miss only.
* **O-R8-f.** Steady-state cost with compiled references ≈ 1.04–1.18× round 5 (H); the
  graph.md range 0.93–1.07 is slightly optimistic.

### Docs: graph.md claims

| Claim | Verdict |
|---|---|
| Heap types keyed by their own code, never by the interpreter's generic code | True (A1–A5, census) |
| "A C type's bases are keyed with it" | True (A2); side effect O-R8-c |
| Linked libraries resolved "as the loader matches … several → uncacheable" | True on macOS (C1–C4) and Linux by file name/`$ORIGIN`/`DT_SONAME` alone; not when a file-name and a `DT_SONAME` candidate coexist (R8-3) |
| ELF without build-id: device/inode + read-only segments | True on overlay; false alarms on bind mounts (O-R8-b) |
| In-place overwrite listed as not covered | True and precise (D) |
| Identity cache "re-derived when the module it depends on is re-registered or replaced, or, for a heap type, when its bases or namespace change" | True (B, mutation check) |
| Census: 1 interpreter-only, 24 unattributable | True per object; 26 with bases (O-R8-c) |
| Cost: steady 0.93–1.07 of round 5 | Slightly optimistic (O-R8-f) |
| "Still not covered" complete | **No**: R8-1, R8-2 (and R8-3) missing |

### Recommendation

**Statuses.** `model` and `project`: unchanged from round 7. `graph`: stays **implemented**.

**PR #18: merge after one small fix round, or merge now with R8-1 and R8-2 listed.** Fix
round 7 is real: R7-1 to R7-7 hold against every new case (overridden and inherited slots,
run-time `type()` classes, `__slots__`, reassigned methods, metaclass-made classes,
transitive, `@rpath`/`@loader_path`/`$ORIGIN`/`DT_SONAME` libraries, a missing weak library,
`.data`-only ELF rebuilds, complex bits, depth scanning with escapes). The new identity cache
serves no stale identity on any route tried (reload, re-import, re-registration, mutation,
`id()` reuse, 16 threads), and each of its guards is pinned by a test. Test edits are exactly
as stated and legitimate. The defects found are pre-existing key-completeness gaps (R8-1,
R8-2) and one new Linux corner case (R8-3); none comes from the fix round's cache.
1. **R8-2 (should fix, ≈ 5 lines):** key the metaclass in `_canon_class`.
2. **R8-1 (fix or list):** key a project extension's namespace like a module value, or list
   "compiled code calling project Python code" in "Still not covered" with "bump `version`".
3. R8-3 (≈ 5 lines) and the O-R8-b/c doc lines may follow the merge.

The PRs that depend on #18 need no API change for any of these and can keep rebasing.

**Gate.** `bash scripts/check.sh` on this branch at `3ff7b6e` (all round-8 tests; the next
commit changes only this report), macOS arm64, exit code 0. Copied from its output:
* ruff "All checks passed!"; cargo fmt and clippy clean; cargo test 92 passed, 0 failed, 8 ignored;
* pytest "929 passed, 8 xfailed in 190.90s": the 5 new strict xfails (R8-1 ×2, R8-2 ×2, R8-3)
  plus the 3 kept before;
* cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages
  (149 pass, 2 needs-review, 2 not-installed, as before);
* notices "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages).";
* pip-audit "No known vulnerabilities found";
* final line "All checks passed.".

## Implementer resolution of round 8 (fix round 8)

Implementer: fix agent. Base: `verify/model-r8` at `9f66a64` merged into `feat/model-graph`.
R8-1, R8-2 and R8-3 are fixed (none moved to "Still not covered"); key schema
`aeroforge.graph.key/9`, because keys change. The five strict xfails of
`verify_model_r8_keys.py` pass with only their markers removed (bodies unchanged). New tests:
`tests/test_graph_fix8.py` (10).

| Defect | Fix | Tests |
|---|---|---|
| R8-1 compiled code calling project Python code | `_compiled()` wraps every compiled-code identity (C functions, ufuncs, Cython functions, C types). It collects the modules the identity depends on, and for each *project* extension module among them (an extension file with no origin) adds `calls`: `_extension_namespace()`, every global of that module that is Python code (a function, or a method/`staticmethod`/`classmethod`/`property`/`partial` around one), a module, a Python class, or a compiled class holding Python code. Each is canonicalised as module globals are, functions as members (code, defaults, closures and their referenced globals, transitively); a project extension module held there is followed with its binary; cycles end at the module (stack guard). A compiled heap type also carries `python`: the Python functions in its own namespace (as members). Data and other compiled objects are left out (computed by the binary, whose code is keyed). | `verify_model_r8_keys.py::test_a6_c_function_calling_a_project_python_function_helper_edited_reruns`, `::test_a6_compiled_class_holding_a_project_python_function_helper_edited_reruns`; `test_graph_fix8.py::test_r8_1_*` (3: a helper of the helper edited changes `calls` but not `code`; numpy, `math`, `len` carry no `calls`; the predicate) |
| R8-2 metaclass of a reached class | `_canon_class` adds `metaclass: _canon_class(type(v))` for every class whose metaclass is not `type` (C type: binary; project Python class: content; origin: origin); the node class's own stays in `_identity_doc`. Keyed once: not again when the class's origin has the same source (`_origin_source`: the origin without the module file's digest, e.g. pydantic's distribution for `ModelMetaclass`, the stdlib for `ABCMeta`) or a base already in the key has that metaclass (`_metaclass_keyed`). A C type's branch now has the stack guard too (a metaclass or a held function referring back ends in `recursive`). | `::test_a3_project_class_with_a_c_metaclass_metaclass_rebuilt_reruns`, `::test_a3_project_class_with_a_python_metaclass_edited_reruns`; `test_r8_2_*` (3: edited metaclass changes the key; a metaclass referring to its class terminates; keyed once) |
| R8-3 `DT_SONAME` vs file-name candidates | `_resolve_linked` (ELF) collects file-name and `DT_SONAME` candidates together and tells them apart by the file they are (`os.stat` device and inode; the path if it cannot be stat'ed): two names of one file are one candidate, two files are ambiguous → uncacheable. `_soname` now reads only the dynamic section (cached per file version), since it runs for every non-system image. | `::test_c5_soname_and_file_name_candidates_are_ambiguous`; `test_r8_3_*` (2: a hard link is one candidate; the dynamic section is read once per file version); Docker below |

**Observations.**
* **O-R8-a** (in-place `staticmethod.__init__`): already "run-time patching of a compiled
  type"; no change.
* **O-R8-b** (bind mounts): documented in graph.md (the ELF-without-build-id bullet), with the
  measured devices, as a false alarm (uncacheable), never a stale result; advice: link with
  `--build-id` or keep binaries on the container's own file system.
* **O-R8-c** (ctypes types): documented in graph.md with the reason (`_ctypes._CData` is an
  unexposed heap type with only generic interpreter code; keying it by the interpreter would
  also accept every other such type) and the census count with bases (26).
* **O-R8-d** (memory): fixed. Identity-cache entries are dropped by a weak-reference
  callback when their object is collected (lock-free; a race can only drop a live entry).
  Namespace snapshots no longer hold the descriptors bound to the type (they refer to it):
  `_Bound(id, type, name)` stands in, matched by id, exact type, `__objclass__ is t` and
  name (Python code cannot create such a descriptor). Cython functions in the type-code cache
  are held weakly where possible. 500 run-time compiled-claiming classes keyed and dropped
  (`git archive` of `0fc58e0` vs this round, same script): round 7 kept all 500 alive with
  500 entries; now 0 alive, 0 entries
  (`test_o_r8_d_*`, 2). The remaining caches are bounded by loaded modules, images, files
  and objects exposed in extension namespaces.
* **O-R8-e** (`{"library"}` vs `{"binary"}` after a momentary `sys.modules` swap): a key miss
  only, never stale; unchanged.
* **O-R8-f** (cost): graph.md now states the verifier's 1.04–1.18 and the round-8
  measurement below.

**Linux (Docker `gcc:14`, linux/arm64, `--network none`, `--rm`, container `af-r8-fix-probe`).**
The verifier's probe, copied to scratch with `_file_key`/`_soname_cache` added to its stub
list (the committed probe is unchanged), on the fix-round-8 `node.py`/`_native.py`:
`transitive` keyed both libraries with the right digests and gave "not the file on disk"
after a rebuild in the same process; `soname` (`DT_NEEDED libr8leaf.so.1` bound by
`DT_SONAME` to `libr8leaf.so.1.2`) keyed that file (`47dd59f8c275`, the bound digest);
`soname_other_basename` is now **uncacheable** ("matches several loaded images") while
`f() == 1.0` (round 7 keyed the other file, `403542ae2ee3`); `elf_nobuildid` unchanged
(overlay: `elf-text`, new inode → `elf-stale`, in-place overwrite passes as documented; bind
mount: devices `0:52`/`0:50`, uncacheable as documented). R8-1 and R8-2 are platform
independent Python and were exercised on macOS only.

**Cost.** graph.md now states the verifier's steady-state 1.04–1.18 (O-R8-f). Round 8
adds per-call work (the namespace of project extensions, the metaclass check). A first
measurement (r8 1.02–1.18 of round 7) traced the extra time by profile to two causes: the
`ModelMetaclass`/`ABCMeta` entries duplicated what a base already keyed, and the module
filter ran on every call. Both were removed. The metaclass is keyed once (not again when the
class's origin has the same source, or a base in the key has it). The project-extension
modules are stored with the cached identity, and the per-module test is cached. The key
documents of the cost graph are now identical to round 7's (apart from the platform digest).
Final measurement: 32 nodes, the round-7 method (interleaved fresh processes, min of 9 per
variant per round, `b7d178a` = round 5, `0fc58e0` = round 7, same `_core` binary), load
average 36–47:

| round | steady r5 | r7 | r8 | r8/r5 | r7/r5 | r8/r7 | first key r5 / r7 / r8 |
|---|---|---|---|---|---|---|---|
| 1 | 13.91 ms | 13.93 | 15.44 | 1.110 | 1.001 | 1.108 | 39.3 / 42.8 / 47.0 ms |
| 2 | 10.57 | 13.19 | 14.75 | 1.395 | 1.248 | 1.118 | 37.2 / 39.7 / 44.5 |
| 3 | 11.56 | 11.37 | 11.75 | 1.016 | 0.983 | 1.033 | 38.4 / 40.2 / 42.2 |
| 4 | 11.60 | 12.47 | 14.31 | 1.234 | 1.075 | 1.148 | 38.6 / 34.8 / 42.4 |
| control 1 | 11.87 | 12.24 | 12.54 | 1.057 | 1.032 | 1.025 | 36.9 / 38.4 / 34.8 |
| control 2 | 11.85 | 12.42 | 14.04 | 1.185 | 1.048 | 1.130 | 37.3 / 38.7 / 39.7 |

In each triple r8 ran last. With the order alternated and min of 50 calls (12 r7/r8 process
pairs, load average 39): r8/r7 is 0.888–1.144, median 1.034, and the best runs are 12.61 ms
(r8) against 12.86 ms (r7). The round-8 increment is therefore about 0–4 %, and the
steady-state cost against round 5 is the verifier's 1.04–1.18 plus that. Micro timings of
one identity, round 7 → round 8 (µs, min of 7×2000):
* `np.add`: 5.4 → 6.3
* `math.sin`: 1.7 → 1.6
* `len`: 1.4 → 1.6
* `np.float64` (with its 5 C bases): 7.8 → 9.1
* `np.ndarray`: 1.5 → 1.7

**Test edits.** Markers removed: the five of `verify_model_r8_keys.py` (bodies unchanged).
Schema literal `/8` → `/9`: `verify_model_r8_keys.py::test_f2_…` (the verifier's own
schema assertion), `test_graph_key3.py`, `verify_model_r5_outputs.py:659`,
`test_graph_fix4.py:476`, `verify_model_r6_keys.py:605`, `verify_recheck2_keys.py:690`
(precedent of rounds 4–7). `test_graph_fix4d.py`: the schema test renamed `…_is_v9_…` and
parametrised over `/5` to `/8`.

**Still not covered (added).** Python code compiled code reaches other than through its own
module's or a compiled class's own namespace: an import inside a compiled function at call
time, an attribute of another object, a callable handed to it at run time (keyed only where
the node reaches it); data globals of an extension replaced at run time (run-time patching).

**Decision notes (for the maintainer; local-only files not edited).** Key schema `/9`
(every `/8` record re-runs once). Ambiguous ELF library resolution stays uncacheable rather
than modelling glibc's load-order rule. ctypes types stay uncacheable (documented).

## Round-9 re-check (fix round 8)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-r9`,
based on `feat/model-graph` at `34215de` (fix round 8, key schema `/9`), compared against
`0fc58e0` (fix round 7, the code the round-8 verifier checked) and `9f66a64` (round-8
verifier tip). Date 2026-12-10. No implementation file is changed in this round. New suite:
`tests/verify_model_r9_keys.py` (helpers `tests/_verify_model_r9_*.py`).

### Expectations (written and committed before any check was run)

Rule, as in rounds 5 to 8: a route that serves a result the code now loaded would not
produce, without an error, is a **defect** (a *stale result*) unless graph.md lists it under
"Still not covered" (then: documented). A route that makes a node uncacheable, or re-runs it
although nothing it runs changed, is **safe** but an *over-keying* finding when it plausibly
makes caching useless for ordinary code. "Rebuilt"/"edited" has round 7's meaning: value 1.0,
then 2.0 (a binary at a new inode, or a project `.py` edited), two fresh processes sharing a
`ResultStore`; pass `executed 2.0` or uncacheable, fail `cached 1.0`. Every defect gets a strict
xfail (`strict=True, raises=AssertionError`) with a minimal reproducer. "Pre-existing" is
decided by running the reproducer against `git archive` copies of `0fc58e0` (same `_core`).

**A: R8-1, Python code reached from compiled code.** The round-8 extension `r8cb` (keeps
`h` from `r8helper` in its namespace; `f()` calls it; `K` is a `type()`-made class claiming
`r8cb` holding `staticmethod(h)`) is reused with different `r8helper.py` contents; new
extensions where needed.
* A1 module-namespace forms, the helper's code edited: (a) plain function (control);
  (b) `h` calls a global `g` of the helper, `g` edited; (c) `functools.partial(g)`;
  (d) `partial(partial(g))`; (e) `@functools.lru_cache`; (f) a `functools.wraps` decorator;
  (g) a function made by a factory (closure over `g`); (h) a default argument holding a
  project class whose method is edited; (i) a callable instance of a project class
  (`h = Helper()`, `__call__` edited); (k) a project class held there, a method added at run
  time (`P.run = staticmethod(_impl)`), `_impl` edited; (m) a project module held there whose
  `__getattr__` hook serves `h` from a third module, that module edited; (n) a lazy
  `import` inside `h`; (o) a cycle between two helper modules. Expected pass for (a)-(c),
  (f)-(h), (k), (m), (o); **hypothesis from reading `_is_python_code`: (d), (e), (i) are left
  out of `calls` (not a `FunctionType` after one unwrap) → defect**; (n) is the documented
  "imports inside function bodies".
* A2 compiled class `K` holding (via `staticmethod`) an `lru_cache` function, a callable
  instance, a `partial`: hypothesis as A1 (lru_cache and callable instance missed).
* A3 **data globals**: an extension doing `from r9consts import GAIN` and returning `GAIN`
  from C; `r9consts.py` edited. graph.md says data in the namespace is left out because "the
  binary computes them": false for data imported from a Python module. Hypothesis:
  `cached 1.0` → defect (not "run-time patching": nothing is patched at run time).
* A4 compiled code calling another **project extension's compiled code through a capsule**
  (Cython `cimport` shape: `PyCapsule_Import` of `r9capb._C_API`, the module not kept in the
  caller's namespace); `r9capb` rebuilt. Hypothesis: `cached 1.0`, not listed → defect
  (pre-existing).
* A5 over-keying: (i) numpy, `math`, `len` carry no `calls`; (ii) a project extension whose
  namespace holds a project module with a `logging.Logger` global (or a class with a lock):
  cacheable at `0fc58e0`, hypothesis uncacheable now → over-keying finding (severity by how
  ordinary the layout is); (iii) editing an unrelated function in the extension's namespace
  re-runs (accepted by design, noted).
* A6 if Cython can be fetched into a throw-away `uv run --with` environment (nothing
  installed globally or in the project venv): the A1(e), A3 and A4 shapes rebuilt as real
  `.pyx` modules, as evidence beside the C reproducers.

**B: R8-2, metaclasses.**
* B1 a project class with a Python metaclass reached through an instance and through a
  class attribute; `__call__` edited → re-run.
* B2 chain `PM2(PM)`: `PM.__call__` edited, class made with `PM2` → re-run.
* B3 meta-metaclass: `PM` itself has metaclass `MM`; a method of `MM` that the node reaches
  edited → re-run (for a reached class; the node class's own metaclass path probed too).
* B4 `__prepare__` edited (it injects a class attribute the node reads) → re-run.
* B5 "keyed once" soundness: (a) project base and subclass with the same project
  metaclass: still keyed; (b) project class deriving `r8meta.Y` (C base made by C metaclass
  `M`): `r8meta` rebuilt → re-run; (c) census: for every class reached from the modules
  imported by the round-8 census plus the test classes, every time `_metaclass_keyed`
  returns True the metaclass's identity (its canonical form, or a covering origin with the
  same source) must already be inside the class's canonical form; any counter-example is a
  defect if it can change behaviour.
* B6 a C metaclass's `tp_call` vs a Python metaclass's `__call__` and `__instancecheck__`.

**C: R8-3, SONAME candidates (Docker `gcc:14`, linux/arm64, `--network none`, `--rm`,
container names `af-r9-*`; nothing else touched).**
* C1 the standard layout `libx.so.1 -> libx.so.1.2` (symlink), and a hard link: one
  candidate, keyed by the bound file; leaf rebuilt → re-run (or "not the file on disk").
* C2 two different files (file-name and `DT_SONAME` candidates): uncacheable.
* C3 bind mounts: the same host directory mounted twice; device numbers compared; whatever
  glibc does, the result is keyed by the bound file or uncacheable, never stale (O-R8-b).
* C4 a file replaced by a hard link to the other candidate after loading: keyed by the
  bound image's content or uncacheable; fail if keyed by a different image's content.
* C5 portable unit checks (macOS): hard link → one candidate; symlink → one; two files →
  `UnattributableCodeError`.

**D: O-R8-d, cache memory.**
* D1 500 and 5000 run-time compiled-claiming classes (with and without Python functions in
  their namespace) keyed and dropped: 0 alive, `_identity_cache` and `_type_code_cache`
  back to their baseline size. Other id- or object-keyed caches (`_project_ext_cache`,
  `_definer_cache`, `_soname_cache`) measured; unbounded growth → observation.
* D2 id-reuse attack: a run-time class claiming extension A keyed, dropped, collected; new
  classes claiming extension B allocated until one gets the old `id`: its identity names B's
  binary (equals a computation with every cache cleared). Same for an entry whose
  weak-reference callback has not run yet (callback disabled in a probe).

**E: cost.** Interleaved fresh processes, order alternated, `0fc58e0` (round 7) vs
`34215de` (round 8), same `_core`, the round-8 32-node graph (`np.add`, `np.multiply`,
`math.sin`, `len`), min of N calls per process. Claim: r8/r7 1.03–1.15 (r8 last), median
1.034 alternated. Pass: my median r8/r7 ≤ 1.06 and the range overlapping the control's.
Also measured, as information: a graph reaching a project extension (the new per-call
namespace walk).

**F: schema.** `KEY_SCHEMA == aeroforge.graph.key/9`; `/5`–`/8` records never served (gate
tests). AST diff `9f66a64` → `34215de` of every test file: the only changes are the five
removed strict-xfail markers (bodies unchanged), the `/8` → `/9` literals (incl.
`test_f2`, whose other assertions must be unchanged), the `test_graph_fix4d.py`
parametrisation, the two cache clears in `test_graph_fix4.py`, and the new
`test_graph_fix8.py`. Each cache clear removed in a scratch copy: legitimate only if no
test then fails, or the failing test simulates a restart that the clear models.

**G: regression.** Every earlier verifier suite passes unchanged; exactly the 3 old xfails
remain, with markers identical to `9f66a64`.

**H: gate.** `bash scripts/check.sh` (under the host's shared CPU-job limit), exit 0.

### Results

Environment: macOS 27.2 arm64 (APFS), CPython 3.13.18 (uv-managed), fresh `.venv` built in this
worktree (`uv sync --all-extras --all-groups`), Apple clang. Linux: the existing Docker `gcc:14`
image (linux/arm64, Debian CPython 3.13.5, GCC 14), `--network none`, `--rm`, container
`af-r9-soname` (removed by `--rm`, checked); no other container or image touched. Cython 3.3.2
was used only in a throw-away `uv run --with cython --with setuptools` overlay (nothing installed
in the project venv or globally). Old code (`0fc58e0`) was run from a `git archive` copy on
`PYTHONPATH` with the same `_core` binary (MD5 equal), never from another worktree. Every
CPU-heavy command ran under the host's shared CPU-job limit. Load average 25–60.

Suite (copied from `uv run pytest -q`): `tests/verify_model_r9_keys.py` **29 passed, 13
xfailed**. Every xfail is `strict=True, raises=AssertionError` and names its defect; each was
also run with `--runxfail` and fails with exactly `['executed 1.0', 'cached 1.0']` (R9-5's: the `_is_c_type` assertion). Evidence
scripts: `tests/_verify_model_r9_cython.py` (real Cython), `tests/_verify_model_r9_meta_census.py`,
`tests/_verify_model_r9_linux_probe.py` (+ `.sh`, run in Docker with `_native.py` and `node.py`
mounted read-only).

#### A: R8-1, Python code reached from compiled code

| Check | Expected | Result | Test (`verify_model_r9_keys.py`) |
|---|---|---|---|
| A1/A2 `r8cb.f()` (namespace) and `r8cb.K.h()` (compiled class) with `h` a plain function, calling a global `g`, `partial(g, 0)`, a `functools.wraps` decorator, a factory closure, a default argument holding a class, a class attribute added at run time; helper edited | re-run | **pass** (7 × 2); all 14 `cached 1.0` at `0fc58e0`, so the fix is real | `test_a1_module_namespace_helper_form_*`, `test_a2_compiled_class_helper_form_*` |
| A1/A2 `h` = `@functools.lru_cache` function, callable instance of a project class, `partial(S().run)`, `partial(C)` (a project class) | re-run | **fail → R9-1** (4 × 2): `cached 1.0` | `test_a1_module_namespace_wrapped_*`, `test_a2_compiled_class_wrapped_*` |
| A1(m) a project module held by the extension, `h` served by its `__getattr__` from a third module; that module edited | re-run | **pass** (module walked as a value; the hook's target is a global) | `test_a1m_*` |
| A1(n) lazy `import` inside `h` | documented ("imports inside function bodies") | `cached 1.0`: **documented route** | `test_a1n_*` |
| A1(o) cycle between two helper modules held by the extension | terminates, re-run | **pass** | `test_a1o_*` |
| A3 `from r9consts import GAIN` kept in the extension's namespace, returned by C; `r9consts.py` edited | re-run | **fail → R9-2**: `cached 1.0` | `test_a3_data_global_*` |
| A3 `from amod import f as h` (a C function of *another* project extension) in the namespace; `amod` rebuilt | re-run | **fail → R9-2**: `cached 1.0` | `test_a3_compiled_function_of_another_*` |
| A3 control: the same C function as a `staticmethod` of the compiled class `K` | re-run | **pass** (`_type_code` resolves it) | `test_a3_control_*` |
| A4 `r9capa.f()` calls a function pointer from the capsule `r9capb._C_API` (Cython `cimport`); `r9capb` rebuilt | re-run | **fail → R9-3**: `cached 1.0` | `test_a4_capsule_*` |
| A5(i) numpy / `math` / `len` graph | no `calls`, cacheable | **pass** | cost graph, `test_graph_fix8` |
| A5(ii) a helper module (held by the extension, or the helper's globals) holding a `logging.Logger` | — | cacheable at `0fc58e0`, **uncacheable now**, silently (`UncacheableNodeError`, no `CacheWarning`); `runtime_state = {"log"}` restores caching (O-R9-a) | probe |
| A5(iii) an unrelated function in the extension's namespace edited | re-run (by design) | re-run | — |

**Real Cython 3.3.2** (`_verify_model_r9_cython.py`, `.pyx` modules compiled with the project
interpreter's headers, nodes run by the project interpreter):

| Shape | Result |
|---|---|
| control: `from r9cyh import h` (plain function), helper edited | `executed 1.0`, `executed 2.0` (**pass**) |
| `from r9cyh import h`, `h` decorated with `@functools.lru_cache` | `executed 1.0`, `cached 1.0` (**R9-1**) |
| `from r9cyc import GAIN`; `def f(): return GAIN` | `executed 1.0`, `cached 1.0` (**R9-2**) |
| `import r9cyc`; `cdef double G = r9cyc.GAIN` | `executed 2.0` (the module object is in the namespace and walked) |
| `from r9cyb cimport val` (`cdef double val()` in another project module), callee rebuilt | `executed 1.0`, `cached 1.0` (**R9-3**) |

All of R9-1 to R9-3 fail identically at `0fc58e0` (pre-existing gaps; R9-1 and R9-2 are the
parts of R8-1 that fix round 8 left out, R9-3 is a sibling route not reported before).

#### B: R8-2, metaclasses

| Check | Expected | Result | Test |
|---|---|---|---|
| B1 project Python metaclass `__call__` edited, class reached as a class attribute (`self.C()`) | re-run | **pass** | `test_b1_*` |
| B2 chain `PM2(PM)`, `PM.__call__` edited | re-run | **pass** | `test_b2_*` |
| B3 meta-metaclass `MM` of a *reached* class's metaclass, `type(X).mtag()` | re-run | **pass** (`_canon_class(meta)` recurses) | `test_b3_meta_metaclass_of_a_reached_class` |
| B3 meta-metaclass of the *node class's own* metaclass, `type(type(self)).mtag()` | re-run | **fail → R9-4**: `cached 1.0` (same at `0fc58e0`) | `test_b3_meta_metaclass_of_the_node_class_itself` |
| B4 `__prepare__` edited (injects `K`) | re-run | **pass** | `test_b4_*` |
| B5(a) project base and subclass with the same project metaclass | still keyed | **pass** | `test_b5a_*` |
| B5(b) project `Z(r8meta.Y)`: `M` skipped at `Z`, keyed by `Y`; `r8meta` rebuilt | re-run | **pass** | `test_b5b_*` |
| B6 `__instancecheck__` edited | re-run | **pass** | `test_b6_*` |
| R8 reproducers (C metaclass rebuilt, Python metaclass edited) | re-run | **pass** (gate) | `verify_model_r8_keys.py::test_a3_*` |

**B5(c) "keyed once" census** (`_verify_model_r9_meta_census.py`; numpy, scipy, pandas,
pyarrow, pydantic, matplotlib, casadi, AeroSandbox, NeuralFoil, dill, AeroForge and stdlib ABC/
enum modules imported): 810 classes with a metaclass other than `type`; 947 decisions: 660
keyed, **287 skipped, every one justified**: 199 by origin (the metaclass's own file is listed
with a matching hash in the `RECORD` of the class's distribution, read independently with
`importlib.metadata`, or both stdlib) and 88 by a base chain whose canonical form contains the
metaclass's or whose origin covers it. No unsound skip. A "different source" cannot pass the
check: `type(b) is meta` is an identity test, an editable or hand-edited metaclass module has
no origin (so it is never skipped by origin), and project bases never justify a skip.

#### C: R8-3, SONAME candidates (Docker `gcc:14`)

Each mode with and without `-Wl,--build-id` (the image's GCC omits it by default).

| Mode | Result |
|---|---|
| standard layout `libx.so.1 -> libx.so.1.2` (symlink), only the extension loaded | keyed by `libx.so.1.2` with the bound file's digest (**pass**) |
| same, `libx.so.1.2` and the symlinked name also loaded by ctypes | one image, keyed correctly (**pass**) |
| hard link `libs2/libx.so.1` → same inode as `libs/libx.so.1.2` (with `DT_SONAME`) | glibc reuses the image; keyed correctly (**pass**) |
| hard link without `DT_SONAME` | glibc reuses the image by device/inode, so it is named `libx.so.1.2` and no candidate matches the name: "matches no loaded image" → **uncacheable** (false alarm, safe; O-R9-c) |
| two different files (file-name and `DT_SONAME` candidates) | **uncacheable** ("several loaded images") (**pass**) |
| C4: two different files loaded, then one path replaced by a hard link to the other (4 orders) | bound first then the other relinked: keyed by the bound file's digest; bound path relinked: "not the file on disk" → uncacheable. **Never stale** (glibc binds to the first loaded match, which is also the first image the dedup keeps) |
| bind mounts: one host directory at `/b1` and `/b2` | `stat` device equal (50/50) on both, glibc loads once; without build-id **uncacheable** (O-R8-b, documented false alarm), with build-id keyed correctly. Never stale |
| portable unit check (macOS): symlink → one candidate, hard link → one, two files → `UnattributableCodeError` | **pass** (`test_c5_*`) |

#### D: O-R8-d, cache memory and `id()` reuse

| Check | `0fc58e0` | `34215de` |
|---|---|---|
| 500 run-time classes claiming `amod` (C staticmethod), keyed then dropped: alive / `_identity_cache` / `_type_code_cache` entries left | 500 / 500 / 500 | **0 / 0 / 0** |
| same with a Python function in the namespace; claiming the project extension `r8cb` | 500 / 1000 / 1000; 500 / 1500 / 1500 | **0 / 0 / 0** |
| 5000 of each kind | — | **0 / 0 / 0** |
| `id()` reuse: class claiming `amod` keyed, dropped; class claiming `r8cb` allocated at the same address (40 trials) | — | address reused 40/40, identity names `r8cb` and equals a computation with every cache cleared 40/40 (**pass**) |
| same with the weak-reference callback disabled (the dead entry left in the cache) | — | guard `hit[0]() is obj` rejects it; served = fresh (**pass**) |

`test_d1_*`, `test_d2_*[callback|no_callback]`. `_definer_cache` and `_project_ext_cache` did not
grow in these runs. By reading: `_project_ext_cache` holds a strong reference to each module
object it has seen (keyed by name and `id`), so a module deleted from `sys.modules` and
re-imported stays alive; bounded by imports (not measured further).

#### E: cost (interleaved fresh processes, order alternated, min of 50 calls, 12 pairs per graph, load 25–28)

| Graph (32 nodes) | r8/r7 median | range | r7-first / r8-first medians | best r7 / best r8 | first key r8 − r7 (median) |
|---|---|---|---|---|---|
| compiled (`np.add`, `np.multiply`, `math.sin`, `len`) | **1.073** | 1.010–1.206 | 1.073 / 1.070 | 10.78 / 11.01 ms (1.021) | +1.4 ms |
| control (no compiled references) | 1.038 | 0.883–1.108 | 0.992 / 1.052 | 7.97 / 8.35 ms (1.047) | −0.8 ms |
| project extension (`r8cb.f`, `r8cb.K`; new per-call namespace walk) | 1.265 | 1.202–1.333 | 1.247 / 1.277 | 8.23 / 10.44 ms (1.268) | +9.6 ms |

The claim (round 8 adds about 0–4 %, median 1.034) holds **net of the control** (1.073 vs 1.038,
best runs 1.021) but the raw median is above both the claim and my 1.06 threshold: slightly
optimistic (O-R9-b). Nodes that reach a project extension pay about +27 % per call for the
namespace walk, which graph.md does not quantify (O-R9-b).

#### F: schema `/9` and test integrity

* `KEY_SCHEMA == "aeroforge.graph.key/9"`; `/5` to `/8` records never served
  (`test_graph_fix4d.py::test_key_schema_is_v9_…[/5…/8]`, in the gate).
* AST diff `9f66a64` → `34215de` of every changed test file: exactly the five removed strict
  xfail markers of `verify_model_r8_keys.py` (bodies unchanged), the `/8` → `/9` literals
  (`test_graph_key3.py`, `verify_model_r5_outputs.py`, `verify_model_r6_keys.py`,
  `verify_recheck2_keys.py`, `test_graph_fix4.py::test_v3_…`), the renamed
  `test_graph_fix4d.py` schema test with `/8` added to its parameters, the two cache clears in
  `test_graph_fix4.py::_clear_origin_caches`, and the new `test_graph_fix8.py`.
* `test_f2`: only the schema literal (plus a comment) changed; the `links`/`uncacheable`
  assertions and the 3-process, 3-seed equality are untouched.
* Cache clears: both removed in a scratch edit (restored with `git checkout`), and
  `test_graph_fix4.py` still passes 28/28: they hide nothing (hygiene for the simulated
  restart).

#### G: regression

The 3 old xfails (`verify_model_r5_keys.py`, `verify_model_r6_keys.py`,
`verify_recheck2_keys.py`) have marker blocks byte-identical to `9f66a64`. Every earlier
verifier suite runs unchanged in the gate below.

### Defects

R9-1 to R9-4 are stale results, and all four fail identically at `0fc58e0`, so none comes from
fix round 8's new code. R9-5 is a portability defect in fix round 8's own test. R9-1 and R9-2 are the parts of R8-1 that the fix left out.

| ID | Severity | Kind | Location | Defect | Recommended fix | Reproducer (strict xfail) |
|---|---|---|---|---|---|---|
| R9-1 | **major** (ordinary Cython/C layouts: an `lru_cache`d helper, a callable object, `partial(Class)`; silent) | stale result | `graph/node.py` `_is_python_code` (used by `_extension_namespace` and `_canon_class_body`'s `python`) | A namespace global is followed only if it is a `FunctionType` after **one** unwrap (`staticmethod`/`classmethod`/method/`partial`/`property`). An `@lru_cache` function (a C wrapper object), a callable instance of a project class, `partial` around a bound method or a class, `staticmethod(partial(...))` and similar all run Python code but are skipped. Editing that code serves the old result, through the module namespace and through a compiled class alike. Confirmed with real Cython (`lru_cache`). | Invert the filter: canonicalise every non-dunder global with `_canon(member=True)` (it already maps `lru_cache`, `partial`, bound methods and callable objects), skipping only compiled objects whose code identity is this extension's own binary. In a compiled class's namespace, do the same for every value that is not a descriptor bound to the type. | `verify_model_r9_keys.py::test_a1_module_namespace_wrapped_python_code_edited_reruns[ns-*]` (4), `::test_a2_compiled_class_wrapped_python_code_edited_reruns[class-*]` (4) |
| R9-2 | **major** (`from consts import GAIN` / `from other_ext import fast_fn` in a `.pyx` is ordinary; silent) | stale result | `_extension_namespace` ("data and other compiled objects are left out: the binary computes them") and the same sentence in graph.md | The premise is false for globals the extension *imports*: data imported from a project Python module is computed by that module, and a C function or type imported from **another** project extension is code of that other binary. Editing the constant, or rebuilding the other extension, serves the old result. Confirmed with real Cython (data). | Same change as R9-1: key every global by value (the round-8 recommendation, "as `_canon_module` already does"), excluding only this binary's own compiled objects. List in "Still not covered" what stays out: values computed at initialisation and kept in C statics (`cdef double G = consts.GAIN`; here the module is still walked if it stays in the namespace, but, by reading, `from consts import GAIN as _G; cdef double G = _G; del _G` would not be). | `::test_a3_data_global_imported_from_project_module_edited_reruns`, `::test_a3_compiled_function_of_another_project_extension_rebuilt_reruns` |
| R9-3 | **major until listed** (Cython `cimport` of `cdef` functions across project modules; silent) | stale result | compiled-code identity (`_compiled`, `_module_code_identity`): only the extension's own binary and the libraries it links | Compiled code that calls another project extension's compiled code through a capsule (`PyCapsule_Import`, which is how Cython `cimport` reaches `cdef` functions of another module) does not hold that module in its namespace and does not link it, so the callee's binary never enters the key. Rebuilding the callee serves the old result. Confirmed with real Cython. Not reported before; not listed. | Either list "compiled code calling another extension through a capsule (Cython `cimport`)" in "Still not covered" (bump `version`), or, coarser and safe, key every loaded *project* extension's binary into the identity of project compiled code (project extensions are few; over-keying only within the project). | `::test_a4_capsule_callee_extension_rebuilt_reruns` |
| R9-4 | minor (needs the node class's metaclass to have its own metaclass and a method of it reached dynamically) | stale result | `graph/node.py` `_identity_doc` | The node class's own metaclass is keyed by `_class_attrs(meta)` only. Reached classes now go through `_canon_class`, which keys a metaclass's metaclass (B3 passes for them); the node's own does not. A meta-metaclass method reached as `type(type(self)).m()` and edited serves the old result. | In `_identity_doc`, add `type(meta)` when it is not `type` (as `_canon_class` does), or key a project metaclass with `_canon_class(meta)`. | `::test_b3_meta_metaclass_of_the_node_class_itself` |
| R9-5 | minor (test portability; blocks the gate on the uv-managed interpreter) | test defect (no key effect) | `tests/test_graph_fix8.py::_claimed_types` (used by `test_o_r8_d_keyed_heap_types_are_collected_and_their_entries_dropped`) | The test makes classes claiming `math` and asserts `_is_c_type`. That holds only where `math` is an extension file: true for the implementer's pyenv CPython 3.13.7 (`lib-dynload/math…so`), false for the uv-managed CPython 3.13.18 used by this worktree and round 8 (`math` is built in, no `__file__`). The gate therefore fails here with exactly this test. The behaviour it pins holds (D1, with a real extension file). | Claim a real extension file (compile one as `verify_model_r9_keys.py::test_d1_*` does, or pick a module whose `__file__` is an extension), or skip when `math.__file__` is missing. | `verify_model_r9_keys.py::test_r9_5_a_class_claiming_math_is_compiled_on_this_interpreter` (strict xfail where `math` is built in) |

Observations (not defects):
* **O-R9-a (over-keying, safe).** Since R8-1, helpers that compiled code reaches are walked like
  any reached Python code, so a `logging.Logger`, a lock or another object without a
  canonical form among them makes the node **uncacheable**. It was cacheable at `0fc58e0`. This
  is consistent with Python-reached helpers, and `runtime_state` restores caching (checked), but
  it is silent: `UncacheableNodeError` gives no `CacheWarning`. Suggest one line in graph.md's
  R8-1 bullet, and a one-time warning for an uncacheable node.
* **O-R9-b (cost).** Steady `compute_inputs` of the round-8 compiled graph: r8/r7 median 1.073
  (control 1.038), best runs 1.021. The "0–4 %" claim is right net of the control, and slightly
  optimistic raw. Nodes reaching a project extension pay about +27 % per call (8.2 → 10.4 ms for
  32 nodes) and +10 ms on the first key, because the namespace is walked on every call;
  graph.md does not state this.
* **O-R9-c (false alarm, safe).** Linux: two names of one inode *without* `DT_SONAME` (a hard
  link loaded first under the other name; glibc reuses the image by device and inode) make the
  node uncacheable ("matches no loaded image"). Comparing the `DT_NEEDED` search result's
  `_file_key` with the images would keep it cacheable.
* **O-R8-b re-confirmed**: Docker Desktop bind mounts give the same `stat` device to two mounts
  of one directory (so glibc loads once). Without a build-id every library there is
  uncacheable (documented); with one it is keyed correctly. Never stale.

### Docs: graph.md claims

| Claim | Verdict |
|---|---|
| R8-1: "every global … that is Python code (a function, or a method, `staticmethod`, `classmethod`, `property` or `partial` around one) … is followed" | True as written, but too narrow (R9-1) |
| "Data and other compiled objects in the namespace are left out (the binary computes them …)" | **False** for imported data and for compiled objects of other project extensions (R9-2) |
| R8-2: every reached class carries its metaclass, keyed once | True (B1–B6, census of 287 skips); the node class's own metaclass misses its metaclass (R9-4) |
| R8-3: file-name and `DT_SONAME` candidates told apart by device and inode; two files → uncacheable | True (Docker C1–C4, unit C5) |
| O-R8-b: bind mounts give a false alarm, never a stale result | True |
| O-R8-d: entries dropped when their object is collected; nothing keeps a type alive | True (500/5000, id reuse) |
| Cost: round 8 adds about 0–4 % | About right net of noise; raw median about 7 %; project extensions about +27 % (O-R9-b) |
| "Still not covered" complete | **No**: R9-3 (capsules/`cimport`) and C statics computed at initialisation are missing |

### Recommendation

**Statuses.** `model` and `project`: unchanged. `graph`: stays **implemented**.

**PR #18: not merge-ready as it stands. Three major defects are open (R9-1, R9-2, R9-3), all
stale results. A short fix round closes them.** Fix round 8 is real, and none of the defects
comes from its new code (all four fail identically at `0fc58e0`):
* the namespace and compiled-class routes now cover plain functions, transitive globals,
  `partial`, `wraps` decorators, closures, defaults, run-time class attributes, module
  `__getattr__` hooks and cycles (14 cases, all stale at `0fc58e0`);
* the metaclass rule is sound in every case tried and in a census of 287 "keyed once" skips;
* SONAME/file-name candidates behave correctly under symlinks, hard links, relinking after load
  and bind mounts;
* the identity cache no longer keeps types alive and survives a real `id()` reuse attack;
* the test edits are exactly as stated and legitimate.

What remains is that R8-1's filter is too narrow (R9-1, R9-2) and a sibling route (R9-3).
1. **R9-1 + R9-2 (one change, about 10–20 lines):** in `_extension_namespace` (and a compiled
   class's namespace), canonicalise every non-dunder global by value with `_canon(member=True)`,
   skipping only this extension's own compiled objects. Delete the "the binary computes them"
   sentence and list C statics computed at initialisation.
2. **R9-3:** list capsule/`cimport` calls in "Still not covered" (doc only), or key every loaded
   project extension's binary.
3. **R9-5 (test only):** make `test_graph_fix8.py`'s O-R8-d test claim a real extension file;
   until then the gate fails on the uv-managed interpreter.
4. R9-4 (about 3 lines) and O-R9-a/b/c (doc lines, optional warning) may follow the merge.

If the maintainer prefers to merge now, listing R9-1 to R9-3 in "Still not covered" (documentation
only) would make them documented routes under this report's rule, and #18 would then have no
open major defect. Either way the PRs that depend on #18 need no API change.

**Gate.** `bash scripts/check.sh` (under the host's shared CPU-job limit) on this branch at `042f3ae`
(all round-9 tests; the next commit changes only this report), macOS arm64, uv-managed CPython
3.13.18: **exit code 1**, failing at the pytest step on exactly one test, R9-5's
`tests/test_graph_fix8.py::test_o_r8_d_keyed_heap_types_are_collected_and_their_entries_dropped`
(it fails alone too, and fails identically in a first gate run at `e6d86ae`). Copied from the
output:
* cargo fmt and clippy clean; ruff "All checks passed!"; cargo test 92 passed, 0 failed, 8 ignored;
* pytest "1 failed, 973 passed, 16 xfailed in 148.81s": the 16 xfails are the 3 kept before
  plus the 13 new strict xfails (R9-1 ×8, R9-2 ×2, R9-3, R9-4, R9-5). Every earlier verifier
  suite passes unchanged.

`check.sh` stops at the first failing step, so the remaining steps were run by hand on the same
tree: cargo deny "advisories ok, bans ok, licenses ok, sources ok"; licence audit 153 packages
(149 pass, 2 needs-review, 2 not-installed, as before); notices "THIRD_PARTY_NOTICES.md is up to
date (69 crates, 17 Python packages)."; pip-audit "No known vulnerabilities found". With R9-5
fixed (or on an interpreter where `math` is an extension file, as the implementer's pyenv
3.13.7) the gate is expected to pass.

## Implementer resolution of round 9 (fix round 9)

Implementer: fix agent. Base: `verify/model-r9` at `587729b` merged into `feat/model-graph`.
Maintainer decision: fix in code, not by documenting. R9-1 to R9-5 are fixed, and none
was moved to "Still not covered". The key schema is now `aeroforge.graph.key/10`, because
keys change. The 12 strict xfails of `verify_model_r9_keys.py` that now pass (R9-1 ×8,
R9-2 ×2, R9-3, R9-4) had only their markers removed; their bodies are unchanged. R9-5's
conditional xfail is unchanged: it pins a fact about the interpreter (on uv's CPython
3.13.18, `math` is built in), so it still xfails there and passes where `math` is an
extension file. The test that R9-5 broke was rewritten instead. New tests:
`tests/test_graph_fix9.py` (5).

| Defect | Fix | Tests |
|---|---|---|
| R9-1 wrapped Python code in a namespace | `_extension_namespace` keys **every** non-dunder global by value with `_canon(member=True)`. It skips only the extension's own compiled functions (a builtin whose `__self__` is the module, a Cython function whose `__globals__` is its dict; the binary covers them) and capsules (the exporting module is keyed itself, R9-3). A global holding a project extension module is named (`{"project_extension": n}`); that module is keyed in its own right. A project compiled class (identity depends on a project extension) keys every value in its own namespace except bookkeeping entries, descriptors bound to the type, capsules, and compiled functions (the type's code identity keys these by their binaries). Any other compiled class keeps only its Python code, as before. `_canon_self`: a bound method's `self` of a plain Python class is keyed by its class and instance state, so `partial(S().run)` is cacheable (before, "cannot canonicalise a S"). | `verify_model_r9_keys.py::test_a1_*[ns-*]` (4), `::test_a2_*[class-*]` (4); `test_graph_fix9.py::test_r9_real_cython_shapes_rerun` (real Cython `lru_cache`), `::test_r9_1_bound_method_of_a_plain_instance_is_keyed_by_class_and_state` |
| R9-2 imported data, other extensions' compiled code | Same change: data imported from a project module is keyed by value, and a compiled function or type of another project extension is keyed by its binary. The false sentence "the binary computes them" is deleted from graph.md. Values copied into C statics at start-up (`from consts import GAIN as _G; cdef double G = _G; del _G`) are listed under "Still not covered", because they cannot be observed from Python. | `::test_a3_data_global_imported_from_project_module_edited_reruns`, `::test_a3_compiled_function_of_another_project_extension_rebuilt_reruns`; real Cython data global and C static from a Python module (`test_r9_real_cython_shapes_rerun`) |
| R9-3 `cimport` capsule calls | Which extension a compiled function calls cannot be read soundly: capsule pointers sit in C statics, and the callee is not linked. So when a node's walk reaches compiled code of any project extension, `_compiled`/the C-type branch marks the walk, and `_identity_doc` adds `project_extensions`: **every** project extension module loaded in the process, sorted by name, each with its binary identity (and linked libraries) and its namespace by value. The list of loaded project extensions is computed once per `Engine.compute_inputs` (`_identity_pass`). This is conservative: a node re-runs when any loaded project extension changes. | `::test_a4_capsule_callee_extension_rebuilt_reruns`; `test_graph_fix9.py::test_r9_3_every_loaded_project_extension_is_keyed` (an unreferenced loaded extension is keyed; the extension's own C function is not in its namespace entry; a node reaching no project compiled code has no entry; pass cache); real Cython `cimport` of a `cdef` function (`test_r9_real_cython_shapes_rerun`) |
| R9-4 node's meta-metaclass | `_identity_doc` keys `type(meta)` with `_canon_class` under `metaclass.metaclass` when it is not `type`. | `::test_b3_meta_metaclass_of_the_node_class_itself`; `test_graph_fix9.py::test_r9_4_node_metaclass_carries_its_own_metaclass` |
| R9-5 test portability | `test_graph_fix8.py::test_o_r8_d_keyed_heap_types_are_collected_and_their_entries_dropped` now compiles a real extension (`amod`, as the verifier's D1 does) and claims it in a fresh subprocess, instead of claiming `math`. It passes on uv's CPython 3.13.18 (where `math` is built in). | that test |

**Real Cython.** The verifier's `tests/_verify_model_r9_cython.py` was run through a
throw-away uv overlay of the project interpreter. Nothing was installed in the project venv:
`uv run --offline --no-project --python .venv/bin/python --with cython --with setuptools`.
With Cython 3.3.2, every case re-ran after the edit or rebuild
(`["executed 1.0", "executed 2.0"]`):
* the control;
* an `lru_cache` helper;
* an imported data global;
* a `cdef` static computed from a Python module that stays in the namespace;
* a `cimport` of another module's `cdef` function.

`test_graph_fix9.py::test_r9_real_cython_shapes_rerun` runs the same overlay in the suite. It
skips when `uv` is missing or the overlay cannot be resolved offline.

**Both interpreters.**
* The gate's `.venv` in this worktree is pyenv CPython 3.13.7, where `math` is an extension file.
* The R9-5 path was also run on uv's CPython 3.13.18, where `math` is built in. Command:
  `PYTHONPATH=python:.venv/lib/python3.13/site-packages ~/.local/bin/python3.13 -m pytest
  tests/test_graph_fix8.py tests/test_graph_fix9.py tests/verify_model_r9_keys.py
  tests/test_graph_fix3.py`.
* Result on 3.13.18: **67 passed, 1 xfailed**, including the rewritten O-R8-d test and the
  real-Cython test. The xfail is the verifier's R9-5 marker, which only records that `math`
  is built in there.

**Observations.**
* **O-R9-a** (silent loss of caching): fixed. An `UncacheableNodeError` is annotated, at the
  innermost place it arose, with the module or class holding the value, the name, and the
  advice. The places are:
  * a global read by a function;
  * a module's global;
  * a class attribute;
  * an extension's namespace;
  * a compiled class's namespace.

  Example: "cannot canonicalise a logging.Logger (held by a global of 'r8helper' read by h
  as 'log'; if it does not affect results, add 'log' to the node's runtime_state)". When the
  value is reached through a project extension's or a compiled class's namespace, the node
  also gets a one-time `CacheWarning` with that reason (`_ReachedThroughCompiledCode`).
  Tested: `test_graph_fix9.py::test_o_r9_a_uncacheable_helper_global_is_named_and_warned`
  checks the reason, exactly one warning, and that `runtime_state = {"log"}` restores
  caching.
* **O-R9-b** (cost): graph.md now states the verifier's +27 % (round 8 against round 7, nodes
  reaching a project extension) and the round-9 measurement below.
* **O-R9-c** (Linux hard link without `DT_SONAME`, false alarm): not changed. It is still
  uncacheable, never stale. The maintainer did not request this change.

**Cost.** Method: interleaved fresh processes, with the order alternated per sample; min of 9
`compute_inputs` per process and min of 9 processes per variant per round. Variants: round 8
(`git archive 34215de`) and round 9 (this tree), with the same `_core` binary. Graph: 32
nodes. Load average 13.7–14.9. Three graphs:
* **project**: each node holds `r8cb.f`, a C project extension whose namespace holds a
  project helper and a class; a second project extension (`amod`) is loaded.
* **compiled**: each node holds `np.add`, `np.multiply`, `math.sin` and `len`.
* **control**: plain data.

| graph / round | steady r8 | steady r9 | r9/r8 | first key r8 → r9 |
|---|---|---|---|---|
| project 1 | 11.15 ms | 12.53 ms | 1.124 | 30.9 → 44.7 ms |
| project 2 | 11.21 | 12.54 | 1.119 | 34.0 → 45.2 |
| project 3 | 11.34 | 12.98 | 1.144 | 32.1 → 44.7 |
| project 4 | 10.90 | 13.15 | 1.206 | 32.8 → 44.3 |
| compiled 1 | 11.26 | 11.02 | 0.978 | 30.9 → 31.0 |
| compiled 2 | 11.30 | 11.20 | 0.991 | 30.3 → 31.6 |
| compiled 3 | 11.25 | 11.07 | 0.984 | 30.7 → 32.5 |
| compiled 4 | 11.39 | 11.44 | 1.004 | 33.0 → 33.0 |
| control 1 | 10.75 | 10.28 | 0.956 | 32.5 → 30.1 |
| control 2 | 10.24 | 10.13 | 0.989 | 27.7 → 31.5 |

Nodes that reach a project extension cost **1.12–1.21×** round 8 per call, and +11 to +14 ms
on the first key, because the loaded extensions are listed for each class created.
Combined with the verifier's +27 % for round 8 over round 7, that is about 1.4–1.5× round 7.
Graphs that reach no project extension are unchanged (0.96–1.00). The list of loaded project
extensions is computed once per `compute_inputs`. The namespace walk is not shared between
nodes, because it depends on each node's `runtime_state`. graph.md states all of this
(O-R9-b).

**Test edits.**
* Markers removed: the 12 strict xfails of `verify_model_r9_keys.py` that now pass. Their
  bodies are unchanged, and the R9-5 conditional xfail is kept.
* Schema literal `/9` → `/10`, following the precedent of rounds 4–8:
  * `verify_model_r8_keys.py::test_f2_…`;
  * `test_graph_key3.py`;
  * `verify_model_r5_outputs.py:659`;
  * `test_graph_fix4.py:478`;
  * `verify_model_r6_keys.py:605`;
  * `verify_recheck2_keys.py:690`.
* `test_graph_fix4d.py`: the schema test is renamed `…_is_v10_…` and parametrised over `/5`
  to `/9`.
* `test_graph_fix3.py::test_runtime_state_names_are_recorded_by_name_only` compared the reason with "cannot canonicalise a _thread.lock" exactly. It now checks the annotated reason: where the lock is held, its name, and the `runtime_state` remedy (O-R9-a).
* `test_graph_fix8.py`:
  * the R8-1 tests read `project_extensions` instead of the removed `calls`;
  * "installed and interpreter code reach no project extension" replaces "carry no `calls`";
  * the O-R8-d test claims a compiled `amod` (R9-5).

**Still not covered (added).**
* Values a project extension copies into C statics at module start-up.
* Capsules of *installed* extensions (`cimport numpy`) reached only from project compiled
  code. Upgrading such a distribution without rebuilding the project extension breaks the
  ABI anyway.

**Decision notes (for the maintainer; local-only files not edited).**
* Key schema `/10`: every `/9` record re-runs once.
* R9-3 is keyed conservatively: all loaded project extensions, not only those a node calls.
  A node's key therefore also depends on which project extensions the process has imported,
  so a node keyed in a process that imported fewer of them gets a different key. It then
  re-runs; a stale result is never served.
* O-R9-c is left as is: a false alarm, never stale.

**Gate.** `bash scripts/check.sh` (under the host's shared CPU-job limit) on the committed tree (this
report section was added afterwards), macOS arm64, worktree `.venv` (pyenv CPython 3.13.7):
**exit code 0**, "All checks passed."
* cargo fmt and clippy: clean.
* cargo test: 92 passed, 0 failed, 8 ignored.
* ruff: "All checks passed!".
* pytest: "993 passed, 3 xfailed". The 3 xfails are the ones kept before. The R9-5 marker's
  condition is false on 3.13.7, so that test runs and passes; on 3.13.18 it xfails (above).
* cargo deny: "advisories ok, bans ok, licenses ok, sources ok".
* Licence audit: 153 packages (149 pass, 2 needs-review, 2 not-installed).
* Notices: up to date.
* pip-audit: "No known vulnerabilities found".

A first gate run failed one test: `test_graph_fix3.py`'s exact-reason assertion, which O-R9-a
made out of date. It is updated as listed under test edits, and the second run is the one
quoted.

## Round-10 re-check (fix round 9)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-r10`,
based on `feat/model-graph` at `fc24039` (fix round 9, key schema `/10`), compared against
`34215de` (fix round 8, the code the round-9 verifier checked) and `587729b` (round-9
verifier tip). Date 2026-12-10. No implementation file is changed in this round. New suite:
`tests/verify_model_r10_keys.py` (helpers `tests/_verify_model_r10_*.py`).

### Expectations (written and committed before any check was run)

The rule is the same as in rounds 5 to 9.
* A route that serves, without an error, a result that the code now loaded would not produce
  is a **defect** (a *stale result*). The exception is a route that graph.md lists under
  "Still not covered": that route is documented.
* A route that makes a node uncacheable, or re-runs it although nothing it runs changed, is
  **safe**. It is still an *over-keying* finding when it plausibly makes caching useless for
  ordinary code. Severity depends on how ordinary the layout is.
* A route that makes a node **fail** is a defect of its own kind (*failure*).
* "Edited" and "rebuilt" mean what they did in round 7. The value is 1.0, then 2.0: a binary
  at a new inode, or a project `.py` file edited. Two fresh processes share a `ResultStore`.
  The check passes on `executed 2.0` or on uncacheable, and fails on `cached 1.0`.
* Every defect gets a strict xfail (`strict=True, raises=AssertionError`) with a minimal
  reproducer.
* Whether a defect is pre-existing is decided by running the reproducer against `git archive`
  copies of `34215de` (with the same `_core`).

Maintainer decisions, taken as given:
* R9-3 is keyed by every loaded project extension, so a key depends on which project
  extensions the process has imported. A re-run caused by that is accepted. A stale result is
  not, and neither is a failure.
* O-R9-c is accepted.

**A: R9-1/R9-2, project extension namespaces and compiled-class namespaces by value.**
* **A1 stale-result hunt.** A C extension `r10x` keeps a value `X` from a project helper
  module in its namespace, as Cython's `from helper import X` does, and calls or reads it
  from C. Then the helper is edited.
  * Expected **pass** (re-run or uncacheable) for:
    * a plain function (control);
    * an `__getstate__`/`__reduce__` that hides instance state, on a callable instance (`_instance_state` reads `__dict__` and `__slots__`, not pickling hooks);
    * a `__slots__` callable;
    * an enum member whose class's member value is edited;
    * a mutable global (a list) changed between runs, edited in the file;
    * a `property` and a descriptor in a `type()`-made compiled class's namespace whose getter calls an edited helper global;
    * a `weakref.proxy`/`weakref.ref` (uncacheable);
    * a bound method of a compiled-class instance with hidden C state (`r10box.Box(v).get`; uncacheable);
    * a `functools.singledispatch` function whose registered implementation is edited.
  * **Hypothesis, by reading, of a stale result.** A function held *inside a container* loses `member=True`: `_canon(dict/list/tuple/dataclass state/partial args/_canon_self state)` passes no `member`. A function there whose `__globals__` is not the namespace being walked is then hashed by its code, defaults and closure, but **not by the globals it reads**. So these shapes, each with the helper `h` calling a global `g` of the helper module and `g` edited, are expected to serve `cached 1.0`:
    * a module-level dict of callables `{"a": h}`;
    * a tuple `(h,)`;
    * a dataclass instance with a field holding `h`;
    * `functools.partial(apply, h)` (`h` as an argument);
    * a bound method `Holder().run` whose `run` calls `self.fn`, with `self.fn = h` (`_canon_self` state);
    * an enum member whose value is `functools.partial(h)`.

    If this holds, it is a defect, provided the same shape is not documented. graph.md's first "Still not covered" bullet covers only "reached through an attribute chain". The reproducer is also run on the pure-Python route (the node's own global holding the dict) and at `34215de`, to classify the defect as pre-existing or new.
  * Hidden `__dict__` (a class whose `__dict__` attribute is a property returning `{}`) is adversarial. If it is stale, it is an observation, not a defect, because it is code that lies about itself.
* **A2 over-keying hunt.** These values sit in the namespace of a project extension, or of an *unrelated* loaded project extension, while the node reaches `r8cb`. Each is run twice in the same process and in two fresh processes, with nothing edited. Expected cacheable and stable:
  * `typing` imports (`Any`, `Optional`, `Callable[[float], float]`);
  * `dataclasses.dataclass`;
  * `numpy` and `np.float64`;
  * `math.pi`;
  * a set of strings;
  * a `frozenset`.

  **Hypotheses, by reading:**
  * a sentinel `_MISSING = object()`, and `log = logging.getLogger(__name__)`, are uncacheable;
  * a `threading.Lock` and an `np.random.default_rng()` are uncacheable;
  * a memo dict filled at call time changes the key within a process, so the node re-runs in the same session.

  The first two forms are very ordinary in Cython modules. They were cacheable at `34215de`, where data globals were skipped. Now they make **every** node that reaches **any** project extension uncacheable, even when the value sits in an unrelated extension. The expected severity is a **major over-keying finding** if confirmed. The remedy has to name that global in every node's `runtime_state`. Nondeterministic forms are also checked: `id`-based reprs, a `dict` built from a set of strings under different `PYTHONHASHSEED`s, and a timestamp. For the timestamp, key-by-value makes a different key per process, which is by design. It is noted.
* **A3** The real-Cython script (`_verify_model_r9_cython.py`) runs in a throw-away `uv run --with cython` overlay and must give `executed 2.0` for all 5 shapes. The A1 container shape is repeated in real Cython if A1 confirms it.

**B: R9-3, every loaded project extension keyed.**
* **B1** The capsule callee is rebuilt: re-run. This is the round-9 reproducer, plus real Cython `cimport`.
* **B2** Import order and subsets across processes. There are three project extensions; the node reaches the first one. Processes run in sequence against one store:
  * imports `{1,2,3}`, then `{3,2,1}` (cached);
  * `{1}` (executed, a one-time re-run);
  * `{1,2,3}` again (cached);
  * then `2` rebuilt, with imports `{1,2}` and `{1,2,3}` (executed);
  * an alias of `1` added in `sys.modules` (same key).

  It passes if no step serves a result computed with a different binary of a loaded extension.
* **B3** Escapes from the list. `_loaded_extension_modules` takes only `type(m) is ModuleType` and modules still registered. Two probes:
  * a capsule callee whose module's class is a `ModuleType` subclass;
  * a callee removed from `sys.modules` after import.

  By reading, both are left out. Any stale result here is a minor defect, given how rare the layout is.
* **B4** "Computed once per `compute_inputs`" (`_identity_pass`, thread-local). By reading, an extension imported *during* a pass is left out of the keys computed after the cache was filled. That happens consistently in every process, so it is never stale, unless the import order between key computations changes. Probe: a node's `produces` JSON-Schema hook imports a project extension during the pass, with the nodes in both orders. Checked:
  * key equality across processes;
  * whether a node reaching an extension imported mid-pass can be served stale after a rebuild.
* **B5** `executor="process"` (hypothesis, by reading `engine._child_main`). The spawned child recomputes `implementation_identity` and refuses to run if it differs from the parent's `impl_code`. The child imports only the node's module, so its set of loaded project extensions is a subset of the parent's. If the parent loaded any other project extension (another node of the graph, or the driver script), the identities differ, and every process-executor node reaching a project extension **fails**. If confirmed, this is a **major defect (failure)**, new in fix round 9. To decide that, the same graph is run at `34215de`.

**C: R9-4.**
* The node class's meta-metaclass `MM`, and a third level `MMM`, are reached as `type(type(type(self)))`, with a method edited: re-run.
* A meta-metaclass is reached through the metaclass's base.
* The round-9 reproducers stay passing.

**D: R9-5.**
* `test_graph_fix8.py` and `test_graph_fix9.py` run on both interpreters, and so do `verify_model_r9_keys.py` and the new `verify_model_r10_keys.py`:
  * uv CPython 3.13.18 (this worktree's venv, where `math` is built in);
  * pyenv CPython 3.13.7 (`math` is a `.so`), through `PYTHONPATH` onto this venv's site-packages.
* On 3.13.7 the R9-5 marker's condition is false and the test passes. On 3.13.18 it xfails.

**E: O-R9-a.**
* The reason names the type, the holder and the name, and suggests `runtime_state`, for each holder kind: a function's global, a module global, a class attribute, an extension namespace and a compiled-class namespace.
* The `CacheWarning` is emitted exactly once per process over 3 `compute_inputs` calls and 2 engines, for the compiled-code route. None is emitted for a cacheable node, or for the Python-only route (by design).
* **Secrets:** every `UncacheableNodeError` message in `node.py` is read, and a probe holds a secret `str` and a `SecretStr` next to an uncacheable object. Pass if no value text appears in the reason, the warning or the stored `ResultRecord.uncacheable`.

**F: cost.**
* Method:
  * interleaved fresh processes, order alternated;
  * `34215de` (r8) against `fc24039` (r9), same `_core`;
  * a 32-node graph of nodes holding `r8cb.f`, with `amod` loaded;
  * min of 50 `compute_inputs` per process, 12 pairs;
  * a control graph (no compiled references), plus the first key.
* Claim: r9/r8 = 1.12–1.21× steady state, and +11 to 14 ms on the first key.
* Pass if my median ratio lies within 1.06–1.30 and the first-key difference is within +5 to +25 ms (load noise allowed), and the control's median lies within 0.9–1.1.
* Acceptability is judged against the size of a typical analysis node run.

**G: regression and test integrity.**
* Every earlier verifier suite passes unchanged.
* The 3 old xfail marker blocks are byte-identical to `587729b`.
* `KEY_SCHEMA == …/10`, and `/5`–`/9` records are never served.
* An AST diff `587729b` → `fc24039` of every changed test file shows exactly what the report lists.
* `test_graph_fix3.py`'s new assertion is checked against the full reason string. It must still fail if the reason changed type or holder. Mutation check: a reason with another type, or with no annotation, must fail it.

**H: gate.** `bash scripts/check.sh` (under the host's shared CPU-job limit), exit 0.

### Results

**Environment.**
* macOS 27.2 arm64 (APFS), Apple clang.
* Interpreters:
  * This worktree's fresh `.venv` (`uv sync --all-extras --all-groups`): uv-managed CPython 3.13.18, where `math` is built in.
  * pyenv CPython 3.13.7 (`math` is `lib-dynload/math…so`), run on the same site-packages through `PYTHONPATH`.
* Old code (`34215de`) ran from a `git archive` copy on `PYTHONPATH`, with the same `_core.abi3.so` (MD5 equal), never from another worktree.
* Every CPU-heavy command ran under the host's shared CPU-job limit. Load average 9–11 during timing.
* No Docker was needed this round.

**Suite.** `tests/verify_model_r10_keys.py`, helpers `tests/_verify_model_r10_helpers.py`.
* 3.13.18: **25 passed, 1 skipped, 14 xfailed**. The skip is the control parameter that the R10-1 reproducer replaces.
* 3.13.7: the same.
* Every xfail is `strict=True, raises=AssertionError` and names its defect.
* Probe scripts behind the observations, which are not in the suite (scratch, quoted below): cost, scaling, the hidden `__dict__` and the hash-seed probes.

#### A: R9-1/R9-2, key-by-value of extension and compiled-class namespaces

A1 is the stale-result hunt. A C extension `r10x` keeps the global `X` of the project module `r10helper` in its namespace, as Cython's `from r10helper import X` does, and reads or calls it from C. The helper is then edited (value 1.0 → 2.0) and the node is run in a fresh process.

| Shape of `X` | Result | Test |
|---|---|---|
| plain function; function calling a global `g` (control) | re-run (**pass**) | `test_a1_namespace_value_edited_reruns[plain_function, transitive_global]` |
| callable instance whose `__getstate__`/`__reduce__` return nothing (state set outside the class code) | re-run (**pass**): `_instance_state` reads `__dict__`/`__slots__`, never pickling hooks | `[getstate_and_reduce_hide_state]` |
| `__slots__` callable | re-run (**pass**) | `[slots_callable]` |
| enum member, member value edited | re-run (**pass**); same with a `float` mixin enum (probe) | `[enum_member_value_edited]` |
| dict of floats, edited in the file; the same dict mutated in process between two runs | re-run (**pass**); in process `executed 1.0, executed 2.0, cached 2.0` | `[dict_of_floats_edited]`, `test_a1_mutable_namespace_value_changed_in_process_reruns` |
| bound method `Holder().run`, `self.fn = h`, `h` calls `g`, `g` edited | re-run (**pass**): `Holder.__init__` reads `h` as a global, so `h` is reached as a member | `[bound_method_state_holding_h]` |
| `functools.singledispatch` with an edited registered implementation | uncacheable (`WeakKeyDictionary` in the dispatch closure; **safe**) | `[singledispatch_registered_impl]` |
| `weakref.proxy` | uncacheable (**safe**) | `[weakref_proxy]` |
| bound method of a C-type instance with hidden C state (`r10box.Box(v).get`) | uncacheable (**safe**) | `[bound_method_of_compiled_instance_with_c_state]` |
| `property`/descriptor in a compiled class whose getter calls an edited global | covered by `_compiled_class_members` (`member=True`); re-run in the round-9 A2 tests, which pass in the gate | `verify_model_r9_keys.py::test_a2_*` |
| a function `h` held **inside a container**: dict `{"a": h}`, tuple `(h,)`, dataclass field, `partial(apply, h)` argument, enum member value `(h,)`; `h` calls `g`, `g` edited | **fail → R10-3**: `cached 1.0` (same at `34215de`) | `test_a1_function_inside_a_namespace_container_callee_edited_reruns[*]` (5) |
| class whose `__dict__` attribute is a property returning `{}`, state set with `object.__setattr__` | `cached 1.0`: **observation O-R10-c** (code that lies about its own state; adversarial) | probe |

R10-3 on the pure-Python route: the node's own global `X = {"a": h}`, `r10helper.X["a"]()`, a closure over `X`, a class attribute holding `X`, and also plain `from r10helper import h` all give `cached 1.0`, at `fc24039` and at `34215de` alike. That route is the documented rule "for functions of another module, the code is hashed" (graph.md, implementation identity; round 4, Q2). It is not new. On the extension route, however, graph.md now says that namespace functions are keyed "as members (their code, defaults, closures and the globals their code references, transitively)". That holds for a function held directly, and not for one held in data, so R10-3 is a defect there. "Still not covered" names only the attribute-chain form (`helpers.f()`). The bare imported global `from helper import h`, which is more common, is described only in the main text (O-R10-d).

A2 is the over-keying hunt. A value sits in the namespace of a project extension, either one the node reaches (`r10u.g()`) or an **unrelated** loaded one (the node reaches `r8cb`). Two fresh processes are run, each running the engine twice, with nothing edited.

| Value | `fc24039` | `34215de` |
|---|---|---|
| `typing` (`Any`, `Optional`, `Callable[[float], float]`), `dataclass`, `numpy`, `np.float64`, `np.arange`, `math.pi`, set and frozenset of `str`, `namedtuple` class and instance, `Enum` and `ABC` classes, the `warnings`/`functools`/`os`/`sys` modules | cacheable, stable across processes and hash seeds (**pass**) | cacheable |
| `HERE = Path('/tmp')`, `PAT = re.compile('a+')`, `_MISSING = object()` | **uncacheable, `CacheWarning`** in both the reached and the unrelated position: **R10-2** | cacheable |
| `log = logging.getLogger(...)`, `threading.Lock()`, `np.random.default_rng()`, a `singledispatch` function, `from os import environ` | uncacheable, `CacheWarning`; the reason names the extension and the global and suggests `runtime_state` | cacheable |
| a memo `dict` | keyed by value: re-runs within a process once it fills (as for any Python global) | — |
| `D = dict.fromkeys({five strings})` | a different key under each `PYTHONHASHSEED` (insertion order is keyed, and it follows string hashing), so a re-run in every new process (O-R10-e) | cacheable |
| `START = time.time()` | a different key per process (by design: data keyed by value) | cacheable |

A3: real Cython. `test_graph_fix9.py::test_r9_real_cython_shapes_rerun` passes on both interpreters. It covers the control, an `lru_cache` helper, a data global, a C static from a Python module kept in the namespace, and a `cimport` callee rebuilt (all `executed 2.0`). R10-3 was not rebuilt in Cython. The C reproducer has exactly Cython's shape (`from helper import X` keeps `X` in the module dict).

#### B: R9-3, every loaded project extension keyed

| Check | Result | Test |
|---|---|---|
| B1 capsule callee (`r9capb`) rebuilt | re-run (**pass**); also the real-Cython `cimport` (A3) | `test_b1_*`, `verify_model_r9_keys.py::test_a4_*` |
| B2 three project extensions; the node reaches `r10ca`. Steps against one store:<br>• `{a,b,c}`: executed<br>• `{c,b,a}`: cached<br>• `{a}`: executed (one re-run)<br>• `{a,b,c}`: cached<br>• aliases in `sys.modules`: cached<br>• `cb` rebuilt, `{a,b}`: executed<br>• `cb` rebuilt, `{a,b,c}`: executed<br>• `{a}`: cached (nothing it loads changed)<br>• `ca` rebuilt, `{a,b,c}`: `executed 2.0`<br>• `ca` rebuilt, `{a}`: `executed 2.0` | order-independent; a subset only re-runs; never stale (**pass**) | `test_b2_*` |
| B3 capsule callee whose module object's class is a `ModuleType` subclass; callee removed from `sys.modules` after import | **fail → R10-4**: `cached 1.0` in both. `_loaded_extension_modules` lists only `type(m) is ModuleType` objects still registered | `test_b3_*[module_subclass, removed_from_sys_modules]` |
| B4 the list is cached per `compute_inputs` | **pass, by reading.** Keys are computed in `compute_inputs`, before any node runs, so an extension that a node's run imports is absent from every key of that run, and equally absent at key time in the next fresh process. A capsule callee is imported when its caller initialises (Cython `cimport`), so it is loaded whenever its caller is. Only a callee imported lazily at call time could escape, and that is the documented "import executed inside a compiled function at call time". The cache is thread-local and restored on exit, and nested passes save and restore it. In-process consequence: after a run imports a new project extension, `status()` and the next `run()` re-run every node reaching a project extension once (accepted re-run) | — |
| B5 `executor="process"` node reaching a project extension; parent loaded only what the node needs | runs (**pass**) | `test_b5_process_executor_runs[*]` |
| B5 the same, the parent also loaded another project extension (`amod`) | **fail → R10-1**: `failed`, `RuntimeError: N: the implementation loaded in the node process differs from the one the cache key was computed for`. The child's `project_extensions` holds fewer modules than the parent's. `executed 1.0` at `34215de` | `test_b5_process_executor_node_runs_when_the_parent_loaded_another_project_extension` |

#### C: R9-4

| Check | Result | Test |
|---|---|---|
| node class `M1` → meta-metaclass `M2` method edited; third level `M3` method edited | identity changes, stable for equal code (**pass**; `_canon_class(mm)` recurses up the chain) | `test_c_node_meta_metaclass_chain_edited_changes_the_identity[2,3]` |
| round-9 reproducer `test_b3_meta_metaclass_of_the_node_class_itself` | passes (gate) | — |

A metaclass's base metaclass needs no separate check: Python requires `type(M1)` to derive from the metaclass of each base, so `_canon_class(type(M1))` covers it across its MRO.

#### D: R9-5, both interpreters

The files `test_graph_fix3.py`, `test_graph_fix8.py`, `test_graph_fix9.py`, `verify_model_r9_keys.py` and `verify_model_r10_keys.py` were run on both interpreters.

| Interpreter | Result |
|---|---|
| uv CPython 3.13.18 (`math` built in) | the R9-5 marker xfails (it pins that fact); the rewritten O-R8-d test and the real-Cython test pass (gate) |
| pyenv CPython 3.13.7 (`math` a `.so`) | **93 passed, 1 skipped, 14 xfailed**: the R9-5 marker's condition is false, so that test runs and passes; the O-R8-d and real-Cython tests pass; the 14 xfails are this round's |

#### E: O-R9-a, the reason text and the warning

| Check | Result | Test |
|---|---|---|
| holder named in the reason: an extension namespace ("the project extension module 'r10u'"), a helper's global read through an extension ("a global of 'r8helper' read by h"), the Python-only route ("a global of 'r10py' read by h"), a class attribute, a module, a compiled class | exact text `cannot canonicalise a logging.Logger (held by … as 'log'; if it does not affect results, add 'log' to the node's runtime_state)`; only the innermost place is added | `test_e_*` |
| `CacheWarning` over 2 engines × 3 `compute_inputs` + 2 runs | **exactly 1** on the compiled-code routes; **0** on the Python-only route (by design) and **0** for a cacheable node | `test_e_reason_names_holder_and_name_warns_once_and_shows_no_values[*]` |
| secrets: a `str` token held next to the logger (and read by `h`) | the token appears nowhere in the reason, the stored `ResultRecord.uncacheable` or the warning (**pass**) | same |
| by reading: every `UncacheableNodeError` message | carries type qualnames, holder and global names, and file paths of binaries. Values never appear. The only interpolated exception is pydantic's `model_json_schema` error for `produces`/`settings_model`, which describes classes and is unchanged since round 4 | — |

One caveat (O-R10-f). `runtime_state` matches **by name everywhere in the walk**. When an unrelated extension's global (`log`, `PAT`, `HERE`) has to be named in every node class to restore caching, that name also stops a global of the same name being keyed in any module the node reaches. The advice is right for loggers and locks, and wrong for a `Path` or a regex, which affect results and need a canonical form instead (R10-2).

#### F: cost (interleaved fresh processes, order alternated, min of 50 `compute_inputs`, 12 pairs per graph, load 9–11)

| Graph (32 nodes) | r9/r8 median | range | r8-first / r9-first medians | best r8 / best r9 | first key (class creation) r9 − r8, median (range) |
|---|---|---|---|---|---|
| project (`r8cb.f`, `r8cb.K`; `amod` also loaded) | **1.093** | 1.008–1.132 | 1.089 / 1.093 | 9.31 / 10.17 ms | **+10.1 ms** (+5.4 to +19.9) |
| compiled (`np.add`, `np.multiply`, `math.sin`, `len`) | 0.997 | 0.975–1.014 | 0.997 / 1.002 | 8.77 / 8.71 ms | −0.3 ms |
| control | 0.999 | 0.974–1.026 | 0.996 / 1.003 | 7.63 / 7.56 ms | −0.1 ms |

The claim holds within noise: 1.12–1.21× and +11 to 14 ms against my 1.09× and +10 ms, both inside the pass window set beforehand. Graphs that reach no project extension are unchanged.

**Scaling (O-R10-b).** The cost grows with the number of loaded project extensions, because each node walks every loaded extension's whole namespace on every key computation, and nothing is shared between nodes. Same project graph, plus *k* unrelated project extensions of 61 globals each (30 functions, 31 data), 3 rounds, min of 30:

| *k* | r9 steady | r8 steady | r9 first key |
|---|---|---|---|
| 0 | 10.3–10.5 ms | 9.4–9.5 ms | 24–33 ms |
| 5 | 38–40 ms | 9.3–9.8 ms | 59–212 ms |
| 10 | 66 ms (**7.0×**) | 9.3–9.6 ms | 87–127 ms |

That is about 0.17 ms per node per loaded extension of this size, linear in nodes × extensions. A project with 20 Cython modules and 200 nodes would spend roughly 0.7 s per `compute_inputs`, which also runs for `status()` and `explain`. This is acceptable for batch runs of analysis nodes that take seconds, and noticeable for an interactive UI that polls `status()`. graph.md quotes only the two-extension figure. Sharing each extension's namespace digest across the nodes of a pass would remove the factor, keyed by the subset of `runtime_state` names the namespace actually holds.

#### G: regression and test integrity

* The 3 old xfail marker blocks (`verify_model_r5_keys.py`, `verify_model_r6_keys.py`, `verify_recheck2_keys.py`) are byte-identical to `587729b` (AST source segments compared).
* `verify_model_r9_keys.py`: 32 deleted lines and no additions. Those are the R9-1 to R9-4 markers (4 decorators and the `_missed_params` marks). The R9-5 marker is identical.
* `KEY_SCHEMA == "aeroforge.graph.key/10"`, and `/5`–`/9` records are never served (`test_graph_fix4d.py::test_key_schema_is_v10_…[/5…/9]`, in the gate).
* The `/9` → `/10` literal edits are as listed, and nothing else changed in those bodies: `test_graph_key3`, `test_graph_fix4::test_v3_…`, `verify_model_r5_outputs`, `verify_model_r6_keys`, `verify_model_r8_keys::test_f2` (its `links`/`uncacheable` assertions and 3-seed equality are untouched), and `verify_recheck2_keys`.
* `test_graph_fix8.py`, AST diff:
  * the R8-1 test reads `project_extensions` instead of `calls`, and still asserts the binary unchanged and the globals changed after the helper edit;
  * "carry no `calls`" became "`w.reached` stays empty" for numpy, `math` and `len` (the same property in the new structure);
  * the O-R8-d test claims a compiled `amod` in a subprocess (R9-5), with the same 300 types, the same "0 alive" assertion and the same "cache sizes back to baseline" assertion.

  Nothing is weakened.
* `test_graph_fix3.py`: the exact match `== "cannot canonicalise a _thread.lock"` became a `startswith("cannot canonicalise a _thread.lock (held by the class ")` plus an `endswith("as 'lock'; … add 'lock' to the node's runtime_state)")`.
  * The new assertion pins the type, the holder kind, the name and the remedy.
  * Checked against mutants: another type, a missing annotation, another name and another holder kind each fail it.
  * Only the class qualname between the two parts is free. This is not a weakening: the old string can no longer occur.

### Defects

R10-1 and R10-2 come from fix round 9's new code: both reproducers pass at `34215de`. R10-3 is a pre-existing gap: `34215de` is stale in the same shapes, because it skipped data globals entirely. R10-4 is a residue of R9-3: at `34215de` no capsule callee was keyed at all.

| ID | Severity | Kind | Location | Defect | Recommended fix | Reproducer (strict xfail) |
|---|---|---|---|---|---|---|
| R10-1 | **major** (any graph whose parent process loaded a project extension the process node does not import: a second node's extension, the driver script; it fails every run) | **failure** (not stale) | `engine._child_main` with `node._identity_doc` → `project_extensions` (R9-3) | A spawned child recomputes `implementation_identity` and refuses to run when it differs from the parent's `impl_code`. Since R9-3 the identity lists every project extension loaded *in that process*. The child imports only the node's module, so it lists fewer, and the node fails with "the implementation loaded in the node process differs …". It ran at `34215de`. | Carry the parent's list of loaded project extension module names in `_Payload`, and import them in the child before the check. Or compare an identity computed in the child over the parent's list. Keep the check itself. | `verify_model_r10_keys.py::test_b5_process_executor_node_runs_when_the_parent_loaded_another_project_extension` |
| R10-2 | **major** (over-keying; `re.compile`, `Path(...)` and `object()` sentinels at module level are very ordinary in Cython modules, and one such global anywhere disables caching for every node reaching any project extension) | over-keying (uncacheable; safe, with a warning) | `_extension_namespace` keying every global by value, through `_project_extensions` (every loaded project extension); `_canon_object` has no form for these types | Since fix round 9 a project extension's whole namespace is keyed by value, for every loaded project extension, including ones the node never touches. A module-level `pathlib.Path`, a compiled `re.Pattern` or a bare `object()` sentinel then makes every node reaching a project extension uncacheable. All three were cacheable at `34215de`. A logger, lock, RNG, `singledispatch` function or `os.environ` does the same. For those, the `runtime_state` advice works, but it must be repeated in every node class and it masks that name everywhere (O-R10-f). | Give value-like stdlib objects canonical forms: `PurePath` → its class and `str`; `re.Pattern` → `pattern` and `flags`; a bare `object()` → an identity-only tag (it has no state); a `logging.Logger` → its name (configuration is run-time state). Optionally key extensions that the walk did not reach by their binary only, plus a namespace digest that tolerates uncanonicalisable values. Whether that is sound for a capsule callee's own globals is the implementer's call. | `::test_a2_value_like_global_in_a_project_extension_keeps_caching[{pathlib_path,compiled_regex,sentinel_object}-{unrelated,reached}]` (6) |
| R10-3 | minor (needs a helper held in data, in the namespace, that calls a second helper which is then edited; the same shape on the Python route is the documented "functions of another module: code only") | stale result | `_canon`: lists, tuples, dicts, set members, dataclass and object state, `partial` arguments and enum values are canonicalised without `member` | A function held inside a container in a project extension's namespace is hashed by its code, defaults and closure, not by the globals it reads. `{"a": h}`, `(h,)`, a dataclass field, a `partial` argument and an enum value with `h` calling `g`: editing `g` serves the old result. graph.md says that namespace functions are keyed with the globals they read, transitively. | Propagate `member` into containers below a member walk (one keyword in the container branches of `_canon`), or state the limit in graph.md (the maintainer prefers code). | `::test_a1_function_inside_a_namespace_container_callee_edited_reruns[*]` (5) |
| R10-4 | minor (rare layouts: a module object whose class is changed, or `del sys.modules[...]` / plugin unloading) | stale result | `_loaded_extension_modules` (`type(m) is ModuleType`, still in `sys.modules`), used by `_loaded_project_extensions` | A capsule callee whose module object is a `ModuleType` subclass, or that was removed from `sys.modules` after its caller imported the capsule, is not in `project_extensions`. Rebuilding it serves the old result. | List loaded project extension *images* (the loaded-image machinery already enumerates them) rather than `sys.modules` entries, or remember every project extension module seen. Accept `ModuleType` subclasses other than `importlib.util._LazyModule`. | `::test_b3_capsule_callee_outside_the_list_rebuilt_reruns[module_subclass, removed_from_sys_modules]` |

Observations (not defects):
* **O-R10-a (cost claim).** Two extensions loaded: r9/r8 is 1.09× (claim 1.12–1.21×) and the first key costs +10 ms (claim +11 to 14 ms). Both are confirmed within noise. Control and compiled graphs are unchanged.
* **O-R10-b (cost scaling).** The steady cost is linear in nodes × loaded project extensions × namespace size: 7× round 8 with 10 small extensions. graph.md quotes only the two-extension figure. Suggest stating the scaling, and sharing each extension's namespace digest across the nodes of a pass.
* **O-R10-c (adversarial).** A class whose `__dict__` attribute is a property hiding the real instance dict is served stale. That is code that lies about its own state, and `__getstate__`/`__reduce__` are rightly not consulted.
* **O-R10-d (docs).** "Still not covered" names only the attribute-chain form (`helpers.f()`) of "a function of another module is hashed by its code only". The bare imported global (`from helper import h`, with `h` calling an edited `g`) is served stale too, and is described only in the main text. It is the more common form and should be listed.
* **O-R10-e (over-keying, by design).** A `dict` built from a set of strings has a different insertion order under each hash seed. In a project extension's namespace (reached or not), it therefore gives a new key in every process. A timestamp global does the same.
* **O-R10-f.** `runtime_state` matches names everywhere in the walk. Using it to silence an unrelated extension's global also unkeys any same-named global the node reaches.

### Docs: graph.md claims

| Claim | Verdict |
|---|---|
| R9-1/R9-2: whole namespace by value; "helpers however wrapped …, data imported from Python, and compiled functions of another project extension all enter the key"; functions "as members (… the globals their code references, transitively)" | True for values and for functions held directly (A1, real Cython); **not** for functions held inside data (R10-3) |
| R9-3: every loaded project extension, binary and namespace; a different import set "re-runs once" | True for import order, subsets and aliases (B2). **False** for process-executor nodes, which fail instead (R10-1). Modules outside `sys.modules` or of a `ModuleType` subclass are missed (R10-4) |
| O-R9-a: the reason names the object, where it is held and the name; a one-time `CacheWarning` | True (E): exactly once, none when cacheable, no values in the text |
| R9-4: the node's metaclass with its own metaclass | True, to any depth (C) |
| Cost: 1.12–1.21×, +11 to 14 ms | True for two loaded extensions; scaling unstated (O-R10-b) |
| "Still not covered" complete | No for R10-3/R10-4 (if not fixed), and the bare-import form (O-R10-d) |

### Recommendation

**Statuses.** `model` and `project`: unchanged. `graph`: stays **implemented**.

**PR #18: not merge-ready as it stands.** Fix round 9 closes R9-1 to R9-5 as claimed:
* 12 reproducers now pass;
* real Cython re-runs in all five shapes on both interpreters;
* B2 shows that the import-dependence only ever re-runs;
* the meta-metaclass chain is keyed at any depth;
* the reason text and the one-time warning behave as described;
* the cost claim holds;
* the test edits are exactly as stated, and none weakens anything.

R9-3 and R9-1's whole-namespace keying, however, brought two **major** regressions, neither present at `34215de`:
1. **R10-1 (failure):** process-executor nodes reaching a project extension fail whenever the parent loaded another project extension. Fix: about 10 lines (payload carries the extension names; the child imports them before the identity check).
2. **R10-2 (over-keying):** a module-level `Path`, regex or `object()` sentinel in **any** loaded project extension makes every project-extension node uncacheable. Fix: canonical forms for those types (about 15–25 lines). A logger gets a by-name form or keeps the `runtime_state` advice.

R10-3 and R10-4 are minor stale routes. Each closes in a few lines: propagate `member` into containers, and list loaded project extension images. They could follow the merge, or be listed in "Still not covered".

Both majors only affect user projects that build their own compiled extensions. AeroForge itself ships none besides `_core`, which is keyed by origin. If the maintainer wants #18 merged now to unblock the chain, the risk is confined to such projects, and caching for them fails safe: uncacheable or a failed run, never a stale result from R10-1/R10-2. Under this report's rule, though, #18 should first get a short fix round for R10-1 and R10-2. The dependent PRs need no API change either way.

### Gate

`bash scripts/check.sh` (under the host's shared CPU-job limit) on this branch at `7c10a7f` (all round-10 tests; the next commit changes only this report). macOS arm64, uv-managed CPython 3.13.18: **exit code 0**, "All checks passed." Copied from the output:
* cargo fmt and clippy: clean.
* cargo test: 92 passed, 0 failed, 8 ignored.
* ruff: "All checks passed!".
* pytest: "1017 passed, 1 skipped, 18 xfailed in 145.85s". The 18 xfails are:
  * the 3 kept before;
  * R9-5's interpreter marker (true on 3.13.18);
  * this round's 14 strict xfails (R10-1 ×1, R10-2 ×6, R10-3 ×5, R10-4 ×2).

  The skip is the R10-1 control parameter. Every earlier verifier suite passes unchanged.
* cargo deny: "advisories ok, bans ok, licenses ok, sources ok".
* Licence audit: 153 packages (149 pass, 2 needs-review, 2 not-installed).
* Notices: "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages)."
* pip-audit: "No known vulnerabilities found".

## Implementer resolution of round 10 (fix round 10)

Implementer: fix agent. Base: `verify/model-r10` at `3be4b56`, merged into `feat/model-graph`.
R10-1 to R10-4 are all fixed in code; none was moved to "Still not covered". The key schema
is now `aeroforge.graph.key/11`, because key documents change. The 14 strict xfails of
`verify_model_r10_keys.py` now pass with only their 4 marker decorators removed; the test
bodies are unchanged. New tests: `tests/test_graph_fix10.py` (6).

Design choice: keying only the extensions a node reaches is not sound on its own. A capsule
callee is reached through C statics, which no walk can see. The key therefore separates
three cases:
* extensions the walk reached, and extensions that **export capsules** (any compiled code
  might call those), are keyed **in full**: binary plus namespace by value;
* every other loaded project extension is keyed **by binary only**, and its namespace is not
  read;
* a loaded project extension image whose module left `sys.modules` is keyed **by image id**.

The verifier's `test_b2_import_order_and_subsets_only_cause_reruns` still passes as written:
every loaded project extension's binary is in the key.

| Defect | Fix | Tests |
|---|---|---|
| R10-1 process child loads fewer extensions | `_Payload.extensions` carries `(name, file)` for every project extension loaded in the engine's process (`loaded_project_extension_files`), for process-executor nodes. Before the identity check, `_child_main` loads them (`load_project_extensions`), by name or else from the file. If one cannot be loaded, an `ImportError` names it and the node **fails**: it is never run under a key for other code. The identity check itself is unchanged. | `verify_model_r10_keys.py::test_b5_process_executor_node_runs_when_the_parent_loaded_another_project_extension`; `test_graph_fix10.py::test_r10_1_child_that_cannot_load_a_parent_extension_fails_cleanly` (an extension whose init refuses a second load: outcome `failed`, message names it) |
| R10-2 one value-like global makes all nodes uncacheable | (a) Canonical forms: `pathlib` path classes → class name and text; `re.Pattern` → pattern (str or bytes) and flags; a bare `object()` → `{"sentinel": "object"}` (no state; behaviour is identity only). **[Corrected after round 11: which globals share one sentinel is not keyed (R11-3).]** (b) `_project_extensions` keys in full only the extensions the walk reached (`_Walk.reached` now holds module ids, filled by `_compiled`, the C-type branch, `_canon_module` and project extension modules held in a namespace) plus capsule exporters (`_exports_capsules`: a capsule in the namespace, in a dict there, or in a class there, or a module `__getattr__`). Reaching continues to a fixpoint. All other extensions are keyed by binary only, so their namespaces are never read. Loggers, locks, RNGs, `os.environ` and `singledispatch` functions **stay uncacheable** where they are read; this is documented, and `runtime_state` is the remedy. The verifier's `test_e_*` relies on the logger case. | `::test_a2_value_like_global_in_a_project_extension_keeps_caching[*]` (6); `test_graph_fix10.py::test_r10_2_*` (3: canonical forms; an unreached extension holding a logger is keyed by binary, cacheable; an unreached capsule exporter is keyed in full, and a logger there is uncacheable, named) |
| R10-3 functions in containers | `_Walk.deep` is raised while a namespace keyed in full (project extension, project compiled class) is canonicalised. Below it, every `_canon` call runs as `member`. Functions in dicts, tuples, sets, dataclass/object state, `partial` arguments and enum values therefore carry the globals they read, transitively. | `::test_a1_function_inside_a_namespace_container_callee_edited_reruns[*]` (5); `test_graph_fix10.py::test_r10_3_*` |
| R10-4 capsule callee outside the list | (a) `_loaded_extension_modules` accepts `ModuleType` subclasses (but not `importlib.util._LazyModule`) and reads the namespace through `ModuleType.__dict__`, bypassing any attribute hook. (b) `_orphan_project_images`: loaded images with an interpreter-tagged extension suffix that back no module in `sys.modules`, and are not under site-packages, the stdlib or the interpreter, are keyed by their in-memory image id (`LC_UUID` or ELF build-id; content-derived, no file needed). If an id is unreadable, the node is uncacheable. **[Corrected after round 11: macOS loads no image without `LC_UUID`, and an ELF image without a build-id gets the mapped-segments digest, so that branch does not make nodes uncacheable (O-R11-h); an orphan's namespace is not keyed (R11-4).]** The result is cached under a stamp: image count via a new `_native.image_count()`, `len(sys.modules)`, and the sum of the module ids. | `::test_b3_capsule_callee_outside_the_list_rebuilt_reruns[module_subclass, removed_from_sys_modules]`; `test_graph_fix10.py::test_r10_4_*` |

**Observations.**
* **O-R10-a/b (cost):** measured below. The steady cost no longer grows with the namespaces
  of unreached extensions: their binary identities are cached per object, and only reached
  or exporting namespaces are walked.
* **O-R10-c** (a `__dict__` property that hides the state): not changed. This is code that
  misrepresents its own state.
* **O-R10-d (docs):** the bare imported global is now listed under "Still not covered"
  next to the attribute-chain form (Python route).
* **O-R10-e** (hash-seed-ordered dict, timestamp): not changed. It is over-keying by design
  (a new key per process), never stale.
* **O-R10-f** (`runtime_state` matches names everywhere): not changed. It is documented
  behaviour. Because unrelated extensions' namespaces are no longer read, it is needed far
  less.

**Cost.**
* Method: interleaved fresh processes, the variant order rotated per sample, min of 9 calls
  per process and min of 9 processes per variant per round.
* Variants: round 8 (`34215de`), round 9 (`fc24039`) and round 10 (this tree), all with
  the same `_core` binary.
* Setup: 32 nodes, load average 8.3–8.9.
* The "+10" graph is the project graph with 10 more small project extensions loaded, each
  given a Python helper and a 20-float list in its namespace (the verifier's O-R10-b shape).

| graph / round | steady r8 | r9 | r10 | r10/r8 | r10/r9 | r9/r8 | first key r8 / r9 / r10 |
|---|---|---|---|---|---|---|---|
| +10 / 1 | 10.32 ms | 16.71 | 11.27 | 1.091 | 0.674 | 1.619 | 27.9 / 52.5 / 42.2 ms |
| +10 / 2 | 10.33 | 16.68 | 11.43 | 1.106 | 0.685 | 1.614 | 28.0 / 52.5 / 44.4 |
| +10 / 3 | 10.82 | 17.36 | 11.72 | 1.083 | 0.675 | 1.604 | 29.3 / 55.8 / 44.4 |
| project / 1 | 10.68 | 12.00 | 10.93 | 1.024 | 0.911 | 1.124 | 30.2 / 38.7 / 38.4 |
| project / 2 | 10.56 | 12.23 | 10.98 | 1.040 | 0.898 | 1.158 | 29.8 / 38.9 / 37.8 |
| project / 3 | 10.45 | 12.07 | 11.06 | 1.058 | 0.916 | 1.155 | 28.2 / 38.8 / 37.4 |
| compiled / 1 | 10.49 | 10.25 | 10.45 | 0.997 | 1.020 | 0.977 | 28.1 / 27.1 / 28.3 |
| compiled / 2 | 10.27 | 10.23 | 10.36 | 1.009 | 1.013 | 0.996 | 27.4 / 27.6 / 27.4 |
| control / 1 | 9.53 | 9.63 | 9.62 | 1.010 | 0.999 | 1.011 | 25.4 / 25.1 / 25.2 |
| control / 2 | 9.62 | 9.58 | 9.57 | 0.994 | 0.999 | 0.996 | 25.2 / 25.3 / 24.6 |

With 10 extra extensions loaded, round 9 was 1.60–1.62× round 8 here; round 10 is
1.08–1.11×. With two extensions, round 10 is 1.02–1.06× (round 9: 1.12–1.16×). The steady
cost no longer grows with the namespaces of unreached extensions.

The first key with 10 extra extensions is still 13–16 ms above round 8. That is the binary
identity of each loaded extension and the loaded-image listing. A first version listed the
images at every class creation (88 ms first key). The orphan check is now cached under a
stamp: the image count, the size of `sys.modules` and the sum of the module ids.

**Test edits.**
* Markers removed: the 4 strict-xfail decorators of `verify_model_r10_keys.py`, covering 14
  cases. The bodies are unchanged.
* Schema literal `/10` → `/11` in the same places as in rounds 4–9:
  * `verify_model_r8_keys.py::test_f2_…`;
  * `test_graph_key3.py`;
  * `verify_model_r5_outputs.py:659`;
  * `test_graph_fix4.py:478`;
  * `verify_model_r6_keys.py:605`;
  * `verify_recheck2_keys.py:690`.
* `test_graph_fix4d.py`: the schema test is renamed `…_is_v11_…` and parametrised over `/5`
  to `/10`.
* A bare `object()` stood in for an uncanonicalisable value in two tests. R10-2 makes it
  canonical, so in each the stand-in was swapped for a `threading.Lock()`. No assertion
  changed.
  * `test_graph_key3.py::test_uncacheable_default_value` (implementer's): the default is
    now a lock. The new `test_bare_object_sentinel_default_is_cacheable` pins the sentinel
    behaviour (`executed`, then `cached`).
  * `verify_recheck2_keys.py::test_uncacheable_results_accumulate_in_a_persistent_store`
    (verifier's): `lockish = object()` → `threading.Lock()`. The name shows the intent was
    a lock-like value; the assertion (4 records) is unchanged. This is the one verifier
    body edit beyond schema literals, flagged here for the verifier.
* No assertion or tolerance was loosened.

**Still not covered (added).**
* A capsule export in a form the check does not recognise: nested deeper than a dict or a
  class in the namespace, or made on demand by a function.
* An orphaned extension binary with an untagged `.so` or `.pyd` suffix.
* Both are then keyed by binary only, or not at all.
* The bare imported-global form of "functions of another module: code only" (O-R10-d,
  Python route).

**Decision notes (for the maintainer; local-only files not edited).**
* Key schema `/11`: every `/10` record re-runs once.
* Unreached, non-exporting project extensions are keyed by binary only. This is sound:
  nothing the node reaches can call them except through a call-time import, which was
  already documented as not covered. **[Corrected after round 11: this is not sound.
  Reached compiled code can run an unreached extension's code, or use a value taken from
  its namespace, through a callback or a value that extension stored in a C static of the
  reached one at start-up (R11-1). graph.md now says so and lists it under "Known
  limitations".]**
* Capsule exporters are keyed in full, conservatively. A logger in an *unreached* Cython
  module that has `__pyx_capi__` or `__pyx_vtable__` therefore still makes nodes reaching
  project compiled code uncacheable, with a named reason.
* A process node in a parent holding an orphaned extension image fails rather than run:
  the child cannot reproduce that image.

**Both interpreters.**
* On uv's CPython 3.13.18 (the verifier's interpreter), run with
  `PYTHONPATH=python:.venv/lib/python3.13/site-packages`: `verify_model_r10_keys.py`,
  `test_graph_fix10.py`, `test_graph_fix9.py` and `test_graph_fix8.py` gave 60 passed and
  1 skipped. The skip is the verifier's by-design control skip.
* The gate below ran on the worktree's pyenv CPython 3.13.7.

**Gate.** `bash scripts/check.sh` (under the host's shared CPU-job limit) ran on the committed tree;
this report section was added afterwards. Platform: macOS arm64, worktree `.venv` (pyenv
CPython 3.13.7). Result: **exit code 0**, "All checks passed."
* cargo fmt and clippy: clean.
* cargo test: 92 passed, 0 failed, 8 ignored.
* ruff: "All checks passed!".
* pytest: "1040 passed, 1 skipped, 3 xfailed". The 3 xfails are the ones kept before (the R9-5
  marker's condition is false on 3.13.7); the skip is the verifier's by-design control.
* cargo deny: "advisories ok, bans ok, licenses ok, sources ok".
* Licence audit: 153 packages (149 pass, 2 needs-review, 2 not-installed).
* Notices: up to date.
* pip-audit: "No known vulnerabilities found".

A first gate run failed exactly the two `object()` stand-in tests listed under test edits.
The run quoted above is the second one.

## Round-11 re-check (fix round 10)

Reviewer: independent verification agent (not the implementer). Branch `verify/model-r11`,
based on `feat/model-graph` at `c08352d` (fix round 10, key schema `/11`), compared against
`fc24039` (round 9) and `34215de` (round 8). Date 2026-12-10. No implementation file is
changed in this round. New suite: `tests/verify_model_r11_keys.py` (helpers
`tests/_verify_model_r11_helpers.py`).

### Expectations (written and committed before any check was run)

The rule is the same as in rounds 5 to 10.
* A route that serves, without an error, a result that the code now loaded would not produce
  is a **defect** (a *stale result*), unless graph.md lists the route under "Still not
  covered".
* A route that makes a node uncacheable or re-run is **safe**. It is still *over-keying*
  when it plausibly makes caching useless for ordinary code.
* A route that makes a node **fail** is a defect of its own kind (*failure*). A failure whose
  message names the wrong cause is a minor *failure* defect.
* "Edited" means a project `.py` file rewritten with value 1.0, then 2.0. "Rebuilt" means a
  binary at a new inode. Two fresh processes share a `ResultStore`. A check passes on
  `executed 2.0` or uncacheable, and fails on `cached 1.0`.
* Every defect gets a strict xfail (`strict=True, raises=AssertionError`) with a minimal
  reproducer. Whether it is new is decided by running the reproducer against `git archive`
  copies of `fc24039` and `34215de` (same `_core`).

**A: soundness of "by binary only" (unreached, non-exporting project extensions).**
The fix-round-10 note says this is sound because "nothing the node reaches can call them
except through a call-time import". By reading, that is false whenever a reached extension
holds a reference to an unreached one's code outside every namespace.
* **A1, hypothesis (stale).** A reached extension `R` keeps a callback in a C static
  (`register(f)`, Cython `cdef object _cb`). An unreached extension `U` registers its own
  compiled function `U.cb` at import. `U.cb` reads `U`'s namespace global: (i) `h`, a function
  of a project helper (`from helper import h`), or (ii) `GAIN`, a float of a project helper.
  The helper is then edited. `U`'s binary is keyed; its namespace is not. Expected **cached
  1.0 (stale)** at `c08352d`, and **re-run** at `fc24039`, which read every loaded namespace.
  If confirmed, this is a defect, not a documented route. graph.md says that data reached
  "through the namespace of a loaded project extension module" is covered. Only a *Python*
  callable handed over at run time is listed as not covered.
* **A2, hypothesis (stale).** `U`'s initialisation copies its global `GAIN` into `R`'s C
  static (`R.set_gain(GAIN)`). graph.md's remedy for start-up copies is "keep such values as
  module globals (they are keyed by value)". `U` does keep `GAIN`, but `U` is not read.
  Expected stale; it is judged together with A1.
* **A3, controls (expected pass).** `U` monkeypatches a reached `R`'s attribute (`R.K =
  helper.GAIN`; `R.fn = U.cb`). `U` appends `U.cb` to a list in a project Python module that
  the node's code reads. Each must re-run, because `R`'s namespace or the node's globals key
  the value.
* **A4, by reading and probe.** Capsule exports in unrecognised forms (a list of capsules, a
  capsule placed in another module's namespace). graph.md lists "a form not recognised
  above", so these are **documented**. The probe only confirms that the exporter is keyed by
  binary. `ctypes` pointers into an unreached extension held by the node or by `R`: expected
  **uncacheable** (C types have no canonical form). `atexit`, import hooks, audit hooks and
  process-global library state (`np.seterr`, the `decimal` context, the FP rounding mode):
  judged by reading.

**B: R10-1 (the process child loads the parent's extensions).**
* **B1.** An extension loaded in the parent from a file path that is not on `sys.path`.
  Expected: the child loads it from the file, and the node runs.
* **B2, hypothesis.** Name collision. The parent loaded `e` from directory 1 by file. A
  *different* `e` is importable by name from `sys.path` in the child. The child imports the
  wrong one by name. Its identity differs, and the node fails with "was the source edited
  after the engine imported it?", which names the wrong cause. Expected **minor failure
  defect** (fail-safe, misleading). Pass if the message names the extension.
* **B3, hypothesis.** An orphaned extension image in the parent (R10-4 layout) and a process
  node reaching project code. graph.md says the node fails. Expected: it fails with the same
  "source edited" message, which does not say "orphaned image". **Minor failure defect.**
* **B4, observation probe.** The child loads extensions in name order, not in the parent's
  import order. With two unreached extensions that register into `R` (last wins), a thread
  run and a process run under one key may differ.

**C: R10-2 canonical forms.**
* **C1.** A `pathlib.Path` subclass: expected uncacheable (exact types only). That is
  over-keying, as an observation. For `PureWindowsPath` on POSIX: canonical, and two equal
  paths give one key. `WindowsPath` cannot be instantiated on POSIX.
* **C2.** For `re.Pattern`, a `str` pattern and a `bytes` pattern with the same text give
  different keys, and so do different flags. Equal patterns give one key.
* **C3, hypothesis (stale).** Sentinel identity. Every bare `object()` has the same
  canonical form, so *aliasing* is lost. For `_A = object(); _B = object()` edited to `_B =
  _A`, with `run` returning `1.0 if _B is _A else 2.0`, the key is equal and the result is
  expected **stale**. At `fc24039` a sentinel was uncacheable (safe), so this would be new
  in fix round 10. Aliasing of mutable values (lists) is the pre-existing general form, and
  is checked as an observation. Cross-process stability of one sentinel: expected cached
  (no miss).

**D: R10-3, functions through containers below a reached namespace.** `r10x.X = {"a":
Run(t)}`, a callable instance whose state `t` holds `h` (`h` calls `g`, and `g` is edited).
Shapes: a nested list/tuple; a self-referencing list (a cycle); a `frozenset`; a
`MappingProxyType`; a project class whose class attribute is a dict holding `h`; a closure
over `h` inside a list; a `deque`. Expected: **re-run** in every shape. A deep-reached `h` of
an *installed* package keeps its origin key (no over-keying): expected cached on a second
run.

**E: R10-4 image id and the orphan list.**
* **E1 (macOS).** The same source linked twice (new inode) gives an equal `LC_UUID`. A
  changed source gives a different one. `-Wl,-no_uuid` gives no id, so an orphaned image makes
  the node uncacheable (named reason).
* **E2 (Linux, offline `gcc:14` image).** `gcc:14` links without a GNU build-id by default
  (memory note). Without one, the id cannot be read (uncacheable, fail-safe). With
  `-Wl,--build-id` the id is content-derived: equal for equal input, different for changed
  input. So "the linker derives it from the content" holds only for default-on distributions,
  and the fall-back is fail-safe.
* **E3, hypothesis (stale).** An orphaned capsule exporter is keyed by image id only, while
  the same exporter still in `sys.modules` is keyed in full. Its namespace global (a helper
  value its capsule function reads) is then not keyed. Expected **stale**, minor (rare
  layout). The control (not orphaned) is expected to re-run.
* **E4, hypothesis.** The orphan cache stamp `(image count, len(sys.modules), sum of module
  ids)` can collide when a removed module object is freed and another module takes its
  address. That is a stale orphan list in process. If it reproduces deterministically across
  fresh processes, it is a **stale** defect (minor). Otherwise it is an observation.

**F: the `runtime_state` rule.** For a logger, a `threading.Lock`, `random.Random`, numpy
`default_rng()`, `os.environ` and a `singledispatch` function, (i) in a reached extension's
namespace and (ii) as a global read by `run`:
* the reason names the type and a name;
* adding exactly that name to `runtime_state` makes the node cacheable (`executed`, then
  `cached`).

Pass if each suggested name is the one that works.

**G: the two edited tests.** Legitimate if:
* each test's intent (an uncanonicalisable default or value makes the node uncacheable, and
  uncacheable results accumulate) still holds with `threading.Lock()`;
* the assertion is unchanged;
* a mutant in which the lock *were* canonical would fail the test.

**H: cost.** Interleaved fresh processes, the variant order rotated, min of 9 calls per
process and min of 9 processes per variant per round. Variants `34215de`, `fc24039` and
`c08352d`, all with the same `_core`. Graphs:
* control;
* project (2 extensions);
* **my +10 large-namespace case**: 10 extra unrelated extensions, each with 200 globals (100
  functions, 100 data values).

Claim: r10/r8 is 1.02–1.11×, and r10 is far below r9 with many extensions. Pass if r10/r8 ≤
1.25 on the +10 case and the control is 0.95–1.05. The first-key overhead is reported.

**I: regression.**
* Every earlier verifier suite passes.
* The 3 old xfail marker blocks are byte-identical to `587729b`.
* `KEY_SCHEMA == …/11`, and `/5`–`/10` records are never served.
* The full gate runs on both interpreters: uv 3.13.18 (`.venv`) and pyenv 3.13.7 (a second
  environment outside the tree, through `UV_PROJECT_ENVIRONMENT`).

### Results

**Environment.**
* macOS 27.2 arm64 (APFS), Apple clang 21 with `ld-27106` (ld-prime).
* Interpreters:
  * this worktree's fresh `.venv` (`uv sync --all-extras --all-groups`): uv-managed CPython 3.13.18, with `math` built in;
  * pyenv CPython 3.13.7, with `math` a `.so`, in a second environment outside the tree (`UV_PROJECT_ENVIRONMENT=<scratch>/venv3137`, `UV_PYTHON=…/3.13.7/bin/python3.13`). The whole gate ran there.
* Old code (`fc24039`, `34215de` and earlier commits, for the bisection) ran from `git archive` copies on `PYTHONPATH`, with the same `_core.abi3.so` (MD5 `480ef4be…` in every copy). It never ran from another worktree.
* Linux checks used the existing `gcc:14` image, offline (`--network none`, `--rm`, one container named `af-r11-buildid`). No other container or image was touched.
* Every CPU-heavy command ran under the host's shared CPU-job limit.

**Suite.** `tests/verify_model_r11_keys.py` (helpers `tests/_verify_model_r11_helpers.py`): **28 passed, 13 xfailed** on 3.13.18, and the same on 3.13.7 (gate below). Every xfail is `strict=True, raises=AssertionError` and names its defect.

#### A: soundness of "by binary only"

`r11reg` is the extension the node reaches. It keeps a callback and a gain in C statics, and exports no capsule. `r11plug` is an unreached project extension. It takes `X` from the project helper `r11phelper` into its namespace (Cython's `from r11phelper import X`) and defines `cb()` (C), which reads `X` from that namespace. At import it registers itself in one of the ways below. The helper is then edited from 1.0 to 2.0, and the node is run again in a fresh process.

| Shape | `c08352d` | `fc24039` | `34215de` | Test |
|---|---|---|---|---|
| A1 `r11reg.register(cb)`; `X` a function `h` calling `g`; `g` edited | **`cached 1.0` (stale): R11-1** | `executed 2.0` | stale | `test_a_…[callback_function]` |
| A1 the same, `X` a float | **stale: R11-1** | re-run | stale | `[callback_float]` |
| A2 `r11reg.set_gain(X)` at start-up (the value is copied into `r11reg`'s C static); `X` a float kept as `r11plug`'s global | **stale: R11-1** | re-run | stale | `[startup_copy]` |
| A3 `r11reg.K = X` (monkeypatch of the reached module's attribute) | re-run (**pass**): `r11reg`'s namespace is keyed by value | re-run | stale | `[patch_attr]` |
| A3 `r11reg.fn = cb` (a compiled function of the unreached module, put in the reached one's namespace) | re-run (**pass**): reaching `cb` reaches `r11plug`, which is then keyed in full (fix point) | re-run | stale | `[patch_fn]` |
| A3 `r11registry.HANDLERS.append(cb)` (a Python list the node's code reads) | re-run (**pass**) | re-run | re-run | `[py_registry]` |

R11-1 is a **stale result**, new in fix round 10. Fix round 9 keyed every loaded namespace and re-ran.
* The fix-round-10 decision note says unreached extensions are sound "by binary only" because "nothing the node reaches can call them except through a call-time import". A1 refutes that: reached compiled code calls `r11plug.cb` through a callback that `r11plug` handed over at import, and `cb` reads `r11plug`'s namespace.
* graph.md lists only "a **Python** callable handed to it at run time" as not covered. Here the callable is compiled code of a loaded project extension, and the data it reads sits "in the namespace of a loaded project extension module", which graph.md says is covered.
* A2 contradicts graph.md's own advice for start-up copies ("keep such values as module globals (they are keyed by value)"). `r11plug` keeps `X` as a module global, but an unreached module's globals are not read.

Severity is minor to moderate: it needs a plugin or registration layout across two project extensions. That layout is ordinary in plugin-style Cython code (a registry `cdef object` in one module, `register(...)` calls in others).

Fix options for the implementer:
* (a) key unreached extensions' namespaces *tolerantly*: values by canonical form, and a value without one by its type name only. That keeps R10-2's relief (a logger or lock never makes unrelated nodes uncacheable) and closes R11-1. The digest is computed once per pass and shared across nodes, because `runtime_state` need not apply to it, which also bounds O-R10-b.
* (b) document A1 and A2 under "Still not covered" and correct the decision note.

A4, by reading and probe:
* **Capsules in unrecognised forms** (a list of capsules, a capsule put into another module's namespace, made on demand): documented ("a project extension that exports a capsule in a form not recognised above"). **Documented limitation.**
* **`ctypes`**: a `CDLL`, a function pointer, a `CFUNCTYPE` callback and a `c_double` held by a node or a reached namespace are all **uncacheable** (no canonical form; safe). A raw address `int` is keyed by value, so a re-run per process (safe). Libraries opened through ctypes are documented ("libraries an extension opens at run time … ctypes").
* **`atexit`, import hooks, audit and profile hooks**:
  * `atexit` handlers run after results are produced.
  * A `sys.meta_path` hook that rewrites a module changes the code objects the walk hashes, so it is seen.
  * A hook that changes what a later call-time import loads is the documented "imports inside function bodies".

  No route found.
* **Process-global library state set at import by any module** (`np.seterr`, the `decimal` context, the locale, `fesetround` in C): not keyed at any round, and no namespace shows it. This is run-time state, like `random.seed`. Not new; suggested as one more "Still not covered" bullet (observation O-R11-c).

#### B: R10-1, the child loads the parent's extensions

| Check | Result | Test |
|---|---|---|
| B1 the parent loaded `r11fe` by file from a directory not on `sys.path` | the child loads it from the file; `executed 1.0` (**pass**). At `fc24039` the node fails (R10-1) | `test_b1_…` |
| B2 the parent loaded `r11fe` by file, and a *different* `r11fe` is importable by name in the child | `failed`: "N: the implementation loaded in the node process differs from the one the cache key was computed for (was the source edited after the engine imported it?)". Fail-safe (never stale), but the message names the wrong cause and not `r11fe`: **R11-2** | `test_b2_…` |
| B3 an orphaned project extension image in the parent (R10-4 layout), process node | `failed`, as graph.md says, with the same "was the source edited" message. It does not name the orphaned image or `r9capb`: **R11-2** | `test_b3_…` |
| B4 import order: two unreached plugins `r11pa`/`r11pb` register into `r11reg` (last wins); the parent imports `r11pb, r11pa` | thread `executed 1.0` (the parent's last registration); **process `executed 2.0`** (the child loads in name order: `r11pa`, then `r11pb`). Observation **O-R11-a** | probe |
| the child cannot load an extension (implementer's `test_r10_1_…`) | `failed`, "could not load the project extension module 'r10gate'" (gate) | `test_graph_fix10.py` |

R11-2 is a minor **failure-message** defect. The fix: `load_project_extensions` checks that a module found by name has the parent's `__file__` (`realpath`), and otherwise loads from the file or fails naming the module. `_child_main` adds a specific message when the parent's identity has `orphan_images` (or the payload carries a flag).

O-R11-a: the payload is sorted by name (`_loaded_project_extensions`), not in the parent's import order. Side effects that depend on import order then differ between a thread run and a process run of the same node. Each executor has its own key (`executor` is in the class), so no cached record is shared. Still, the process result is not what the engine's process would compute. Suggest carrying `sys.modules` insertion order.

#### C: R10-2 canonical forms

| Check | Result | Test |
|---|---|---|
| `PureWindowsPath('a/b')` and `('a\\b')` | one key (equal paths); `PurePosixPath('/a')` and `PureWindowsPath('/a')` differ; `'//a'` and `'/a'` differ (POSIX keeps `//`) | `test_c1_…` |
| `Path` subclass (`class Sub(PurePosixPath)`) | uncacheable (exact classes only): safe, minor over-keying (O-R11-d) | `test_c1_…` |
| `WindowsPath` on POSIX | cannot be instantiated (`UnsupportedOperation`); nothing to key | `test_c1_…` |
| `re.compile('a+')` and `re.compile(b'a+')`, and `re.I`/`re.ASCII` flags | all distinct; equal patterns give one key | `test_c2_…` |
| collision of a tagged form with user data | none: dicts are tagged `{"dict": …}`, so `{"path": …}`/`{"sentinel": …}` cannot be produced by data | by reading |
| one sentinel across processes | `executed`, then `cached` (no miss) | `test_c3_one_sentinel_…` |
| **sentinel identity**: helper `r11sh.py` with `_A = object(); _B = _A`, edited to `_B = object()` (and the reverse); the node does `from r11sh import _A, _B` and returns `1.0 if _B is _A else 2.0` | **`cached 1.0` (stale): R11-3**. Both are `{"sentinel": "object"}`, so whether two globals share one sentinel, its only behaviour, is not keyed. At `fc24039` and `34215de` a bare `object()` was uncacheable (safe) | `test_c3_sentinel_identity_edited_reruns[*]` (2) |

R11-3 is a **stale result**, new in fix round 10, and minor. It needs code that compares sentinels from two globals, or a sentinel exported by one module and compared in another: `from a import _MISSING` versus a module's own `_MISSING = object()`, used with `is`. My first reproducer put both sentinels in the node module itself. There the module file digest catches the edit (`executed 2.0`), so a helper module is needed.

The general form, aliasing of mutable values (`B = A` versus `B = [..]`), is pre-existing for every key-by-value walk and is not documented (O-R11-b). It matters little for data. For a sentinel, identity is the whole value, so the canonical form claims more than it keys. Fix: tag a sentinel by first appearance within the walk (`{"sentinel": n}`, with `n` from a per-walk `id → index` map), which keys the aliasing relation deterministically. Or document it.

#### D: R10-3, functions through containers below a reached namespace

`r10x.X = {"a": Run(t, how)}`. `Run` is a callable instance whose state `t` holds `h` (which calls `g`), and `g` is edited.

| Shape of `t` | `c08352d` | `fc24039` / `34215de` |
|---|---|---|
| nested `[(h,)]`; a cycle `L = [h, L]`; `frozenset({h})`; `MappingProxyType({'k': h})`; a project class with class attribute `table = {'k': h}`; a closure over `h` in a list; `deque([h])` | re-run, all 7 (**pass**) | stale in 5 of 7 at `fc24039` (the class-attribute and closure shapes already re-ran there); stale in all 7 at `34215de` |
| `statistics.fmean` and `np.sqrt` below the namespace, nothing edited | `executed`, then `cached` (**pass**: stdlib and installed functions keep their origin key) | — |

On the way, `np.linalg.norm` in the same position made the node uncacheable. That led to R11-5 (section G).

#### E: R10-4, image ids and the orphan list

* **macOS.** `ld-27106` computes `LC_UUID` from the output's content: the same object or source linked to the same output name gives the same UUID, and a changed source gives a different one. The install name is part of the content (`-o x/m.so` and `-o y/m.so` differ). dyld 27.2 **refuses to load an image without `LC_UUID`** ("missing LC_UUID load command"), so the no-id branch cannot arise for a loaded image on macOS. My planned `-no_uuid` test was dropped for that reason.
* **Linux** (`gcc:14`, offline). With `-Wl,--build-id` the id is a SHA-1 of the content: `x/m.so` and `y/m.so` from one source give the same id, and a changed source gives a different one. gcc:14 links **without** a build-id by default. The image is then *not* uncacheable, contrary to the docs' "one whose id cannot be read makes the node uncacheable". `image_id_in_memory` falls back to `elf-text:` (R7-6): a digest of the mapped file's loadable segments, `.data` included (`double gain = 1.0` and `2.0` give different ids). That is sound, but graph.md's orphan paragraph should mention the fallback (doc nit).
* **E3, an orphaned capsule exporter's namespace.** `r11ocb` exports a capsule whose function reads `X` (from `r11ohelper`) out of its module namespace. `r11oca` imports the capsule. The driver does `del sys.modules['r11ocb']`. Not orphaned: re-run (**pass**: a capsule exporter is keyed in full). Orphaned: **`cached 1.0` (stale): R11-4**. An orphan is keyed by image id only, so its namespace and the libraries it links are not keyed. Stale at `fc24039` and `34215de` too (it is R10-4's layout, with the edit in Python instead of a rebuild). Minor (rare layout). Fix: remember every project extension module seen (the strong reference `_project_ext_cache` already holds keeps it alive), and key an orphan whose module object is still known in full. Or document it.
* **E4, the cache stamp** `(image count, len(sys.modules), sum of module ids)`. In process, with a multi-phase (PEP 489, Cython-3 style) capsule exporter, the stamp does collide when the removed module is collected and a new module object takes its address: the cached orphan list stays `[]` while the true list has the image. This is **not reachable** in the real flow. The orphan list is filled only inside `_project_extensions`, after `_loaded_project_extensions` has called `_is_project_extension` on every loaded project extension, and `_project_ext_cache` keeps a strong reference to each module, so its address is never reused. Observation O-R11-e: the stamp is safe by that incidental strong reference. A comment, or a stamp over the module objects themselves, would make it robust.

#### F: the documented `runtime_state` rule

Kinds: logger, `threading.Lock`, `random.Random`, numpy `default_rng`, `os.environ` and `singledispatch`. Each was held (i) in a reached extension's namespace and (ii) as a node-module global read by `run`.

| Check | Result | Test |
|---|---|---|
| the reason names the type and ends "add '<name>' to the node's runtime_state)" | yes, all 12 | `test_f_…` (12) |
| the suggested name is the global's name, and declaring it gives `executed`, then `cached` | yes, all 12 (**pass**) | `test_f_…` |
| discoverability | on the compiled-code route a one-time `CacheWarning` carries the reason (round 10, E). On the Python-only route there is no warning by design: the reason is only in `ResultRecord.uncacheable`, `status()` and `explain` | by reading |

Real Cython (`uv run --with cython`): a module with a `cdef class` that has a `cdef` method gets `__pyx_vtable__` and therefore counts as a **capsule exporter** (keyed in full) even without a `.pxd`. A plain module and a `cdef class` with only `def` methods do not. So the documented case of "a logger in an unreached capsule exporter makes every project-extension node uncacheable" covers any ordinary Cython module with a `cdef`-method class and `log = logging.getLogger(__name__)`. That is documented, but it is common (O-R11-f).

#### G: the two edited tests, and a pre-existing over-keying found on the way

* `test_graph_key3.py::test_uncacheable_default_value`: the default changed from `object()` to `threading.Lock()`.
* `verify_recheck2_keys.py::test_uncacheable_results_accumulate_in_a_persistent_store`: `lockish = object()` became `threading.Lock()`.

Both edits are **legitimate**:
* The intent of each test is "a value without a canonical form makes the node uncacheable", plus "uncacheable records accumulate" for the second. The name `lockish` shows the second author meant a lock-like value.
* `object()` now has a canonical form, by design.
* The assertions are unchanged (`implementation_identity(U)["uncacheable"]` with two `executed` outcomes; 4 record files).
* Mutation reasoning: if the lock *were* canonical, the first test's `["uncacheable"]` lookup fails and the second finds 1 file, not 4. Both still discriminate.
* The new `test_bare_object_sentinel_default_is_cacheable` pins the new behaviour.
* Every other test change in `3be4b56..c08352d` is a schema literal `/10` → `/11` or the four removed R10 markers. The bodies of `verify_model_r10_keys.py` are unchanged (diff: 39 deleted marker lines, no additions).

**R11-5 (pre-existing, over-keying, major for AeroForge's own use).** Most public numpy functions are `numpy._ArrayFunctionDispatcher` objects (numpy 2.5.5): `np.sum`, `np.mean`, `np.interp`, `np.linspace`, `np.dot`, `np.concatenate`, `np.where`, `np.clip`, `np.cumsum`, `np.trapezoid`, `np.linalg.norm`. They have no canonical form ("cannot canonicalise a numpy._ArrayFunctionDispatcher"), so **every node whose code calls one is uncacheable**. Ufuncs (`np.sqrt`), C builtins (`np.zeros`, `np.array`) and `scipy` functions (`quad`, `solve_ivp`, `interp1d`) are fine.

Bisected on `node.py` history with `np.sum` in `run`:
* `018bebc` (key `/3`): `executed, cached`;
* `02fba75` (fix round 1, "hash every … referenced global by value") onward, through `c08352d`: `executed, executed`.

No earlier report mentions it. #18 ships no analysis node, so nothing in this PR is wrong *today*. But every numeric node of the dependent PRs (aero, performance, estimation) will run uncached, and the cache is the graph's main feature. It is fail-safe: never stale.

Fix, small. An `_ArrayFunctionDispatcher` is an installed C type whose behaviour is fixed by numpy's distribution. Key it by its type's origin and the `__module__.__qualname__` of its `_implementation`, which numpy's `RECORD` covers. Recursing into `_implementation` is not enough: its defaults hold `np._NoValue` (`numpy._globals._NoValueType`), which has no canonical form either (probe: `_canon(np.sum._implementation)` raises). An installed function's defaults are part of its distribution, so they need not be walked when the origin is keyed.

Test: `test_g_node_calling_a_numpy_dispatcher_is_cacheable[sum, mean, interp, linspace, dot]` (strict xfail).

#### H: cost

Method: interleaved fresh processes. The variant order is rotated per process. Each process takes the min of 9 `compute_inputs` calls on a 32-node graph, and each variant the min of 9 processes per round; there are 3 rounds. The variants are `34215de` (r8), `fc24039` (r9) and `c08352d` (r10), all with the same `_core` (MD5 equal). Load average was 7.0–9.5. "First" is the import of the node module, which creates the 32 classes, the first one computing the first key. Ratios are of steady-state mins.

| Graph | r10 / r8 | r10 / r9 | r9 / r8 | steady r8 / r9 / r10 (ms) | first r8 / r9 / r10 (ms) |
|---|---|---|---|---|---|
| control (no compiled reference) | 0.99–1.01 | 0.99–1.01 | 0.99–1.01 | 8.0–8.2 / 7.9–8.2 / 7.9–8.1 | 110–124 / 110–127 / 113–120 |
| 2 project extensions (node reaches `r11s`; `r11t` loaded) | 1.03–1.04 | 0.99–1.01 | 1.03–1.04 | 8.1–8.3 / 8.3–8.6 / 8.3–8.5 | 108–121 / 116–127 / 114–125 |
| **+10 large extensions, unreached, not exporting** (each 207 globals: 100 Python functions, 100 lists of 20 floats, 7 floats) | **1.12–1.16** | **0.023–0.026** | **44–49** | 8.2–8.8 / 387–400 / 9.3–10.2 | 115–138 / 528–539 / 133–141 |
| **+10 large extensions that export a capsule** (same namespaces, plus a `_C_API` capsule, as a Cython module with a `cdef`-method class has `__pyx_vtable__`) | **49–50** | 0.99–1.05 | 48–50 | 8.0–8.1 / 379–403 / 392–406 | 111–122 / 513–543 / 514–544 |

* The claim holds, inside the pass window set beforehand: r10/r8 is 1.12–1.16 (≤ 1.25) for the large unreached case, and the control is at 0.99–1.01. With large namespaces, round 9 was 44–49× round 8 (my case is larger than round 10's 61-global one, which gave 7×). Round 10 removes that for unreached, non-exporting extensions. The first key costs +15 to 20 ms with 12 extensions loaded (binary identities and the image listing).
* **O-R11-g (cost, not covered by the claim):** extensions keyed in full (reached, or exporting a capsule) still cost what round 9 did: **~50× round 8** in my capsule case, about 12 ms per node per pass. Each node walks every such namespace again. The walk is not shared across the nodes of a pass, and round 10 changed nothing there. With real Cython, *any* module holding a `cdef`-method class counts (F above). A Cython-heavy project with large module namespaces would see `status()` and `compute_inputs` in the hundreds of milliseconds to seconds. That is acceptable for batch runs, and noticeable for an interactive UI. graph.md quotes only the cheaper cases. Suggest stating this case and sharing each namespace digest across the nodes of a pass (keyed by the `runtime_state` names the namespace holds), as round 10 suggested.

#### I: regression and test integrity

* The 3 old xfail marker blocks are **byte-identical** to `587729b`: AST source segments of the decorators and the whole functions in `verify_model_r5_keys.py`, `verify_model_r6_keys.py` and `verify_recheck2_keys.py`.
* `verify_model_r10_keys.py` (`3be4b56` → `c08352d`): only the 4 strict-xfail decorators were removed (39 lines), and no body changed. The 14 cases pass in the gate on both interpreters.
* `KEY_SCHEMA == "aeroforge.graph.key/11"`. `test_graph_fix4d.py::test_key_schema_is_v11_and_older_records_are_never_served[/5…/10]` passes. The `/10` → `/11` literal edits are exactly those listed, in `test_graph_key3`, `test_graph_fix4`, `verify_model_r5_outputs`, `verify_model_r6_keys`, `verify_model_r8_keys` and `verify_recheck2_keys`.
* Every earlier verifier suite (`verify_*`) passes in both gates.

### Defects

| ID | Severity | Kind | New? | Location | Defect | Recommended fix | Reproducer (strict xfail) |
|---|---|---|---|---|---|---|---|
| R11-1 | **moderate** (plugin and registration layouts across project extensions: a registry in a C static of one module, `register(...)` or a start-up `set_*(GLOBAL)` in another) | **stale result** | **new in fix round 10** (`fc24039` re-ran; `34215de` was stale too) | `_project_extensions`: "by binary only" for unreached, non-exporting extensions | Reached compiled code calls an unreached extension's compiled callback held in a C static (or uses a value that extension copied into it at start-up). The callback reads that extension's namespace, which is not keyed. Editing the helper it took `X` from serves `cached 1.0`. This contradicts the fix-round-10 soundness note and graph.md's "keep such values as module globals (they are keyed by value)" | Key unreached extensions' namespaces tolerantly (canonical forms, a type tag for values without one), once per pass and shared across nodes. Or document A1 and A2 in "Still not covered" and correct the soundness note | `verify_model_r11_keys.py::test_a_…[callback_function, callback_float, startup_copy]` (3) |
| R11-2 | minor | **failure** (message; fail-safe) | new with R10-1's loader | `load_project_extensions`, `_child_main` | A child that imports a *different* module of the same name (by name, before the file), or a parent holding an orphaned image, fails with "was the source edited after the engine imported it?". The message names neither the extension nor the orphan | Check the `realpath` of `__file__` of a module found by name against the parent's, then load from the file or fail naming it. Give orphans their own message | `::test_b2_…`, `::test_b3_…` (2) |
| R11-3 | minor (cross-module sentinel identity) | **stale result** | **new in fix round 10** (a sentinel was uncacheable before) | `_canon`: `t is object` → `{"sentinel": "object"}` | Every bare `object()` has one canonical form. Whether two globals share a sentinel, its only behaviour, is not keyed. `_B = _A` ↔ `_B = object()` in a helper serves the old result | Tag by first appearance within the walk (`{"sentinel": n}`, a per-walk `id → n` map), or document | `::test_c3_sentinel_identity_edited_reruns[*]` (2) |
| R11-4 | minor (an orphaned capsule exporter; rare) | **stale result** | residue of R10-4 (stale at `fc24039` and `34215de`) | `_orphan_project_images` keys an orphan by image id only | An orphaned capsule exporter whose exported function reads its module namespace is keyed without that namespace (and without its linked libraries), while the same module in `sys.modules` is keyed in full. Editing the helper serves the old result | Key orphans whose module object is still known (`_project_ext_cache` holds it) in full, or document it | `::test_e3_…[orphaned]` (1) |
| R11-5 | **major for the dependent PRs** (every numeric node calling `np.sum`, `np.mean`, `np.interp`, `np.linspace`, `np.dot`, …) | **over-keying** (uncacheable; fail-safe) | **pre-existing** since `02fba75` (fix round 1); never reported | `_canon` has no form for `numpy._ArrayFunctionDispatcher` | Most public numpy functions are dispatcher objects, so any node whose code calls one is uncacheable | Key a dispatcher by origin and the qualname of its `_implementation` (installed; its `_NoValue` defaults need not be walked) | `::test_g_node_calling_a_numpy_dispatcher_is_cacheable[*]` (5) |

Observations (not defects):
* **O-R11-a.** The child loads the parent's extensions in name order, not import order. Import-order-dependent registration then gives a process node a different result from the parent's thread run (probe: 1.0 vs 2.0). Each executor has its own key, so nothing is served across them.
* **O-R11-b.** Key-by-value ignores aliasing (`B = A` versus an equal copy) for every mutable value. This is pre-existing and undocumented, and matters only for identity-based code (R11-3 is the sharp case).
* **O-R11-c.** Process-global library state set at import (`np.seterr`, `decimal` context, locale, FP rounding mode) is not keyed at any round. Suggest a "Still not covered" bullet.
* **O-R11-d.** `pathlib` subclasses are uncacheable (exact classes only). This is safe.
* **O-R11-e.** The orphan-list stamp `(count, len, sum of ids)` collides in process after address reuse (probe with a multi-phase module). It is unreachable in the real flow only because `_project_ext_cache` keeps every seen project extension module alive.
* **O-R11-f.** With real Cython, a `cdef`-method class makes a module a capsule exporter (`__pyx_vtable__`), so R10-2's relief does not apply to such modules: a logger there still makes every project-extension node uncacheable (documented).
* **O-R11-g.** Cost of extensions keyed in full: ~50× round 8 with 10 large capsule-exporting namespaces (H).
* **O-R11-h (docs).** graph.md says an orphan "whose id cannot be read makes the node uncacheable". In fact macOS refuses images without `LC_UUID`, and on Linux an image without a build-id gets the mapped-file digest (`elf-text:`, `.data` included). Both are sound. The text should say so.

### Docs: graph.md claims

| Claim | Verdict |
|---|---|
| Three tiers: in full (reached or exporting), by binary, by image id | Implemented as described. The soundness of "by binary" is **false** for callbacks or start-up copies into C statics of a reached extension (R11-1) |
| Capsule exporters detected in the namespace, a dict, a class or `__getattr__` | True; real Cython `__pyx_vtable__` and `__pyx_capi__` are seen. Unrecognised forms are documented |
| R10-1: the child loads the parent's extensions, by name or file; failure names the module | True for a missing module (gate) and for a file-only module (B1). With a same-name module, or an orphan, it fails with a misleading message (R11-2) |
| R10-2: canonical paths, patterns and sentinels | True for value and type distinctions (C1, C2); **sentinel identity is not keyed** (R11-3) |
| R10-3: functions in containers below a namespace keyed with their globals | True: 7 container shapes re-run (D) |
| R10-4: image id derived from content (`LC_UUID`, build-id) | True on macOS ld-prime and GNU ld (`--build-id`). The no-id branch differs from the text (O-R11-h). An orphan's namespace is not keyed (R11-4) |
| "Declare in `runtime_state`" for loggers, locks, RNGs, `os.environ` and `singledispatch` | True and discoverable: the suggested name is the one that works, for all 6 kinds on both routes (F) |
| Cost table (1.02–1.11×) | True for unreached extensions (1.12–1.16× in my larger case); not stated for fully keyed extensions, which are ~50× (O-R11-g) |

### Recommendation

**Statuses.** `model` and `project`: unchanged from the table above. `graph`: stays **implemented**.

**Test edits.** Both `object()` → `threading.Lock()` swaps are legitimate. The intent and the assertions are unchanged, a canonical lock would still fail both tests, and the sentinel behaviour is pinned by a new test.

**PR #18: not merge-ready under this report's rule.** Fix round 10 does what it claims:
* the 14 R10 reproducers pass on both interpreters;
* the R10-2 over-keying is gone for unreached extensions;
* the round-9 cost blow-up is gone for them;
* the process child loads the parent's extensions.

Three **stale** routes remain, none documented:
* **R11-1** (moderate, new in fix round 10): an unreached extension's namespace reached through a C-static callback or start-up copy.
* **R11-3** (minor, new): sentinel identity.
* **R11-4** (minor, residue of R10-4): an orphaned capsule exporter's namespace.

All three need unusual layouts. R11-1 is the only one that ordinary plugin-style Cython code can hit. Each closes in a few lines, or by a "Still not covered" entry plus a corrected soundness note.

**R11-5** is fail-safe but matters most in practice: with it, the dependent PRs' numeric nodes are never cached. It has been present since fix round 1.

Fail-safe defects that could be tracked after the merge: **R11-2** (message only) and **R11-5** (uncacheable, never stale). R11-5 should, however, be fixed before the analysis PRs rely on caching. If the maintainer accepts R11-1, R11-3 and R11-4 as documented limitations (graph.md entries and a corrected soundness note), #18 can merge with no further code change. Otherwise, one short fix round: a tolerant namespace digest (R11-1), a per-walk sentinel index (R11-3), keying known orphan modules in full (R11-4) and a dispatcher form (R11-5).

### Gate

`bash scripts/check.sh` (under the host's shared CPU-job limit) on this branch at `406a960` (all round-11 tests; the next commit changes only this report). macOS arm64. Both runs: **exit code 0**, "All checks passed." Copied from the output:

| | uv CPython 3.13.18 (`.venv`) | pyenv CPython 3.13.7 (`UV_PROJECT_ENVIRONMENT` outside the tree; `math` a `.so`) |
|---|---|---|
| cargo fmt, clippy | clean (clippy prints the existing `unused dependency aeroforge-core` warning; not an error) | same |
| cargo test | 92 passed, 0 failed, 8 ignored | 92 passed, 0 failed, 8 ignored |
| ruff | "All checks passed!" | same |
| pytest | **"1067 passed, 1 skipped, 17 xfailed in 174.80s"** | **"1068 passed, 1 skipped, 16 xfailed in 190.13s"** |
| cargo deny | "advisories ok, bans ok, licenses ok, sources ok" | same |
| licence audit | 153 packages (149 pass, 2 needs-review, 2 not-installed) | same |
| notices | "THIRD_PARTY_NOTICES.md is up to date (69 crates, 17 Python packages)." | same |
| pip-audit | "No known vulnerabilities found" | same |

The xfails:
* on 3.13.18, the 3 old ones, R9-5's interpreter marker (true on 3.13.18), and this round's 13 (R11-1 ×3, R11-2 ×2, R11-3 ×2, R11-4 ×1, R11-5 ×5);
* on 3.13.7, the R9-5 marker's condition is false and that test passes: 16.

The skip is the round-10 verifier's by-design R10-1 control.

## Implementer resolution of round 11 (docs only, before the merge of #18)

Implementer: fix agent. Base: `verify/model-r11` at `6fa4864`, merged into
`feat/model-graph`. Maintainer decision: #18 merges with R11-1 to R11-5 documented as
known limitations, and the code fixes follow in a separate PR (`feat/graph-keying-r11`).
**This commit changes no code.** The 13 strict xfails of `verify_model_r11_keys.py` stay as
they are.

**graph.md.**
* New section "Known limitations of the cache key (round 11)". It has one entry each for
  R11-1, R11-3 and R11-4 (stale) and for R11-2 and R11-5 (fail-safe). Each entry gives:
  * the exact layout that triggers it;
  * whether it is stale or fail-safe;
  * the reproducer;
  * the workaround;
  * a pointer to the follow-up issue.
* Two details from writing these entries:
  * R11-5: the uncacheable reason suggests adding `np` to `runtime_state`. That would
    remove numpy from the key, so a numpy upgrade would no longer re-run the node. The
    entry warns against it.
  * The method forms `a.sum()`, `a.dot(b)` and `np.add.reduce(a)` were checked to be
    cacheable on this tree.
* Corrections to existing graph.md text:
  * The "by binary only" bullet no longer says it is sound (R11-1).
  * The C-statics bullet no longer says "keep such values as module globals (they are keyed
    by value)" without qualification. That helps only when the extension is keyed in full,
    and a start-up copy into another extension is not seen (R11-1).
  * The orphan bullet now describes the no-id branch correctly (O-R11-h) and says that the
    orphan's namespace is not keyed (R11-4).
  * The sentinel sentence now says sharing is not keyed (R11-3, O-R11-b).
  * The process-node paragraph now covers the misleading message (R11-2) and the loading
    order (O-R11-a).
  * The cost section now states the ~50× of fully keyed, capsule-exporting namespaces
    (O-R11-g).
* New "Still not covered" bullet: process-global library state set at import (O-R11-c).
  The path sentence now says that `pathlib` subclasses are uncacheable (O-R11-d).

**This report.** Three overclaims in the fix-round-10 section are corrected in place, each
marked "[Corrected after round 11: …]":
* the soundness note on "by binary only";
* the sentinel form;
* the unreadable-image-id branch.

**Gate.** See the PR #18 description, "Round 11 (docs only)".

