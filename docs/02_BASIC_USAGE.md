# 2. Basic usage

This guide explains how to use the Legends Preservation Server launcher. You do not need to write or edit Python code, but Python must be installed because the launcher runs the server scripts in the background.

## Prepare and open the player release

Complete the steps in [1. Installation](01_INSTALLATION.md) before opening the launcher. In particular:

- Install Python 3.10 or newer.
- Add the preservation-server hostname to the Windows hosts file.
- Generate and trust your own local HTTPS certificate.
- Download and extract the player ZIP.
- Run **Set Up Legends Preservation Server.bat** once to install the Python requirements into the local .venv folder.

After setup completes, double-click **Legends-Preservation-Server.exe**. You do not need to open Command Prompt, run Python commands or edit code for normal play.

**Small displays:** The launcher supports vertical scrolling when the full interface does not fit on screen. Use the mouse wheel while the pointer is over the launcher, or use the scrollbar on the right, to reach controls further down the window. You can also maximise the launcher window if you prefer.

**Do not download the source repository for normal play.** Use the separate player release ZIP. You must already have Steam and Star Trek Legends installed.

## Before starting

- Make sure Steam is running.
- Make sure Star Trek Legends is installed.
- Complete the one-time setup in [1. Installation](01_INSTALLATION.md).
- Keep the preservation server in a normal folder where Windows allows it to create files. Avoid `C:\Program Files\`.

## Player account

When the GUI opens, it checks this Windows registry location:

~~~text
HKEY_CURRENT_USER\SOFTWARE\Tilting Point\Star Trek
~~~

The launcher reads it locally and displays selected values: player level, Latinum balance, number of game sessions and last game session date/time when available. It does not show the full save-data blob or internal device/session identifiers.

The status can indicate that account data was detected, the registry key is missing, account details are incomplete, or Windows could not read the registry.

The preservation server has its own local account file, `server/account.json`. When an established game account (player level above 1) is installing the preservation server for the first time, the launcher can construct this initial file from the account data already stored in the Windows registry. The game's subsequent `user.save_account_data` request updates it with the account object supplied by the game. The account file is not included in the download.

### First-time preservation-server setup

The launcher distinguishes between an **existing preservation-server save** and an **existing Star Trek Legends game account**. A player can have played Star Trek Legends before but still be installing the preservation server for the first time.

- If a valid `server/account.json` already exists, the launcher uses that existing preservation-server save.
- If no preservation account exists and the registry reports a player level above 1, the launcher recognises an established game account and reconstructs the initial `server/account.json` from the registry, including its account-data payload. The initial file uses `localVersion: 1`; the registry's `newUser` value is preserved as stored.
- If registry information is inconclusive (including player level 0 or 1), the launcher asks: **Is this a brand-new Star Trek Legends player?**
  - Select **Yes** only if you have never played Star Trek Legends before and are starting a new game account.
  - Select **No** if you have played Star Trek Legends before and are installing the preservation server for the first time. This applies even if Windows or the PC is new. The registry must still contain your existing game data for this route to continue.
  - The recorded session count is shown as supporting information, but is not used by itself to decide. A returning player at level 1 or below cannot use the automatic registry reconstruction path, so their existing account data must be present in the registry and will be handled through the returning-player setup.
- If the registry key is missing, a genuinely new game player can select **Yes** and continue. A returning game player must restore their own registry backup first; selecting **No** without a registry save cancels startup.
- If an existing `server/account.json` is empty, invalid or unreadable, startup is cancelled. The file is never silently replaced.

### Automatic registry backups

The preservation server protects the game's Windows registry save independently of its server-side files.

- The first successful server launch creates a **permanent baseline backup** in `savegamebackups/permanent/`. It is not included in automatic rotation.
- Each server launch creates a new **rolling backup** in `savegamebackups/rolling/`.
- The rolling folder keeps the 10 most recent valid exports. Older exports are removed only after a new backup has been created and checked.
- Filenames include the date, time and player level. If the level cannot be read, the filename uses `Level_Unknown`.
- Registry exports contain private account and device information. Keep them on your PC and do not share them publicly.
- If a registry save exists, both the permanent baseline and the new rolling backup must be created and validated before the preservation server starts. If either backup fails, startup is cancelled and the failure is recorded in the launcher and server transaction logs.
- If no game registry save exists, no registry backup is required. This is normal for a genuinely new game player.

### Export player backup

Select **Export player backup…** to save another copy of the complete Star Trek Legends registry key as a .reg file. This includes registry values that are not displayed in the GUI.

### Check and Import Backup

Select **Check and Import Backup…** and choose a permanent, rolling or manually exported Star Trek Legends .reg file.

The launcher compares information it can read from the backup with your current game save. This comparison is only a guide: importing the file replaces the complete game registry key, including values that are not shown.

Before importing, the launcher creates a safety backup of the current registry. If the restore cannot be verified, it attempts to put the previous data back. If the safety backup cannot be created, the restore is cancelled.

Close Star Trek Legends and stop the preservation server before restoring a backup. Restart the game afterwards so it reads the restored save. Never share registry backups publicly.

## Game installation

This tells the launcher where Star Trek Legends is installed. It tries to find the Steam installation automatically. If the path is wrong, select **Browse…** and choose the game installation folder, not the top-level Steam library folder.

The launcher checks for the local bindata AssetBundle before starting.

## Why the game needs HTTPS and a certificate

Star Trek Legends expects its endpoint configuration to come from an HTTPS server. That configuration tells the game where to find the services and asset bundles it should use.

The original endpoint hostname is redirected to your own PC through the Windows hosts file. The preservation server then provides the expected endpoint configuration locally, using its own HTTPS service. The game still expects HTTPS even though the server is running on the same computer.

The certificate and matching private key allow the local HTTPS service to establish that connection. Windows must trust the certificate so that the connection can be validated. This is why each player must create and trust their own certificate pair; it is a requirement of the game's expected connection, not an optional security feature.

## HTTPS certificate folder

The selected folder must contain **cdn0.crt** and **cdn0.key**. The installation guide creates these in Documents\Legends Preservation Server\cert. Use **Browse…** to select that folder if the launcher is pointing somewhere else. The certificate and private key must match. Keep **cdn0.key** private and do not share it.

## Opponent difficulty

There are two separate sliders:

- **PvP battles** changes the progression profile used for generated PvP opponents.
- **Alliance raids** changes the progression profile used for generated Alliance raid opponents.

Both range from 0.5× to 1.5×. The default is 1.0×.

The setting changes which native opponent progression profile the server uses. For example, a level 72 player at 0.5× requests a profile around level 36. That profile affects opponent characters, gear and other progression values.

A higher setting can create much tougher opponents. Try the default first and adjust it if battles are too hard or too easy.

## Alliance setup and lifecycle

Alliance creation unlocks at **account level 10**. The local server creates a new Alliance only when you explicitly choose **Create** in the game's Alliance menu. Choose an Alliance name, public or private type, minimum level and emblem, then confirm. You become its Leader and the server adds **29 computer-controlled members**, giving the Alliance 30 members in total.

**If you are a new player:** once your account reaches level 10, create an Alliance using the steps above. The server creates the 29 bot members as part of that action. They are not added automatically before you create the Alliance.

**If you are returning to the game:** if your account already belongs to an Alliance, that Alliance is preserved. You can continue using it, but its existing members are not controlled by the preservation server and will not carry out simulated raid attacks or fight on your behalf. If you want the 29 computer-controlled members, first choose to leave your existing Alliance, then create a new local one.


When you leave an Alliance, the server archives its state and bot roster before clearing the active Alliance. The archive is retained as local history; it is not an Alliance that you can search for or rejoin through the local server.

When you leave:

- The current Alliance and its bot roster are saved to `server/alliance_archive.json`.
- The active Alliance is cleared, allowing you to create another one.
- The archived Alliance is kept as local history. It is not available to search for or rejoin through the local server.
- Each subsequent departure adds another entry to the archive; previous entries are retained.

Keep `server/alliance_archive.json` with your other local server data if you want to preserve your former Alliance histories. It is runtime data and should not be shared publicly.

You can also manage the generated members from the Alliance roster. Promoting a bot to Officer changes its displayed rank, but does not give it additional behaviour or abilities. Kicking a bot removes it permanently from that Alliance: it will not attempt to rejoin, and the server will not replace it. If you kick all 29 bots, your Alliance remains with you as its only member.

## Alliance Store rotation key

The launcher creates a local secret that keeps the Alliance Store's shuffled offers consistent when the server restarts. It affects the **Alliance Store only**, not the main Quark Store.

You do not need to generate the key manually. The launcher creates it automatically the first time you start the preservation server. Until then, the launcher may show **Alliance Store key not generated**; this is normal during initial setup.

The key is stored in `server/rotation_secret.key`. Select **Regenerate key** only when the game and preservation server are not running. This starts a new shuffled Alliance Store rotation the next time the server starts.

Keep the key private. Do not regenerate it unless you want to reset the Alliance Store rotation.

## Start server options

### START PRESERVATION SERVER

This is the normal button for playing the game. The launcher:

1. Starts the local game API.
2. Starts the local HTTPS service.
3. Checks that both services are ready.
4. Asks Steam to launch Star Trek Legends, if automatic Steam launch is enabled.

The progress bar shows startup progress, while the status message reports the current stage — for example, starting the services or confirming that the server is ready. When the game exits, the status message also reports the shutdown stages and confirms when the preservation services have stopped.

**First launch may take a little longer.** The first time you start the preservation server, it needs to prepare and create several files and folders that it uses to run the game locally. If **Automatically start Star Trek Legends from Steam** is enabled, this may mean you wait a little longer before the game opens. The delay depends on your PC. This is normal: once the initial files have been created, later starts should be noticeably quicker.

Steam should then open the game if automatic launch is enabled. If it does not, check the startup log and try launching the game manually from Steam after confirming that the services are running.

### Launcher checkboxes

Two checkboxes in the **Start server** section control the launch and GUI behaviour:

- **Automatically start Star Trek Legends from Steam:** When enabled, the launcher sends the Steam launch request after the local game API and HTTPS services have started and passed their readiness checks. When disabled, start the game manually from Steam once the launcher reports that the services are ready.
- **Automatically close the launcher GUI when game ends:** The preservation services always shut down automatically when Star Trek Legends exits. When this option is enabled, the launcher GUI also closes after shutdown. When disabled, the GUI remains open so you can review the logs or start another session.

When using **MITM DIAGNOSTICS**, the capture is automatically saved and closed before the local services shut down. The GUI then closes or remains open according to the second checkbox.

### MITM DIAGNOSTICS

Most players should **not** use this button. It is for troubleshooting when the project maintainer asks you to collect diagnostic information.

This mode records the game's HTTP traffic in a .mitm capture file in `captures/`. It uses a separate diagnostic port arrangement so it can capture enough information. You do not need to change the game's endpoint settings.

This diagnostic mode requires mitmproxy. It is not needed for normal gameplay. If you have been asked to run it, follow the specific instructions from the project maintainer.

A capture can contain account identifiers, authentication data and private game traffic. Only make one when asked to troubleshoot, and send it privately. Do not post it publicly.

## Startup log

The panel on the right shows messages from the launcher and services. It can show startup progress, whether services have started, the Steam launch request, errors and shutdown messages. The messages are also saved in `logs/`.

- **Clear log** clears only the text currently shown in the GUI. It does not delete saved log files.
- **Copy log** copies the visible log text to the clipboard.
- **Open logs folder** opens the local logs folder in File Explorer.


### Online Connection Failed

If the game displays the **Online Connection Failed** message, this does not necessarily mean it is attempting to connect to the original game servers.

The message is a generic error displayed when the game cannot successfully complete a required API request. The preservation server may still be running and responding to other requests; a failure affecting one request or feature can be enough to trigger this message.

If it happens, restart the game and try again. If the message appears again, contact the project developer and explain what you were doing immediately before it appeared. The server transaction log may help identify the request that failed.

### Reporting an Error

If the game repeatedly displays the **Online Connection Failed** message after restarting, please report the problem by [creating a new issue on the project's GitHub page](https://github.com/jasondutta/Legends-Preservation-Server/issues).

Include a description of what you were doing when the error appeared, which feature you were using, and whether the problem happens consistently.

Please do not include personal information, passwords, account credentials, authentication tokens, or other sensitive information in your report.

## If something goes wrong

These files can help explain what happened:

| Log category | Files and contents |
| --- | --- |
| Launcher | `logs/launcher.log` (normal) / `logs/launcher_mitm.log` (diagnostic) — launcher messages. |
| Supervisor | `logs/preservation_supervisor.log` (normal) / `logs/preservation_supervisor_mitm.log` (diagnostic) — service startup, monitoring and shutdown. |
| Game API | `logs/flask_server.log` (normal) / `logs/flask_server_mitm_test.log` (diagnostic) — game API messages and Python errors. |
| HTTPS | `logs/https_endpoint.log` (normal) / `logs/https_endpoint_mitm_test.log` (diagnostic) — HTTPS service messages and errors. |
| Transactions | `logs/server_transactions.log` — game API request/response summaries and server diagnostics. |
| Diagnostic proxy | `logs/mitmproxy_test.log` — MITM proxy messages (diagnostic mode only). |
| Synthetic PvP battles | `logs/pvp_synthetic_battles.log` — timestamped records of background bot-versus-bot battles simulated by the local server. These are not the player's own battles or records from the original live servers. |
| Captures | `captures/*.mitm` — captured HTTP traffic (diagnostic mode only). |

Star Trek Legends also writes a separate Unity engine log, independently of the preservation server. This can contain additional game-engine errors or diagnostic messages that are not present in the server logs. On Windows, it is located at:

```text
%USERPROFILE%\AppData\LocalLow\Tilting Point\Star Trek\Player.log
```

If you contact the project maintainer, explain what you were doing when the problem appeared and include relevant log messages. The Unity `Player.log` can be useful alongside the preservation server logs when investigating game-side problems. Review log contents before sharing them, as they may contain private information. Do not send registry backups, private keys or MITM captures unless specifically requested through a private channel.

For an overview of the preserved gameplay systems, see [3. Features](03_FEATURES.md). For version history and notable changes, see the [CHANGELOG](../CHANGELOG.md).

Developers who want to inspect or change the code should use the [source repository](..) and read the [Developer guide](../developer/ADVANCED_USAGE.md). Normal players should use the packaged download from the [Releases page](https://github.com/jasondutta/Legends-Preservation-Server/releases).
