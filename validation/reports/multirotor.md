# Validation report: `aeroforge.analyses.multirotor` (M3 quadcopter scope)

Implementer's report. PR #75 was reviewed by a reviewer other than the implementer before it
was merged, but that review is not recorded in the repository: there is no verification report,
and the PR carries no review comments. Its findings F1–F5 and their fixes are recorded only by
the implementer, in PR #75 ("Review fixes") and here (§1.2: the B1 cut and the B5 caveat; §1.4:
the inertia reading). Under CONTRIBUTING.md ("Status claims"), "numerically verified" and
"benchmark validated" need a review by someone other than the implementer; with no
independent verification record, every module here stays **implemented**. Where a check passed,
the class it would support after a recorded independent verification is given as a *candidate*.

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

## 1. Results (first run after the pre-registration)

Produced by `uv run python validation/scripts/multirotor_crazyflie2.py`, which writes
`validation/results/multirotor-crazyflie2.json`. The A checks are also in
`tests/test_multirotor_analyses.py` and `tests/test_multirotor_simulation.py` at the same
tolerances.

### 1.1 Verification

| ID | Result | Tolerance | Status |
|---|---|---|---|
| A1 | 4.4e-16 | 1e-12 | pass |
| A2 | 1.3e-14 | 1e-10 | pass |
| A3 | 4.9e-15 | 1e-12 | pass |
| A4 | trim residual 4.5e-13 m g; power at V = 0 vs hover 1.1e-16 | 1e-9; 1e-9 | pass |
| A5 | rank 4; ‖BB⁺ − I‖ 1.0e-15; closed form 2.6e-13 rel.; moments kept by the cap to 4.8e-18 N·m; LP bound 0 rel. | 1e-12 each; 1e-9 | pass |
| A5f (additional) | attainable-set volume vs the zonotope formula Σ\|det\| over column triples: 2.2e-16 | 1e-10, fixed in the test before its first run; not part of the pre-registration | pass |
| A6 | thrust vs weight 0; trim command vs analytic inverse **1.34e-7**; attitude 0 | 1e-9; 1e-6; 1e-9 rad | pass (see note) |
| A7 | 9.1e-6 of max\|p\| (first run, old inertia reading: 3.8e-6; §1.4) | 2 % | pass |
| A8 | 1.6e-5 of the step (first run, old inertia reading: 5.4e-6; §1.4) | 5 % | pass |

**Note on A6, a failed first run.** On its first run A6 failed: the trim command was 1.35e-6
from the analytic inverse, against a tolerance of 1e-6. The cause is the discretisation, not
the trim solver. The 6-DOF thrust table interpolates the quadratic thrust map linearly on a
command grid, with error ≤ a₂h²/8. With the original 250-count grid that is 2.4e-6 of the
hover thrust. The pre-registered basis ("trim solver tolerance") left this term out. The grid
was refined to 50 counts, an error of 9.7e-8. This makes the table represent the published map
more faithfully. It is not a fit to any data, and the tolerance did not change.

**A8 method detail.** The linearised loop is discretised by an exact zero-order hold
(`scipy.linalg.expm` of the augmented matrix). `tests/test_multirotor_simulation.py` checks
that this equals `control.c2d(…, "zoh")` from python-control, the tool the pre-registration
names, to 1e-12.

Closed-loop roll step (2°, stock firmware gains, true states):
- φ reaches 90 % at 0.30 s and peaks at 2.12° (6 % overshoot);
- φ is 2.11° at 1 s, with the integrator still settling;
- motor commands stay between 35 770 and 38 785, so no saturation.

There are no data to compare against (B8).

### 1.2 Validation against measured data

