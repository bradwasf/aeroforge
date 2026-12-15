# Source registry

Only sources whose content was actually consulted are listed. Each entry states what was used
and how it was verified. Format:

`[KEY] Author(s), Title, Publisher/Report no., Year. URL/DOI if public. — Used for: … — Verified: …`

## Standards and reports
- [NIMA-TR8350.2] National Imagery and Mapping Agency, *Department of Defense World Geodetic System
  1984: Its Definition and Relationships with Local Geodetic Systems*, TR8350.2, 3rd ed., 2000.
  — Used for: WGS 84 defining/derived constants in `aeroforge_core::constants`.
  — Verified: values are the published defining parameters (Table 3.1) and normal-gravity constants (Table 3.4).
  — Verified (T03, aeroforge-atmos): read a copy of TR8350.2 3rd ed. incl. Amendment 1 (3 Jan 2000)
  obtained from gis-lab.info/docs/nima-tr8350.2-wgs84fin.pdf (mirror; not an NGA URL). Checked Table 3.1
  (a, 1/f, ω, GM), Table 3.3 (e² = 6.69437999014e-3), Table 3.4 (γe, γp, k, m = 0.00344978650684), and the
  equations used by `aeroforge_atmos::gravity`: eq. 4-1 (Somigliana) and eq. 4-3 (second-order height
  expansion), p. 4-1/4-2. The values in `aeroforge_core::constants` match the document.
  — Verified (research worker, 2026-12-10): copy of the 3rd ed. dated 4 July 1997 incl. Amendment 1
  (3 Jan 2000), Internet Archive snapshot of
  http://earth-info.nga.mil/GandG/publications/tr8350.2/wgs84fin.pdf (sha256 df2004…3309; NGA site
  reset connections). a, 1/f, GM, ω match Table 3.1 (p.3-5); γe, γp, k match Table 3.4 (p.3-7);
  derived b, e² match Table 3.3 to 4.5e-5 m and 1.3e-15. No value discrepancy. Note: edition date is
  1997 (3rd ed.) + 2000 amendment, not "3rd ed., 2000".
- [US76] NOAA, NASA, USAF, *U.S. Standard Atmosphere, 1976*, NASA-TM-X-74335 (NOAA-S/T 76-1562),
  1976. https://ntrs.nasa.gov/citations/19770009539 (scanned PDF, no usable text layer).
  — Used for: `aeroforge_atmos::isa` and `gravity::inverse_square`. Defining constants (Table 2:
  R*, g0, P0, r0, T0, β, γ; S = 110.4 K from §1.3.11, printed as "110 K" in Table 2B), M0 (§1.2.4),
  layer table (Table 4), M/M0 for 80–86 km (Table 8, p. 9), eqs. 17–19, 22, 23, 33a, 33b, 42, 50,
  51, 52, and the §1.2.4 note that the main tables omit M/M0 for 80–86 km.
  — Verified: equations and constants read from page images of Part 1 (pp. 2–3, 8–12, 15, 18–19).
  Main-table values were transcribed from Part 4 Tables I, II and III (geometric-altitude pages
  pp. 51–68, 77–91, 99–115) and Table 8 into `validation/reference/us1976_table.csv`, with page
  references. Found one discrepancy in the
  source: Table 8 H at Z = 81.5 km (80468.2 printed vs 80468.32 from eq. 18).
  — Verified: §1.3.11 (p. 19) read from the page image:
  eq. 51 "fails for conditions of very high and very low temperatures"; no numeric range is given.
  Fig. 25 (p. 25), the range of systematic variability of temperature, read as a graph: the 1 % cold
  extreme is about 123 K near 80 km. Used for the ISA+ΔT temperature-bound recommendation.
- [MIL-F-8785C] Department of Defense, *Military Specification: Flying Qualities of Piloted
  Airplanes*, MIL-F-8785C, 5 November 1980 (distribution unlimited). Copy from everyspec.com
  (MIL-F-8785C.028392.pdf, scanned).
  — Used for: `aeroforge_atmos::turbulence` (Dryden spectra §3.7.1.2; p, q, r spectra and the
  correlations in §3.7.5; scale length 1750 ft in §3.7.2.1; low-altitude σw = 0.1 u20 in §3.7.3.4,
  with Fig. 10 for Lu = Lv = h/(0.177 + 0.000823h)^1.2 and Lw = h, and Fig. 11 for
  σu/σw = σv/σw = (0.177 + 0.000823h)^−0.4, 10–1000 ft) and `wind::LogWind::mil_f_8785c`
  (§3.7.3.2, z0 = 0.15 ft for Category C and 2.0 ft otherwise).
  — Verified: read from page images (pp. 45–60). Not used: the Fig. 7 exceedance curves and the
  Fig. 9 wind probabilities (graphs only), the von Kármán form, discrete gusts, and carrier
  airwake. MIL-HDBK-1797 was NOT consulted (no official full-text copy found).
  — Verified (research worker, 2026-12-10): copy of the 3rd ed. dated 4 July 1997 incl. Amendment 1
  (3 Jan 2000), Internet Archive snapshot of
  http://earth-info.nga.mil/GandG/publications/tr8350.2/wgs84fin.pdf (sha256 df2004…3309; NGA site
  reset connections). a, 1/f, GM, ω match Table 3.1 (p.3-5); γe, γp, k match Table 3.4 (p.3-7);
  derived b, e² match Table 3.3 to 4.5e-5 m and 1.3e-15. No value discrepancy. Note: edition date is
  1997 (3rd ed.) + 2000 amendment, not "3rd ed., 2000".
- [NIST-SP811] A. Thompson, B. N. Taylor, *Guide for the Use of the International System of Units*,
  NIST SP 811, 2008. — Used for: exact conversion factors in `aeroforge_core::units`.
- [LADSON-TM4074] C. L. Ladson, *Effects of Independent Variation of Mach and Reynolds Numbers on
  the Low-Speed Aerodynamic Characteristics of the NACA 0012 Airfoil Section*, NASA TM-4074, 1988.
  https://ntrs.nasa.gov/citations/19880019495 — Used for: XFOIL model-form uncertainty
  (`aeroforge.solvers.aero.xfoil.MODEL_FORM`), from Table I (M 0.15,
  free transition, six Reynolds numbers) as transcribed in the benchmark case
  `ladson1988.naca0012.m015.free` (validation/benchmarks on feat/benchmarks, which carries the
  same entry). — Verified: the transcription was checked on feat/benchmarks (every cell read
  from page images, OCR cross-check, 30 % blind second read); the report itself was not re-read
  for this use. The comparison procedure is in tests/verify_avl_xfoil_xfoil.py and
  tests/test_solvers_xfoil_model_form.py.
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
  — Read again independently (2026-12-10): R460 p. 4 coefficients,
  conditions and Fig. 1 table (20 % basic ordinates), p. 5 mean line, LE radius and Fig. 2
  NACA 6321 worked example; R537 p. 521 equations and Table I (all ten rows); R824 p. 4
  eqs. (1)–(4), p. 5 numbering and the 4:2 / 6:2 scaling sentence, and Supplementary data III
  (report pp. 98–99 = PDF pp. 103–104) NACA 2412 and NACA 23012 ordinates. Reference
  findings (source errata, not code defects; the defining equations are the reference):
  **R-1** — R460 Fig. 1 prints 5.925 % at x = 0.05 where its own equation gives 5.92447 %
  (a last-digit error in the 1933 table); **R-2** — the R824 supplementary ordinate tables
  deviate from the defining equations by up to 1.84e-4 c (2412, lower surface, x = 0.60) and
  2.99e-4 c (23012, lower surface, x = 0.0125). Use the equations, not the tables, as
  reference (docs/modules/geometry.md).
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

- [NBS-C564] J. Hilsenrath et al., *Tables of Thermal Properties of Gases*, NBS Circular 564, 1955.
  https://nvlpubs.nist.gov/nistpubs/Legacy/circ/nbscircular564.pdf
  — Used for: the sourced lower temperature bound for ISA+ΔT (test
  `delta_t_below_sourced_minimum_is_rejected`).
  — Verified: text layer read. Table 1-B (printed p. 10) gives air viscosity
  as A·T^{3/2}/(T + B) with A = 145.8 and B = 110.4, i.e. US76's β and S. Table 2-8 tabulates
  100–1900 K. Printed p. 18: "the reliability of the viscosities can be assessed as being within
  2 percent".
- [NACA-R1135] Ames Research Staff, *Equations, Tables, and Charts for Compressible Flow*, NACA
  Report 1135, 1953. https://ntrs.nasa.gov/citations/19930091059
  — Used for: the γ(T) deviation from 1.40 behind the recommended ISA+ΔT upper bound.
  — Verified: table "Variation of ratio of specific heats with
  temperature" (printed p. 627), read from the page image. γ = 1.400, 1.399, 1.396, 1.392, 1.387 and
  1.381 at 500, 600, 700, 800, 900 and 1000 °R (thermally perfect air, Θ = 5500 °R).
- [NASA-TND6945] E. J. Hopkins, *Charts for Predicting Turbulent Skin Friction from the Van Driest
  Method (II)*, NASA TN D-6945, October 1972. https://ntrs.nasa.gov/citations/19730001588
  — Used for: the low-temperature limit of Sutherland's law.
  — Verified: text layer, PDF p. 8: the Keyes formula "should give more
  accurate values than the Sutherland formula at low temperatures … At temperatures above about
  111° K (200° R), these two formulas give values of viscosity that agree within 3 percent."
- [NIST-WEBBOOK-N2O2] NIST Chemistry WebBook, SRD 69, phase-change data for nitrogen
  (https://webbook.nist.gov/cgi/cbook.cgi?ID=C7727379&Mask=4) and oxygen
  (https://webbook.nist.gov/cgi/cbook.cgi?ID=C7782447&Mask=4), accessed 2026-12-10.
  — Used for: the condensation argument for the ISA+ΔT lower bound.
  — Verified (pages read): N2 Tboil 77.34 K and Ttriple 63.14 K;
  O2 Tboil 90.2 K and Ttriple 54.33 K.

- [JOHNSON2004] W. Johnson, "Model for Vortex Ring State Influence on Rotorcraft Flight
  Dynamics", presented at the AHS 4th Decennial Specialist's Conference on Aeromechanics,
  San Francisco, California, January 21–23, 2004. Public PDF (NASA Ames Rotorcraft Division):
  https://rotorcraft.arc.nasa.gov/Publications/files/Johnson%20AHS-SF2004.pdf (accessed
  2026-12-10). — Used for: the classification of axial flow states (normal working, vortex ring,
  turbulent wake, windmill brake; momentum theory valid only in the first and last), the remark
  that the momentum solution still gives a reasonable power estimate at small descent rates, and
  the "simpler baseline model" for the vortex-ring and turbulent-wake states,
  `V_z + v = V_z(a V_z² − b + c V_x²)` (velocities scaled by v_h = √(T/2ρA)), with
  `a = √5/6 = 0.373` and `b = (4√5 − 3)/6 = 0.991` obtained by matching axial-flow momentum theory
  at V_z = −2 and −1 (p. 14, section "Vortex Ring State Model"; Johnson attributes this model to
  his *Helicopter Theory*, Ref. 52, and to a widely used comprehensive analysis). Used in
  `aeroforge_dynamics::rotor` (docs/modules/dynamics.md §6) for the axial case V_x = 0 only.
  — Verified (dynamics fix worker, 2026-12-10): read the PDF text extracted with a local zlib
  stream decoder (no PDF library was available). The extraction dropped minus signs and some
  symbols, so the signs and the expressions √5/6 and (4√5 − 3)/6 were confirmed by re-deriving
  a and b from the two matching conditions; the re-derived values reproduce the printed 0.373
  and 0.991 (test `d1_baseline_curve_coefficients_and_continuity`). The c V_x² term (c = 0.598)
  and Johnson's full VRS model were read but not used.
  — Read again independently (2026-12-10): the same PDF (fetched
  2026-12-10, SHA-256 ca821da6…b249) was text-extracted with pdfminer.six in a scratch
  environment; minus signs and radicals are legible there. Read p. 2 (momentum branches
  `v = −V_z/2 ± √((V_z/2)² ± v_h²)`, the windmill-brake root "for V_z < −2v_h", the four flow
  states and "only in these regions is momentum theory valid"), p. 3 (κ = 1.10 to 1.15 in hover;
  the T&θ inflow method "depends on the assumptions of no stall and constant lift-curve slope")
  and p. 14 (baseline model `V_z + v = V_z(a V_z² − b + c V_x²)` "for (1.5V_x² + (2V_z + 3)²) < 1",
  "a = √5/6 = 0.373 and b = (4√5–3)/6 = 0.991", and "the measured data suggest that it is
  appropriate to use momentum theory down to V_z = –1.5"). Used for an independent test reference
  (`tests/verify_ref/mod.rs::johnson_g`) and the Glauert forward-flight check.
  — Re-read by the implementer (2026-12-10). The same public PDF was
  downloaded again and text-extracted per page with pdfminer.six `extract_text` in a throw-away
  environment. Read:
  - printed p. 3: Glauert's forward-flight momentum relation `v = v_h²/√(V_x² + (V_z + v)²)`,
    with momentum theory valid only in the normal-working and windmill-brake states (printed
    page 3 in this copy).
  - p. 14: the simpler baseline model with its edgewise term `c V_x²`, `c = 0.598`, obtained by
    matching at V_x = 1, V_z = −1.5 (re-derived as 0.598020, test `rotor_edgewise::e1`), and the
    remark that it gives "small jumps at transitions for V_x > 0".
  - Table 3: the more elaborate baseline model (V_zA = −1.5, V_zB = −2.1, V_xC = 0.75). Read
    but **not** used: it would change the axial law.
  - Table 4: V_xM = 0.95, used as the edgewise end of the vortex-ring flag.
  These are now **used for edgewise flight** in `aeroforge_dynamics::rotor`
  (docs/modules/dynamics.md §6), together with the momentum-validity statement for the flags.

- [MCCROSKEY1987] W. J. McCroskey, *A Critical Assessment of Wind Tunnel Results for the NACA 0012
  Airfoil*, NASA TM-100019 (USAAVSCOM TM-87-A-5), 1987. Public: NTRS 19880002254,
  https://ntrs.nasa.gov/api/citations/19880002254/downloads/19880002254.pdf (accessed
  2026-12-10). — Used for: the bound 1.7 on the maximum lift coefficient of the NACA 0012
  (test `verify_recheck_rotor.rs::rc_r8_blade_stall_region_is_flagged`). — Verified: the PDF is a scan without a text layer; page images were
  extracted and read. Fig. 13 (p. 1-11), "Maximum lift vs. Reynolds number; Groups 1-2, no trip;
  M < 0.25": all data and both bounding curves lie at or below C_L,max ≈ 1.7 for Re = 2·10⁵ to
  2·10⁷ (upper curve ≈ 1.7 at Re ≥ 10⁷). Read from the figure, not a printed number: used only
  as an upper bound, with the model's mean c_l (1.81) clearly above it.
  — Checked by the implementer (2026-12-10): page images extracted with pypdf, and Fig. 13 viewed
  directly. The upper bounding curve is ≈ 1.72 at Re = 2·10⁷, and the highest data point
  ≈ 1.69. Now **used for** the default `RotorSpec.cl_max = 1.7`
  (`rotor::DEFAULT_CL_MAX`). It is a NACA 0012, low-Mach, steady value, so it serves
  as a generic flag threshold. Blades with other sections should set their own `cl_max`.
  — Re-read by the implementer (2026-12-10): page index 11 rendered at 300 dpi with
  PyMuPDF (PDF SHA-256
  9d392eb460a927dff295dda3d11f2a3042eba3b5a85e6b518be6e231fd5f99ef), axes calibrated on the printed tick marks
  (C_L 0–1.75, Re 2·10⁵–10⁷), and both bounding curves traced column by column where no data
  symbol overlaps them. Upper / lower curve: 1.49 / 1.35 at Re = 2·10⁶, 1.55 / ≈ 1.41 at
  2.5·10⁶, 1.63 / 1.50 at 4·10⁶, 1.66 / 1.53 at 5·10⁶, 1.69 / 1.56 at 7·10⁶, 1.71 / 1.58 at
  10⁷; ≈ 1.28 / ≈ 1.16 at 10⁶ (partly hidden by symbols, ±0.03). The upper curve reaches
  1.7/1.10 = 1.545 at Re ≈ 2.5·10⁶. **Used for** `rotor::CL_MAX_DEFAULT_MIN_RE` = 2.5·10⁶ (the
  default 1.7 overestimates every curve value by more than 10 % below it).

- [SELIG1995] M. S. Selig, J. J. Guglielmo, A. P. Broeren, P. Giguère, *Summary of Low-Speed
  Airfoil Data*, Vol. 1, SoarTech Publications, Virginia Beach, VA, 1995 (ISBN 0-9646747-1-8),
  UIUC Low-Speed Airfoil Tests program. Public: book PDF
  https://m-selig.ae.illinois.edu/uiuc_lsat/Low-Speed-Airfoil-Data-V1.pdf (SHA-256
  da6e1b71723a20c66ef6450011e42f3af26fc99147203daf2b2233ce14089de8) and tabulated data
  https://m-selig.ae.illinois.edu/pd/pub/lsat/volume01.zip (SHA-256
  124b990a3d22163cadf6efb8e805860e89275f2f987d96e4fbe7a07bda8e03ab), accessed 2026-12-10.
  — Used for: `rotor::LOW_RE_CL_MAX_NACA0009` = 0.84, the sourced low-Reynolds C_l,max offered
  for small rotors, and the low-Re flag rationale (docs/modules/dynamics.md §6).
  — Verified (implementer and a research sub-agent, 2026-12-10): in
  `volume01/LIFT01.TXT` (SHA-256 dd952c36845bb6ae454e5dab4169678501c42eb45a5ca048a51f39cefff6df51;
  data version Q01.00D, 12-05-1997, a 1998 re-reduction of the 1995 tests that the zip's
  README01.TXT says made "small changes to all quantities"), block "N0009.LFT", airfoil NACA 0009,
  builder M. Nankivil, comment "clean": Re = 79 900 (run MS00281; the run id follows each block)
  has C_l,max 0.838 at α = 10.79° on the rising sweep and 0.841 at 9.85° on the falling sweep
  (isolated post-stall point 0.849 at 17.94° not used); Re = 40 600, 60 900, 100 700 give 0.852,
  0.837 (falling 0.823), 0.836. The implementer read the 79 900 and 100 700 blocks directly. The
  sub-agent read the plotted lift curve in the book, Fig. 4.64 (continued), printed p. 142, panel
  Re = 80 000 (peak ≈ 0.83–0.86 at α ≈ 10°, consistent), and p. 3 (free-stream turbulence
  "less than 0.1%"), p. 18 (lift uncertainty 1.5 %), pp. 40–41 (laminar-separation-bubble
  "deadband" near 0°). Same file, other thin sections at Re ≈ 6·10⁴ / 10⁵: SD7003 1.032 / 1.086,
  E387 (A) 1.247 / 1.202 (sub-agent reading). The lift slope 5.6–5.8 /rad near zero lift is the
  sub-agent's straight-line fit to the tabulated −2° … 6° points, not a printed number.
  README01.TXT asks users to cite the volume and the UIUC Low-Speed Airfoil Tests program; the
  data files are distributed under the GNU GPL (GPL.TXT in the zip). Only the cited values are
  used; no data file is copied into this repository.

