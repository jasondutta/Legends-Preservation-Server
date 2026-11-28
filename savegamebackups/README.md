# Windows Registry save backups

This folder contains backups of the Windows Registry data used by Star Trek Legends. The backup system creates the folder and its subfolders automatically when a backup is made.

These backups are separate from the JSON files in `server/`. They are standard Windows Registry Editor `.reg` exports of:

```
HKEY_CURRENT_USER\SOFTWARE\Tilting Point\Star Trek
```

## Folder structure

```
savegamebackups/
├── permanent/
│   └── <first-valid-baseline>.reg
└── rolling/
    ├── <most-recent-export>.reg
    └── ... up to ten valid exports
```

- **permanent/** holds the first valid baseline backup. It is retained between launches and is not part of the rolling retention limit.
- **rolling/** receives a new export for each server launch through the normal launcher workflow. The ten newest valid rolling exports are retained. Older exports are removed only after a new export has been created successfully.
- Before the launcher imports a selected backup, it creates an additional rolling safety backup of the current registry. If that safety backup cannot be created, the restore is cancelled.

Filenames include the date, time and player level when available. If the level cannot be read, the filename uses `Level_Unknown`.

## Restoring a backup

Use the launcher's **Check and Import Backup…** action rather than importing a file manually.

1. Close Star Trek Legends and stop the preservation server.
2. Select **Check and Import Backup…** in the launcher and choose the backup file.
3. Review the comparison and confirm the restore when ready.
4. Allow the launcher to verify the imported registry values.
5. Restart the game so it reads the restored save.

The launcher creates a safety backup before importing. If it cannot create that backup, it cancels the restore. Keep separate copies of important backups before performing manual file operations.

The launcher's **Export player backup…** action can also save a separate `.reg` file to a location you choose.

## Privacy and handling

Registry exports contain private player, account and device information. Keep them on your own computer.

- Never commit registry backups to Git.
- Do not attach them to public bug reports or share them publicly.
- Share a backup privately only if the project maintainer specifically requests it and you understand what it contains.
- Do not edit a backup unless you know exactly which registry values you are changing.
