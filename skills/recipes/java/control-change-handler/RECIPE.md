# control-change-handler (Java)

**Shape:** `onControlChange` → validate against per-asset limits → write to the equipment →
`ControlChangeAck` (applied, rejected, failed) with the reason → mirror the applied value on an output stream.

**Use when the user says:** "the app receives setpoints/commands from the platform", "apply a
setpoint to the PLC/equipment", "reject values outside the safe range", "acknowledge control changes".

**Rename map:** `valve_setpoint` (control change INPUT), `valve_position` (output), `min_setpoint` /
`max_setpoint` (parameters), `valve-01` (test asset).

**Knobs:** put the real write (PLC, Modbus, API) in a `SetpointWriter` passed from `main`; when it
throws, the handler acks `FAILED` (the tests pass a writer that records or throws). It runs on the
dispatcher thread, so a slow write delays every other message: bound it with a timeout. The ack carries
the change's id (the setpoint's trace id) and the reason the operator reads. Combine with
`recommendation-control-change` if the same app also proposes setpoints.
