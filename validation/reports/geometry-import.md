# Reference geometry import checks

## STEP and IGES boundary integrals

All 16 shape and format pairs in [R3-E1a](../../tests/verify_geometry_import_r3_cad.py)
passed the original relative tolerances for both volume and area, 1e−9 for STEP
and 5e−9 for IGES. The signed errors below are computed as imported value divided
by reference value minus one. Values are rounded for display.

| Shape | STEP volume | STEP area | IGES volume | IGES area |
| --- | ---: | ---: | ---: | ---: |
| Torus | +8.882e−16 | +2.220e−16 | −1.769e−10 | −6.383e−11 |
| Cone | −6.720e−13 | −4.131e−13 | +6.130e−11 | +2.031e−10 |
| Frustum | −8.395e−13 | −4.392e−13 | −1.083e−9 | −1.165e−9 |
| Filleted box | +9.011e−13 | +8.038e−13 | −2.302e−10 | +9.623e−11 |
| Quadratic loft | −9.027e−10 | −9.355e−10 | −1.440e−9 | −1.246e−9 |
| NURBS sphere | +3.175e−13 | +2.116e−13 | +3.034e−10 | +2.023e−10 |
| Ellipsoid | −1.312e−13 | +7.105e−14 | −7.466e−10 | −2.201e−10 |
| 10:1 ellipsoid | +2.531e−14 | −3.331e−14 | +5.907e−10 | +3.370e−10 |

The first five shapes use adaptive GProp. The final three use the
[knot quadrature](../../docs/modules/geometry-import.md#b-rep-volume-and-area).
Previously, five of the six rational cases missed at least one tolerance. The
recorded long ellipsoid area error was +1.51e−4 for both formats despite a very
small GProp estimate. The comparisons include file round-trip error.

R3 derives volumes and areas from shape dimensions. The loft uses a polynomial
profile and independent quadrature for lateral area. Ellipsoid area uses
Legendre's elliptic integral formula, cross-checked by angular integration at
1e−12 relative tolerance. The [R2 writer](../../tests/verify_geometry_import_r2_cad.py)
formerly supplied its own GProp integral for the ellipsoid, sharing the numerical
error under test. Its transformed sphere now has to satisfy the ellipsoid's implicit
equation to 1e−13 at 651 parameter points before export. The reference volume is
4πabc/3 and the area uses a 96-by-96 angular quadrature on a scaled unit sphere.
The original STEP and IGES acceptance bands still apply.

An off-origin hollow sphere with radii 2 m and 1 m passed the 1e−9 relative test
against area 20π m² and volume 28π/3 m³. A hemisphere trimmed from the same
type of surface rejected full-domain integration and reported no enclosed volume.
These cases check orientation and domain selection. The convergence estimate
cannot establish accuracy on arbitrary CAD surfaces.

## Mesh input checks

- [R3-B2](../../tests/verify_geometry_import_r3_safety.py) passed both raw integer
  POSITION cases. [Additional checks](../../tests/test_geometry_import_safety.py)
  rejected signed or float indices and reuse of a cached VEC3 as a SCALAR.
  The accepted component types follow [GLTF2] in the [source registry](../../SOURCES.md).
- R3-B5 required peak parse RSS growth no greater than ten times the input size.
  A repeat of the isolated 4,194,381-byte OBJ probe measured 6.84375 MiB growth.
  The parser reported the 1,000,000-byte line limit. The probe now captures
  memory on a typed limit response as well as successful imports. Seven-byte
  lines were accepted and eight-byte lines rejected with a seven-byte limit
  for plain, LF-continued and CRLF-continued records. An unfinished continuation
  raised a geometry import error.

## Reproduction

Run with the CAD and test dependencies installed.

```sh
python -m pytest -q -s tests/verify_geometry_import_r2_cad.py tests/verify_geometry_import_r3_cad.py tests/test_geometry_import_cad_gprop.py
python -m pytest -q tests/verify_geometry_import_r2_safety.py tests/verify_geometry_import_r3_safety.py tests/verify_geometry_import_safety.py tests/test_geometry_import_safety.py tests/verify_geometry_import_reference.py tests/test_geometry_import_reference.py
```

Three historical expected failures remain in those suites. They assert superseded
behaviour for the word “exact” on a CAD estimate, a former lower bound on
per-triangle memory consumption, and the absence of an import service. None is
included in the 16 numerical comparisons.

## AVL coordinate export

The export note now warns that its four-wing sample does not bound
camber-reconstruction error for other wings. The [six additional
wings](../../tests/data/geometry_import_verify/r3/avl/camber_r3.json)
range from +0.00292 to +0.00682 in lift and −0.00196 to +0.00077 in
pitching moment for the change from the NACA 4412 keyword to 201 coordinates
at 3° incidence. [Live AVL checks](../../tests/verify_geometry_import_r3_avl.py)
reproduced these differences to the original 2 × 10⁻⁵ absolute tolerance.
The R2 and R3 export suites had 59 passes and two expected failures on
2026-12-15. The failed hypotheses extrapolate narrower samples to other
geometries. Explicit coordinates still produce a different mean line in AVL.