- [BRANDON2004] J. M. Brandon, J. V. Foster, G. H. Shah (NASA Langley), W. Gato, J. E. Wilborn
  (Boeing), *Comparison of Rolling Moment Characteristics During Roll Oscillations for a Low and a
  High Aspect Ratio Configuration*, AIAA paper. Public: NTRS 20040110349,
  https://ntrs.nasa.gov/api/citations/20040110349/downloads/20040110349.pdf (accessed
  2026-12-10). — Used for: the range of nondimensional roll rate at which forced-oscillation
  damping data are measured (rate clamp). — Verified (text extracted with pdfminer.six): Table 2, "|p̂| maximums during oscillations": transport model
  0.018 – 0.113, fighter model 0.005 – 0.238; p. 2: "Forced oscillation results for many
  configurations often show large variation in the linear damping derivatives with oscillation
  amplitude and frequency, especially near stall angles of attack."
  Now also **used for** the default `validity.nondim_rate_validated = 0.25`
  (`aero::DEFAULT_NONDIM_RATE_VALIDATED`): just above the largest tested |p̂| (0.238).

- [HOE-FASER-FO] G. Hoe (Boeing), D. B. Owens (NASA Langley), C. Denham, *Forced Oscillation Wind
  Tunnel Testing for FASER Flight Research Aircraft*, AIAA paper. Public: NTRS 20120014506,
  https://ntrs.nasa.gov/api/citations/20120014506/downloads/20120014506.pdf (accessed
  2026-12-10). — Used for: flight values of p̂ (rate clamp). — Verified (text extracted): "non-dimensional roll rates between p̂ = ±0.1 for most flights while
  some flights pushed it to p̂ = ±0.22" (sub-scale UltraStick flight data); test ranges
  |p̂| 0.01 → 0.098 and |r̂| 0.01 → 0.133, "dictated by balance load limits".
  Now also **used for** `DEFAULT_NONDIM_RATE_VALIDATED` (supporting [BRANDON2004]).

- [DENHAM-FASER-RB] C. Denham (Virginia Tech), D. B. Owens (NASA Langley), *Rotary Balance Wind
  Tunnel Testing for the FASER Flight Research Aircraft*, AIAA paper. Public: NTRS 20160010112,
  https://ntrs.nasa.gov/api/citations/20160010112/downloads/20160010112.pdf (accessed
  2026-12-10). — Used for: the nonlinearity of rotary data at high α (rate clamp). —
  Verified (text extracted): "non-dimensional spin rates from -0.5 to 0.5";
  "For zero degrees angle of attack the data are linear, as expected. At high angles of attack,
  for small angular rates, there is little functional dependence, while for higher rates there
  is some degree of functional dependence"; "the aerodynamic data is too nonlinear for
  extrapolation".

- [NACA-R755] R. R. Gilruth, *Requirements for Satisfactory Flying Qualities of Airplanes*, NACA
  Report No. 755. Public: NTRS 19930091834,
  https://ntrs.nasa.gov/api/citations/19930091834/downloads/19930091834.pdf (accessed
  2026-12-10). — Used for: the classical roll-performance level pb/2V = 0.07 (rate clamp).
  — Verified (OCR text layer extracted): "pilots judged the adequacy of their
  lateral control on the basis of the helix angle generated by the wing tip of the airplane.
  Airplanes giving values of pb/2V less than 0.07 were always considered unsatisfactory."

- [WOODMAN2007] O. J. Woodman, *An introduction to inertial navigation*, University of Cambridge
  Computer Laboratory Technical Report UCAM-CL-TR-696, 2007.
  https://www.cl.cam.ac.uk/techreports/UCAM-CL-TR-696.pdf
  — Used for: white-noise density ↔ ARW relation and units (estimation sensor models), Allan
  variance definition and the −½ slope / τ = 1 s reading (estimation consistency tools).
  — Verified (text extracted from the PDF): §3.2.2 eqs. 2–6 (σ_θ(t) = σ√(δt·t), ARW = σ_θ(1),
  units °/√h); §3.2.3 bias random walk; §5.1 eq. 19 (AVAR(t) = 1/(2(n−1)) Σ(a_{i+1} − a_i)²),
  eq. 20, "white noise appears … as a slope with gradient −0.5 … reading its value at t = 1".
- [RILEY2008] W. J. Riley, *Handbook of Frequency Stability Analysis*, NIST Special Publication
  1065, 2008. https://tf.nist.gov/general/pdf/2220.pdf
  — Used for: background on Allan-variance confidence intervals (χ² with equivalent degrees of
  freedom). The tolerance used in the estimation tests is derived independently in
  docs/modules/estimation.md §4. — Verified: §5.3.1 (simple ±σ/√N interval), §5.3.2 eqs. 44–45.

## Papers
- [SOLA2017] J. Solà, *Quaternion kinematics for the error-state Kalman filter*, arXiv:1711.02508,
  2017. https://arxiv.org/abs/1711.02508
  — Used for: 15-state error-state formulation of the GNSS/INS filter (`aeroforge.estimation.ins`).
  — Verified (text extracted from the PDF): Hamilton, scalar-first, local-to-global quaternion
  (§3.1.4, eqs. 151, 154); Exp of a rotation vector (eq. 101); Table 3 compositions
  (q_t = q ⊗ δq, δq = e^{δθ/2}); IMU model eqs. 231–232 and footnote 23 (Earth rate usually
  neglected); error-state kinematics eq. 238a–f; random-impulse covariances eqs. 262–265;
  injection eq. 283; reset eqs. 284–288 (G = blockdiag(I, I − [½δθ̂]×, I)).
- [WAN2000] E. A. Wan, R. van der Merwe, *The Unscented Kalman Filter for Nonlinear Estimation*,
  Proc. IEEE Adaptive Systems for Signal Processing, Communications and Control Symposium
  (AS-SPCC), 2000. Copy read: https://groups.seas.harvard.edu/courses/cs281/papers/unscented.pdf
  — Used for: scaled sigma-point parameterisation of the UKF and its default α, β, κ.
  — Verified: §3 prose — α "determines the spread … usually set to a small positive value
  (e.g., 1e-3)", κ "secondary scaling parameter which is usually set to 0", β "used to
  incorporate prior knowledge of the distribution … (for Gaussian distributions, [β] is optimal)".
  Eq. 15 (weights and λ) is an embedded image in this copy and could not be machine-read; the
  implemented weights are instead verified analytically (moment matching; β = 2 exact for x²
  under a Gaussian prior) in tests/test_estimation_filters.py.
- [HIGHAMMARY2019] N. J. Higham, T. Mary, *A New Approach to Probabilistic Rounding Error
  Analysis*, SIAM J. Sci. Comput. 41(5):A2815–A2835, 2019. Copy read (accessed 2026-12-10):
  https://eprints.maths.manchester.ac.uk/2731/1/paper.pdf (MIMS EPrint)
  — Used for: the floating-point model and the deterministic rounding bounds behind
  `congruence_bound`, `noise_cov_rtol` and the bounded discretisations
  (`aeroforge.estimation._linalg`, `discretize`).
  — Verified (text extracted from the PDF): eq. (1.1) γ_n = nu/(1 − nu); model (1.2)
  fl(a op b) = (a op b)(1 + δ), |δ| ≤ u; Lemma 2.2 (deterministic: ∏(1 + δᵢ)^{±1} = 1 + θ_n,
  |θ_n| ≤ γ_n, attributed to Higham 2002 Lem. 3.1); eq. (3.5) (a computed inner product is
  Σ aᵢbᵢ(1 + ψᵢ), each 1 + ψᵢ a product of at most n such factors, for any order of
  evaluation); the remark after Theorem 3.4 that the matrix-product bounds hold for every loop
  ordering, "as for standard error analysis [Higham 2002, sec. 3.5]". The deterministic
  matrix-product bound |C − Ĉ| ≤ γ_n|A||B| follows from (3.5) and Lemma 2.2; Higham 2002 itself
  (the cited textbook) was not consulted.
- [ARULAMPALAM2002] M. S. Arulampalam, S. Maskell, N. Gordon, T. Clapp, *A Tutorial on Particle
  Filters for Online Nonlinear/Non-Gaussian Bayesian Tracking*, IEEE Trans. Signal Processing
  50(2):174–188, 2002. Copy read (accessed 2026-12-10):
  https://www.csd.uoc.gr/~hy475/resources/particleFilterTutorial.pdf
  — Used for: the univariate nonstationary growth model (UNGM) benchmark of the UKF α study
  (`validation/scripts/ukf_alpha_study3.py`).
  — Verified (page image of §VI, p. 183): eqs. (79)–(83), x_k = x_{k−1}/2 + 25x_{k−1}/(1 +
  x²_{k−1}) + 8cos(1.2k) + v_{k−1}, z_k = x_k²/20 + n_k, "Q_{k−1} = 10 and R_k = 1"; the
  exemplar run spans k = 0…100 (Figs. 1–2); Table I RMSE values are averages over 100 Monte Carlo
  runs; the text says the model "has been analyzed before in many publications [5], [17], [25]"
  (Carlin et al.; Gordon, Salmond & Smith 1993; Kitagawa 1996, not consulted) and that the EKF
  fails on its bimodal posterior (§VI-A). The initial-state prior is not stated in the paper.

## Textbooks
- [SLJ2016] B. L. Stevens, F. L. Lewis, E. N. Johnson, *Aircraft Control and Simulation*, 3rd ed.,
  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md); flat-Earth
  6-DOF equations, stability→body force transform and inertia-tensor convention in
  `aeroforge-dynamics` (docs/modules/dynamics.md §3–4). — Not re-opened during T07: the equations
  are standard.
- [MKC2009] R. E. Moore, R. B. Kearfott, M. J. Cloud, *Introduction to Interval Analysis*, SIAM,
  2009. DOI 10.1137/1.9780898717716. — Used for: the method of constraint verdicts
  (`aeroforge.service.constraint_math`): interval operations and the inclusion property (an
  interval evaluation encloses the range of the function over the box), outward rounding, and the
  dependency problem. Cited as the standard reference for the method only; no numerical value is
  taken from it. — Verified (service fix, 2026-12-10): the implementation is checked against an
  independent exact oracle (rational evaluation at sample points of the box,
  `tests/test_constraint_math.py`), not against the book; the book was not re-opened in this task.
- [ASTROM-MURRAY2021] K. J. Åström, R. M. Murray, *Feedback Systems: An Introduction for Scientists
  and Engineers*, 2nd ed., Princeton University Press, 2021. — Used for: attribution of the PID
  anti-windup structures (back-calculation, conditional integration) in `aeroforge.control.pid`.
  — Verified: not re-read during this work; no numerical values are taken from it. The PID
  recursion is derived in docs/modules/control.md and checked by hand-computed steps and its
  closed-form transfer function in tests/test_control_pid.py.
- [LJUNG1999] L. Ljung, *System Identification: Theory for the User*, 2nd ed., Prentice Hall, 1999.
  — Used for: ARX/output-error prediction-error formulation, asymptotic covariance and residual
  analysis in `aeroforge.control.sysid`. — Verified: not re-read during this work; method
  attribution only. Estimators and covariances are checked by exact recovery and seeded
  confidence-interval coverage (tests/test_control_sysid.py).


## Software (consulted as source code / package data)
- [ASB-4.2.10] P. D. Sharpe, *AeroSandbox* 4.2.10 (MIT), PyPI wheel as locked in uv.lock.
  — Used for: semantics of `VortexLatticeMethod`, `AeroBuildup`, `LiftingLine`, `OperatingPoint`,
  `ControlSurface`, `Atmosphere` (axes, reference points, deflection sign, wind-axis CY/CD,
  geopotential altitude input) as documented in docs/modules/aero-adapters.md.
  — Verified: read in the installed source; every convention used is pinned by a test in
  tests/test_solvers_asb3d.py (sign mapping, plumbing vs ASB output keys at 1e-12). Two upstream
  behaviours (AeroBuildup induced drag acting at the reference; mirrored-half sweep under
  sideslip) were found in the source and characterised by exact tests, not fixed.
- [NF-0.3.3] P. Sharpe, *NeuralFoil* 0.3.3 (MIT), PyPI wheel: package README/METADATA,
  `main.py`, `nn_weights_and_biases/scaled_input_distribution.npz`.
  — Used for: inputs/outputs, `analysis_confidence`, training-input distribution (Re domain
  ±2σ of input 21) in `aeroforge.solvers.aero.neuralfoil`.
  — Verified: domain constant recomputed from the shipped npz in
  tests/test_solvers_neuralfoil.py.
- [SH2025] P. Sharpe, R. J. Hansman, *NeuralFoil: An Airfoil Aerodynamics Analysis Tool Using
  Physics-Informed Machine Learning*, arXiv:2503.16323, 2025. — Cited by [NF-0.3.3] as the
  method description. — Verified: **not read**; only the citation from the package metadata is
  used. Statements about the method in AeroForge docs come from [NF-0.3.3] itself.

## Analytic results used as test oracles (T05)
Thin-airfoil theory, Prandtl–Glauert, Prandtl lifting line for the elliptic wing and Helmbold's
formula are standard textbook results; they are stated with derivations in
docs/modules/aero-adapters.md, but **no specific textbook edition was consulted in this task**.
Helmbold's formula is used only as an approximate band. The US 1976 effective Earth radius
r0 = 6 356 766 m (`R0_US1976`, geometric ↔ geopotential altitude) should be cross-checked
against the atmosphere module/reference of T03.
The AVL/XFOIL tests and cross-validation (T13) additionally use, without a consulted edition:
Richardson extrapolation (observed order and fine-grid error from three refinement levels) and
the Joukowski-section lift-slope estimate 2π(1 + 0.77 t/c), the latter only as the upper end of
a ±5 % band in tests/test_solvers_xfoil.py.


## Papers
- [SEILER2020] P. Seiler, A. Packard, P. Gahinet, "An Introduction to Disk Margins", *IEEE Control
  Systems Magazine* 40(5), 78–95, 2020. — Used for: disk-margin definition (skew σ,
  α = 1/‖S + (σ−1)/2‖∞, balanced-disk gain/phase ranges). — Verified: definition and conversion
  as implemented in python-control 0.10.2 `disk_margins` (source read); the k/s case (α = 2,
  ±90°) and an independent grid evaluation are checked in tests/test_control_lti.py. The
  gain/phase conversion is now AeroForge's own `lti.disk_gain_phase`, checked against the
  closed form for σ = 0 and against a brute-force sampled disk for σ ≠ 0
  (tests/test_control_margins_robust.py).
- [BBK1989] S. Boyd, V. Balakrishnan, P. Kabamba, "A bisection method for computing the H∞ norm
  of a transfer matrix and related problems", *Mathematics of Control, Signals, and Systems*
  2(3), 207–219, 1989, doi:10.1007/BF02551385. — Used for: the connection between the singular
  values of a transfer matrix on the imaginary axis and the imaginary eigenvalues of a related
  Hamiltonian matrix, i.e. `|G(jw)| = γ` as imaginary-axis eigenvalues. In
  `aeroforge.control.frequency` this is the SISO pencil of `1 − G(−s)G(s)/γ²` behind the
  gain-crossover seeds and the level-set test of `hinf_norm`. **Not** used for the phase-crossing
  pencil `G(s) − G(−s)`, which is a direct construction derived in the module docstring.
  — Verified: title, authors, journal, volume, issue, pages, year and DOI against the Crossref
  record and the author's publication page (stanford.edu/~boyd/papers/bisection_hinfty.html,
  whose abstract states that connection) on 2026-12-10; paper body not re-read. The SISO pencil
  form is derived in the module docstring, and its use is checked against the exact rational
  oracle (tests/control_recheck_oracle.py) and analytic loops.
