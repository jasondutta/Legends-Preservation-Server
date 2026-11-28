# 6. Download and executable verification (Windows)

These checks are optional, but recommended. They let you check that the files you downloaded match the checksums published with the release.

You will check two things:

1. The ZIP file you downloaded.
2. The launcher (EXE) after you have extracted the ZIP.

You do not need to install anything extra. Windows includes PowerShell, which can calculate SHA-256 checksums and compare them automatically.

Uppercase and lowercase letters in a checksum are treated as identical, so the letter case does not need to match.

## Before you start: open PowerShell in a folder

For each check, open PowerShell in the folder that contains both files needed for that check.

1. Open File Explorer.
2. Go to the correct folder (the ZIP download folder for the first check, or the extracted release folder for the second check).
3. Click an empty space in the folder so that no file or folder is selected.
4. Hold down Shift on your keyboard.
5. While holding Shift, right-click the empty space.
6. Select Open PowerShell window here.

On Windows 11, you may need to select Show more options before you can see Open PowerShell window here.

A PowerShell window will open. Copy and paste the complete command from the relevant section below, then press Enter. These commands are written for PowerShell; if you use Windows Terminal, make sure its active tab is running PowerShell.

## 1. Verify the downloaded ZIP file

Do this before extracting the ZIP.

### What you need

Make sure these two files are in the same folder:

- The release ZIP, for example `Legends-Preservation-Server-v1.0.0.zip`.
- Its matching checksum file, `Legends-Preservation-Server-v1.0.0.zip.sha256`.

Both files are available from the GitHub Releases page. The small `.sha256` file contains the expected SHA-256 checksum for the ZIP.

### Run the verification command

Open PowerShell in the folder containing both files, then copy and paste this entire command:

~~~powershell
$expected = (Get-Content .\Legends-Preservation-Server-v1.0.0.zip.sha256).Split(' ')[0].Trim()
$actual = (Get-FileHash .\Legends-Preservation-Server-v1.0.0.zip -Algorithm SHA256).Hash
Write-Host "Expected SHA-256: $expected"
Write-Host "Actual SHA-256:   $actual"
if ($actual -eq $expected) {
    Write-Host "SUCCESS: SHA-256 hashes match. The ZIP file is verified." -ForegroundColor Green
} else {
    Write-Host "WARNING: SHA-256 hashes do not match. Do not use this ZIP file." -ForegroundColor Red
}
~~~

If your ZIP has a different version number, replace the example version number in both filenames in the command.

### What the command does

- Reads the expected checksum from the `.sha256` file.
- Calculates the ZIP file's SHA-256 checksum.
- Prints both values so you can inspect them yourself.
- Compares the values automatically.

If the checksums match, PowerShell displays a green SUCCESS message. If they do not match, it displays a red WARNING message.

If you see a warning, do not extract or use that ZIP. Download both files again and repeat the check. If they still do not match, report the problem on the project's GitHub page.

## 2. Verify the extracted launcher (EXE)

Only do this after the ZIP has passed the first check and you have extracted it.

### What you need

Make sure these two files are in the same extracted folder:

- `Legends-Preservation-Server.exe`
- `SHA256SUMS.txt`

The `SHA256SUMS.txt` file contains the expected checksum for the launcher.

### Run the verification command

Open PowerShell in the extracted folder, then copy and paste this entire command:

~~~powershell
$line = Get-Content .\SHA256SUMS.txt | Where-Object { $_ -match 'Legends-Preservation-Server\.exe$' } | Select-Object -First 1
$expected = ($line -split '\s+')[0].Trim()
$actual = (Get-FileHash .\Legends-Preservation-Server.exe -Algorithm SHA256).Hash
Write-Host "Expected SHA-256: $expected"
Write-Host "Actual SHA-256:   $actual"
if ($expected -and $actual -eq $expected) {
    Write-Host "SUCCESS: SHA-256 hashes match. The executable is verified." -ForegroundColor Green
} else {
    Write-Host "WARNING: SHA-256 hashes do not match. Do not use this executable." -ForegroundColor Red
}
~~~

### What the command does

- Finds the launcher entry in `SHA256SUMS.txt` and reads its expected checksum.
- Calculates the executable's SHA-256 checksum.
- Prints both values so you can inspect them yourself.
- Compares the values automatically.

If the checksums match, PowerShell displays a green SUCCESS message. If they do not match, or the launcher entry cannot be found in `SHA256SUMS.txt`, it displays a red WARNING message.

If you see a warning, do not run the launcher. Download and extract the release again. If the checksums still do not match, report the problem on the project's GitHub page.

## Optional: test that the warning works

You can check that the commands detect an incorrect checksum:

1. Open the relevant checksum text file in Notepad (`.zip.sha256` for the ZIP check, or `SHA256SUMS.txt` for the EXE check).
2. Temporarily change one character in the checksum value and save the file. Do not change the ZIP or EXE itself.
3. Run the corresponding PowerShell command again. It should display a red WARNING message.
4. Close Notepad without saving any further changes, or restore the original checksum file by downloading it again.

Make sure the original, unmodified checksum file is restored before relying on the verification result.

## What if both checks pass?

If both checks display SUCCESS:

- The ZIP matches the checksum published alongside that release.
- The launcher matches the checksum included inside the ZIP.

A matching checksum confirms that the file has not changed compared with the published checksum. It does not replace normal Windows security precautions. Only download releases from the official [Legends Preservation Server GitHub Releases page](https://github.com/jasondutta/Legends-Preservation-Server/releases).
