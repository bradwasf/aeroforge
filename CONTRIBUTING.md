# Contributing

1. Read `AGENTS.md` (engineering rules) and `docs/conventions.md` (units, frames, signs).
2. Branch from `main`; keep commits atomic with imperative subjects (`atmos: …`).
3. Every numerical change needs tests whose reference values come from an analytic result,
   a cited primary source, or an independent implementation — with the tolerance justified.
4. Run `cargo fmt`, `cargo clippy --workspace --all-targets -- -D warnings`, `cargo test --workspace`,
   `uv run ruff check`, `uv run pytest` before opening a PR.
5. PRs need an independent review of the mathematics before merge.
