"""Reference vehicles built from public primary sources.

* :mod:`.navion` — Navion model and optional Shivers aileron measurements for the fixed-wing graph.
* :mod:`.f16_tp1538` — F-16-class airplane flight-dynamics model from NASA TP 1538 (Nguyen et al.
  1979, Table III and Appendices A-B): an ``aeroforge.aero_buildup/1`` aerodynamic model inside an
  ``aeroforge.dynamics_model/1`` document, with the published leading-edge-flap schedule for trim.
  Analysis only (stability, trim, open-loop response); see docs/modules/f16-reference.md.
"""
