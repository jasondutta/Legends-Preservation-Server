"""Manage the normal preservation server processes and game lifecycle."""

from __future__ import annotations

import ctypes
import datetime as dt
import os
from pathlib import Path
import subprocess
import ssl
import sys
import time
import traceback
import urllib.request

# ----------------------------------------------------------------------
# Paths and process configuration
# ----------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
GAME_EXE = "Star Trek.exe"
FLASK_SCRIPT = ROOT / "server.py"
HTTPS_SCRIPT = ROOT / "https_endpoint_server.py"
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "preservation_supervisor.log"

# Windows console control event constants.
CTRL_BREAK_EVENT = 1
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)



# ----------------------------------------------------------------------
# Logging and process lifecycle helpers
# ----------------------------------------------------------------------
def log(message: str) -> None:
    stamp = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S%z")
    line = f"[{stamp}] {message}"
    print(line, flush=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def process_running(image_name: str) -> bool:
    # tasklist checks the actual game executable, not Steam, which remains open.
    result = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/NH", "/FO", "CSV"],
        capture_output=True,
        text=True,
        encoding="mbcs",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    return f'"{image_name}"' in result.stdout


def start_service(name: str, args: list[str], log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    output = log_path.open("ab", buffering=0)
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW,
        )
    except Exception:
        output.close()
        raise
    # Keep the file handle open until shutdown so output is always flushed to disk.
    proc._preservation_log_handle = output  # type: ignore[attr-defined]
    log(f"Started {name} (PID {proc.pid}); output: {log_path}")
    return proc


def stop_service(
    name: str,
    proc: subprocess.Popen | None,
    timeout: float = 15.0,
    shutdown_url: str | None = None,
) -> None:
    if proc is None:
        return
    if proc.poll() is not None:
        log(f"{name} already exited (code {proc.returncode}).")
        close_log_handle(proc)
        return

    token = os.environ.get("LEGENDS_SUPERVISOR_TOKEN", "")
    if shutdown_url and token:
        log(f"Shutting down {name}...")
        try:
            request = urllib.request.Request(
                shutdown_url,
                data=b"",
                headers={"X-Preservation-Token": token},
                method="POST",
            )
            context = ssl._create_unverified_context() if shutdown_url.startswith("https://") else None
            with urllib.request.urlopen(request, timeout=3, context=context) as response:
                if response.status == 202:
                    log(f"Shutdown accepted by {name}; waiting for it to finish...")
                    try:
                        proc.wait(timeout=timeout)
                        log(f"{name} stopped cleanly (code {proc.returncode}).")
                        close_log_handle(proc)
                        return
                    except subprocess.TimeoutExpired:
                        log(f"{name} did not finish within {timeout:g}s; terminating it as a fallback.")
                else:
                    log(f"{name} returned HTTP {response.status}; using fallback shutdown.")
        except Exception as exc:
            log(f"Could not request graceful shutdown for {name}: {exc}")

    try:
        proc.terminate()
        proc.wait(timeout=5)
        log(f"{name} stopped (code {proc.returncode}).")
    except subprocess.TimeoutExpired:
        log(f"WARNING: {name} did not stop after termination; forcing it to exit.")
        proc.kill()
        proc.wait(timeout=5)
        log(f"{name} killed (code {proc.returncode}).")
    finally:
        close_log_handle(proc)


def close_log_handle(proc: subprocess.Popen) -> None:
    handle = getattr(proc, "_preservation_log_handle", None)
    if handle:
        try:
            handle.close()
        except Exception:
            pass
        proc._preservation_log_handle = None  # type: ignore[attr-defined]


def wait_for_game_exit(flask: subprocess.Popen, https: subprocess.Popen) -> None:
    services = (("Flask game server", flask), ("HTTPS endpoint server", https))

    def check_services() -> None:
        for name, proc in services:
            code = proc.poll()
            if code is not None:
                raise RuntimeError(
                    f"{name} exited unexpectedly (code {code}); "
                    "check the corresponding file in logs."
                )

    log(f"Waiting for game process: {GAME_EXE}")
    log("Waiting for Star Trek Legends to start; launch it manually if needed.")

    # Wait until the game has been seen at least once and monitor both services.
    while not process_running(GAME_EXE):
        check_services()
        time.sleep(2)

    log("Star Trek Legends detected. Monitoring until the game exits...")
    while process_running(GAME_EXE):
        check_services()
        time.sleep(2)
    log("Game shutdown detected — saving and exiting the launcher.")



# ----------------------------------------------------------------------
# Supervisor entry point
# ----------------------------------------------------------------------
def main() -> int:
    if os.name != "nt":
        print("This supervisor is intended for Windows.")
        return 2
    if not FLASK_SCRIPT.is_file():
        print(f"Missing Flask server: {FLASK_SCRIPT}")
        print("Keep this launcher beside server.py, as in the existing setup.")
        return 2
    if not HTTPS_SCRIPT.is_file():
        print(f"Missing HTTPS endpoint script: {HTTPS_SCRIPT}")
        print("Expected it one directory above the server folder, matching the old launcher.")
        return 2

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # Prefer the local ignored key file; retain the environment variable as a
    # compatibility fallback for command-line users.
    secret_file = ROOT / "server" / "rotation_secret.key"
    if secret_file.is_file():
        secret_value = secret_file.read_text(encoding="ascii").strip()
        if len(secret_value.encode("utf-8")) >= 32:
            os.environ["LEGENDS_ROTATION_SECRET"] = secret_value

    flask = https = None
    try:
        log("=" * 58)
        log("Star Trek Legends local preservation session starting.")
        log(f"Working directory: {ROOT}")

        flask = start_service(
            "Flask game server",
            [sys.executable, "-u", str(FLASK_SCRIPT)],
            LOG_DIR / "flask_server.log",
        )
        time.sleep(2)
        if flask.poll() is not None:
            raise RuntimeError(f"Flask exited during startup (code {flask.returncode}); see logs/flask_server.log")

        https = start_service(
            "HTTPS endpoint server",
            [sys.executable, "-u", str(HTTPS_SCRIPT)],
            LOG_DIR / "https_endpoint.log",
        )
        time.sleep(1)
        if https.poll() is not None:
            raise RuntimeError(f"HTTPS endpoint exited during startup (code {https.returncode}); see logs/https_endpoint.log")

        log("All services started.")
        log("Flask game API: http://127.0.0.1:80 | HTTPS endpoint: https://127.0.0.1:443")
        launch_on_steam = os.environ.get("LEGENDS_LAUNCH_GAME_ON_STEAM", "1") == "1"
        exit_gui_on_quit = os.environ.get("LEGENDS_EXIT_GUI_ON_GAME_QUIT", "1") == "1"
        log(f"Launcher option - run game on Steam: {'enabled' if launch_on_steam else 'disabled'}")
        log(f"Launcher option - exit GUI when game quits: {'enabled' if exit_gui_on_quit else 'disabled'}")
        log("Waiting for Star Trek Legends to start (launch it manually if automatic Steam launch is disabled).")
        wait_for_game_exit(flask, https)
        return_code = 0
    except KeyboardInterrupt:
        log("Supervisor interrupted by keyboard. Starting graceful shutdown.")
        return_code = 130
    except Exception as exc:
        log(f"ERROR: {exc}")
        log(traceback.format_exc())
        return_code = 1
    finally:
        log("Shutting down Flask game server...")
        stop_service(
            "Flask game server",
            flask,
            timeout=25,
            shutdown_url="http://127.0.0.1:80/__preservation_shutdown",
        )
        log("Shutting down HTTPS endpoint...")
        stop_service(
            "HTTPS endpoint server",
            https,
            timeout=10,
            shutdown_url="https://127.0.0.1:443/__preservation_shutdown",
        )
        log("All preservation services have been stopped.")
        log("=" * 58)

    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