- [BRUINSMA-STEINBUCH1990] N. A. Bruinsma, M. Steinbuch, "A fast algorithm to compute the
  H∞-norm of a transfer function matrix", *Systems & Control Letters* 14(4), 287–293, 1990,
  doi:10.1016/0167-6911(90)90049-Z. — Used for: the idea of the level-set (midpoint) iteration
  in `frequency.hinf_norm` (Ms, Mt, disk margin). The implemented variant differs (it also
  evaluates the level-set frequencies themselves and the interval `[0, ν₁]`, and maps discrete
  systems by the Cayley transform), and **no convergence-rate property of the paper is claimed
  for it**. — Verified: authors, journal, volume, issue, pages, year and DOI against the Crossref
  record on 2026-12-10 (the record has no abstract, so the paper's convergence claims were not
  checked); paper not re-read. The results do not rest on the paper's analysis. For loops of at
  most 20 states (exact-arithmetic margin path) the iteration is carried out in exact arithmetic (`exact.exact_peak`),
  and `value <= peak <= upper` is proven by that computation itself, not by the paper. Above 20
  states it runs in floating point, and neither bound is proven (results flagged `unverified`).
  Both paths are checked against the exact peaks of a rational oracle.
- [KLEINMAN1968] D. L. Kleinman, "On an iterative technique for Riccati equation computations",
  *IEEE Trans. Automatic Control* 13(1), 114–115, 1968, doi:10.1109/TAC.1968.1098829. — Used
  for: Newton iteration on the CARE (refinement in `lti.lqr`). — Verified: title, author,
  journal, volume, issue, pages, year and DOI against the Crossref record on 2026-12-10; paper
  not re-read. The Newton step is derived in docs/modules/control.md (Fréchet derivative of the
  Riccati map), and its effect is measured against an exact Newton reference in
  tests/verify_control_recheck_riccati.py.
- [HEWER1971] G. A. Hewer, "An iterative technique for the computation of the steady state gains
  for the discrete optimal regulator", *IEEE Trans. Automatic Control* 16(4), 382–384, 1971,
  doi:10.1109/TAC.1971.1099755. — Used for: Newton iteration on the DARE. — Verified:
  bibliographic data against the Crossref record on 2026-12-10; paper not re-read. Effect
  measured against an exact Newton reference in tests/verify_control_recheck_riccati.py.
- [HIGHAM2002] N. J. Higham, *Accuracy and Stability of Numerical Algorithms*, 2nd ed., SIAM,
  2002, doi:10.1137/1.9780898718027. — Used for: the rounding-error model behind
  `frequency.evaluate_with_error`: backward stability of LU with partial pivoting
  (`(A + ΔA) x̂ = b`, `|ΔA| ≤ γ₃ₙ |L̂||Û|`, Thm 9.4) and first-order componentwise perturbation
  of a linear system (ch. 7), applied to `C (pI − A)⁻¹ B` through an adjoint solve. These are
  standard textbook results. — Verified: bibliographic data against the Crossref record on
  2026-12-10; the theorem number is cited from the implementer's knowledge of the book and was
  not re-read. The model is a first-order estimate, not a bound. With the exact-arithmetic
  margin path (at most 20 states), this model is used only for loops of more than 20 states, whose results are flagged `unverified`.
  Below that, `evaluate_with_error` returns the actual error against an exact evaluation.
- [BAREISS1968] E. H. Bareiss, "Sylvester's identity and multistep integer-preserving Gaussian
  elimination", *Mathematics of Computation* 22(103), 565–578, 1968,
  doi:10.1090/S0025-5718-1968-0226829-0. — Used for: the fraction-free (one-step) elimination in
  `frequency._exact_column`, in which every division by the previous pivot is exact. —
  Bibliographic fields checked against the Crossref DOI record. Paper not re-read.
  Exactness is asserted at run time (an inexact division
  raises), and the results are compared with an independent rational Gauss–Jordan solve in
  tests/test_frequency_extreme_range.py and tests/test_frequency_componentwise.py.
- [BERKOWITZ1984] S. J. Berkowitz, "On computing the determinant in small parallel time using a
  small number of processors", *Information Processing Letters* 18(3), 147–150, 1984,
  doi:10.1016/0020-0190(84)90018-8. — Used for: the division-free characteristic-polynomial
  algorithm in `exact.charpoly` (integer arithmetic). — Verified: title, author, journal, volume,
  issue, pages, year and DOI against the Crossref record on 2026-12-10; paper not re-read (the
  algorithm was implemented from its standard textbook form). Its output is checked against
  NumPy on small integer matrices, where NumPy is exact after rounding
  (tests/test_control_exact_margins.py), and end to end against two independent exact oracles.
- [COLLINS-AKRITAS1976] G. E. Collins, A. G. Akritas, "Polynomial real root isolation using
  Descarte's rule of signs", *Proc. 3rd ACM Symposium on Symbolic and Algebraic Computation
  (SYMSAC '76)*, 272–275, 1976, doi:10.1145/800205.806346. — Used for: real-root isolation by
  Descartes' rule of signs with interval bisection in `exact.isolate_positive`. — Verified:
  title, authors, proceedings, pages, year and DOI against the Crossref record on 2026-12-10;
  paper not re-read. Completeness does not rest on the paper: each interval with one sign
  variation holds exactly one root by Descartes' rule, an interval with none holds no root, and
  the bisection covers `(0, B)` with `B` a Cauchy root bound.
- [YUN1976] D. Y. Y. Yun, "On square-free decomposition algorithms", *Proc. 3rd ACM Symposium
  on Symbolic and Algebraic Computation (SYMSAC '76)*, 26–35, 1976, doi:10.1145/800205.806320.
  — Used for: square-free decomposition (multiplicity parity of crossing roots) in `exact._sqf`.
  — Verified: title, author, proceedings, pages, year and DOI against the Crossref record on
  2026-12-10; paper not re-read; checked on a constructed polynomial with known multiplicities.
- [MAHLER1964] K. Mahler, "An inequality for the discriminant of a polynomial", *Michigan
  Mathematical Journal* 11(3), 257–262, 1964, doi:10.1307/mmj/1028999140. — Used for: the
  root-separation bound that caps bisection loops in `exact._sep_bits`. It is a stopping
  rule only: exhausting the cap triggers the flagged floating-point fallback, never a result.
  — Verified: title, author, journal, volume, issue, pages, year and DOI against the Crossref
  record on 2026-12-10. Theorem 2 was read in the paper:
  `Δ(f) > sqrt(3) m^-(m+2)/2 |D|^(1/2) M(f)^-(m-1)` (`m >= 2`). For a square-free integer `f`,
  `|D| >= 1` and `M(f) <= ||f||_2`, which gives the bound used here
  (`sep > sqrt(3) d^-(d+2)/2 ||f||_2^-(d-1)`).
- [HURWITZ1895] A. Hurwitz, "Ueber die Bedingungen, unter welchen eine Gleichung nur Wurzeln mit
  negativen reellen Theilen besitzt", *Mathematische Annalen* 46(2), 273–284, 1895,
  doi:10.1007/BF01446812. — Used for: the stability criterion behind the exact Routh-array test
  `exact._hurwitz` (closed-loop stability; discrete loops after the bilinear map). The Routh
  array is the standard equivalent form of Hurwitz's determinant conditions. — Verified: title,
  author, journal, volume, issue, pages, year and DOI against the Crossref record on 2026-12-10;
  paper not re-read. The implementation is checked against NumPy roots on 300 random integer
  polynomials whose roots are far from the boundary (tests/test_control_exact_margins.py).
- [BOX-PIERCE1970] G. E. P. Box, D. A. Pierce, "Distribution of Residual Autocorrelations in
  Autoregressive-Integrated Moving Average Time Series Models", *J. American Statistical
  Association* 65(332), 1509–1526, 1970. — Used for: portmanteau whiteness statistic.
  — Verified: not re-read; attribution only. Test size/power measured over seeded trials.
- [WELCH1967] P. D. Welch, "The use of fast Fourier transform for the estimation of power spectra:
  A method based on time averaging over short, modified periodograms", *IEEE Trans. Audio and
  Electroacoustics* 15(2), 70–73, 1967. — Used for: averaged-periodogram spectra behind the H1
  FRF estimate (implemented by SciPy `welch`/`csd`). — Verified: attribution only; exactness for
  periodic excitation checked in tests/test_control_sysid.py.
- [VANLOAN1978] C. F. Van Loan, "Computing integrals involving the matrix exponential", *IEEE
  Trans. Automatic Control* 23(3), 395–404, 1978. — Used for: block-exponential ZOH reference in
  tests. — Verified: the identity expm([[A,B],[0,0]]t) = [[e^{At}, ∫e^{Aτ}dτ B],[0,I]] is derived
  from the block-triangular ODE; cross-checked against quadrature in tests/test_control_lti.py.

## Software
- [PYCONTROL] python-control 0.10.2 (BSD-3-Clause), https://python-control.org; S. Fuller et al.,
  "The Python Control Systems Library (python-control)", IEEE CDC 2021. — Used for: LTI
  tooling in `aeroforge.control` (optional `control` extra; AeroForge builds aircraft control workflows on it rather than re-implementing LTI tooling). — Verified: functions used and their conventions
  read in the documentation and source; `stability_margins` (method 'best') returns spurious
  crossovers on one discrete loop. This is
  KNOWN-FAULTY: the reproducer is in docs/modules/control.md, and AeroForge never uses the
  function for a reported margin.

  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md); flat-Earth
  6-DOF equations, stability→body force transform and inertia-tensor convention in
  `aeroforge-dynamics` (docs/modules/dynamics.md §3–4). — Not re-opened during T07: the equations
  are standard.
- [NELSON1998] R. C. Nelson, *Flight Stability and Automatic Control*, 2nd ed., McGraw-Hill, 1998,
  ch. 4. — Used for: short-period approximation and Lanchester phugoid formulas, used only for the
  approximation check (docs/modules/dynamics.md §8.4). — Not opened during T07: the formulas were
  written from standard knowledge, the reduced-order phugoid (§8.3) was derived in the module doc,
  and none of these sets a validation reference value. To be checked against the text by the
  research worker.
- [LEISHMAN2006] J. G. Leishman, *Principles of Helicopter Aerodynamics*, 2nd ed., Cambridge
  University Press, 2006, ch. 2–3. — Used for: axial momentum theory and the combined
  blade-element/momentum hover-climb inflow equation (docs/modules/dynamics.md §6). — Not opened
  during T07: the inflow equation is derived step by step in the module doc and verified by tests
  (ideal hover P = T^1.5/√(2ρA), climb inflow); chapter attribution to be checked by the research
  worker. Leishman's empirical vortex-ring induced-velocity polynomial (ch. 2) is **not** used:
  its coefficients could not be checked against a text that was actually read (dynamics fix,
  2026-12-10); [JOHNSON2004]'s baseline curve is used instead.
  Also cited for Prandtl's tip-loss function F = (2/π) arccos(exp(−f)), f = (N_b/2)(1 − r)/(rφ),
  and its approximation B = 1 − √(2C_T)/N_b (ch. 3), used only in the root-cause study
  `validation/scripts/rotor_tn626_rootcause.py` (not in the element). — Not opened for that
  study: both are the standard textbook forms, written from standard knowledge; the study's
  annular solver is verified against the closed form of the ideally twisted blade.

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
- [T3CODE] T3 Tools Inc., *T3 Code* (MIT License, Copyright (c) 2026 T3 Tools Inc.), commit
  90840d7f8a87320b970bbf509746fe414beb8dd5 (2026-12-10). https://github.com/pingdotgg/t3code
  — Used for: how the AI assistant finds and drives locally installed agent CLIs. Ported into
  `python/aeroforge/ai/` (shellenv.py, probe.py, providers/claude.py, codex.py, opencode.py,
  acp.py, models.json): login-shell PATH capture, fingerprint-cached version probes, each CLI's
  headless invocation and sign-in check, and the model list. Unofficial; not affiliated with or
  endorsed by T3 Tools Inc.; plain-text attribution only. Full licence text:
  THIRD_PARTY_NOTICES.md Part D (`licenses/ported-sources.toml`).
  — Verified: fake-CLI tests for every provider (tests/test_ai_agents.py); the CLI flags were
  read from the T3 source at that commit, not from vendor documentation. Live runs against
  the real CLIs are listed in docs/design/ai-agents.md.

## Independent software oracles
- [AMBIANCE] A. Dettmann, *ambiance* 1.3.1 (PyPI, Apache-2.0), ICAO Standard Atmosphere 1993.
  — Used for: oracle cross-check of `aeroforge_atmos::isa` to 80 km
  (`validation/scripts/verify_atmos_ambiance.py`, run with `uv run --no-project --with ambiance==1.3.1`;
  not a project dependency).
  — Verified: constants read from its source (`_CONST`): R = 287.05287,
  M0 = 28.964420e-3, R* = 8314.32e-3, r = 6356766, beta_s = 1.458e-6, S = 110.4, hard-coded 6-digit ICAO
  base pressures. These differ from US76.
- [MPMATH] F. Johansson et al., *mpmath* 1.3.0 (PyPI, BSD-3-Clause), arbitrary-precision arithmetic.
  — Used for: the high-precision oracle of the Dryden turbulence tests
  (`validation/scripts/recheck_dryden_oracle.py`, run with `uv run --no-project --with mpmath==1.3.0`;
  not a project dependency). It computes expm, the Lyapunov solve and quadrature.
  — Verified: every reference is computed at 150 and 200 digits and must agree to 1e-30. Qd is
  computed by two identities (P − ΦPΦᵀ and the block exponential) and σ by two quadrature routes.
- [JSBSIM-1.3.3] JSBSim Development Team, *JSBSim* 1.3.3 flight dynamics model (PyPI, LGPL-2.0-or-later;
  bundled GeographicLib/expat MIT, SimGear parts public domain), https://github.com/JSBSim-Team/jsbsim.
  Wheel `jsbsim-1.3.3-cp313-cp313-macosx_10_13_universal2.whl` sha256 83c78cf1a1d310b2df3bdbde9c73ed79155fa4481e970f7a13ddba6f0eaff6b2;
  sdist `jsbsim-1.3.3.tar.gz` sha256 7b2b1f5dc3728f9c5fd98dc95da23c0b12fc31306142373f6d612ebf1a49f899.
  — Used for: the T18 trajectory cross-validation of `aeroforge-dynamics`
  (`validation/scripts/jsbsim_crossval.py`, `tests/verify_jsbsim_crossval.py`). It is pinned in the `oracle` dependency group only and is
  never imported by the library. Licence override: `licenses/policy.toml`.
  — Source files read in the sdist (to state the model differences): `src/models/FGInertial.cpp` (planet, gravity models), `src/models/FGPropagate.cpp`
  (integrators, cold start in `InitializeDerivatives`), `src/models/FGMassBalance.cpp` (inertia tensor
  and the `negated_crossproduct_inertia` sign convention), `src/models/FGAuxiliary.cpp` (α̇ from the
  previous frame, `vt`, `Tw2b`), `src/models/FGAerodynamics.cpp` (`RunPreFunctions` before the
  `bi2vel`/`ci2vel` update; DRAG/SIDE/LIFT axes), `src/models/FGExternalForce.cpp`
  (`<force>`/`<moment>` frames), `src/models/atmosphere/FGStandardAtmosphere.cpp` (US76 constants),
  `src/FGJSBBase.cpp`/`.h` (unit constants), `src/initialization/FGInitialCondition.cpp`
  (`ic/psi-true-rad`), `src/FGFDMExec.cpp` (`RunIC`, run order).
  — Verified: read in the source.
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
  resolved from the image (Iz, Mach, CYδr). Also used by T07 (`crates/aeroforge-dynamics/tests/navion.rs`):
  estimated derivatives and mode characteristics read from source-data.json for the linear-mode
  comparison (the PDF was not re-read by T07).
- [SHIVERS-TND5857] J. P. Shivers, M. P. Fink, G. M. Ware, *Full-Scale Wind-Tunnel Investigation of
  the Static Longitudinal and Lateral Characteristics of a Light Single-Engine Low-Wing Airplane*,
  NASA TN D-5857, 1970. https://ntrs.nasa.gov/citations/19700022370 — Used for: tunnel-airplane
  dimensions (pp.2–4). — Verified: text layer read; aircraft identity (Navion) inferred via Suit ref. 9.
- [TEPER-CR96008] (M2 slice, 2026-12-11) Figure X-1 "NAVION", printed p.100 (PDF p.106): the
  three-view was rendered (pypdfium2, scale 6) and scaled from b = 33.4 ft to place the tail,
  fin and fuselage, which no source tabulates (`data/reference/navion/measure_fig_x1.py`,
  `drawing-measurements.json`, status ESTIMATE; docs/slice/navion-model.md). Table X-A/X-B/X-C/X-D/
  X-F/X-G values are the slice's comparison data, read through source-data.json. — Verified: the
  PDF SHA-256 is checked against source-data.json before measuring; drawing chords agree with
  Suit's tabulated planform to +1.0 % and +0.2 %.
- [14CFR91.151] 14 CFR 91.151, *Fuel requirements for flight in VFR conditions*, paragraph (a)(1).
  Copy read at https://www.law.cornell.edu/cfr/text/14/91.151 (accessed 2026-12-11; the eCFR
  page did not load). — Used for: the 30 min day-VFR reserve at normal cruising speed in the
  `fixed_wing` graph template's mission (python/aeroforge/analyses/nodes/templates.py).
  — Verified: paragraph (a) read (day: "for at least 30 minutes"; night: 45 minutes); not
  checked against the official eCFR edition.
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
- [NGUYEN-TP1538] L. T. Nguyen, M. E. Ogburn, W. P. Gilbert, K. S. Kibler, P. W. Brown, P. L. Deal,
  *Simulator Study of Stall/Post-Stall Characteristics of a Fighter Airplane With Relaxed
  Longitudinal Static Stability*, NASA TP 1538 (L-12854), 1979.
  https://ntrs.nasa.gov/citations/19800005879 (PDF sha256 aae0ece6…feb3, 233 pages, accessed
  2026-12-11). Licence: US Government work; NTRS API copyright.determinationType
  GOV_PUBLIC_USE_PERMITTED, distribution PUBLIC. — Used for: the F-16-class military reference
  vehicle (ROADMAP M3, analysis only): Table I mass/inertia/reference geometry (PDF p.49),
  Table III aerodynamic data (64 tables, PDF pp.51–97), Appendix A actuator and leading-edge-flap
  schedule (PDF pp.40–41), Appendix B equations of motion and coefficient build-up (PDF pp.42–46),
  symbols and sign conventions (PDF pp.8–13), and the published comparison data: static margin
  (text p.11), Fig. 10 deep-stall trims, Fig. 12 static lateral-directional derivatives and
  Fig. 15 lateral-directional modes. — Verified: Table III read visually by eight reader agents,
  cross-checked cell by cell against two OCR engines, every flagged cell blind-re-read and
  adjudicated, plus a 30 % blind second read (validation/benchmarks/cases/
  nguyen1979.f16.tp1538-table3.json); Table I and the
  appendices read from page images (data/reference/f16-tp1538/source-data.json).

