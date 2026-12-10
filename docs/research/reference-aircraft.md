# Reference aircraft for the vertical slice

Status: recommendation (research worker, 2026-12-10). Data file:
[`data/reference/navion/source-data.json`](../../data/reference/navion/source-data.json) (186 values).
Every value in the data file was read from a rendered page image and cross-checked against the PDF
text layer. Where they disagreed, the image reading was kept and the disagreement is recorded.
A human must review the file before any test uses it as a reference.

**Transcription cross-check (executed):**
[`consistency_check.py`](../../data/reference/navion/consistency_check.py) rebuilds the
longitudinal and lateral state matrices from the transcribed Teper dimensional derivatives
(stability axes, level flight). Its eigenvalues reproduce all 8 printed Teper mode quantities to
≤ 0.11 % relative (tolerance 0.5 %, set before running). This confirms the medium-confidence
reading ζ_sp = 0.6957. Output on 2026-12-10: max rel. error 1.13e-3 (phugoid ζ), exit 0. This
checks mutual consistency only; it validates no physics.

## Recommendation: North American / Ryan Navion

The Navion is the only candidate examined for which public NASA documents give all four of:
geometry, mass and inertia, **flight-extracted** stability derivatives with standard deviations,
and an independent set of estimated derivatives with modal characteristics. Textbook use of the
same data is common (unverified here).

### Ranking

| Rank | Candidate | Geometry | Mass/inertia | Stability data | Performance data | Verdict |
|---|---|---|---|---|---|---|
| 1 | **Navion** | Suit TN D-6643 Table I; Shivers TN D-5857 (full-scale tunnel airplane) | Suit Table I (2948 lb, I_xx/I_yy/I_zz); Teper Table X-A (2750 lb) | Flight-extracted (maximum likelihood) derivatives with σ (Suit Tables VII, IX, XII, XIII); estimates plus modal factors (Teper Tables X-B…X-H); full-scale tunnel curves (Shivers, figures only) | **Gap.** The FAA spec A-782 was not obtained. No public stall, climb or cruise numbers were verified. | Best stability and control validation. Performance must come from other sources or be skipped. |
| 2 | DHC-6 Twin Otter (NASA Glenn icing research aircraft) | Ratvasky & Ranaudo, NASA TM-105977, Table 1 (wing 39.02 m², AR 10.06, span 19.81 m, tail 9.10 m²) | Same Table 1 (mass 4510/4970 kg; I_x, I_y, I_z, I_xz) | Clean and iced derivatives from flight. Seen only as figures; not transcribed | Not checked | Strong backup. Twin turboprop and high-lift airfoil add complexity; the derivatives would need digitising. |
| 3 | Cessna 172 | Public FAA TCDS 3A12 exists (copies found; the official FAA DRS copy was not retrieved) | TCDS gives weights and CG limits only | No public NASA stability or flight-test set found (NTRS search returned crash tests only) | POH is manufacturer copyright, not a public government document | Weak for stability validation. |

### Data available for the Navion (details in the JSON)

| Group | Content | Source (key) | Nature |
|---|---|---|---|
| Geometry | Wing S, AR, λ, MAC, dihedral, incidence (+2°/−1°), NACA 4415R/6410R; H-tail S, AR, λ, NACA 0012, i=−3°; V-tail area, airfoils, 2° fin offset; control-surface areas and travel | SUIT-TND6643 Table I | specification |
| Propulsion | 2-blade, 84 in. propeller; Continental "10520B" (as printed), 285 hp at 2700 rpm | SUIT-TND6643 Table I | specification (variable-stability N91566, **not a stock Navion**) |
| Mass | 2948 lb, CG 25 % MAC, I_xx 1284.08, I_yy 2772.86, I_zz 3234.72 slug·ft² | SUIT-TND6643 Table I | measurement method not stated |
| Flight conditions | I: 5000 ft, 240 ft/s, flaps 0, CL 0.271; II: 5000 ft, 144.1 ft/s, flaps 20°, CL 0.753 | SUIT-TND6643 Table II | measured. T'c is marked "estimated". |
| Longitudinal derivatives | CXα, CZα, CZq, CZδe, Cmα, Cmα̇, Cmq, Cmδe (two conditions) with σ | SUIT-TND6643 Table VII | flight-test estimate. Entries without a printed σ were fixed from other methods. |
| Lateral derivatives | 12 derivatives × 2 conditions ("present study") plus the single-run set with σ | SUIT-TND6643 Tables IX, XIII | flight-test estimate (combined methods) |
| Estimated derivatives | 13 longitudinal + 13 lateral nondimensional; 11 + 13 dimensional | TEPER-CR96008 Tables X-B…X-E | handbook estimate; origin not stated |
| Modes | Short period ζ 0.6957, ω 3.6083 rad/s; phugoid ζ 0.0801, ω 0.2137 rad/s; spiral 1/T 0.00876; roll 1/T 8.435; Dutch roll ζ 0.204, ω 2.385 rad/s | TEPER-CR96008 Tables X-F/X-G | **computed from estimates, not measured** |
| Tunnel airplane | b 33.38 ft, S 180 ft², MAC 5.67 ft, AR 6.19, 3° washout, Re ≈ 3.37×10⁶ | SHIVERS-TND5857 pp.2–4 | specification / test condition |

