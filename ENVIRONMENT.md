# Development environment (sanitized)

Audited 2026-12-10, read-only. Usernames, hostnames, network details and unrelated projects are
deliberately omitted.

| Item | Value |
|---|---|
| OS | macOS 27.2.1, arm64 (Apple Silicon M5 Pro, 6 performance + 12 efficiency cores) |
| Memory | 48 GB unified; ~21 GB available at audit (swap 3.5 of 5 GB). From 2026-12-10 the owner dedicated the host to this project |
| Disk | ~438 GB free at audit (project floor: keep ≥ 30 GB free) |
| Rust | rustup 1.29.3, rustc/cargo 1.100.1 stable (pinned in `rust-toolchain.toml`); cargo-deny 0.22.2 |
| Python | 3.13.7 (pyenv default), 3.11/3.12 (uv-managed), 3.14/3.15 (Homebrew); project uses 3.13 in `.venv` |
| uv | 0.13.12 |
| Node | 24.22.2, npm 11.19.1 (no pnpm/bun; npm used) |
| C/C++/Fortran | Apple clang 21, Homebrew LLVM, GNU Fortran 16.2 |
| Build tools | CMake 4.4.2, Ninja 1.13.2 |
| Git / GitHub | git 2.54; GitHub CLI 2.98 authenticated (repo, workflow scopes) |
| Containers | Docker 29.10 present (not used by this project) |
| GPU | Metal toolchain available via Xcode SDK 27.2 (not currently used) |
| Aerospace software | OpenVSP.app installed (not a dependency); no JSBSim/AVL/XFOIL binaries |
| Local AI | Ollama and an MLX server run for other projects — untouched |

## Isolation measures
- Python: project-local `.venv` managed by uv; lockfile `uv.lock` committed.
- Rust: workspace `target/` inside the project; `.cargo/config.toml` caps build jobs at 8 per build.
- JS: `web/node_modules` local; `package-lock.json` committed.
- Ports: API 47610, UI 47611 (verified free at audit), bound to 127.0.0.1.
- Runtime data: `.aeroforge/` inside the project (git-ignored).
- Shared caches reused read/write: `~/.cargo/registry`, uv cache, npm cache (standard package caches,
  no global installs).
