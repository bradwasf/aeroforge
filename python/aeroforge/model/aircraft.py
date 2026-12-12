"""Canonical aircraft model (pydantic v2), schema version 1.

Single source of truth for an aircraft design (ARCHITECTURE.md §1). Conventions:

* **Units**: SI storage. Each numeric field's JSON Schema carries ``"unit"``; inputs may use
  other units (``"36 ft"``, ``{"value": 36, "unit": "ft"}``), converted exactly on validation.
* **Positions**: every ``Vec3`` position (``leading_edge``, ``center``, ``cg``, ``position``…)
  is in the **structural frame**: x aft, y right (starboard), z up, origin at the datum
  declared in ``geometry.datum`` (default: nose). Transform to body FRD about the CG with
  ``r_body = diag(-1, 1, -1)·(r_struct − r_cg_struct)`` (docs/conventions.md).
* **Angles**: radians. Control deflection signs follow docs/conventions.md.
* **Named collections** are JSON objects keyed by an identifier, so JSON-pointer paths such as
  ``/geometry/wings/main_wing/sections/0/chord`` are stable under insertion of other items.
* **Analysis results are not part of the model** — they live in the project result store.
"""

from __future__ import annotations

import ast
import itertools
import math
import warnings
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from aeroforge.model.quantity import (
    Angle,
    AngularRate,
    Bsfc,
    Density,
    Energy,
    Force,
    Fraction,
    Length,
    MomentOfInertia,
    NonNegLength,
    NonNegMass,
    PosLength,
    PosMass,
    Power,
    Q,
    Quantity,
    Ratio,
    TemperatureDelta,
    Time,
    Tsfc,
    Vec3,
    Voltage,
    Volume,
)
from aeroforge.model.units import DIMENSIONLESS, LENGTH, MASS, SPEED, TIME, dimension_name

SCHEMA_VERSION = 1
"""Current canonical-model schema version (see :mod:`aeroforge.model.migrations`)."""

Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")]
"""Identifier usable as a JSON-pointer segment without escaping."""

UnitVec3 = tuple[Annotated[float, Q("1")], Annotated[float, Q("1")], Annotated[float, Q("1")]]


class ModelWarning(UserWarning):
    """A model that validates but is probably not what the author meant (emitted with
    :func:`warnings.warn` during validation)."""


#: Leading edges within this fraction of the largest chord of the plane y = 0 count as lying
#: in it for the symmetric-surface checks (the same tolerance the aero adapters use).
IN_PLANE_REL_TOL = 1e-6


class AFModel(BaseModel):
    """Base for all canonical-model sections: strict keys, docstrings as descriptions."""

    model_config = ConfigDict(
        extra="forbid",
        use_attribute_docstrings=True,
        validate_assignment=True,
        validate_default=True,
    )


# =========================================================================================
# meta
# =========================================================================================
class SourceRef(AFModel):
    """A source of data used in this model (provenance)."""

    citation: str
    """Bibliographic citation or document title."""
    url: str | None = None
    accessed: str | None = None
    """ISO date the source was accessed."""
    notes: str = ""
    """What was taken from the source and how it was verified."""
    sign_conversions: list[str] = Field(default_factory=list)
    """Sign/axis conversions applied at import (conventions.md requires recording them)."""


VehicleClass = Literal[
    "fixed_wing",
    "rotorcraft",
    "multirotor",
    "lift_cruise_evtol",
    "tiltrotor",
    "glider",
    "lighter_than_air",
    "other",
]


class Meta(AFModel):
    """Identification and provenance of the vehicle definition."""

    name: str = Field(min_length=1)
    vehicle_class: VehicleClass
    """Vehicle class; drives the (few, unambiguous) class consistency checks."""
    description: str = ""
    data_status: Literal["public_reference", "user_design", "test_fixture"] = "user_design"
    """``test_fixture`` marks made-up numbers that must never be presented as real data."""
    sources: list[SourceRef] = Field(default_factory=list)


# =========================================================================================
# requirements
# =========================================================================================
RequirementKind = Literal[
    "payload",
    "range",
    "endurance",
    "cruise_speed",
    "cruise_altitude",
    "takeoff_field_length",
    "landing_field_length",
    "climb_rate",
    "stall_speed",
    "service_ceiling",
    "limit_load_factor",
    "ultimate_load_factor",
    "certification_basis",
    "mission",
    "other",
]
_REQ_DIM = {
    "payload": MASS,
    "range": LENGTH,
    "endurance": TIME,
    "cruise_speed": SPEED,
    "cruise_altitude": LENGTH,
    "takeoff_field_length": LENGTH,
    "landing_field_length": LENGTH,
    "climb_rate": SPEED,
    "stall_speed": SPEED,
    "service_ceiling": LENGTH,
    # load factors n = L/W (dimensionless); comparator ">=" gives a positive design load
    # factor, "<=" a negative one (structures.wing_box node)
    "limit_load_factor": DIMENSIONLESS,
    "ultimate_load_factor": DIMENSIONLESS,
}


class Requirement(AFModel):
    """A design requirement; its key in ``requirements`` is its traceability id."""

    kind: RequirementKind
    title: str
    text: str = ""
    comparator: Literal[">=", "<=", "=="] | None = None
    target: Quantity | None = None
    """Target value (SI). Its dimension must match ``kind`` (e.g. range → length)."""
    rationale: str = ""
    source: str = ""

    @model_validator(mode="after")
    def _check(self) -> Self:
        expected = _REQ_DIM.get(self.kind)
        if self.target is not None:
            if expected is not None and self.target.dim != expected:
                raise ValueError(
                    f"requirement kind {self.kind!r} needs a {dimension_name(expected)} target, "
                    f"got {self.target.unit!r}"
                )
            if self.comparator is None:
                raise ValueError("a requirement with a target needs a comparator")
        return self


