# Developer guide and advanced usage

This document is for users comfortable with Python, PowerShell and editing source code. The normal player workflow is the GUI described in [2. Basic usage](../docs/02_BASIC_USAGE.md).

The current launcher and supervisor target Windows. Registry operations, process monitoring, paths and Steam launching are Windows-specific.

## Project entry points

| File | Responsibility |
| --- | --- |
| launcher_gui.py | Tkinter GUI, registry backup/import, settings, validation and readiness checks. |
| Set Up Legends Preservation Server.bat | Creates the local .venv environment and installs the player runtime requirements. |
| preservation_supervisor.py | Starts Flask and HTTPS, monitors Star Trek.exe, and shuts services down when the game exits. |
| preservation_supervisor_mitm_test.py | Diagnostic supervisor: Flask on port 5000 behind headless mitmdump on port 80; records a flow file and shuts down services. |
| server.py | Flask HTTP boundary, API request dispatch, startup/shutdown and cross-service orchestration. |
| https_endpoint_server.py | Serves the local endpoint JSON over HTTPS on port 443. |
| bot_generator.py | Generates PvP and Alliance opponents from the installed game's Unity AssetBundle. |
| bindata_decoder.py | Reads selected TextAssets from the local bindata bundle in memory. |
| pvp_simulator.py | Synthetic PvP battle simulation helpers. |
| server_core.py | Shared infrastructure, including the persistent PvP state store and shared coordination primitives. |
| account.py | Account API and account-related state handling. |
| alliance.py | Alliance API, local membership, bot roster coordination, raid activity and Alliance history. |
| pvp.py | PvP service logic, opponent roster, matchmaking, passive defence, battle logs and season calculations. |
| store.py | Alliance Store API and coordination with the rotation service. |
| store_rotation.py | Alliance Store offer selection, daily rotation and persisted rotation state. |
| developer/regenerate_pvp_bots.py | One-off command-line utility for regenerating the generated team data in the persistent PvP bot roster. |

## Python service architecture

The code is split by responsibility rather than keeping every feature handler in **server.py**.

- **server.py** is the Flask HTTP boundary. It receives and dispatches game API requests, manages startup and shutdown, and coordinates operations that cross feature-service boundaries.
- **server_core.py** contains shared infrastructure used by the services. It is not intended to become a general home for unrelated feature logic.
- **account.py**, **alliance.py**, **pvp.py** and **store.py** own their respective feature-specific business logic.
- **bot_generator.py**, **pvp_simulator.py**, **bindata_decoder.py** and **store_rotation.py** remain focused supporting modules for reusable generation, simulation, data decoding and rotation work.

Feature services are kept independent rather than importing and calling one another directly. Where a feature needs shared state or another service's information, the dependency is supplied through shared infrastructure or an explicit provider. The Flask layer remains responsible for orchestration when a request spans multiple services.

This separation is intended to make each feature easier to inspect and maintain without moving cross-service request handling out of the API layer merely for the sake of reducing the size of **server.py**.

## Understanding the "Online Connection Failed" message

The game's **Online Connection Failed** message is generic. It should not be interpreted as evidence that the game is attempting to contact the original Star Trek Legends servers or that the player's general internet connection has necessarily been lost.

The message can appear when the game cannot successfully complete an individual API request handled by the preservation server. For example, a request such as `pvp.get` may fail and cause the client to display this generic connection message, even when the local server itself is running and other API requests are succeeding.

The game uses separate API requests for individual features. A failure affecting one request does not necessarily mean that the entire local server connection is unavailable.

**Troubleshooting**

1. Restart the game and see whether the problem recurs.
2. If it does, note what you were doing immediately before the message appeared.
3. Inspect `logs/server_transactions.log` for the request/response summary around that time. The server records the command name, API-level `errorcode`, error text, HTTP status and response timing. A non-zero API error is logged separately from the HTTP status; the game client evaluates the API response fields.
4. If the cause is not clear, provide the relevant log entries to the project developer. A MITM capture should only be collected if specifically requested.

The transaction log is particularly useful because it can show which command returned an API-level error. For example, a response line with `ERROR 1` identifies an application-level failure even though the HTTP response may still be HTTP 200.

### Reporting Errors and Submitting Bug Reports

