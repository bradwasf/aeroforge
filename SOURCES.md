# Source registry

Only sources whose content was actually consulted are listed. Each entry states what was used
and how it was verified. Format:

`[KEY] Author(s), Title, Publisher/Report no., Year. URL/DOI if public. — Used for: … — Verified: …`

## Standards and reports
- [NIMA-TR8350.2] National Imagery and Mapping Agency, *Department of Defense World Geodetic System
  1984: Its Definition and Relationships with Local Geodetic Systems*, TR8350.2, 3rd ed., 2000.
  — Used for: WGS 84 defining/derived constants in `aeroforge_core::constants`.
  — Verified (research worker, 2026-12-10): copy of the 3rd ed. dated 4 July 1997 incl. Amendment 1
  (3 Jan 2000), Internet Archive snapshot of
  http://earth-info.nga.mil/GandG/publications/tr8350.2/wgs84fin.pdf (sha256 df2004…3309; NGA site
  reset connections). a, 1/f, GM, ω match Table 3.1 (p.3-5); γe, γp, k match Table 3.4 (p.3-7);
  derived b, e² match Table 3.3 to 4.5e-5 m and 1.3e-15. No value discrepancy. Note: edition date is
  1997 (3rd ed.) + 2000 amendment, not "3rd ed., 2000".
- [NIST-SP811] A. Thompson, B. N. Taylor, *Guide for the Use of the International System of Units*,
  NIST SP 811, 2008. — Used for: exact conversion factors in `aeroforge_core::units`.
- [NACA-R460] E. N. Jacobs, K. E. Ward, R. M. Pinkerton, *The Characteristics of 78 Related
  Airfoil Sections from Tests in the Variable-Density Wind Tunnel*, NACA Report 460, 1933
  (reprint). NTRS 19930091108. — Used for: NACA thickness polynomial and its defining
  conditions (report p. 4), four-digit mean line, LE radius 1.10 t² and the
  perpendicular-to-mean-line combination (p. 5) in `aeroforge.geometry.airfoil`.
  — Verified: equations transcribed from the scanned pages (rendered and read 2026-12-10);
  tests evaluate an independent transcription. — Erratum R-1 (Fig. 1, x = 0.05: table
  5.925 %, equation 5.92447 %): see the [NACA-R824] entry.
- [NACA-R537] E. N. Jacobs, R. M. Pinkerton, *Tests in the Variable-Density Wind Tunnel of
  Related Airfoils Having the Maximum Camber Unusually Far Forward*, NACA Report 537, 1935.
  NTRS 19930091610. — Used for: five-digit simple mean-line equations (p. 521) and Table I
  values of m and k₁ for the 210–250 lines (p. 522). — Verified: transcribed from the scan;
  the reflexed-line constants (Table I, 221–251) were read but are not used.