# =========================================================================================
# geometry
# =========================================================================================
class WingSection(AFModel):
    """One cross-section of a lifting surface."""

    leading_edge: Vec3
    """Leading-edge point, structural frame (x aft, y right, z up), m from the datum."""
    chord: PosLength
    """Chord length, m."""
    twist: Angle = 0.0
    """Incidence of the chord line relative to the structural x axis, rad, positive leading
    edge up, rotation about the section's local spanwise axis through the leading edge."""
    airfoil: Id
    """Key into ``airfoils``."""


ControlKind = Literal["elevator", "aileron", "rudder", "flap", "elevon", "ruddervator"]


class ControlSurface(AFModel):
    """A trailing-edge control surface on a lifting surface.

    Sign convention (docs/conventions.md, Stevens & Lewis): a positive deflection produces a
    negative moment about the corresponding body axis — elevator TE down, right aileron TE down
    (left TE up), rudder TE left, flap TE down. ``mirror`` tells how the mirrored (port) half of
    a symmetric surface moves for a positive command.

    Mirrored surfaces (docs/conventions.md "Mirrored control surfaces", DECISIONS D-020): the
    port half is the x–z reflection of the defined half; ``"symmetric"`` means its deflected
    shape is the mirror image, ``"antisymmetric"`` the negated mirror image. By reflection a
    symmetric pair produces only CL/CD/Cm and an antisymmetric pair only CY/Cl/Cn, whatever the
    surface's orientation, so the channel fixes the parity: elevator and flap symmetric, aileron
    and rudder antisymmetric (both rudders of twin or canted fins move TE left for +δr).
    ``elevon`` (elevator + aileron) and ``ruddervator`` (elevator + rudder) are two channels,
    each with its own parity; ``mirror`` is not used for them. Solver translations treat
    ``mirror="symmetric"`` on a mirrored rudder — the value this schema fills when it is omitted
    — as antisymmetric and warn; other contradictions are rejected when the control is used.
    """

    kind: ControlKind
    chord_fraction: Annotated[float, Q("1", gt=0.0, le=1.0)]
    """Control chord as a fraction of the local chord, measured forward from the trailing edge
    (hinge line at x/c = 1 − chord_fraction)."""
    eta_start: Fraction
    """Inboard end as a fraction of the surface's y–z arc length from the first section."""
    eta_end: Fraction
    """Outboard end, same measure as ``eta_start``."""
    deflection_min: Angle
    """Most negative allowed deflection, rad."""
    deflection_max: Angle
    """Most positive allowed deflection, rad."""
    mirror: Literal["symmetric", "antisymmetric"] | None = None
    """Port-half motion for symmetric surfaces; defaults to antisymmetric for ailerons and
    symmetric otherwise (filled at validation). The channel determines the physically required
    parity (see the class docstring); for rudders the filled default ``"symmetric"`` is
    overridden by solver translation with a warning."""
    sign_convention: Literal["aeroforge-1"] = "aeroforge-1"
    """docs/conventions.md control sign convention, version 1."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.eta_start < self.eta_end:
            raise ValueError("eta_start must be < eta_end")
        if not self.deflection_min < self.deflection_max:
            raise ValueError("deflection_min must be < deflection_max")
        if self.kind == "flap" and self.deflection_min < 0.0:
            raise ValueError("flap deflections are >= 0 (TE down) per conventions.md")
        if self.mirror is None:
            object.__setattr__(
                self, "mirror", "antisymmetric" if self.kind == "aileron" else "symmetric"
            )
        return self


class Wing(AFModel):
    """A lifting surface (main wing, tail, canard…) defined by ordered cross-sections."""

    role: Literal["main_wing", "horizontal_tail", "vertical_tail", "canard", "v_tail", "other"]
    symmetric: bool = True
    """If true, ``sections`` describe the starboard half (y ≥ 0) and the surface is mirrored
    about the structural x–z plane. When omitted for a ``vertical_tail`` whose sections all
    lie in the plane y = 0 (a centre-line fin), it is set to false: mirroring such a surface
    onto itself is never meant. Given explicitly as true for a surface lying in y = 0, it is
    rejected."""
    sections: list[WingSection] = Field(min_length=2)
    """Root to tip."""
    control_surfaces: dict[Id, ControlSurface] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check(self) -> Self:
        tol = IN_PLANE_REL_TOL * max(s.chord for s in self.sections)
        in_plane = all(abs(s.leading_edge[1]) <= tol for s in self.sections)
        if (
            in_plane
            and self.role == "vertical_tail"
            and "symmetric" not in self.model_fields_set
            and self.symmetric
        ):
            object.__setattr__(self, "symmetric", False)  # a centre-line fin
        if self.symmetric and any(s.leading_edge[1] < 0.0 for s in self.sections):
            raise ValueError("symmetric surface: section leading edges must have y >= 0")
        if self.symmetric and all(s.leading_edge[1] == 0.0 for s in self.sections):
            # mirroring a surface that lies in the symmetry plane onto itself would double
            # its span and area (typically a fin given without symmetric=false)
            raise ValueError(
                "symmetric surface lies entirely in the symmetry plane (all y = 0); "
                "set symmetric=false for a single fin"
            )
        if self.symmetric and any(
            a.leading_edge[1] == 0.0 and b.leading_edge[1] == 0.0
            for a, b in zip(self.sections, self.sections[1:], strict=False)
        ):
            # a panel between two sections at y = 0 would also be mirrored onto itself
            raise ValueError(
                "symmetric surface has a panel in the symmetry plane (two consecutive "
                "sections at y = 0); it would be counted twice"
            )
        if self.symmetric and in_plane:
            # not exactly in the plane (rejected above) but within the tolerance: two copies
            # a few micrometres apart, almost certainly a centre-line surface entered as
            # symmetric; the schema cannot tell, so this is a warning
            warnings.warn(
                f"symmetric {self.role} lies within {IN_PLANE_REL_TOL:g} chord of the symmetry "
                "plane: it is mirrored into two nearly coincident copies (about twice the "
                "span and area); set symmetric=false for a single centre-line surface",
                ModelWarning,
                stacklevel=2,
            )
        for i in range(len(self.sections) - 1):
            a, b = self.sections[i].leading_edge, self.sections[i + 1].leading_edge
            if math.hypot(b[1] - a[1], b[2] - a[2]) <= 0.0:
                raise ValueError(f"sections {i} and {i + 1} have zero y–z separation")
        return self


class BodyStation(AFModel):
    """A body cross-section (normal to the structural x axis)."""

    center: Vec3
    """Section centre, structural frame, m. ``center[0]`` is the station (x aft)."""
    width: NonNegLength
    """Maximum width (y extent), m."""
    height: NonNegLength
    """Maximum height (z extent), m."""
    shape: Literal["ellipse", "rectangle", "superellipse"] = "ellipse"
    exponent: Annotated[float, Q("1", ge=1.0)] | None = None
    """Superellipse exponent n in |2y/w|^n + |2z/h|^n = 1 (required iff shape=superellipse)."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.shape == "superellipse") != (self.exponent is not None):
            raise ValueError("exponent is required for, and only for, shape='superellipse'")
        return self


