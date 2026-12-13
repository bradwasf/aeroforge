# Module: `aeroforge.io` — geometry import and export

Status: **implemented** (implementer's tests pass; independent verification has not been done yet).
Measured results: `validation/reports/geometry-import.md`. Sources: [AVL-DOC], [AVL-SRC],
[OPENVSP-3.51], [XFLR5], [CPACS], [TIGL], [GLTF2], [LOC-STL], [OBJ-SPEC] (see `SOURCES.md`).

## Two tiers

| Tier | Formats | Result |
|---|---|---|
| **1 — parametric** | OpenVSP `.vsp3`, AVL `.avl` (+ `.mass`), XFLR5 plane `.xml`, CPACS 3.x `.xml` | A canonical `Aircraft` (wings, bodies, control surfaces, airfoils, reference values, mass items). Full analysis capability. |
| **2 — reference** | STEP, IGES (OCP, from the optional `cad` component or, in a checkout, the `cad` extra; without it, `CadImportUnavailableError` offers the install and nothing downloads on its own), STL (ASCII and binary), OBJ, glTF 2.0 (`.gltf`, `.glb`) | `geometry.reference_geometry[<id>]` attached to a model, plus a triangle mesh. Used for the 3-D view, wetted area, volume and inertia of closed solids (with watertightness checks), and overlay comparison. **Never** converted into aerodynamic surfaces. |

Every import returns an `ImportResult`. It contains:

- `model`;
- `report`: every source item listed as **mapped**, **approximated**, **assumed**, **dropped** or **unsupported**, with a `file:line` or element reference;
- `report.units` and `report.frame`: the unit and axis conversion actually applied, and its basis (`declared`, `user`, `assumed` or `format_convention`);
- `report.provenance`: SHA-256, size, format and version, importer id, and every referenced file with its hash;
- `tier`, `reference_meshes` and `solver_hints`.

Nothing is dropped silently. The report is the place to look before trusting an import.

## Using it (no AI needed)

```python
from aeroforge.io import import_geometry, export_avl, export_vsp3, import_into_project

r = import_geometry("plane.vsp3", units="m")       # OpenVSP has no unit: units= is required
print(r.report.text())                              # mapped / approximated / … with locations
model = r.model

r = import_geometry("wing.avl")                     # units from trainer.mass (Lunit) if present
avl = export_avl(r.model, hints=r.solver_hints["avl"])   # same lattice settings back
vsp = export_vsp3(r.model, units="m")               # .vsp3 text + list of losses

r = import_geometry("part.stl", units="mm", mass=2.5, base_model=model)
props = r.solver_hints["reference_properties"]["part"]   # area, volume, inertia, watertight
```

`import_geometry(path, format=None, units=None, *, base_model, reference_id,
allow_outside_paths, limits, vehicle_class, name, control_kinds, deflection_limits_deg,
mass_file, mass_units, airfoil_files, frame, mass)`:

- `format` overrides detection. Detection uses the extension, then the content. For `.xml` it reads the root element: `Vsp_Geometry`, `explane` or `cpacs`. Binary glTF is detected by its magic number.
- Unknown keyword arguments raise `TypeError`. Bad input raises `GeometryImportError` (subclasses `UnsafeInputError` and `LimitExceededError`), never another exception.

**CLI** (`aeroforge import`, also `python -m aeroforge.io import`):

```
aeroforge import plane.vsp3 --units m -o plane.json --report plane.report.json
aeroforge import part.step --mass 2.5 --json
aeroforge import wing.avl --project ./myproject --message "baseline from AVL"
```

Exit status: 0 on success, 2 for usage errors, 3 for import errors (message on stderr). `-v` lists the mapped items too.

Limits: the command uses the same import limits as the service, from Settings → Advanced →
Imports of the AeroForge home (`aeroforge --home DIR import …`, else the default home): largest
mesh in triangles and in vertices, and the CAD read timeout (`aeroforge.service.settings.import_limits`
builds them for both). `--max-triangles N`, `--max-vertices N` and `--cad-timeout SECONDS` may
only lower them for one import; a value above the setting is refused (exit 2) before the file
is read, with a pointer to Settings. While the import settings cannot be used, a person gets the
default limits and a note on stderr, and an AI agent's process is refused (exit 3), as in the
service. The largest-upload setting bounds content sent to the service; the command reads the
file in place, like the service's own imports of a path, under the importers' fixed file-size
limits.

**Project use case** (`aeroforge.io.import_into_project(project, path, *, author, author_kind, message=None, attach_to_head=True, move_head=None, **options)`):

- Copies the file and every file it references byte-for-byte to `<project>/imports/<sha256>/`, keeping their relative layout. The hash is re-checked after the copy.
- Writes the import report as JSON next to the copies.
- Commits the model as a **draft** revision and logs a `geometry_imported` event.
- Tier 2 files are attached to the head model, and `reference_geometry.file` points to the stored copy.
- A human's import moves the head by default. An AI agent's import never does (`move_head=True` raises `PermissionDeniedError`), matching the service layer's rule. Approval stays a separate human action.
- On bad input nothing is stored and nothing is committed.

## Per-format feature matrix

Legend: ✔ mapped exactly · ≈ approximated (reported; where the entry states "differs by up to X m", that bound is tested against an oracle, otherwise no bound is claimed) · A assumed (reported) · ✗ not supported (reported) · — not in the format.

| Feature | OpenVSP `.vsp3` | AVL `.avl` | XFLR5 `.xml` | CPACS 3.x |
|---|---|---|---|---|
| Length unit | — (`units=` required) | `.mass` Lunit, else `units=` | ✔ `length_unit_to_meter` | ✔ SI by definition |
| Wing sections: LE, chord | ✔ | ✔ | ✔ | ✔ |
| Twist | ✔ about Twist_Location, absolute/relative; ≈ at a twisted dihedral break, pitched or yawed component (TE bound reported) | ✔ ANGLE + Ainc | ✔ about c/4, root twisted about (0, 0, 1) as in XFLR5; ≈ section plane at joints and twist jumps at foil switches (LE/TE bound measured on the canonical loft) | ✔ section/element rotations; ≈ non-canonical element plane (bound covers the TE and every profile point's distance from the canonical plane) |
| Dihedral, sweep | ✔ absolute and relative, Sweep_Location | ✔ (section LEs) | ✔ developed span, per-panel dihedral | ✔ positionings (chained) |
| Symmetry | ✔ x–z; ✗ other planes, axial | ✔ YDUPLICATE 0 and iYsym; ≈ other planes (two wings; the AVL control coupling between the halves is lost, reported) | ✔ symmetric wings, single and double fins; ≈ Tilt of a symmetric fin (in-plane chord rotation, TE bound reported) | ✔ x-z-plane; ✗ other planes |
| Component placement | ✔ XForm (T·Rx·Ry·Rz·Scale), parent attach (translation and rotation); ✗ UV attach, rotation origin | ✔ SCALE, TRANSLATE | ✔ Position, Tilt | ✔ transformations, parentUID (translation), absGlobal/absLocal |
| Airfoils | ✔ FourSeries, FiveDigit, FileAirfoil; ≈ SharpTE closure, CST (sampled at 161 points), single-precision files; ✗ other types (NACA 00tt substitute) | ✔ NACA 4/5, AIRFOIL, AFILE; A no keyword → NACA 00xx; ✗ x/c ranges | ✔ `.dat` foils by name; A NACA name fallback | ✔ point lists; ✗ cst2D, standardProfile (error) |
| Inverted sections (surface "up" opposite to canonical) | ✔ inverted copy | ✔ inverted copy | ✔ inverted copy (fins) | ✔ inverted copy |
| Control surfaces | ✔ SS_Control (u → η, chord fraction); A kind (from role), mirror, limits; ✗ LE controls | ✔ CONTROL (η, hinge, SgnDup → mirror, gain sign); A limits; ≈ varying hinge/gain; ✗ LE controls | ✗ not stored in the plane file (reported) | ✔ trailingEdgeDevices (η, xsi, hingeLineRotation limits with sign); ✔ component-segment η (converted exactly; borders agree with TiGL to 1.5e-16); A mirror |
| Bodies | ✔ Fuselage, Stack stations (ellipse, superellipse, rounded rectangle, point); ≈ spline skinning → linear | ≈ BFILE/BSEC → circular/elliptic stations; ✗ body without them | ≈ frames → ellipses | ✔ fuselages (bounding-box ellipses, deviation reported) |
| Reference values | ✔ VSPAERO Sref/bref/cref/Xcg | ✔ Sref, Cref, Bref, Xref | — | ✔ area, length, point; ≈ span from the main wing |
| Mass | — | ✔ `.mass` items (Lunit, Munit, multiplier/adder lines); A category | ✔ point masses; ≈ Volume_Mass → one item | — (not imported) |
| Solver settings | dropped: VSPAERO settings | kept in `solver_hints["avl"]` (vortex counts, CDp, Mach, symmetry, CLAF, CDCL, …) | dropped: panel counts | — |
| Other components | ✗ (pods, propellers, …: reported) | — | — | ✗ engines, systems, structure (reported) |
| Export | ✔ `export_vsp3` (losses listed) | ✔ `export_avl` (losses listed) | — | — |

| Feature | STL | OBJ | glTF / GLB | STEP / IGES |
|---|---|---|---|---|
| Geometry | ✔ ASCII and binary triangles | ✔ `v`/`f` (polygons fan-triangulated, negative indices, continuation lines) | ✔ TRIANGLES, STRIP, FAN; nodes (TRS and matrix) | ✔ B-rep sewn, then tessellated by OCP (deflection 1e-3 of the box diagonal, 0.35 rad); zero-area pole triangles removed |
| Units | `units=` required | `units=` required | ✔ metres (spec) | ✔ declared in the file, converted by OCP |
| Axes | A structural (or `frame="y_up"`) | A structural (or `frame="y_up"`) | ✔ +Y up → structural | A structural |
| Dropped or unsupported | — | `vt`/`vn`/groups/materials dropped; vertices used by no face dropped (reported); lines, curves and surfaces ✗ | materials, animations dropped; points/lines ✗; required extensions (Draco, meshopt) refused; accessors without a bufferView and sparse accessors refused; node graphs that are not disjoint trees refused | — |
| B-rep volume and area (OCP adaptive GProp with OCP's error estimate; never claimed exact; no volume while free edges remain) | — | — | — | ≈ (`solver_hints["cad"]`) |

## Units and frames

The canonical frame is the structural frame: x aft, y right, z up, in metres. Each importer
applies a recorded rotation `R` and a length factor:

| Format | Rotation to structural | Length |
|---|---|---|
| AVL | identity (AVL X downstream, Y right, Z up) [AVL-DOC] | Lunit (`.mass`) or `units=` |
| OpenVSP | identity (OpenVSP x aft, y right, z up) | `units=` (required) |
| XFLR5 | identity | `length_unit_to_meter` |
| CPACS | identity ([CPACS] "best practice" axes) | metres |
| glTF | rows `[[0,0,−1],[−1,0,0],[0,1,0]]`: x_s = −z_g, y_s = −x_g, z_s = y_g (det +1) [GLTF2 §3.4] | metres |
| STL, OBJ | identity (assumed), or the glTF rotation with `frame="y_up"` | `units=` (required) |
| STEP, IGES | identity (assumed) | file unit → metres (OCP) |

A unit is never guessed. A file without one and no `units=` fails with an error that names the
argument. A `units=` that contradicts the unit the file declares also fails.

## Safety

All inputs are untrusted:

- **Limits.** `Limits` caps file bytes (64 MiB text, 1 GiB binary), lines, line length, XML elements (5 M), XML depth (128), vertices (20 M), triangles produced by any reference format (1.5 M, about 1 GB end to end; checked while triangles are produced, `LimitExceededError` names `Limits.max_triangles`), surfaces, sections, airfoil points, referenced files, glTF nodes and depth, and the STEP/IGES read time (600 s). All of these can be configured.
- **XML** is parsed by expat with DTD and entity declarations refused. This blocks entity expansion ("billion laughs"), external entities (XXE) and external DTDs. A bare `<!DOCTYPE explane>`, as XFLR5 writes it, is accepted.
- **Referenced files** (AVL `AFILE`/`BFILE`/`.mass`, XFLR5 foils, glTF buffers) must resolve inside the imported file's directory, with symbolic links resolved. `..`, absolute paths, URLs (`http:`, `file:`), and NUL bytes are refused unless `allow_outside_paths=True`. URLs are always refused. The importers never use the network and execute nothing.
- **STEP/IGES** are read by OCP in a separate process (`python -I -m aeroforge.io._cad_worker`) under a time limit. OpenCASCADE crashed with SIGSEGV on a byte-corrupted STEP fixture during fuzzing; the crash now surfaces as a `GeometryImportError`.
- **Binary headers** are checked against the actual size before anything is allocated (STL triangle count, GLB chunk lengths, glTF accessor ranges and strides). Indices are range-checked.
- **glTF** JSON is type-checked member by member against the specification before use: integers must be JSON integers, indices must be in range, and `buffers[].byteLength` is required. An accessor's byte range is checked against the bufferView and the bytes actually present before any array is created. An accessor with no bufferView (all zeros by the spec) and sparse accessors are refused, so nothing is allocated from a declared count; a 700-byte GLB declaring 2e7 indices is refused in 2 ms with < 1 MB. Strip and fan triangles are expanded with NumPy. The node hierarchy must be disjoint trees (spec §3.5.4): cycles, shared children and nodes listed twice are refused, and each node is visited at most once.
- **glTF instancing** is also bounded by the bytes present: the triangles or vertices that node instancing produces are capped at max(`Limits.gltf_triangle_budget_floor` = 1 M, `Limits.max_gltf_triangles_per_byte` = 1.5 × bytes present), and above it a `LimitExceededError` names the field to raise. This limits amplification only; storage density varies from about 18 B per triangle (indexed float32/uint32) to 1 B (an UNSIGNED_BYTE triangle strip), so memory is bounded by `Limits.max_triangles` (each produced triangle costs about 0.3–0.5 KB end to end).
- **glTF JSON** with more than `Limits.max_gltf_json_values` (1 M) values, counted before parsing, is refused. Any non-finite node transform, transformed vertex or derived area, volume or inertia is refused. Normalized integer POSITION (KHR_mesh_quantization, not core glTF 2.0) is refused rather than read raw.
- **OBJ** is parsed as a stream into flat 8-byte arrays (reader peak about 2× the file size; 4× for 16 MB of `v 0 0 0`). Repeated consecutive corners count once, and faces that repeat a vertex keep each distinct triangle once (reported), so a face-heavy 4 MB file parses in 0.1 MB. End to end, the cost is about 0.3–0.5 KB per triangle (peak RSS rise of `import_reference`, measured for #49: 289–293 B for face-heavy OBJs with 1000 vertices and 0.4–1.4 M triangles, 460–486 B for torus OBJs with 0.2–1.4 M triangles; before #49, 489–503 B and 610–698 B). The peak is now set by `Mesh.area`, `Mesh.volume` and `mesh_inertia`, which gather (m, 3, 3) vertex coordinates; `Mesh.topology` takes about 33 B per triangle. Small files can produce many triangles (a polygon line `f 1 2 … 9` stores one triangle per 2.6 B); `Limits.max_triangles` (1.5 M) keeps any reference import under about 0.75 GB.
- **XML** with an unknown or unusable encoding in its declaration raises `GeometryImportError`.
- Unexpected internal exceptions on hostile input are converted to `GeometryImportError`.

## Format semantics implemented

**AVL** [AVL-DOC], [AVL-SRC].
- Keywords are matched on their first four characters. `#` and `!` start comments.
- `SCALE` and `TRANSLATE` act on the section LEs, and the chord is scaled by `s_x`.
- Twist = `ANGLE` + `Ainc`, positive LE up.
- `CONTROL` hinge x/c gives the chord fraction 1 − Xhinge. The extent comes from the first and last section carrying the control, as η = y–z arc length of the LE line. `SgnDup` gives the mirror coupling.
- The deflection sign is converted from AVL's hinge-vector right-hand rule (times gain) to the canonical convention. A positive deflection gives a negative moment about the corresponding axis (docs/conventions.md).
- `export_avl` inverts all of this. With the import's `solver_hints` it reproduces the lattice settings, every surface's AVL component index (the explicit `COMPONENT`, or AVL's default: the surface's own index, shared by its `YDUPLICATE` image), AVL's effective hinge vectors (including AVL 3.52's double scaling of the default hinge vector under `SCALE` Xscale ≠ 1), and re-joins `YDUPLICATE` pairs about y ≠ 0 (the duplicate's controls are written as the original's SgnDup coupling).
- Without hints, wings that join edge to edge or are mirror images about a plane y = c are put in one AVL `COMPONENT`, and every such inferred grouping is listed in `losses`: AVL treats one component as one composite surface, and the grouping changes its loads (−13 to −16 % CL for a split pair; +26.7 % for two abutting surfaces that the source kept in separate components).
- Both halves of a `YDUPLICATE` pair about y ≠ 0 get the same role.
- `YDUPLICATE` about y ≠ 0 imports as two wings. AVL deflects both halves' controls with one variable; the canonical controls are independent, so the coupling is reported as approximated on every control of the pair.

**OpenVSP** [OPENVSP-3.51]. The module docstring of `aeroforge/io/vsp3.py` gives the definitions.
- Wing panel chain: Δx = Span·tan(Sweep) + Sweep_Location·(Root_Chord − Tip_Chord), Δy = Span·cos d, Δz = Span·sin d. The chain uses untwisted LEs.
- Twist is applied about `Twist_Location·c` in the plane rotated by the dihedral of the panel that ends at the section. The root section is not rotated.
- With `RotateAirfoilMatchDideralFlag = 0`, OpenVSP keeps the airfoil plane vertical and twists it about the dihedral-rotated span axis; the importer reproduces this, so leading edges are exact. Each section's orientation entry then bounds every airfoil point: TE deviation plus chord × max|y/c| × the change of the up vector.
- `RelativeDihedralFlag` and `RelativeTwistFlag` accumulate the angles.
- XForm: r = T·Rx·Ry·Rz·(Scale·r). Parent attachment uses translation and rotation flags.
- Sub-surface u → η: section k sits at u = (k+1)/(N+2), linear in span within a panel.
- FileAirfoil points are in the file's axes (OpenVSP's w = 0.5 is the minimum-x point), so the importer moves the canonical LE to the normalised LE and rotates the chord.
- Each section is mapped to the canonical representation (LE, chord, twist about the LE in the panel-normal plane). Where OpenVSP's section plane differs (a twisted kink, the root of a dihedral panel, pitched or yawed components), the largest trailing-edge difference is reported as a bound, rounded up.

**XFLR5** [XFLR5].
- `y_position` is the developed span. Section i's dihedral applies to panel i → i+1.
- Construction as in XFLR5: each panel end is twisted about its quarter chord, the root about the normal (0, 0, 1), and panels are chained by y–z translation only.
- Where the canonical section plane (panel plane at a free end, mitre plane at a joint, y = 0 at a symmetric root) differs from XFLR5's, the bound is the measured LE/TE distance between the canonical loft and every XFLR5 section at that station, rounded up. If the loft fails, the entry says "not quantified".
- `Tilt_angle` rotates about y. For a symmetric fin (isSymFin) it is applied after the −90° roll, as XFLR5 does. The LE is exact; the chord's rotation within the fin plane is not representable and is reported as a TE bound (c·2·sin(Tilt/2)).
- A fin is the left half rotated −90° about x: its upper surface faces +y, so cambered foils are inverted.
- Zero-length panels (foil switches) keep both XFLR5 panel ends: the inboard panel ends with one section and the outboard panel starts with the other. The canonical model keeps the outboard one, with one bound covering both, plus the foil change: chord × the larger of the point-to-point distance between the two foils as the loft samples them and the two-way (Hausdorff) distance between XFLR5's inboard foil as given (the `.dat` points, not normalised) and the canonical foil, plus a sampling allowance.
- `Volume_Mass` is in kg. Point masses use the plane origin for plane masses, and the full wing or body Position (y included) for their own.

**CPACS** [CPACS], [TIGL].
- Transformations: M = T·Rx·Ry·Rz·S, intrinsic x-y′-z″.
- Points: p = M_wing·(P_pos + M_section·M_element·p).
- Positioning vector: L(sin φ, cos φ cos ν, cos φ sin ν), chained through `fromSectionUID`. Recursion is refused.
- `parentUID` adds the parent's translation only.
- Section LE = profile point farthest from the TE midpoint. The profile is normalised in its own plane; points out of plane are reported.
- Trailing-edge devices: chord fraction 1 − xsiLE. Limits are `hingeLineRotation` at the first and last steps, with the sign converted through the hinge direction.
- Component-segment η is the relative 3-D arc length along the segments' mid-chord lines (xsi = 0.5) [CPACS]. It is converted exactly to the canonical LE-arc η through the segment η (linear along the segment LE), matching TiGL's `wingComponentSegmentPointGetSegmentEtaXsi` to 1.5e-16. η is measured from the root-most element whichever way the segment's from/to elements are written, as TiGL 3.5.0 does.
- At a kink the orientation bound includes each adjacent panel's TE where the loft trims it at the mitre plane.

**Reference properties.**
- Area is Σ½|(b−a)×(c−a)|. Volume is the divergence-theorem sum of signed tetrahedra.
- Inertia of a closed, outward-oriented mesh of uniform density: ∫x_i x_j dV = V_t/20 (Σ_k a_k,i a_k,j + s_i s_j) per tetrahedron, with s = Σ_k a_k. This is exact for polyhedra. Products of inertia use the `InertiaTensor` convention (∫xy dm).
- A watertightness check (boundary, non-manifold and inconsistently oriented edges, degenerate triangles) gates volume and inertia. Open meshes give area only, and the reason is reported.
- `compare_with_model(mesh, model)` returns vertex-to-nearest-loft-vertex distances (max, RMS, P95), areas, volumes and bounds.

## Exporters and their losses

| Exporter | Writes | Reported losses |
|---|---|---|
| `export_avl` | SURFACE/SECTION (NACA, inline AIRFOIL of at most 299 points), CONTROL (gain, hinge, SgnDup), YDUPLICATE (also for re-joined y ≠ 0 pairs), COMPONENT for wings that join edge to edge, header, `.mass` | bodies and rotors; reference geometry; without hints, default vortex counts; 5-digit NACA sections and cambered NACA sections on surfaces whose AVL top is the canonical bottom, written as 201 coordinates (AVL's camber line from coordinates shifts CL by +0.0050 to +0.0064, +0.77 to +1.09 %, and Cm by −0.0002 to +0.0007 compared with its NACA keyword, measured on four wings); inferred COMPONENT groupings; coordinate lists longer than 299 points, reduced; a YDUPLICATE pair whose halves no longer mirror each other |
| `export_vsp3` | Wing per canonical wing (x–z symmetry, LE sweep, dihedral, twist about the LE, FourSeries/FiveDigit/FileAirfoil), SS_Control sub-surfaces, Fuselage per body (ellipse, superellipse, rounded rectangle, point), VSPAERO reference | root sections on dihedral panels (OpenVSP keeps the root normal to y); twisted sections at dihedral breaks; control kind, limits and mirror; spline skinning of bodies; rotors, mass, reference geometry |

## Integration (service, HTTP, MCP; issue #57)

- **Service:** `AeroForgeService.import_geometry(project, *, by, files=None, path=None,
  allow_paths=False, path_roots=(), message=None, options=None)` runs
  `import_into_project` and publishes `revision.created` (and `head.moved` when a human's
  import moves the head). It never approves; an AI agent's import never moves the head.
  `options` is `aeroforge.service.importing.GeometryImportOptions` (`format`, `units`,
  `mass_units`, `frame`, `mass`, `vehicle_class`, `name`, `reference_id`, `control_kinds`,
  `deflection_limits_deg`, `attach_to_head`). Options that name local files or widen the
  safety rules (`allow_outside_paths`, `mass_file`, `airfoil_files`, `limits`) are not
  offered. Errors are typed: `GeometryImportError` → `import_failed` (422),
  `UnsafeInputError` → `unsafe_input` (422), `LimitExceededError` → `limit_exceeded` (413),
  a path the caller may not use → `path_not_allowed` (403).
- **Content** (`files`): written by `staged_uploads` into a fresh private temporary
  directory (0700; files 0600, `O_EXCL | O_NOFOLLOW`, plain names only), deleted when the
  import ends. `import_into_project(record_stored_paths=True)` then records the
  project-relative stored copies as the provenance paths and rewrites the staging directory
  out of every text of the report, so the stored report names no temporary path. For an
  import by path (agents), `import_into_project(redact_home=True)` writes the user's home
  directory as `~` in the provenance paths and every text of the report
  (`~/designs/plane.avl`), as the release scripts record local paths, so the stored report
  names no user account (#91). Total
  decoded size: `AeroForgeService.max_upload_bytes` (default 64 MiB = `Limits.max_file_bytes`,
  at most `Limits.max_binary_bytes`); at most 1 + `Limits.max_referenced_files` files.
- **Atomicity:** `import_into_project` stores the copies and the report and commits under
  the project lock. If the commit is refused (unusable lock, full disk, damaged event log)
  before the revision file lands, the files this import created are removed again, so a
  refused import leaves the project unchanged (`tests/test_ai_project_errors.py`,
  `import_geometry` cases). The revision is committed without moving the head; once its file
  has landed its stored files are never removed, whatever is raised afterwards (an error
  after the write, a `KeyboardInterrupt`). The head moves after that (compare-and-swap on the
  parent), outside the clean-up scope: if the move fails (a full disk), the error is raised
  and the draft revision stays complete with its files, ready for a later head move
  (`tests/test_import_service.py::test_b1_*`). The report and the `geometry_imported` event
  are written as one write-ahead step after the commit (`Project.write_logged`, #91): the
  report is staged and described in the log intent before the event is appended, so a crash
  is completed by recovery and a failure is recorded as not applied, never an event without
  its report.
- **HTTP** (`POST /api/projects/{project}/imports`): a JSON body with base64 or text
  content ([api.md](../api.md#imports-56-57)); `path` is always refused. The route's request
  body limit is the base64 size of `max_upload_bytes` plus 1 MiB; other routes keep
  `max_body_bytes`. Base64 JSON was chosen over multipart (which would add
  `python-multipart` to the `server` extra): the request guard accepts only
  `application/json` bodies as a CSRF layer (`multipart/form-data` is a CORS-safelisted type
  that a cross-site form can send without a preflight), and the guard buffers the body
  either way.
- **Upload memory.** The guard serves one large upload at a time (a body that may exceed
  `max_body_bytes`: `LocalApiGuard(large_body_concurrency=1, large_body_wait_s=10)`); others
  wait for the slot before their body is read (the HTTP server pauses reading at 64 KiB) and
  get 503 `unavailable` with `Retry-After` after 10 s. The request holding the slot must
  deliver its whole body within `large_body_read_s` (30 s) plus its length at
  `large_body_min_rate` (512 KiB/s) of getting it (issue #101), or it gets 408
  `request_timeout` with `Connection: close` and the slot is released (issue #91: uvicorn has
  no body-read timeout, so a stalled client used to hold the slot for ever). Copies kept to one at each stage: the
  guard reads a declared body into a preallocated `BytesIO` whose `getvalue()` hands over its
  buffer as `bytes` without a copy (a list of chunks plus `b"".join` held 2x; a `bytearray`
  makes pydantic copy it again); the route parses it with
  `GeometryImportRequest.model_validate_json` (one `str` per file, no intermediate `str` of
  the document as `json.loads` makes, no cached copy on the request) and drops the bytes;
  base64 is decoded straight from the `str` (`binascii.a2b_base64`, no ASCII bytes copy);
  and `read_limited` reads a file's size plus one byte instead of `read(limit + 1)`, which
  allocated the whole limit (1 GiB for binary formats) for every file and fragmented the
  allocator, so successive imports kept growing the process. `staged_uploads` consumes the
  upload: each file's base64 text is dropped from the request model as soon as it is
  decoded, and each file's bytes once written, so neither is held while the importer runs
  (#91). Measured on a live server
  (`aeroforge-server` in its own process on a random port, Apple silicon laptop, peak RSS
  from `ru_maxrss`; 64 MiB of random bytes as `.stl`, refused by the STL reader after
  decoding, so the transport and staging cost): **298 MiB** for one upload (was 624 MiB),
  **446 MiB** for 4 concurrent and **450 MiB** for 8 (served one after another; was
  2050 MiB for 4). The earlier 214 MiB figure was measured with the in-process TestClient
  and does not hold for the real server. A successful import adds the importer's own memory
  (`Limits.max_triangles` keeps a reference mesh under about 0.75 GB) and one read of each
  stored copy. End to end, one successful import of a 64 MiB binary STL (1 342 175
  triangles, 67 108 834 bytes, 85 MiB of JSON) raised the live server's peak RSS by
  **856 MiB** (971 MiB before the upload text and bytes were released early; the issue's
  reviewer measured about 977 MiB). Conditions: `aeroforge-server` in its own process on a
  random port, Apple M5 Pro, 48 GiB, macOS; peak RSS is the server's `ru_maxrss` from
  `wait4` after it exits; increase = median over 3 runs of (warm-up import + this import)
  minus median over 3 runs of (warm-up import only, 128 MiB). The 298 MiB above is the
  transport and staging part. A 1 GiB upload would cost several GiB this way, so larger CAD or mesh files
  are imported by path with `aeroforge import`.
- **MCP / agents** (`import_geometry`, `propose` tier): `files` (content) or `path`, the
  latter only inside the project folder or the user's `import_roots`
  ([mcp.md](../mcp.md#importing-files-airfoil_import-import_geometry)). Path checks
  (`resolve_import_path`): no `..`, NUL or URL; symbolic links resolved first; containment
  by device and inode (case- and normalisation-insensitive file systems handled; no string
  prefix confusion); no hidden components; never the AeroForge home (except the importing
  project's folder) or the server state directory; regular files only; never the same file
  (device and inode) as one in the state directory or the home's `config.json`, and no file
  with more than one hard link (a hard link can name a file anywhere on the volume; such
  files are rare outside package stores and backups, so a plain copy is asked for).
  Time of check and time of use (#91, PR #143 review): `resolve_import_path` is only a first
  check, for a clear message. What decides is the read policy (`import_read_policy`, through
  `aeroforge.io.safety.read_policy`; for uploads the root is the staging directory), which
  judges every file an import reads (main file, `AFILE`, `.mass`, glTF buffers, XFLR5 foils,
  the airfoil importer's file and the first 4 KiB read to detect the format) **on the open
  descriptor, never on a path**:
  1. the path is resolved and the result opened with `O_NOFOLLOW | O_NONBLOCK` (a final
     component swapped for a link after the resolution is refused, a FIFO is not waited on);
  2. `fstat` on the descriptor: regular files only, one hard link;
  3. the operating system reports which file is open on that descriptor
     (`descriptor_path`: macOS `F_GETPATH`, Linux `/proc/self/fd/N`, Windows
     `GetFinalPathNameByHandleW`), and the rules apply to *that* path: inside the approved
     roots, for an AI agent also inside the folders approved in Settings, never the home or
     a state directory, and it must still name the descriptor's file (device and inode);
  4. the bytes are read from that same descriptor. The STEP/IGES reader, which runs in a child
     process, is given a private copy of exactly those bytes, never the path.

  So an agent that renames and re-links folders inside an approved folder while an import
  runs cannot make it return bytes of a file outside: a directory component swapped just
  before the open makes the open reach the outside file, and step 3 refuses it before
  anything is read (tested deterministically and with a real renaming race,
  `tests/test_import_race.py`). What remains: such an open does happen (opening a device
  file can have side effects for some devices; the final component cannot be swapped, only a
  directory above it); the check stats the ancestors of the descriptor's path, which lie
  outside every folder an agent may write unless an approved folder's *parent* is writable
  by agents (approved folders may not be nested, and a parent writable by agents is not
  supported: the agent could swap the approved folder itself); and where the operating
  system cannot report a descriptor's path, AI agents' path imports are refused (uploads
  keep the path check above). The device-and-inode comparison runs on POSIX; on Windows it
  is skipped, because `fstat` and `stat` may report file IDs of different widths there
  (ReFS), which this change could not verify. Referenced files resolve inside the
  imported file's directory (`resolve_reference`), which the checks place inside an approved
  directory. A reference with a Windows drive (`C:/x.dat`) is an absolute path on every OS
  and is refused as one (it used to be reported as "a URL"). Importers open only
  regular files, non-blocking and checked with `fstat`, for every caller (CLI too), so a FIFO
  is refused at once instead of hanging the import.
- **Error messages** of uploads name the staging directory `<upload>`, and hints at
  importer options a service caller cannot set (`allow_outside_paths`) are removed
  (`public_import_message`). The revision `message` is limited to 10 000 characters
  (`MAX_IMPORT_MESSAGE_CHARS`; HTTP, MCP and the service).
- **CLI** (`aeroforge.cli`): `aeroforge.cli:main` mounts the sub-command with
  `add_import_parser(sub)`.

## Web IDE (#28): what the UI needs

- An **Import** action: a file picker (multiple files, for referenced airfoils and buffers) and format auto-detection, shown and overridable.
- A **units selector**, required when the report says the format has none (OpenVSP, STL, OBJ, AVL without `.mass`), plus a frame selector for meshes (structural or Y-up).
- An **import report** panel:
  - counts per status, and a filterable table with item, status, message, source location (`file:line` or element path) and target JSON pointer, linking to the model tree;
  - the units/frame record and the provenance (hash, version, referenced files).
- **Draft revision** review: the diff against the previous head, the analyses it invalidates (impact), and the approve/reject flow already used for proposals.
- **Reference geometry**:
  - a separate layer in the 3-D view (visibility, opacity, colour) drawn over the loft;
  - a properties card (area, volume, watertight and the reasons when it is not, inertia with the uniform-density note, the B-rep values for CAD);
  - a comparison card (max, RMS and P95 distance, bounding boxes).
- Inputs for mass (Tier 2 inertia), control-surface kinds (`control_kinds`) when a name gives none, and deflection limits that override assumed ones.
- **Export** actions (AVL, OpenVSP) that show the list of losses before downloading.

## Experimental extension point: wing slicing

`aeroforge.io.reference.slice_wing_sections(mesh, stations)` raises `NotImplementedError`.
AeroForge keeps Tier 2 reference geometry out of aerodynamics (never silently converting it into
aerodynamic surfaces), so wing slicing is not implemented now. A future
implementation would:

1. Intersect the reference mesh with planes at given spanwise stations.
2. Fit LE, TE, chord, twist and a normalised airfoil per station.
3. Return candidate sections with their fit residuals and assumptions.
4. Let the user accept them explicitly as a new draft. Nothing is ever converted automatically.

## Validity and known limitations

- **Twist at kinks.** The canonical model twists each section about its LE in the plane normal to the panel. A format that uses another section plane is represented approximately, with a reported TE bound. Measured bounds are in the validation report: 1.6e-5 to 1.3e-3 m on the fixtures, and 0.16 m for a deliberately yawed and rolled OpenVSP component.
- **Bodies** are lofted linearly between stations, while OpenVSP and TiGL use splines. Station shapes other than ellipse, superellipse, rectangle and point are approximated by ellipses of the same width and height.
- **OpenVSP** coverage:
  - components other than Wing, Fuselage and Stack, XSec modifiers, UV attachment, rotation origins and non-planar symmetry are not imported (all reported);
  - CST and FileAirfoil sections are stored as coordinates;
  - only OpenVSP 3.51.2 was used as the oracle.
- **XFLR5** coverage:
  - control surfaces are not in the plane file;
  - the verifier checked wings, fins and point masses against a port of XFLR5's surface construction (verify/geometry-import); no XFLR5 binary output was used;
  - the deviation inside a panel is not bounded: the canonical model interpolates twist linearly, while XFLR5 interpolates the panel end points (sag about c·Δθ²/8); bounds are measured at the section stations;
  - only `version="1.0"` files are accepted.
- **CPACS** coverage:
  - only 3.x point-list profiles are imported, and only the first aircraft model;
  - the verifier checked sections, profiles and control borders against TiGL 3.5.0; the fixture values in this branch's own tests are derived by hand.
- **Reference geometry:**
  - inertia assumes uniform density;
  - STEP and IGES axes are assumed to be structural;
  - tessellated CAD volume has a chord-sag error within δ·A/V (−0.5 % for the r = 0.2 m cylinder at the default deflection, −1.3 % for the verifier's IGES torus). The B-rep volume and area are reported alongside in `solver_hints["cad"]` (report status approximated) from OCP's adaptive `BRepGProp` integration (eps 1e-12) with OCP's own relative error estimate. They are never called exact: OCP's estimate is not a bound, and on exact rational B-spline faces (a NURBS sphere, an ellipsoid) the integral converges to values off by up to 1e-9 in volume and 1.5e-4 in area while the estimate says ~1e-16 (GI-R3-E1). On analytic and polynomial B-spline faces they agree with closed forms to about 1e-12 (STEP) and 2e-9 (IGES). A B-rep with free edges after sewing has no B-rep volume, however small its holes. OCP's default fixed-order integration (used before fix round 2) was wrong on B-spline and boolean faces (lofted NACA 0012 wing: −22 %); it is no longer used. Faces are sewn before meshing; if a tessellation is still open, volume and inertia are withheld with the reason;
  - only the first scene, or all root nodes, of a glTF file is used.
- Mass items take category `other` when the format has none (reported as assumed).
