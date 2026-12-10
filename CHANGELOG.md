# Changelog

The changes in each release of the Kelvin SDK plugin, newest first. Each section is also the release's notes on
GitHub.

## 0.1.0

The first public release, for Claude Code and Codex.

- `recipes`: complete, tested Kelvin apps to start from, one per runtime shape, laid down and renamed in one call.
  Nine in Python; the most common shapes in Java and C# too.
- `features`: one page per SDK feature, with its `app.yaml` declaration, UI schema, code and test in Python, Java
  and C#.
- `lifecycle`: run an app against the simulator or a CSV file, then build, upload and deploy it with the `kelvin` CLI.

Needs the `kelvin` CLI 9.9.0b1 or newer: `uv tool install "kelvin-sdk>=9.9.0b1"`.