- [NACA-R824] I. H. Abbott, A. E. von Doenhoff, L. S. Stivers Jr., *Summary of Airfoil Data*,
  NACA Report 824, 1945. NTRS 19930090976. — Used for: five-digit numbering (design lift
  coefficient = 3/2 × first digit, in tenths) and linear scaling of mean lines ("NACA 430 …
  multiplying the data for the NACA 230 mean line by the ratio 4:2", p. 5); combination
  equations (1)–(4), p. 4. — Verified: read from the scanned pages 2026-12-10.
  — Independently re-verified (geometry verifier, 2026-12-10): R460 p. 4 coefficients,
  conditions and Fig. 1 table (20 % basic ordinates), p. 5 mean line, LE radius and Fig. 2
  NACA 6321 worked example; R537 p. 521 equations and Table I (all ten rows); R824 p. 4
  eqs. (1)–(4), p. 5 numbering and the 4:2 / 6:2 scaling sentence, and Supplementary data III
  (report pp. 98–99 = PDF pp. 103–104) NACA 2412 and NACA 23012 ordinates. Reference
  findings (source errata, not code defects; the defining equations are the reference):
  **R-1** — R460 Fig. 1 prints 5.925 % at x = 0.05 where its own equation gives 5.92447 %
  (a last-digit error in the 1933 table); **R-2** — the R824 supplementary ordinate tables
  deviate from the defining equations by up to 1.84e-4 c (2412, lower surface, x = 0.60) and
  2.99e-4 c (23012, lower surface, x = 0.0125). Use the equations, not the tables, as
  reference (validation/reports/geometry-verification.md; docs/modules/geometry.md).
- [GLTF2] Khronos Group, *glTF 2.0 Specification*, version 2.0.1, 2021.
  https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html — Used for: coordinate system and
  units (§3.4: right-handed, +Y up, +Z forward, −X right, metres), GLB container (§4.4: magic
  0x46546C67, version 2, JSON chunk 0x4E4F534A padded with spaces, BIN chunk 0x004E4942 padded
  with zeros, 4-byte alignment), accessor alignment and POSITION min/max requirements (§3.6,
  §3.7.2.1), node matrix column-major, primitive modes 3 = LINE_STRIP, 4 = TRIANGLES, target
  codes 34962/34963. — Verified: text of the published HTML read 2026-12-10.
- [GLTF-VALIDATOR] Khronos Group, *glTF-Validator* 2.0.0-dev.3.10 (npm package
  `gltf-validator`, Apache-2.0). — Used for: independent validation of the `.glb` writer (run
  outside the repository, 2026-12-10). — Verified: 0 errors, 0 warnings, 0 infos, 0 hints on
  the fixture-aircraft export.
- [FSF-LICENSES] Free Software Foundation, *Various Licenses and Comments about Them*,
  https://www.gnu.org/licenses/license-list.html (read 2026-12-10). — Used for: GPL-3.0
  compatibility of FTL ("compatible with GPLv3 … incompatible with GPLv2"), IJG, LGPL-2.1,
  Apache-2.0, Expat, Modified BSD, Python licence, OFL-1.1 in the `cad` extra licence review.
- [FT-LICENSE] The FreeType Project, `LICENSE.TXT` as vendored in VTK v9.6.2
  (ThirdParty/freetype/vtkfreetype/LICENSE.TXT, read 2026-12-10). — Used for: dual licence FTL
  or GPLv2 "(any later version can be used also)".
- [OCCT-EXC] Open CASCADE SAS, `OCCT_LGPL_EXCEPTION.txt` (Open CASCADE exception v1.0 to
  LGPL-2.1), github.com/Open-Cascade-SAS/OCCT (read 2026-12-10). — Used for: notice condition
  of the exception ("prominent notice … that it makes use of … Open CASCADE Technology").
- [CF-RECIPES] conda-forge feedstock recipes (`recipe/meta.yaml` / `recipe.yaml`, `license:`
  field) for occt, freeimage, libraw, freetype, libjpeg-turbo, libtiff, libpng, zlib, xz, zstd,
  openjpeg, openjph, libwebp, lerc, openexr, imath, libdeflate, fmt, lcms2, jxrlib, libcxx
  (read 2026-12-10). — Used for: licences of the libraries bundled in the cadquery-ocp wheel
  (which carries no notices for them; the wheel's dylibs were built by conda-forge
  rattler-build per embedded build paths).

## Textbooks
- [SLJ2016] B. L. Stevens, F. L. Lewis, E. N. Johnson, *Aircraft Control and Simulation*, 3rd ed.,
  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md).

## Software (source code consulted)
- [SCIPY-RK] SciPy developers, `scipy/integrate/_ivp/rk.py` (class `RK45`, `RkDenseOutput`),
  BSD-3-Clause, main branch as fetched 2026-12-10.
  https://raw.githubusercontent.com/scipy/scipy/main/scipy/integrate/_ivp/rk.py
  — Used for: Dormand–Prince 5(4) coefficients C, A, B, E and the quartic dense-output matrix P
  (the file cites Dormand & Prince 1980 and Shampine 1986) in `aeroforge_core::integrate`;
  step-ratio bounds 0.2 / 10 and safety factor 0.9.
  — Verified: rational values transcribed into `DP_*` constants. A test independently checks
  all order conditions up to order 5 for b, order 4 for b̂, and the continuous order-4
  conditions for P.
- [QUADPACK-QK15] R. Piessens, E. de Doncker, QUADPACK `qk15.f` (15-point Gauss–Kronrod rule),
  netlib. https://www.netlib.org/quadpack/qk15.f
  — Used for: G7/K15 abscissae XGK and weights WGK, WG in `aeroforge_core::quadrature`.
  — Verified: 16-digit DATA values transcribed. A test independently checks exactness of K15
  to degree 22 and of G7 to degree 13 (worst relative error 6.4e-16).