### Validation targets and how to use them

| Target | Reference value | Nature | Suggested use and tolerance basis |
|---|---|---|---|
| Static stability Cmα, CLα (CZα) | Suit Table VII (σ 0.006–0.09) and Teper X-B | flight estimate vs handbook estimate | Compare AeroSandbox/AVL predictions with both. Base the tolerance on the spread between the sources (e.g. Cmα −0.77 vs −0.683 at different CGs), not on σ alone. |
| Damping Cmq + Cmα̇, Clp, Cnr | Suit Tables XII, XIII; Teper | flight estimate | Check sign and order of magnitude. Suit itself reports poor identifiability (p.18). |
| Lateral-directional Clβ, Cnβ, Clδa, Cnδr | Suit XIII; Teper X-C; Shivers (figures) | flight / tunnel / estimate | Three independent sources allow a consistency band. |
| Modes (short period, phugoid, Dutch roll, roll, spiral) | Teper X-F/X-G | computed from estimates | Use as a **code-to-code check**: feed Teper's derivatives into the AeroForge linear model and reproduce Teper's roots. This verifies the stability pipeline, not the physics. |
| Trim CL at the two flight conditions | Suit Table II | measured | Trim α and elevator from AeroForge should reproduce CL 0.271 and 0.753 at the stated W, V and altitude. |
| Stall, climb, cruise | none verified | — | **Data gap.** Do not invent targets. Candidate sources: the FAA A-782 spec (limits only) and Shivers' CL-α curves (needs digitising with recorded uncertainty). |

### Known conflicts and caveats (also in the JSON)
- **Wing area:** 184 ft² (Suit Table I; Teper Fig. X-1) vs 180 ft² (Teper Table X-A; Shivers). The
  ~2 % difference changes coefficient normalisation. Each derivative set must carry its own reference
  area.
- **Two configurations:** Suit's aircraft (2948 lb, 285 hp, CG 25 %) and Teper's (2750 lb,
  CG 29.5 %) must be modelled as separate mass and propulsion cases.
- **Sign conventions:** Teper defines δa > 0 as giving a positive rolling moment (App. A p.A-4), which is
  the opposite of AeroForge's convention. The importer must flip `*_δa` and record the flip in the
  aircraft file's `source` block. Suit does not state its convention; its signs match Teper's
  (inferred).
- The Shivers report never names the airplane. The Navion identification relies on Suit's ref. 9
  and the matching geometry.
- Not read: Seckel & Morris, FAA-RD-71-6 (DTIC returns HTTP 403 to automated access). The FAA A-782
  spec was also not obtained.

### Gaps to close before claiming "benchmark validated"
1. Production-Navion performance and limits (A-782, or another public government source).
2. Fuselage geometry (stations and cross-sections). The sources give only three-view drawings
   (Teper Fig. X-1, Shivers Fig. 2). Scaling from a drawing is an estimate and must be labelled as one.
3. Propeller blade geometry and engine power curve. Neither is given; a generic model must be
   labelled `analytical`.

## Next phase: multirotor reference (owner scope update, all vehicle classes)

**Recommendation: the NASA Langley GAMMA octocopter** (Generic Aerodynamic Modeling for Multirotor
Aircraft). This is a commercial off-the-shelf airframe. The same airframe was tested in the LaRC
12-Foot Low-Speed Tunnel and later flown for frequency-domain system identification. All the
documents below are public on NTRS (distribution "PUBLIC"). They were opened on 2026-12-10.

| Item | Value as printed | Source |
|---|---|---|
| Weight | 18.6 lb | Matt & Altamirano 2025, Table 1 (p.4) |
| I_x / I_y / I_z | 0.370 / 0.393 / 0.662 slug·ft². Empty airframe measured with a trifilar pendulum; the equipped vehicle was then estimated with the parallel-axis theorem. I_xz assumed 0. | same |
| Rotor radius; motor hub distance | 0.625 ft; 1.725 ft | same |
| Rotors / motors | 8 × APC 15x5.5MR; KDE4213-XF BLDC; arms canted up about 3° | same, p.4 |
| Identified models | Rotor and power models with standard errors (Tables 2–6) from multisine flight tests | same, pp.22–27 |
| Vehicle build and avionics | PX4 on a Cube Orange+; injection of programmed test inputs | Corrigan, Matt & Asper, NASA/TM-20240013453 |

Why GAMMA:
- It is the only multirotor found with measured inertias, tunnel data and flight system
  identification from one organisation, all public.
- It fits RCAIDE/BEMT/VSPAERO rotor modelling and the PX4 SITL ecosystem.

Caveats:
- The SysID paper's NTRS file is a conference submission draft
  (`GAMMA_Aviation_2025_STRIVES_submission_v3.pdf`).
- The tunnel report (ref. [6], Altamirano et al.) was not opened.
- Table 1 values were read once from the born-digital text layer. They must be double-read before
  they go into a data file.
- Alternative (tunnel-only): Russell et al., *Wind Tunnel and Hover Performance Test Results for
  Multicopter UAS Vehicles* (NTRS 20160007399). Title and record seen; contents not reviewed.
- No helicopter reference was verified in the time box. Full-scale helicopter data sets were not
  checked for public releasability.
