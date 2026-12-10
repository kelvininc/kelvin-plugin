# recommendation-control-change (C#)

**Shape:** stream → band check with hysteresis → `Recommendation` carrying an embedded `ControlChange`
(+ Markdown evidence), at most one per excursion and never two within the per-asset cooldown. The
setpoint the app commands is also read back (`speed_setpoint` under `data_streams.inputs` as well as
`control_changes.outputs`), so the recommended value is relative to the current setpoint ("reduce by
5%"); until the stream has delivered one the app logs and recommends nothing. The C# SDK has no API
client, so unlike the Python recipe the app does not ask the platform for the stored setpoint (no
`api_permissions`): after a restart it waits for the next `speed_setpoint` reading. `AutoAccepted`
follows the app's own per-asset `closed_loop` parameter (no platform parameter exists; the platform is
expected to own this decision later). Drop it when the request is silent on loop mode.

**Use when the user says:** "recommend/suggest a new setpoint", "propose reducing the speed by X%",
"adjust the choke when...", "let the operator approve", "closed loop". Anything that changes a
setpoint on the equipment goes through this shape (embedded, never standalone, unless asked).

**Rename map:**

| Placeholder | Meaning |
| --- | --- |
| `motor_speed` | the measured input |
| `speed_setpoint` | the setpoint: control change output and read-back input, must exist on the asset |
| `max_speed` / `speed_reduction_percent` / `speed_hysteresis` | the parameters (`action_cooldown_seconds` and `closed_loop` keep their names) |
| `speed_reduction` | the recommendation type, declared in `recommendations.outputs` |
| `CheckSpeed` / `TrackSetpoint` | the handlers |
| `motor-01` | the test asset |

**Knobs:** for an absolute target ("set the speed to 1500 rpm") replace the computation with a
`target_speed` parameter and drop `TrackSetpoint` and the read-back input; add
`CustomActions = [new CustomAction(...)]` for tickets (declare in `custom_actions.outputs`); add a
`DataExplorerEvidence` for a chart; change the control change's `ExpiresIn` for how long the setpoint
stays valid after acceptance. `Expiration` is both the recommendation's `ExpiresIn` (counted from the
publish, on `app.TimeProvider`) and the re-raise period: while the value stays out of band, a new
recommendation goes out once the previous one expired. Back in band means at or below
`max_speed - speed_hysteresis`; a new excursion recommends once `action_cooldown_seconds` have passed
since the last recommendation. For a low limit, flip both comparisons and raise the setpoint instead.
Both handlers run one at a time, so `state` needs no lock (a timer or task that reads it too needs a
lock); the cooldown reads `app.TimeProvider`, the harness's virtual clock in the tests.
