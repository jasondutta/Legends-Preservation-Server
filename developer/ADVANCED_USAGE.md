# Developer guide and advanced usage

This document is for users comfortable with Python, PowerShell and editing source code. The normal player workflow is the GUI described in [2. Basic usage](../docs/02_BASIC_USAGE.md).

The current launcher and supervisor target Windows. Registry operations, process monitoring, paths and Steam launching are Windows-specific.

## Project entry points

| File | Responsibility |
| --- | --- |
| launcher_gui.py | Tkinter GUI, registry backup/import, settings, validation and readiness checks. |
| Set Up Legends Preservation Server.bat | Creates the local .venv environment and installs the player runtime requirements. |
| preservation_supervisor.py | Starts Flask and HTTPS, monitors Star Trek.exe, and shuts services down when the game exits. |
| preservation_supervisor_mitm.py | Diagnostic supervisor: Flask on port 5000 behind headless mitmdump on port 80; records a flow file and shuts down services. |
| server.py | Flask HTTP boundary, API request dispatch, startup/shutdown and cross-service orchestration. |
| https_endpoint_server.py | Serves the local endpoint JSON over HTTPS on port 443. |
| bot_generator.py | Generates PvP and Alliance opponents from the installed game's Unity AssetBundle. |
| bindata_decoder.py | Reads selected TextAssets from the local bindata bundle in memory. |
| pvp_simulator.py | Synthetic PvP battle simulation helpers. |
| pvp_bot_distribution.py | Shared deterministic Medal distribution and league-based bot-level assignment used by the live PvP service and roster regeneration utility. |
| server_core.py | Shared infrastructure, including the persistent PvP state store and shared coordination primitives. |
| account.py | Account API and account-related state handling. |
| alliance.py | Alliance API, local membership, bot roster coordination, raid activity and Alliance history. |
| pvp.py | PvP service logic, opponent roster, matchmaking, passive defence, battle logs and season calculations. |
| store.py | Alliance Store API and coordination with the rotation service. |
| store_rotation.py | Alliance Store offer selection, daily rotation and persisted rotation state. |
| developer/regenerate_pvp_bots.py | One-off command-line utility for regenerating and validating the persistent PvP bot roster, including its Medal distribution, league-based levels and combat teams. |

## Python service architecture

The code is split by responsibility rather than keeping every feature handler in **server.py**.

- **server.py** is the Flask HTTP boundary. It receives and dispatches game API requests, manages startup and shutdown, and coordinates operations that cross feature-service boundaries.
- **server_core.py** contains shared infrastructure used by the services. It is not intended to become a general home for unrelated feature logic.
- **account.py**, **alliance.py**, **pvp.py** and **store.py** own their respective feature-specific business logic.
- **bot_generator.py**, **pvp_simulator.py**, **pvp_bot_distribution.py**, **bindata_decoder.py** and **store_rotation.py** remain focused supporting modules for reusable generation, simulation, data decoding and rotation work.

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
.\.venv\Scripts\python.exe preservation_supervisor_mitm.py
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

The original online matchmaking algorithm has not been recovered. The current local implementation in **pvp.py** uses a global Medal-based candidate pool rather than restricting candidates to the player's current league.

1. Load eligible bots from the 200 combat-ready subset. Population-only entries and bots without a usable generated team are excluded.
2. Exclude the current opponent and recently matched opponents where possible. The human-opponent history is limited to five entries; the existing history-expiry path is used when the candidate pool is exhausted.
3. Calculate the similarity band from the player's normal Medal total:

~~~python
similar_band = max(50, int(player_medal * 0.20))
~~~

4. Divide candidates into easier, similar and harder categories using their normal Medal totals relative to that band.
5. Select categories with weights of 30% easier, 40% similar and 30% harder. Empty categories are omitted and the remaining weights are normalised.
6. Select a random candidate from the chosen category, then refresh its league and rank from its current normal Medal value.

Player level and team power are **not** matchmaking inputs. Team power affects the separate synthetic battle simulator, not the human player's opponent-selection band. The PvP difficulty slider changes the native progression profile used to generate a selected opponent's team; it does not change the Medal similarity calculation.

The separate Medal change calculation is in **pvp.py**. Do not confuse the matchmaking category weights with Medal reward calculations; they serve different purposes.

