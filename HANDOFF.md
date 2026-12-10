# Handoff — how to resume

1. Read `AGENTS.md`, `docs/conventions.md`, `ARCHITECTURE.md`, then the ledger in `PROGRESS.md`.
2. `git status && git log --oneline -20 && git worktree list && gh pr list` to see in-flight work.
3. Build and test: `uv sync && cargo test --workspace && uv run pytest`.
4. Pick the highest-priority `todo` task in PROGRESS.md whose dependencies are done.
5. Work on a feature branch in a worktree; open a PR; get an independent verification review
   before merge; update PROGRESS.md and VALIDATION.md after merging.

Local paths and ports: project root is wherever this repo is cloned; API 127.0.0.1:47610,
UI 127.0.0.1:47611; runtime data in `.aeroforge/` (git-ignored).
