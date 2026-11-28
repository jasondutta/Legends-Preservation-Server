# 6. Download and executable verification (Windows)

These checks are optional. They let you check that the files you downloaded match the files published with the release.

You will check two things:

1. The ZIP file you downloaded.
2. The launcher (EXE) after you have extracted the ZIP.

You do not need to install anything extra. Windows already includes the PowerShell command used for these checks.

## Before you start: open PowerShell in a folder

For each check, open PowerShell in the folder that contains the file you are checking.

1. Open File Explorer.
2. Go to the correct folder (the ZIP download folder for the first check, or the extracted release folder for the second check).
3. Click an empty space in the folder so that no file or folder is selected.
4. Hold down Shift on your keyboard.
5. While holding Shift, right-click the empty space.
6. Select Open PowerShell window here.

On Windows 11, you may need to select Show more options before you can see Open PowerShell window here.

A PowerShell window will open. You can now type or paste the command shown in the relevant section below.

## 1. Check the downloaded ZIP file

Do this before extracting the ZIP.

### What you need

Make sure these two files are in the same folder:

- The release ZIP, for example Legends-Preservation-Server-v1.0.0.zip.
- Its matching checksum file, ending in .zip.sha256.

The checksum file is a small text file supplied alongside the ZIP on the GitHub Releases page. It contains the correct SHA-256 value for that ZIP.

### Calculate the ZIP's checksum

1. Open PowerShell in the folder containing the ZIP, following the instructions above.
2. Type or paste this command. Replace the example filename if your ZIP has a different version number:

~~~powershell
Get-FileHash .\Legends-Preservation-Server-v1.0.0.zip -Algorithm SHA256
~~~

3. Press Enter.
4. PowerShell will show a long value next to Hash.
5. Open the matching .zip.sha256 file in Notepad.
6. Compare the value in Notepad with the Hash value shown in PowerShell.

The two values must match exactly. It does not matter if the letters are shown in upper-case or lower-case.

If the values do not match, do not extract or use that ZIP. Download it again and check once more. If it still does not match, report the problem on the project's GitHub page.

## 2. Check the extracted launcher (EXE)

After the ZIP has passed the first check, extract it. The extracted folder should contain both:

- Legends-Preservation-Server.exe
- SHA256SUMS.txt

The SHA256SUMS.txt file contains the published checksum for the launcher.

### Calculate the launcher's checksum

1. Open File Explorer and go to the extracted release folder.
2. Open PowerShell in that folder, following the instructions at the top of this guide.
3. Type or paste:

~~~powershell
Get-FileHash .\Legends-Preservation-Server.exe -Algorithm SHA256
~~~

4. Press Enter.
5. Open SHA256SUMS.txt in Notepad.
6. Compare the long value next to Hash in PowerShell with the value in SHA256SUMS.txt.

The two values must match exactly. It does not matter if the letters are shown in upper-case or lower-case.

If the values do not match, do not run the launcher. Download and extract the release again. If the values still do not match, report the problem on the project's GitHub page.

## What if the checks match?

If both checks match:

- The ZIP matches the checksum published for that release.
- The launcher matches the checksum included with that release.

A matching checksum confirms that the file has not changed compared with the published checksum. It does not replace normal Windows security precautions, and you should only download releases from the official [Legends Preservation Server GitHub Releases page](https://github.com/jasondutta/Legends-Preservation-Server/releases).
