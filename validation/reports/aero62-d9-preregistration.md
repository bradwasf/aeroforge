# #39 / D9 selection rule — written 2026-12-11 before any per-direction indicator was computed

> Provenance note (review of #76): this rule was committed in 8ed4af1, in the same commit as its
> results, so git does not attest that it was written first. The outcome is the status quo (E1 and
> the strict xfail kept, #39 open), so no conclusion depends on the ordering.

Data: AVL at 12x24 (reported), coupled study 3x6, 6x12; chordwise 3x24, 6x24; spanwise 12x6, 12x12;
truth 24x96 (the verifier's R2-4 reference). Wings: rectangular (aileron), tapered_swept (flap).
Candidates:
- E1 coupled: current lattice_error(f(3x6), f(6x12), f(12x24)).
- E2 per-direction, lattice_error rules: e_c = lattice_error(3x24, 6x24, 12x24), e_s = lattice_error(12x6, 12x12, 12x24); e = e_c + e_s.
- E3 per-direction Richardson with each direction's own observed order: monotone and 0.5 <= p <= 4 -> |d2|/(2^p - 1), else the lattice_error rule; e = e_c + e_s.
Metric (verifier R2-4): quantities with true error > max(1e-4|f|, 1e-9) and a finite estimate; ratio = estimate / true.
Selection: (1) no ratio < 0.5 on either wing; (2) among those, the largest fraction within [0.5, 5]; (3) the
strict xfail on the tapered wing may only be removed if that fraction is >= 80 % on both wings.
If no candidate satisfies (1), keep E1 and the strict xfail, and report the numbers.