## Solver sources (accessed 2026-12-10)
- [AVL-3.52] M. Drela, H. Youngren, AVL 3.52 source, https://web.mit.edu/drela/Public/web/avl/
  (avl3.52.tgz sha256 0b588e…849b). — Used for: capability list, licence (GPL-2.0-or-later headers),
  build system; input format, COMPONENT/YDUPLICATE/CONTROL semantics, OPER commands and MRF output
  (`avl_doc-AVL350-04242025.txt`, `src/aoper.f`, `src/aoutmrf.f`, `src/aoutput.f`, `src/aero.f`,
  `src/amass.f`, `src/ADIMEN.INC`) in `aeroforge.solvers.aero.avl`. — Verified: built from source
  (scripts/build_avl.sh); every convention used is pinned by tests/test_solvers_avl.py (analytic
  vs finite-difference derivatives, sign physics, mirror symmetry, strip sums). One avl_doc
  inconsistency found: the mass-file paragraph lists `Ixz Ixy`, `amass.f` reads `Ixy Ixz`
  (the code is followed).
  Also verified for the Neely directional study (2026-12-15), `avl_doc-AVL350-04242025.txt`
  lines 292–323 and 501 on iYsym=+1 with half geometry and total reference dimensions,
  `src/aero.f` lines 90–102 on doubling symmetric forces, and `src/sgutil.f` CSPACER
  lines 298–367 on uniform versus cosine panel edges.
  Also (2026-12-10): strip normal x̂ × ŝ from the section order (`src/amake.f`
  ENSY/ENSZ, lines 1021-1022; avl_doc "SECTION": the section order sets the positive-incidence
  sense) for the section order; finite vortex core RCORE = max(VRCOREC·chord,
  VRCOREW·strip width) (`src/aic.f` 103), its defaults (`src/avl.f` 706-708), the `CORE`
  geometry keyword (`src/ainput.f` 205-207, avl_doc), and the OPER clamps 0–5 / 0–10
  (`src/aoper.f` 1625, 1648) for `options["vortex_core"]`; SgnDup
  semantics (avl_doc "CONTROL") for channel-fixed mirrored control parity (`docs/conventions.md`); licence status of every compiled file
  (licenses/policy.toml). — Verified: pinned by tests/test_solvers_avl_parity_lattice.py.
  The LAPACK licence in `desktop/scripts/notices/LAPACK-3.10.txt` was checked on
  2026-12-15 against https://raw.githubusercontent.com/Reference-LAPACK/lapack/v3.10.0/LICENSE
  (SHA-256 `66246b7d3e6736aea46e63fd5e087659474d07edfe2f9b051d085d9b42aaac61`).
  It requires retaining the copyright, conditions and disclaimer with source and
  reproducing them in materials accompanying binaries.
  Also verified on 2026-12-15 in the pinned 3.52 source for the local Accelerate build.
  `src/aic.f` VVOR writes one velocity vector per point and vortex.
  `src/ADIMEN.INC`, `src/AVL.INC` and `src/avl_heap_inc.f90` specify the six motion
  columns, array strides and the 5,000-vortex limit. `src/aoper.f` resets the
  influence matrices when Mach changes. `src/asetup.f` gives the unit right-hand
  sides, rotation signs, circulation superposition and separate body contributions.
  `src/matrix-lapackdp.f` uses DGETRF and DGETRS. `bin/Makefile.gfortranDP`
  provides the bundled and system LAPACK link choices. The local patch and
  numerical comparisons are documented in `validation/reports/avl-speed.md`.
- [XFOIL-6.99] M. Drela, H. Youngren, XFOIL 6.99 source, https://web.mit.edu/drela/Public/web/xfoil/
  (xfoil6.99.tgz sha256 5c0250…be40). — Used for: command set (`xfoil_doc.txt`), PPAR paneling,
  polar accumulation (only converged points are written, `xoper.f`), polar file format
  (`iopol.f`), NACA 4/5-digit generator (`naca.f`), IQX array limit (`XFOIL.INC`). — Verified:
  built from source (scripts/build_xfoil.sh); behaviours pinned by tests/test_solvers_xfoil.py.
  Also (2026-12-10): `NORM` (`xgeom.f` 296: TE = mid of the end points, chord =
  x-extent, no rotation) and `LEFIND` (`xgeom.f` 21: LE where (r − r_TE)·r′ = 0, tolerance
  DSEPS = 1e-5 of the arc length) define `normalise_coordinates`. — Verified: pinned by
  tests/test_solvers_xfoil_model_form.py (XFOIL-generated ordinates pass unchanged; scaled,
  shifted and reversed input recovered).
- [LAPACK-LICENSE] LAPACK, *Modified BSD license*, https://www.netlib.org/lapack/LICENSE.txt
  (University of Tennessee / UT Research Foundation 1992-2013, UC Berkeley 2000-2013, UC Denver
  2006-2013; 3-clause BSD). — Used for: the licence of the LAPACK 3.10 routines that AVL
  compiles (`src/matrix-lapacksubs.f`, header "LAPACK and BLAS routines from
  lapack-release-lapack-3.10"), recorded in licenses/policy.toml.
  — Verified: licence text read on 2026-12-10 (fetched page, treated as untrusted data); the
  file header was read in the AVL 3.52 tarball.
- [ERICSON2005] C. Ericson, *Real-Time Collision Detection*, Morgan Kaufmann, 2005, §5.1.5
  (closest point on a triangle). — Used for: `_point_triangle_distance` in
  `aeroforge.solvers.aero.avl` (junction detection). — Verified: **book not consulted in this
  task**; the Voronoi-region algorithm was written from memory and is checked against brute-force
  sampling in tests/test_solvers_avl.py.
- [XFOIL-6.99-GEOM] Files of [XFOIL-6.99] read as a specification for the airfoil importer
  (T22-06): `src/xgeom.f` (`LEFIND`, `NORM`, `LERSCL`), `src/xgdes.f` (`TGAP`, `DERO`, `ADEG`),
  `src/xfoil.f` (`ROTATE`, `SAVE` format), `src/aread.f` (labelled,
  plain, ISES and MSES file layouts), `xfoil_doc.txt` (GDES and `CANG`/`CADD`); follow-up:
  `src/xgdes.f` (`FLAP`, `SCHECK`), `src/xgeom.f` (`SSS`), `src/xtcam.f` (`HIPNT`, `GETCAM`,
  `GETMAX`), `src/spline.f` (`SPLINA`). — Used for: the
  leading-edge definition, XFOIL NORM, TGAP/LERSCL blending functions, the rotation sign and the
  file formats; the flap break-point definition (equal radii, included angle δ) and the
  high-point map; all re-implemented in `aeroforge.airfoil` (GPL code not copied). — Verified: read
  as text from the unpacked source in the local XFOIL build tree; behaviour cross-checked by
  running the XFOIL 6.99 binary built from it (`tests/test_airfoil_import_xfoil.py`).
- [NASA-NPARC-GCI] NPARC Alliance (NASA Glenn), *Examining Spatial (Grid) Convergence*,
  https://www.grc.nasa.gov/WWW/wind/valid/tutorial/spatconv.html, accessed 2026-12-10;
  summarises P. J. Roache, "Perspective: A Method for Uniform Reporting of Grid Refinement
  Studies", J. Fluids Eng. 116(3):405–413, 1994, doi:10.1115/1.2910291. — Used for: the
  grid-convergence index and its factor of safety (Fs = 3.0 for two-grid comparisons, 1.25 for
  three or more) in `aeroforge.airfoil.section.property_estimates`. — Verified: page text read
  (fetched with curl); the paper's bibliographic data checked via the Crossref API; the paper
  itself was not read.
- [UIUC-COORD-FILES] M. Selig, UIUC Airfoil Coordinates Database, individual files
  https://m-selig.ae.illinois.edu/ads/coord_seligFmt/{naca2412,clarky,e387}.dat and
  https://m-selig.ae.illinois.edu/ads/coord/{n0012,clarky}.dat, accessed 2026-12-10. — Used for:
  the opt-in network import test only (fetched to a temp dir at test time; no file is committed,
  design §3; third-party airfoil databases are never bundled). — Verified: downloaded and imported; Lednicer and Selig versions of
  Clark Y give identical coordinates.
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

## Desktop app, updater and release pipeline (T21, accessed 2026-12-10)
Read by the T21 research sub-agent and the implementer on 2026-12-10; behaviour claims that matter
for security were additionally checked in the pinned source or by a test, as stated per entry.
- [TAURI-UPDATER] Tauri, *Updater* plugin documentation, https://v2.tauri.app/plugin/updater/, and
  the source of `tauri-plugin-updater` 2.14.1 (crates.io, `src/updater.rs`, `src/config.rs`).
  — Used for: minisign verification before install, `requireSignedVersion`, endpoint HTTPS rule,
  the (warn-only) download-URL check, update artifact formats, runtime `pubkey`, NSIS update mode.
  — Verified: read in the pinned source under `~/.cargo/registry`; behaviour exercised by the
  lifecycle test (L1–L5).
- [TAURI-SIGN] Tauri, *Distribute → Sign* (macOS, Windows, Linux) and *Sidecar/Resources*
  documentation, https://v2.tauri.app/distribute/sign/ and https://v2.tauri.app/develop/resources/.
  — Used for: signing secrets and variables (`APPLE_*`, `certificateThumbprint`, AppImage `SIGN`),
  resource bundling. — Verified: variable names checked against the bundler's warning output in a
  local build (`APPLE_API_KEY_PATH`).
- [GH-ENV] GitHub Docs, *Deployments and environments* and *Managing environments for deployment*,
  https://docs.github.com/actions/deployment/targeting-different-environments — Used for: required
  reviewers and environments unavailable for private repositories on GitHub Free (quoted in
  `docs/release/process.md`). — Verified: quotations copied from the pages.
- [GH-RUNNERS] GitHub Docs, *GitHub-hosted runners* (labels macos-15, macos-15-intel,
  ubuntu-22.04-arm, windows-2022), https://docs.github.com/actions/using-github-hosted-runners —
  Used for: the former release matrix (the release workflow was removed; releases are built by
  `scripts/release.sh`) and `windows-tests.yml`.
- [GH-RELEASES] GitHub Docs/REST, *Releases* (draft releases, `latest` excludes prereleases and
  drafts, asset `download_count`), https://docs.github.com/rest/releases — Used for: the approval
  gate, channels, download counts.
- [GH-HARDEN] GitHub Docs, *Security hardening for GitHub Actions* (pin actions to a full commit
  SHA, least-privilege `GITHUB_TOKEN`), https://docs.github.com/actions/security-for-github-actions
  — Used for: `windows-tests.yml` (and the former `release.yml`). — Verified: action SHAs
  resolved read-only with `gh api` (tags listed in the workflow comments).
- [MINISIGN] F. Denis, *minisign* signature and key formats, https://jedisct1.github.io/minisign/
  — Used for: `verify_release.py` (Ed25519, BLAKE2b-512 prehash `ED`, trusted-comment global
  signature). — Verified: against real `tauri signer` output (lifecycle work directory) and
  independent in-test encodings.
- [PBS] python-build-standalone documentation (*Running distributions*, licensing),
  https://gregoryszorc.com/docs/python-build-standalone/main/ — Used for: bundled libraries
  (libedit instead of readline), licence files.
- [UV-PY] Astral, *uv: Python versions* (managed downloads with embedded checksums),
  https://docs.astral.sh/uv/concepts/python-versions/ — Used for: verified interpreter downloads.
- [APPLE-NOTARY] Apple, *Notarizing macOS software before distribution*,
  https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution
  — Used for: code-signing.md.
- [SIGNPATH] SignPath Foundation, *Code signing for open source*, https://signpath.org — Used for:
  the free Windows signing option and its conditions (OSI licence, public repository, public CI).
- [MS-SIGNING] Microsoft, *Artifact (Trusted) Signing* and *SmartScreen* documentation,
  https://learn.microsoft.com/azure/trusted-signing/ — Used for: Windows options.
- [AGE] F. Valsorda, *age*, https://age-encryption.org — Used for: key backups.
- [GCC-RLE] FSF, *GCC Runtime Library Exception 3.1*,
  https://www.gnu.org/licenses/gcc-exception-3.1.html — Used for: statically linked libgfortran.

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

## Geometry import formats (two-tier geometry import; accessed 2026-12-10)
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
  only (element names, enum strings); no code copied into the importer. The test
  `tests/verify_geometry_import_xflr5.py` contains a Python port of the surface construction
  (test code only), attributed in `licenses/ported-sources.toml`.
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

## Experimental benchmark sources (T17 benchmarks worker, accessed 2026-12-10)
Licence evidence for every entry: NTRS API `copyright.determinationType = GOV_PUBLIC_USE_PERMITTED`,
`distribution = PUBLIC` (US Government work). PDFs were retrieved from the NTRS API and are not
committed; their SHA-256 is recorded in each case file under `validation/benchmarks/cases/`.
- [LADSON-TM4074] C. L. Ladson, *Effects of Independent Variation of Mach and Reynolds Numbers on
  the Low-Speed Aerodynamic Characteristics of the NACA 0012 Airfoil Section*, NASA TM-4074, 1988.
  https://ntrs.nasa.gov/citations/19880019495 — Used for: tabulated c_d, c_l, c_m, l/d vs α,
  Tables I (M 0.15, free transition, 6 Reynolds numbers) and IX (M 0.15, No. 80 grit at 0.05c).
  — Verified: every cell read from page images, cross-checked against tesseract OCR and the printed
  l/d column; 30 % blind second read.
- [JACOBS-SHERMAN-R586] E. N. Jacobs, A. Sherman, *Airfoil Section Characteristics as Affected by
  Variations of the Reynolds Number*, NACA Report 586, 1937. https://ntrs.nasa.gov/citations/19930091662
  — Used for: Table I (printed p.39) section characteristics of NACA 0012, 2412, 23012, 4412 at
  effective Reynolds numbers 0.11-8.45 million; method text pp.2, 4, 20. — Verified: page images,
  30 % blind second read.
- [JACOBS-WARD-PINKERTON-R460] E. N. Jacobs, K. E. Ward, R. M. Pinkerton, *The Characteristics of 78
  Related Airfoil Sections from Tests in the Variable-Density Wind Tunnel*, NACA Report 460, 1933.
  https://ntrs.nasa.gov/citations/19930091108 (NTRS 19930091108; PDF sha256 ed7f7a0c…7d41, 61 pages,
  recorded in full as `related_sources` of the four `jacobs1937.*.vdt` cases). Licence: US Government
  work; NTRS API copyright.determinationType GOV_PUBLIC_USE_PERMITTED, distribution PUBLIC,
  containsThirdPartyMaterial false (checked 2026-12-10). It is the reference 2 to which Report 586
  p.4 refers the accuracy of its highest-Reynolds-number data. — Used for: the PRECISION section
  only: accidental-error limits α ±0.15°, C_m,c/4 ±0.003 (printed p.45, PDF p.47) and
  support-interference limits α ±0.05°, C_m,c/4 ±0.001 (printed p.46, PDF p.48), summed linearly
  into the `stated` uncertainties of the scored Report 586 α_L0 (±0.20°) and c_m,ac (±0.004).
  — Verified: read from 200–250 dpi page renders and the text layer by three readers. No other
  values used.
- [ABBOTT-R824] I. H. Abbott, A. E. von Doenhoff, L. S. Stivers, *Summary of Airfoil Data*, NACA
  Report 824, 1945. https://ntrs.nasa.gov/citations/19930090976 — Consulted: its tables are Table I
  (thickness forms/mean lines) and Table II (maximum lift of 3-D models, 19-ft pressure tunnel); the
  section characteristics are presented only as plots, which were NOT digitised. No values used.
- [LOFTIN-SMITH-TN1945] L. K. Loftin, H. A. Smith, *Aerodynamic Characteristics of 15 NACA Airfoil
  Sections at Seven Reynolds Numbers from 0.7 x 10^6 to 9.0 x 10^6*, NACA TN 1945, 1949.
  https://ntrs.nasa.gov/citations/19930082618 — Consulted: tables are ordinates only; aerodynamic
  data are plots. No values used.
- [NEELY-TN1270] R. H. Neely, T. V. Bollech, G. C. Westrick, R. R. Graham, *Experimental and Calculated
  Characteristics of Several NACA 44-Series Wings with Aspect Ratios of 8, 10, and 12 and Taper Ratios
  of 2.5 and 3.5*, NACA TN 1270, 1947. https://ntrs.nasa.gov/citations/19930081871 — Used for: Table I
  (wing geometry) and the experimental columns of Table II (smooth leading edge) for 7 wings; Fig. 1
  (planform, twist reference, tips); methods text pp.4-5. — Verified: page images; 30 % blind second
  read. Twist distribution and spanwise thickness variation are not stated in the report.
