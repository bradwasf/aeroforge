# Module: `aeroforge.graph` — analysis dependency graph

Status: **implemented** (unit tests pass; not yet independently verified).
Companion: `aeroforge.project` (revision store, diff, result store).

## Public API
| Entry point | Purpose |
|---|---|
| `AnalysisNode` | base class for node *types* (subclass; set class attributes, implement `run(ctx)`) |
| `NodeSpec(name, node, settings, inputs, solver, timeout_s)` | node *instance* in a graph |
| `AnalysisGraph(specs)` | validates names, settings, bindings; detects cycles; deterministic `order` |
| `Engine(graph, store, solvers=, base_seed=, max_workers=, workdir=, graph_id=, on_event=)` | planning and execution |
| `Engine.for_project(project, graph)` | persistent results in `project/results`, scratch in `project/runs` |
| `engine.status(model)` → `{name: NodeState}` | fresh / stale / failed / unavailable / blocked, with `StaleReason`s |
| `engine.impact(old, new)` | pure: which nodes a model change invalidates, and why |
| `engine.run(model, targets=, cancel=)` → `RunReport` | bring targets (and ancestors) up to date |
| `engine.result(model, name)` | stored result for exactly this model, else `None` |
| `NodeContext` | `read`, `match`, `input(role)`, `settings`, `seed`, `solver`, `check_cancelled`, `deadline`, `workdir`, `warn`, `flag_domain` |
| `SolverResolver` protocol, `ResolvedSolver`, `SolverIdentity`, `SolverUnavailableError` | adapter registry plug-in point (ARCHITECTURE §4) |
| `GraphStore` protocol, `MemoryStore`; `aeroforge.project.ResultStore` | result persistence |
| `GraphEvent` | `stale`, `cached`, `started`, `finished`, `failed`, `blocked`, `cancelled`, `unavailable` |

## Node type declaration
```python
class Polar(AnalysisNode):
    type_id = "aero.polar"            # dotted lowercase
    version = "3"                     # bump when the computation changes
    reads = ("/geometry/wings/*", "/operating_conditions/{condition}")  # {setting} placeholders
    needs = ("mass",)                 # upstream roles; NodeSpec.inputs binds role -> node name
    produces = PolarOut               # pydantic model; every numeric leaf has a unit (Q types)
    solver = "aero.vlm"               # capability, resolved by the SolverResolver (optional)
    fidelity = "low"                  # empirical | low | medium | high
    provenance = "solver_output"      # default: solver_output if solver else analytical
    executor = "thread"               # or "process" (spawned, killable)
    timeout_s = 120.0
    uses_seed = False
    settings_model = PolarSettings    # optional pydantic validation of NodeSpec.settings
```
Declarations are checked at class creation: output units present, provenance limited to
`ai_hypothesis | analytical | solver_output | experimental_data` (`validated` and
`human_approved` come from review actions, never from running code).

## Cache key
`key = sha256(canonical_json({schema: "aeroforge.graph.key/12", node_type, version,
impl: {class: module.qualname, code: sha256 | null[, uncacheable, nonce]},
solver: {id, version} | null, settings, reads: {pattern: {concrete pointer: value}},
needs: {role: upstream key}, seed}))`.
`solver.version` is the resolver's `SolverIdentity.version`. The service's registry resolver
appends `+sha256:<executable digest>` for external solvers (docs/modules/service.md).

