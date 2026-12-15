# RC1 section orientation recheck

The E6 verifier previously constructed an AeroSandbox wing directly, bypassing
AeroForge's orientation correction. It now compares both trailing-edge endpoints
from `aircraft_to_asb` and AeroSandbox's `mesh_line` against the geometry loft.
The original absolute limit is **1e−12 m** per coordinate.

All eight cases passed. The largest coordinate difference was 2.22045e−16 m
on the planar, 7° dihedral and 45° canted surfaces pointing toward either side.
Both the upward and downward vertical fin had zero measured difference.

A separate check retains the original direct construction. For a unit chord
at twist θ = 10°, subtracting the loft's trailing edge from that construction
gives (σ − 1) sin θ (x̂ × ŝ), where ŝ is the unit span direction in the y–z plane.
The measured distance was zero on the three +y surfaces and upward fin, and
0.347296355334 m on the three −y surfaces and downward fin. The signed vector
agreed within 1e−12 m in each case.

Run `uv run pytest -o addopts='' -q -s tests/verify_geometry_recheck_orientation.py tests/verify_geometry_recheck_orientation_aero.py`.
Both files together passed 112 tests. This check covers the orientation of
the specified sections, independent of aerodynamic force accuracy.
