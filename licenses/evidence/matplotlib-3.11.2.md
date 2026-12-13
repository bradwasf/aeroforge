# Licence evidence: matplotlib 3.11.2 (accepted for pip installation)

**Scope (2026-12-10).** The acceptance covers installation of the upstream wheel as a pip
dependency (optional `control` extra, under GPL-3.0-or-later). Redistribution inside a desktop
or installer bundle is **needs-review** (component-catalogue review of 2026-12-10). The reasons: the wheel's single LICENSE
does not cover the DejaVu fonts, and 41 Adobe AFM files say "All Rights Reserved" with no
permission text in the wheel. The quoted reviews below predate that finding; their statement
on the AFM files ("Adobe AFM notice") is superseded by it.

This file collects, on the branch that uses matplotlib (`feat/control`, the `control` extra),
the evidence behind the `matplotlib` override in `licenses/policy.toml`. Parts of it were
produced on branches that are not merged here; those parts are **copied verbatim** below, with
their provenance, so that the citation is valid on this branch (re-check nit N6). Nothing in the
copied text was edited except Markdown heading levels.

## 1. Service verification, §5 "Licence: matplotlib"
Source: `validation/reports/service-verification.md`, branch `verify/service`, commit `c1f3154`
(independent reviewer of the service module, 2026-12-10). The section was written for the
`report` extra of the service branch; the `report` extra does not exist on `feat/control`, where
matplotlib is reached only through the `control` extra (python-control `Requires-Dist:
matplotlib>=3.6`). The licence findings do not depend on which extra pulls the package in.

