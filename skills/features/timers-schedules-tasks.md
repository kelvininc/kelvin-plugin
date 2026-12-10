# Timers, schedules and tasks

## Intent
Run without an input message: every N seconds (a timer), at a time of day or weekday (a schedule), or for the life of the app (a task, for loops the SDK cannot drive: iterate a window, consume a queue, backfill once). Prefer a schedule when the request names a time of day, a timer for "every N seconds/minutes", a task only when neither fits.

## app.yaml
```yaml
data_streams:
  outputs:                   # none of these handlers needs an input; keep the app's real inputs if any
    - name: heartbeat
      data_type: number
    - name: daily_report
      data_type: string
    - name: uptime_seconds
      data_type: number
```

## ui_schemas
none

## Code and tests
- Python: [python/timers-schedules-tasks.md](python/timers-schedules-tasks.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/timers-schedules-tasks.md](java/timers-schedules-tasks.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/timers-schedules-tasks.md](csharp/timers-schedules-tasks.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
A timer's interval and a schedule's times are fixed when the app starts. A cadence the operator tunes is a task loop that re-reads the interval from the configuration each cycle ([configuration.md](configuration.md)); a per-asset cadence reads a parameter the same way ([parameters.md](parameters.md)).

## Rules
- **Platform limit:** every stream the handlers publish to is under `data_streams.outputs`: validate does not read the code, nothing checks it in production, and the test harness warns about a publish on an undeclared name only in a test that makes the handler fire. A schedule's timezone is a valid IANA name and a daily or weekday schedule names its time: an invalid one fails when the code loads, which `kelvin app validate` never does, so the tests catch it. A timer's interval is above zero.

## See also
- [configuration.md](configuration.md) a cadence the operator tunes · [windows.md](windows.md) the task that iterates a window · [publish-guard.md](publish-guard.md) timer-driven evaluation · [sustained-condition.md](sustained-condition.md) a timer that raises once a condition has lasted the hold · [api-permissions.md](api-permissions.md) schedule + history read
- [testing.md](testing.md) virtual time control
