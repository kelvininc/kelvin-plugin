# control-change-handler (C#)

**Shape:** `OnControlChange` → validate against per-asset limits → write to the equipment →
`ControlChangeAck` (applied, rejected, failed) with the reason → mirror the applied value on an output stream.

**Use when the user says:** "the app receives setpoints/commands from the platform", "apply a
setpoint to the PLC/equipment", "reject values outside the safe range", "acknowledge control changes".

**Rename map:**

| Placeholder | Meaning |
| --- | --- |
| `valve_setpoint` | the control change INPUT |
| `valve_position` | the output |
| `min_setpoint` / `max_setpoint` | the per-asset limit parameters |
| `valve-01` | the test asset |

**Knobs:** put the real write (PLC, Modbus, API) in a `SetpointWriter` and pass it as the third
argument of `App.Configure` in `src/App/Program.cs` (without it each write is only logged; the tests pass
a writer that records or throws); when it throws, the handler acks `Failed`. Handlers run one at a
time, each awaited before the next message, so a slow write delays every other message: bound it with a timeout (`CancellationTokenSource.CancelAfter` linked to
the handler's token). `new ControlChangeAck(setpoint, state)` carries the change's id (the setpoint's
trace id, when it is a UUID) and `StatusMessage` the reason the operator reads. Combine with
`recommendation-control-change` if the same app also proposes setpoints.