### Regenerating the persistent PvP bot roster

The one-off utility **developer/regenerate_pvp_bots.py** rebuilds the canonical PvP roster at **server/pvp_bots.json**. It is intended for deliberate maintenance or testing, not routine gameplay.

The current roster design is:

| Role | Count | Generated data |
| --- | ---: | --- |
| Combat-ready | 200 | League-based level, full generated team, equipment, bridge and combat statistics |
| Leaderboard-only | 2,800 | Identity, normal Medals, league/rank and league-based player level; no generated combat team |
| **Total** | **3,000** | Persistent leaderboard population |

The utility selects the 200 bots closest to the human player's normal Medal total (stable user-ID tie-break), then applies the same deterministic Gaussian Medal distribution used by the live PvP service. Its standard deviation is 15% of the player's normal Medal total, with a minimum of 50 Medals. The distribution is recentered on the player's Medal total and values are capped at 120,000.

The utility reads the human player's normal Medal value from **server/pvp_state.json**, preferring **updated.pvp.medal** and falling back to the defence snapshot's Medal item when needed. It does not use the human player's player level for matchmaking, bot-level assignment or the Medal distribution.

Every bot receives a deterministic player level based on its own resulting normal Medal league and position within that league. Current level ranges are:

| Normal Medal league | Bot player-level range |
| --- | ---: |
| Bronze 1 | 8–11 (70% level 8; 20% levels 9–10; 10% level 11) |
| Silver 3 | 8–30 |
| Silver 2 | 12–40 |
| Silver 1 | 18–52 |
| Gold 5 | 28–65 |
| Gold 4 | 38–78 |
| Gold 3 | 50–90 |
| Gold 2 | 65–99 |
| Gold 1 | 75–99 |
| Diamond 5 | 85–99 |
| Diamond 4 | 90–99 |
| Diamond 3 | 94–99 |
| Diamond 2 | 96–99 |
| Diamond 1 | 97–99 |

The level is stable for a given bot identity and league/Medal position. It is not dynamically increased during normal operation because the server does not simulate each bot's XP from missions, events, raids and other non-PvP activities.

#### Prerequisites and safety

- Run commands from the repository root using the project's Python environment.
- Set **LEGENDS_BINDATA_PATH** to the installed game's **WindowsRed\bindata** AssetBundle, or to its containing WindowsRed folder. The decoder resolves the bindata file when a containing folder is supplied.
- Ensure **server/pvp_bots.json** and **server/pvp_state.json** exist. Start the preservation server at least once if the roster or state has not yet been created.
- Stop the preservation server before a real regeneration. Do not allow the server to write the roster while the utility is running.
- The utility requires a valid normal Medal value in the saved PvP state. It does not accept a player-level override.
- A real regeneration creates a timestamped byte-for-byte backup beside the roster before replacing it.
- All bots are prepared and validated in memory before any write. The JSON file is replaced atomically.
- Validation checks the 3,000/200/2,800 population split, Medal/league consistency, league-based levels, absence of team fields on population bots, four-unit combat teams, attack/defence assignments, positive unit power and team-power totals.
- The utility preserves bot identities and other roster metadata, but recalculates the bot Medal distribution, league-based levels and combat teams. Do not treat it as a harmless team-only refresh.
- The utility does not edit account data, player profile data, Alliance state or **server/pvp_state.json**.

#### Commands

Set the bindata path in PowerShell (adjust the Steam installation path if necessary):

~~~powershell
$env:LEGENDS_BINDATA_PATH = "I:\SteamLibrary\steamapps\common\Star Trek Legends\StarTrek Steam\Star Trek_Data\StreamingAssets\AssetBundles\Windows\WindowsRed"
Test-Path "$env:LEGENDS_BINDATA_PATH\bindata"
~~~

The second command should return **True**.

First run a dry-run. This generates and validates the proposed roster but does not change files:

~~~powershell
python developer/regenerate_pvp_bots.py --dry-run
~~~

If validation succeeds and the report is as expected, stop the server and run:

~~~powershell
python developer/regenerate_pvp_bots.py
~~~

