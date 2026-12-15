# Changelog

All notable changes to **Legends Preservation Server** are documented here.

This changelog begins with version **1.0.0**. Earlier development work is not listed as individual release entries.

## [1.6.0] - 2026-12-15

### Changed
- Updated the Windows launcher with vertical scrolling across the full interface, including mouse-wheel navigation and a scrollbar, so controls remain accessible on smaller displays.
- Improved launcher window sizing to better accommodate different display heights.

### Documentation
- Reworked the Windows installation guide into clearer, more detailed steps covering Python installation, PATH configuration, the Windows hosts file, certificate creation and launcher setup.
- Updated OpenSSL guidance to recommend the latest x64 HybridCRT installer, with the version used during testing provided as an example rather than a fixed requirement.
- Expanded the basic usage guide with clearer first-time setup instructions for new and returning players, registry backup and restoration guidance, and Alliance Store key initialisation.
- Updated the basic usage guide to explain scrolling the launcher on displays where the full interface does not fit.

## [1.5.0] - 2026-12-04

### Added
- Expanded the persistent PvP leaderboard population to 3,000 synthetic entries: 200 combat-ready bots and 2,800 leaderboard-only entries.
- Added bounded Gaussian Medal distribution for the combat cohort, anchored to the player's normal Medal total.
- Added deterministic league-based player levels and generated combat teams only for the 200 combat-ready bots.
- Added background bot-versus-bot simulation with scheduled activity, Season Points progression, Medal changes and recent-opponent history.
- Added bounded passive-defence cycles, with up to 20 results per UTC date across a maximum four-day cycle.
- Added timestamped entries to the synthetic PvP battle log.
- Added a dedicated PvP roster regeneration utility with dry-run mode, validation and timestamped backups.

### Changed
- PvP matchmaking now samples eligible combat-ready bots across the global Medal population rather than restricting candidates to the player's current league.
- Matchmaking similarity is based on 20% of the player's normal Medals, with a minimum band of 50 Medals and weighted easier/similar/harder categories.
- Updated developer documentation to describe the current roster, matchmaking, simulation, regeneration and known limitations.

### Notes
- Player level is not used as a PvP matchmaking input. Bot levels are assigned from each bot's own normal Medal league and position.
- Synthetic bot-versus-bot and passive-defence activity does not change the human player's normal Medals or Season Points. In active bot-versus-bot simulation, only the attacker receives normal Medal and Season Point progression; the defender remains unchanged. When the player-protection condition is enabled, both participants must remain below the human player's current Season Points ceiling, and the attacker's award cannot exceed it.
- The synthetic simulator is a leaderboard activity approximation, not a recreation of the full in-game combat engine.

### Documentation and testing
- Added the PolyForm Noncommercial License 1.0.0 as the project's source licence and expanded the README and FAQ to explain permitted non-commercial use, modification and redistribution, and the restriction on commercial use.
- Expanded PvP developer documentation to describe the project-maintained Python regression tests, their coverage limits and the need for in-game compatibility testing.
- Added a Windows GitHub Actions test job to run `python -m unittest discover -s developer/tests -v` using Python 3.12, alongside the existing launcher build.
- Documented the GitHub Actions workflow, including its separate test and build jobs and how to interpret their results.
- Expanded Windows installation guidance with the official [OpenSSL Corporation installer releases](https://github.com/openssl/installer/releases), x64 Visual Studio installer guidance and PATH verification.

## [1.0.0] - 2026-11-27

### Added
- Local game API and HTTPS endpoint services for supported online-dependent game features.
- Windows GUI launcher with service lifecycle management and optional Steam game launch.
- Local PvP opponents, matchmaking, leaderboard activity, season handling and passive defence results.
- Local Alliance creation with simulated members, raid activity and Alliance history.
- Persistent Alliance Store offer rotation.
- Local account and gameplay-state persistence.
- Automatic Windows registry save backups and player backup/restore tools.
- Optional MITM diagnostic mode for troubleshooting.
- Player installation, usage, feature, FAQ and known-issues documentation.

### Notes
- This is an independent, fan-made preservation project. It is not an official Star Trek Legends release and is not affiliated with the game's rights holders.
- The server implements selected local services and simulations; it is not a complete recreation of the original online service.
