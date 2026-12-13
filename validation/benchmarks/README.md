# Experimental benchmark database

Published wind-tunnel and flight-test results, transcribed with full provenance, plus a harness
that scores AeroForge's solver adapters against them to establish each solver's validated domain
and model-form uncertainty. The full method is in
[`docs/modules/benchmarks.md`](../../docs/modules/benchmarks.md). The current database, the
transcription checks and the scores are in
[`validation/reports/benchmarks.md`](../reports/benchmarks.md).

## Commands

```sh
uv run python validation/benchmarks/validate.py                 # schema + consistency checks (exit 1 on failure)
uv run --extra aero python validation/benchmarks/score.py       # score all available adapters -> results/
uv run --extra aero python validation/benchmarks/score.py --solvers neuralfoil --out /tmp/x
uv run python validation/benchmarks/transcription.py stats      # second-read agreement statistics
uv run python validation/benchmarks/transcription.py sample --out worksheet.json   # blind worksheet (locators only)
uv run python validation/benchmarks/transcription.py compare worksheet.json answers.json \
    --reader "<who>" --method "<how>" --date YYYY-MM-DD        # -> transcription/second-read.json
uv run pytest tests/test_benchmarks_validator.py tests/test_benchmarks_score.py
```

Scoring takes about three minutes on a laptop, mostly the 3-D AeroBuildup sweeps. Unavailable
adapters, planned adapters (AVL and XFOIL arrive on `feat/avl-xfoil`), adapter errors and
`reference_only` cases are listed under "Skipped" in `results/summary.md` and `results/run.json`,
each with its reason.

## Cases (15)

| Case id | Source | Kind | Entries |
|---|---|---|---|
| `ladson1988.naca0012.m015.free` | NASA TM-4074 Table I | 2-D polars, M 0.15, Re 2.0–18.9 M, free transition | 459 |
| `ladson1988.naca0012.m015.grit80` | NASA TM-4074 Table IX | 2-D polars, M 0.15, Re 2.0–6.0 M, fixed transition (grit) | 255 |
| `jacobs1937.naca{0012,2412,23012,4412}.vdt` | NACA Report 586 Table I | 2-D section characteristics, effective Re 0.11–8.4 M | 50–55 each |
| `neely1947.wing-*` (7 wings) | NACA TN 1270 Tables I–II | 3-D tapered wings, NACA 44-series, AR 8–12, taper 2.5/3.5 | 16 each |
| `suit1972.navion.flight-derivatives` | NASA TN D-6643 (referenced) | Navion flight derivatives, `reference_only` | 19 references |
| `nguyen1979.f16.tp1538-table3` | NASA TP 1538 Table III | F-16-class simulation aero data (body-axis coefficients vs α, β, δh; increments; rate derivatives), `reference_only`; used by `aeroforge.reference.f16_tp1538` (docs/modules/f16-reference.md) | 14 782 |

## Rules

- Only public primary sources. Record the PDF's SHA-256 and the licence evidence in the case, and
  register the source key in `SOURCES.md`. Source PDFs are not committed.
- Store values **as printed** (units, signs and reference quantities as the source gives them),
  with page and table locators. Conversions belong in the scorer.
- Never estimate a missing value. Leave the cell blank (`null`) and say why in a note.
- Every transcription has a first-read file. At least 30 % of entries get a blind second read,
  and every disagreement gets a third read and a resolution. Plots are digitised only with the
  reproducible procedure in the module doc (`digitised: true`). No case is digitised so far. (The
  TP 1538 Fig. 15 mode data used to validate the F-16 reference are digitised in
  `data/reference/f16-tp1538/`, outside this database.)
- `results/` is generated output. Regenerate it, never hand-edit it.
