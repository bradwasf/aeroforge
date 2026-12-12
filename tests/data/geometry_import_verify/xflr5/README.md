Verifier fixtures for the XFLR5 importer (verify/geometry-import). Hand-written by the
verifier; not real aircraft. `vfoil.dat` is the analytic 4412-like foil also used for the
OpenVSP checks. Expected geometry is computed in `tests/verify_geometry_import_xflr5.py` by an
independent port of the XFLR5 v6 surface construction (Wing::createSurfaces,
Surface::setTwist, Plane::createSurfaces, Plane CoG), written from reading the published
source; no XFLR5 source text or files are copied here. The port is attributed in
`licenses/ported-sources.toml` (THIRD_PARTY_NOTICES.md, Part D).

- `verify.xml`: mm / g; main wing with root dihedral, a zero-length foil switch, dihedral
  breaks with twist, tilt; elevator with dihedral and tilt; single fin with dihedral, twist,
  tilt and a cambered foil; point masses on the plane and the wing.
- `double_fin.xml`: in / oz; double fin (Position.y, tilt, dihedral, twist); main wing with
  Position.y ≠ 0 and a wing point mass; a twist jump at a zero-length panel.
- `sym_fin.xml`: m / kg; a fin symmetric about the x axis with tilt.