- [MCGHEE-TM4062] R. J. McGhee, B. S. Walker, B. F. Millard, *Experimental Results for the Eppler
  387 Airfoil at Low Reynolds Numbers in the Langley Low-Turbulence Pressure Tunnel*, NASA TM-4062,
  1988. https://ntrs.nasa.gov/citations/19890001471 (PDF sha256 0116b874…a9f5, 234 pages).
  Licence: US Government work; NTRS API copyright.determinationType GOV_PUBLIC_USE_PERMITTED,
  distribution PUBLIC, containsThirdPartyMaterial false (checked 2026-12-14). — Used for: Table I
  design coordinates (printed p. 8) and Table B1 section data at R = 100 000, 200 000, 300 000 and
  460 000 (15 psi runs, printed pp. 91–94); Appendix A Table A1 uncertainties; test methods
  pp. 3–4. Transcribed in `validation/reference/eppler387_tm4062.json`; used by
  `tests/verify_avl_xfoil_e387.py`. — Verified: page images read by hand, compared value by value
  with the PDF's text layer; every disagreement re-read at 3×.
- [KOLBE-BOLTZ-RMA51G31] C. D. Kolbe, F. W. Boltz, *The Forces and Pressure Distribution at
  Subsonic Speeds on a Plane Wing Having 45° of Sweepback, an Aspect Ratio of 3, and a Taper Ratio
  of 0.5*, NACA RM A51G31, 1951. https://ntrs.nasa.gov/citations/19930086688 (PDF sha256
  d1f1ca46…842f, 161 pages). Licence: US Government work; NTRS API GOV_PUBLIC_USE_PERMITTED,
  distribution PUBLIC, containsThirdPartyMaterial false (checked 2026-12-14). — Used for: Fig. 1
  planform, text pp. 3–7 (notation, corrections), Fig. 5(a) C_L vs α and Fig. 5(b) C_L vs C_m at
  R = 4 000 000, M = 0.25, **digitised** (no tabulated force data in the report; method and error
  estimate in `validation/reference/kolbe_boltz_rma51g31.json`); used by
  `tests/verify_avl_xfoil_wings.py`.

## Analyses sources (T08, accessed 2026-12-10)
- [HEPPERLE-2012] M. Hepperle, *Electric Flight – Potential and Limitations*, NATO
  STO-MP-AVT-209, paper 9, 2012. https://elib.dlr.de/78726/1/MP-AVT-209-09.pdf
  — Used for: battery-electric range and endurance, eqs. (1)–(8), p. 9-14
  (`analyses/propulsion/electric.py`). — Verified: equations read in the PDF.
- [SUAVE] SUAVE, `trunk/SUAVE/Components/Energy/Converters/Internal_Combustion_Engine.py`
  (LGPL-2.1), https://github.com/suavecode/SUAVE (master branch).
  — Used for: the Gagg–Ferrar lapse `P = P_SL(σ − 0.117)/0.883`, cited there as "S. Gudmundsson,
  2014 - eq. 7-16". — Verified: read in source; it is identical to [RCAIDE].
- [RCAIDE] RCAIDE (LEADS), `RCAIDE/Library/Methods/Powertrain/Converters/Engine/compute_power_from_throttle.py`
  (AGPL-3.0), https://github.com/leadsgroup/RCAIDE_LEADS (master branch).
  — Used for: the second independent transcription of the Gagg–Ferrar lapse. — Verified: read in
  source. Only the published correlation is used; no code was copied.
- [GUDMUNDSSON-2014] S. Gudmundsson, *General Aviation Aircraft Design: Applied Methods and
  Procedures*, Butterworth-Heinemann, 2014, eq. 7-16. — Cited by [SUAVE]/[RCAIDE] as the origin of
  the Gagg–Ferrar lapse. — Verified: **not read**. The correlation's data range is therefore
  unverified.
- [ASB-4.2.10] (see Software above) is also used by the analyses for:
  `library/weights/raymer_general_aviation_weights.py` (Raymer GA component weights, transcribed);
  `library/field_lengths.py` `field_length_analysis_torenbeek` (airborne segments and landing roll,
  transcribed); `library/propulsion_propeller.py` `propeller_shaft_power_from_thrust` (oracle and
  the default loss factor 0.8); `Atmosphere(method="isa")` (oracle for the ISA stand-in);
  `Atmosphere.dynamic_viscosity` (Sutherland constants β = 1.458e-6 kg/(m·s·K^½), S = 110.4 K,
  read in the source, used by `_atmosphere.dynamic_viscosity` for Reynolds-number domain checks,
  and its oracle). — Verified: read in the source.
  Note: AeroSandbox defines slug = 14.59390 kg, so its psf and psi are about 2e-7 low; the tests
  account for this.
- [RAYMER-2012] D. P. Raymer, *Aircraft Design: A Conceptual Approach*, 5th ed., AIAA, 2012,
  §15.3.3. — Cited by [ASB-4.2.10] for the GA weights. — Verified: **not read**. The equations come
  only from AeroSandbox, and their statistical scatter is not available (outputs are
  "unquantified"). Exception: the vertical-tail exponent comes from [RAYMER-VT-PUBLIC].
- [RAYMER-VT-PUBLIC] Public reproductions of Raymer eq. 15.48 (GA vertical-tail weight):
  (a) CODE Lab, *Aircraft Design* online text, "Weights" page,
  https://computationaldesignlab.github.io/aircraft-design/weight_and_balance/weight.html
  (accessed 2026-12-10). Its Python code has `Svt**0.873` and the page attributes its tail
  weights to "Raymer equation 15.47 and 15.48". — Verified: read by the implementer.
  (b) A CEST-2018 conference paper hosted at books.aijr.org, found in a literature search, with
  S_vt^0.873. — Verified: the
  implementer's fetch was refused (HTTP 403); only a search-result excerpt showing 0.873 was
  seen. — Used for: `S_vt^0.873` in `mass_ga.vertical_tail` instead of AeroSandbox's 0.876.
- [LEISHMAN-2006] J. G. Leishman, *Principles of Helicopter Aerodynamics*, 2nd ed., Cambridge
  University Press, 2006, ch. 2 (momentum theory, hover and axial flight) and ch. 3 (blade-element analysis).
  — Cited for: the momentum-theory climb relations and the figure-of-merit definition behind
  `rotorcraft.momentum.axial_climb_power`. — Verified: **not read** in these tasks. The function's
  derivation is self-contained algebra from FM = P_ideal/P (hover) and the stated
  constant-profile-power assumption.
- [TORENBEEK-1976] E. Torenbeek, *Synthesis of Subsonic Airplane Design*, Delft University Press,
  1976, §5.4.5–5.4.6. — Cited by [ASB-4.2.10] for field lengths. — Verified: **not read**.
- [JSBSIM-AEROMATIC] JSBSim aeromatic++, `utils/aeromatic++/Aircraft.cpp` and the class files
  (e.g. `AeroLightGA.cpp`) (LGPL-2.1-or-later), https://github.com/JSBSim-Team/jsbsim (master
  branch). — Used for: radius-of-gyration inertia constants, "use Roskam's formulae"
  (`analyses/mass_properties.py`). — Verified: read in source. The original Roskam tables were not
  read.
- [US1976] *U.S. Standard Atmosphere, 1976*, NOAA-S/T 76-1562. — Used for: the layer structure and
  constants of the 0–32 km stand-in (`analyses/_atmosphere.py`). — Verified: the document was
  **not opened in this task**. Values are checked against AeroSandbox's ISA to 1e-10 relative and
  against the defining sea-level and tropopause values. To be cross-checked against the T03
  atmosphere reference.
- Navion values ([SUIT-TND6643], [TEPER-CR96008]) are used only through
  data/reference/navion/source-data.json. The analyses do not use the aileron sign.


## Component manager sources (T23, accessed 2026-12-10)
- [MINISIGN-FORMAT] F. Denis, *Minisign* (signature and public-key file formats), 2024.
  https://jedisct1.github.io/minisign/ — Used for: `aeroforge.components.signing` (Ed25519 over
  BLAKE2b-512 "ED" signatures, key id, trusted comment and global signature). — Verified:
  interoperability tests in both directions against rsign2 0.7 (`cargo install rsign2 --locked
  --root .tools/oracles`), `tests/test_components_signing.py`.
- [RSIGN2] F. Denis, *rsign2* 0.7 (Rust implementation of minisign), crates.io. — Used for: an
  independent oracle for signatures and keys only (never shipped). — Verified: as above.
- [PYTHON-TUF] The Update Framework, *python-tuf* 7.0.1, PyPI. https://theupdateframework.io/ —
  Used for: the evaluation in design §4.6 (not adopted). — Verified: experiment E1 (expired
  timestamp refused with no override; installed sizes measured).
- [PYPA-INSTALLER] PyPA, *installer* 1.1.0 (MIT), PyPI. https://installer.pypa.io/ — Used for:
  installing wheel sets with RECORD validation and no bytecode (`aeroforge.components.wheels`).
  — Verified: `tests/test_components_python.py` (RECORD tamper refused), the NeuralFoil set.
- [PYCA-CRYPTOGRAPHY] PyCA, *cryptography* 51.0.1 (Apache-2.0 OR BSD-3-Clause), PyPI. — Used for:
  Ed25519 and the test CA. — Verified: licence audit passes; signing tests.
- [TAURI-PATHS] Tauri 2, `PathResolver::app_local_data_dir`, as used by T21's design
  (`docs/design/desktop-updater.md` on `feat/desktop`, app identifier `org.aeroforge.desktop`). —
  Used for: the default store location (design §5.1). — Verified: per-OS paths implemented in
  `store.default_root` and tested with simulated platforms; to be confirmed against the desktop
  app when T21 integrates (§13).
- [SEMVER] T. Preston-Werner, *Semantic Versioning 2.0.0*. https://semver.org/ — Used for:
  version parsing and precedence (`aeroforge.components.semver`). — Verified: precedence tests
  from the specification's examples.
- [GPL-2.0-TEXT] Free Software Foundation, *GNU General Public License, version 2*.
  https://www.gnu.org/licenses/old-licenses/gpl-2.0.txt (SHA-256 edaef632…33f6) — Used for: the
  COPYING file shipped with the XFOIL and AVL binaries (upstream tarballs carry no GPL text). —
  Verified: hash pinned in `packaging/components/{xfoil,avl}.json`.
- [GCC-RELEASES] GNU Project, GCC 16.2.0 and 14.4.0 release tarballs and detached signatures,
  https://ftp.gnu.org/gnu/gcc/, with https://ftp.gnu.org/gnu/gnu-keyring.gpg. — Used for: the
  toolchain source artifacts of the statically linked GCC runtime. — Verified: gpg VALIDSIG
  (design §12 E3); the 16.2.0 hash also equals the Homebrew bottle's `sbom.spdx.json`.
- [GCC-RLE] Free Software Foundation, *GCC Runtime Library Exception*, version 3.1, 31 March
  2009, as `COPYING.RUNTIME` in gcc-16.2.0.tar.xz (SHA-256 9d6b43ce…0f74, identical in the
  Homebrew GCC 16.2.0 prefix). — Used for: the licence of the statically linked libgfortran/libgcc
  in the solver binaries (`GPL-3.0-or-later WITH GCC-exception-3.1`). — Verified: the definitions
  of Target Code and Eligible Compilation Process and the §1 grant read in that file.
- [DOCKER-GCC] Docker Official Image `gcc:14` (GCC 14.4.0 built from the GNU release on Debian),
  image id sha256:ae5dd864…9779. — Used for: the linux-aarch64 solver builds. — Verified: id and
  compiler version recorded in the build fragments.

## Airfoil workspace design (T22, accessed 2026-12-10)
Sources consulted for `docs/design/airfoil-workspace.md`. NACA-R460, NACA-R537 and NACA-R824 are
registered on feat/geometry, and LADSON-TM4074 and JACOBS-SHERMAN-R586 on feat/benchmarks. The
design cites them under those keys and they are not repeated here. NTRS reports were downloaded as
full-text PDFs (records marked `GOV_PUBLIC_USE_PERMITTED`) and read from rendered page images
because the OCR text is poor.

### Airfoil geometry
- [NASA-TM4741] Ladson, Brooks, Hill, Sproles, *Computer Program To Obtain Ordinates for NACA
  Airfoils*, NASA TM-4741 (L-17509), Dec 1996. NTRS 19970008124,
  https://ntrs.nasa.gov/citations/19970008124. — Used for: family definitions, 16-series ≡
  4-digit-modified (I = 4, m = 0.5), 6-series procedure (pp. 4–6) and a-series mean-line equation
  (p. 8). — Verified: all 27 pages read. Errata found: p. 8 prints log₂ where the natural log is
  correct; the a = 1 mean line is misprinted; the reflexed 5-digit k₂/k₁ formula is misprinted.
  Each was checked against R537, R824 tables or the program listings. T22-01/T22-03 (PDF SHA-256
  e54cefc611505a3821898b49e941b3631f24f605f5b0359e08b972599d8e585a): pp. 3–5, 8 and 11 re-read;
  p. 11 limits the "generally within 5×10⁻⁵ chord" statement to about 25 cases with t/c 0.06–0.15;
  the errata are now tests (tests/test_airfoil_naca6.py, tests/test_airfoil_families.py).
- [NASA-TMX3069] Ladson, Brooks, *Development of a Computer Program To Obtain Ordinates for NACA
  6- and 6A-Series Airfoils*, NASA TM X-3069 (L-9558), Sept 1974. NTRS 19740025318. — Used for:
  6/6A conformal-mapping algorithm, ψ/ε data, and the stated accuracy (5×10⁻⁵ c; 3.5×10⁻⁴ c near
  the LE for 6A). — Verified: listing appendix from printed p. 11 spot-read (pp. 16–18, 40).
  T22-01 (PDF SHA-256 5ee636169bd4b9ec9acb1d39240bb18278048f929a44577c76d4c885e2ff6378): PHEP63
  (PDF pp. 37–39) transcribed in full and PHEP63A (p. 40) for I = 1–87, as test fixtures.
- [NASA-TMX3284] Ladson, Brooks, *Development of a Computer Program To Obtain Ordinates for NACA
  4-Digit, 4-Digit Modified, 5-Digit, and 16-Series Airfoils*, NASA TM X-3284 (L-10375), Nov 1975.
  NTRS 19760003945. — Used for: closed forms of the 4-digit-modified constants (listing lines
  A790–A910), the 6A a = 0.8 (modified) mean line (A3270–A3420), and the reflexed-camber
  denominator (A2360). — Verified: listing PDF pp. 18–26 read; constants checked numerically. The
  report text on p. 9 drops the cube that the code keeps. T22-01 (PDF SHA-256
  8bf499be968bb79ce6ec9baf7cc0e3f25f59d438a922e2e2ab86589b0808ffe6): 16-series line at listing
  label 320 (A2910–A2970) and the 6A line (A3300–A3420) re-read. The 4-digit-modified constants are
  not transcribed from the listing in AeroForge; they are solved from the TM-4741 p. 3–4 conditions.
- [NACA-R492] Stack, von Doenhoff, *Tests of 16 Related Airfoils at High Speed*, NACA Report 492
  (NTRS record date 1935). NTRS 19930091566. — Used for: 4-digit-modified equations 1–2, LE-index table, d₁(m)
  table. — Verified: printed pp. 341–342 read; p. 340 re-read in T22-03 (LE index 0/3/6/9 meanings;
  PDF SHA-256 3c9d57e4b62e7be111a0492d70c46401264aae45e1c24941a2e03ab457c51f65).
- [NACA-R411] Theodorsen, *Theory of Wing Sections of Arbitrary Shape*, NACA Report 411 (NTRS
  record date 1933). NTRS 19930091485. — Used for: conformal-mapping basis (eqs. I–IV). — Verified: printed
  pp. 230–231 read.
- [NACA-R452] Theodorsen, Garrick, *General Potential Theory of Arbitrary Wing Sections*, NACA
  Report 452 (NTRS record date 1934). NTRS 19930091527. — Used for: eqs. 13–14 (ε–ψ conjugate integrals). —
  Verified: printed pp. 8–9 and the errata page read.
- [NACA-R903] L. K. Loftin Jr., *Theoretical and Experimental Data for a Number of NACA
  6A-Series Airfoil Sections*, NACA Report 903, 1948. NTRS 19930091970. — Used for: confirming that the report gives tables only for the modified mean
  line. — Verified: tables located; equations come from [NASA-TMX3284]. T22-01 (PDF SHA-256
  8eef8bfdd701edad45b61a715ba99a552d13fe648156258edde029a11569df7f): Tables I, III, IV (63A010,
  64A010, 64A210; printed p. 9) transcribed as test fixtures.
- [NACA-TN1546] W. F. Lindsey, D. B. Stevenson, B. N. Daley, *Aerodynamic Characteristics of 24
  NACA 16-Series Airfoils at Mach Numbers Between 0.3 and 0.8*, NACA TN 1546, 1948. NTRS
  19930082349 (title and authors from the NTRS record). — Used for: a further printed check of the
  16-series (Table II, PDF p. 18, printed p. 16: NACA 16-009 ordinates, a = 1 mean-line ordinates
  and slopes, including the finite end slope ±0.62234·c_li), and as the published basis of the
  not-adopted TE "treatment C" (docs/modules/airfoil-geometry.md §3.1). — Verified: independent
  reader (PDF SHA-256
  7c8439ab42d4ccaa4e744b1bb23dc80a6a539c796dda02b7bc67374493f5ee55), Table II transcribed from the
  page image into tests/verify_airfoil_families_r3_contracts.py; 11 entries differ from the formulas by
  more than half a printed unit (0.5–3.1 units) and are pinned as source discrepancies. Not re-read by the implementer.
