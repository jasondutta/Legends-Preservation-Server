# 1. Installation (Windows)

This guide prepares Windows for the Legends Preservation Server. It is written for players, not developers.

> **You must already own and have the Windows Steam version of Star Trek Legends installed.** The preservation server does not include the game or its proprietary files.

Complete these steps in order. You will install Python, redirect the game's endpoint hostname to your PC, create your own HTTPS certificate, then download and set up the preservation server.

## Before you begin

You will need:

- A Windows PC.
- Steam and Star Trek Legends installed.
- Permission to make the one-time Windows hosts-file and certificate changes described below.
- An internet connection while installing Python and the preservation server's Python packages.

## 1. Install Python

The launcher is a Windows EXE, but it starts the preservation server's Python scripts in the background. Python must therefore be installed on your computer.

1. Open the official [Python downloads for Windows](https://www.python.org/downloads/windows/).
2. Download a current 64-bit Python 3 release.
3. Run the installer.
4. On the first installer screen, enable **Add python.exe to PATH**.
5. Select **Install Now** and allow the installation to finish.

The preservation server requires **Python 3.10 or newer**. You do not need to open Python or learn how to use it. The setup file supplied with the player release will install the server's packages automatically in its own isolated environment.

If Python was already installed but was not added to PATH, rerun the Python installer and enable the PATH option, or use its Modify option.

## 2. Configure the Windows hosts file

The game requests its endpoint settings from the original game hostname. Windows must direct that hostname to your own PC instead.

1. Open Notepad as administrator.
2. Select **File → Open**.
3. Open:

~~~text
C:\Windows\System32\drivers\etc\hosts
~~~

4. Change the file filter to **All files** if the hosts file is not visible.
5. Add this line at the end:

~~~text
127.0.0.1 cdn0.client-files.proj-red.emeraldcitygames.ca
~~~

6. Save the file.

This tells Windows to send the game's endpoint-configuration request to the preservation server running on your PC. To undo the change, open the hosts file as administrator and remove the line. Do not add other hostnames unless a project update instructs you to.

## 3. Create your local HTTPS certificate

**The game expects its endpoint configuration to be delivered over HTTPS.** The preservation server provides that configuration locally, so it must also run a local HTTPS service. Your own certificate and matching private key allow that local service to establish the HTTPS connection.

Each player creates their own certificate pair. The project does not distribute a shared certificate or private key.

The launcher expects these exact filenames:

- **cdn0.crt** — the certificate.
- **cdn0.key** — the matching private key.

### Install or check OpenSSL

To open PowerShell, use File Explorer:

1. Navigate to a folder you can easily find, such as the folder where you extracted the preservation server.
2. Make sure no files or folders are selected.
3. Hold **Shift** on your keyboard, then right-click an empty area inside the folder.
4. Select **Open PowerShell window here**. (If Windows 11 hides this option, select **Show more options** first.)

PowerShell will open in that folder. Keep the same window open while completing the certificate commands below.

This one-time step uses OpenSSL to generate the certificate. Open PowerShell and run:

~~~powershell
openssl version
~~~

If Windows says that openssl is not recognised, install the official Windows build from [OpenSSL Corporation's installer releases](https://github.com/openssl/installer/releases). For most Windows PCs, choose the current **x64 Visual Studio** installer, run it and enable the option to add OpenSSL to PATH. Then open a new PowerShell window and run `openssl version` again. OpenSSL is separate from Python.

### Generate the certificate and private key

Create the certificate folder in your Documents folder. Keeping it outside the application folder means it will remain in place if you later replace or update the preservation-server download.

Open PowerShell and run:

~~~powershell
$certFolder = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Legends Preservation Server\cert'
New-Item -ItemType Directory -Force $certFolder | Out-Null
openssl req -x509 -newkey rsa:2048 -sha256 -days 825 -nodes -keyout "$certFolder\cdn0.key" -out "$certFolder\cdn0.crt" -subj "/CN=cdn0.client-files.proj-red.emeraldcitygames.ca" -addext "subjectAltName=DNS:cdn0.client-files.proj-red.emeraldcitygames.ca" -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign" -addext "extendedKeyUsage=serverAuth"
~~~

This creates the certificate and key in:

~~~text
Documents\Legends Preservation Server\cert\
~~~

The files are for this local preservation setup, not for a public website.

### Trust the certificate in Windows

Windows must trust the certificate for the local HTTPS connection to be validated. In the same PowerShell window, run:

~~~powershell
certutil -user -addstore Root "$certFolder\cdn0.crt"
~~~

Only trust a certificate you generated for this local setup. Do not install an unknown certificate sent to you by someone else.

To remove it later, open **certmgr.msc**, go to **Trusted Root Certification Authorities → Certificates**, find the certificate for cdn0.client-files.proj-red.emeraldcitygames.ca and remove it.

**Keep cdn0.key private. Never upload it or share it.** The certificate and key must remain together in the same folder.

## 4. Download the player release

Open the [Legends Preservation Server Releases page](https://github.com/jasondutta/Legends-Preservation-Server/releases) and download the latest player ZIP.

Do not download the source-code ZIP for normal play. The player package contains the launcher and the Python files it needs.


## 5. Extract the release

Extract the ZIP to a folder that is easy to find and where Windows allows applications to create files. For example:

~~~text
C:\Games\Legends Preservation Server
~~~

Avoid **Program Files** and other protected Windows folders. Keep all extracted files together. The server creates its settings, logs, backups and local game-state files alongside the application.

**Optional:** If you want to check that the ZIP and launcher downloaded correctly, follow the [Download and executable verification guide](06_DOWNLOAD_VERIFICATION.md).

## 6. Install the preservation server requirements

Open the extracted folder and double-click:

**Set Up Legends Preservation Server.bat**

This setup file:

1. Checks that Python 3.10 or newer is available.
2. Creates a local .venv folder for this preservation server.
3. Installs the packages listed in requirements.txt into that environment.
4. Checks that the required packages can be imported.

It does not install Python, change your system-wide Python packages, create certificates or start the game server. An internet connection is required while the packages are downloaded.

Wait until the window reports that setup completed successfully. If it reports an error, read the message, correct the issue and run the setup file again.

## 7. Open the launcher and check the settings

Double-click **Legends-Preservation-Server.exe**.

Check that:

- Your player account is detected correctly.
- The game folder points to your Star Trek Legends installation.
- The certificate folder points to the cert folder you created in Documents and contains both **cdn0.crt** and **cdn0.key**.

If the certificate folder is not already selected, use **Browse…** in the launcher to select:

~~~text
Documents\Legends Preservation Server\cert
~~~

You can now follow [2. Basic usage](02_BASIC_USAGE.md) to start the server and play.

## If something goes wrong

- **Python was not found:** Rerun the Python installer and ensure **Add python.exe to PATH** is enabled. Open a new Command Prompt or PowerShell window afterwards.
- **The setup file says Python 3.10 or newer is required:** Install a supported Python 3 version, then run the setup file again.
- **Package installation fails:** Check your internet connection and run **Set Up Legends Preservation Server.bat** again. If it continues to fail, keep the error message.
- **OpenSSL is not recognised:** Install an OpenSSL distribution for Windows and open a new PowerShell window.
- **The certificate files are missing:** Check that the selected folder contains both cdn0.crt and cdn0.key.
- **The launcher cannot find the game:** Use Browse to select the Star Trek Legends installation folder, not the Steam library folder above it.
- **A port is already in use:** Close another copy of the preservation server or another application using local ports 80 or 443.
- **The game cannot connect:** Check the hosts-file entry, certificate files, Windows certificate trust and selected certificate folder.

For technical setup and development details, see the [Developer guide](../developer/ADVANCED_USAGE.md).
