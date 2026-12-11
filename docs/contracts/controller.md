# Contract: controller (v1) — `"schema": "aeroforge.controller/1"`

Producer: `aeroforge.control` (autopilot workflows, user-written specs). Consumer: the Rust
6-DOF simulator (`aeroforge-sim`), which executes the controller in the loop.
**Reference implementation:** `aeroforge.control.contract.ControllerExecutor` (PID algorithm in
`aeroforge.control.pid.DiscretePID`). Rust parity tests compare against it. Everything an
implementation needs is written here; the items marked (A1)…(A11) resolve the ambiguities listed
in validation/reports/control-verification.md §9.

JSON, SI units, radians. Educational civilian flight control only.

## Document
```jsonc
{
  "schema": "aeroforge.controller/1",
  "name": "altitude_hold",                    // free text
  "base_ts": 0.02,                            // s, executor step; every block ts = n * base_ts
  "blocks": [ /* executed in this order at every step */ ],
  "provenance": { "generator": "...", "note": "..." }   // optional, free form
}
```

## Channels
| Kind | Names | Read | Write |
|---|---|---|---|
| Telemetry (simulator outputs) | `V` m/s, `alpha`, `beta`, `phi`, `theta`, `psi`, `gamma` rad, `p`, `q`, `r` rad/s, `h` m (geometric), `pN`, `pE` m, `u`, `v`, `w` m/s, `nz` – | yes | no |
| Actuator commands | `elevator`, `aileron`, `rudder`, `flap` rad (signs per docs/conventions.md), `throttle` 0..1 | yes (see "Reading a channel") | yes |
| Scenario commands | `cmd_<name>` (e.g. `cmd_h`, `cmd_theta`, `cmd_psi`), units of the commanded quantity | yes | no |
| Internal signals | `sig_<name>` (e.g. `sig_theta_cmd`) | yes, only after an earlier block in the list wrote it | yes |

Telemetry not defined in docs/conventions.md (A10):
- `gamma`: flight-path angle of the velocity relative to the NED frame (inertial for flat Earth),
  `gamma = atan2(-v_D, sqrt(v_N^2 + v_E^2))` rad, positive when climbing.
- `nz`: normal load factor `nz = -f_z / g0`, where `f_z` is the body-z (FRD, down) component of
  the specific force (non-gravitational acceleration) at the CG and `g0 = 9.80665 m/s^2`.
  `nz = 1` in steady level flight; positive when lift pulls the aircraft up.

Rules (checked by `validate`, `ValueError` otherwise):
- every channel is written by at most one block;
- a block may only read a `sig_*` written by an **earlier** block, so there are no algebraic loops;
- block ids match `[a-z][a-z0-9_]*` and are unique;
- `ts / base_ts` is an integer to relative tolerance 1e-9, and every `ts` is finite;
- `derivative.source = "rate"` requires `rate_channel`;
- `engage_from` is a readable channel;
- `wrap_error = true` with `derivative.source = "error"` and `kd != 0` is **rejected** (A6). A
  wrapped error jumps by 2π, which would kick the output by `2π kd/(tf + h)`. Use derivative
  on `measurement` or `rate` for wrapped (heading) loops.

## Defaults (A2)
A field may be omitted, or (for objects) set to `null`; both mean the default.

| Field | Default |
|---|---|
| `gains.kp`, `gains.ki`, `gains.kd` | 0 (`gains` object itself is required) |
| `derivative` | `{"source": "error", "tf": 0}` |
| `derivative.source` (object given without it) | `"error"` |
| `derivative.tf` | 0 (unfiltered backward difference) |
| `anti_windup` | `{"method": "none"}`; `kt` default 0 (`back_calculation` with `kt = 0` equals `none`) |
| `anti_windup.method` (object given without it) | `"none"` |
| `output_bias` | 0 |
| `limits` | unbounded; `limits.min` / `limits.max` individually `null` or absent = −∞ / +∞ |
| `wrap_error` | `false` |
| `engage_from` | the block's own `output` |
| `schedule.interpolation` | `"linear"` |
| state-space `x0` | zeros; input/output `offset` 0; output `min`/`max` −∞/+∞ |

The Python class `PIDGains` has its own constructor defaults (e.g. `anti_windup =
"back_calculation"`, `kt = 0`), which behave identically. The JSON defaults above are normative.

