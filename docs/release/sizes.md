# Installer and update sizes (measured)

Measured 2026-12-10 on macOS 27.2 arm64 with the release bundle configuration
(`tauri.bundle.conf.json`: runtime, IDE, notices), app version 0.1.0, built with a THROWAWAY
updater key (deleted afterwards). Branch feat/desktop at the time of this file: every
`pyproject.toml` extra (`ai`, `io`, `mcp`, `report`, `server`), and XFOIL/AVL built with the
feat/avl-xfoil scripts. Bytes from `stat`; MiB = 2^20 bytes.

| Artifact | Bytes | MiB |
|---|---:|---:|
| `AeroForge_0.1.0_aarch64.dmg` (installer, download) | 174,166,335 | 166.1 |
| `AeroForge_0.1.0_aarch64.app.tar.gz` (update artifact, download) | 173,184,540 | 165.2 |
| `AeroForge.app` installed (sum of file sizes) | 523,035,961 | 498.8 |

Inside the app (disk usage, KiB = 1024 bytes):

| Part | KiB | Notes |
|---|---:|---|
| Python runtime total | 478,680 | CPython 3.13.18 (python-build-standalone), AeroForge and 48 third-party packages, precompiled `.pyc` |
| — site-packages | 408,264 | largest: pyarrow 132,712 (`io` extra), scipy 99,836, numpy 34,760, matplotlib 33,296 (`report`), fontTools 23,424, Pillow 13,412, pip 13,324, cryptography 11,936 |
| — XFOIL + AVL (`runtime/tools`) | 8,472 | binaries about 1.1 MB each; the rest is their complete source and licence texts |
| web IDE (`web/dist`) | 5,584 | |
| shell executable | 14,205 | `aeroforge-desktop`, release profile |

What is not in these numbers:
- **AeroSandbox and NeuralFoil**: not in this branch's `pyproject.toml` (they arrive with the
  `aero` extra of feat/adapters-aero / feat/avl-xfoil, and the runtime build includes every extra
  automatically, minus the UIUC coordinate directory). Measure again after that merge.
- **Windows offline installer**: the `*-offline-setup.exe` embeds the WebView2 offline installer,
  about 127 MB more than the normal installer (Tauri documentation; not measured here).
- **Linux arm64** (Docker, Ubuntu 22.04, same commit, without solvers because of the aarch64 build
  issue in `testing.md`): `AeroForge_0.1.0_arm64.deb` 232,979,082 bytes (222.2 MiB),
  `AeroForge_0.1.0_aarch64.AppImage` 268,757,512 bytes (256.3 MiB); runtime 632,364 KiB on disk
  (manylinux wheels carry their own shared libraries).
- **Other platforms**: measured by the workflow's "Sizes" step (job summary) on each runner.

The lifecycle test builds (same runtime plus a test plugin, no solvers) measured 165,695,486 bytes
for the update artifact and 513,152,673 bytes installed.

Reducing size without removing functionality (not done; owner instruction: never drop
functionality to shrink the installer): zstd-compressed update artifacts once the updater supports
them, deduplicating `.pyc` and source, or shipping pyarrow as a component (T23) instead of in the
base runtime.