- [PDAS-NACA456] R. Carmichael, *naca456* (Public Domain Aeronautical Software, 2001; AIAA
  2001-5235), https://www.pdas.com/naca456.html. — Used for: project-local test oracle for NACA families (AeroForge implements the equations from NACA/NASA reports; naca456 is not bundled),
  built by scripts/build_naca456.sh from https://www.pdas.com/packages/naca456.zip (SHA-256
  327f9dae5552803990d0b683dd0e1d6c777562e4e3695b50d8cee80eb412f2c9; version 1.1, 7 Nov 2010), and
  as the carrier of the 1995 NASA 201-point ψ/ε arrays (epspsi.f90), cross-checked against
  [NASA-TMX3069]. Its outputs are recorded in tests/fixtures/airfoil/naca456_oracle.json. —
  Verified: built and run (T22-01); zip listing and readme read as text. Readme: "All of the source
  code is public domain and open source". pdas.com/legal.html: individual programs are
  "specifically NOT copyrighted and are public domain".
- [KULFAN-2008] B. M. Kulfan, *Universal Parametric Geometry Representation Method*, J. Aircraft
  45(1):142–158, 2008, doi:10.2514/1.29958. Author's posted copy via
  https://www.brendakulfan.com/research. — Used for: CST eqs. 1, 4–9. — Verified: read. The paper
  is © Boeing/AIAA, so it is cited and linked, not redistributed. Eq. 2 typesets ξ_T for ζ_T.
- [KULFAN-2006] B. M. Kulfan, J. E. Bussoletti, *"Fundamental" Parametric Geometry
  Representations for Aircraft Component Shapes*, AIAA 2006-6948. Author's posted copy via
  https://www.brendakulfan.com/research. — Used for: background citation only. — Verified: title
  checked only.
- [GREY-CONSTANTINE-2017] Z. J. Grey, P. G. Constantine, *Active Subspaces of Airfoil Shape
  Parameterizations*, arXiv:1702.02909. — Used for: PARSEC form (eq. 8, Table 1, App. A), as a
  secondary source because Sobieczky 1999 (doi:10.1007/978-3-322-89952-1_4) is paywalled and was
  not read. — Verified: read. T22-03 re-read v1 (PDF SHA-256
  ca3f6c961ba913b4f3ffb941e18c13a41876f23cd94c2629ef5c46f5ba7074e5): eq. 8 and Table 1 (p. 8),
  eq. 10 (p. 9), Appendix A constraints and the a₁ = ±√(2ε) proof (pp. 33–34). The paper does not
  state how the TE offset, TE half-thickness and the two TE angles enter s(1) and s′(1), so
  AeroForge implements only the per-surface constraint form.
- [SAMAREH-1999] J. A. Samareh, *A Survey of Shape Parameterization Techniques*,
  CEAS/AIAA/ICASE/NASA Langley Int. Forum on Aeroelasticity and Structural Dynamics, June 1999.
  NTRS 19990050940. — Used for: B-spline/NURBS forms (eqs. 5–6, p. 337). — Verified: read.
- [LI-PADULA-2003] W. Li, S. Padula, *Robust Airfoil Optimization in High Resolution Design
  Space*, 5th WCSMO, 2003. NTRS 20030066156. — Used for: applied B-spline example. — Verified:
  read.
- [UIUC-ADS] M. Selig, UIUC Applied Aerodynamics Group, *UIUC Airfoil Data Site* and *Coordinates
  Database*, https://m-selig.ae.illinois.edu/ads.html, …/ads/coord_database.html,
  …/ads_faq.html. — Used for: Selig/Lednicer formats; licence verdict (no licence found for the
  coordinates). — Verified: pages read as text. Zip listing only (1 673 `.dat` entries); no file
  was used as data.
- [UIUC-LSAT] UIUC Low-Speed Airfoil Tests data terms, https://m-selig.ae.illinois.edu/pd.html and
  https://m-selig.ae.illinois.edu/pd/pub/lsat/GPL.TXT. — Used for: licence verdict (GPL v2 text
  plus credit and manifest conditions, no "or later"). — Verified: read.

### Solvers, meshers and validation
- [XFOIL-DOC] M. Drela, H. Youngren, `xfoil_doc.txt` (6.9 User Primer) and `version_notes.txt`,
  https://web.mit.edu/drela/Public/web/xfoil/. Source files from [XFOIL-6.99]: `src/xfoil.f`
  (COMSET, CPCALC, GETPAN), `src/xoper.f` (DUMP, VPAR), `src/xmdes.f`, `src/xgeom.f`. — Used for:
  polar types, DUMP columns, failure messages, Kármán–Tsien and Cp*, Tu–Ncrit, paneling
  parameters. — Verified: read as text from the hash-verified tarball. Behaviour cross-checked by
  probes (design App. A.2).
- [MSES-3.05] M. Drela, *A User's Guide to MSES 3.05*, July 2007,
  https://web.mit.edu/drela/Public/web/mses/mses.pdf. — Used for: capability comparison and licence
  status ("licensed for commercial use by the MIT Technology Licensing Office"). — Verified: read.
- [XFLR5-GUIDE] A. Deperrois, *XFLR5 v6.02 Guidelines* (copy hosted by a third party:
  https://amslaurea.unibo.it/id/eprint/29062/3/ALLEGATO_1-TESI-GIACOMO-_PIERINI-Guidelines_XFLR5.pdf),
  http://www.flow5.tech/xflr5/xflr5.html, https://flow5.tech/xflr5/ReleaseNotes.htm,
  https://github.com/techwinder/flow5. — Used for: capability comparison; project status (closed
  2026-06-30, succeeded by flow5); licence. — Verified: read. The guide copy is not from the author.
- [NF-PAPER] P. Sharpe, R. J. Hansman, *NeuralFoil: An Airfoil Aerodynamics Analysis Tool Using
  Physics-Informed Machine Learning*, arXiv:2503.16323v1, 20 Mar 2025, with
  the README and `training/training_data/generate_xfoil_data.py` at
  https://github.com/peterdsharpe/NeuralFoil. — Used for: training domain, `analysis_confidence`
  semantics, accuracy table. — Verified: read. Complements [NF-0.3.3] (feat/adapters-aero).
- [SU2-8.6.0] SU2 v8.6.0 source, https://github.com/su2code/SU2 (`LICENSE.md`, `meson.build`,
  `meson_options.txt`, `preconfigure.py`, `SU2_CFD/src/SU2_CFD.cpp`), TestCases repository commit
  4d2b372 (`rans/naca0012/n0012_*.su2`), Tutorials (Langtry–Menter transitional airfoil). — Used
  for: capabilities, licence (LGPL-2.1-or-later), build and run probes. — Verified: built and run
  project-locally (design App. A.4). Grid hashes are recorded there.
- [CONSTRUCT2D-2.1.4] D. Prosser, *Construct2D* 2.1.4,
  https://sourceforge.net/projects/construct2d/. — Used for: grid-generation capability, licence
  (GPL-3.0-or-later headers). — Verified: source zip (sha256 9926dd6c…3159) built from `src/`, one
  grid generated (design App. A.4).
- [TMR] NASA Turbulence Modeling Resource, now at https://tmbwg.github.io/turbmodels/
  (`naca0012_val.html`, `naca0012numerics_val.html`); repository
  https://github.com/TMBWG/turbmodels (CC0-1.0); relocation notice
  https://www.nasa.gov/nasa-turbulence-modeling-resource/. — Used for: NACA 0012 SA reference values
  (CFL3D, FUN3D), code-to-code agreement statement, grid family, licence. — Verified: pages read.
  The old turbmodels.larc.nasa.gov host failed TLS on 2026-12-10.
- [MCGHEE-TM4062] McGhee, Walker, Millard, *Experimental Results for the Eppler 387 Airfoil at Low
  Reynolds Numbers in the Langley Low-Turbulence Pressure Tunnel*, NASA TM-4062, 1988. NTRS
  19890001471. — Used for: candidate low-Re validation set. — Verified: NTRS record (copyright
  field) only. Tables not yet read.
- [SOMERS-TP1861] D. M. Somers, *Design and Experimental Results for a Natural-Laminar-Flow
  Airfoil for General Aviation Applications*, NASA TP-1861, 1981. NTRS 19810015487. — Used for:
  candidate NLF validation set. — Verified: NTRS record only.
- [NTRS-TERMS] NASA STI, *Disclaimers*, https://sti.nasa.gov/disclaimers/, and the NTRS citation API
  (`https://ntrs.nasa.gov/api/citations/<id>`). — Used for: copyright status of NASA/NACA reports.
  — Verified: read; per-record `copyright` fields checked for the records cited in the design.

### Survey and licence evidence (capability inventory, §3.4 of the design)
- [AIRFOILTOOLS] Airfoil Tools, http://airfoiltools.com/ (footer: "No content or images on this
  web site should be reproduced without permission"). — Used for: capability comparison and
  licence verdict (not usable as a data source).
- [JAVAFOIL] M. Hepperle, JavaFoil, https://www.mh-aerotools.de/airfoils/javafoil.htm and
  …/jf_about.htm. — Used for: capability comparison. No software licence found.
- [MFOIL] K. Fidkowski, mfoil, https://websites.umich.edu/~kfid/codes.html (Wayback capture
  2025-03-18: "distributed under the open-source MIT license"). — Used for: F2′ cross-check
  candidate and licence.
- [XOPTFOIL2] jxjo (GitHub author), Xoptfoil2, https://github.com/jxjo/Xoptfoil2 (MIT `LICENSE`; bundled
  XFOIL-derived files GPL-3.0-or-later); montagdude/Xoptfoil (GPL-3.0). — Used for: optimiser
  survey.
- [QBLADE-LIC] QBlade licence page, https://qblade.org/qblade-license-information/. — Used for:
  licence verdict (CE: non-commercial).
- [OPENFOAM-LIC] https://openfoam.org/licence/,
  https://github.com/OpenFOAM/OpenFOAM-dev/blob/master/COPYING,
  https://www.openfoam.com/documentation/licencing. — Used for: licence (GPL-3.0-or-later).
- [GMSH-LIC] https://gmsh.info/ and https://gmsh.info/LICENSE.txt (read via Wayback captures
  2026-12-09 and 2026-07-12). — Used for: licence (GPL-2.0-or-later with linking exception).
- [OPT-LIBS-LIC] `LICENSE` files read through the GitHub API on 2026-12-10: mdolab/pyhyp
  (Apache-2.0), mdolab/pyoptsparse (LGPL-3.0), OpenMDAO/OpenMDAO (Apache-2.0),
  the-dual-space/pymoo (Apache-2.0), CMA-ES/pycma (BSD-3-Clause), facebookresearch/nevergrad (MIT),
  stevengj/nlopt (LGPL-2.1-or-later by default; MIT without luksan), scipy/scipy (BSD-3-Clause),
  scikit-optimize/scikit-optimize (BSD-3-Clause), meta-pytorch/botorch (MIT), mdolab/dafoam
  (GPL-3.0). — Used for: design §3.4.
- [NLR-DISCLAIMER] National Laboratory of the Rockies (formerly NREL) disclaimer,
  https://www.nlr.gov/disclaimer, and OSTI record 437668 (Somers, S809, NREL/SR-440-6918). — Used
  for: S809 data-terms question (design §3.2).
- [CDPA-163] UK Copyright, Designs and Patents Act 1988 s.163,
  https://www.legislation.gov.uk/ukpga/1988/48/section/163. — Used for: Crown-copyright duration
  question for R&M 3726 (unresolved).

## Project-local CFD builds (T22-05, accessed 2026-12-10)
- [SU2-8.6.0-SRC] SU2 v8.6.0 release source, https://github.com/su2code/SU2/archive/refs/tags/v8.6.0.tar.gz
  (sha256 75c06a95…45c1; `git get-tar-commit-id` 7048fd3 = tag object target per the GitHub API).
  — Used for: `scripts/build_su2.sh`; licence scan of every compiled file (licenses/policy.toml
  `su2`); `meson.build`/`meson_options.txt` (options, METIS/ParMETIS block, TecIO);
  `Common/src/geometry/CPhysicalGeometry.cpp` (`HAVE_PARMETIS` guards; `SetColorGrid_Parallel`
  is the only place point colours change, the basis of patches/su2/mpi/0002) and the mesh
  readers (`numberOfLocalPoints = pointPartitioner.GetSizeOnRank(rank)`: linear block load);
  `.github/workflows/release-management.yml` (upstream cross-builds win64-omp/win64-mpi with
  MinGW cross files; macos64 with `-Dcpu-arch=`). — Verified: read in the extracted tarball.
- [SU2-SUBMODULES] SU2 v8.6.0 submodule gitlinks and licence files at those commits via the
  GitHub contents API (CoDiPack, MeDiPack, OpDiLib, MEL, FADO, meson, ninja, Mutation++, CoolProp,
  Cantera, MLPCpp) and the Eigen archive from gitlab.com at d71c30c. — Used for: licence records.
  — Verified: LICENSE/COPYING files read; Eigen and MEL file headers read in the archives.
- [SU2-WIN-DOC] SU2 documentation "Build SU2 on Windows" (`_docs_v7/Build-SU2-Windows.md`,
  su2code.github.io repository commit 67d0f94): MinGW-w64 + Microsoft MPI build route. — Used for:
  the documented Windows route. — Verified: page source read.