class LiftingGas(AFModel):
    """Buoyant gas contained in a body (lighter-than-air envelopes)."""

    gas: Literal["helium", "hydrogen", "hot_air"]
    volume: Annotated[float, Q("m^3", gt=0.0)]
    """Gas volume at the design (full) condition, m³."""


class Body(AFModel):
    """A non-lifting body (fuselage, nacelle, pod, boom, float, hull, LTA envelope) defined by
    stations ordered front to back; the surface is lofted linearly between stations."""

    role: Literal["fuselage", "nacelle", "pod", "boom", "float", "hull", "envelope", "other"]
    stations: list[BodyStation] = Field(min_length=2)
    lifting_gas: LiftingGas | None = None
    engine: Id | None = None
    """Key into ``propulsion.engines`` housed by this body (nacelles)."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        xs = [s.center[0] for s in self.stations]
        if any(b <= a for a, b in itertools.pairwise(xs)):
            raise ValueError("body stations must have strictly increasing x (front to back)")
        return self


class BladeStation(AFModel):
    """Blade section at a radial station."""

    r: Annotated[float, Q("1", gt=0.0, le=1.0)]
    """Radial position r/R."""
    chord: PosLength
    twist: Angle
    """Geometric pitch of the chord line relative to the rotor disk plane at zero collective,
    rad, positive leading edge toward +``spin_axis`` (more thrust)."""
    airfoil: Id | None = None
    """Overrides ``Rotor.airfoil`` at this station."""


class RotorTilt(AFModel):
    """Tilt mechanism: ``spin_axis`` rotates about ``axis`` (right-hand rule) by an angle in
    ``[angle_min, angle_max]``; angle 0 is the ``spin_axis`` as given."""

    axis: UnitVec3
    angle_min: Angle
    angle_max: Angle

    @model_validator(mode="after")
    def _check(self) -> Self:
        _require_unit(self.axis, "tilt axis")
        if not self.angle_min <= 0.0 <= self.angle_max:
            raise ValueError("tilt range must contain 0 (the given spin_axis)")
        return self


class Rotor(AFModel):
    """A rotor or propeller: fixed-wing propellers, lift rotors, main and tail rotors.

    ``spin_axis`` is the unit vector of positive thrust (structural frame). ``rotation`` is
    ``right_hand`` if the angular velocity points along ``+spin_axis`` (right-hand rule), e.g.
    a main rotor turning counter-clockwise seen from above with ``spin_axis = [0, 0, 1]``, or a
    tractor propeller turning clockwise seen from the cockpit with ``spin_axis = [-1, 0, 0]``.
    Blade geometry is given either by ``stations`` or by ``solidity``.
    """

    role: Literal["propeller", "lift_rotor", "main_rotor", "tail_rotor", "other"]
    hub: Vec3
    """Hub centre, structural frame, m."""
    spin_axis: UnitVec3
    rotation: Literal["right_hand", "left_hand"]
    radius: PosLength
    blade_count: Annotated[int, Field(ge=1, json_schema_extra={"unit": "1"})]
    root_cutout: Annotated[float, Q("1", ge=0.0, lt=1.0)] = 0.0
    """Inner radius of the lifting blade, r/R."""
    stations: list[BladeStation] | None = None
    """Root to tip, increasing r/R."""
    solidity: Annotated[float, Q("1", gt=0.0, le=1.0)] | None = None
    """Thrust-weighted solidity σ = N·c_e/(πR) when no distribution is given."""
    airfoil: Id | None = None
    """Default blade airfoil (key into ``airfoils``)."""
    pitch_control: Literal["fixed", "ground_adjustable", "variable", "collective_cyclic"] = "fixed"
    pitch_min: Angle | None = None
    """Lower collective/pitch-setting limit, rad (variable pitch only)."""
    pitch_max: Angle | None = None
    rotation_speed_min: AngularRate | None = None
    rotation_speed_max: AngularRate | None = None
    tilt: RotorTilt | None = None
    powertrain: Id | None = None
    """Key into ``propulsion.engines`` driving this rotor (None: unpowered, e.g. autogyro)."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        _require_unit(self.spin_axis, "spin_axis")
        if (self.stations is None) == (self.solidity is None):
            raise ValueError("give exactly one of 'stations' or 'solidity'")
        if self.stations is not None:
            rs = [st.r for st in self.stations]
            if any(b <= a for a, b in itertools.pairwise(rs)):
                raise ValueError("blade stations must have strictly increasing r")
            if rs[0] < self.root_cutout:
                raise ValueError("first blade station lies inside the root cut-out")
        variable = self.pitch_control in ("variable", "collective_cyclic")
        if not variable and (self.pitch_min is not None or self.pitch_max is not None):
            raise ValueError("pitch limits apply only to variable-pitch rotors")
        for lo, hi, what in (
            (self.pitch_min, self.pitch_max, "pitch"),
            (self.rotation_speed_min, self.rotation_speed_max, "rotation speed"),
        ):
            if lo is not None and hi is not None and not lo < hi:
                raise ValueError(f"{what} min must be < max")
        return self


