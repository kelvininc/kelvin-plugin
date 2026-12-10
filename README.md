# Kelvin SDK plugin for Claude Code and Codex

Skills that teach Claude Code and Codex to write [Kelvin](https://kelvin.ai) apps with the Kelvin Python, Java or C#
(.NET) SDK. The plugin contains:

- complete, tested apps to start from, one per runtime shape;
- one page per SDK feature, with its `app.yaml` declaration, UI schema, code and test in each language;
- the test harness of each SDK;
- how to run an app against the simulator, then build, upload and deploy it with the `kelvin` CLI.

Ask for an app in plain words:

```
Build a Kelvin app that flags a pump when its motor temperature goes above a per-pump limit.
```

The agent picks the closest recipe and lays it down as a working app, with your names renamed in. It then edits the
handler and its tests, and checks the result with the app's tests and `kelvin app validate`.

## Install

**Claude Code**

```bash
claude plugin marketplace add kelvininc/kelvin-plugin
claude plugin install kelvin-sdk@kelvin     # --scope project to share it through .claude/settings.json
```

To update, run `claude plugin marketplace update kelvin`, then `claude plugin update kelvin-sdk@kelvin`. You can
also turn on auto-update for the marketplace under `/plugin` > Marketplaces. `claude plugin uninstall
kelvin-sdk@kelvin` removes it.

**Codex**

```bash
codex plugin marketplace add kelvininc/kelvin-plugin
codex plugin add kelvin-sdk@kelvin
```

To update, run `codex plugin marketplace upgrade kelvin`, then `codex plugin add kelvin-sdk@kelvin` again.
`codex plugin remove kelvin-sdk@kelvin` removes it.

The skills appear as `kelvin-sdk:recipes`, `kelvin-sdk:features` and `kelvin-sdk:lifecycle` in both tools.

### For an organisation

Claude Code: declare the marketplace and enable the plugin in settings. In managed settings this installs the plugin
for everyone. In a project's `.claude/settings.json`, each developer still trusts the folder when Claude Code asks, then
runs `claude plugin install kelvin-sdk@kelvin --scope project` once.

```json
{
  "extraKnownMarketplaces": {
    "kelvin": { "source": { "source": "github", "repo": "kelvininc/kelvin-plugin" } }
  },
  "enabledPlugins": { "kelvin-sdk@kelvin": true }
}
```

Codex: a workspace admin can import this repository as a plugin marketplace from GitHub.

### Other tools

For a tool that cannot install the plugin, the `kelvin` CLI copies the same skills into an app. In the app's folder:

```bash
kelvin app agent sync      # the latest release; --version 0.1.0 copies a given one
```

- The skills go to `.skills/recipes`, `.skills/features` and `.skills/lifecycle`, each replaced whole on every run.
  The older `kelvin-sdk`, `kelvin-sdk-app`, `kelvin-sdk-importer` and `kelvin-sdk-testing` skills are removed, unless
  your own `AGENTS.md` stays (it may name them); anything else in `.skills/` stays.
- `AGENTS.md` points to the skills. Every run writes it anew while it starts with the comment the command writes:
  delete that comment to keep your edits. When `AGENTS.md` is a link to another file of the app, such as your
  `CLAUDE.md`, that file is the one written.
- `.claude/skills`, `.codex/skills`, `.cursor/skills` and `.github/skills` link to `.skills/`, and `CLAUDE.md` to
  `AGENTS.md`. A folder of your own at one of those paths is left alone.
- The command asks before it replaces a file or link of your own (an `AGENTS.md` or `CLAUDE.md` you wrote, or one an
  older CLI wrote that you edited), with no backup. `--yes` replaces them without asking; with `--json` or no
  terminal to ask in, they are kept. A kept `AGENTS.md` does not name the plugin's skills, which are copied all the
  same.
- The skills and `AGENTS.md` change together or not at all: if copying them fails, both stay as they were. Where
  `.skills` is a file, or a link that leads outside the app, the command fails and changes nothing.

Run it again to update the copy.

This needs the `kelvin` CLI 9.9.0b1 or newer: `uv tool install "kelvin-sdk>=9.9.0b1"`. An older CLI's
`kelvin app agent sync` copies the older `kelvin-sdk*` skills instead; 9.8.1, for one, asks for a login unless you
pass `--latest` or `--version`.

## Requirements

- [uv](https://docs.astral.sh/uv/) and the `kelvin` CLI 9.9.0b1 or newer on the PATH:
  `uv tool install "kelvin-sdk>=9.9.0b1"`, which also upgrades an older one. Older CLIs lack commands and options the
  skills use, such as `kelvin app validate` and `kelvin app create --lang`.
- Python apps are uv projects. `pyproject.toml` and `uv.lock` pin the SDK, and `uv run pytest` runs the tests.
- Java apps: a JDK 21 or newer. The app's Maven wrapper downloads Maven, and `./mvnw -B test` runs the tests.
- C# apps: a .NET 10 SDK. `dotnet test` runs the tests.

## What is inside

| Skill | What it covers |
| --- | --- |
| `recipes` | **Start here.** Pick the recipe that matches the request, lay it down as an app in one call, rename, edit, check. There are nine Python apps: threshold alert, tumbling window, multi-input decision, scheduled report, control change handler, recommendation with control change, REST importer, configuration-driven poller and HTTP batch exporter. The skill's pick table says which are also in Java and C#. Some feature pages, such as a sustained condition or a work order, are whole apps too. |
| `features` | One page per SDK feature: inputs and outputs, parameters, configuration, asset properties, timers and schedules, windows, recommendations, control changes, custom actions, insights, data quality, health and HA, the test harness. Each page gives the platform rules, with the code in Python, Java and C#. |
| `lifecycle` | Run an app locally against the simulator or a CSV file, build and upload it, write its `runtime.yaml`, and deploy, update and inspect it with `kelvin workload`. |

## Releases

What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

## License

The Kelvin Developer SDK License Agreement: see [LICENSE](LICENSE).

## About this repository

Each release is generated from Kelvin's SDK sources, so pull requests are not merged here.
