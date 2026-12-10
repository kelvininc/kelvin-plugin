# Evidences

## Intent
Supporting material on a recommendation: text, a chart built from values the app holds, a data-explorer view over the platform's history, an image, an embedded page. Attached to the recommendation's `evidences` ([recommendations.md](recommendations.md)). Default: none; when the request asks for the data behind the decision, a Markdown text (the why) plus one chart or a data-explorer view.

## app.yaml
No section of its own: evidences travel inside the recommendation. The app below is the recommendation page's, without the control change:
```yaml
data_streams:
  inputs:
    - name: motor_speed
      data_type: number
recommendations:
  outputs:
    - type: speed_reduction
parameters:
  - name: max_speed
    data_type: number
defaults:
  parameters:
    max_speed: 1800.0
ui_schemas:
  parameters: ui_schemas/parameters.json
```

## ui_schemas
None of its own; the parameter's entry:
```json ui_schemas/parameters.json
{"type": "object", "properties": {"max_speed": {"type": "number", "title": "Max Speed (rpm)", "default": 1800.0}}}
```

## Code and tests
- Python: [python/evidences.md](python/evidences.md) (Code, Configuration and parameters, Test, Rules)
- Java: [java/evidences.md](java/evidences.md) (Code, Configuration and parameters, Test, Rules)
- C#: [csharp/evidences.md](csharp/evidences.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
`max_speed` is the per-asset parameter the recommendation is about; an operator edit applies to the next sample ([parameters.md](parameters.md)). The chart depth and the data-explorer window (one hour) are constants in the code; make them parameters when the request wants the operator to tune them. The streams a data-explorer view selects are the asset's datastream names, used verbatim.

## Rules
- **Platform limit:** an image or iframe evidence's `url` is an http(s) URL; a data-explorer selector's `time_bucket` matches `^\d+(ns|us|µs|ms|s|m|h)$` and its `agg` is one of `mean`, `median`, `sum`, `max`, `min`, `last`, `first`, `count`, `distinct`, `integral`, `mode`, `spread`, `stddev`, `none`; a data-explorer evidence has a `title`, `start_time`, `end_time` and `selectors`. Nothing limits the size of an evidence or of the list, but the recommendation is one message: keep chart data bounded and point a data-explorer view at history instead of embedding it.
- Keep the Markdown text to the decision: observed value, limit, proposed value. Once the recommendation is published its evidences stay as sent: the API has no call to change one.

## See also
- [recommendations.md](recommendations.md) · [data-quality.md](data-quality.md) · [parameters.md](parameters.md)
- [SKILL.md](SKILL.md#krn)
