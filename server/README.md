# Server data

This folder holds machine-local data used by the Legends Preservation Server. The application creates the folder automatically when required.

The files in this folder are generated or maintained during normal use. They preserve local player, Alliance, PvP and store state between sessions. Keep them with your local installation if you want to retain that state. They are not part of the public source release and should not be shared publicly.

## Files

| File | Purpose |
| --- | --- |
| `account.json` | Stores the locally maintained account information used by the preservation server. It contains account data required by certain server features and should be retained between sessions. |
| `user_data.json` | Stores the local player profile information supplied by the game client and maintained by the server. |
| `pvp_state.json` | Stores persistent PvP state and battle/history information. |
| `pvp_season.json` | Stores the local PvP season state, including the active season information. |
| `pvp_bots.json` | Stores the generated local PvP opponent roster and its progression data. |
| `alliance_local.json` | Stores the local Alliance membership, raid, activity and reward state. |
| `alliance_archive.json` | Retains previous Alliance information and history so it can be preserved when the local Alliance changes. |
| `alliance_bots.json` | Stores generated Alliance bot profiles, progression and activity data. |
| `rotation_state.json` | Stores the current Alliance Store offer-rotation state so the rotation can persist between sessions. |
| `rotation_secret.key` | Stores the private local key used by the Alliance Store rotation. Keep this file private and do not share or commit it. |
| `server_state.json` | Stores server lifecycle timestamps, including the most recent startup, shutdown and recorded game-client activity. |
| `store_local.json` | Legacy Alliance Store rotation state. It may be read when migrating older local data to the current rotation-state format; the migration process removes it after successful migration. |

Some files are created only after the relevant game feature has been used. Temporary `.tmp` files may briefly appear while the server safely writes updated state. Developer maintenance tools may also create timestamped roster backup files.

## Keeping and backing up this data

- Keep the contents of this folder between sessions. Deleting files can reset the corresponding local feature state or remove saved history.
- Stop the game and preservation server before manually copying, replacing or restoring files.
- Before experimenting with local data, make a separate copy of the folder.
- Do not edit JSON files while the server is running; the server may overwrite your changes.
- Treat the contents as private player data. Review and redact them before sharing any file for troubleshooting.
- Never publish `rotation_secret.key`, account information or unredacted local state files.

The Windows Registry save backups are stored separately in `savegamebackups/`; see that folder's README for details.
