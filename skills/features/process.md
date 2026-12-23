# Process apps: logic over connected assets

## Intent
Logic that spans several assets and depends on how they are connected (the tanks that feed a pump, the wells of a pad, a line from inlet to outlet): a process app, `type: process`, deployed on one **Process**, a set of assets joined by directed relationships. Logic that treats every asset alone is a SmartApp ([app-io.md](app-io.md)).

## app.yaml
```yaml
type: process

# Outside `process`, a section belongs to the Process itself, not to an asset.
data_streams:
  outputs:
    - name: transfer_ready  # a datastream of the Process
      data_type: boolean
parameters:
  - name: minimum_level  # a parameter of the Process
    data_type: number

process:
  nodes:  # the roles assets are bound to at deploy; a node declares what its assets get
    - name: source_tank  # min defaults to 1 (0: the node may stay empty); no max: any number of assets
      data_streams:
        inputs:
          - name: level
            data_type: number
    - name: pump
      data_streams:
        outputs:
          - name: feed_level
            data_type: number
  relationships:  # what the Process must have between the assets of two nodes
    - source: source_tank
      target: pump
      type: feeds  # left out: a relationship of any type counts
      allow_indirect: true  # a path through other assets counts, not only a direct relationship

ui_schemas:
  parameters: ui_schemas/parameters.json
defaults:
  parameters:
    minimum_level: 20
```

A node takes the sections a SmartApp takes (`data_streams`, `control_changes`, `parameters`, `recommendations`, `data_tags`, `custom_actions`, `data_quality`), written as on their pages, plus:

```yaml process.nodes[] (the optional keys)
- name: source_tank
  min: 1  # at least this many assets (default 1)
  max: 4  # at most this many (default: no limit)
  match:  # what an asset must be to take the node
    asset_type: tank
    properties:
      - name: fluid
        data_type: string  # string | number | boolean | timestamp
        value: [water, brine]  # any of these
  data_streams:
    inputs:
      - name: level
        data_type: number
        optional: true  # an asset may take the node without this datastream
```

## ui_schemas
```json ui_schemas/parameters.json
{"type": "object", "properties": {"minimum_level": {"type": "number", "title": "Minimum level (%)", "default": 20}}}
```

## Code and tests
- Python: [python/process.md](python/process.md) (Code, Configuration and parameters, Test, Rules)

## Configuration and parameters
At deploy the operator picks the Process and, for each node, the assets bound to it; the platform checks that the Process fits the nodes and relationships and sends the app the bound assets with the connections between them. A root parameter has one value for the Process, a node parameter one value per asset bound to the node; an edit of either reaches the running app and applies to the next message. A change of the Process itself (an asset bound or unbound, a relationship added) arrives the same way. `defaults.nodes.<node>` holds a node's parameter defaults and `datastream_mapping`.

Run it locally on a Process described in a file, `kelvin app test simulator --process-file process.yaml`: every asset and relationship of the Process, with the node each bound asset takes. Without the file the simulator builds the smallest Process that fits: one asset per node, named `<node>-1`, and one direct relationship per requirement.

```yaml process.yaml
name: transfer
parameters:
  minimum_level: 20
assets:
  - name: tank-01
    manifest_name: source_tank  # the node; asset_type and properties when the node matches on them
  - name: pump-01
    manifest_name: pump
  - name: valve-07  # not bound: part of the Process, never sent to the app
relationships:
  - {source: tank-01, target: valve-07, type: feeds}
  - {source: valve-07, target: pump-01, type: feeds}
```

## Rules
- **Platform limit:** `type: process` needs `process.nodes` with at least one node; node names are unique, `min` is 0 or more, `max` 1 or more and not below `min`; a relationship's `source` and `target` name declared nodes and its `type`, when given, is 1 to 64 characters. An unknown key is an error in the blocks only a process app has (the root, `process`, a node, a node's IO, `match`, a relationship, `defaults`); inside a section shared with SmartApps (an entry of `parameters`, `recommendations`, `custom_actions`, `data_quality`, `data_tags`, `flags`, `ui_schemas`, a root IO, a `datastream_mapping` entry) it is ignored, as in a SmartApp.
- **Node defaults.** `defaults.nodes.<node>` takes `parameters`, `datastream_mapping`, `asset_type_mapping` and `property_name_mapping`. **Platform limit:** a new version uploaded without `defaults.nodes` keeps the three mappings of the app's latest version (when the new version still validates with them), as it keeps the other defaults left out; `nodes: {}` uploads none.
- **Platform limit:** `optional` goes on a node's IO, never on the root's; a parameter declared at the root and in nodes, or in two nodes, has one `data_type` and one default everywhere, a custom action type one schema and a data quality name one `data_type`.
- **Data quality.** In a node, `data_quality` scores the assets bound to it, as in a SmartApp ([data-quality.md](data-quality.md)). At the root it scores the Process (`type: asset`, `krn:dqprocess:<name>:<process>`) or its root datastreams (`type: asset-datastream`, `krn:dqpd:<name>:<process>/<stream>`). **Platform limit:** `type: asset-datastream` lists its `data_streams` (a process app has no dynamic IO), and a name appears once per level.
- **Platform limit:** the deploy is refused, with one reason per failure, when the Process does not fit: an asset outside the Process, a node with fewer assets than `min` or more than `max`, an asset that fails the node's `match`, or two bound assets without the relationship a requirement asks for. An asset is bound to one node only.
- **Two kinds of datastream.** A root datastream is the Process's (`krn:pd:<process>/<name>`); a node datastream is an ordinary datastream of each asset bound to the node (`krn:ad:<asset>/<name>`). The same name may be one of each.
- **What the app receives.** Only the bound assets and, between them, the connections that satisfy a declared requirement: a direct one carries the relationship's type and properties, an indirect one (through other assets, with `allow_indirect`) only says the path exists. Assets nobody bound and relationships no requirement asks for never arrive, so declare a requirement for every connection the code follows.
- **Outputs about the Process.** A recommendation, an insight or a custom action raised for the whole Process names the Process (`krn:process:<name>`) as its resource; a control change inside it still targets an asset datastream. A root datastream declared under `control_changes.inputs` receives the control changes sent to the Process (`krn:pd:<process>/<name>`).
- Python only: the Java SDK has no process apps.

## See also
- [app-io.md](app-io.md) stream handlers · [parameters.md](parameters.md) · [recommendations.md](recommendations.md) · [custom-actions.md](custom-actions.md) · [insights.md](insights.md)
- [testing.md](testing.md) the harness · [app-yaml.md](app-yaml.md) the other sections
