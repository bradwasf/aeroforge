"""Discipline analyses (ARCHITECTURE §1 layer ``aeroforge.analyses``), organised by vehicle class.

* :mod:`.propulsion` — propellers (momentum theory, C_T/C_P maps), piston lapse, electric chain,
  unified propulsion models, ``aeroforge.propulsion_table/1`` writer (shared by all classes);
* :mod:`.mass_properties` — mass/CG/inertia buildup (all classes);
* :mod:`.fixed_wing` — constraint sizing, GA component weights, drag polar, performance,
  missions, field lengths, static stability;
* :mod:`.rotorcraft` — momentum-theory hover/climb and multirotor endurance;
* :mod:`.nodes` — analysis-graph node declarations wrapping the functions above.

Functions take explicit SI inputs and are solver-independent. Equations, sources and validity
are documented in docs/modules/analyses.md.
"""