class GearContact(AFModel):
    """A landing-gear (or skid/float) ground-contact point."""

    kind: Literal["wheel", "skid", "float", "other"]
    position: Vec3
    """Contact point with the strut fully extended, structural frame, m."""
    stiffness: Annotated[float, Q("N/m", gt=0.0)] | None = None
    damping: Annotated[float, Q("N*s/m", ge=0.0)] | None = None
    retractable: bool = False
    steerable: bool = False


ReferenceFormat = Literal["stl", "obj", "gltf", "glb", "step", "iges"]


class ReferenceTransform(AFModel):
    """Placement of imported reference geometry: ``r_struct = R · r_src + t``.

    ``r_src`` is a source point already converted to metres (``ReferenceGeometry.length_unit``);
    ``R`` (rows given here) is a proper rotation (orthonormal, det = +1) from the source axes
    to the structural frame (x aft, y right, z up); ``t`` is in metres.
    """

    rotation: tuple[UnitVec3, UnitVec3, UnitVec3] = (
        (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0),
    )
    """Rows of R (source axes → structural frame)."""
    translation: Vec3 = (0.0, 0.0, 0.0)
    """Translation t, structural frame, m."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        r = self.rotation
        for i in range(3):
            for j in range(3):
                dot = sum(r[i][k] * r[j][k] for k in range(3))
                if abs(dot - (1.0 if i == j else 0.0)) > 1e-9:
                    raise ValueError("rotation must be orthonormal (to 1e-9)")
        det = (
            r[0][0] * (r[1][1] * r[2][2] - r[1][2] * r[2][1])
            - r[0][1] * (r[1][0] * r[2][2] - r[1][2] * r[2][0])
            + r[0][2] * (r[1][0] * r[2][1] - r[1][1] * r[2][0])
        )
        if det < 0.0:
            raise ValueError(
                "rotation has det = -1 (a reflection); mirrored geometry would turn inside out"
            )
        return self


class ReferenceGeometry(AFModel):
    """Imported CAD or mesh geometry attached as a **reference component** (D-043, Tier 2).

    It is shown in the 3-D view, gives wetted area, volume and (closed solids, uniform density)
    inertia, and can be compared with the parametric model. It is never converted into
    aerodynamic surfaces and no aerodynamic analysis reads it.
    """

    file: str = Field(min_length=1)
    """Stored copy of the source file: a project-relative POSIX path
    (``imports/<sha256>/<file name>``, next to the files it references) inside a project,
    otherwise the path the file was imported from."""
    format: ReferenceFormat
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    """SHA-256 of the file's bytes; a stored copy that does not match is rejected."""
    length_unit: str
    """Length unit of the source coordinates (a length unit of ``aeroforge.model.units``)."""
    units_basis: Literal["declared", "user"]
    """``declared``: the file states its unit (STEP, glTF); ``user``: given explicitly at import."""
    transform: ReferenceTransform = Field(default_factory=ReferenceTransform)
    mass: PosMass | None = None
    """Total mass for inertia of a closed solid under the uniform-density assumption, kg."""
    description: str = ""

    @model_validator(mode="after")
    def _check(self) -> Self:
        from aeroforge.model.units import UnitError, unit_def

        try:
            dim = unit_def(self.length_unit).dim
        except UnitError as e:
            raise ValueError(str(e)) from None
        if dim != LENGTH:
            raise ValueError(f"length_unit {self.length_unit!r} is not a length unit")
        return self


class ReferenceValues(AFModel):
    """Declared aerodynamic reference quantities (when not derived from the main wing)."""

    area: Annotated[float, Q("m^2", gt=0.0)]
    span: PosLength
    chord: PosLength
    """Reference (mean aerodynamic) chord, m."""
    moment_reference: Vec3
    """Moment reference point, structural frame, m."""


class Geometry(AFModel):
    """External geometry."""

    datum: str = "nose"
    """Description of the structural-frame origin."""
    reference: ReferenceValues | None = None
    wings: dict[Id, Wing] = Field(default_factory=dict)
    """All lifting surfaces, including tails (``role`` distinguishes them)."""
    bodies: dict[Id, Body] = Field(default_factory=dict)
    rotors: dict[Id, Rotor] = Field(default_factory=dict)
    landing_gear: dict[Id, GearContact] = Field(default_factory=dict)
    reference_geometry: dict[Id, ReferenceGeometry] = Field(default_factory=dict)
    """Imported CAD/mesh reference components (display, properties, comparison only)."""


# =========================================================================================
# airfoils
# =========================================================================================
class Airfoil(AFModel):
    """An airfoil: exactly one of a NACA designation or normalised coordinates."""

    naca: Annotated[str, StringConstraints(pattern=r"^\d{4}$|^\d{5}$")] | None = None
    """NACA 4- or 5-digit designation, e.g. ``"2412"``."""
    coordinates: list[tuple[Annotated[float, Q("1")], Annotated[float, Q("1")]]] | None = Field(
        default=None, min_length=5
    )
    """(x/c, y/c) points in Selig order: TE → upper surface → LE → lower surface → TE."""
    source: str = ""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.naca is None) == (self.coordinates is None):
            raise ValueError("give exactly one of 'naca' or 'coordinates'")
        return self


# =========================================================================================
# propulsion
# =========================================================================================
def _require_unit(v: tuple[float, float, float], what: str) -> None:
    n = math.sqrt(sum(c * c for c in v))
    if abs(n - 1.0) > 1e-9:  # unit vector to round-off; renormalising would hide typos
        raise ValueError(f"{what} must be a unit vector (|u| = {n!r})")