- [PARMETIS-LIC] KarypisLab/ParMETIS `LICENSE` (GitHub, main branch) and KarypisLab/METIS
  `LICENSE` (master). — Used for: ParMETIS non-commercial/evaluation-only terms (excluded under
  AeroForge's open-source licensing policy); METIS Apache-2.0. — Verified: files read 2026-12-10.
- [OPENMPI-5.0.11] Open MPI 5.0.11, https://download.open-mpi.org/release/open-mpi/v5.0/openmpi-5.0.11.tar.bz2;
  checksums from https://www.open-mpi.org/software/ompi/v5.0/ (SHA256 e668a3c4…8003). — Used
  for: project-local MPI of the SU2 MPI variant; `LICENSE`, `3rd-party/` licences. — Verified:
  hash matched the published value; built from source.
- [CONSTRUCT2D-2.1.4-SF] SourceForge file listing for Construct2D (published SHA-256 of
  Construct2D_2.1.4.zip 9926dd6c…3159), https://sourceforge.net/projects/construct2d/files/. —
  Used for: the pinned hash. — Verified: equals the hash of the downloaded zip and of the T22
  probe's copy.
- [TMR-GRID-113] TMBWG/turbmodels commit 20a39f5, `NACA0012_grids/n0012_113-33.p2dfmt` and
  `.nmf` (CC0-1.0). — Used for: the SU2 smoke case (validation/reference/tmr/). — Verified:
  converted grid is point-for-point identical to SU2 TestCases `n0012_113-33.su2` used by the
  probe (max coordinate difference 0.0, 3 704 points, 3 584 cells).
- [TMR-SA-VAL-897] TMR SA validation page for the 2-D NACA 0012
  (https://tmbwg.github.io/turbmodels/naca0012_val_sa.html) and the CFL3D data file
  `n0012clcd_cfl3d_sa.dat`. At M 0.15, Re 6×10⁶, α 10° on the 897×257 grid: CFL3D cl 1.0909146672,
  cd 0.012310544747; FUN3D cl 1.0983, cd 0.01242; seven SA codes agree within "1 % lift, 4 %
  drag". — Used for: the external SU2 comparison, and for the observation that TMR tabulates no SA
  result on 113×33. — Verified: page and data file read by an independent reader.
- [SU2-TESTCASES-897] SU2 TestCases commit 4d2b372, `rans/naca0012/n0012_897-257.su2` (sha256
  2588fe11…337e, the design's record). — Used for: the 897×257 force-converged run. — Verified: hash of the copy used equals the record.
- [HDF5-LBNL-1.12.1] HDFGroup/hdf5 `COPYING_LBNL_HDF5` at tag hdf5-1_12_1 (lightweight tag ->
  commit 820695a78e3a277daea1bdcbb8ad54b8ee6650a5), via raw.githubusercontent.com at that commit,
  sha256 d4137959…15d9. — Used for: the LBNL licence text that SU2's bundled HDF5 1.12.1 COPYING
  refers to but does not contain. — Verified: `git ls-remote`; downloaded by
  tag and by commit with identical hashes; text read (BSD-3-Clause-LBNL terms).
- [GCC-LIBQUADMATH-LIC] gcc-mirror/gcc `libquadmath/COPYING.LIB` at the releases/gcc-16.2.0
  commit 78d4ac73dd391005b895a6148cd9831e28e1208b (identical at releases/gcc-13.3.0, b71f1de),
  sha256 32434afc…2f2b. — Used for: the LGPL-2.1 text shipped with Construct2D binaries that
  statically link libquadmath. — Verified: `git ls-remote` for both tags; both
  files hashed.
- [GCC-RUNTIME-EXCEPTION] gcc-mirror/gcc `COPYING.RUNTIME` (GCC Runtime Library Exception 3.1)
  at the releases/gcc-16.2.0 commit 78d4ac73dd391005b895a6148cd9831e28e1208b, sha256
  9d6b43ce…0f74. The file at releases/gcc-13.3.0 has the same hash. — Used for: the exception
  text installed with the Linux SU2 builds that bundle libstdc++/libgcc_s/libgomp (measured OS platform minimums, `packaging/components/platform-policy.json`). —
  Verified: both files downloaded and hashed (2026-12-10).
- [CONSTRUCT2D-SRC-DEFAULTS] Construct2D 2.1.4 sources in the pinned zip: `src/menu.f90`
  defaults (radi 15, ypls 0.9, recd 1e6, cfrc 0.5, nsrf 250, jmax 100); `src/surface_util.f90`
  `wall_distance`; `src/hyperbolic_surface_grid.f90` (`lenscale = 1.2`); `doc/user_manual.pdf`
  (RADI: "for the hyperbolic grid generator, the location of the outer boundary can only be
  approximately specified"). — Used for: the Construct2D smoke-test references. — Verified: read in the extracted archive (manual text extracted with pypdf).
- [UBUNTU-SNAPSHOT] snapshot.ubuntu.com, checked 2026-12-10: `ubuntu/20261201T000000Z/dists/
  noble/InRelease` HTTP 200; `ubuntu-ports/…` HTTP 401. — Used for: the reason the arm64 apt
  toolchain cannot be snapshot-pinned. — Verified: HTTP status codes.

### Source-reading notes, T22-01 / T22-03 (keys registered on feat/geometry)
- [NACA-R824] (NTRS 19930090976, PDF SHA-256
  9f27283b704821192fc9dba4ed625f62002903b5127bc869cd04ac0a5cc54efd): eqs. 1–4 and 7–13 (printed
  pp. 4, 8) read; 10 basic thickness forms (printed pp. 77–88) and the a = 0, 0.4, 0.5, 1.0 mean-line
  tables (printed pp. 93–97) transcribed as test fixtures. The a = 1.0 table prints 5.515 % c at
  x = 50 % (formula 5.5159 %; the table is printed in steps of 0.005 % c).
  Also transcribed (2026-12-14, same PDF): Supplementary data I, NACA 0006–0024 and
  16-006–16-021 basic thickness forms (printed pp. 70–74), and Supplementary data II, mean lines
  62–67 and 210–250 (printed pp. 90–93), in `tests/fixtures/airfoil/r824_four_digit_sixteen_thickness.json`
  and `r824_four_five_digit_mean_lines.json`. The NACA 0008 and 0010 tables and the 210 line at
  x = 1.25 % differ from their defining equations by more than their printed precision; the
  equations are the reference.
- [NACA-R537] (NTRS 19930091610, PDF SHA-256
  7c2cf31a0923bcca36527eecdcb5a29928a1a3eb93399c0418b04b287396c1df): reflexed mean-line equations
  and Table I (printed p. 522) read and transcribed.
- [NACA-R460]: 4-digit thickness coefficients used through [NASA-TM4741] p. 3 (as printed there).

## Multirotor reference quadcopter (M3 quadcopter scope, accessed 2026-12-11)
Every value is transcribed, with page, table and equation, in
`python/aeroforge/analyses/multirotor/crazyflie2_source_data.json`. Licences are in
`licenses/data-and-models.md`. Downloaded files stay in `.tools/dl/` (not committed), and their
SHA-256 hashes are recorded in the JSON.
- [FOERSTER2015] J. Förster, *System Identification of the Crazyflie 2.0 Nano Quadrocopter*,
  Bachelor thesis, ETH Zurich, IDSC (IDSC-RD-MDH-04), 2015. https://doi.org/10.3929/ethz-b-000214143
  (PDF SHA-256 2dbcaa712a4eea2e645510ad4f638a0926eb75c7ea03ea34ec2f046860a15116)
  — Used for:
  - mass 28.0 g (App. A p. 57) and the inertia tensor (eq. 2.18 p. 20). The printed matrix is the
    eq. 2.1 tensor (off-diagonals −I_ij), so the products ∫ij dm are the negatives of the printed
    entries; re-running App. C.1.4 reproduces it (validation/scripts/foerster_inertia_solve.py).
    Förster's axes are not the firmware's: x is the pitch axis and y the roll axis (Fig. 2.4,
    p. 8). **Assumption:** his +y points forward. Inconsistency in the source: App. C.1.7 uses
    the xy-axis direction (−1, 1, 0), App. C.1.4 uses (1, 1, 0); the sign of ∫xy dm depends on
    which is right;
  - thrust vs command (eq. 3.3 p. 27), ω vs command (eq. 3.4 p. 28) and torque vs thrust (eq. 3.5 p. 29);
  - the motor transfer function H2(z) (eqs. 3.16–3.17 pp. 34–35);
  - rotor drag K_aero (eq. 4.2 p. 39, eq. 4.8 p. 48).

  — Verified: every value read in the PDF (printed page = PDF page − 10). It is the build source
  of the reference model.
- [BITCRAZE-FW] Bitcraze AB, *crazyflie-firmware*, commit 7adfec60a6078610033713fbcd67166b3f2f9aee
  (GPL-3.0). https://github.com/bitcraze/crazyflie-firmware
  — Used for:
  - arm length (platform_defaults_cf2.h);
  - motor layout and spin directions (power_distribution_quadrotor.c lines 95–107) and
    saturation capping (lines 160–189);
  - attitude and rate PID gains and controller signs (platform_defaults_cf2.h,
    controller_pid.c lines 142–149); pid.c update law; 500 Hz loop rate (stabilizer_types.h);
  - `PID_VEL_THRUST_BASE` 36000 (validation B4);
  - the 2015 thrust-stand table in docs/functional-areas/pwm-to-thrust.md (validation B1, B3;
    η and avionics power for B5).

  — Verified: read in source at the pinned commit; per-file SHA-256 hashes are in the JSON. Only
  numbers and published equations are used; no firmware code was copied.
- [BITCRAZE-DS-CF20] Bitcraze AB, *Datasheet Crazyflie 2.0*, Rev 2, 2021.
  https://www.bitcraze.io/documentation/hardware/crazyflie_2_0/crazyflie_2_0-datasheet.pdf
  (SHA-256 c93e80fb70c073c39d86714ee5aabdad08e368377706029c184b980bc596f7d4)
  — Used for: takeoff weight 27 g and size (§8 p. 2), battery 240 mAh (§10 p. 3), and the
  flight time of 7 min (§5 p. 2; validation B5). B5 is not an independent check of the
  shaft-power chain: η and the avionics power come from the Bitcraze table, so the model's
  electrical power reduces to the table's measured V·I at 28.0 g and Förster's shaft power
  cancels; B5 checks only battery energy / measured hover power against the datasheet.
  — Verified: read in the PDF.
- [BITCRAZE-DS-250MAH] Bitcraze AB, *Datasheet 250mAh LiPo battery*, Rev 1, 2022, and *Datasheet
  250mAh LiPo battery including 500mA USB charger*, Rev 2, 2021.
  https://www.bitcraze.io/documentation/hardware/250mah_battery/250mah_battery-datasheet.pdf
  (SHA-256 7a6424f9122ee675bc6536883a5cca9ecf6ea98a11388b4fb23995563ffdfbf8; charger
  d0029de353167e8ad418d6d63eedfd1b328da273752219aafbd11f5861d9c93c)
  — Used for: nominal voltage 3.7 V, and the 240 → 250 mAh capacity correction (noted, not used).
  — Verified: read in the PDFs.
- [UIUC-PROPDB-V2] J. B. Brandt, R. W. Deters, G. K. Ananda, O. D. Dantsker, M. S. Selig,
  *UIUC Propeller Database*, Vol. 2 (R. W. Deters), University of Illinois at Urbana-Champaign.
  https://m-selig.ae.illinois.edu/props/volume-2/propDB-volume-2.html
  — Used for:
  - the Crazyflie Nano Quadcopter tractor (1.85 in), specimen 1: blade geometry (the canonical
    rotor stations);
  - their static C_T and C_P vs rpm (isolated map; validation B2).

  — Verified: data files read; SHA-256 hashes are in the JSON. The site states no licence
  (needs-review).

## Preliminary structures sources (M3, accessed 2026-12-11)
- [ASM-B8.3] NASA Marshall Space Flight Center, *Astronautic Structures Manual, Volume II*,
  NASA TM X-73306, August 1975, Section B8.3.0 "Torsion of thin-walled closed sections" (dated
  31 Dec 1967). https://ntrs.nasa.gov/citations/19760071126 (PDF sha256 9177eb94…857d).
  — Used for: Bredt–Batho `q = M_t/(2A)`, `τ = M_t/(2At)` (pp. 2, 4, 6); `K = 4A²/∮ds/t`,
  `φ = M_t L/(GK)` (p. 10); the elastic, no-buckling limitation (p. 4); Example Problem 1
  (pp. 20–21, PDF pp. 368–369) as a test case (`section.py`, `beam.py`,
  tests/test_structures_section.py). — Verified: pages read in the PDF.
- [ASM-B4] NASA MSFC, *Astronautic Structures Manual, Volume I*, NASA TM X-73305, August 1975,
  Section B4 "Beams". https://ntrs.nasa.gov/citations/19760071125 (PDF sha256
  432967ac…b417). — Used for: Table B4.1.1.1 (§B4 p. 1, 21 Apr 1961: `M = EI y''`,
  `V = dM/dx`, `w = dV/dx` and the assumptions); Table B4.1.1-2 cantilever cases (p. 3, 9 Jul
  1964: end load `y_max = −WL³/3EI`, slope `WL²/2EI`, intermediate load; p. 4, 21 Apr 1961:
  uniform load `−WL³/8EI` with W = wL, slope `WL²/6EI`, partial uniform load); B4.5.0 p. 1
  (flexure formula valid only within the proportional limit); B4.5.1.4 p. 9 (principal axes,
  `tan 2θ = 2Ixy/(Iy − Ix)`). — Verified: pages read in the PDF.
- [ASM-A1] NASA TM X-73305 (as [ASM-B4]), Section A1 "Material properties". — Used for: A1.1.2
  p. 4 (1 Mar 1965): shear proportional limit ≈ 0.577 × the tensile one, `G = E/(2(1+ν))`;
  A1.1.1 p. 3: F_cu taken as F_tu unless governed by instability (the shear and compression
  allowables of `wingbox.py`). — Verified: pages read in the PDF. Re-verified 2026-12-12
  (issue #86) in the NTRS PDF of Vol. I (sha256 432967ac…b417, the [ASM-B4] file), PDF pp.
  13–14 = Section A1 pp. 3–4, dated March 1, 1965: p. 4, §A1.1.2, "F_sp: Proportional limit in
  shear; usually taken equal to 0.577 times the proportional limit in tension for ductile
  materials", and `G = E/(2(1 + ν))`; p. 3 (§A1.1.1, cont'd), "F_cu: Ultimate compressive
  stress; taken as F_tu unless governed by instability". The 0.577 ratio is stated for the
  proportional limit; AeroForge applies the same ratio to yield as the von Mises criterion
  (`τ_y = F_y/√3`), which the source does not state.
- [LAGACE-U14] P. A. Lagace, *Unit 14: Behavior of General (including Unsymmetric
  Cross-section) Beams*, MIT OCW 16.20 Structural Mechanics, Fall 2002 (notes © 2001).
  https://ocw.mit.edu/courses/16-20-structural-mechanics-fall-2002/pages/lecture-notes/ (PDF
  sha256 c2282efe…42cf). — Used for: stress resultants (p. 4); unsymmetric bending stress and
  curvature with Iyz (pp. 19–21); shear deflection `GA dw_s/dx = −S` with `EI w_B'' = M`
  (pp. 25–26); limitations (p. 30). — Verified: pages read in the PDF.
- [LAGACE-U15] P. A. Lagace, *Unit 15: Shearing and Torsion (and Bending) of Shell Beams*, MIT
  OCW 16.20, Fall 2002 (URL as [LAGACE-U14]; PDF sha256 96220366…bd28). — Used for: centroid and
  boom inertias (p. 9); joint equilibrium `q_out − q_in = −A dσ/dx` (pp. 14–15); the symmetric
  case (pp. 16–17); pure-shear/pure-twist decomposition, torque equivalence, the no-twist
  (shear-centre) condition `∮q/t ds = 0` and `∫τ ds = 2AG dα/dx` (pp. 18–23, p. 21); shear
  stiffness `∮q²/t ds` (p. 29); `J = 4A²/∮ds/t` (p. 30); elastic axis and the 10–20 % shear
  deflection remark (pp. 31–32). — Verified: pages read in the PDF.
- [MIL-HDBK-5J] U.S. Department of Defense, *MIL-HDBK-5J: Metallic Materials and Elements for
  Aerospace Vehicle Structures*, 31 January 2003 (Distribution A; superseded by MMPDS).
  https://everyspec.com/MIL-HDBK/MIL-HDBK-0001-0099/MIL_HDBK_5J_139/ (PDF sha256
  b267551e…2715). — Used for: the "typical" 2024-T3 sheet (Table 3.2.3.0(b1), p. 3-71,
  0.010–0.128 in) and 7075-T6 sheet (Table 3.7.6.0(b1), p. 3-371, 0.040–0.125 in) values, L
  direction, B-basis (`materials.py`). — Verified: tables read in the PDF; values transcribed
  and checked by tests/test_structures_wingbox.py. Not certification allowables.
- [14CFR25.303] 14 CFR 25.303 "Factor of safety" (1.5 unless otherwise specified), eCFR,
  version 2026-12-01. https://www.ecfr.gov/current/title-14/chapter-I/subchapter-C/part-25/subpart-C/section-25.303
  — Used for: the default ultimate = 1.5 × limit load factor. — Verified: read via the eCFR
  versioner API (2026-12-11).
- [14CFR25.305] 14 CFR 25.305 "Strength and deformation", (a) limit loads without detrimental
  permanent deformation, (b) ultimate loads without failure, eCFR, version 2026-12-01.
  https://www.ecfr.gov/current/title-14/chapter-I/subchapter-C/part-25/subpart-C/section-25.305
  — Used for: yield allowables at limit and ultimate allowables at ultimate. — Verified: read
  via the eCFR versioner API (2026-12-11). The Part 25 rules are used as a generic convention:
  the example aircraft's own certification basis (e.g. Part 23) was not checked.
- [OAS-2.12.2] mdolab/OpenAeroStruct 2.12.2 (Apache-2.0; see licenses/policy.toml),
  `openaerostruct/structures/section_properties_wingbox.py`, `section_properties_tube.py`,
  `local_stiff.py`, `fem.py`, `compute_nodes.py`; with OpenMDAO 3.45.2 (Apache-2.0). Wheel
  openaerostruct-2.12.2-py3-none-any.whl (uv.lock sha256 0ca77ba7…d1e7). — Used for: an
  independent oracle for the section properties and the beam (tests/test_structures_oas_oracle.py,
  oas-oracle dependency group only). — Verified: source read in the installed wheel; the
  wingbox section's thick-wall bookkeeping (skins over the full chordwise length, spars
  between the skins) was read. Chauhan et al.,
  cited by the OAS docstring for the wingbox model, was **not read**.
- Megson (*Aircraft Structures for Engineering Students*) and Bruhn (*Analysis and Design of
  Flight Vehicle Structures*) were **not read**: no public full text was available. They are
  therefore not cited. The same results are cited to [ASM-B4], [ASM-B8.3] and [LAGACE-U14/U15].

## Monte Carlo statistics and optimisation sources (M3 mc-optimisation, accessed 2026-12-12)
- [NIST-EHB-1352] NIST/SEMATECH, *e-Handbook of Statistical Methods*, §1.3.5.2 "Confidence Limits
  for the Mean". https://www.itl.nist.gov/div898/handbook/eda/section3/eda352.htm
  — Used for: the Student t interval `Ȳ ± t(1−α/2, N−1)·s/√N` in
  `python/aeroforge/service/mc_stats.py`, and its worked example (N = 195, Ȳ = 9.261460,
  s = 0.022789, printed interval (9.258242, 9.264679)) as a test case.
  — Verified: page read 2026-12-12; formula and definitions quoted.
- [SCIPY-QUANTILE-TEST] SciPy developers, `scipy.stats.quantile_test` docstring and
  `confidence_interval()`, SciPy 1.18.1 (installed, BSD-3-Clause). Its references:
  W. J. Conover, *Practical Nonparametric Statistics*, 3rd ed., 1999; H. A. David and
  H. N. Nagaraja, "Order Statistics in Nonparametric Inference", in *Order Statistics*, Wiley,
  2005, pp. 159–170, doi:10.1002/0471722162.ch7.
  — Used for: an oracle for the distribution-free quantile interval ranks (validation M3), and
  the textbook citations attached to each quantile interval.
  — Verified: docstring read in the installed package. **Conover and David & Nagaraja were not
  read**: the binomial coverage argument is derived in docs/modules/mc-optimisation.md and the
  bounds match SciPy's in all 90 (n, p, confidence) cases (180 bounds).
- [NUMPY-QUANTILE] NumPy developers, `numpy.quantile` docstring, NumPy 2.5.5 (installed,
  BSD-3-Clause), citing R. J. Hyndman and Y. Fan, "Sample quantiles in statistical packages",
  *The American Statistician* 50(4), 361–365, 1996.
  — Used for: the quantile point estimate, definition 7 (`method="linear"`, NumPy's default).
  — Verified: docstring read; Hyndman & Fan itself was not read.
- [SCIPY-QMC] SciPy developers, `scipy.stats.qmc.Sobol` and `scipy.stats.qmc.LatinHypercube`
  documentation (v1.18.0 pages), https://docs.scipy.org/doc/scipy/reference/generated/scipy.stats.qmc.Sobol.html
  and …/scipy.stats.qmc.LatinHypercube.html.
  — Used for: the replicated randomised designs (`scramble=True`: LMS + digital shift for Sobol,
  random placement within cells for LHS); the rule that Sobol sample sizes be powers of 2 ("they
  lose their balance properties if one uses a sample size that is not a power of 2"); the note
  that independent scrambled replicates need not be a power of 2 in number.
  — Verified: pages read 2026-12-12. The unbiasedness of a replicate mean follows from the
  marginal uniformity of each point (derived in the module doc), not from these pages; Owen's
  *Monte Carlo theory, methods and examples* (ch. 10, 17) was fetched but could not be read
  (compressed PDF) and is **not** cited.
- [OPENMDAO-SELLAR] OpenMDAO developers, "Sellar - A Two-Discipline Problem with a Nonlinear
  Solver" and "Optimizing the Sellar Problem", OpenMDAO latest docs,
  https://openmdao.org/newdocs/versions/latest/basic_user_guide/multidisciplinary_optimization/sellar.html
  and …/sellar_opt.html; and OpenMDAO 3.45.2 (Apache-2.0, `oas-oracle` group only)
  `openmdao/test_suite/components/sellar_feature.py`, which cites R. S. Sellar, S. M. Batill and
  J. E. Renaud, "Response Surface Based, Concurrent Subspace Optimization for Multidisciplinary
  System Design", 34th AIAA Aerospace Sciences Meeting, Reno, 1996.
  — Used for: the Sellar problem (discipline equations y₁ = z₁² + z₂ + x − 0.2·y₂,
  y₂ = √y₁ + z₁ + z₂; objective x² + z₂ + y₁ + e^(−y₂); constraints 3.16 − y₁ ≤ 0, y₂ − 24 ≤ 0;
  bounds [0, 10]) in the test-only node `tests/_optim_nodes.py`, the printed optimum
  (f = 3.1833939517319023, z₁ = 1.97763888) and an OpenMDAO SLSQP oracle run
  (`tests/test_optimisation_openmdao_oracle.py`; validation O3).
  — Verified: pages read 2026-12-12; installed source read. The Sellar, Batill & Renaud paper was
  **not read**.

## Platform portability (issue #25, accessed 2026-12-12)
- [MS-JOBOBJECTS] Microsoft, Win32 API documentation on Microsoft Learn: "JOBOBJECT_BASIC_LIMIT_INFORMATION
  structure (winnt.h)", "JOBOBJECT_EXTENDED_LIMIT_INFORMATION structure (winnt.h)",
  "JOBOBJECT_BASIC_ACCOUNTING_INFORMATION structure (winnt.h)", "IO_COUNTERS structure (winnt.h)",
  "JOBOBJECT_END_OF_JOB_TIME_INFORMATION structure (winnt.h)", "AssignProcessToJobObject function
  (jobapi2.h)", "Nested Jobs", "Job Objects".
  https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information
  (and the sibling pages under …/api/winnt/, …/api/jobapi2/ and …/procthread/).
  — Used for: the ctypes field lists of the three job structures and `IO_COUNTERS`
  (`aeroforge.portable.limits._job_structs`); the `LimitFlags` values (PROCESS_TIME 0x2, JOB_TIME
  0x4, ACTIVE_PROCESS 0x8, PROCESS_MEMORY 0x100, JOB_MEMORY 0x200, KILL_ON_JOB_CLOSE 0x2000);
  `PerJobUserTimeLimit` adding the job's current user time when set, and the default end-of-job
  action terminating every process with `ERROR_NOT_ENOUGH_QUOTA`; `TotalUserTime`/`TotalKernelTime`
  including terminated processes; automatic job membership of child processes; nested jobs from
  Windows 8 / Server 2012 with accounting aggregated into parent jobs (`docs/platforms.md`).
  — Verified: pages read 2026-12-12. The structure offsets in
  `tests/test_windows_portability.py` were worked out by hand from these field lists with
  natural alignment and match the ctypes layouts. **Run on Windows** x64 and arm64 (run
  https://github.com/bradwasf/aeroforge/actions/runs/49197995476, `tests/test_windows_only.py`):
  the limit flags, kill-on-close, the per-process and job-wide limits, the accounting of
  terminated processes and the automatic membership of child processes behaved as documented,
  except the end-of-job exit status, observed as `STATUS_QUOTA_EXCEEDED` (0xC0000044, first in
  run 49051220216) where the page gives `ERROR_NOT_ENOUGH_QUOTA` (1816); both are accepted
  (`docs/platforms.md`). Nested
  jobs were not checked on their own.

## Dynamics validation sources (accessed 2026-12-14)

- [KNIGHT-HEFNER-TN626] M. Knight and R. A. Hefner, *Static Thrust Analysis of the Lifting
  Airscrew*, NACA TN 626, December 1937. https://ntrs.nasa.gov/citations/19930081433 (PDF sha256
  420f19cd…f7d6). NACA report, a US Government work, public domain in the United States.
  Used for:
  - the static thrust and torque of 2-, 3-, 4- and 5-bladed untwisted NACA 0015 rotors (Tables I–IV);
  - the NACA 0015 section data at Re ≈ 2.4e5 (Table VI);
  - the coefficient definitions (PDF p. 20; twice the modern C_T and C_Q);
  - the assumptions of its analysis (PDF p. 5), its vortex-cylinder result w = ½ dΓ/dz (eq. 2,
    PDF p. 6, used as a closed-form check in `tests/verify_dynamics_rotor_tn626_prescribed_wake.py`),
    the equivalence with momentum theory (PDF p. 9) and its remark on the slipstream contraction
    (PDF p. 22, printed p. 20), quoted in docs/modules/dynamics.md §6.
  These values were transcribed by hand from page images into
  `data/reference/rotor-naca-tn626/source-data.json` and are compared in
  `tests/verify_dynamics_rotor.py` (`validation/scripts/rotor_naca_tn626.py`).
  — Verified: transcription cross-checked against the printed T_σ and Q_σ columns.
- [RAMASAMY2010] M. Ramasamy, N. P. Gold and M. J. Bhagwat, "Rotor Hover Performance and
  Flowfield Measurements with Untwisted and Highly-twisted Blades", 36th European Rotorcraft
  Forum, Paris, 2010, paper 836. NASA Ames / US Army AFDD,
  https://rotorcraft.arc.nasa.gov/Publications/files/RamasamyGB_ERF10_836.pdf (accessed
  2026-12-14). Used for: Landgrebe's generalized hover tip-vortex geometry as restated there
  (PDF p. 10, eqs. 1–3: z/R = k1ψ_w before the first blade passage and k2 after it,
  r/R = A + (1 − A)e^(−γψ_w), k1 = −0.25(C_T/σ + 0.001θ_tw), k2 = −(1.41 + 0.0141θ_tw)√(C_T/2),
  γ = 0.145 + 27C_T, A = 0.78), and its statement that for untwisted blades the Landgrebe and
  Kocurek–Tangler models correlate well with the measured k1, k2 (PDF p. 11, Fig. 12). The
  equations are typed into `validation/scripts/rotor_tn626_prescribed_wake.py` (a study, not the
  element). — Verified: text layer read. Landgrebe's original report (USAAMRDL TR 71-24) and its
  inboard-sheet geometry were not retrieved and are not used.
- [JSBSIM-1.3.3] (above) is also the oracle for the round-2 cross-check,
  `validation/scripts/jsbsim_crossval_r2.py` and `tests/verify_dynamics_jsbsim_r2.py`.

## Core and atmosphere benchmark oracles (accessed 2026-12-14)
None of these is a project dependency or imported by the library; the scripts run them with
`uv run --no-project --with <pkg>==<version>` (JSBSim: the existing `oracle` extra).
- [PYPROJ-3.8.0] pyproj 3.8.0 (MIT) with PROJ 9.8.1 (MIT), https://pyproj4.github.io/pyproj/.
  — Used for: WGS 84 ellipsoid parameters (EPSG:7030) and the EPSG:4979 ↔ EPSG:4978 transform,
  `validation/scripts/core_atmos_external_reference.py`.
- [PYMAP3D-3.2.0] M. Hirsch, *pymap3d* 3.2.0 (BSD-2-Clause). — Used for: `ecef2ned`, `enu2uvw`
  (same script).
- [BOULE-0.7.0] Fatiando a Terra, *boule* 0.7.0 (BSD-3-Clause). — Used for: `WGS84` constants and
  `Ellipsoid.normal_gravity` (closed form at height, Lakshmanan 1991 / Li & Götze 2001, documented
  for heights ≥ 0) (same script).
- [WINDPOWERLIB-0.2.2] oemof developer group, *windpowerlib* 0.2.2 (MIT). — Used for:
  `wind_speed.logarithmic_profile` and `wind_speed.hellman` (same script).
- [METPY-1.7.1] Unidata, *MetPy* 1.7.1 (BSD-3-Clause). — Used for: `calc.wind_components`
  (meteorological direction convention) (same script).
- [HAIRER-DOPRI5] E. Hairer, `dopri5.f` (Fortran, unige.ch/~hairer/prog/nonstiff/dopri5.f; Internet
  Archive copy, sha256 e4fbbe080508134f743d9934e76e45f49f03a320b7b024273757a7c278804c95).
  — Used for: subroutine CDOPRI coefficients and the CONT/CONTD5 dense-output form, typed into
  `tests/verify_core_atmos_coefficients.py`. Only these numerical coefficients and the form of
  the dense-output polynomial were taken (as exact rationals); no code was copied. Read only; not
  compiled or run.
- [QUADPACK-QK15] (above) — also typed into `tests/verify_core_atmos_coefficients.py`
  (netlib copy, sha256 e7d54ae07615a4f0e229c0d90ea22eefe5b66b7c12870509dd0c70c8ab82f5d2).
- [SCIPY-LSQ-BENCH] SciPy developers, `benchmarks/benchmarks/lsq_problems.py` at v1.18.1 (BSD-3-Clause):
  ExponentialFitting, ThermistorResistance, EnzymeReaction data, starting points and `fopt`, citing
  B. M. Averick et al., *The MINPACK-2 Test Problem Collection*, pp. 26, 28, 29. — Used for: the
  least-squares problems in `validation/scripts/core_atmos_scipy_reference.py`.
- [JSBSIM-FGWINDS] JSBSim `src/models/atmosphere/FGWinds.cpp` at tag v1.3.3 (LGPL-2.0-or-later,
  sha256 10ee07653be88b43ef5df5697fe41438ed4414dd68f2b72d603d15b56d4b287b), read for the turbulence
  types `ttMilspec`/`ttTustin` (MIL-F-8785C low-altitude σ and L, Tustin filters after Yeager 1998,
  MIL-HDBK-1797 p form). — Used for: `validation/scripts/core_atmos_jsbsim_turbulence.py`, whose
  `low_altitude_formulas` transcribes lines 283–286 (h ≤ 1000 ft σ and L) for the parameter grid.
- [NIST-SP811] (above) — Appendix B.8 factors and footnotes 20, 22, 23 read from the 2008 PDF
  (nvlpubs.nist.gov, sha256 788dd8f0bcb0ec06e40c300690266742532a7e760a93be57764b77ed0ef3482f);
  typed into `crates/aeroforge-core/tests/verify_core_atmos_sources.rs`.
- [NIMA-TR8350.2] (above) — Tables 3.1, 3.3, 3.4 read again from the gis-lab.info mirror
  (sha256 831093a17398000d14c65197ea910843cc80522b7585278ec686b09c6bfcdd13); typed into the same test.

## Experimental AVL corrections (accessed 2026-12-14)

- [NACA-R824] Abbott, von Doenhoff and Stivers, *Summary of Airfoil Data* (1945),
  https://ntrs.nasa.gov/citations/19930090976. Same PDF digest as above. Verified the discussion
  on p. 30 and visually read Fig. 38(a), printed p. 32 (PDF p. 37). The solid smooth-section
  trend for four- and five-digit airfoils at Re = 6 million supplies the approximate 2-D
  slopes in `smooth_naca_claf`. This is a new chart reading, separate from the benchmark
  transcription above. The original benchmark cases remain unchanged.
- [NACA-R721] M. B. Ames Jr. and R. I. Sears, *Determination of Control-Surface Characteristics
  from NACA Plain-Flap and Tab Data*, NACA Report 721 (1941),
  https://ntrs.nasa.gov/citations/19930091799. PDF SHA-256
  `1766d70664b461eac54d06e7e9b97eaa95720bb509a1b74dc0f9f69296c74bf3`.
  Verified pp. 3–4 (PDF pp. 11–12) and the errata. Visually read Fig. 1(b), experimental
  solid curve for the NACA 0009 sealed plain flap, at fixed normal force. Used for
  `plain_flap_gain`. Both chart readings are estimates from plots, with no blind second read.
- [NACA-R184] M. M. Munk, *The Aerodynamic Forces on Airship Hulls*, NACA Report 184 (1924),
  https://ntrs.nasa.gov/citations/19930091249. PDF SHA-256
  `722bda95a777d2adf7cced6214c2274806babc9a9b039002917dca8b607c360d`.
  Verified Eq. (19) on p. 11, the equal-length, equal-volume ellipsoid approximation on
  p. 12 and the finite length/diameter rows of the k₂ − k₁ column on p. 20 (PDF pp. 12, 13,
  21). Used for the isolated pitching couple. NTRS marks R184 and R721 PUBLIC,
  GOV_PUBLIC_USE_PERMITTED.
- [AVL-3.52] Rechecked `avl_doc-AVL350-04242025.txt` on CLAF, `src/ainput.f` on its parser
  bounds and `src/amake.f` on the chord-weighted CLAFC passed to CSPACER.
- [NACA-R721] Additional verification of Eq. (1), p. 2 (PDF p. 10), the measured
  NACA 0009 section normal-force slope 0.095 per degree on p. 6 (PDF p. 14) and
  the constant-circulation explanation following Eq. (11) on p. 7 (PDF p. 15).
  The transfer to other sections is an AeroForge assumption.
- [AVL-3.52] Verified the COMPONENT guidance on composite tails and finite cores
  in `avl_doc-AVL350-04242025.txt`, the trailing-leg force default change in
  `version_notes.txt` (3.51), its false initialization in `src/avl.f`, the T toggle
  in `src/aoper.f`, and the 5000-vortex limit in `src/ADIMEN.INC`.
- [TEPER-CR96008] G. L. Teper, *Aircraft Stability and Control Data* (1969),
  https://ntrs.nasa.gov/citations/19690022405. PDF SHA-256
  `125f2096677d1dd0d69558b817252d94c7836e955c756d527967f9713f4b9625`.
  Rechecked Tables X-A through X-G (printed pp. 101–103), the aileron convention
  on p. A-4, the normal-force rate term on p. A-8, and the longitudinal and lateral
  equations and characteristic coefficients on pp. C-1, C-3 and C-4. The independent
  test uses the printed aileron yaw-rate numerator factors in X-G as a sign check.
- [LADSON-TM4074] Rechecked the free-transition NACA 0012 blocks in Table I
  (printed pp. 6–7, PDF pp. 8–9), Mach 0.15 and Re 3.94, 5.97 and 8.86 million.
  Verified the selected angle and lift cells against the registered PDF for the
  R824 section comparison. Same source and digest as the benchmark entry above.

### Navion lateral buildup and tunnel sensitivity

- [DIGITAL-DATCOM] USAF Digital DATCOM, April 1976 methods, Fortran distribution
  from Public Domain Aeronautical Software, https://www.pdas.com/packages/datcom.zip
  (retrieved 2026-12-15). ZIP SHA-256
  `32c4a87fe5b1311b8136cccca33d17f692878503b1f42be116389cb3912a7042`,
  `datcom.f` SHA-256 `03eb47b94bdcb3aa0865b34fd496c67d4b65bec4ee6e4635ae3cb2c3de8d1a88`.
  Used for the low-speed wing-body and fin correlations. Verified in the
  source listing, including the BA-1 body table and normalization in BODOPT
  (1864–1870, 2000–2019, 2154), M29O35 (20130–20190), SUBLAT tables
  (28723–28800) and evaluation (29020–29142, Figs. 5.2.3.1-8 and 5.3.1.1-22),
  yaw-rate moments (4440–4459, SUBWBT 29958–29970), TLINEX (40816 onward)
  and STB layout (49310–49423). Compiled and executed this source twice on
  [the archived input](validation/reference/navion-datcom.inp). Read BUILD
  wing-body, vertical-tail, damping and combined output and DUMP STB values.
  See [comparison and deviations](validation/reports/navion-lateral.md).
- [SHIVERS-TND5857] Additional use of the NASA report registered above,
  PDF SHA-256 `cd00f966da4e01b7a89e93184b90ca0662702ec9b976978a29c84505fbddeec6`.
  Verified the reference definitions and tunnel conditions on printed pp. 2–5
  and read the α = 0°, β = ±10° points from Fig. 15(a), p. 39 (PDF p. 43).
  Read the clean-wing control trends in Fig. 26, p. 60 (PDF p. 64).
  Independent manual readings and calibration for Fig. 15(a) are documented in
  [the lateral report](validation/reports/navion-lateral.md). The secants have
  different endpoint thrusts. They are contextual data only.

### Wing yaw due to roll

- [DIGITAL-DATCOM] Additional use of the Fortran source registered above,
  SHA-256 `03eb47b94bdcb3aa0865b34fd496c67d4b65bec4ee6e4635ae3cb2c3de8d1a88`.
  Verified the exposed taper and total aspect ratio definitions (49304–49336),
  SUBRYW variable layout (29444–29516), Fig. 7.1.2.3-12 axes (29585–29588)
  and packed data (29761–29765), span and area normalization, sweep,
  compressibility, drag gradient and twist terms (29773–29879), and YUP
  decoding (51032–51103). Executed the source on the [manufactured
  polar](validation/reference/roll-yaw-datcom.inp), read the wing-alone
  CNP and DYN(95), and checked all 48 chart entries against YUP.
  [Verification and limits](validation/reports/roll-yaw.md).
- [AVL-3.52] Verified chord spacing and the finite chord flap response in
  `src/sgutil.f` lines 298–367 (CSPACER) and `src/amake.f` lines 415–425,
  486–550 and 1166–1178. Verified same-component vortex core and velocity
  kernel in `src/aic.f` lines 94–103 (VVOR) and 532–605 (VORVELC).
  Used for the [discrete section correction](validation/reports/avl-lattice-flap.md).
- [SHIVERS-TND5857] For [aileron yaw](validation/reports/yaw-transfer.md), checked
  printed pp. 2–7, the reference geometry and 1 ft vertical moment arm in Fig. 2
  (PDF p. 14), the clean-wing lift curves in Figs. 6(a) and 12(a) (PDF pp. 20
  and 34), aileron secants in Fig. 18(a) (PDF p. 49) and the solid control
  curves in Fig. 26 (PDF p. 64). [Chart coordinates](data/reference/navion/shivers-aileron.json)
  record the primary reading. An independent 300 dpi reading appears in the report.
  These data inform one experimental model. They are not blind validation targets.
