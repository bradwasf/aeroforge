# Validation report: `aeroforge.analyses.multirotor` (M3 quadcopter scope)

Implementer's report. Nobody else has reviewed it yet. Under AGENTS.md, "numerically verified"
and "benchmark validated" need a reviewer other than the implementer, so every module here is
**implemented** until that review happens. Where a check passed, the class it would support
after review is given as a *candidate*.

Reference vehicle: Bitcraze Crazyflie 2.0 nano quadcopter
(`aeroforge.analyses.multirotor.crazyflie2`). Every value used, with its source, page and table,
is in `python/aeroforge/analyses/multirotor/crazyflie2_source_data.json` and `SOURCES.md`.

## 0. Pre-registration (written and committed before any check below was run)

The tolerances in this section were fixed in this commit, before the analyses and the
validation script existed. Each comes from an uncertainty budget stated beside it, not from a
computed result. None may be loosened after a run. A failure is reported as a failure, with its
cause, and the parameters are **not** tuned to remove it.

### 0.1 Model build (calibration) versus validation data

The model is built from one set of sources and checked against **other** sources:

| Role | Quantity | Source |
|---|---|---|
| build | mass 28.0 g, inertia tensor, installed thrust(cmd), ω(cmd), torque(thrust), motor transfer function, rotor-drag coefficients | Förster 2015 (ETH) [FOERSTER2015] |
| build | arm length 0.046 m, motor layout and spin directions (mixer), attitude/rate PID gains, saturation capping | Bitcraze crazyflie-firmware (GPL-3.0) [BITCRAZE-FW] |
| build | propeller true diameter 1.85 in, blade count, chord and twist stations | UIUC Propeller Database Vol. 2 [UIUC-PROPDB] |
| build | battery 240 mAh, nominal 3.7 V | Bitcraze datasheets [BITCRAZE-DS] |
| validation | total thrust, average RPM, supply voltage and current vs PWM (2015 table) | Bitcraze firmware docs `pwm-to-thrust.md` [BITCRAZE-FW] |
| validation | isolated-propeller static C_T, C_P vs RPM (tractor specimens 1 and 2) | UIUC Vol. 2 [UIUC-PROPDB] |
| validation | "approximate throttle needed when in perfect hover" `PID_VEL_THRUST_BASE` = 36000 | Bitcraze firmware [BITCRAZE-FW] |
| validation | flight time with stock battery, 7 min | Crazyflie 2.0 datasheet [BITCRAZE-DS] |

### 0.2 Analytic and numerical checks (verification)

| ID | Check | Tolerance | Basis |
|---|---|---|---|
| A1 | Figure of merit from the map equals `C_T^{3/2}/(√2 C_P)` (rotorcraft coefficients) and `√(2/π) C_T^{3/2}/C_P` (propeller coefficients), the same number | 1e-12 rel. | two algebraic forms of one quantity; rounding only |
| A2 | Hover solve: `n_rotors · T(Ω*) = m g` | 1e-10 rel. | root finder run to xtol 1e-13 rel. on Ω |
| A3 | Edgewise/axial induced-velocity iteration against closed forms: `V_n = 0` → `v² = (−V_t² + √(V_t⁴ + 4v_h⁴))/2`; `V_t = 0` → `v = −V_n/2 + √(V_n²/4 + v_h²)`; `V = 0` → `v_h` | 1e-12 rel. | monotone scalar root, Newton to rounding |
| A4 | Forward-flight trim: force residual; power at `V → 0` equals the measured static (hover) power | residual ≤ 1e-9 · m g; 1e-9 rel. | Newton on two equations to rounding |
| A5 | Allocation: rank 4; `B B⁺ = I`; X-mixer closed form `t_i = T/4 ± L/(4 l) ± M/(4 l) ± N/(4 c_τ)`; firmware capping preserves the three moments exactly; LP per-axis moment bound at hover thrust equals the closed form `4 l min(T_max − t_h, t_h − T_min)` | 1e-12; 1e-12; 1e-12; 1e-12 abs. on moments (N·m, values ~1e-3); 1e-9 rel. | linear algebra on a 4×4 matrix; LP (HiGHS) feasibility tolerance 1e-9 |
| A6 | 6-DOF hover trim: total thrust = weight; trim command = analytic inverse of the thrust map; level attitude | 1e-9 rel.; 1e-6 rel.; 1e-9 rad | trim solver tolerance (residual ≤ 1e-10) |
| A7 | Open-loop differential-command step (roll pair, 1 % of hover command) from trim: roll rate `p(t)` against the analytic linear response through the first-order motor lag, `ṗ = (J⁻¹ ΔM)_x` | max abs. difference ≤ 2 % of max \|p\| over 0.2 s | linearisation of the quadratic thrust map over ±1 % command (≈ 1 % in ΔT) plus higher-order kinematics; RK4 error ≪ 1e-4 at dt = 1 ms |
| A8 | Closed-loop roll-attitude step (2°, firmware PID gains, 500 Hz): nonlinear 6-DOF with the controller stepped at 500 Hz against the linearised closed loop (python-control, ZOH) | max abs. difference in φ ≤ 5 % of the step | linearisation of the thrust map and kinematics over a 2° excursion; both use the same ZOH and controller equations |