## Reference-aircraft sources (research worker, accessed 2026-12-10)
- [SUIT-TND6643] W. T. Suit, *Aerodynamic Parameters of the Navion Airplane Extracted from Flight
  Data*, NASA TN D-6643 (L-7910), 1972. https://ntrs.nasa.gov/citations/19720011369
  — Used for: Navion geometry, mass, inertia (Table I), flight conditions (Table II), flight-extracted
  derivatives (Tables VII, IX, XII, XIII). — Verified: each value read from rendered page image and
  PDF text layer (PDF sha256 330fae…8a70); see data/reference/navion/source-data.json.
- [TEPER-CR96008] G. L. Teper, *Aircraft Stability and Control Data*, STI TR-176-1, NASA CR-96008,
  1969. https://ntrs.nasa.gov/citations/19690022405 — Used for: Navion nominal condition, estimated
  nondimensional/dimensional derivatives, transfer-function/mode factors (Section X, Tables X-A…X-H);
  control-sign definitions (App. A p.A-4). — Verified: image + text layer; three OCR errors found and
  resolved from the image (Iz, Mach, CYδr).
- [SHIVERS-TND5857] J. P. Shivers, M. P. Fink, G. M. Ware, *Full-Scale Wind-Tunnel Investigation of
  the Static Longitudinal and Lateral Characteristics of a Light Single-Engine Low-Wing Airplane*,
  NASA TN D-5857, 1970. https://ntrs.nasa.gov/citations/19700022370 — Used for: tunnel-airplane
  dimensions (pp.2–4). — Verified: text layer read; aircraft identity (Navion) inferred via Suit ref. 9.
- [HEFFLEY-CR2144] R. K. Heffley, W. F. Jewell, *Aircraft Handling Qualities Data*, NASA CR-2144,
  1972. https://ntrs.nasa.gov/citations/19730003312 — Used for: candidate screening only (no Navion
  section found in text layer). — Verified: text search only.
- [RATVASKY-TM105977] T. P. Ratvasky, R. J. Ranaudo, *Icing Effects on Aircraft Stability and Control
  Determined from Flight Data: Preliminary Results*, NASA TM-105977 / AIAA 93-0398, 1993.
  https://ntrs.nasa.gov/citations/19930005642 — Used for: DHC-6 candidate ranking (Table 1 physical
  characteristics). — Verified: text layer of Table 1 only.
- [MATT-GAMMA2025] J. J. Matt, G. V. Altamirano, *System Identification of an Octocopter in Hover
  using Full-Harmonic Orthogonal Multisine Inputs*, NTRS 20250006234 (conference submission draft
  v3), 2025. https://ntrs.nasa.gov/citations/20250006234 — Used for: multirotor reference
  recommendation (Table 1, p.4). — Verified: born-digital text layer, single read.
- [CORRIGAN-TM20240013453] P. E. Corrigan, J. J. Matt, G. D. Asper, *Design and Testing of an
  Octocopter for Aerodynamic and Power Consumption Modeling*, NASA/TM-20240013453.
  https://ntrs.nasa.gov/citations/20240013453 — Used for: GAMMA vehicle description. — Verified: text
  layer pp.9–10.

## Solver sources (accessed 2026-12-10)
- [AVL-3.52] M. Drela, H. Youngren, AVL 3.52 source, https://web.mit.edu/drela/Public/web/avl/
  (avl3.52.tgz sha256 0b588e…849b). — Used for: capability list, licence (GPL-2.0-or-later headers),
  build system and X11 dependency analysis. — Verified: web page + unpacked source (not built).
- [XFOIL-6.99] M. Drela, H. Youngren, XFOIL 6.99 source, https://web.mit.edu/drela/Public/web/xfoil/
  (xfoil6.99.tgz sha256 5c0250…be40). — Used for: as AVL. — Verified: web page + unpacked source.
- [GH-META] GitHub REST API (`gh api repos/<owner>/<repo>`, `/license`, `/releases/latest`,
  `/commits?per_page=1`) and PyPI JSON API (`https://pypi.org/pypi/<name>/json`) for licence,
  release and wheel data of every tool in docs/research/landscape.md. — Verified: raw API responses
  on 2026-12-10; `uv pip compile --python-platform aarch64-apple-darwin --python-version 3.13
  --only-binary :all:` resolved aerosandbox, neuralfoil, jsbsim, control, optvl, openmdao, aviary,
  openaerostruct, gmsh, cadquery, casadi.

