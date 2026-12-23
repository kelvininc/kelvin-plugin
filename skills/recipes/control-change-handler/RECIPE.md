# control-change-handler

**Shape:** `@app.on_control_change` → validate against per-asset limits → `ControlAck.of(msg, ...)`
(applied/rejected/failed, with the change id from `msg.trace_id`) → mirror the applied value on an output stream.

**Use when the user says:** "the app receives setpoints/commands from the platform", "apply a
setpoint to the PLC/equipment", "reject values outside the safe range", "acknowledge control changes".

**Rename map:** `valve_setpoint` (control change INPUT), `valve_position` (output), `min_setpoint` /
`max_setpoint` (parameters), `valve-01` (test asset).

**Knobs:** put the real write (PLC, Modbus, API) in `write_setpoint` and let it raise on failure: the
handler then acks `StateEnum.failed` (tests replace it with `monkeypatch`); combine with
`recommendation-control-change` if the same app also proposes setpoints.
