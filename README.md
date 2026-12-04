# Legends Preservation Server

Legends Preservation Server is a community project that helps keep selected **Star Trek Legends** online features working by running a preservation server on your own Windows PC.

It is an independent fan project. It is not an official game release and is not connected with the game's rights holders.

> **You must already own and have the Windows Steam version of Star Trek Legends installed.** This project does not include the game or its proprietary files.

## Launcher preview

The Legends Preservation Server launcher provides a graphical interface for managing the local services, player backups and game settings.

![Legends Preservation Server launcher](images/launcher-screenshot.png)

## Choose your download

There are two different downloads. Choose the one that matches what you want to do.

### 🎮 I'm a player — download the latest release

**[Download Legends Preservation Server](https://github.com/jasondutta/Legends-Preservation-Server/releases)**

This is the download for normal players. Choose the latest release and follow its installation instructions.

The player release includes the GUI launcher and the Python source files it runs. You must install Python once, then run the included **Set Up Legends Preservation Server.bat** file to install the required packages into a private .venv environment. You do not need to use Git or write Python code. You will still need your own copy of Star Trek Legends.



**Optional:** You can [check that your downloaded ZIP and launcher have not been changed or corrupted](docs/06_DOWNLOAD_VERIFICATION.md).

### 🛠️ I'm a developer — get the source code

[Open the source repository](.)

This is for developers who want to inspect the code, run it from Python, test changes or help with development. It is not the recommended download for ordinary players.


## Release history

See the [CHANGELOG](CHANGELOG.md) for the version history and notable project changes.

## Player guides

If you are installing the server for the first time, follow these guides:

1. **[Installation](docs/01_INSTALLATION.md)** — prepare Windows and set up the local connection.
2. **[Basic usage](docs/02_BASIC_USAGE.md)** — use the launcher, protect your game save and start playing.
3. **[Features](docs/03_FEATURES.md)** — see what the preservation server does.
4. **[FAQ](docs/04_FAQ.md)** — answers to common questions.
5. **[Known bugs and limitations](docs/05_KNOWN_BUGS.md)** — issues and things that may not work perfectly.

## What does it do?

The preservation server runs locally on your PC. It provides local services for selected game features, including:

- PvP battles, Medal-based matchmaking, seasonal leaderboards and passive-defence results.
- A persistent synthetic PvP population of 3,000 leaderboard entries, including 200 combat-ready bots.
- Background bot-versus-bot activity that keeps the leaderboard moving between player sessions.
- A simulated Alliance with 29 computer-controlled members and raid activity.
- Persistent Alliance Store offer rotation.
- Local account and game-state storage, including registry backup and restore tools.
- A Windows launcher to start and manage the local services.

Some features are simulations or approximations. The PvP leaderboard uses 3,000 persistent synthetic entries: 200 have generated combat teams and 2,800 are leaderboard-only. In background bot-versus-bot battles, only the attacking bot receives Medal and Season Point progression; the defender's scores remain unchanged. The player's own score is not changed by this activity. This is a preservation project, not an exact copy of the original online service.

## What you need

- A Windows PC.
- Steam and the Windows Steam version of Star Trek Legends.
- The preservation server player release.
- Python 3.10 or newer (installed once; the setup file handles the server packages).
- OpenSSL for generating your own local HTTPS certificate.
- Enough access to your Windows settings to complete the one-time local connection setup.

The current tested setup is Windows. macOS, iOS and Android are not currently supported.

## Your data and privacy

The preservation server runs on your own computer. Its game API and HTTPS endpoint use local connections, and the current implementation has no configured remote preservation backend or analytics endpoint.

Your local account-related files, game state, registry backups, certificates and logs can contain private information. Keep them on your computer and do not post them publicly. Steam remains a separate service and may still connect to its own systems.

## About the project

Legends Preservation Server is an independent, non-commercial fan preservation and software research project. It is not affiliated with, sponsored, authorised, endorsed or supported by Paramount Global, Tilting Point, Emerald City Games, the original developers or any other rights holder.

All Star Trek Legends and related intellectual property remains with its respective owners. You must obtain your own legitimate copy of the game. The project does not distribute the game or a complete copy of its proprietary assets.

## Licence

The original software and project materials in this repository are made available under the **[PolyForm Noncommercial License 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0)**. This is a source-available, non-commercial licence; it is not an OSI-approved open-source licence.

The licence permits non-commercial use, modification and redistribution, provided its terms are followed. **Commercial use is not permitted under this licence and requires separate prior permission from the relevant copyright holder.** Do not assume that making a fork, changing the code or providing a copy makes commercial distribution permissible.

The licence applies only to original project materials for which the project author has licensing rights. It does not grant rights to Star Trek, Star Trek Legends, third-party software, game assets, trademarks or other material owned by others. Those rights remain with their respective owners.

See [LICENSE](LICENSE) for the complete terms and [the FAQ](docs/04_FAQ.md) for further clarification.

## Developer documentation

Developers and contributors should start with the [Developer resources](developer/README.md), then read the [Advanced usage and developer guide](developer/ADVANCED_USAGE.md).

The source repository contains the Python server, launcher, tests, diagnostics and development material. Normal players should use the packaged download from the **Releases** page instead.
