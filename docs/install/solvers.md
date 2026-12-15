# Installing a missing solver (guided installation)

The desktop installers bundle the essential solvers, so normally there is nothing to do:
AeroSandbox and NeuralFoil are in the app's Python runtime, and XFOIL and AVL are bundled on
macOS and Linux. **Updates & Data → Solvers** lists what this installation has.

When a solver shows "not available" there (today: XFOIL and AVL on Windows, and any build made
before the solver adapters were merged), build it once into your personal tools folder. The app
looks there whenever the installation bundles no solvers; it changes nothing outside that folder
and needs no administrator rights.

| | Your tools folder |
|---|---|
| macOS | `~/Library/Application Support/org.aeroforge.desktop/tools` |
| Windows | `%APPDATA%\org.aeroforge.desktop\tools` |
| Linux | `~/.local/share/org.aeroforge.desktop/tools` |

(The Solvers section shows the exact path for your installation.)

## Which AVL build is installed?

The desktop build from this checkout selects the following numerical backends.
Existing installations keep the binary they shipped with until updated.
The separately versioned AVL 3.52.0 r1 component retains its own reference build.

| Platform | Desktop AVL backend | What the recipient needs |
|---|---|---|
| macOS | Accelerate with batched solves and OpenMP | A supported macOS version. Accelerate comes with macOS and the compiler runtimes are linked into AVL. |
| Linux | Batched solves with the bundled double-precision BLAS and LAPACK | A supported Linux distribution. The solver needs no extra BLAS package. |
| Windows | Guided source build with the reference backend | The build tools below. |

The [timing study](../../validation/reports/avl-speed.md) covers one Apple M5 Pro.
Performance varies with mesh, controls, processor and math library.

## 1. Prerequisites

- **macOS**: a Fortran compiler — `brew install gcc` (Homebrew), or any gfortran.
- **Linux**: `gfortran` and `make` from your distribution (`sudo apt install gfortran make`,
  `sudo dnf install gcc-gfortran make`).
- **Windows**: MSYS2 (https://www.msys2.org, per-user install possible).
  - x64: in a *UCRT64* shell,
    `pacman -S --needed make tar patch mingw-w64-ucrt-x86_64-gcc-fortran`.
  - arm64: MSYS2 has no GNU Fortran for Windows arm64; use LLVM flang in a *CLANGARM64* shell:
    `pacman -S --needed make tar patch mingw-w64-clang-aarch64-flang mingw-w64-clang-aarch64-clang`,
    and run the scripts below with `FC=flang CC=clang` in front.

And the AeroForge source of your version (the release's source archive, or `git clone` and
`git checkout v<version>`).

## 2. Build into the tools folder

In the source folder (macOS/Linux terminal, or the MSYS2 UCRT64 or CLANGARM64 shell on Windows):

```
AEROFORGE_TOOLS_DIR="<your tools folder>" bash scripts/build_xfoil.sh
AEROFORGE_TOOLS_DIR="<your tools folder>" bash scripts/build_avl.sh
```

The scripts download the official MIT tarballs, check their SHA-256, apply the project's patches
(headless plotting) and install `bin/xfoil` and `bin/avl` (`.exe` on Windows) into the folder.
Windows: in the MSYS2 shell, for example
`AEROFORGE_TOOLS_DIR="$(cygpath -u "$APPDATA")/org.aeroforge.desktop/tools"`. These steps
are the ones the Windows test workflow runs on x64 and arm64 before the solver tests
(`docs/platforms.md`, "AVL and XFOIL on Windows").

## 3. Restart AeroForge

The Solvers section should now list XFOIL and AVL as available.

## Notes

- XFOIL and AVL are GPL-2.0-or-later (M. Drela, H. Youngren, MIT). Built this way they are
  yours, on your machine; nothing is redistributed.
- Bundled solvers take precedence over the tools folder: when the app ships its own XFOIL and
  AVL, it uses them. Registering your own build with
  `aeroforge components register-external ID PATH` records it in the component store (Settings →
  Advanced → Components lists it), but the XFOIL and AVL adapters do not use registered tools
  yet, so a registration does not replace a bundled or tools-folder solver.
- Advanced: without the desktop app (Python package or source checkout), the scripts' default
  `<repo>/.tools` or an `AEROFORGE_TOOLS_DIR` environment variable work as described in the
  solver adapter documentation.
