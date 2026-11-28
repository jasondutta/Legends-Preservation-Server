# MITM diagnostic captures

This folder stores network-flow capture files created only when the private MITM diagnostic session is run. The diagnostic supervisor creates the folder automatically.

Capture files use the `.mitm` extension and are named with the session date and time, for example:

```
preservation_capture_YYYYMMDD_HHMMSS.mitm
```

The capture records the game's HTTP API traffic passing through the local diagnostic proxy. It can help investigate the exact requests and responses exchanged during a test session. It does not represent every network connection made by the game or the computer.

## Opening a capture

Open PowerShell or Command Prompt in the project folder, then run the following command, replacing the example filename with the actual capture filename:

```powershell
mitmweb -r "captures\preservation_capture_YYYYMMDD_HHMMSS.mitm"
```

This opens mitmweb and loads the saved flows for inspection. The `mitmweb` command must be available on PATH, or run it using the executable in the project's virtual environment.

You can also open a capture with mitmproxy's command-line interface:

```powershell
mitmproxy -r "captures\preservation_capture_YYYYMMDD_HHMMSS.mitm"
```

## Privacy and handling

Capture files can contain account identifiers, authentication data, session information and private game traffic.

- Only create a capture when it is needed for troubleshooting or specifically requested.
- Keep captures local and share them privately only when necessary.
- Do not upload captures to public GitHub issues or include them in a public release.
- Review and redact sensitive information before sharing. A capture may contain sensitive data even when it appears to show only ordinary game requests.
- Delete captures you no longer need, once any investigation requiring them is complete.

Actual capture files are local diagnostic data and must not be committed to the repository.