### 0.3 Validation against measured data

Status words: **pass** or **fail** at the pre-registered tolerance; "candidate" class as defined
above.

| ID | Check | Tolerance | Uncertainty budget (why this tolerance) |
|---|---|---|---|
| B1 | Installed thrust per rotor vs rotor speed. Model: Förster eqs. 3.3 + 3.4 (thrust and ω vs command), evaluated at the Bitcraze table's average RPM. Data: Bitcraze 2015 table, total thrust / 4. Rows with total thrust ≥ 10 g and RPM inside Förster's measured ω range. | \|ΔT\|/T_data ≤ 20 % for every row | different vehicles (motor and propeller unit-to-unit variation), different fixtures (load cell vs scale; Förster reports fixture/ground-effect sensitivity, p. 27), RPM method (laser tachometer on one rotor vs optical sensors averaged), unknown test densities (≈ ±4 %), fits rather than raw points on the model side |
| B2 | Isolated propeller (UIUC tractor specimens 1 and 2) vs installed (Förster): thrust per rotor and shaft power at the UIUC RPMs inside Förster's ω range, UIUC coefficients evaluated at ISA sea-level density | thrust ≤ 25 %; power ≤ 35 % | informational check of the installation effect (motor body and arm under the propeller, different motor, different rig), plus the B1 budget; power has the larger budget because torque on small rigs is noisier (Förster p. 25) |
| B3 | Hover rotor speed: hover analysis (Förster installed map, m = 28.0 g, ISA sea level) vs the Bitcraze table's RPM interpolated (linearly in thrust) at total thrust = 28.0 g | ≤ 10 % | B1 budget in rotor speed (thrust ∝ Ω², so 20 % in thrust ≈ 10 % in Ω) |
| B4 | Hover command: 6-DOF trim command (16-bit units) vs firmware `PID_VEL_THRUST_BASE` = 36000 | ≤ 10 % | the firmware value is labelled "approximate", is for the Crazyflie 2.x family at the firmware's current mass constant (29 g), and newer firmware compensates battery voltage |
| B5 | Hover endurance: endurance analysis (240 mAh × 3.7 V, usable fraction 1.0, electrical power from hover shaft power / η + avionics power; η and avionics power derived from the Bitcraze table and Förster, §2) vs datasheet "flight time with stock battery: 7 minutes" | ≤ 25 % | the datasheet figure is rounded to whole minutes and its flight profile is not stated (±7 %); capacity 240 vs 250 mAh (Bitcraze corrected it later, 4 %); mass 27 vs 28 g (P ∝ m^{3/2}: 5.5 %); usable energy of a 1-cell LiPo above the firmware cut-off is unknown (assumption 1.0; ≈ 10 %) |
| B6 | Motor dynamics: DC gain of Förster's transfer function H2(z) vs the slope dT/dcmd of the thrust map at the sinusoid offset B = 30000 | ≤ 10 % | two independently identified Förster results; the frequency-response fit has large scatter (Förster p. 35) |
| B7 | Forward flight | — | no measured forward-flight power or trim data were found for this vehicle; not validated |
| B8 | Closed-loop step response | — | no published step response was found for this vehicle with a known controller; not validated |