## Block `"type": "pid"`
```jsonc
{
  "type": "pid", "id": "pitch_hold",
  "measured": "theta",
  "reference": { "channel": "sig_theta_cmd" }          // or { "constant": 0.05 }
            // or { "schedule": { "t": [0, 5, 10], "value": [0, 0.05, 0.05],
            //                    "interpolation": "linear" | "hold" } }   // t in s, strictly increasing
  "gains": { "kp": -2.1, "ki": -0.4, "kd": -0.22 },
  "derivative": { "source": "error" | "measurement" | "rate", "tf": 0.05, "rate_channel": "q" },
  "ts": 0.02,
  "output": "elevator",
  "output_bias": 0.0,                                  // trim value of the output
  "limits": { "min": -0.35, "max": 0.35 },             // null = unbounded
  "anti_windup": { "method": "back_calculation" | "conditional" | "none", "kt": 2.0 },
  "wrap_error": false,                                 // wrap r - y to (-pi, pi] (heading)
  "engage_from": "theta"                               // optional, see Engagement
}
```
**Initial state (A1)**: `I = 0`, `D_prev = 0`, `x_prev` unset; the last output is undefined
until the block first runs or is engaged.

Per update, with `h = ts`, in IEEE-754 binary64 and **exactly this order and association**
(see Arithmetic):
```
e  = r - y;            if wrap_error: e = wrap(e)
P  = kp * e
D  = (ad * D_prev) + (bd * (x - x_prev))     ad = tf / (tf + h), bd = kd / (tf + h)
                                             x = e (source "error") or x = -y ("measurement")
                                             first update after construction/engagement: x_prev = x
D  = (-kd) * m                               source "rate", m = rate_channel; tf is ignored (A10)
v  = ((output_bias + P) + I) + D
u  = min(max(v, min), max)                   -> written to "output"  (clamp semantics below)
di = (ki * h) * e
I <- I + (di + ((kt * h) * (u - v)))         back_calculation
I <- I + di   unless (v > max and di > 0) or (v < min and di < 0)     conditional
I <- I + di                                  none
then D_prev <- D, x_prev <- x                (error / measurement sources)
```
**Clamp semantics (A5).** `max(a, b)` means `b if b > a else a` and `min(a, b)` means
`b if b < a else a`, i.e. `u = (max if max < w else w)` with `w = (min if min > v else v)`.
On a tie the first argument is kept, so `min(max(-0.0, 0.0), 1.0)` is `-0.0`. IEEE 754-2019
`maximum`/`minimum` and Rust `f64::max`/`f64::min` may treat signed zeros and NaN differently;
an implementation must use these comparisons for bitwise parity. (NaN cannot reach a clamp: see
Faults.) The same rule applies to state-space output limits and to the engagement start value.

Conditional integration uses **strict** comparisons (A11): at `v == max` the integrator
still integrates. `wrap(e)` is the IEEE-754 `remainder(e, 2π)`, with `2π` the binary64 value
`6.283185307179586` (`2 * math.pi`, exact doubling). It returns a value in `[-π, π]`, and an
exact `-π` result is replaced by `+π`. The remainder is exact; in Rust use `libm::remainder`.
Gains carry the sign needed by the actuator convention (e.g. a nose-up attitude error needs
negative elevator, so pitch gains are negative).

### Schedules (A7)
Schedules are evaluated at `t = k * base_ts` (one binary64 product, `k` the executor step
count). With `t_0 < … < t_N`:
- If `t <= t_0`, the value is `value[0]`; if `t >= t_N`, it is `value[N]` (clamped; no
  extrapolation).
- Otherwise `i` is the largest index with `t_i <= t`.
  - `hold`: `value[i]`. A breakpoint takes the **new** segment's value.
  - `linear`: `((value[i+1] - value[i]) / (t[i+1] - t[i])) * (t - t[i]) + value[i]`.

## Block `"type": "state_space"`
```jsonc
{
  "type": "state_space", "id": "yaw_damper", "ts": 0.02,
  "A": [[0.98]], "B": [[0.0198]], "C": [[-0.27]], "D": [[0.27]],   // discrete, row-major
  "inputs":  [ { "channel": "r", "offset": 0.0 } ],
  "outputs": [ { "channel": "rudder", "offset": 0.0, "min": -0.4, "max": 0.4 } ],
  "x0": [0.0]                                                      // optional, default zeros
}
```
Per update: `w_k = channel_k - offset_k`, `y = C x + D w`, `x <- A x + B w` (all from the
pre-update `x`), `output_i = min(max(y_i + offset_i, min_i), max_i)`. Each row is one
left-to-right sum `((C_i0 x_0 + C_i1 x_1) + …) + D_i0 w_0 + …`. The accumulator starts at the
first product, not at 0.0; an empty row is 0.0. No anti-windup and no engagement apply to
state-space blocks (A8): they start from `x0`.

