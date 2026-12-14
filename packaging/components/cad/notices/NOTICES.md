# Notices for the AeroForge component `cad` (cadquery-ocp 8.0.1.1.0 + vtk 9.6.2)

The `cad` component provides STEP export (`aeroforge.geometry.cad`) and STEP/IGES
reference-geometry import (`aeroforge.io.reference`). It is not part of the AeroForge base installer.
It is downloaded only when the user asks for it (`aeroforge components install cad`), verified
against the signed component index and the SHA-256 pins recorded there, and installed into its own
directory. It holds three upstream PyPI wheels, unmodified:

| wheel | licence of the package itself |
|---|---|
| `cadquery_ocp-8.0.1.1.0-cp313-cp313-macosx_11_0_arm64.whl` | Apache-2.0 (`cadquery_ocp/LICENSE`; the OCP bindings) |
| `cadquery_ocp_proxy-8.0.1.1.0-py3-none-any.whl` | Apache-2.0 |
| `vtk-9.6.2-cp313-cp313-macosx_11_0_arm64.whl` | BSD-3-Clause (`vtk-9.6.2.dist-info/licenses/LICENSE`) |

The two binary wheels bundle third-party native code under its own licences. This file and the
`texts/` directory beside it list all of that code and carry every licence and notice text it
requires. `inventory.json` maps each of the 449 native files (79 in cadquery-ocp, 370 in vtk) to its
project, version, licence and texts. `PROVENANCE.tsv` gives the SHA-256 and exact origin of each
text: an upstream URL, or a named member of a source archive whose SHA-256 is given. The inventory
was made on 2026-12-11 from the macOS arm64 cp313 wheels only. Other platforms' wheels bundle
different libraries and need their own review before this component is built for them.

## Required notices

- **Open CASCADE Technology.** This software makes use of, and is based on, facilities provided by
  the Open CASCADE Technology software (OCCT 8.0.1, LGPL-2.1-only with the Open CASCADE exception;
  `texts/occt-8.0.1/`).
- **FreeType.** Portions of this software are copyright © The FreeType Project
  (www.freetype.org). All rights reserved. (FreeType 2.12.1 in cadquery-ocp and VTK's FreeType
  2.13.3, both under "FTL OR GPL-2.0-or-later". AeroForge relies on the FreeType License and also
  publishes the source, so the obligations of either choice are met.)
- **Patent notices** shipped as required: libwebp `texts/libwebp-1.6.0/PATENTS`, LERC
  `texts/lerc-4.2.0/NOTICE` (Apache-2.0 §4(d)), and the theora/On2 statement
  `texts/vtk-9.6.2/ThirdParty/theora/vtktheora/LICENSE`.
- **Elections** where upstream offers a choice:
  - FreeImage 3.18.0 is used under GPL-3.0-or-later. The FreeImage Public License is not relied on.
  - LibRaw 0.22.2 is used under LGPL-2.1-only. CDDL-1.0 is not relied on.
  - gl2ps 1.4.2 (in VTK) is used under LGPL-2.0-or-later. The GL2PS licence is not relied on.
  - Zstandard 1.5.7 is used under BSD-3-Clause.
  - JsonCpp is used under MIT.

## Corresponding source

The GPL, LGPL and MPL parts are:
- OCCT;
- FreeImage;
- LibRaw;
- VTK's gl2ps;
- the Eigen headers compiled into three VTK modules (MPL-2.0);
- FreeType, if its GPL option is chosen.

Their source is published as the component's `role: source` artifact
(`cad-8.0.1-r1-source.tar.xz`). It sits next to the payload in the same signed index and
release, and is fetched with `aeroforge components source cad`. It contains these archives, each
downloaded over HTTPS and checked against the SHA-256 below at build time:

| archive | SHA-256 | what it is |
|---|---|---|
| `OCCT-V8_0_1.tar.gz` | `0d6913eae4bcc09a3653ceced6dda1aec11c35a1513d4c06762c9b002092c68a` | OCCT tag V8_0_1 (the build checked out this tag and applied the patch below) |
| `ocp-build-system-v8.0.1.1.0.tar.gz` | `582c2bac5576663f7f2c19b523503bca03c4bee384839d96f885aa2836d30584` | the CadQuery build scripts that produced the wheel, with the OCCT build patch they applied (`patches/occt-8.0.1/switch-vtk-freetype-cmake-order.patch`) |
| `FreeImage3180.zip` | `f41379682f9ada94ea7b34fe86bf9ee00935a3147be41b6569c9605a53e438fd` | FreeImage 3.18.0 |
| `freeimage-3.18.0-h87663b4_25.conda` | `3223ff0cb9719748f86b1d5644fb60302a9d8c656b568b0821bba673f1eaae65` | the conda-forge build whose binary the wheel bundles; `info/recipe/` holds its build script and 8 patches |
| `LibRaw-0.22.2-github.tar.gz` (GitHub tag archive 0.22.2) | `627928088300ecde6ca91ffd202e189203f04ad61ad12f0fe9dc57b9a7a0fb3c` | LibRaw 0.22.2 |
| `LibRaw-cmake-eb98e4325aef2ce85d2eb031c2ff18640ca616d3.tar.gz` | `3cd218bf6d1254de86e27269541277fbfc5bae57a9002ce0b46fbe2a97088b43` | the CMake build files used for LibRaw |
| `libraw-0.22.2-h2d05ff4_0.conda` | `e3e654527f10346ca39fe628bb6f81dadf946647e5c081f84703ab654ae15a45` | the conda-forge build (recipe in `info/recipe/`) |
| `freetype-2.12.1.tar.gz` | `efe71fd4b8246f1b0b1b9bfca13cfff1c9ad85930340c27df469733bbb620938` | FreeType 2.12.1 |
| `freetype-2.12.1-hadb7bae_2.conda` | `791673127e037a2dc0eebe122dc4f904cb3f6e635bb888f42cbe1a76b48748d9` | the conda-forge build (recipe and its CVE-2022-37434 patch in `info/recipe/`) |
| `VTK-9.6.2.tar.gz` | `aed12cec12a9609179bf66329070266627ca64244a10856a452b2a17ffb04a1d` | VTK 9.6.2, matching the checksum vtk.org publishes. It holds gl2ps, VTK's FreeType and the Eigen headers |

The conda-forge `.conda` files are included because the patches and build scripts in their
`info/recipe/` directory are part of the corresponding source of those libraries. All of these
libraries are shared libraries (`.dylib`) loaded through `@loader_path`. A user can replace them
with a modified build, as LGPL-2.1 §6 requires.

## Known limits of this review

- **jxrlib 1.1** has no upstream licence file. Its notice is a verbatim excerpt of the header of
  `jxrgluelib/JXRGlue.h`. `texts/jxrlib-1.1/conda-forge-recipe-LICENSE.txt` was written by the
  conda-forge recipe, not upstream; it is kept for reference only.
- **KISS FFT.** VTK refers to a `LICENSES/BSD-3-Clause` file that it no longer ships. The text was
  taken from Kitware's fork tag `for/vtk-20211123-master-g6f09c27`.
- **Stand-in texts.** VTK's vendored FreeType lacks `docs/GPLv2.TXT`, and its xz lacks
  `COPYING.0BSD`. The standard texts from FreeType 2.12.1 and xz 5.8.3 stand in for them.
- **Unconfirmed versions.** The pybind11 patch level inside `OCP.so` (2.13.x) and the RapidJSON
  commit (taken from the recipe) cannot be confirmed from the binaries.
- **Kitware's wheel build.** Kitware's VTK wheel build configuration was not examined. The VTK
  tarball is the source of every vendored library, and each vendored copy's `README.kitware.md`
  describes its changes as build integration and symbol mangling.
- **Security.** FreeType 2.12.1 is old and is likely affected by CVE-2025-27363. This is a
  security follow-up for the component, not a licence issue.

## Bundled code

### cadquery-ocp 8.0.1.1.0