## Licensing sources (accessed 2026-12-10)
- [FSF-LICENSE-LIST] Free Software Foundation, *Various Licenses and Comments about Them*,
  https://www.gnu.org/licenses/license-list.html (read via Internet Archive snapshot
  20261209225212). — Used for: NOSA 1.3 (non-free, not GPL-compatible), Apache-2.0/GPLv3, MPL-2.0
  §3.3, GPLv2/GPLv3, LGPLv3, AGPLv3 entries.
- [FSF-GPL-FAQ] Free Software Foundation, *Frequently Asked Questions about the GNU Licenses*,
  https://www.gnu.org/licenses/gpl-faq.html (snapshot 20261209192039). — Used for: #MereAggregation,
  #LGPLStaticVsDynamic, #AGPLGPL, #GPLOutput.
- [ASF-GPL] Apache Software Foundation, *Apache License v2.0 and GPL Compatibility*,
  https://www.apache.org/licenses/GPL-compatibility.html. — Used for: Apache-2.0 → GPLv3 one-way.
- [OSI-NASA13] Open Source Initiative, *NASA Open Source Agreement 1.3*,
  https://opensource.org/license/nasa1-3-php — Used for: OSI-approved status (SPDX NASA-1.3).

## Landscape validation and metadata sources (sub-survey, accessed 2026-12-10)
- [LANDSCAPE-VV] Sources opened by the research sub-survey. Each is used only for the claim stated in
  docs/research/landscape.md (validation table and non-GitHub metadata). — Verified: opened
  2026-12-10. Full text not opened (metadata or abstract only) where the table says "partial".
  Sharpe MIT PhD thesis 2024 (github.com/peterdsharpe/AeroSandbox, tutorial/); arXiv 2503.16323;
  NTRS 20210017397, 20150001263, 20220000003, 20140006172; su2code.github.io/vandv/Flat_Plate;
  su2code.github.io/tutorials/Inviscid_Wedge; Ashton & Skaperdas, J. Aircraft 2019 (ora.ox.ac.uk);
  suave.stanford.edu/publications/2022_SUAVE_V&V.pdf; openmdao.github.io/Aviary/theory_guide/
  comparison_to_flops.html; umich.edu/~mdolaboratory/pdf/{Chauhan2018b,Brelje2018a,Gray2019a}.pdf;
  mdpi.com/2226-4310/6/8/87; mdpi.com/2076-3417/11/8/3385; mdpi.com/2226-4310/11/5/359;
  flow.byu.edu/FLOWUnsteady/theory/validation; fzt.haw-hamburg.de (Budziak 2015);
  flow5.tech/xflr5/docs; seamplex.com/feenox/tests/nafems/le10; calculix.de; dhondt.de;
  gitlab.com/codeaster/src; spdx.org/licenses/Gmsh-exception.html; openfoam.org/release/14;
  openfoam.com/download; flightgear.org/download; sourceforge.net/projects/xflr5;
  tornado.redhammer.se; openvsp.org/download.php; github.com/MIT-LAE/pyna; github.com/RCAIDE/RCAIDE;
  dust.polimi.it; docs.px4.io; ardupilot.org/dev/docs; pdas.com/panair.html;
  software.nasa.gov/software/ARC-14275-1 and ARC-15819-1.

## Geometry import formats (T24, D-043; accessed 2026-12-10)
No code from any of these sources is copied into AeroForge; they define file-format semantics.
Downloaded files were treated as untrusted data.
- [AVL-DOC] M. Drela, H. Youngren, *AVL 3.50 User Primer*, `avl_doc-AVL350-04242025.txt`, in the
  AVL 3.52 release `AVL3.52rel09032025` ([AVL-3.52], GPL-2.0-or-later). — Used for: `.avl`
  header, SURFACE/BODY/SECTION/CONTROL/AFILE/AIRFOIL/NACA/SCALE/TRANSLATE/ANGLE/YDUPLICATE
  keywords, the coordinate system and the `.mass` file (Lunit/Munit/Tunit, column order,
  multiplier/adder lines) in `aeroforge.io.avl`. — Verified: text read; behaviour cross-checked
  by running AVL 3.52 on original vs exported files (tests/test_geometry_import_formats.py).