class _ShaftEngine(AFModel):
    position: Vec3 | None = None
    """Installation point, structural frame, m (thrust acts at the driven rotor's hub)."""


class PistonEngine(_ShaftEngine):
    type: Literal["piston"] = "piston"
    max_power: Power
    """Rated sea-level shaft power, W."""
    max_rotation_speed: AngularRate
    """Rated crankshaft speed, rad/s."""
    bsfc: Bsfc | None = None
    """Brake-specific fuel consumption at rated power, kg/J."""
    fuel_tanks: list[Id] = Field(default_factory=list)


class ElectricMotor(_ShaftEngine):
    type: Literal["electric"] = "electric"
    max_power: Power
    """Rated continuous shaft power, W."""
    max_rotation_speed: AngularRate
    efficiency: Annotated[float, Q("1", gt=0.0, le=1.0)]
    """Battery-to-shaft efficiency (motor and controller), −."""
    batteries: list[Id] = Field(default_factory=list)


class Turboshaft(_ShaftEngine):
    """Gas-turbine shaft engine (turboprop or helicopter turboshaft)."""

    type: Literal["turboshaft"] = "turboshaft"
    max_power: Power
    """Rated sea-level shaft power, W."""
    psfc: Bsfc | None = None
    """Power-specific fuel consumption at rated power, kg/J."""
    fuel_tanks: list[Id] = Field(default_factory=list)


class Turbofan(AFModel):
    """Jet engine; thrust acts at ``position`` along ``thrust_axis``."""

    type: Literal["turbofan"] = "turbofan"
    position: Vec3
    """Thrust application point, structural frame, m."""
    thrust_axis: UnitVec3 = (-1.0, 0.0, 0.0)
    """Unit vector of thrust direction, structural frame (forward thrust is −x)."""
    max_thrust: Force
    """Sea-level static thrust, N."""
    tsfc: Tsfc | None = None
    """Thrust-specific fuel consumption, kg/(N·s)."""
    bypass_ratio: Annotated[float, Q("1", ge=0.0)] | None = None
    fuel_tanks: list[Id] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Self:
        _require_unit(self.thrust_axis, "thrust_axis")
        return self


Engine = Annotated[
    PistonEngine | ElectricMotor | Turboshaft | Turbofan, Field(discriminator="type")
]


class FuelTank(AFModel):
    fuel: Literal["avgas_100ll", "mogas", "jet_a", "jet_a1", "other"]
    usable_volume: Volume
    """Usable fuel volume, m³."""
    density: Density
    """Fuel density used for mass, kg/m³."""
    centroid: Vec3
    """Tank centroid, structural frame, m."""


class Battery(AFModel):
    energy: Energy
    """Nominal stored energy, J."""
    usable_fraction: Annotated[float, Q("1", gt=0.0, le=1.0)] = 1.0
    nominal_voltage: Voltage | None = None
    max_power: Power | None = None
    """Maximum continuous discharge power, W."""


class EnergySystem(AFModel):
    fuel_tanks: dict[Id, FuelTank] = Field(default_factory=dict)
    batteries: dict[Id, Battery] = Field(default_factory=dict)


class Propulsion(AFModel):
    engines: dict[Id, Engine] = Field(default_factory=dict)
    """Powertrain units; rotors reference them via ``Rotor.powertrain``."""
    energy: EnergySystem = Field(default_factory=EnergySystem)


# =========================================================================================
# mass
# =========================================================================================
class InertiaTensor(AFModel):
    """Inertia about the item's own CG, structural-frame axes, kg·m².

    Products use the integral definition ``ixy = ∫ x y dm`` (tensor entries are ``−ixy``…).
    In body FRD axes ``ixz`` keeps its sign and ``ixy``, ``iyz`` change sign.
    """

    ixx: Annotated[float, Q("kg*m^2", ge=0.0)]
    iyy: Annotated[float, Q("kg*m^2", ge=0.0)]
    izz: Annotated[float, Q("kg*m^2", ge=0.0)]
    ixy: MomentOfInertia = 0.0
    ixz: MomentOfInertia = 0.0
    iyz: MomentOfInertia = 0.0


class MassItem(AFModel):
    category: Literal[
        "structure",
        "propulsion",
        "systems",
        "equipment",
        "payload",
        "crew",
        "fuel",
        "battery",
        "ballast",
        "other",
    ]
    mass: NonNegMass
    cg: Vec3
    """Item CG, structural frame, m."""
    inertia: InertiaTensor | None = None
    basis: Literal["given", "estimated"]
    """``given``: from a source or measurement; ``estimated``: from a method (say which in
    ``source``)."""
    source: str = ""


class MassProperties(AFModel):
    items: dict[Id, MassItem] = Field(default_factory=dict)
    max_takeoff_mass: PosMass | None = None
    max_landing_mass: PosMass | None = None


# =========================================================================================
# structures
# =========================================================================================
class Material(AFModel):
    density: Density
    youngs_modulus: Annotated[float, Q("Pa", gt=0.0)]
    shear_modulus: Annotated[float, Q("Pa", gt=0.0)] | None = None
    yield_strength: Annotated[float, Q("Pa", gt=0.0)] | None = None
    ultimate_strength: Annotated[float, Q("Pa", gt=0.0)] | None = None
    source: str = ""


class WingBox(AFModel):
    wing: Id
    """Key into ``geometry.wings``."""
    front_spar: Fraction
    """Front spar position, x/c."""
    rear_spar: Fraction
    """Rear spar position, x/c (> front_spar)."""
    material: Id
    skin_thickness: PosLength
    spar_web_thickness: PosLength

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not self.front_spar < self.rear_spar:
            raise ValueError("front_spar must be < rear_spar")
        return self


class Structures(AFModel):
    materials: dict[Id, Material] = Field(default_factory=dict)
    wing_boxes: dict[Id, WingBox] = Field(default_factory=dict)


