# Developer resources

This section is for people who want to inspect, test or work on the source code. **Normal players should download the packaged application from the [Releases page](https://github.com/jasondutta/Legends-Preservation-Server/releases), not from the source repository.**

## Release history

See the [CHANGELOG](../CHANGELOG.md) for version history and notable changes.

## Source repository

[Open the Legends Preservation Server source repository](..)

The repository is intended for developers and contributors. It contains the Python server, launcher source, tests, diagnostics and development documentation. Running from source requires a suitable Python environment and the dependencies listed in the repository.

## Developer guides and tools

- [Advanced usage and developer guide](ADVANCED_USAGE.md) — server configuration, architecture, runtime files, logs and diagnostic modes.
- [PvP bot population and synthetic activity](PVP_BOT_SYSTEM.md) — 3,000-entry roster design, combat subset, matchmaking, seasonal scoring, simulation scheduling and audit findings.
- `tests/` — automated tests.
- `diagnostics/` — read-only AssetBundle inspection and audit utilities.
- `regenerate_pvp_bots.py` — command-line maintenance utility for deliberately regenerating the persistent PvP bot roster; see the [Advanced Usage guide](ADVANCED_USAGE.md#regenerating-the-persistent-pvp-bot-roster) before running it.

Run Python commands from the repository root unless a guide explicitly says otherwise.
