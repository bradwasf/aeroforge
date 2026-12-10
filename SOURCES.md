# Source registry

Only sources whose content was actually consulted are listed. Each entry states what was used
and how it was verified. Format:

`[KEY] Author(s), Title, Publisher/Report no., Year. URL/DOI if public. — Used for: … — Verified: …`

## Standards and reports
- [NIMA-TR8350.2] National Imagery and Mapping Agency, *Department of Defense World Geodetic System
  1984: Its Definition and Relationships with Local Geodetic Systems*, TR8350.2, 3rd ed., 2000.
  — Used for: WGS 84 defining/derived constants in `aeroforge_core::constants`.
  — Verified: values are the published defining parameters (Table 3.1) and normal-gravity
  constants (Table 3.4); to be re-checked against the document by the research worker.
- [NIST-SP811] A. Thompson, B. N. Taylor, *Guide for the Use of the International System of Units*,
  NIST SP 811, 2008. — Used for: exact conversion factors in `aeroforge_core::units`.
- [NACA-R460] E. N. Jacobs, K. E. Ward, R. M. Pinkerton, *The Characteristics of 78 Related
  Airfoil Sections from Tests in the Variable-Density Wind Tunnel*, NACA Report 460, 1933
  (reprint). NTRS 19930091108. — Used for: NACA thickness polynomial and its defining
  conditions (report p. 4), four-digit mean line, LE radius 1.10 t² and the
  perpendicular-to-mean-line combination (p. 5) in `aeroforge.geometry.airfoil`.
  — Verified: equations transcribed from the scanned pages (rendered and read 2026-12-10);
  tests evaluate an independent transcription.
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
- [GLTF2] Khronos Group, *glTF 2.0 Specification*, version 2.0.1, 2021.
  https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html — Used for: coordinate system and
  units (§3.4: right-handed, +Y up, +Z forward, −X right, metres), GLB container (§4.4: magic
  0x46546C67, version 2, JSON chunk 0x4E4F534A padded with spaces, BIN chunk 0x004E4942 padded
  with zeros, 4-byte alignment), accessor alignment and POSITION min/max requirements (§3.6,
  §3.7.2.1), node matrix column-major, primitive modes 3 = LINE_STRIP, 4 = TRIANGLES, target
  codes 34962/34963. — Verified: text of the published HTML read 2026-12-10.

## Textbooks
- [SLJ2016] B. L. Stevens, F. L. Lewis, E. N. Johnson, *Aircraft Control and Simulation*, 3rd ed.,
  Wiley, 2016. — Used for: frame and control-sign conventions (docs/conventions.md).