* **Implementation identity (policy, key schemas /4 to /11).** `impl` is recomputed by
  `implementation_identity(cls)` every time keys are computed, from the code that will
  actually run, not frozen at class creation. `impl.code` hashes, each **by its current
  value**:
  * every attribute resolved across the MRO up to `AnalysisNode` (mixins that do not derive
    from `AnalysisNode` included), and every attribute of the metaclass's MRO up to `type`.
    Every other class the walk reaches is keyed with its metaclass too, when that is not
    `type` (R8-2): a metaclass's `__call__` runs on `X()` and its other methods on class
    attribute access, so a project class whose metaclass is a project Python class (by
    content) or a C type of a project extension (by its binary) re-runs when that
    metaclass changes. A metaclass is keyed once: not again when the class is keyed by an
    origin of the same source (the stdlib for `abc.ABCMeta`, pydantic's distribution for
    its `ModelMetaclass`) or a base already in the class's key has it. The node class's own
    metaclass is keyed with *its* metaclass the same way (R9-4: a meta-metaclass's
    `__call__` runs when the metaclass is called).
    Functions are hashed by a canonical digest of their code objects: bytecode, constants
    (nested code objects recursively), referenced names, variable names, argument counts,
    flags and exception table — not file names or line numbers — plus default values,
    keyword defaults and closure-cell values. `staticmethod`, `classmethod`, `property`,
    `functools.cached_property`, `functools.lru_cache`, `partial`/`partialmethod` and
    `functools.wraps` wrappers are hashed through the functions they wrap. Python-defined
    callable objects and descriptors are hashed by their class plus their instance state.
    Compiled code (C functions, numpy ufuncs, C types, Cython and pybind11 functions) is
    keyed by the binaries that hold its code; see "Compiled code" below;
  * **data by value and exact type** (R4-3, R5-5): lists, tuples, sets, numbers, strings,
    dataclass fields and dataclass instances (class plus fields), numpy arrays (dtype, shape
    and a SHA-256 of their bytes) and numpy scalars (`np.float64(1.5)` is not `1.5`). Each
    value is tagged by its exact type: `set` and `frozenset` differ (a frozenset is
    hashable), so do `dict` and `types.MappingProxyType` (read-only), `0.0` and `-0.0`, and
    NaNs with different bits: a NaN is keyed by its exact 64-bit pattern (`nan:7ff8…`), sign
    and payload included (R6-3), and a complex number by the bit patterns of its two parts
    (R7-5). Node code can read those bits (`math.copysign`, `struct`) and return a *finite*
    output that depends on them, so NaNs that differ in any bit are different values here,
    although no node output can itself be a NaN. Dicts are hashed **in
    insertion order**, because iteration order is behaviour (e.g. the order of a
    floating-point sum). pydantic's `PydanticUndefined` ("no default") and
    `operator.itemgetter`/`attrgetter`/`methodcaller` (by their arguments) are hashed too,
    so a `frozen=True` model (its generated `__hash__` holds an `itemgetter`) and a
    `PrivateAttr(default_factory=...)` no longer make a node uncacheable (R5-6). An instance of a
    *subclass* of a builtin type or of `numpy.ndarray` is hashed by its class (below), its
    base value read through the base type's own slots, and its instance state. This covers
    a `defaultdict`'s `default_factory`, `OrderedDict`/`Counter` against `dict`, named tuples
    against tuples, `numpy.matrix`, and a masked array's mask and fill value. `deque`
    (items, `maxlen`) and `numpy.dtype` are hashed too. Enum members are hashed by name and
    class (an `IntEnum` member is not its int);
  * every **class and module reached** (through a global, a closure, a default or a class
    attribute), in any module (R4-1). Where the code comes from decides how it is hashed
    (`_module_origin`):
    * *project code*: anything not below, including other modules of the project, notebooks,
      `python -c`, `exec` namespaces and editable installs. It is hashed **by content**:
      every attribute across the MRO, with methods and their referenced globals followed
      recursively. A module held as a value (a class attribute, a closure, a global used
      without an attribute chain) is hashed by its source digest plus every public global.
      Enum classes include their members' values, per-member state (`__init__`-set
      attributes) and hooks such as `_missing_`. Pydantic classes include the JSON Schema,
      the user-written attributes and the **core schema**, which holds every field and model
      validator, serializer, default factory, computed field and nested model (R4-2). The
      `:<id>` suffixes pydantic puts in core-schema refs are removed, so keys do not
      depend on the process. A class whose `__module__` names an installed module but which
      that module does not expose under its qualified name (local classes, notebook
      redefinitions, `exec` classes reporting `builtins`) is project code;
    * *the standard library and builtins*: by the interpreter version
      (`cpython-3.13.7-final0`), because the stdlib's code is fixed by it;
    * *installed third-party distributions* (R5-1): a module counts as installed only if a
      distribution on `sys.path` has a `RECORD` that lists the module's file **with a
      hash, and the file's content matches that hash**. It is then keyed by the
      distribution name, its version, the SHA-256 of `RECORD` (which lists every installed
      file with its own hash) and the digest of the module's own file, so any upgrade,
      downgrade or rebuild changes the key. When several distributions list the file (two
      distributions owning one package, as `opencv-python` and `opencv-contrib-python` both
      own `cv2/`), **every one of them** enters the key (`owners`: name, version and
      `RECORD` hash of each), so upgrading either re-runs the node, even though the
      installer leaves the other's `RECORD` stale (R6-2). Owners are found among the
      `*.dist-info` directories of the `sys.path` directory that holds the file, indexed
      once per process and directory version by the top-level names their `RECORD`s list.
      Everything else is project code, hashed by content: an editable install (`RECORD`
      lists only a `.pth`), a legacy `*.egg-info` / `setup.py develop` layout
      (`SOURCES.txt` or `installed-files.txt`, no `RECORD`; `importlib.metadata`'s `files`
      falls back to those lists, which is why `RECORD` itself is required), a file listed
      without a hash, an installed file edited by hand after installation, and a file that
      a `RECORD` reaches only through `..` (`x/../pkg/mod.py`);
    * *AeroForge itself* (`aeroforge.*`): by its version plus a SHA-256 over every file of
      the package directory, read once per process. AeroForge's internals hold registries
      and caches (e.g. the type-id owner table) whose run-time values would make keys
      non-deterministic if hashed by value. Any edit of AeroForge between two processes
      re-runs every node that reaches an AeroForge class or module.

    **Compiled code (R5-2, R6-1, R7-1 to R7-4, R8-1, R8-3).** C functions, numpy ufuncs, C types
    (static types and the heap types PyO3, nanobind and pybind11 make with
    `PyType_FromSpec`), Cython functions, Cython-compiled Python classes and pybind11
    functions are keyed by the **binaries that hold their code**, found from the object
    itself. The module an object names (`__module__`) is **never trusted on its own**: PyO3
    names a `#[pyclass]` without `module = ...` `builtins.X`, a static type whose `tp_name`
    has no dot reads `builtins`, `__module__` can be reassigned, a type may name the module
    that re-exports it, and a heap type with an undotted name has no `__module__` at all
    (R6-1, R6-4). In order:
    * **code pointers** (CPython, `aeroforge/graph/_native.py`): a C function's or method's
      `PyMethodDef` function, a slot wrapper's slot function and a getset descriptor's
      getter and setter point into the binary that implements them; a type object holds its
      slot functions (`tp_new`, `tp_dealloc`, `tp_init`, `tp_call`, ...); a member
      descriptor's `PyMemberDef` name lies in the binary that defined the member; a static
      type object lies in its binary's data segment. `dladdr` (macOS, Linux;
      `GetModuleHandleExW` on Windows) maps each address to the loaded image's file.
      Pointers are read only from objects whose exact CPython type fixes the layout
      (`builtin_function_or_method`, `method_descriptor`, `classmethod_descriptor`,
      `wrapper_descriptor`, `getset_descriptor`, `member_descriptor`, modules, type
      objects), and each read is checked first: against the object's own name, or for a
      type object against its size, item size, flags, base and dict/weakref offsets. Code
      outside every loaded image (generated at run time) is unattributable;
    * **a static type or a C function** is keyed by every binary holding that code (and, if
      static, the type object): `numpy.float64` lists numpy's binary and the interpreter,
      whose float slots it reuses;
    * **a heap type** (R7-1) is never keyed by the interpreter's code in it. Every
      `type()`-made class owns `__dict__`/`__weakref__` getsets whose functions are the
      interpreter's, `__new__` is the interpreter's `tp_new_wrapper`, and a generic
      `tp_getattro` is `PyObject_GenericGetAttr`: generic machinery that says nothing about
      what defines the type (fix round 6 keyed such types, among them every
      Cython-compiled Python class, by the Python version alone). Its definers are the
      other binaries holding its *own* slot functions (those no type in its MRO has),
      methods, getsets and members, and the compiled functions in its own namespace: C
      functions by their `PyMethodDef`, Cython functions by the module whose namespace is
      their `__globals__` (a Cython-compiled Python class is a `type()`-made class whose
      methods are Cython functions). A heap type with none of these is keyed by the module
      it names if that module exposes it (the interpreter for a builtin or stdlib module:
      `functools.partial`), else by every loaded extension module that exposes it, else it
      is unattributable;
    * **a C type's bases** (R7-3) are keyed with it, each by its own identity: a type
      subclassing a C type of another extension inherits that extension's code (methods,
      `tp_new`), and a rebuild of the base's binary re-runs the node;
    * **Cython functions**: the module whose namespace is the function's read-only
      `__globals__` (its `__module__` is writable);
    * **otherwise** (a ufunc, or not CPython): the interpreter if the named module is a
      builtin or stdlib module that exposes the object under its name, plus every loaded
      extension module that exposes the object (the same object, under any name; for a
      ufunc, those of the named top-level package first: `numpy.add` names `numpy`). A
      named module that does not expose the object counts for nothing;
    * each binary's identity: the interpreter (its executable or `libpython`, recognised by
      image base) by version and implementation; a stdlib extension module likewise;
      AeroForge's package tree, which contains its PyO3 binary; for an installed
      distribution its name, version and `RECORD` hash plus the digest of the binary, which
      must match `RECORD`; for project code the SHA-256 of the extension binary; for another
      shared library loaded into the process, the SHA-256 of its file. Code is attributed
      to the extension module registered for its file only if it lies in that module's own
      loaded image (same image base, R7-2; below). A rebuild of a project extension, an
      upgrade of an installed one and a Python patch release (stdlib) therefore re-run the
      node;
    * **the shared libraries a binary links** (R7-4): every non-system library an extension
      (or such a library) links, directly or through another, enters the key with the
      SHA-256 of its file: Mach-O `LC_LOAD_DYLIB` (and its weak, lazy, re-export and upward
      forms), ELF `DT_NEEDED`, PE imports. Each name is matched to the loaded image the
      loader bound it to, as the loader matches: dyld by install name or by the path the
      name resolves to (`@rpath` through the binary's `LC_RPATH` entries, `@loader_path`,
      `@executable_path`), glibc by file name or `DT_SONAME`, Windows by base name (case
      ignored; two loaded modules of that base name are ambiguous, below). On
      Linux both kinds of candidate are collected together and told apart by the file they
      are (device and inode): two names of one file are one candidate, two different files
      (a library loaded under its full name `libx.so.1.2` whose `DT_SONAME` is the
      `DT_NEEDED` name `libx.so.1`, and another file named `libx.so.1`) are ambiguous
      (R8-3; glibc binds the first loaded match, an order the code does not rely on). A copy
      with the same install name loaded earlier is the one dyld binds (tested: the
      extension calls it), and it is the one keyed. If several loaded images match, which
      one the code calls depends on load order and cannot be read back: the node is
      uncacheable; so is a required library that matches no loaded image. Each matched
      library must be the file that was hashed (the loaded-image check, below). Libraries
      of the operating system (macOS `/usr/lib`, `/System`; Linux `/lib*`, `/usr/lib*`;
      Windows `%SystemRoot%`) and the interpreter's (on Windows also the DLLs CPython ships
      next to its executable, by name and place: `python3.dll`, `python3XX.dll` and its C
      runtime, `vcruntime140*.dll`; another DLL there, or one of those names elsewhere, is
      keyed) are not keyed; a library listed with a
      hash in the `RECORD` of the extension's own distribution (casadi's bundled
      `libcasadi` and `libc++`, pyarrow's `libarrow`) is covered by that `RECORD` hash,
      and one inside AeroForge's package by its tree digest;
    * a heap type counts as compiled when its own namespace holds a C method, slot wrapper
      or member/getset descriptor bound to it (Python code cannot create those, except a
      Python class's `__slots__`, `__dict__` and `__weakref__` descriptors), a `__new__`
      written in C, when it is immutable, or when the module it names is an extension
      module. A heap type with none of these (an exception class made by
      `PyErr_NewException`) is hashed by content like a Python class: its bases and
      attributes are its whole behaviour;
    * a method bound to an object (`arr.sum`, `rng.random`) is hashed with that object and
      its type; a Cython function also with its default values;
    * **objects that pass for modules** are not modules here. `isinstance(x, ModuleType)`
      believes `__class__`, and an object may override that: cffi's `Lib`, which every
      out-of-line cffi module registers in `sys.modules` as `<package>.lib` (argon2-cffi,
      cryptography), or a Python class with a `__class__` property. Only an object whose type
      is `ModuleType` or a subclass of it is read as a module: its namespace, `__file__` or
      `PyModuleDef`, and every walk over `sys.modules` (loaded extensions, project
      extensions, orphan images, the module a Cython function belongs to) skips the rest.
      Reading such an object as a module raised `TypeError` (no node class could be defined
      in a process that imported argon2), or keyed it by its instance `__dict__`, which went
      stale when a class attribute changed. Each is keyed as the object it is. A cffi `Lib`
      (as a global, `lib.f(...)`, or as the `self` of a bound `h = lib.f`) is keyed by the
      extension module that holds it as `lib`. That module's binary holds the code of every
      C function of the `Lib` and the initial values of its constants (API mode). For an
      installed module the key is its distribution; for project code it is the digest of the
      binary, reached like any project extension. Either way it includes the libraries the
      binary links (R7-4), and the loaded image must be the file on disk (R6-5). cffi
      allocates its module's `PyModuleDef` on the heap, so the image is found by the real
      path of `__file__` instead; if no loaded image or several loaded images have that path,
      the node is uncacheable. A rebuild of the module or of a project library it links
      changes the key. **Not keyed:** the values of C variables set at run time (`lib.gain =
      3` in a helper at import). They are process-global state, like values copied into C
      statics ("Still not covered"). A project cffi module's namespace also holds its `ffi`
      (a `_cffi_backend.FFI`), which has no canonical form, so such a node is uncacheable
      until `ffi` is declared in `runtime_state`. That is sound, because the binary that is
      keyed also defines `ffi`'s types. A `Lib` that no extension module holds (`ffi.dlopen()`)
      calls a library the key does not cover, and the node is uncacheable. So is a `Lib` held
      by a module without an extension binary of its own: cryptography's `_openssl.lib`
      lives in a submodule its Rust extension creates. Its own functions (`ed25519` signing)
      are keyed by the `cryptography` distribution as usual. Any other masquerading object is
      canonicalised like any object (a plain instance has no canonical form).
    * **numpy's array-function dispatchers** (R11-5): most public numpy functions (`np.sum`,
      `np.mean`, `np.interp`, `np.linspace`, `np.dot`) are `numpy._ArrayFunctionDispatcher`
      objects. Each wraps an implementation (a Python function or a C function, read-only)
      and a function that picks the arguments to check for `__array_function__`, which it
      does not expose. A dispatcher is keyed like other library functions: by the module
      that exposes it under its name (checked by identity in that module's namespace), that
      module's origin (numpy's name, version and `RECORD` hash), its qualified name, its
      implementation (with its defaults; numpy's `_NoValue` default is a named singleton)
      and its type (numpy's binary). A numpy upgrade re-runs the node. A dispatcher that no
      installed module exposes under its name (made with `array_function_dispatch` in
      project code) makes the node uncacheable: its argument-picking function cannot be
      read. Before this, every node calling such a function was uncacheable;
    * **what compiled code of a project extension reads and calls** (R8-1, R9-1 to R9-3,
      R10-2 to R10-4). A Cython module that does `from helper import h` or `from consts
      import GAIN` keeps `h` and `GAIN` in its module namespace, where its compiled code
      looks them up at call time; C and PyO3 code may do the same. And a Cython `cimport` of
      another project module calls that module's `cdef` functions through a capsule
      (`PyCapsule_Import`): the function pointers sit in C statics, in no namespace, and the
      callee is not a linked library, so which extension a compiled function calls cannot
      be read. So a node whose walk reaches compiled code of *any* project extension module
      carries, under `project_extensions`, the project extension modules loaded in the
      process (`ModuleType` subclasses included; a lazily loaded module is never forced),
      sorted by name, each **in full**: its binary (with the libraries it links) and its
      whole namespace **by value**. A namespace is keyed except for dunders, the module's
      own compiled functions (its binary covers them) and capsules: helpers however wrapped
      (`lru_cache`, `partial` around a bound method or a class, callable instances), data
      imported from Python, compiled functions of another project extension. Everything
      reached from there is canonicalised as a member: functions with the globals their code
      references, transitively, also when they sit inside a container, an object's state, a
      `partial`'s arguments or an enum value (R10-3); a bound method's `self` of a plain
      Python class by its class and instance state. Every loaded project extension is keyed
      so, whether or not the walk reached it (R11-1): an extension the node does not reach
      can still have stored something into a reached one at start-up (a callback in a C
      static, `register(cb)`; a value copied into a C variable, `set_gain(X)`), which then
      reads its namespace or came from it. Round 10 keyed unreached extensions by their
      binary only, and an edit of the helper such a value came from was not seen. A value
      without a canonical form in any loaded project extension's namespace therefore makes
      every node that reaches compiled project code uncacheable, naming the extension and
      the name (`runtime_state` restores caching); nodes that reach no compiled project code
      are unaffected. Each namespace is canonicalised once per `compute_inputs` for all the
      nodes that need it (it does not depend on the node, only on its `runtime_state`).
      A project extension binary that is still loaded but whose module is no longer in
      `sys.modules` (removed after another extension took a capsule of it; R10-4) makes the
      node **uncacheable**, naming the binary (R11-4): its code stays callable and reads a
      namespace that can no longer be found. Round 10 keyed such an image by its id in
      memory, which left its namespace out. Only images with an interpreter-tagged suffix
      (`.cpython-313-darwin.so`, `.abi3.so`) are recognised as extension modules.

      This is conservative: a node re-runs when any loaded project extension's binary
      changes, and the extensions loaded depend on what the process imported (a node keyed
      in a process that imported fewer project extensions gets a different key and re-runs
      once). A spawned process node therefore first loads the project extensions the
      engine's process had loaded (R10-1, below). A compiled class (a Cython-compiled Python
      class, a `type()`-made class claiming an extension) carries its own namespace too:
      every value when the class belongs to a project extension, otherwise its Python
      code. An installed or AeroForge extension's Python code is covered by its
      distribution's `RECORD` or the package tree, as before. A path (the exact `pathlib`
      classes: class and text; a subclass has no canonical form and is uncacheable, O-R11-d), a compiled regular expression (pattern and flags) and a bare
      `object()` sentinel (no state) have canonical forms (R10-2). A sentinel is keyed by the
      order in which the walk met it, so which globals share one sentinel is keyed (R11-3:
      `_B = _A` versus `_B = object()`). Whether two names refer to one *mutable* value or
      to equal copies is not keyed in general (O-R11-b). A value that cannot be
      canonicalised in a namespace keyed in full makes the node uncacheable, with a
      one-time `CacheWarning` naming the object, where it is held and the name to add to
      `runtime_state` (O-R9-a), for example: "cannot canonicalise a logging.Logger (held by
      a global of 'helper' read by h as 'log'; if it does not affect results, add 'log' to
      the node's runtime_state)". Loggers, locks, random generators (`random.Random`, numpy
      `Generator`), `os.environ` and `functools.singledispatch` functions are deliberately
      left in that class: they are run-time state or inputs from outside the model, which
      the key does not describe, so they are not keyed silently; declare their names in
      `runtime_state` when they do not affect results.

    **The loaded binary must be the file that was hashed (R6-5, R7-2, R7-6).** A binary's
    digest is read the first time a key computation reaches it, but its code was loaded at
    import. An extension rebuilt or reinstalled in between (in a notebook: `import myext`,
    then `maturin develop` or `pip install -U`, then define the node) would otherwise put
    the new binary's digest in the key while the old code runs, and store the old code's
    result where every later process would find it. So when a binary's digest is taken, the
    loaded image is compared with the very file version that was hashed (same `(inode,
    device, size, mtime_ns, ctime_ns)`):
    * Mach-O: by its `LC_UUID`, which the linker derives from the content, writable data
      included (current macOS loads no binary without one);
    * ELF with a GNU build-id: by the build-id (the linker's default hash covers the whole
      output; a fixed `--build-id=0x…` is the author's promise);
    * ELF without a build-id (the default of GCC on Debian, among others): writable segments
      cannot be compared in memory (relocations and the running code change them), so the
      image is identified by the file it was mapped from. The device and inode of its
      mapping (`/proc/self/maps`) must be those of the file now at the mapping's path, and
      that file's read-only segments must equal the bytes in memory; the identity is then a
      SHA-256 of every loaded segment of that file (code, read-only data and the initial
      content of writable data), computed the same way for the file that was hashed. A
      rebuild that changes only `.data` and replaces the file (a new inode, as compilers
      and installers do) is therefore seen (checked in Docker, `gcc:14`, linux/arm64).
      Without `/proc/self/maps` (another ELF platform) only the read-only segments are
      compared. Where the device a mapping reports differs from the one `stat` reports for
      the same file (Docker Desktop bind mounts from macOS, measured: `0:52` against `0:50`,
      same inode; btrfs subvolumes are known to behave alike), every ELF without a build-id
      fails the check and the nodes reaching it are uncacheable: a false alarm, never a
      stale result. Link with `-Wl,--build-id` or keep such binaries on the container's
      own file system;
    * PE (Windows): as for an ELF image without a build-id, by the file it was mapped from.
      That file (`GetMappedFileNameW`, which follows a rename) must be the file at the path
      it was loaded from: the same volume and file ID, on NTFS or ReFS (FAT and exFAT
      derive a file ID from a directory entry that a new file may reuse, so there the check
      is not made). Windows refuses to open a file for
      writing while an image section maps it, so the bytes of that file are the ones mapped,
      writable data included, and the identity is a SHA-256 of everything the file maps
      (headers and every section's data). A rebuild that replaces the file, renaming the
      loaded one aside as installers do (Windows does not let a loaded DLL's file be
      overwritten; the tests replace binaries that way there), is a new file ID, whatever it
      changed: code, a relocated pointer, `.data` alone, with or without a new time stamp.
      As a second check, the code (the executable sections) must be the file's, compared
      as at load address 0: each address the loader relocated (`HIGHLOW`, `DIR64`) has the load
      address taken off (the file's preferred base for the file), so a changed pointer is
      seen and ASLR is not; the places it overwrites are left out (the import address
      table, the delay-load tables the helper fills on a function's first call, and the
      bytes each dynamic value relocation of the load configuration names, such as the
      function-override thunks of current Windows DLLs and of vcruntime140.dll). Read-only
      data is not compared in memory, since an image may write it itself (`.mrdata`; MinGW's
      runtime pseudo-relocator fills the `.refptr` slots of auto-imported data in `.rdata`,
      as the hosted x64 run showed in casadi's extension and `libcasadi.dll`); the file ID
      already covers it. A table that
      cannot be read (another version, an unknown relocation type, one that runs past its
      section) leaves its places in the comparison, with a warning naming the image: a
      false alarm at worst. Where the file IDs cannot be read, or memory outside the image
      would be read, the check is not made and the node is uncacheable, with a warning. The
      header alone did not tell two builds apart: its time stamp counts seconds and the
      checksum is 0 unless the linker is asked for one, so a rebuild within one second that
      kept the image size had the same header (found by the hosted Windows run: a cffi
      module rebuilt after import was served from the old build).

    The module's own `PyModuleDef`, which lies in its binary, locates the loaded image of an
    extension module. Code reached through an object (a function, a type) is attributed to
    the module registered for its file only if it lies in that module's image (same image
    base): an extension rebuilt and imported again in the same process (`del
    sys.modules[...]`, `importlib.reload`) may be loaded as a second image of the same path
    (on macOS through any symlinked directory, on Linux through another path string; a
    multi-phase module, Cython's default, then runs again), while functions and classes of
    the first image stay reachable from globals (R7-2). If any of these checks fails, every
    node reaching that code is **uncacheable in that process** (one `CacheWarning`: "the
    loaded binary … is not the file on disk", or "… was loaded from another image"); the
    next process loads and keys the new binary. AeroForge's own extension modules are
    compared with the versions hashed into its package-tree digest, including one first
    imported after that digest was taken, and linked libraries are checked like the
    binaries that link them. A rebuild *after* the first key computation is consistent
    without a check: the digest is kept per module object, and the loaded code does not
    change.

    **Compiled code that cannot be attributed to a file makes the node uncacheable**, with
    a one-time `CacheWarning` (`aeroforge.graph.CacheWarning`) naming the node and the
    object. The alternative, keying such code by a fingerprint of the whole interpreter and
    environment, was rejected on evidence. Census of round 7: with numpy, SciPy, pandas,
    pyarrow, pydantic, matplotlib, CasADi, AeroSandbox, NeuralFoil and AeroForge loaded (1459
    modules), every compiled object in a non-stdlib module's namespace was keyed: 4260 are
    attributed to a file (2031 C functions, 807 C types, 481 ufuncs, 941 Cython functions),
    24 are not (the `numpy.dtypes.*DType` classes numpy creates at run time with no C code
    of their own, exposed only by a Python module), and exactly one is keyed by the
    interpreter alone: `dill`'s `PyCapsuleType`, which is the interpreter's static capsule
    type. Before the round-7 fix 91 objects were keyed by the interpreter alone although only
    a third-party module exposes them (Cython-compiled Python classes such as numpy's
    `ISeedSequence`, pandas offsets, 60 `pyarrow._compute.*Options` classes, extension
    exception classes); each is now keyed by its distribution (R7-1). The DType classes are
    rarely reached by node code, so making them uncacheable costs little and keeps every
    key exact, whereas an environment fingerprint would re-run every such node after any
    unrelated install. A ufunc made at run time (`np.frompyfunc`), a C type that no loaded
    module exposes and that has no C code of its own, and a Cython closure are
    unattributable in the same way. Methods bound to stateful objects (a `random.Random`,
    a compiled regex: 13 in that census) and one Cython function whose default value is a
    pyarrow `DataType` stay uncacheable, as before. ctypes and cffi functions are
    uncacheable as arbitrary objects (no `CacheWarning`; `status()` gives the reason).
    **ctypes types** (`ctypes.Structure`, `Union`, `c_void_p`, `CFuncPtr` and every
    subclass) are uncacheable since round 7 walks C bases (O-R8-c): their base
    `_ctypes._CData` is a heap type that `_ctypes` does not expose and whose only code is
    the interpreter's generic machinery, so nothing names the binary that defines it, and
    a heap type is never keyed by the interpreter alone (R7-1). Keying it by the
    interpreter would be correct for `_ctypes` today but would also accept any other
    unexposed heap type that way. The census counts objects (24 unattributable); with
    bases walked, `numpy.ctypeslib`'s `_ndptr_base` and `scipy`'s `PyCFuncPtr` make 26.

    **Cost.** Binaries are hashed once per process and file version: digests are cached
    by `(path, inode, device, size, mtime_ns, ctime_ns)` from `fstat` on the descriptor
    that is read, and per module object (below). Measured on this machine (Apple silicon,
    macOS, warm OS page cache): AeroForge's PyO3 binary (`_core.abi3.so`, 443 584 bytes)
    0.23 ms and numpy's `_multiarray_umath` (3 932 232 bytes) 1.62 ms (round 5, median of
    15 fresh processes); a cached lookup 11–12 µs. Round 6, 15 fresh processes (min /
    median), load average 19–38: the first identity of `np.add` in a process 21.0 / 23.7 ms,
    of which the one-off `RECORD` index of site-packages (152 distributions) is 10.1 /
    11.1 ms and the loaded-image check 0.3–0.6 ms (reading the file version's id; the
    in-memory id takes 15–29 µs); then 3.5 / 3.9 µs per call. `numpy.ndarray` (162 code
    pointers): 1.8 / 2.0 ms the first time, 1.9 / 2.2 µs cached. Interleaved with the round-5
    code in 8 process pairs (load average 21–82), the first `np.add` took 26–31 ms against
    9–16 ms. Round 6 said `compute_inputs` was unchanged; that was measured on a graph
    whose nodes never reached compiled code and is withdrawn: with nodes that reference
    compiled code (`np.add`, `np.multiply`, `math.sin`, `len`) the round-6 code costs
    1.14–1.18× per call in steady state (verifier, round 7), because each call re-derived
    every C object's identity. Round 7 caches the identity per object (keyed by `id`,
    dropped when the object dies, and re-derived when the module it depends on is
    re-registered or replaced in `sys.modules`, or, for a heap type, when its bases or
    namespace change). Round 7, interleaved fresh processes, min of 9 per variant per round
    (32 nodes, each class holding those four objects; load average 108–118, so treat
    ±10 % as noise): steady `compute_inputs` 11.1–13.0 ms against 11.5–13.0 ms for the
    round-5 code (ratio 0.93–1.07 over 4 rounds) and 12.0–15.0 ms for round 6
    (1.01–1.23 against round 5); the control graph with no compiled references
    10.7–11.3 ms against 10.2 ms (1.05–1.11). The first key in a process (class creation
    plus the first `compute_inputs`) costs 44–97 ms against 42–47 ms for round 5 and
    49–91 ms for round 6: the one-off `RECORD` index of site-packages, the loaded-image
    enumeration and the library-link check, paid once per process. The verifier's
    measurement (round 8, two runs of 4 rounds, load average 50–66) put the steady-state
    ratio at **1.04–1.18** with compiled references (3 of 4 rounds ≤ 1.08 in the steadier
    run; control 0.97–1.05): the "0.93–1.07" above was optimistic, and a residual of about
    4–8 % (0.4–0.7 ms per call of this graph) is likely. Round 8 (namespace and metaclass
    checks added; the key documents of this graph are unchanged apart from the platform
    digest): interleaved fresh processes, min of 9 per variant per round, load average
    36–47, steady state 1.02–1.40 of round 5 with compiled references while round 7 gave
    0.98–1.25 in the same runs (so the noise is large), and 1.03–1.15 of round 7 with round
    8 always measured last; with the order alternated and min of 50 calls (12 process pairs)
    round 8 is 0.89–1.14 of round 7, median 1.03, best runs 12.61 against 12.86 ms. Taken
    together the steady-state cost is the verifier's **1.04–1.18** of round 5 plus up to
    about 4 % for round 8. The identity of a compiled object is cached with the project
    extension modules it depends on, so only their namespaces are read per call; a ufunc
    (not weakly referenceable) is recomputed per call, as before. First key: 42–47 ms
    against 37–39 ms (round 5) and 35–43 ms (round 7).

    **Nodes reaching a project extension pay more (O-R9-b).** Their identity walks the
    namespace of every loaded project extension on every key computation (R8-1, R9-1 to
    R9-3). The verifier measured round 8 at about **+27 % per call** against round 7 for
    such nodes (8.2 → 10.4 ms for 32 nodes) and +10 ms on the first key. Round 9 keys
    every loaded project extension, with its namespace by value. Interleaved fresh
    processes, alternating order, min of 9 per variant per round, 32 nodes each holding a
    function of a C project extension whose namespace holds a helper and a class, with a
    second project extension loaded; same `_core` binary, load average 13.7–14.9. Steady
    `compute_inputs` was 12.53–13.15 ms against 10.90–11.34 ms for round 8 (**1.12–1.21×**,
    4 rounds), and the first key was 44.3–45.2 ms against 30.9–34.0 ms (**+11 to +14 ms**:
    the loaded extensions are listed for each class created). Graphs that reach no project
    extension are unchanged: the compiled-reference graph above ran at 0.98–1.00× round 8
    (4 rounds) and the control at 0.96–0.99× (2 rounds). Relative to round 7, a node
    reaching a project extension therefore costs about 1.27 × 1.12–1.21 ≈ 1.4–1.5× per
    call. That is the price of keying what compiled code can reach. The list of loaded
    project extensions is computed once per `compute_inputs`. Round 8 walked each
    namespace once per node; since round 11 the walk is shared by the nodes of a pass that
    declare the same `runtime_state` (below).

    That cost grew with nodes × loaded project extensions × namespace size: the verifier
    measured round 9 at 7× round 8 with 10 small extensions loaded (O-R10-b), and round 10
    walked reached and capsule-exporting namespaces once per node (about 50× round 8 with
    10 large capsule-exporting namespaces, O-R11-g). Since round 11 every loaded project
    extension's namespace is keyed (R11-1), but each is canonicalised **once per pass**
    (`compute_inputs`) for all the nodes that need it (the form does not depend on the node,
    only on its `runtime_state`), and a node's key hashes the SHA-256 of each namespace
    form, computed once per pass, instead of the form itself. Measured the same way
    (interleaved fresh processes, rotating order, min of 9; round 8 `34215de`, main
    `0c6d828` (round 10 plus #52), round 11; same `_core` binary; load average 13–16; 32
    nodes):

    | graph | steady r8 | main | r11 | r11 / r8 | r11 / main | first key r8 / main / r11 |
    |---|---|---|---|---|---|---|
    | 2 project extensions + 10 more loaded (each namespace: a helper, a 20-float list) | 9.90–10.67 ms | 11.54–11.76 | 11.01–11.68 | 1.10–1.11 | 0.95–0.99 | 31 / 46–49 / 54–60 ms |
    | 2 project extensions | 10.74–12.13 | 11.48–12.56 | 9.95–11.96 | 0.87–0.99 | 0.87–0.95 | 31–36 / 43–46 / 43–51 |
    | compiled references, no project extension | 9.36–10.49 | 10.06–10.12 | 9.83–10.56 | 1.01–1.05 | 0.97–1.05 | 25–30 / 29–30 / 28–29 |
    | control | 8.91–8.95 | 8.67–8.82 | 8.61–8.92 | 0.96–1.00 | 0.98–1.03 | 24–25 / 25 / 25 |

    The first key (class creation, outside a pass) canonicalises every loaded project
    extension's namespace once per class, so with 10 extra extensions it is 6–11 ms above
    main. (Main's first key is above round 8's mostly because main's package tree, hashed
    once per process, is larger.) It also pays the loaded-image listing once per change of
    the loaded images or `sys.modules`; the orphan check is cached under that stamp.

    **Memory of the identity caches (O-R8-d).** An entry is dropped when its object is
    collected (a weak-reference callback), and no entry refers to its own object: a
    mutable heap type's namespace snapshot stands in for the descriptors bound to the type
    (which refer to it) by their id, type and name, and Cython functions are held weakly
    where they can be. Programs that create compiled-claiming classes at run time therefore
    no longer keep every keyed class alive (500 such classes keyed and dropped: round 7
    kept all 500 alive with 500 entries; now none, and no entry left). The remaining caches
    are bounded by what the process has loaded: modules, images, files and file versions,
    and objects exposed in extension module namespaces.
  * the **globals each function's code references** (`LOAD_GLOBAL` in the bytecode,
    including nested functions and comprehensions), resolved in that function's
    `__globals__` (then the builtins), by current value. A global that is a module is
    followed through the attribute chain the code uses: `helpers.f()` hashes `helpers.f`,
    and `helpers.Model` hashes the class by content (above). Functions defined in the
    *same namespace* are followed recursively (their own referenced globals are hashed too);
    for functions of another module, the code is hashed, plus the origin when that module is
    stdlib, AeroForge or an installed distribution. This covers notebook cells, `python -c` and
    `exec` code, which have no source file, and globals rebound or mutated at run time
    (configuration dicts, constants): the next key computation sees the new value;
  * framework attributes (`type_id`, `version`, `reads`, `needs`, `solver`, …,
    `runtime_state`) and `produces` and `settings_model` (as pydantic classes, above);
  * supplementary: the source file of every module that defines a class in that MRO. It is
    read from disk the first time the module is needed after it was (re)loaded (in practice
    at node-class creation, because classes compute their identity then) and cached for
    that module object, so editing the file afterwards does not change the key of the code
    still loaded. It makes *any* edit of the module re-run its nodes, including code reached
    only dynamically. It is **not** taken at import time: a module edited on disk between
    its import and its first use (e.g. a mixin imported long before a subclass is created)
    gets the edited file's digest (R3). The code that runs is still identified by its code
    objects and referenced globals above, so what such an edit can leave unseen is limited
    to the dynamic routes listed under "still not covered". `\r\n` is normalised, so
    checkouts on different platforms agree.

  **Run-time state (`runtime_state`).** Counters, caches, locks and loggers referenced by a
  node's code would otherwise change the key on every run (mutable data) or make the node
  uncacheable (objects). A node declares their names (class attributes or globals) in
  `runtime_state: ClassVar[frozenset[str]]`; they are recorded by name only. The
  declaration is part of the identity. Declaring a name whose value affects outputs makes
  the cache serve stale results: that is the author's responsibility.

  **Uncacheable nodes:** if any hashed value cannot be canonicalised (a lock, an arbitrary
  object, a pydantic model *instance*, an object-dtype array, compiled code that cannot be
  attributed to a file, such as a ufunc made at run time, or an extension binary whose
  loaded image is not the file on disk) and
  is not declared as run-time state, `impl.code` is `null`, `impl.uncacheable` says why
  (the object's type, the class, module or function holding it, the name it is held under,
  and the advice to add that name to `runtime_state` if it does not affect results),
  and a one-off random `impl.nonce` makes the key unique. Nothing is ever ignored or
  recorded by type only. The node then always runs, is never served from the cache, its
  `ResultRecord.uncacheable` carries the reason, and `status()` reports
  `StaleReason(kind="uncacheable")`. Because its key is unique, its descendants re-run too,
  and each run stores one record that is never read again (observation O3).

  Consequences: factory-made classes that differ in any class-level value, closure value,
  metaclass attribute or referenced global, `type()`-built classes that differ only in
  `run`, and anything replaced after class creation (monkeypatching a method, a
  `cached_property`, a helper, a helper class's method in another project module, or a
  constant) all get different keys (`StaleReason(kind="implementation")`). Editing a helper
  class or an output model's validator in its own module and restarting re-runs the node
  (the 0.3 → 0.3048 m/ft case of the round-4 re-check). Upgrading an installed package that
  a node reaches re-runs it, including its C functions, ufuncs and C types (R5-2), and so
  does rebuilding a project extension. Keys do not depend on the process or
  `PYTHONHASHSEED` (sets are sorted canonically). Bytecode is specific to the Python minor
  version, so a Python upgrade re-runs nodes (deliberately: results are never reused across
  bytecode versions). A spawned process node re-imports its class from disk; if that code's
  identity differs from the key's (the source was edited after the engine imported it, or a
  global was changed at run time in the parent), the child refuses to run and the node
  fails. Before that check the child loads every project extension module the engine's
  process had loaded (by name, or from its file), because the identity of a node reaching
  project compiled code covers them (R10-1). One the child cannot load makes the node fail
  with a message naming it ("the node process could not load the project extension module
  …"). The child loads a module by name only if the name finds the parent's file;
  otherwise (another module of that name earlier on the child's `sys.path`) it loads the
  parent's file (R11-2). A node whose identity names an orphaned project extension image
  (above), which a child cannot load, fails before a child is started, with a message naming
  the binary; run it with `executor = "thread"` or restart the process. If the child still
  computes another identity, the message names the cause where it can: a project
  extension loaded in the child from another file or not loaded in the parent, or the
  child's uncacheable reason; otherwise it asks whether the source was edited (R11-2). The
  node is never run under a key that describes other code. The child
  loads the parent's extensions in name order, not the parent's import order; code whose
  behaviour depends on import order may therefore compute a different result in a process
  node than in a thread node, each under its own key (O-R11-a).

  **Still not covered — bump `version`:**
  * globals read by *functions* defined in other project modules and reached through an
    attribute chain from a module global (`helpers.f()`: `f`'s code is hashed, its own
    globals are not), or imported as a bare global (`from helpers import f`, with `f`
    calling another function of `helpers` that is edited; O-R10-d). Below a project
    extension's namespace this does not apply: functions there are keyed with their
    globals, transitively. The same module held as a value (closure, class attribute, bare
    global) is hashed with all its globals;
  * imports inside function bodies (`import x` within `run`);
  * code reached only dynamically (`globals()[name]`, `eval`, `getattr` on an object the
    walk does not otherwise reach);
  * **run-time patching** of the stdlib, of AeroForge, of an installed distribution or of a
    compiled type (a Python function assigned onto a PyO3 class, for example): such code is
    keyed by its origin or its binaries, so monkeypatching it inside a process is not seen
    (editing, rebuilding or upgrading it between processes is);
  * **hand edits of *other* files of an installed distribution.** A module is verified
    against `RECORD` only for its own file; `RECORD` does not change on a hand edit, so a
    hand-edited sibling module that an origin-keyed module calls is not seen. Reinstall
    instead of editing installed files. (A hand-edited module that a node reaches itself is
    project code and hashed by content.)
  * **a Python module keyed by origin and changed on disk between its import and the first
    key computation that reaches it**: an installed distribution upgraded in a running
    process (`pip install -U` in a notebook kernel), or an AeroForge source file edited. The
    key then names the new `RECORD` or package tree while the old code runs, and the old
    code's result is stored under that key, **where later processes find it: restarting
    afterwards does not help**. Restart *before* computing keys after an upgrade or an edit;
    otherwise bump `version` or delete `results/`. (Extension binaries are checked against
    the loaded image, above; project Python code is keyed by its code objects, so its
    edits in this window are seen.) The loaded-image check itself does not run where the
    image cannot be read: not CPython, or an image that is not Mach-O, ELF or PE (a PE image
    whose check cannot be made makes the node uncacheable instead);
  * **a loaded binary overwritten in place** (the same inode: `cp` onto an existing file,
    `open(path, "r+b")`), instead of being replaced by a new file. On Linux the read-only
    pages in memory then show the new bytes while the writable pages already copied keep
    the old ones, so the loaded-image check compares equal (with or without a build-id;
    checked in Docker) although the process keeps the old `.data`. Overwriting a loaded
    library in place is undefined behaviour for the running process; compilers and
    installers replace the file. (On macOS, code signing kills a process that pages in a
    modified signed page.);
  * Python code and data that compiled code reaches **other than** through the namespace
    of a loaded project extension module or a compiled class's own namespace (R8-1, R9-1
    to R9-3): an `import` executed inside a compiled function at call time
    (`PyImport_ImportModule`), an attribute looked up on another object, or a Python
    callable handed to it at run time, which is keyed only where the node itself reaches it
    (a value it holds, a global its code references). Globals of a project extension
    module that other code replaces at run time are run-time patching (above);
  * **values a project extension copies into C statics at module start-up** (R9-2): in
    Cython, `from consts import GAIN as _G`, `cdef double G = _G`, `del _G`. The value then
    lives only in C memory, which cannot be observed from Python. Keeping such values as
    module globals helps: every loaded project extension's namespace is keyed (R11-1),
    including the namespace of an extension that copies a value into *another* extension's
    C static at start-up. Bump `version` when such values change;
  * **C variables of a cffi `Lib` set at run time** (`lib.gain = 3`, in a helper module at
    import): the value lives in C memory, and only the binary is keyed. Bump `version` when
    such a value changes;
  * **process-global library state set at import** (O-R11-c): `np.seterr`, the `decimal`
    context, the locale, the floating-point rounding mode. None of it is keyed; bump
    `version` when it changes;
  * a project extension whose binary has an untagged suffix (`.so`, `.pyd`) and that left
    `sys.modules`: it is not recognised as an orphan (above), so it is not keyed at all;
  * capsules of **installed** extensions (numpy's C API via `cimport numpy`) reached only
    from project compiled code: the installed module is keyed only when it is in a
    project extension's namespace or the node reaches it otherwise. Upgrading such a
    distribution without rebuilding the project extension is an ABI break anyway;
  * libraries an extension **opens at run time** (`dlopen`, `LoadLibrary`, ctypes) rather
    than links, weak dependencies that are not loaded, and libraries of the operating
    system (`/usr/lib`, `/System`, `/lib*`, `/usr/lib*`, `%SystemRoot%`, which on Linux
    includes distribution-packaged Python modules under `/usr/lib/python3`) are not keyed:
    an operating-system update is not seen. A library bundled in a distribution and listed
    in its `RECORD` is covered by the `RECORD` hash, so a hand edit of it is not seen (as for
    any installed file). Where the loaded images cannot be listed (not CPython), linked
    libraries are not keyed;
  * file digests are cached per process by `(path, inode, device, size, mtime_ns,
    ctime_ns)`: a rewrite that keeps all six (same size, a file system whose timestamps
    are coarser than the two writes) is not seen until the next process. APFS, ext4 and
    NTFS record nanosecond or 100 ns timestamps;
  * modules whose metadata lists files without hashes, or no `RECORD` at all (some system
    packages), are hashed as project code: sound, but their internals may hold objects
    that cannot be canonicalised, which makes the nodes reaching them uncacheable;
  * a distribution installed into or removed from a `sys.path` directory *within* a
    process after the first key computation that indexed it is seen only if the
    directory's `mtime_ns` changed (installers add or remove a `*.dist-info` directory,
    which changes it);
  * solver internals (covered by the solver id/version).

  Within one module the module digest also covers the dynamic routes as long as the file is
  not edited between import and first use (R3, above).

  `model_post_init` runs on every rebuilt instance (see "Outputs" below), so a
  `model_post_init` with a **side effect** (a file append, a counter, a log line) repeats
  it on every cache hit, restore and `result()`, not only when the node runs.

  Why the schema went from `/2` to `/3`: `/2` hashed class source once at class creation
  and let the three cases above share keys (re-check finding C1), so no `/2` result may be
  reused. Why `/3` → `/4` (fix round 4, R4-1 to R4-3): `/3` hashed classes from other
  modules by name, enum classes by member values only, pydantic classes by JSON Schema
  only, builtin and ndarray subclasses as their base type, and dicts sorted by key. Code
  that behaves differently could therefore share a `/3` key, so no `/3` result may be
  reused; `explain()` reports such a record as an implementation change. Cost:
  `compute_inputs` on the 32-node test graph takes 11.8 ms (median of 20, bound 50 ms;
  `/3`: 5.3 ms). Why `/4` → `/5` (O-R4-d): the key document is unchanged, but `/4` engines
  validated a returned `produces` instance a second time before storing it, so a stored
  `/4` output may carry a value-transforming validator applied twice (10 ft → 0.9290304 m
  instead of 3.048 m). No `/4` result may be reused; see "Outputs are validated exactly
  once" below. Why `/5` → `/6` (fix round 5, R5-1, R5-2, R5-5, R5-6, R5-3): `/5` keyed a
  module beside a stale `*.egg-info` as installed (R5-1); keyed C functions and ufuncs by
  name and walked PyO3-style heap types like Python classes (R5-2); gave `set` and
  `frozenset`, `dict` and `mappingproxy`, `nan` and `-nan` one tag each (R5-5). Code that
  behaves differently could share a `/5` key. `/5` records may also hold dict outputs in
  sorted rather than produced key order and `-0.0` stored as `0.0` (R5-3). No `/5`
  result may be reused. Why `/6` → `/7` (fix round 6, R6-1 to R6-3): `/6` keyed a C type
  whose `__module__` read `builtins` or a stdlib module by the interpreter version, and one
  naming another extension module by that module's binary, so rebuilding a PyO3 extension
  whose classes omit `module = ...` served the old result (R6-1); it keyed an installed file
  by the first distribution whose `RECORD` listed it (R6-2); and it gave NaNs that differ
  only in payload one key (R6-3). No `/6` result may be reused. Why `/7` → `/8` (fix round
  7, R7-1 to R7-5): `/7` keyed every heap type whose own code pointers lie in the
  interpreter (every `type()`-made class of an extension, hence every Cython-compiled
  Python class, and a C type with a generic `tp_getattro`) by the Python version alone, so
  a rebuilt project Cython module or an upgraded pandas or pyarrow served the old result
  (R7-1); it keyed a function of an old image by the module now registered for its file
  (R7-2); it left a C type's bases out of its key (R7-3) and the shared libraries an
  extension links (R7-4); and it keyed a complex number by `repr`, which prints every NaN as
  `nan` (R7-5). No `/7` result may be reused. Why `/8` → `/9` (fix round 8, R8-1 to R8-3):
  `/8` keyed compiled code of a project extension by its binary alone, so editing the
  project Python helper a Cython module imports, or a Python function a compiled class
  holds, served the old result (R8-1); it keyed only the node class's own metaclass, not
  that of a class the node reaches (R8-2); and on Linux it keyed a library matched by file
  name although another file matched by `DT_SONAME` (R8-3). No `/8` result may be reused
  Why `/10` → `/11` (fix round 10, R10-1 to R10-4): `/10` read the namespace of every
  loaded project extension, so one value without a canonical form anywhere made every node
  reaching a project extension uncacheable (R10-2); a function inside a container below a
  namespace was keyed without the globals it reads (R10-3); and a capsule callee whose
  module is a `ModuleType` subclass or left `sys.modules` was not keyed (R10-4). No `/10`
  result may be reused. Why `/9` → `/10` (fix round 9, R9-1 to R9-4): `/9` kept from a project extension's
  namespace only plain Python functions, classes and modules, so editing a helper wrapped
  in `lru_cache` or `partial`, a callable instance, data imported from a Python module, or
  another project extension's compiled function served the old result (R9-1, R9-2); it
  keyed only the extensions a namespace names, not one called through a Cython `cimport`
  capsule (R9-3); and it left the node class's meta-metaclass out (R9-4). No `/9` result
  may be reused
  (`test_graph_fix4d.py::test_key_schema_is_v11_and_older_records_are_never_served` runs a
  `/5` to a `/10` engine against a persistent store and checks that the `/11` engine
  executes every node again).
* **Unique type_ids.** The first class that declares a `type_id` owns it; a graph containing
  a *different* class that declares the same `type_id` is rejected with `GraphError`.
  Subclasses that inherit the `type_id` (e.g. a version bump) are allowed and keyed
  separately through `impl`.
* **Validated inputs.** Mappings passed to `run/status/compute_inputs/impact/result` are
  validated and migrated through `model_loader` (default `load_aircraft`), so a dict and the
  equivalent `Aircraft` give identical keys and nodes only see canonical SI values.
  `model_loader=None` declares mappings already canonical (generic documents, tests).
  With a `model_loader`, a pydantic model instance is dumped and goes through the loader
  like a mapping, so an unvalidated instance (`Aircraft.model_construct(...)`,
  `model_copy(update=...)`, attribute assignment) cannot inject raw values such as
  `"80 kg"`, and an instance of any other model class is validated as the engine's model
  type (`Aircraft` by default) or rejected before any node runs (R4). The loader is the
  only validation on that path; for an already validated `Aircraft` it re-runs validators
  that leave its canonical dump unchanged (tested fixed point). With `model_loader=None` an
  instance is **not validated again** (O-R4-d: a value-transforming validator would be
  applied twice): its dump is checked against its own schema by `restore_outputs` (types,
  constraints, `extra`, without user validators), which still rejects an unvalidated
  instance holding raw values.

* Read patterns are expanded against the model's canonical JSON; each matched subtree is
  included verbatim, so a change anywhere inside a read subtree, or a new match (e.g. a new
  wing under `/geometry/wings/*`), changes the key. Changes elsewhere do not.
* Upstream *keys* (not outputs) enter the key, so the entire stale set is computable before
  executing anything, and a change propagates exactly to descendants.
* `seed` is included only for `uses_seed` nodes; it is derived from `(base_seed, node name)`
  by SHA-256 (u64), independent of scheduling and worker count.
* The node *name* is not in the key: identical computations share one stored result.

## Round-11 limitations of the cache key (resolved)

The round-11 re-check of #18 found five limitations, accepted for that merge and fixed in
[issue #50](https://github.com/bradwasf/aeroforge/issues/50) (key schema `/12`). The
reproducers are in `tests/verify_model_r11_keys.py`, and none of them is an expected failure
any more.

* **R11-1 — state of an unreached project extension used through a reached one (was
  stale).** Every loaded project extension is now keyed by binary and namespace, whether or
  not the walk reached it ("Compiled code" above). A value without a canonical form there
  makes nodes that reach compiled project code uncacheable, naming it; `runtime_state`
  restores caching.
* **R11-3 — sentinel identity (was stale).** A bare `object()` is keyed by the order in
  which the walk met it, so `_B = _A` and `_B = object()` give different keys. Aliasing of
  mutable values in general is still not keyed (O-R11-b).
* **R11-4 — namespace of an orphaned capsule exporter (was stale).** A loaded project
  extension image whose module left `sys.modules` makes the node uncacheable, naming the
  binary.
* **R11-2 — misleading failure message of a process node.** A process node whose identity
  names an orphaned image fails before a child starts, with a message naming the binary. A
  child loads a project extension from the parent's file when its name would find another
  module, and an identity mismatch names the extension that differs.
* **R11-5 — numpy functions made a node uncacheable.** numpy's dispatchers have a
  canonical form ("Compiled code" above). Measured on a strip-theory span-load node
  (`np.linspace`, `np.interp`, `np.trapezoid`, `np.mean`, `np.sum`, `np.dot`): the second
  run is now a cache hit, about 10× faster than re-running it (1.2 ms instead of 12.2 ms;
  minimum of 9 fresh processes). Class creation costs 2.6 ms more (38.5 → 41.1 ms).

## Staleness and explanations
`status()` and the `stale` event explain *why* by comparing the current key document with the
one stored in the node's previous record (`results/refs/graph.<graph_id>.heads.json` remembers
the last key per node name, so explanations survive restarts): `never_run`, `model_changed`
(exact changed JSON-pointer paths, found by structurally diffing each read slice),
`upstream_changed` (roles), `node_version`, `implementation` (same type and version, different
code), `uncacheable` (always runs), `settings` (paths), `solver`, `seed`, `other`.
`impact(old, new)` gives the same explanation between two models without touching the store.

## Execution
* Topological scheduling; up to `max_workers` nodes run concurrently on a
  `ThreadPoolExecutor`. `executor = "process"` nodes run in a dedicated spawned child process
  (managed by their pool thread) so timeouts and cancellation can kill them; a
  `ProcessPoolExecutor` cannot kill a single task.
* Outputs are validated against `produces` and must be finite; invalid outputs fail the node.
* **Outputs are validated exactly once (O-R4-d).** A returned mapping is validated by
  `produces.model_validate`; a returned `produces` instance was validated when the node
  built it and is not validated again. The record stores that instance's JSON dump. Every
  later instance (the upstream value given to consumers, a cache hit, a restart, a process
  node's result, `result()`) is rebuilt from the stored JSON by `restore_outputs`. It
  compiles the `produces` core schema with every user-written before/after/wrap validator
  removed, so pydantic still converts JSON back to Python types (nested models, enums,
  tuples, `Path`, ...) and enforces types, constraints, per-model config and `extra`, but no
  value-transforming validator runs a second time. `model` nodes become their field schema
  followed by `model_construct`, because pydantic-core would otherwise reuse the class's
  prebuilt validator. Two checks make the rebuild exact. The rebuilt instance must dump to
  exactly the stored JSON, **key order and the sign of zero included**. At the node
  boundary it must also equal the returned instance: same types and values at every level,
  private attributes included, float bit patterns (`-0.0` is not `0.0`), dict key order,
  and for datetimes and times the same wall-clock fields, `fold` and time-zone object
  (R5-3). A failure of either check fails the node with `OutputRoundTripError`, so no
  record is written.
* **Stored outputs keep their produced form (R5-3).** Outputs are stored in the exact
  JSON form (`aeroforge.model.canonical.exact_json`): object keys in insertion order and
  `-0.0` kept. Sorting happens only in the canonical form used for keys and ids, never in a
  stored value, so a consumer, a cache hit, a restarted process and `result()` see a dict
  in the order the node produced it (a left-to-right sum is bit-identical fresh and
  cached; `test_graph_fix5.py`, nested dicts included). JSON can restore a datetime's UTC
  offset but not its zone: it restores pydantic's `TzInfo`. A `ZoneInfo` datetime would be
  served with a fixed offset (wrong for other dates), and a `datetime.timezone` one with a
  different `tzname()`, so such outputs **fail at the boundary** with
  `OutputRoundTripError` instead of being served changed. Naive datetimes and datetimes
  whose zone is a pydantic `TzInfo` (parsed from an ISO string) round-trip exactly. A validator
  wrongly kept or removed by the library-or-user test (pydantic, pydantic-core and stdlib
  callables are kept) therefore fails loudly and never yields a wrong value. Output models
  the rebuild cannot reproduce are rejected: a non-idempotent plain validator, state set
  by a validator in a private attribute, or a `model_post_init`/`__init__` that changes
  values. Compute derived state in `model_post_init` or a `computed_field` instead:
  `model_post_init` runs once per instance, rebuilt instances included, so private state it
  derives (e.g. a `PrivateAttr(default_factory=dict)` it fills) is re-derived on every
  restore while validators still run exactly once (R5-6). Frozen models restore the same
  way. A **side effect** of `model_post_init` (writing a file, counting, logging) therefore
  repeats on every rebuild: a cache hit, a consumer's copy, a restart and `result()` each
  run it again (one call per instance built). Keep `model_post_init` free of side effects.
* **Failure** (exception, invalid output, timeout, unresolvable solver) is recorded as a
  `ResultRecord(status="failed")` in the failure store; all descendants are reported
  `blocked` with `blocked_by`, and never run on stale inputs. Failures are not cached: the next
  run retries.
* **Timeout** (`NodeSpec.timeout_s` or `node.timeout_s`) counts from the moment the node
  actually starts. Thread nodes are cancelled cooperatively (`ctx.check_cancelled()` raises);
  process nodes are terminated.
* **Cancellation**: set the `cancel` event passed to `run`. Scheduling stops, running nodes are
  signalled (process nodes killed), and unfinished nodes are reported `cancelled` (not stored
  as failures). `run` returns without waiting for cooperative threads to exit.
* `ctx.read`/`ctx.match` only expose declared read subtrees (`UndeclaredReadError` otherwise),
  which keeps cache keys sound.
* Each context holds **private deep copies** of its read slices and of every upstream output
  (`model_copy(deep=True)`), and the input hash is computed before the node starts, so a node
  that mutates what it was given cannot alter the cache-key document, the stored record, or
  what sibling consumers see. Process nodes get copies by pickling.
* `ctx.workdir` is a per-execution scratch directory under the engine `workdir` (`runs/` for
  projects), created on first use and deleted after success; kept after failure for debugging.
* **Per-node limits (T19).** `NodeSpec(limits=NodeLimits(cpu_seconds=, memory_bytes=))`,
  with `Engine(default_limits=)` filling unset fields and capping set ones: a node's own
  limit can only tighten a default unless `Engine(allow_limits_above_default=True)`. A node
  with any limit runs in its own
  spawned process (same key, same outputs), its process tree is sampled every
  `Engine.limit_poll_s`, and on a breach the tree is killed and the node fails with
  `aeroforge.portable.ResourceLimitExceeded` (the `failed` event carries `limit`). Limits
  are not part of the key. The child process now also sends `note`, `start`, `ckpt`
  and (POSIX, with a CPU limit) `reaped_cpu` messages before its result. See [execution.md](execution.md).
* **Checkpoints (T19).** A cacheable node gets `ctx.checkpoint` (`None` when uncacheable):
  state saved under `refs/ckpt.<key>` (deleted with `delete_ref` once the result is stored)
  and resumed by the next run of the same key, bit-identically for `fold`/`map`.
* **Remote nodes (experimental).** `NodeSpec(remote=True)` with `Engine(remote=WorkerClient)`
  runs the node on an `aeroforge-worker`; see [execution/worker.md](../execution/worker.md).

## Result records
`ResultRecord`: key, node name/type/version, status, outputs (SI JSON, exact form: produced
key order, `-0.0` kept), units per output
pointer, provenance class, fidelity, solver identity, input hash (sha256 of the read slices),
full key document (`inputs`, for reproducibility), seed, start time, wall time, warnings,
validity-domain flags (`ctx.flag_domain`), error info, and `uncacheable` (reason, or null).

## Accuracy
A node reports error bars per output with `ctx.report_accuracy(output, *, numerical_error=,
numerical_error_method=, model_uncertainty=, model_uncertainty_source=, validity=,
validity_basis=)`. Its arguments:
- `output` is a pointer such as `"/cl"` and must be a key of the record's units map. The engine rejects unknown keys.
- Both error values are absolute half-widths in the output's SI unit and must be ≥ 0 and finite.
- `None` means unquantified, which is never treated as 0.
- A numerical error needs a method, and a model uncertainty needs a source.
- `validity` is `validated` or `unvalidated` (default `unvalidated`). `validated` needs a `validity_basis`.

The values are stored as `ResultRecord.accuracy: {pointer: Accuracy}`. They are not part of
the cache key: they are a property of the computation, not an input. `aeroforge.service`
derives the user-facing fields from them: total uncertainty (the linear sum), uncertainty
status, and the domain-flag override to `unvalidated`. See
[service.md](service.md#numbers-shown-to-users).

## Invariants (tested)
1. Same model + graph + node code + solver versions ⇒ same keys ⇒ zero executions on re-run, also across
   engine restarts (persistent store).
2. Changing a value re-executes exactly the nodes whose read slices contain it and their
   descendants (execution counts asserted); reverting the model hits the cache.
3. `result()` never returns a value computed for different inputs.
4. A failed, timed-out or unavailable node blocks all descendants.
5. Topological order and seeds are deterministic and independent of `max_workers`.
6. Independent nodes really run concurrently (barrier test).
7. Distinct node implementations never share cached results (within the identity rules of
   key schema /11; uncacheable nodes never share a key at all); nodes cannot corrupt their
   recorded inputs or other nodes' upstream values (verify_* suites, `test_graph_key3.py`,
   `test_graph_fix4.py`, `test_graph_fix5.py`, `test_graph_fix6.py`, `test_graph_fix7.py`,
   `test_graph_fix8.py`, `test_graph_fix9.py`, `test_graph_fix10.py`).
8. A node's output validators run exactly once, when the output is produced. This holds on
   the fresh-run (thread and process), cache-hit, restart and notebook paths. Consumers,
   cache hits and `result()` all see the instance the node produced, dict key order and
   float bits included (`test_graph_fix4d.py`, `test_graph_fix5.py`).

## Limits
* Thread nodes that ignore `check_cancelled()` keep their pool thread until they return; the
  run still completes (they are marked failed/cancelled), but the interpreter waits for them
  at exit. Long or untrusted work belongs in `executor = "process"` or a subprocess adapter.
* Process nodes pay spawn start-up (hundreds of ms); node classes, settings, upstream outputs
  and solver adapters must be picklable/importable.
* Two engines may execute the same stale node concurrently (no cross-engine work claiming);
  results are identical by construction and the store is write-once, so this only costs time.
  The heads ref (used only for explanations) is merged under the store lock
  (`update_ref`: thread lock + advisory `flock` on `results/.lock`).
* Process-level safety of the filesystem store relies on atomic renames and advisory `flock`
  (POSIX, local filesystems).
* Resource limits for subprocess solvers: the adapter's `SubprocessLimits` (portable since
  T19), and the node's `NodeLimits`, which cover the node's whole process tree, solver
  subprocesses included.
* The result store is integrity-checked, not authenticated. Its content hash covers the
  record's exact JSON (key order and the sign of zero included), and every read checks the
  envelope key, the record's own `key` field (inside the hashed content) and the hash
  against the key asked for; the engine checks the record key again for every store. A
  record edited without updating its content hash, and a record copied over another key's
  file with only the envelope key edited (R5-4), raise `CorruptResultError`, and so does a
  `NaN`, `Infinity` or `-Infinity` token in a stored file, which no stored record can
  contain (R6-6). Nesting is bounded explicitly: a record nested deeper than
  `results.MAX_DEPTH` (200 levels of arrays and objects, envelope included) is refused when
  stored (`ValueError`) and raises `CorruptResultError` when read, before it is parsed
  (R7-7; the parser would otherwise exhaust the interpreter's recursion limit and raise
  `RecursionError`). A record edited *and* re-hashed
  is still validated against `produces` (types, constraints, `extra`, exact round-trip),
  and a failure raises `CorruptResultError`. A re-hashed value that passes those checks is
  served, though, because user validators are not re-run on stored outputs (that would
  apply transforms twice). Anyone who can write `results/` can also edit the project's
  code, and the store has no secret to sign with.
* A rebuilt output instance has every field in `model_fields_set` (the JSON does not
  record which fields were set explicitly); values and types are exact.

## Companion: project store trust and integrity (`aeroforge.project`)

* **Approval boundary.** `Project.approve(rev, capability)` requires a
  `HumanApprovalCapability` (`aeroforge.project.authority`). It cannot be constructed directly,
  pickled to another process, or minted in agent context. The HTTP API/CLI mints it from the
  authenticated local user session (identity is never a request parameter). The MCP server
  calls `enter_agent_context()` at start-up; agent context is latched for the life of the
  process (clearing the environment variable or reloading the module does not leave it, and
  no API leaves it). Refused attempts are logged as `approval_refused`: in `approve()` (no
  capability, agent context) and in `commit(approve=...)` (no capability, `ai_agent`
  author; `revision` is null). Logging is best effort: the refusal is raised even when the
  log cannot be written (e.g. it is damaged).
* **Approvals are bound to the log and to the project.** `Project.create` stores a random
  project id in `project.json` (`id`). Every log event carries it (`"project"`, so it is in
  each line's chained hash input) and every approval record carries it, and both are
  checked: a line or an approval record from another project does not verify.
  `approve()` first appends a `revision_approved` event that carries the full record and its
  SHA-256 (write-ahead), then writes the readable copy `approvals/<rev>.json`.
  `approval()`/`status()` accept an approval only with a matching entry in the verified log
  and a record of this project. A hand-written, copied or edited approval file raises
  `ApprovalIntegrityError` (a `RuntimeError`) and the revision is never reported as approved.
  A crash after the log entry leaves the revision approved (the log is authoritative), and
  the next `approve()` restores the copy. A human re-approving replaces an unconfirmed file
  (`replaced_unverified_record` in the event). `log_event()` refuses the store's own event
  names and any name or field name that is not an exact `str`, so the API cannot forge
  approval entries. Entries that log only the record's hash still verify against their file
  (which must carry this project's id).
* **In and out of scope.** Approval integrity holds against any actor using
  AeroForge's APIs, MCP tools or project files through normal operations, including
  reading, writing, copying and text-editing files in the project directory. It does
  **not** hold against code executing under the same OS account: such code can mint a
  capability, reset the agent-context latch (`object.__setattr__` on the private state,
  which cannot be prevented or reliably recorded from inside the process), or compute
  SHA-256 to rebuild the unkeyed chain, announce a forged line in `log.head` and write
  matching entries, or rewrite any file. An actor who can compute hashes over the files is
  treated as such code.
* **Tamper-evident, crash-consistent log.** Each `log.jsonl` line carries `prev` = SHA-256
  of the previous line and the project id. `log.head` holds the hash of the last adopted
  line, optionally followed by the hashes of lines *announced* for appending. Every append
  is three steps: `log.head` announces the new line's hash (`<tip> <next>`), the line is
  appended and fsynced, then `log.head` moves to it. The event precedes the effect it
  describes (revision file, head move, approval copy), so after a crash in an ordinary write
  an event may lack its effect, never the reverse. The **head move** is written *inside*
  the announcement window: `head_moved` is announced and appended, then `project.json` is
  written, then `log.head` moves (R4-5). After a completed move, `project.json` `head` must
  therefore equal the head the log last recorded. Only while the `head_moved` line is still
  pending may it name the move's `previous`; recovery then completes the move and records
  `complete_head_move` (with `head` and `previous`) in its `log_recovered` event.
  **Creation** is write-ahead too (R4-6): `Project.create` writes the `project_created` line
  to `log.creating` first, then `project.json`, then moves the line into `log.jsonl`
  (announce, write, move) and deletes `log.creating`. Recovery completes a creation
  interrupted after `project.json` and records `complete_creation`. A crash before
  `project.json` leaves no project; `create` can simply be run again. `create` refuses a
  directory that holds `log.jsonl` or `log.head` without `project.json`. On open, read and write, recovery runs
  under the project lock and adopts only what the store itself could have left in its
  crash window: lines after the tip must be exactly the announced ones (so producing one
  needs SHA-256), chain correctly, belong to this project, and agree with the disk
  (`revision_created`: the file, if present, matches its id; `head_moved`: the revision
  exists and `project.json` names one side of the move; `revision_approved`: the record is
  this project's, matches the event's hash and any approval file; `project_created`: first
  line only). `log_resealed` is **never** adopted by recovery. After recovery, `project.json`
  must agree with the log (R4-4, R4-5): its `name` and `created` must equal the
  `project_created` event's `name` and `ts`, or those restated by the last `log_resealed`.
  Its `head` must equal the target of the last `head_moved`, of a `log_recovered` that
  completed a move, or of the last `log_resealed` (`null` after `project_created`). A
  `project.json` edited or copied onto another project's log, and a log copied under
  another project's `project.json` with the same id, are therefore damage. Revision file
  names that differ from the canonical `<64 hex>.json` only by case (`<ID>.json`,
  `<id>.JSON`) are damage on every file system (R4-7): on a case-insensitive one they would
  be read as that revision without its `revision_created` event. An announced line that is
  unterminated is completed; an unparsable tail (torn append) is removed. Repairs are
  write-ahead: the `log_recovered` record is announced first, and a repair that changes
  bytes is written together with its record in one atomic replacement of `log.jsonl`, so no
  repair is ever on disk without its record. Everything else is damage: `verify_log()`,
  `events()` and `status()` raise `LogIntegrityError`, and **every write fails closed** with
  a hint naming the recovery commands. Readers without write access (no project lock)
  verify read-only and tolerate pending crash leftovers without repairing.
* **Recovery commands.** `python -m aeroforge.project verify-log <project>`, `recover-log`
  (explicit crash recovery) and `reseal-log --yes [--note]`. Resealing is human-only and
  refused in agent context. It keeps the trustworthy prefix: up to the line `log.head`'s
  first token names, minus the line before a chain break, or minus an unanchored last line
  (a line of another project ends the prefix like a chain break). It is write-ahead: it
  writes the archive `log.jsonl.broken-<UTC>` first, then announces the `log_resealed`
  line in `log.head`, whose first token is now the **kept prefix's tip** (so a retry keeps
  the same prefix), then atomically replaces `log.jsonl` with the kept prefix plus that
  event, then moves `log.head`. The event records the archive and `old_head`, adopts
  revision files that lack events, and restates `project.json`'s `name`, `created` and
  `head`, which the identity and head checks use from then on. `old_head` is the first
  token of `log.head` as this attempt read it: after a crash at the announcement step, the
  retry records the kept prefix's tip, not the value the first attempt saw (round-4
  observation O-R4-c). The archive holds the damaged log byte for byte either way.
  If a crash interrupts the last step, the log reports damage until a human runs
  `reseal-log` again, which completes the pending event instead of resealing anew.
  Approvals whose entries were dropped are rejected until a human re-approves them.
* **Truncation and known limits (m3).** Every revision file must have a `revision_created` event (or be
  adopted by a reseal), so truncating the log, even with a consistent `log.head` rewrite,
  or deleting both files is detected as long as it removes a revision's event. So is
  dropping trailing events after which the log's last recorded head is no longer the
  current one (fix round 4). Because the hashes are unkeyed and not anchored outside the project,
  the following file-edit operations (without computing hashes) remain undetected:
  - dropping trailing events that create no revision and leave the last recorded head unchanged
    (`revision_approved`, which only invalidates the approval — the safe direction;
    `approval_refused`; service events; a move away from and back to the same revision)
    together with a `log.head` rewrite, or restoring an older snapshot (rollback) of `log.jsonl`,
    `log.head` (and `project.json` across a head move);
  - deleting `log.jsonl` and `log.head` of a project that has no revision files and no head;
  - replacing the entire project directory (including `project.json`) with another project;
  - **twins** (two directories sharing `id`, `name`, `created` and `head`, e.g. from `cp -r`):
    a line appended to one copy that moves no head can be copied with `log.head` into the other
    (copy a project by creating a new one and committing the model, not by copying its directory);
  - moving `log.head` back and re-announcing existing lines (adds only a noisy `log_recovered`
    record, approving nothing), or inserting blank/whitespace lines (skipped by the parser);
  - deleting an approval copy (the log remains authoritative and `approve()` restores it) or
    deleting a revision file (an event without its effect is a valid crash state, though reading
    that revision fails).
  Anyone who can run code as the owner can rebuild a consistent chain; that case is out of scope,
  and OS-user separation below is what prevents all of these.
* **Durability.** `append_line` fsyncs the file (and the directory entry when it creates
  the file), and `atomic_write` fsyncs the temporary file and the directory (POSIX). `os.fsync` maps to `_commit` on Windows; Windows has no directory fsync.
  Cross-process locking uses `fcntl.flock` (POSIX) or `msvcrt.locking` (Windows; not
  exercised by the test suite).
* **Stray files** in `revisions/` (backups, sync-conflict copies) are skipped by `revisions()`
  and listed by `stray_revision_files()`.

## Deployment: separating AI agents from approval power
Library checks cannot stop code that runs as the project owner. For real separation, use the
OS:

1. Run the AI agent's own tools (its shell, file editing, code execution) under a dedicated
   OS user, e.g. `aeroforge-agent`. That user gets **read** access to the project directory
   (or none) and **no write access** to `approvals/`, `log.jsonl`, `log.head`, `.lock`,
   `project.json` and `revisions/`.
2. Agents change projects only through the AeroForge MCP server. It runs as the project
   owner, calls `enter_agent_context()` at start-up, and exposes no tool that runs arbitrary
   code or takes an actor identity.
3. Humans approve through the HTTP UI or CLI, running as the project owner outside agent
   context.

Example (POSIX; run by the owner, adapt to your system — AeroForge installs nothing
system-level): `chmod -R go-w <project>` and, if the agent user must read the project,
`chgrp -R <group> <project> && chmod -R g+rX <project>` with `aeroforge-agent` in that
group only. On Windows, `icacls <project> /grant aeroforge-agent:(OI)(CI)RX` and no
`W`/`M` rights. A read-only agent user can still run `verify-log`: without the project lock
it verifies read-only and repairs nothing.