## Arithmetic and reproducibility (A5)
All quantities are IEEE-754 binary64 with round-to-nearest. Each `*`, `/`, `+`, `-` written
above is one correctly rounded operation, evaluated in the order and association shown. There
is no fused multiply-add: Rust must not use `mul_add`, and the compiler must not contract.
`ad`, `bd`, `ki * h` and `kt * h` are computed as written (re-computing them every step or once
gives the same bits). An implementation that follows this reproduces the reference **bit for
bit**, and Rust parity tests require bitwise equality of every written channel. If a platform
cannot guarantee it, the minimum acceptance criterion is
`|Δ| <= 1e-12 * max(1, |value|)` per sample over at least 10⁴ steps, and the deviation must be
documented. That bound is the verifier's measured cross-implementation agreement (≤ 2.1e-15)
with three orders of margin.

## Execution
At executor step `k` (time `k * base_ts`) blocks run in list order. A block with
`ts = n * base_ts` updates when `k mod n == 0` and otherwise holds its last outputs. The phase is
global (it counts from `k = 0`), not relative to engagement. Values written in the step are
visible to later blocks in the same step. A missing input channel is an error (Python:
`ValueError`).

### Reading a channel (A3)
When a block reads channel `c`, it gets the first available of:
1. the value written to `c` earlier in this step;
2. the controller's own last value of `c`, written in an earlier step or set at engagement;
3. the value the simulator supplied this step.

A block reading an actuator that a *later* block (or a multi-rate block that did not update this
step) writes therefore sees the controller's previous command. It does not see the simulator's
possibly rate-limited actuator state. A controller that needs the actuator state must read a
telemetry channel that reports it.

### Timing (A4)
- Telemetry is sampled at `t_k = k * base_ts`, before the commands computed in step `k` are
  applied.
- The commands are held constant (zero-order hold) on `[t_k, t_{k+1})`. Computational delay is
  zero.
- The simulator's integration grid must contain every `t_k`. Actuator dynamics, rate limits and
  sensor models belong to the simulator: they act on the commanded value and are not part of
  this contract.

### Engagement (bumpless transfer)
`engage(signals)` may be called before any step or at any later step `k`. It does not change
`k` or the multi-rate phase. Each PID block whose start source is present in `signals`
(the argument of `engage`; a value set by a block engaged earlier in the same call does **not**
count) initialises its integrator so that its first output equals the start value
`signals[source]`. The source is `engage_from` if given (e.g. an altitude loop writing
`sig_theta_cmd` starts from the current `theta`), else the block's own output channel (an
actuator starts from its current command). Every other read at engagement (reference,
measurement, rate) follows the read rule (A3): a value set earlier in this call, then the
controller's own last value, then `signals`. An inner loop engaged at `k > 0` while its outer
loop is not engaged therefore reads the outer loop's last `sig_*` output.

The start value is first clamped to `[min, max]`, giving `u0` (A8). Then `D_prev = 0`, `x_prev`
is unset, `D` is evaluated at the current inputs (0 for error/measurement sources), and
`I = ((u0 - output_bias) - P) - D`. The block's last output becomes `u0`, which later blocks
see. Blocks are engaged in list order, so inner loops see the engaged value of outer `sig_*`
outputs. Blocks whose start source is absent are not engaged and keep their state.

### Faults: non-finite or missing input, internal overflow (A9)
Before step `k` (and before engagement), every channel the controller reads is checked. That
means:
- measured, reference and rate channels;
- state-space inputs;
- the engagement start source of every PID block, which is `engage_from` if given, else the
  block's own `output` channel (round-3 nit R3-N1).

The start sources are checked at **every** `step`, not only at engagement. A non-finite actuator
report in `signals` (a block's own output channel) therefore fails a step that does not
otherwise read it. A value that is NaN or ±∞ makes the call fail: Python raises `ValueError`,
Rust returns `Err`. Channels in none of these sets are not checked.

A value produced **inside** the controller is checked too. After each block update (and each
PID engagement), every value the block writes and every state it keeps must be finite: PID `I`,
`D_prev`, `x_prev` (if set), `v` and `u`; state-space `x`. An overflow (for example
`kp * e` beyond 1.8e308, or an integrator driven to −∞ by back-calculation while `u` is
clamped) makes the call fail in the same way. A missing channel found part-way through a step is
also a fault.

On every fault the executor state is left **unchanged**, including `k`, integrators, filter
states and held outputs of blocks that ran earlier in the same call. The simulator must treat
this as a fault: stop the run, or retry the same step with finite telemetry.

## Linear equivalent
`controller_statespace(spec)` (single-rate specs only) returns the discrete linear map from the
channels read (with `ref_<id>` for constant/schedule references) to the channels written,
ignoring limits, error wrapping and biases/offsets. It is exact while no output saturates and
angles stay inside the wrap interval; closed-loop analysis and the executor parity test use it.
`aeroforge.control.analysis.analyse` flags outputs whose trim (`output_bias` / `offset`) sits
at or near a limit, because the linear equivalent does not describe such a controller
(docs/modules/control.md §2).
