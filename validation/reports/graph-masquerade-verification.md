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

(filled in after testing)