> Method: read the installed distributions (`importlib.metadata`, dist-info licence files, the
> bundled font licence files, and Pillow's CycloneDX SBOM). I also measured which native
> libraries are mapped into the process during report generation (`lsof -p`), the same method
> [used in the CasADi/GPL-3.0-or-later licence review].
>
> Runtime dependency closure (non-extra `Requires-Dist`):
>
> | Package | Version | Licence (from metadata / licence files) | GPL-3.0+ |
> |---|---|---|---|
> | matplotlib | 3.11.2 | Matplotlib licence agreement (PSF-style: permissive, notice retention, "summary of changes" for derivatives) | compatible: same terms as the PSF licence, which the FSF lists as GPL-compatible |
> | contourpy | 1.4.0 | BSD-3-Clause | yes |
> | cycler | 0.12.1 | BSD | yes |
> | fonttools | 4.69.1 | MIT | yes |
> | kiwisolver | 1.5.1 | BSD | yes |
> | numpy | 2.5.5 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | yes |
> | packaging | 26.4 | Apache-2.0 OR BSD-2-Clause | yes |
> | pillow | 13.0.0 | MIT-CMU | yes |
> | pyparsing | 3.3.3 | MIT | yes |
> | python-dateutil | 4.0.0 | BSD-3-Clause | yes |
> | tzdata | 2026.6 | Apache-2.0 | yes |
>
> Bundled inside the matplotlib wheel (dist-info `LICENSE`, 1253 lines, with `Name/Files/License` sections):
> - **Linked into `ft2font` (loaded by every report with plots):**
>   - FreeType: FTL OR GPL-2.0-or-later. Elect GPL-2.0-or-later. FTL is also GPLv3-compatible according to the FSF.
>   - HarfBuzz: MIT-Modern-Variant.
>   - libraqm: MIT.
>   - SheenBidi: Apache-2.0.
>   - All compatible.
> - **Qhull** (`_qhull.*.so`): notice and attribution conditions only. These fall within the additional terms GPLv3 §7(b)/(c) permits; I found no FSF ruling. It is **not loaded** on the report path: measured, `_qhull` is absent from the mapped libraries.
> - **Fonts** are data files, not linked code:
>   - DejaVu: Bitstream Vera licence, with DejaVu changes in the public domain.
>   - STIX and LastResort: OFL-1.1.
>   - Computer Modern: BaKoMa licence, which explicitly permits "embedding into PostScript, PDF, SVG … by using any software" with no notice.
>   - The 14 PDF core-font AFMs: Adobe AFM notice.
>   - Shipping fonts next to GPL code is aggregation. Glyph outlines embedded in generated SVG and HTML are output documents, which OFL, Vera and BaKoMa all permit.
> - Test-only data: AMS cmr10.pfb (OFL) and Courier 10 (Bitstream-Charter). Not used.
> - ColorBrewer (Apache-2.0), gist/yorick colormaps (BSD-style LLNL notice), Solarized/Qt editor (MIT), JSXTools (CC0): all permissive.
>
> Pillow bundled libraries:
> - **Loaded during report generation** (measured): libjpeg-turbo (IJG/BSD-3), liblzma (0BSD/PD), OpenJPEG (BSD-2), libtiff (libtiff), libxcb/libXau (X11), zlib-ng (Zlib). All permissive and GPLv3-compatible.
> - Also bundled, per the SBOM:
>   - FreeType, HarfBuzz, lcms2, libwebp, libavif, brotli: permissive.
>   - FriBiDi (LGPL-2.1+, loaded only if present on the system) and libimagequant (GPL-3.0+, not in the macOS wheel's `.dylibs`): both GPLv3-compatible.
>
> **Recommendation: accept matplotlib for the `report` extra.** No component of the closure is GPL-3.0-or-later-incompatible.

## 2. Geometry verification, §4 (FreeType row)
Source: `validation/reports/geometry-verification.md`, branch `verify/geometry`, commit
`b65a270` (independent reviewer of the geometry module, 2026-12-10), licence table of the `cad`
extra:

> | FreeType (`libfreetype.6`) and VTK's `vtkfreetype` | FTL or GPLv2 "(any later version can be used also)" — upstream LICENSE.TXT; conda-forge's `GPL-2.0-only OR FTL` understates it | compatible either way: FTL is GPLv3-compatible (FSF, and upstream LICENSE.TXT); or elect GPL-2.0-or-later |

and its recommendation 5:

> 5. Correct the matplotlib override note: FTL is GPL-incompatible only with **GPLv2**; it is
>    GPLv3-compatible (FSF, upstream). This does not change the outcome, because GPL-2.0-or-later
>    is elected.

The references that table cites are defined in `SOURCES.md` of that branch as:

> - [FSF-LICENSES] Free Software Foundation, *Various Licenses and Comments about Them*,
>   https://www.gnu.org/licenses/license-list.html (read 2026-12-10). — Used for: GPL-3.0
>   compatibility of FTL ("compatible with GPLv3 … incompatible with GPLv2"), IJG, LGPL-2.1,
>   Apache-2.0, Expat, Modified BSD, Python licence, OFL-1.1 in the `cad` extra licence review.
> - [FT-LICENSE] The FreeType Project, `LICENSE.TXT` as vendored in VTK v9.6.2
>   (ThirdParty/freetype/vtkfreetype/LICENSE.TXT, read 2026-12-10). — Used for: dual licence FTL
>   or GPLv2 "(any later version can be used also)".

## 3. Control path (this branch)
`validation/reports/control-verification.md` §12.3 (re-check of PR #22, matplotlib / `control`-extra rows): the
native libraries mapped into the process on the control path were measured with `lsof`
(`_c_internal_utils`, `_image`, `_path`, `ft2font`, `_backend_agg`, `_macosx`, PIL `_imaging`
plus 7 permissive dylibs, kiwisolver); **Qhull is not loaded** on that path either
(`tests/verify_control_recheck_fixes.py::test_control_extra_control_path_does_not_load_qhull`).

## 4. DejaVu fonts (read for this file)
The wheel ships 14 DejaVu TrueType fonts in `matplotlib/mpl-data/fonts/ttf/` with
`mpl-data/fonts/ttf/LICENSE_DEJAVU` (99 lines, read 2026-12-10 from the installed 3.11.2 wheel).
That file is not part of the dist-info `LICENSE`, so it was missing from the declared expression
(re-check nit N6). Its content:
- "Fonts are (c) Bitstream (see below). DejaVu changes are in public domain." —
  `LicenseRef-Public-Domain`.
- The Bitstream Vera Fonts licence (2003): free redistribution and modification; modified fonts
  must be renamed away from "Bitstream"/"Vera"; the fonts may not be sold by themselves. SPDX id
  `Bitstream-Vera` ("Bitstream Vera Font License", confirmed on spdx.org/licenses on
  2026-12-10).
- "Glyphs imported from Arev fonts are (c) Tavmjong Bah": a licence with the same structure
  (rename away from "Tavmjong Bah"/"Arev"; not sold by themselves). No SPDX id was found for it
  (spdx.org/licenses/Arev.json: 404 on 2026-12-10), so it is `LicenseRef-Arev-Fonts`.

AeroForge does not rely on GPL compatibility of these font licences: like the other bundled
fonts they are separate data files shipped in matplotlib's own wheel (aggregation), and AeroForge
declares matplotlib as an optional requirement without bundling it.