| ID | Model | Data | Result | Tolerance | Status |
|---|---|---|---|---|---|
| B1 | Förster thrust at the table's rpm | Bitcraze 2015 table, thrust/4, 12 rows | max \|Δ\| **21.2 %** | 20 % | **fail** |
| B2 thrust | Förster installed | UIUC isolated, specimens 1 and 2 (32 rpm points) | max \|Δ\| **28.7 %** | 25 % | **fail** (informational check) |
| B2 power | Förster installed | UIUC isolated | max \|Δ\| 33.7 % | 35 % | pass (informational check) |
| B3 | hover rpm 18 148 | 16 995 (table at 28.0 g) | 6.8 % | 10 % | pass |
| B4 | 6-DOF trim command 37 278 | firmware 36 000 | 3.6 % | 10 % | pass |
| B5 | endurance 420.2 s | datasheet 7 min | 0.05 % | 25 % | pass (see the caveat below) |
| B6 | H2(z) DC gain 2.375e-6 N/count | map slope at B = 30000, 2.311e-6 | 2.8 % | 10 % | pass |
| B7 | forward flight | none | — | — | not validated |
| B8 | step response | none | — | — | not validated |

**B1 and B2 failures (reported as failures, nothing tuned).**
- *The deviation is systematic.* It grows with rotor speed, and its sign is the same against
  both independent sources.
- *B1, Förster vs the Bitcraze table:*
  - at 10.9k and 12.3k rpm: +1.6 % and −0.3 %;
  - near hover, 17.2k–18.2k rpm: −11 % to −14 %;
  - at the highest two rows, 22.6k and 23.9k rpm: −20.3 % and −21.2 %. These two rows exceed
    the tolerance; the other 10 of 12 pass.
- *B2, UIUC isolated vs Förster:* UIUC thrust is within ±16 % up to about 14k rpm, then rises
  to +29 % at 20k rpm. Power is within 14 % above 8k rpm and within 6 % above 13.9k rpm. The largest
  power deviations (up to −34 %) are at the lowest speeds, where the torque readings are
  smallest.
- *Interpretation (unverified):* at a given rotor speed, Förster's installed thrust above
  about 15k rpm is 15–25 % below the two other measurements. This could be either:
  - a lower installed thrust per Ω² (the motor body and arm under the propeller);
  - or high rotor-speed readings in Förster's tachometer series.

  The available data cannot separate the two.
- *Effect on the analyses:* the hover rpm (B3) and the hover command (B4) are within tolerance.
  Thrust at high command, and therefore the thrust limit `thrust_max` used by the allocation
  node, may be underestimated by up to about 20 %.

**B1's "≥ 10 g" cut (added in review; §0 is unchanged).** The pre-registration (commit 8b5269f)
records no reason for excluding rows below 10 g total thrust, and none was found elsewhere. Three
table rows inside Förster's ω range fall below it. The validation script now evaluates them for
information, without counting them: 1.6 g at 4485 rpm, −26.1 %; 4.8 g, +11.8 %; 7.9 g, +5.3 %.
Only the 1.6 g row would exceed 20 %. Including it would not change the outcome, because B1
already fails.

**B5 caveat: this is not an independent check of the shaft-power chain.**
- η and the avionics power are derived from the Bitcraze table's electrical power at the hover
  thrust (pre-registration §0.3).
- So `P_el = P_shaft/η + P_av` reduces algebraically to the table's measured `V·I`, interpolated
  at 28.0 g. The Förster shaft power cancels.
- What B5 does check: 240 mAh × 3.7 V divided by the measured electrical power in hover agrees
  with the datasheet flight time.
- The 0.05 % agreement is partly luck, given the ±25 % budget (rounded 7 min, 240 vs 250 mAh,
  27 vs 28 g, usable fraction 1.0 assumed).

### 1.3 Candidate status (pending a recorded independent verification; everything is **implemented** until then)

