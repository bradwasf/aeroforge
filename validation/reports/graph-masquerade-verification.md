# Verification: PR #52, graph objects that pass for modules (head 88b93e4)

Independent re-check of `fix/graph-masquerading-modules` on `verify/graph-masquerade`.
Scope: the masquerading-module crash and the keys of the new cases only. Known limitations
R11-1..R11-5 (issue #50) are out of scope.

## Expectations (written before testing)

| # | Expectation | Pass | Fail (blocking) |
|---|---|---|---|
| E1 | No code path in `python/aeroforge/graph/` treats a non-module as a module | every `isinstance(.., ModuleType)`, `sys.modules` read/walk, `__dict__` read on a module and `module_def_address` call is guarded by a real-type check (`issubclass(type(x), ModuleType)`) or reads only `__name__`/identity | a site where a masquerading object reaches `_module_dict`, `.__dict__` as a module namespace, or raw-memory reads |
| E2 | Original crash reproduces on `origin/main` and is gone on 88b93e4 | fresh process: `import argon2`, then define a `Node` subclass: `TypeError ... '_cffi_backend.Lib'` on main, no error on head | head still raises |
| E3a | Project-built cffi `Lib` (API mode, compiled with `cc`): rebuilding with a changed C body changes the key | key(v1) != key(v2), results differ accordingly; or node uncacheable | same key, different result |
| E3b | Synthetic pretend-module whose class attribute changes | key changes, or node uncacheable | same key, different result |
| E3c | `ffi.dlopen()` `Lib` | uncacheable, reason names the library | cacheable |
| E4 | No regression | full `scripts/check.sh` ends with "All checks passed"; counts comparable to the PR's (3546 passed / 45 skipped / 45 xfailed + my new tests) | any failure that also fails on rerun alone |

Non-blocking findings go in the follow-up list.

## Results

**Verdict: BLOCKED** (stop rule (b): stale key). Two stale keys for project-built cffi
extensions, same root cause. The argon2 / cryptography crash itself is fixed.

| # | Result | Evidence |
|---|---|---|
| E1 | **PASS** | Every `isinstance(..ModuleType)` is gone from `graph/` (`_is_module` = real type); every `sys.modules.get` goes through `_registered_module`; the walks (`_loaded_extension_modules`, `_orphan_project_images`, Cython `__globals__` owner, `_module_code_identity` name fallback, which compares by identity and then re-checks with `_registered_module`) skip masqueraders; every `_module_dict` / `.__dict__` read on a module and every `module_def_address` caller receives a module from one of those (and `module_def_address` checks the real type itself). The `_referenced_globals` attribute chain stops at a non-module, and the value is canonicalised as an object. |
| E2 | **PASS** | Fresh process, `import argon2; PasswordHasher().hash(..)`, then define a node: main's `graph/` (overlay of `origin/main` `python/` + this tree's `_core.abi3.so`) raises `TypeError: descriptor '__dict__' for 'module' objects doesn't apply to a '_cffi_backend.Lib' object`; 88b93e4 defines the node and keys it. Same with `cryptography==51.0.1` (`ed25519` import registers `_openssl.lib`): main raises the same `TypeError`, 88b93e4 is fine. An unrelated node's key is identical before and after the masquerading import (`test_argon2_password_hashing_then_node_classes_and_keys`, `test_cryptography_openssl_lib_does_not_crash_and_key_covers_or_refuses`). |
| E2+ | **PASS** | cryptography 51.0.1 (installed temporarily with `uv pip install` into this worktree's venv, removed again with `uv sync` before the gate; pyproject/lock untouched): a node signing with `Ed25519PrivateKey` is cacheable and keyed by the `cryptography` distribution (the Rust binary holding `_openssl`); a node reading `sys.modules["_openssl.lib"]` directly is uncacheable: "the cffi library '_openssl.lib' is not the ``lib`` of a loaded extension module ...". `tests/verify_graph_masquerade.py` with cryptography installed: 9 passed, 3 xfailed (both files). |
| E3a | **FAIL (blocking)** in two variants; PASS in the direct one | Direct: rebuilding `_vmc` with a changed function body, then a changed `#define` constant, changes the key of `lib.f`, `bound = lib.f`, `from _vmc.lib import f` and `lib.K` (3 distinct keys each; `test_project_cffi_rebuild_with_changed_c_body_changes_every_key`). **Stale 1:** `_vmc` links a project `libvmcore.dylib`; only the dylib is rebuilt (`x*1` -> `x*2`): same key `9816d3a9…`, results 10 vs 20. A plain C extension linking the same dylib gets `links: [["libvmcore.dylib", <digest>]]` (R7-4); `_vmc` gets none. **Stale 2 (R6-5):** process A imports `_vmc` v1 (`x+1`), then the file is replaced by v2 (`x+2`, new inode), then A computes the key: `16a2d06c…`, result 11. A fresh process B on v2: `16a2d06c…`, result 12, so A's result would be served to B. The same sequence with a plain C extension makes the node uncacheable ("the loaded binary … is not the file on disk"). |
| E3b | **PASS** | Pretend modules (`__class__` property returning `ModuleType`) registered in `sys.modules`: plain instance, chain through a real module (`vm_holder.fake.gain`), method reading a helper-module global, bound method, frozen dataclass with a class attribute, `int` subclass with a class attribute. Class attribute taken from a helper module edited between processes (2.0 -> 3.0). Every node is either uncacheable with a reason or changes its key; none is stale. None is listed as an extension or returned by `_registered_module`. |
| E3c | **PASS** | `ffi.dlopen(<project dylib>)`: out-of-line ABI mode (a real `_cffi_backend.Lib`) is uncacheable: "the cffi library '<path>' is not the ``lib`` of a loaded extension module (an ``ffi.dlopen()`` library?)…"; in-line ABI mode (`FFILibrary`) and the function pointers taken from either (`_CDataBase`) are uncacheable and name the global. |
| E4 | **PASS** | Full gate (below). |

### Root cause of the blocking items

cffi creates its extension module from a heap-allocated `PyModuleDef`, so for any cffi module
(`_vmc`, and also argon2's `_argon2_cffi_bindings._ffi`) `_native.module_def_address(mod)` is
an address in no image and `_native.address_info()` returns None. Two places treat that as
"cannot tell (not CPython, no dladdr)" and carry on silently:

* `_module_links()` returns `[]`: linked project libraries are not keyed (R7-4 lost);
* `_check_loaded_module()` returns None: the loaded-image check is skipped (R6-5 lost),
  both for project cffi modules (`_module_source_digest`) and for installed ones
  (`_module_origin`).

On main these cases never got a key (the process crashed); with the fix they get a key
that the docs and the PR body say covers "the binary digest and the libraries it links".

Suggested fix (cheap): when the module's `PyModuleDef` lies in no image on a platform where
images can be read, find the module's image another way, e.g. the single entry of
`_native.loaded_images()` whose real path is the real path of `__file__` (zero or several:
uncacheable), and use its base for both the loaded-image check and `_linked_identities`.
Or, at minimum, make it uncacheable with a named reason instead of carrying on. Both
blocking tests are strict xfails here; the fix must turn them into passes and drop the
marker.

Repro: `uv run pytest tests/verify_graph_masquerade.py --runxfail -k "rebuilt_alone or rebuilt_after_import"`.

### Gate

`bash .local-tools/cpu-slot.sh bash scripts/check.sh` on this branch (88b93e4 + these tests),
uv CPython 3.13.18, venv rebuilt in this worktree, cryptography not installed. Pytest summary
line from the log: **`3550 passed, 46 skipped, 48 xfailed, 2 warnings in 472.98s`**, final line
**`All checks passed.`**, no `FAILED`/`ERROR` lines. That is the PR's 3546/45/45 plus the 5 tests
here (4 passed; cryptography test skipped; 2 blocking strict xfails + 1 follow-up strict xfail).

### Follow-ups (non-blocking)

1. A C *variable* of an API-mode `Lib` written from Python (`lib.gain = 3` in a helper
   module at import) is not keyed: same key, results 20 vs 30 (strict xfail
   `test_cffi_c_variable_set_from_python_is_not_stale`). It is the same class as the
   documented "process-global state set at import" / "values copied into C statics", but
   graph.md's new entry says the binary "holds every C function, constant and variable";
   it should say that variable *values* are not keyed.
2. Installed cffi extensions (argon2, cryptography's own cffi users) also skip the
   loaded-image check (`_module_origin` -> `_check_loaded_module` returns None), so an
   upgrade inside a running process is not detected for them, and libraries they link
   outside their RECORD (argon2-cffi-bindings built with `ARGON2_CFFI_USE_SYSTEM=1`
   against Homebrew's libargon2) are not keyed. The fix for the blocking item covers this.
3. Uncacheable reason for a `Lib` whose holder is not an extension *file*
   (`_openssl.lib`, held by a PyO3 submodule) says "(an ``ffi.dlopen()`` library?)",
   which is misleading there; and for a dlopen `Lib` the reason names the library path
   but not the global that holds it (`_annotated` does not add the place for
   `UnattributableCodeError`).
4. `_is_cffi_lib` matches by type name (`Lib` in `_cffi_backend`), not by identity with
   `_cffi_backend.Lib`; harmless today.