If the game repeatedly displays the **Online Connection Failed** message after restarting, please report the problem by creating a new issue in the [GitHub repository](https://github.com/jasondutta/Legends-Preservation-Server/issues).

When submitting a report, please include:

- A clear description of what happened.
- Which game feature or screen you were using.
- What action you performed immediately before the error appeared.
- Whether the problem happens every time or only occasionally.
- Any other relevant details that may help reproduce the issue.

The preservation server maintains a transaction log of API requests. This can help the developer identify which request was being processed when the error occurred and investigate the underlying cause.

**Privacy and security**

Please do not include personal or sensitive information in GitHub issues. This includes:

- Real names, email addresses or other personal contact details.
- Passwords or account credentials.
- Authentication tokens, Steam tickets or session information.
- IP addresses or other identifying information.
- Personal game data files or unredacted network captures.

Only include information relevant to describing the problem. If additional diagnostic information is required, the developer can request it separately.

## Runtime environment variables

The GUI sets these variables for child server processes. When running scripts manually, configure the corresponding environment yourself.

| Variable | Purpose |
| --- | --- |
| LEGENDS_BINDATA_PATH | Absolute path to the installed game's bindata AssetBundle. Required for native bot generation. |
| LEGENDS_HTTPS_CERT_FILE | Path to cdn0.crt. |
| LEGENDS_HTTPS_KEY_FILE | Path to the matching cdn0.key. |
| LEGENDS_PVP_BOT_POWER_MODIFIER | PvP TeamComp progression modifier; defaults to 1.0. |
| LEGENDS_ALLIANCE_BOT_POWER_MODIFIER | Alliance TeamComp progression modifier; defaults to 1.0. |
| LEGENDS_SUPERVISOR_TOKEN | Per-launch token for the supervisor's private Flask shutdown endpoint. Generated and managed by the launcher/supervisor; do not hard-code or reuse it. |
| LEGENDS_ROTATION_SECRET | Secret used by direct server execution when the GUI supervisor is not loading server/rotation_secret.key. Keep it private. |

The GUI persists the selected game folder, certificate folder and difficulty settings in **launcher_settings.json**. The Alliance Store key is stored separately in **server/rotation_secret.key**. These machine-local files should not be committed.

## Running source files directly

### GUI from source

~~~powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe launcher_gui.py
~~~

### Registry save backups

The GUI provides automatic backups of the Windows Registry key used by Star Trek Legends. Each backup is a standard `.reg` export, kept separate from the Flask server's JSON state files.

When the user starts either the normal server or the MITM diagnostic session from the GUI, the launcher calls `create_startup_backups()` in `registry_backups.py` before starting the supervisor:

- **Permanent baseline:** the first valid export is retained under `savegamebackups/permanent/`. Later launches reuse that valid baseline rather than replacing it.
- **Rolling backups:** one new export is created for each GUI server launch under `savegamebackups/rolling/`. Only the ten newest valid rolling exports are retained; older rolling exports are deleted after a successful new export.
- **Restore safety copy:** before the GUI imports a selected registry backup, it creates an additional rolling export of the current registry. If that safety export fails, the restore is cancelled.
- **Manual export:** the GUI's `Export player backup…` action lets the user save a separate `.reg` file to a chosen location.
- **Restore:** `Check and Import Backup…` validates the selected file, displays a comparison, requires confirmation, and verifies the imported registry values. The game and preservation services must be stopped first.

The GUI's **Open savegame backups folder** action opens the `savegamebackups/` directory. The directory layout is:

```text
savegamebackups/
├── permanent/
│   └── <first-valid-baseline>.reg
└── rolling/
    ├── <most-recent-export>.reg
    └── ... up to ten valid exports
```

These are Windows Registry Editor exports for `HKEY_CURRENT_USER\\SOFTWARE\\Tilting Point\\Star Trek`. They contain private player/account and device data. Keep them local and do not commit them, attach them to public bug reports, or include them in a public release.

#### Calling the backup functions from source

There is no separate command-line backup utility. The reusable functions are in `registry_backups.py`:

- `create_permanent_backup()` creates the baseline only if no valid baseline exists.
- `create_rolling_backup()` creates one rolling export and enforces the ten-file retention limit.
- `create_startup_backups()` attempts both operations and returns the created paths and any warnings.

For example, from the repository root on Windows:

~~~powershell
python -c "from registry_backups import create_startup_backups; print(create_startup_backups())"
~~~

This command performs the same baseline-plus-rolling operation, but it does not launch the game or server. Running `server.py` or `preservation_supervisor.py` directly does not invoke the GUI backup workflow automatically. If using those entry points, create a backup separately before starting a session.

### Standard supervisor without the GUI

~~~powershell
.\.venv\Scripts\python.exe preservation_supervisor.py
~~~

The supervisor expects the game installation and certificate paths to be supplied through the environment in the same way as the GUI. It starts the services and waits for the Windows process named **Star Trek.exe** to exit. Running it directly does not provide the GUI's folder browsing or settings validation.

### Manual MITM diagnostic session

Install mitmproxy into the project's virtual environment, then run the diagnostic supervisor with that same interpreter:

~~~powershell
.\.venv\Scripts\python.exe -m pip install mitmproxy
.\.venv\Scripts\python.exe preservation_supervisor_mitm_test.py
~~~

The diagnostic supervisor checks the local .venv Scripts folder for mitmdump.exe before falling back to PATH. The normal player setup does not install mitmproxy.

The diagnostic supervisor requires the same game/certificate environment configuration. It creates a timestamped .mitm capture under **captures/** and finalises it when the game exits.

#### Why the diagnostic server uses port 5000

The game is configured by the local HTTPS endpoint service to send its game API requests to **http://127.0.0.1:80**. In a normal session, the Flask API binds directly to port 80. That arrangement leaves no opportunity for a proxy to listen on the same address and port.

To capture the API traffic, the diagnostic supervisor places **mitmdump** in front of Flask:

| Component | Diagnostic address | Role |
| --- | --- | --- |
| Game client | 127.0.0.1:80 | Continues sending API requests to its usual local endpoint. |
| mitmdump | 127.0.0.1:80 | Listens for those requests, records the flows and forwards them. |
| Flask API | 127.0.0.1:5000 | Receives the forwarded requests and produces the normal API responses. |
| HTTPS endpoint service | 127.0.0.1:443 | Continues serving the endpoint configuration over HTTPS. |

The diagnostic supervisor creates a temporary runtime copy of **server.py** with its Flask port changed from 80 to 5000. It does not modify the original **server.py**. mitmdump runs in reverse-proxy mode, forwarding requests received on port 80 to **http://127.0.0.1:5000**. The game therefore needs no endpoint or port changes, and the proxy can observe the API requests before Flask handles them.

This arrangement was established during testing of the local HTTPS endpoint and game API flow. Simply starting mitmdump alongside the normal Flask server would not provide the required interception: Flask would already own port 80, so mitmdump could not listen there in front of it. Moving Flask to the separate upstream port allows the proxy to occupy the address the game already uses.

Port 5000 is not a special requirement of mitmdump. It is the separate upstream port selected by this project to avoid the port conflict. The important requirement is that mitmdump listens on the game's configured API port and forwards to Flask on a different port.

The HTTPS endpoint service remains on port 443 and is not moved to port 5000. It supplies the configuration that directs the game API to localhost port 80; the reverse proxy then captures and forwards those API requests. This diagnostic arrangement is intended to capture the HTTP game API traffic passing through the proxy, not every network connection made by the game or other processes.

### Flask server directly

Direct execution is intended for development, not normal play:

~~~powershell
python server.py
~~~

The server binds to 127.0.0.1:80. Before starting it directly, provide LEGENDS_BINDATA_PATH, a valid rotation secret and any other required environment settings. The HTTPS endpoint is a separate process and must also be started with its certificate/key configured. Running only server.py does not perform the full Steam launch or automatic game-process supervision.

## Opponent difficulty implementation

The GUI exports these values to the child server environment:

- LEGENDS_PVP_BOT_POWER_MODIFIER
- LEGENDS_ALLIANCE_BOT_POWER_MODIFIER

The server reads them near the configuration block at the top of **server.py**:

~~~python
PVP_BOT_POWER_MODIFIER = float(
    os.environ.get("LEGENDS_PVP_BOT_POWER_MODIFIER", "1.0")
)
ALLIANCE_BOT_POWER_MODIFIER = float(
    os.environ.get("LEGENDS_ALLIANCE_BOT_POWER_MODIFIER", "1.0")
)
~~~

The values are passed to **BotGenerator.choose_teamcomp_for_modifier()** in **bot_generator.py**. The effective level is calculated as:

~~~python
effective_level = max(1, round(max(1, int(player_level)) * modifier))
~~~

The generator selects the nearest available native **GSBotTeamComp** record. That record determines team composition and progression fields, including character level, rank, gear level and particle level. The modifier does not directly multiply the generated team's combat power.

The GUI currently restricts both values to 0.5–1.5 in 0.1 increments. The server/generator code accepts any finite positive modifier, but values outside the native TeamComp level range resolve to the nearest available profile. Extreme values can therefore produce unexpected or very difficult opponents.

To change the default in code, edit the environment-variable fallback in **server.py**. To change the GUI range or step size, inspect the PvP and Alliance slider construction in **launcher_gui.py** and its validation helper. GUI-selected values override the server defaults for that launch.

### Local PvP matchmaking approximation

The original online matchmaking algorithm has not been recovered. `_take_rolling_pvp_bot()` in **server.py** implements the following local approximation:

1. Determine the player's current league from their Medal total and retain only bots in that same league.
2. Exclude the current opponent and recently matched bots where possible. When the pool is exhausted, expire the oldest match history; if necessary, clear the match window while retaining the current opponent exclusion.
3. Calculate `similar_band = max(50, int((league_high - league_low) * 0.20))`.
4. Classify candidates as easier (`bot_medal < player_medal - similar_band`), similar (absolute Medal difference within the band), or harder (`bot_medal > player_medal + similar_band`).
5. Select a category using weights of 30% easier, 40% similar and 30% harder. Empty categories are omitted and the remaining weights are normalised.
6. Choose a random candidate from the selected category.

This formula is a tested local approximation, not a claim about the original server's implementation. The GUI's PvP difficulty modifier is independent of this selection logic: it changes the native `GSBotTeamComp` progression profile used to build an opponent team.

The separate Medal change calculation is in `_calculate_pvp_medal_change()`. It uses the opponent/player Medal difference in 400-Medal buckets, then applies a logistic-style curve to produce the change amount. Keep this separate from the matchmaking category weights; they serve different purposes.


### Regenerating the persistent PvP bot roster

The one-off utility **developer/regenerate_pvp_bots.py** rebuilds the generated combat-team data for every bot in **server/pvp_bots.json**, using the native bot-generation tables from the installed game's bindata AssetBundle. It is intended for deliberate maintenance or testing, not routine gameplay.

During normal operation, the PvP service already refreshes generated bot teams when its saved generation configuration changes (player level or the configured PvP power modifier). This utility is useful when a developer wants to force a complete roster refresh, validate generation against a particular player level or power modifier, or investigate a roster-generation change without waiting for the normal service refresh.

#### Prerequisites and safety

- Run commands from the repository root, using the project's Python environment.
- Set **LEGENDS_BINDATA_PATH** to the installed game's **bindata** AssetBundle (or its containing folder). The utility uses the same `BindataDecoder` and `BotGenerator` code as the server.
- Ensure **server/pvp_bots.json** already exists. Start the preservation server at least once if the roster has not yet been created.
- Stop the preservation server and the game before performing a real regeneration. Do not let the server write the roster while this utility is running.
- The utility reads the saved player level from **server/user_data.json** and **server/account.json**, following the source precedence described in the account implementation. If no valid saved level is available, provide an explicit `--player-level`.
- A real regeneration creates a timestamped byte-for-byte backup beside the roster before replacing it. The utility prepares all bot teams in memory before writing, and writes the updated JSON atomically.
- Only generated team fields are replaced. Bot identities, usernames, Medals, leagues, ranks, season scores, match history and other roster metadata are retained.
- The utility does not edit account data, player profile data, Alliance state or any other JSON file.

#### Commands

First, validate the operation without changing files:

~~~powershell
python -m developer.regenerate_pvp_bots --dry-run
~~~

The dry run loads the bindata, resolves the player level, generates every bot team and reports progress. It does not create a backup or write to the roster.

To perform the regeneration:

~~~powershell
python -m developer.regenerate_pvp_bots
~~~

The utility displays a warning and requires the exact confirmation text **REGENERATE** before writing. To skip that interactive confirmation in a controlled script or development workflow, pass `--yes`:

~~~powershell
python -m developer.regenerate_pvp_bots --yes
~~~

An explicit player-level override can be supplied when testing a particular level:

~~~powershell
python -m developer.regenerate_pvp_bots --player-level 72 --dry-run
python -m developer.regenerate_pvp_bots --player-level 72
~~~

The optional power modifier can also be supplied directly. It must be greater than zero; if omitted, the utility uses **LEGENDS_PVP_BOT_POWER_MODIFIER**, defaulting to `1.0`:

~~~powershell
python -m developer.regenerate_pvp_bots --power-modifier 1.1 --dry-run
~~~

After a successful real run, check the printed backup path and updated roster path. The backup is named **pvp_bots.json.backup-YYYYMMDD-HHMMSS** in the same **server/** directory. Keep the backup until the regenerated roster has been tested in-game.

The script is invoked with `python -m` from the repository root so that the project-root imports and paths resolve consistently. Its location under **developer/** is organisational only: the live roster remains at **server/pvp_bots.json**.

## Other server configuration constants

The main configuration block is near the top of **server.py**. Current values include:

| Constant | Current value | Purpose |
| --- | ---: | --- |
| HOST | 127.0.0.1 | Flask binds to loopback only; it is not exposed as a LAN server by default. |
| PORT | 80 | Standard game API port. |
| PVP_LEADERBOARD_BOT_COUNT | 200 | Target synthetic PvP leaderboard population. |
| PVP_MATCH_REFRESH_COUNT | 3 | Number of refreshed matchmaking opponents. |
| PVP_MATCHED_HISTORY_LIMIT | 5 | Recent matched-opponent history limit. |
| PVP_SYNTHETIC_STARTUP_BATTLES | 20 | Initial synthetic bot-vs-bot battles attempted at startup. |
| PVP_SYNTHETIC_BATTLES_PER_UPDATE | 5 | Synthetic battles attempted per eligible update. |
| PVP_SYNTHETIC_INTERVAL_SECONDS | 900 | Minimum interval between normal synthetic activity updates. |
| PVP_DAILY_DEFENSE_ATTACK_COUNT | 5 | Passive defence results generated per UTC day, subject to safeguards. |
| PVP_UNLOCK_LEVEL | 8 | PvP unlock level mirrored by the local implementation. |
| ALLIANCE_UNLOCK_LEVEL | 10 | Alliance unlock level mirrored by the local implementation. |
| PVP_SEASON_DURATION | 14 days | Local season duration. |

These are implementation settings, not claims about every original server-side rule. **Do not change `PVP_UNLOCK_LEVEL` or `ALLIANCE_UNLOCK_LEVEL`.** The unlock levels are technically controlled by the game client; the server-side values mirror the expected thresholds so server feature logic does not activate prematurely. Changing them may cause unexpected client/server behaviour. They are not intended as user-configurable options. Read the comments beside other constants and inspect their call sites before changing them.

## Chat token compatibility behaviour

`handle_get_chat_token()` in **server.py** returns the literal placeholder `LOCAL_CHAT_TOKEN` with the expected compatibility payload. This is not a production authentication token and does not connect the client to a remote chat service. It exists to satisfy the game's expected API flow. The local Alliance activity feed can display simulated bot activity, and the player can submit chat text and emojis, but the preservation server has no other live human Alliance users to respond.

## Persistent state and logs

| Path | Purpose |
| --- | --- |
| server/account.json | Local account snapshot saved by the game client through the local API. |
| server/user_data.json | Server-managed player profile populated and refreshed from data supplied by the game client during normal API requests. |
| server/pvp_state.json | Persistent PvP state and history. |
| server/pvp_season.json | Local PvP season state. |
| server/pvp_bots.json | Canonical synthetic PvP bot roster and progression data. |
| server/alliance_local.json | Local Alliance membership, raid and reward state. |
| server/alliance_bots.json | Synthetic Alliance bot progression and activity. |
| server/rotation_secret.key | Private local key for the Alliance Store rotation. |
| server/rotation_state.json | Opaque persisted Alliance Store rotation record. |
| logs/server_transactions.log | Separate transaction log recording game API requests, responses and transaction diagnostics. |
| logs/launcher.log and logs/launcher_mitm.log | GUI launcher activity and visible service output for normal and MITM diagnostic sessions, respectively. |
| logs/preservation_supervisor.log and logs/preservation_supervisor_mitm_test.log | Supervisor startup, shutdown, child-process monitoring and lifecycle messages. |
| logs/flask_server.log and logs/flask_server_mitm_test.log | Flask API server output for normal and MITM diagnostic sessions, respectively. |
| logs/https_endpoint.log and logs/https_endpoint_mitm_test.log | Local HTTPS endpoint service output for normal and MITM diagnostic sessions, respectively. |
| logs/mitmproxy_test.log | mitmdump output for the MITM diagnostic session. |
| `%USERPROFILE%\\AppData\\LocalLow\\Tilting Point\\Star Trek\\Player.log` | Unity's game-player log, written separately from the preservation server logs. It can contain engine errors and diagnostic messages that the server-side logs do not capture. |
| captures/ | Timestamped MITM flow captures; potentially sensitive. |

Do not delete or edit persistent JSON state while the server is running. Make a separate copy before experimenting with state files or migration code. Registry backups, account snapshots, logs and MITM captures can contain sensitive information.

## Tests and bindata diagnostics

Run the unit tests from the repository root (test files are kept in `developer/tests/`):

~~~powershell
python -m unittest discover -s developer/tests -t . -v
~~~

The game's data tables are read directly from the installed **bindata** AssetBundle. `BindataDecoder` uses UnityPy to locate the required TextAssets and inspect their data in memory.

Set `LEGENDS_BINDATA_PATH` to the bindata file or its containing folder, or pass the path to an individual diagnostic. Run commands from the repository root.

### General bindata audit

~~~powershell
python -m developer.diagnostics.audit_bindata "C:\Path\To\Star Trek Legends\StarTrek Steam\Star Trek_Data\StreamingAssets\AssetBundles\Windows\WindowsRed\bindata" --verbose
~~~

This uses the project's compatible decoder to attempt every TextAsset. It reports decode failures, duplicate TextAsset names and unrecognised .NET struct-key types. It prints its findings to the terminal and does not write report files or export extracted asset contents.

### Low-level TextAsset inspection

~~~powershell
python -m developer.diagnostics.inspect_bindata_memory --bundle "C:\Path\To\Star Trek Legends\StarTrek Steam\Star Trek_Data\StreamingAssets\AssetBundles\Windows\WindowsRed\bindata" --list-only
~~~

This is a lower-level UnityPy/NRBF diagnostic for listing assets, examining payload signatures and investigating parser failures. It uses `nrbf.loads()` directly rather than the project's compatibility layer, so parse results can differ from `audit_bindata.py` for tables containing composite .NET dictionary keys. Some TextAssets are not NRBF streams; a rejected parse is not automatically an AssetBundle error. It can write text reports when requested, but does not export full asset payloads or extracted table contents.

### Focused bot-generation inspection

~~~powershell
python -m developer.diagnostics.inspect_bot_data "C:\Path\To\Star Trek Legends\StarTrek Steam\Star Trek_Data\StreamingAssets\AssetBundles\Windows\WindowsRed\bindata"
~~~

This checks native bot-generation tables and selected relationships between bot characters, skills, upgrades, gear, levels and TeamComp records. Output is bounded and printed to the terminal.

### Alliance Raid inspection

~~~powershell
python -m developer.diagnostics.inspect_alliance_raid "C:\Path\To\Star Trek Legends\StarTrek Steam\Star Trek_Data\StreamingAssets\AssetBundles\Windows\WindowsRed\bindata"
~~~

This inspects `GSAllianceRaid` and `GSAllianceRaidPowerup` directly from the installed bindata AssetBundle using `BindataDecoder`. It displays bounded record samples and checks the relationships between raid entries and their power-up/group references. Confirm the asset names and data structure against the local game bundle when running the diagnostic.

All diagnostics are in `developer/diagnostics/`. They are developer tools, not part of the normal player workflow.

## Building the Windows GUI executable

The EXE is a packaged Tkinter launcher only. It does not bundle the Flask server, game files, certificates or server dependencies.

On Windows:

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\build_launcher.bat
~~~

The executable is created at **dist/Legends-Preservation-Server.exe**. Keep the Python server source files and supporting project folders alongside it. GitHub Actions also builds the launcher when relevant source files change.

## Extending to other platforms

The game code contains an **OSX** endpoint-selection branch, but this repository has not been tested with a macOS client. The Windows registry, Steam launch, process monitoring, certificate setup and bindata path logic are platform-specific. iOS and Android are also outside the tested scope.

A platform port should first establish the target client's installation format, local account/save-data location, AssetBundle layout, certificate trust model and endpoint behaviour. The Flask API and some game-data logic may be reusable, but client setup and lifecycle management need platform-specific work.