| bundled code | version | files | licence | texts (under `texts/`) | source |
|---|---|---|---|---|---|
| OpenEXR | 3.4.15 | 4 | BSD-3-Clause | `openexr-3.4.15/LICENSE.md` | notice only |
| Imath | 3.2.2 | 1 | BSD-3-Clause | `imath-3.2.2/LICENSE.md` | notice only |
| LERC (Esri) | 4.2.0 | 1 | Apache-2.0 | `lerc-4.2.0/LICENSE`, `lerc-4.2.0/NOTICE` | notice only |
| Open CASCADE Technology | 8.0.1 (tag V8_0_1 + ocp-build-system patch switch-vtk-freetype-cmake-order.patch) | 52 | LGPL-2.1-only WITH OCCT-exception-1.0; LGPL-2.1-only WITH OCCT-exception-1.0 AND MIT (RapidJSON headers) | `occt-8.0.1/LICENSE_LGPL_21.txt`, `occt-8.0.1/OCCT_LGPL_EXCEPTION.txt`, `occt-8.0.1/embedded/FlexLexer.h.header-lines-1-40.txt`, `occt-8.0.1/embedded/Font_DejavuSans_Latin_woff.pxx.header-lines-1-51.txt`, `occt-8.0.1/embedded/OpenGl_HaltonSampler.hxx.header-lines-1-25.txt`, `occt-8.0.1/embedded/OpenGl_khrplatform.h.header-lines-1-30.txt` and 3 more (see inventory.json) | LGPL/GPL: source or offer |
| LLVM libc++ | 23.1.2 | 1 | Apache-2.0 WITH LLVM-exception | `llvm-libcxx-23.1.2/LICENSE.TXT` | notice only |
| libdeflate | 1.25 | 1 | MIT | `libdeflate-1.25/COPYING` | notice only |
| {fmt} | 12.2.0 | 1 | MIT | `fmt-12.2.0/LICENSE` | notice only |
| FreeImage | 3.18.0 (conda-forge build h87663b4_25, patched) | 1 | GPL-3.0-or-later (elected from GPL-2.0-or-later OR GPL-3.0-or-later OR FreeImage) | `freeimage-3.18.0/license-fi.txt`, `freeimage-3.18.0/license-gplv2.txt`, `freeimage-3.18.0/license-gplv3.txt` | LGPL/GPL: source or offer |
| FreeType | 2.12.1 (conda-forge build hadb7bae_2, CVE-2022-37434 patch) | 1 | FTL OR GPL-2.0-or-later | `freetype-2.12.1/FTL.TXT`, `freetype-2.12.1/GPLv2.TXT`, `freetype-2.12.1/LICENSE.TXT` | LGPL/GPL: source or offer |
| libjpeg-turbo | 3.2.0 | 1 | IJG AND BSD-3-Clause AND Zlib | `libjpeg-turbo-3.2.0/LICENSE.md`, `libjpeg-turbo-3.2.0/README.ijg` | notice only |
| jxrlib (JPEG XR, Microsoft) | 1.1 (Debian orig tarball) | 1 | BSD-2-Clause | `jxrlib-1.1/JXRGlue.h.header-lines-1-27.txt`, `jxrlib-1.1/conda-forge-recipe-LICENSE.txt` | notice only |
| jxrlib (JPEG XR glue, Microsoft) | 1.1 (Debian orig tarball) | 1 | BSD-2-Clause | `jxrlib-1.1/JXRGlue.h.header-lines-1-27.txt`, `jxrlib-1.1/conda-forge-recipe-LICENSE.txt` | notice only |
| Little CMS | 2.19.1 | 1 | MIT | `lcms2-2.19.1/LICENSE` | notice only |
| XZ Utils (liblzma) | 5.8.3 | 1 | 0BSD | `xz-5.8.3/COPYING`, `xz-5.8.3/COPYING.0BSD` | notice only |
| OpenJPEG | 2.5.4 | 1 | BSD-2-Clause | `openjpeg-2.5.4/LICENSE` | notice only |
| OpenJPH | 0.31.0 | 1 | BSD-2-Clause | `openjph-0.31.0/LICENSE` | notice only |
| libpng | 1.6.59 | 1 | libpng-2.0 | `libpng-1.6.59/LICENSE` | notice only |
| LibRaw | 0.22.2 | 1 | LGPL-2.1-only (elected from LGPL-2.1-only OR CDDL-1.0) | `libraw-0.22.2/COPYRIGHT`, `libraw-0.22.2/LICENSE.CDDL`, `libraw-0.22.2/LICENSE.LGPL` | LGPL/GPL: source or offer |
| libwebp (sharpyuv) | 1.6.0 | 1 | BSD-3-Clause | `libwebp-1.6.0/COPYING`, `libwebp-1.6.0/PATENTS` | notice only |
| LibTIFF | 4.7.2 | 1 | libtiff | `libtiff-4.7.2/LICENSE.md` | notice only |
| libwebp | 1.6.0 | 1 | BSD-3-Clause | `libwebp-1.6.0/COPYING`, `libwebp-1.6.0/PATENTS` | notice only |
| libwebp (mux) | 1.6.0 | 1 | BSD-3-Clause | `libwebp-1.6.0/COPYING`, `libwebp-1.6.0/PATENTS` | notice only |
| zlib | 1.3.2 | 1 | Zlib | `zlib-1.3.2/LICENSE` | notice only |
| Zstandard | 1.5.7 | 1 | BSD-3-Clause (elected from BSD-3-Clause OR GPL-2.0-only) | `zstd-1.5.7/COPYING`, `zstd-1.5.7/LICENSE` | notice only |
| OCP Python bindings (pybind11-generated) + pybind11 headers + OCCT header material | OCP 8.0.1.1.0; pybind11 2.13.x (header-only; exact patch level not verifiable, 2.13.6 is the latest 2.13 on conda-forge) | 1 | Apache-2.0 AND BSD-3-Clause (pybind11); OCCT inline/template code under the Open CASCADE exception | `cadquery-ocp-8.0.1.1.0-wheel/LICENSE`, `occt-8.0.1/OCCT_LGPL_EXCEPTION.txt`, `pybind11-2.13.6/LICENSE` | notice only |

