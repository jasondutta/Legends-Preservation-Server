# Log files

This folder contains text logs produced by the launcher and the local preservation services. The application creates the folder automatically.

Logs are useful when diagnosing startup failures, API errors, service shutdowns and other problems. They are plain text and can be opened with Notepad or another text editor.

## Log files

| File | Created by | Contents |
| --- | --- | --- |
| `launcher.log` | Launcher GUI | Launcher activity and visible service output during a normal session. |
| `launcher_mitm.log` | Launcher GUI | Launcher activity and visible service output during a MITM diagnostic session. |
| `preservation_supervisor.log` | Normal supervisor | Service startup, shutdown, game-process monitoring and lifecycle messages. |
| `preservation_supervisor_mitm.log` | Diagnostic supervisor | Startup, shutdown and monitoring messages for a MITM diagnostic session. |
| `flask_server.log` | Flask API service | Game API server output and Python errors during a normal session. |
| `flask_server_mitm_test.log` | Diagnostic Flask API service | Game API server output and Python errors during a MITM diagnostic session. |
| `https_endpoint.log` | HTTPS endpoint service | Local HTTPS endpoint service output and errors during a normal session. |
| `https_endpoint_mitm_test.log` | Diagnostic HTTPS endpoint service | HTTPS endpoint service output and errors during a MITM diagnostic session. |
| `server_transactions.log` | Flask API service | API request and response summaries, command names, API error details, HTTP status and transaction diagnostics. |
| `mitmproxy_test.log` | mitmdump | Proxy output from a MITM diagnostic session. |
| `pvp_synthetic_battles.log` | Background PvP simulator | Timestamped records of locally simulated bot-versus-bot battles, including the outcome and attacker/defender progression details. These are not player battles or original live-server records. |

Not every file will exist. Diagnostic log files are created only when the corresponding diagnostic session is run. Logs are appended to across sessions rather than being a complete record of only the latest launch.

## Reading the logs

1. Open the relevant file in a text editor.
2. Start with the end of the file to see the most recent messages.
3. Check the timestamp and look for entries around the time the problem occurred.
4. For an in-game API failure, also inspect `server_transactions.log`. It records the command being processed and distinguishes an API-level error from the HTTP status.
5. If several services failed to start, check the supervisor log first, then the log for the service it reports as having failed.

You can also view the most recent lines in PowerShell from the project folder:

```powershell
Get-Content .\logs\server_transactions.log -Tail 100
```

Replace the filename with the log you want to inspect. Add `-Wait` to follow new lines as they are written.

The Unity game log is stored separately at:

```
%USERPROFILE%\AppData\LocalLow\Tilting Point\Star Trek\Player.log
```

That file can contain game-side errors which do not appear in the preservation server logs.

## Privacy

Logs can contain player identifiers, request details, local paths and other private diagnostic information. Review and redact them before sharing. Do not post unredacted logs, authentication information, registry backups or MITM captures in public issues.
