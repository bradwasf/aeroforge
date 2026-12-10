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
regeneration, and the docs commit. Threat model for approvals: DECISIONS **D-019**.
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
| M5 | **fixed within D-019** | Approvals are valid only with a matching `revision_approved` entry (carrying the full record) in the verified log; hand-written, copied or edited files raise `ApprovalIntegrityError`. `log_event()` refuses store-reserved events. Agent context is latched (env clearing, module flag and reload no longer leave it). Refusals are logged. Out of scope and documented: code running as the owner (can reset the private latch, rebuild the unkeyed chain). Deployment with a separate OS user is documented in `docs/modules/graph.md`. | former xfail; `test_hand_written_approval_…`, `test_edited_approval_record_…`, `test_pre_d019_approval_entries_still_verify`, `test_refused_approvals_are_recorded`, `test_reserved_events_cannot_be_forged_…`; `test_agent_context_is_not_irreversible_in_process` (updated, see below) |
| M3 residual | **fixed** | `BaseModel` inputs are dumped and re-validated through their own class (`"80 kg"` → 80.0; invalid values are rejected). | former xfail; `test_model_construct_instance_is_revalidated_or_rejected` |
| m3 | **mitigated, documented** | Every revision file needs a `revision_created` event (or adoption by a reseal), so truncation with a `log.head` rewrite, or deleting both files, is detected whenever it removes such an event. Still undetected: dropping trailing non-revision events with a head rewrite; deleting the log of a project without revisions; any rebuild of the unkeyed chain by code running as the owner (out of scope, D-019). | `test_log_tail_truncation_detected_unless_head_also_rewritten` (updated) |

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
verified**. `aeroforge.project`: M5 is closed within the D-019 threat model, and the log is
crash-consistent and fails closed. Approvals may be described as a boundary against
API, MCP and file-level actors, **not** against code running as the owner. The Windows
`msvcrt` lock path has not been tested (no Windows runner).