### vtk 9.6.2

| bundled code | version | files | licence | texts (under `texts/`) | source |
|---|---|---|---|---|---|
| Viskores (VTK ThirdParty, successor of VTK-m) | 1.1.0 | 23 | LicenseRef-Viskores-1.1 (BSD-3-Clause-style) AND BSD-3-Clause-LBNL AND MIT AND Zlib AND LicenseRef-Public-Domain | `vtk-9.6.2/ThirdParty/viskores/vtkviskores/viskores/LICENSE.txt`, `vtk-9.6.2/ThirdParty/viskores/vtkviskores/viskores/viskores/thirdparty/diy/viskoresdiy/LICENSE.txt`, `vtk-9.6.2/ThirdParty/viskores/vtkviskores/viskores/viskores/thirdparty/diy/viskoresdiy/include/viskoresdiy/thirdparty/fmt/format.h.header-lines-1-31.txt`, `vtk-9.6.2/ThirdParty/viskores/vtkviskores/viskores/viskores/thirdparty/diy/viskoresdiy/include/viskoresdiy/thirdparty/itlib/small_vector.hpp.header-lines-1-27.txt`, `vtk-9.6.2/ThirdParty/viskores/vtkviskores/viskores/viskores/thirdparty/diy/viskoresdiy/include/viskoresdiy/thirdparty/thread/fast_mutex.h.header-lines-1-22.txt`, `vtk-9.6.2/ThirdParty/viskores/vtkviskores/viskores/viskores/thirdparty/lcl/viskoreslcl/LICENSE.md` and 3 more (see inventory.json) | notice only |
| VTK | 9.6.2 | 159 | BSD-3-Clause (+ per-module notices; MPL-2.0 Eigen headers in 3 modules; Viskores licence 1.1 in 2) | `vtk-9.6.2/Accelerators/Vtkm/Core/LICENSE`, `vtk-9.6.2/Accelerators/Vtkm/DataModel/LICENSE`, `vtk-9.6.2/Accelerators/Vtkm/Filters/LICENSE`, `vtk-9.6.2/Common/Core/LICENSE`, `vtk-9.6.2/Common/DataModel/LICENSE`, `vtk-9.6.2/Common/ExecutionModel/LICENSE` and 56 more (see inventory.json) | MPL-2.0: source availability (VTK tarball) |
| DICOMParser (VTK Utilities) | 9.6.2 | 1 | BSD-3-Clause | `vtk-9.6.2/Utilities/DICOMParser/Copyright.txt` | notice only |
| CGNS (VTK ThirdParty) | 4.5.0 | 1 | Zlib | `vtk-9.6.2/ThirdParty/cgns/vtkcgns/license.txt` | notice only |
| SEACAS Exodus II (VTK ThirdParty) | v2025-02-27 | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/exodusII/vtkexodusII/COPYRIGHT` | notice only |
| Expat (VTK ThirdParty) | 2.7.0 | 1 | MIT | `vtk-9.6.2/ThirdParty/expat/vtkexpat/COPYING` | notice only |
| {fmt} (VTK ThirdParty) | 12.1.0 | 1 | MIT | `vtk-9.6.2/ThirdParty/fmt/vtkfmt/LICENSE` | notice only |
| FreeType (VTK ThirdParty) | 2.13.3 | 1 | FTL OR GPL-2.0-or-later | `freetype-2.12.1/GPLv2.TXT`, `vtk-9.6.2/ThirdParty/freetype/vtkfreetype/LICENSE.TXT`, `vtk-9.6.2/ThirdParty/freetype/vtkfreetype/docs/FTL.TXT` | LGPL/GPL: source or offer |
| GL2PS (VTK ThirdParty) | 1.4.2 | 1 | LGPL-2.0-or-later (elected from LGPL-2.0-or-later OR GL2PS) | `vtk-9.6.2/ThirdParty/gl2ps/vtkgl2ps/COPYING.GL2PS`, `vtk-9.6.2/ThirdParty/gl2ps/vtkgl2ps/COPYING.LGPL` | LGPL/GPL: source or offer |
| glad (generated loader, VTK ThirdParty) | generator version not recorded | 1 | MIT AND Apache-2.0 | `vtk-9.6.2/ThirdParty/glad/vtkglad/LICENSE` | notice only |
| H5hut (VTK ThirdParty) | v2.0.0rc7 | 1 | BSD-3-Clause-LBNL (closest SPDX; see text) | `vtk-9.6.2/ThirdParty/h5hut/vtkh5hut/COPYING`, `vtk-9.6.2/ThirdParty/h5hut/vtkh5hut/license.txt` | notice only |
| HDF5 (VTK ThirdParty) | 1.14.6 | 1 | LicenseRef-HDF5 (BSD-3-Clause-style; see text) | `vtk-9.6.2/ThirdParty/hdf5/vtkhdf5/COPYING`, `vtk-9.6.2/ThirdParty/hdf5/vtkhdf5/COPYING_LBNL_HDF5` | notice only |
| HDF5 high-level (VTK ThirdParty) | 1.14.6 | 1 | LicenseRef-HDF5 (BSD-3-Clause-style; see text) | `vtk-9.6.2/ThirdParty/hdf5/vtkhdf5/COPYING`, `vtk-9.6.2/ThirdParty/hdf5/vtkhdf5/COPYING_LBNL_HDF5` | notice only |
| SEACAS IOSS (VTK ThirdParty) | v2025-08-28 | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/ioss/vtkioss/COPYRIGHT` | notice only |
| libjpeg-turbo (VTK ThirdParty) | 2.1.0 | 1 | IJG AND BSD-3-Clause AND Zlib | `vtk-9.6.2/ThirdParty/jpeg/vtkjpeg/LICENSE.md`, `vtk-9.6.2/ThirdParty/jpeg/vtkjpeg/README.ijg` | notice only |
| JsonCpp (VTK ThirdParty) | 1.9.6 | 1 | LicenseRef-Public-Domain OR MIT | `vtk-9.6.2/ThirdParty/jsoncpp/vtkjsoncpp/LICENSE` | notice only |
| KISS FFT (VTK ThirdParty) | master g6f09c27 (Kitware tag for/vtk-20211123) | 1 | BSD-3-Clause | `kissfft-vtk-20211123-g6f09c27/BSD-3-Clause`, `vtk-9.6.2/ThirdParty/kissfft/vtkkissfft/COPYING` | notice only |
| libHaru (VTK ThirdParty) | 2.4.5-g4c87178a | 1 | Zlib | `vtk-9.6.2/ThirdParty/libharu/vtklibharu/LICENSE` | notice only |
| PROJ (VTK ThirdParty) | 8.1.0 | 1 | MIT | `vtk-9.6.2/ThirdParty/libproj/vtklibproj/COPYING` | notice only |
| libxml2 (VTK ThirdParty) | 2.13.5 | 1 | MIT | `vtk-9.6.2/ThirdParty/libxml2/vtklibxml2/Copyright` | notice only |
| Loguru (VTK ThirdParty) | 2.1.0 | 1 | LicenseRef-Public-Domain (Unlicense-style fallback grant) | `vtk-9.6.2/ThirdParty/loguru/vtkloguru/LICENSE` | notice only |
| LZ4 (VTK ThirdParty) | 1.10.0 | 1 | BSD-2-Clause | `vtk-9.6.2/ThirdParty/lz4/vtklz4/lib/LICENSE` | notice only |
| XZ Utils liblzma (VTK ThirdParty) | 5.6.4 | 1 | 0BSD | `vtk-9.6.2/ThirdParty/lzma/vtklzma/COPYING`, `xz-5.8.3/COPYING.0BSD` | notice only |
| MetaIO (VTK Utilities) | master (VTK 9.6.2 snapshot) | 1 | BSD-3-Clause | `vtk-9.6.2/Utilities/MetaIO/vtkmetaio/License.txt` | notice only |
| netCDF-C (VTK ThirdParty) | 4.9.3 | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/netcdf/vtknetcdf/COPYRIGHT` | notice only |
| libogg (VTK ThirdParty) | 1.3.5 | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/ogg/vtkogg/COPYING` | notice only |
| libpng (VTK ThirdParty) | 1.6.44 | 1 | libpng-2.0 | `vtk-9.6.2/ThirdParty/png/vtkpng/LICENSE` | notice only |
| pugixml (VTK ThirdParty) | 1.15-ge86ffc5 | 1 | MIT | `vtk-9.6.2/ThirdParty/pugixml/vtkpugixml/LICENSE.md` | notice only |
| scnlib (VTK ThirdParty) | 4.0.1 | 1 | Apache-2.0 AND BSL-1.0 AND MIT | `vtk-9.6.2/ThirdParty/fast_float/vtkfast_float/LICENSE-MIT`, `vtk-9.6.2/ThirdParty/scn/vtkscn/LICENSE`, `vtk-9.6.2/ThirdParty/scn/vtkscn/LICENSE.nanorange` | notice only |
| SQLite (VTK ThirdParty) | 3.47.2 | 1 | blessing | `vtk-9.6.2/ThirdParty/sqlite/vtksqlite/sqlite3.h.header-lines-1-10.txt` | notice only |
| KWSys (VTK Utilities) | master (VTK 9.6.2 snapshot) | 1 | BSD-3-Clause | `vtk-9.6.2/Utilities/KWSys/vtksys/Copyright.txt` | notice only |
| libtheora (VTK ThirdParty) | 1.1.1 | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/theora/vtktheora/COPYING`, `vtk-9.6.2/ThirdParty/theora/vtktheora/LICENSE` | notice only |
| LibTIFF (VTK ThirdParty) | 4.7.0 | 1 | libtiff | `vtk-9.6.2/ThirdParty/tiff/vtktiff/LICENSE.md` | notice only |
| token (Kitware, VTK ThirdParty) | for/vtk (VTK 9.6.2 snapshot) | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/token/vtktoken/license.md` | notice only |
| Verdict (VTK ThirdParty) | 1.4.4 | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/verdict/vtkverdict/LICENSE` | notice only |
| VPIC reader (VTK ThirdParty) | in-tree (no upstream tag) | 1 | BSD-3-Clause (LANL text with U.S. Government notice) | `vtk-9.6.2/ThirdParty/vpic/vtkvpic/LICENSE` | notice only |
| VTK X11 shim (VTK Utilities/X11) | 9.6.2 | 1 | BSD-3-Clause | `vtk-9.6.2/Copyright.txt` | notice only |
| Xdmf2 (VTK ThirdParty) | in-tree (no upstream tag) | 1 | BSD-3-Clause | `vtk-9.6.2/ThirdParty/xdmf2/vtkxdmf2/Copyright.txt` | notice only |
| zlib (VTK ThirdParty) | 1.3.1 | 1 | Zlib | `vtk-9.6.2/ThirdParty/zlib/vtkzlib/LICENSE` | notice only |
| VTK Python wrapping module | 9.6.2 | 151 | BSD-3-Clause | `vtk-9.6.2-wheel/LICENSE`, `vtk-9.6.2/Copyright.txt` | notice only |