- [AVL-SRC] M. Drela, H. Youngren, AVL 3.52 source files `src/ainput.f` (RDLINE comment and
  keyword rules), `src/amake.f` (MAKESURF: ANGLE + Ainc, SCALE/TRANSLATE order) and
  `src/amass.f` (mass-file parsing) of [AVL-3.52]. — Used for: points where [AVL-DOC] is
  ambiguous. — Verified: read; no code transcribed.
- [OPENVSP-3.51] NASA, *OpenVSP* 3.51.2 (macOS application, NOSA-1.3), https://openvsp.org —
  Used for: parameter, group and API names (bundled `help/`, `scripts/` examples and the
  `vspscript` API) and, executed as an oracle, the geometry of test models (wing panel chain,
  sweep/twist locations, relative dihedral/twist, XForm rotation order and parent attachment,
  sub-surface u parameter, FileAirfoil axes and point-list syntax, Fuselage/Stack stations) via
  `CompVecPnt01` surface points. — Verified: tests/data/geometry_import/vsp3 (`oracle.json`,
  `make_fixture.vspscript`); no OpenVSP source code was read.
- [XFLR5] A. Deperrois, *XFLR5* v6.62 source (SVN trunk r1506,
  https://svn.code.sf.net/p/xflr5/code/trunk/xflr5/xflr5v6/; GPL-3.0 `License.txt`, files
  GPL-2.0-or-later): `xflobjects/xml/xmlplanewriter.cpp`, `xmlplanereader.cpp`,
  `objects3d/wing.cpp`, `surface.cpp`, `plane.cpp`; and *XFLR5 v6.02 Guidelines* (PDF,
  https://sourceforge.net/projects/xflr5/files/Guidelines.pdf/download). — Used for: `explane`
  element names, units block, developed-span/dihedral/twist semantics, fin and
  double/symmetric fin construction, point and volume masses. — Verified: read for semantics
  only (element names, enum strings); no code copied.
- [CPACS] DLR, *CPACS* 3.5.1 schema `schema/cpacs_schema.xsd` and example
  `examples/simpleAircraft.xml` (Apache-2.0), https://github.com/DLR-SL/CPACS/tree/v3.5.1 —
  Used for: document structure, units (SI, degrees), transformation order (scaling → rotation →
  translation, intrinsic x-y'-z''), positionings and their chaining, parentUID/refType, profile
  point lists and ordering, componentSegment/segment η, trailing-edge devices and control
  parameters, header version fields. — Verified: schema documentation read (line references
  kept with the importer research notes).
- [TIGL] DLR, *TiGL* main branch at commit 48c9fa6167436ab272173533d3d894e439a3d64a (Apache-2.0),
  https://github.com/DLR-SC/tigl; and B. Siggel et al., "TiGL: An Open Source Computational
  Geometry Library for Parametric Aircraft Design", Math. Comput. Sci. 13 (2019) 367–389,
  doi:10.1007/s11786-019-00401-y (arXiv:1810.10795). — Used for: confirming [CPACS] semantics
  where the schema text is ambiguous: positioning vector Rx(ν)·Rz(−φ)·(0, L, 0), transformation
  chain, profile LE = point farthest from the TE, absLocal parent translation only. — Verified:
  read; no code copied.
- [LOC-STL] Library of Congress, *Sustainability of Digital Formats*: STL family (fdd000504),
  STL binary (fdd000505), STL ASCII (fdd000506),
  https://www.loc.gov/preservation/digital/formats/fdd/fdd000504.shtml (and …505, …506). — Used
  for: binary layout (80-byte header, 32-bit little-endian triangle count, 50 bytes per facet:
  12 little-endian float32 + 2-byte attribute count), ASCII records (solid/facet normal/outer
  loop/vertex/endloop/endfacet/endsolid), no length unit, counter-clockwise outward winding. The
  pages state the original 3D Systems specification (1989) could not be located. — Verified:
  pages read 2026-12-10.
- [OBJ-SPEC] Wavefront Technologies, *Object Files (.obj)*, Appendix B1 of the Advanced
  Visualizer manual (c. 1992), as reproduced by P. Bourke, https://paulbourke.net/dataformats/obj/
  and described by the Library of Congress (fdd000507,
  https://www.loc.gov/preservation/digital/formats/fdd/fdd000507.shtml). — Used for: `v x y z [w]`,
  `f v/vt/vn` forms, 1-based indices, negative indices relative to the element's position in
  the file, backslash line continuation, counter-clockwise front faces; no length unit. —
  Verified: pages read 2026-12-10 (both partially: first ~40 000 characters).
