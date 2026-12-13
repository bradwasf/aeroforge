# sbom/ — generated CycloneDX SBOMs (not committed)

`scripts/generate_sbom.sh` writes:

| File | Content |
|---|---|
| `python-runtime.cdx.json` | Python runtime dependencies + all extras (what a user installs with AeroForge) |
| `python-environment.cdx.json` | Full development environment (`.venv`, all dependency groups) |
| `rust/<crate>.cdx.json` | Each workspace crate with its dependency closure over all targets |

The files are produced by `scripts/generate_sbom.sh` (run locally via the quality gate; development checks are local rather than hosted CI) and on release.
They are git-ignored because they embed machine-specific paths and platform-specific wheel
contents. See `docs/licensing-compliance.md`.