The utility displays a warning and requires the exact confirmation text **REGENERATE** before writing. A timestamped backup is created in the **server/** directory, named **pvp_bots.json.backup-YYYYMMDD-HHMMSS**. The script prints the backup path and the final population/team validation summary.

For a controlled development script, **--yes** skips the interactive confirmation. The **--power-modifier** option changes the generated combat-team progression profile; it does not alter the Medal distribution:

~~~powershell
python developer/regenerate_pvp_bots.py --power-modifier 1.1 --dry-run
~~~

Do not delete **pvp_bots.json** as a normal regeneration method. The dedicated utility preserves the existing roster identities, creates a backup and validates the replacement before writing.



## Other server configuration constants

PvP-specific configuration is defined in **pvp.py**. The Flask server imports and orchestrates these settings; the canonical population count is not defined in server.py.

| Constant | Current value | Purpose |
| --- | ---: | --- |
| PVP_LEADERBOARD_BOT_COUNT | 3,000 | Total persistent synthetic leaderboard entries. |
| PVP_ROLLING_COMBAT_BOT_COUNT | 200 | Combat-ready subset with generated teams. |
| PVP_COMBAT_MEDAL_DISTRIBUTION_SIGMA_RATIO | 0.15 | Gaussian standard deviation as a proportion of the player's normal Medals. |
| PVP_COMBAT_MEDAL_REBALANCE_THRESHOLD_RATIO | 0.10 | Rebalance threshold relative to the player's Medal total. |
| PVP_MATCH_REFRESH_COUNT | 3 | Number of refreshed matchmaking opponents. |
| PVP_MATCHED_HISTORY_LIMIT | 5 | Recent human-opponent history limit. |
| PVP_SYNTHETIC_STARTUP_BATTLES | 20 | Established-account startup simulation batch. |
| PVP_SYNTHETIC_BATTLES_PER_UPDATE | 5 | Normal bot-versus-bot batch size. |
| PVP_SYNTHETIC_INTERVAL_SECONDS | 900 seconds | Minimum interval between normal synthetic updates (15 minutes). |
| PVP_SYNTHETIC_ACTIVITY_REDUCED_DAYS | 2 | Inactivity threshold after which the normal batch is reduced. |
| PVP_SYNTHETIC_ACTIVITY_PAUSE_DAYS | 3 | Inactivity threshold after which normal simulation pauses. |
| PVP_DAILY_DEFENSE_ATTACK_COUNT | 20 | Maximum passive-defence results per UTC date. |
| PVP_PASSIVE_DEFENSE_MAX_DAYS | 4 | Maximum number of dates in one passive-defence cycle. |
| PVP_PASSIVE_DEFENSE_MAX_TOTAL | 80 | Maximum results in one passive-defence cycle. |
| PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE | 0.0 | Default probability of the human player losing a passive defence (0%). |
| PVP_SEASON_DURATION | 14 days | Local PvP season duration. |
| PVP_UNLOCK_LEVEL | 8 | PvP unlock threshold mirrored by the local implementation. |
| ALLIANCE_UNLOCK_LEVEL | 10 | Alliance unlock threshold mirrored by the local implementation. |

These are implementation settings, not claims about every original server-side rule. **Do not change PVP_UNLOCK_LEVEL or ALLIANCE_UNLOCK_LEVEL** without checking the corresponding client behaviour. They mirror the expected game thresholds and are not ordinary difficulty settings.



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
| logs/preservation_supervisor.log and logs/preservation_supervisor_mitm.log | Supervisor startup, shutdown, child-process monitoring and lifecycle messages. |
| logs/flask_server.log and logs/flask_server_mitm_test.log | Flask API server output for normal and MITM diagnostic sessions, respectively. |
| logs/https_endpoint.log and logs/https_endpoint_mitm_test.log | Local HTTPS endpoint service output for normal and MITM diagnostic sessions, respectively. |
| logs/mitmproxy_test.log | mitmdump output for the MITM diagnostic session. |
| logs/pvp_synthetic_battles.log | Timestamped records of locally simulated background bot-versus-bot battles; these are not player battles or original live-server records. |
| `%USERPROFILE%\\AppData\\LocalLow\\Tilting Point\\Star Trek\\Player.log` | Unity's game-player log, written separately from the preservation server logs. It can contain engine errors and diagnostic messages that the server-side logs do not capture. |
| captures/ | Timestamped MITM flow captures; potentially sensitive. |

### First-run file creation

The first time the preservation server is started, it prepares the local folders and data files it needs. This work can make the first launch take longer than later launches. The exact delay depends on the PC and the amount of data that needs to be generated.

The main items include:

- **Runtime folders:** the `server/` and `logs/` folders are created automatically if they do not already exist.
- **PvP data:** the server builds and saves its local PvP population when it is first needed. The roster contains 3,000 bot identities: 200 combat-ready bots, which receive generated teams, and 2,800 leaderboard-only entries. Team data is generated from the installed game's local bindata AssetBundle.
- **Persistent game state:** PvP state, season data and other feature state are saved locally as the relevant systems initialise and the game sends its first requests.
- **Player account data:** the launcher can create the initial preservation-server account file from an established player's Windows registry save. The game then supplies and updates account data through its normal API requests. Player profile data is also populated from available account, registry and client information.
- **Registry backups:** if a Star Trek Legends registry save exists, the launcher creates a permanent baseline backup and a rolling backup before starting the services. A genuinely new player with no registry save does not need these backups.
- **Logs:** launcher, service and transaction logs are created as the launcher and server run. Some feature-specific logs appear only after that feature has been used.

Not every file in the table is necessarily created during the same startup. Some are created only when the game first requests the relevant feature or when the player uses it. These files are local working data; they are not part of the original game installation or downloaded player ZIP.

Do not delete or edit persistent JSON state while the server is running. Make a separate copy before experimenting with state files or migration code. Registry backups, account snapshots, logs and MITM captures can contain sensitive information.

## Tests and bindata diagnostics

Before starting the server after making code changes, developers can run the complete unit-test suite from the repository root. The tests are kept in `developer/tests/`:

~~~powershell
python -m unittest discover -s developer/tests -v
~~~

This uses Python's built-in `unittest` test discovery to find and run the test modules in that directory. The verbose flag (`-v`) prints each test name and its result. A successful run ends with `OK`; failures or errors are reported in the terminal and should be investigated before relying on the changed functionality.

### GitHub Actions test workflow

The repository also has a GitHub Actions workflow named **Build Windows GUI launcher**. Pushes to the `main` branch trigger it when files covered by its path filters change. It can also be started manually with **Actions → Build Windows GUI launcher → Run workflow**, where that workflow is available on the selected branch.

The workflow has two independent jobs:

- **tests:** installs the server requirements and runs `python -m unittest discover -s developer/tests -v` on Windows with Python 3.12.
- **build:** checks Python syntax, validates required launcher assets, builds the Windows GUI executable, generates its SHA-256 checksum and assembles the player release ZIP.

The test job currently has `continue-on-error: true`, so it is non-blocking. A test failure is reported by the **tests** job but does not prevent the separate **build** job from completing. The latest public workflow run completed successfully for both jobs, but the test job remains non-blocking until its reliability has been established over further runs. **Check the tests job itself rather than relying only on the overall workflow result or the build result.** A successful build does not prove that the unit tests passed.

The workflow's test job is an additional automated check, not a replacement for running the suite locally or testing the game. The local test command above remains the direct way to validate the current checkout and Python environment.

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

## PvP bot population and synthetic activity

The persistent PvP roster contains 3,000 entries: 200 combat-ready bots and 2,800 lightweight leaderboard-only entries. The combat-ready subset is used for active matchmaking and passive-defence attackers. Population-only entries do not receive generated teams and must not be selected for combat.

See [PvP Bot Population and Synthetic Activity](PVP_BOT_SYSTEM.md) for the architecture, current configuration, seasonal scoring rules, audit findings and relevant tests.

Key operational details:

- Active bot-versus-bot simulation normally runs in batches of five, no more frequently than every 15 minutes.
- After more than two days without game activity, the normal batch is reduced to one; after more than three days it pauses.
- An established-account startup has a separate forced batch of 20 battles.
- Bot Season Points from synthetic battles are capped at the human player's current Season Points. Synthetic activity does not modify the human player's normal Medals or Season Points.
- Passive defence is a separate startup process. Its cycle is bounded to at most 20 results per UTC date, four UTC dates and 80 results total. It does not replay an unlimited backlog of historical dates.
- Pending unread/unclaimed passive-defence logs are protected from ordinary log pruning. Their retention is not currently hard-capped.

Pending unread/unclaimed defence results are protected from ordinary resolved-log pruning; long-term retention is still a separate consideration.