# =========================================================================================
# operating conditions
# =========================================================================================
class OperatingCondition(AFModel):
    """A named flight condition. Give exactly one of ``true_airspeed`` or ``mach``."""

    altitude: Length
    """Geometric altitude above mean sea level, m."""
    true_airspeed: Annotated[float, Q("m/s", ge=0.0)] | None = None
    mach: Annotated[float, Q("1", ge=0.0)] | None = None
    delta_isa: TemperatureDelta = 0.0
    """Temperature offset from the standard atmosphere, K."""
    load_factor: Ratio = 1.0
    mass: PosMass | None = None
    """Aircraft mass for this condition, kg (None: analysis decides, e.g. MTOW)."""
    configuration: Literal["clean", "takeoff", "landing", "approach", "other"] = "clean"
    deflections: dict[Id, Angle] = Field(default_factory=dict)
    """Fixed control deflections keyed by control-surface id, rad."""
    throttle: Fraction | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.true_airspeed is None) == (self.mach is None):
            raise ValueError("give exactly one of 'true_airspeed' or 'mach'")
        return self


# =========================================================================================
# control
# =========================================================================================
class Actuator(AFModel):
    rate_limit: AngularRate
    """Maximum deflection rate, rad/s."""
    time_constant: Time | None = None
    """First-order lag time constant, s."""


class ChannelMember(AFModel):
    surface: Id
    """Control-surface id."""
    gain: Annotated[float, Q("rad")]
    """Deflection per unit normalised pilot command (command ∈ [−1, 1]), rad."""


class Autopilot(AFModel):
    mode: Literal[
        "pitch_attitude_hold",
        "altitude_hold",
        "airspeed_hold",
        "heading_hold",
        "roll_attitude_hold",
        "yaw_damper",
        "other",
    ]
    gains: dict[Id, Quantity] = Field(default_factory=dict)
    """Named gains, each with its own SI unit (e.g. rad/rad, rad/(rad/s))."""
    target: Quantity | None = None
    description: str = ""


class Control(AFModel):
    actuators: dict[Id, Actuator] = Field(default_factory=dict)
    """Keyed by control-surface id; position limits come from the control surface."""
    channels: dict[Literal["pitch", "roll", "yaw", "flap"], list[ChannelMember]] = Field(
        default_factory=dict
    )
    autopilots: dict[Id, Autopilot] = Field(default_factory=dict)


# =========================================================================================
# constraints
# =========================================================================================
_ALLOWED_EXPR_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Name,
    ast.Attribute,
    ast.Constant,
    ast.Load,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.USub,
    ast.UAdd,
    ast.Call,
)
_ALLOWED_FUNCS = {"abs": abs, "min": min, "max": max, "sqrt": math.sqrt}
#: Argument counts: ``abs``/``sqrt`` take one, ``min``/``max`` two or more.
_FUNC_ARITY = {"abs": (1, 1), "min": (2, 64), "max": (2, 64), "sqrt": (1, 1)}
#: Size limits checked at validation time, so evaluation (recursive tree walks) can never
#: exhaust the interpreter stack and no model can make compliance checks fail with a crash.
#: Real constraints are one-liners; these limits are far above any engineering use.
MAX_EXPRESSION_CHARS = 2000
MAX_EXPRESSION_DEPTH = 64
MAX_EXPRESSION_NODES = 400


def _check_expression_size(expression: str) -> ast.Expression:
    if not isinstance(expression, str):
        raise ValueError("constraint expression must be a string")
    if len(expression) > MAX_EXPRESSION_CHARS:
        raise ValueError(
            f"constraint expression is longer than {MAX_EXPRESSION_CHARS} characters"
        )
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as e:
        raise ValueError(f"invalid constraint expression: {e.msg}") from None
    except (RecursionError, MemoryError):
        raise ValueError("constraint expression is nested too deeply") from None
    # iterative depth/size count (no recursion on untrusted input)
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > MAX_EXPRESSION_DEPTH:
            raise ValueError(
                f"constraint expression is nested deeper than {MAX_EXPRESSION_DEPTH} levels"
            )
        if count > MAX_EXPRESSION_NODES:
            raise ValueError(f"constraint expression has more than {MAX_EXPRESSION_NODES} terms")
        stack.extend((c, depth + 1) for c in ast.iter_child_nodes(node))
    return tree


def parse_expression(expression: str) -> ast.Expression:
    """Parse and validate a constraint expression; returns its AST.

    Raises ``ValueError`` for disallowed syntax or an expression above the size limits
    (``MAX_EXPRESSION_CHARS``, ``MAX_EXPRESSION_DEPTH``, ``MAX_EXPRESSION_NODES``).
    """
    output_names(expression)
    return ast.parse(expression, mode="eval")