| Item | Candidate class | Basis |
|---|---|---|
| `rotor_map`, `hover` (momentum theory + measured map) | numerically verified | A1, A2. Hover rpm consistent with independent data (B3), but the underlying installed map fails B1 above 22k rpm |
| `endurance` | numerically verified | arithmetic; B5 passes, but it checks the battery energy against measured electrical power only (caveat above) |
| `forward_flight` | numerically verified | A3, A4; no data (B7) |
| `allocation` | numerically verified | A5 |
| 6-DOF reference model and firmware-PID loop | numerically verified | A6–A8; B4 and B6 pass; no step-response data (B8) |
| Crazyflie installed thrust map (Förster eq. 3.3/3.4) as a predictor of thrust vs rpm | — (fails B1) | B1, B2 |

Nothing here is claimed as benchmark validated.

### 1.4 Review fixes (2026-12-12): inertia reading

The pre-merge review of PR #75 (finding F1; not recorded in the repository, see the header) found
that Förster's eq. 2.18 had been misread. Both findings were
confirmed by re-running his App. C.1.4 solve from his printed inputs
(`validation/scripts/foerster_inertia_solve.py`), which reproduces eq. 2.18 to every printed digit.
- **Sign.** Eq. 2.1 defines the printed matrix as the inertia tensor (off-diagonals `−I_ij`).
  The solve gives the products `∫xy, ∫yz, ∫xz dm` = −0.830806, −1.800197, −0.718277 ×10⁻⁶ kg·m²
  in Förster's frame, the negatives of the printed entries. They had been taken as printed.
- **Axes.** Förster's x is the pitch axis and his y the roll axis (Fig. 2.4, p. 8). They had
  been taken as the firmware's x forward, y left.
- **Assumption (labelled):** Förster's +y points forward. The thesis does not say which end
  of the roll axis is the nose. The opposite choice flips the signs of `Ixz` and `Iyz`.
- **Inconsistency in the source:** App. C.1.7 uses the xy-axis direction (−1, 1, 0), and
  App. C.1.4 uses (1, 1, 0)/√2. With (−1, 1, 0), `Ixy` changes sign (test
  `test_c17_axis_direction_flips_only_ixy`). AeroForge follows App. C.1.4.

Inertia in body FRD axes as given to the dynamics core (×10⁻⁶ kg·m², products `∫xy dm`):

| | Ixx | Iyy | Izz | Ixy | Ixz | Iyz |
|---|---|---|---|---|---|---|
| before (first run) | 16.571710 | 16.655602 | 29.261652 | −0.830806 | −0.718277 | +1.800197 |
| after | 16.655602 | 16.571710 | 29.261652 | −0.830806 | +1.800197 | +0.718277 |

Angular-acceleration response to a unit moment, `J⁻¹ e_j`. The entries are off-axis components
divided by the on-axis one. The values are in the `inertia` section of the results file, which is
informational and has no tolerance:

| | roll→pitch | roll→yaw | pitch→roll | pitch→yaw | yaw→roll | yaw→pitch |
|---|---|---|---|---|---|---|
| before | −0.053 | −0.028 | −0.053 | +0.063 | −0.049 | +0.110 |
| after | −0.048 | +0.060 | −0.048 | +0.022 | +0.106 | +0.038 |

- The on-axis responses change by less than 0.2 %: roll +0.002 %, pitch −0.11 %, yaw −0.05 %.
- The roll→yaw and yaw→roll couplings change sign and roughly double.
- The pitch→yaw and yaw→pitch couplings shrink by about two-thirds.

**Re-run of every check** (script output `validation/results/multirotor-crazyflie2.json`,
regenerated from code):
- A7 and A8 still pass. A7 is 9.1e-6 against 2 %, and A8 is 1.6e-5 against 5 %. Both compare
  the model with its own linearisation, so they are insensitive to the inertia values.
- The closed-loop roll step is unchanged to 3 significant figures: peak 2.12°, 2.11° at 1 s.
- A1–A6 and B1–B6 are identical to the first run, because no B check uses the inertia.
- The results file now also records:
  - the B5 caveat (§1.2);
  - B1's excluded sub-10 g rows (§1.2), for information only.
