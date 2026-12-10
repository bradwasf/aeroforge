# Contract: controller (v1) — `"schema": "aeroforge.controller/1"`

Producer: `aeroforge.control` (autopilot workflows, user-written specs). Consumer: the Rust
6-DOF simulator (`aeroforge-sim`), which executes the controller in the loop.
**Reference implementation:** `aeroforge.control.contract.ControllerExecutor` (PID algorithm in
`aeroforge.control.pid.DiscretePID`). Rust parity tests compare against it; any behaviour not
written here is defined by that code.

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
| Actuator commands | `elevator`, `aileron`, `rudder`, `flap` rad (signs per docs/conventions.md), `throttle` 0..1 | yes (current command) | yes |
| Scenario commands | `cmd_<name>` (e.g. `cmd_h`, `cmd_theta`, `cmd_psi`), units of the commanded quantity | yes | no |
| Internal signals | `sig_<name>` (e.g. `sig_theta_cmd`) | yes, only after an earlier block in the list wrote it | yes |

Rules (checked by `validate`): every channel is written by at most one block; a block may only
read a `sig_*` written by an **earlier** block (no algebraic loops); block ids match
`[a-z][a-z0-9_]*` and are unique; `ts / base_ts` is an integer (relative tolerance 1e-9).
Telemetry is sampled at the start of the step, before the actuator commands computed in the
step are applied (zero-order hold over the step).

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
Per update (`h = ts`, `e = r - y`, optionally wrapped):
```
P = kp e
D = ad D_prev + bd (x - x_prev),  ad = tf/(tf+h), bd = kd/(tf+h)     x = e (error) or -y (measurement)
D = -kd m                                                            source "rate": m = rate_channel
v = output_bias + P + I + D
u = clip(v, min, max)                        -> written to "output"
I <- I + ki h e + kt h (u - v)               back_calculation
I <- I + ki h e   unless (v > max and ki e > 0) or (v < min and ki e < 0)    conditional
I <- I + ki h e                              none
```
On the first update after construction or engagement `x_prev = x` (no derivative kick).
Schedules are evaluated at `t = k * base_ts` (executor step count `k`) and clamp to their end
values outside `[t0, tN]`. Gains carry the sign needed by the actuator convention (e.g. a
nose-up attitude error needs negative elevator, so pitch gains are negative).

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
Per update: `w = [channel - offset]`, `y = C x + D w`, `x <- A x + B w`,
`output = clip(y + offset, min, max)`. No anti-windup is applied to state-space blocks.

## Execution
At executor step `k` (time `k * base_ts`) blocks run in list order. A block with
`ts = n * base_ts` updates when `k mod n == 0` and otherwise holds its last outputs. Values
written in the step are visible to later blocks in the same step. Missing input channels are an
error (Python: `ValueError`).

### Engagement (bumpless transfer)
`engage(signals)` runs before the first step. Each PID block whose start source is present in
`signals` initialises its integrator so that its first output equals that value; the source is
`engage_from` if given (e.g. an altitude loop writing `sig_theta_cmd` starts from the current
`theta`), else its own output channel (an actuator starts from its current command). Blocks
are engaged in list order, so inner loops see the engaged value of outer `sig_*` outputs.

## Linear equivalent
`controller_statespace(spec)` (single-rate specs only) returns the discrete linear map from the
channels read (with `ref_<id>` for constant/schedule references) to the channels written,
ignoring limits, error wrapping and biases/offsets. It is exact while no output saturates and
angles stay inside the wrap interval; closed-loop analysis and the executor parity test use it.