def output_names(expression: str) -> list[str]:
    """Names ``"<analysis>.<output>"`` referenced by a constraint expression (sorted).

    Raises ``ValueError`` for disallowed syntax. Allowed: numbers, ``+ - * / **``, unary
    minus, ``abs/min/max/sqrt`` calls and dotted names ``analysis.output``, within the size
    limits ``MAX_EXPRESSION_CHARS``, ``MAX_EXPRESSION_DEPTH`` and ``MAX_EXPRESSION_NODES``.
    """
    tree = _check_expression_size(expression)
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_EXPR_NODES):
            raise ValueError(f"disallowed syntax in constraint expression: {type(node).__name__}")
        if isinstance(node, ast.Call):
            if not (isinstance(node.func, ast.Name) and node.func.id in _ALLOWED_FUNCS):
                raise ValueError("only abs/min/max/sqrt may be called in constraint expressions")
            if node.keywords:
                raise ValueError("keyword arguments are not allowed in constraint expressions")
            lo, hi = _FUNC_ARITY[node.func.id]
            if not lo <= len(node.args) <= hi:
                want = "one argument" if lo == hi else f"at least {lo} arguments"
                raise ValueError(f"{node.func.id}() takes {want} in constraint expressions")
            if any(isinstance(a, ast.Starred) for a in node.args):
                raise ValueError("argument unpacking is not allowed in constraint expressions")
        if isinstance(node, ast.Constant) and (
            isinstance(node.value, bool) or not isinstance(node.value, int | float)
        ):
            raise ValueError("only numeric constants are allowed in constraint expressions")
        if isinstance(node, ast.Attribute):
            if not isinstance(node.value, ast.Name):
                raise ValueError("names must have the form analysis.output")
            names.add(f"{node.value.id}.{node.attr}")
    allowed_names = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)} | {
        id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and id(node) not in allowed_names:
            raise ValueError(f"bare name {node.id!r}: use analysis.output")
    return sorted(names)


def evaluate_expression(expression: str, outputs: dict[str, float]) -> float:
    """Evaluate a constraint expression with SI values for ``analysis.output`` names."""
    names = output_names(expression)
    missing = [n for n in names if n not in outputs]
    if missing:
        raise KeyError(f"missing analysis outputs: {missing}")
    tree = ast.parse(expression, mode="eval")  # size-checked by output_names

    def ev(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.Attribute):
            assert isinstance(n.value, ast.Name)
            return float(outputs[f"{n.value.id}.{n.attr}"])
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            match n.op:
                case ast.Add():
                    return a + b
                case ast.Sub():
                    return a - b
                case ast.Mult():
                    return a * b
                case ast.Div():
                    return a / b
                case ast.Pow():
                    r = a**b
                    if isinstance(r, complex):  # e.g. (-1) ** 0.5: outside the real domain
                        raise ValueError(f"{a!r} ** {b!r} is not a real number")
                    return r
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            return float(_ALLOWED_FUNCS[n.func.id](*(ev(a) for a in n.args)))
        raise ValueError(f"cannot evaluate {type(n).__name__}")

    return ev(tree)


class Constraint(AFModel):
    """An inequality constraint ``expression <comparator> bound`` on analysis outputs.

    The expression is evaluated with SI output values; ``bound`` fixes the expected unit.
    """

    expression: str
    """E.g. ``"stability.static_margin"`` or ``"performance.range - 1.2e6"``."""
    comparator: Literal["<=", ">="]
    bound: Quantity
    requirements: list[Id] = Field(default_factory=list)
    """Requirement ids this constraint verifies (traceability)."""
    description: str = ""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not output_names(self.expression):
            raise ValueError("constraint expression references no analysis output")
        return self

    def margin(self, outputs: dict[str, float]) -> float:
        """Signed margin, ≥ 0 when satisfied (in the bound's SI unit)."""
        v = evaluate_expression(self.expression, outputs)
        return self.bound.value - v if self.comparator == "<=" else v - self.bound.value


# =========================================================================================
# uncertainty
# =========================================================================================
class NormalDist(AFModel):
    kind: Literal["normal"] = "normal"
    mean: Quantity | None = None
    """Mean; None means the nominal model value."""
    std: Quantity

    def quantities(self) -> list[Quantity]:
        return [q for q in (self.mean, self.std) if q is not None]


class UniformDist(AFModel):
    kind: Literal["uniform"] = "uniform"
    low: Quantity
    high: Quantity

    def quantities(self) -> list[Quantity]:
        return [self.low, self.high]


class TriangularDist(AFModel):
    kind: Literal["triangular"] = "triangular"
    low: Quantity
    mode: Quantity
    high: Quantity

    def quantities(self) -> list[Quantity]:
        return [self.low, self.mode, self.high]


Distribution = Annotated[NormalDist | UniformDist | TriangularDist, Field(discriminator="kind")]


class UncertainParameter(AFModel):
    pointer: Annotated[str, StringConstraints(pattern=r"^(/[^/]+)+$")]
    """JSON pointer to a numeric model field, e.g. ``/geometry/wings/main_wing/sections/1/chord``."""
    distribution: Distribution
    description: str = ""


# =========================================================================================
# aircraft
# =========================================================================================
class Aircraft(AFModel):
    """The canonical aircraft model."""

    schema_version: Literal[1] = SCHEMA_VERSION
    meta: Meta
    requirements: dict[Id, Requirement] = Field(default_factory=dict)
    geometry: Geometry = Field(default_factory=Geometry)
    airfoils: dict[Id, Airfoil] = Field(default_factory=dict)
    propulsion: Propulsion = Field(default_factory=Propulsion)
    mass: MassProperties = Field(default_factory=MassProperties)
    structures: Structures = Field(default_factory=Structures)
    operating_conditions: dict[Id, OperatingCondition] = Field(default_factory=dict)
    control: Control = Field(default_factory=Control)
    constraints: dict[Id, Constraint] = Field(default_factory=dict)
    uncertainty: dict[Id, UncertainParameter] = Field(default_factory=dict)

    # --- cross-reference validation ---------------------------------------------------
    @model_validator(mode="after")
    def _references(self) -> Self:
        errs: list[str] = []
        controls: dict[str, str] = {}
        for wid, w in self.geometry.wings.items():
            for i, s in enumerate(w.sections):
                if s.airfoil not in self.airfoils:
                    errs.append(
                        f"/geometry/wings/{wid}/sections/{i}/airfoil: unknown {s.airfoil!r}"
                    )
            for cid in w.control_surfaces:
                if cid in controls:
                    errs.append(f"control surface id {cid!r} used on {controls[cid]!r} and {wid!r}")
                controls[cid] = wid
        p = self.propulsion
        for eid, e in p.engines.items():
            for t in getattr(e, "fuel_tanks", []):
                if t not in p.energy.fuel_tanks:
                    errs.append(f"/propulsion/engines/{eid}/fuel_tanks: unknown {t!r}")
            for b in getattr(e, "batteries", []):
                if b not in p.energy.batteries:
                    errs.append(f"/propulsion/engines/{eid}/batteries: unknown {b!r}")
        for bid, body in self.geometry.bodies.items():
            if body.engine is not None and body.engine not in p.engines:
                errs.append(f"/geometry/bodies/{bid}/engine: unknown {body.engine!r}")
        for rid, r in self.geometry.rotors.items():
            if r.powertrain is not None:
                eng = p.engines.get(r.powertrain)
                if eng is None:
                    errs.append(f"/geometry/rotors/{rid}/powertrain: unknown {r.powertrain!r}")
                elif isinstance(eng, Turbofan):
                    errs.append(
                        f"/geometry/rotors/{rid}/powertrain: a turbofan cannot drive a rotor"
                    )
            afs = [r.airfoil] + [st.airfoil for st in r.stations or []]
            for af in afs:
                if af is not None and af not in self.airfoils:
                    errs.append(f"/geometry/rotors/{rid}: unknown airfoil {af!r}")
        for bid, b in self.structures.wing_boxes.items():
            if b.wing not in self.geometry.wings:
                errs.append(f"/structures/wing_boxes/{bid}/wing: unknown {b.wing!r}")
            if b.material not in self.structures.materials:
                errs.append(f"/structures/wing_boxes/{bid}/material: unknown {b.material!r}")
        for oid, oc in self.operating_conditions.items():
            for cid in oc.deflections:
                if cid not in controls:
                    errs.append(f"/operating_conditions/{oid}/deflections: unknown control {cid!r}")
        for cid in self.control.actuators:
            if cid not in controls:
                errs.append(f"/control/actuators/{cid}: unknown control surface")
        for ch, members in self.control.channels.items():
            for m in members:
                if m.surface not in controls:
                    errs.append(f"/control/channels/{ch}: unknown control surface {m.surface!r}")
        for kid, c in self.constraints.items():
            for r in c.requirements:
                if r not in self.requirements:
                    errs.append(f"/constraints/{kid}/requirements: unknown requirement {r!r}")
        errs.extend(self._check_vehicle_class())
        if self.uncertainty:
            errs.extend(self._check_uncertainty())
        if errs:
            raise ValueError("invalid references:\n  " + "\n  ".join(errs))
        return self

    def _check_vehicle_class(self) -> list[str]:
        """Only checks that follow from the class definition itself."""
        vc = self.meta.vehicle_class
        wings = [w.role for w in self.geometry.wings.values()]
        rotors = list(self.geometry.rotors.values())
        roles = [r.role for r in rotors]
        need: list[tuple[bool, str]] = []
        if vc in ("fixed_wing", "glider", "lift_cruise_evtol"):
            need.append(("main_wing" in wings, "a wing with role 'main_wing'"))
        if vc == "rotorcraft":
            need.append(("main_rotor" in roles, "a rotor with role 'main_rotor'"))
        if vc == "multirotor":
            need.append((roles.count("lift_rotor") >= 2, "at least two 'lift_rotor' rotors"))
        if vc == "lift_cruise_evtol":
            need.append(("lift_rotor" in roles, "a rotor with role 'lift_rotor'"))
        if vc == "tiltrotor":
            need.append((any(r.tilt is not None for r in rotors), "a rotor with 'tilt'"))
        if vc == "lighter_than_air":
            need.append(
                (
                    any(b.lifting_gas for b in self.geometry.bodies.values()),
                    "a body with 'lifting_gas'",
                )
            )
        return [f"/meta/vehicle_class: {vc!r} requires {what}" for ok, what in need if not ok]

    def _check_uncertainty(self) -> list[str]:
        from aeroforge.model.introspect import resolve_pointer, unit_at

        data = self.model_dump(mode="json")
        errs: list[str] = []
        for uid, u in self.uncertainty.items():
            try:
                value = resolve_pointer(data, u.pointer)
            except KeyError:
                errs.append(f"/uncertainty/{uid}/pointer: {u.pointer!r} does not resolve")
                continue
            if isinstance(value, bool) or not isinstance(value, int | float):
                errs.append(f"/uncertainty/{uid}/pointer: {u.pointer!r} is not numeric")
                continue
            unit = unit_at(u.pointer, data)
            if unit is None:
                errs.append(f"/uncertainty/{uid}/pointer: no unit metadata at {u.pointer!r}")
                continue
            from aeroforge.model.quantity import parse_unit_expression

            dim = parse_unit_expression(unit)[1]
            for q in u.distribution.quantities():
                if q.dim != dim:
                    errs.append(
                        f"/uncertainty/{uid}: distribution unit {q.unit!r} does not match "
                        f"field unit {unit!r}"
                    )
        return errs

    # --- serialisation -------------------------------------------------------------
    def to_canonical_dict(self) -> dict[str, Any]:
        """JSON-compatible dict in SI (input of :func:`aeroforge.model.canonical_json`)."""
        return self.model_dump(mode="json")


__all__ = [
    "IN_PLANE_REL_TOL",
    "SCHEMA_VERSION",
    "Actuator",
    "Aircraft",
    "Airfoil",
    "Autopilot",
    "Battery",
    "BladeStation",
    "Body",
    "BodyStation",
    "ChannelMember",
    "Constraint",
    "Control",
    "ControlSurface",
    "ElectricMotor",
    "EnergySystem",
    "FuelTank",
    "GearContact",
    "Geometry",
    "Id",
    "InertiaTensor",
    "LiftingGas",
    "MassItem",
    "MassProperties",
    "Material",
    "Meta",
    "ModelWarning",
    "NormalDist",
    "OperatingCondition",
    "PistonEngine",
    "Propulsion",
    "ReferenceFormat",
    "ReferenceGeometry",
    "ReferenceTransform",
    "ReferenceValues",
    "Requirement",
    "Rotor",
    "RotorTilt",
    "SourceRef",
    "Structures",
    "TriangularDist",
    "Turbofan",
    "Turboshaft",
    "UncertainParameter",
    "UniformDist",
    "VehicleClass",
    "Wing",
    "WingBox",
    "WingSection",
    "evaluate_expression",
    "output_names",
]
