# Provenance: `tests/data/geometry_benchmark/`

`openvsp_wings.json` — output of OpenVSP 3.51.2 (`vspscript`, macOS build) running
`validation/scripts/geometry_openvsp_oracle.vspscript` in this directory. The wings are made up
for the test (four untwisted wings with NACA four-series sections: a rectangular half wing, a
tapered and swept half wing, a symmetric wing with 10° dihedral, and a half wing with a 0°/30°
dihedral kink); no third-party geometry is involved. The file records, per wing:

- `TotalArea`, `TotalSpan`, `MAC` — OpenVSP `WingGeom` parameters;
- `rings` — OpenVSP surface points (`CompVecPnt01`) on every cross-section, w = j/240;
- `compgeom` — `ComputeCompGeom` results (`Theo_Area`, `Theo_Vol`, `Wet_Area`, `Wet_Vol` and
  totals) at Tess_W = 33, 65, 129, 257, 513.

Numbers are printed with 17 significant digits. Regenerate with
`AEROFORGE_VSPSCRIPT=<path to vspscript> uv run pytest tests/verify_geometry_openvsp_benchmark.py`
(the oracle test re-runs the script and compares every number).
