"""Run the private MITM diagnostic service stack and capture game traffic."""

from __future__ import annotations

import ctypes
import datetime as dt
import os
from pathlib import Path
import shutil
import signal
import ssl
import subprocess
import sys
import time
import traceback
import urllib.request

# ----------------------------------------------------------------------
# Paths, ports and process configuration
# ----------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
GAME_EXE = "Star Trek.exe"
FLASK_SCRIPT = ROOT / "server.py"
HTTPS_SCRIPT = ROOT / "https_endpoint_server.py"
CAPTURE_DIR = ROOT / "captures"
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "preservation_supervisor_mitm.log"
MITMDUMP_EXE = ROOT / ".venv" / "Scripts" / "mitmdump.exe"

# mitmdump listens on the game's normal API port and forwards to Flask on 5000.
MITM_LISTEN_HOST = "127.0.0.1"
MITM_LISTEN_PORT = 80
FLASK_UPSTREAM_PORT = 5000

CTRL_BREAK_EVENT = 1
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NEW_CONSOLE = 0x00000010
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE = 0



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


def start_service(
    name: str,
    args: list[str],
    log_path: Path,
    hidden_console: bool = False,
) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    output = log_path.open("ab", buffering=0)
    startupinfo = None
    creationflags = CREATE_NEW_PROCESS_GROUP
    if hidden_console:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = SW_HIDE
        creationflags = CREATE_NEW_CONSOLE
    else:
        creationflags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
            startupinfo=startupinfo,
        )
    except Exception:
        output.close()
        raise
    proc._preservation_log_handle = output  # type: ignore[attr-defined]
    log(f"Started {name} (PID {proc.pid}); output: {log_path}")
    return proc


def close_log_handle(proc: subprocess.Popen) -> None:
    handle = getattr(proc, "_preservation_log_handle", None)
    if handle:
        try:
            handle.close()
        except Exception:
            pass
        proc._preservation_log_handle = None  # type: ignore[attr-defined]


def send_mitmdump_shutdown(proc: subprocess.Popen) -> None:
    """Send Ctrl+Break through mitmdump's hidden console so it can close its flow file."""
    if os.name != "nt":
        proc.send_signal(signal.SIGINT)
        return

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    attach_console = kernel32.AttachConsole
    attach_console.argtypes = [ctypes.c_uint]
    attach_console.restype = ctypes.c_int
    free_console = kernel32.FreeConsole
    free_console.restype = ctypes.c_int
    generate_event = kernel32.GenerateConsoleCtrlEvent
    generate_event.argtypes = [ctypes.c_uint, ctypes.c_uint]
    generate_event.restype = ctypes.c_int
    set_handler = kernel32.SetConsoleCtrlHandler
    set_handler.argtypes = [ctypes.c_void_p, ctypes.c_int]
    set_handler.restype = ctypes.c_int

    handler_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

    @handler_type
    def ignore_our_ctrl_break(event):
        # The supervisor temporarily shares the console only to signal mitmdump.
        return 1 if event == CTRL_BREAK_EVENT else 0

    if not attach_console(proc.pid):
        raise ctypes.WinError(ctypes.get_last_error())

    handler_registered = False
    try:
        if not set_handler(ignore_our_ctrl_break, 1):
            raise ctypes.WinError(ctypes.get_last_error())
        handler_registered = True
        # CREATE_NEW_CONSOLE gives mitmdump its own console. The supervisor is
        # attached briefly to send the event, then immediately detaches.
        if not generate_event(CTRL_BREAK_EVENT, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        time.sleep(0.2)
    finally:
        if handler_registered:
            set_handler(ignore_our_ctrl_break, 0)
        free_console()


def stop_service(
    name: str,
    proc: subprocess.Popen | None,
    timeout: float = 15.0,
    shutdown_url: str | None = None,
    ctrl_break: bool = False,
) -> None:
    if proc is None:
        return
    if proc.poll() is not None:
        log(f"{name} already exited (code {proc.returncode}).")
        close_log_handle(proc)
        return

    if shutdown_url:
        token = os.environ.get("LEGENDS_SUPERVISOR_TOKEN", "")
        if token:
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

    if ctrl_break:
        log(f"Sending shutdown signal to {name} so it can finalise its output...")
        try:
            send_mitmdump_shutdown(proc)
            proc.wait(timeout=timeout)
            log(f"{name} stopped cleanly (code {proc.returncode}).")
            close_log_handle(proc)
            return
        except Exception as exc:
            log(f"Graceful shutdown of {name} failed: {exc}")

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



# ----------------------------------------------------------------------
# Diagnostic server preparation and monitoring
# ----------------------------------------------------------------------
def make_test_server_copy() -> Path:
    """Create a temporary sibling copy so BASE_DIR and data paths stay unchanged."""
    source = FLASK_SCRIPT.read_text(encoding="utf-8")
    old = "PORT = 80"
    if source.count(old) != 1:
        raise RuntimeError(
            "Could not safely create the test server copy: expected exactly one "
            "'PORT = 80' setting in server.py. No source file was changed."
        )
    patched = source.replace(old, f"PORT = {FLASK_UPSTREAM_PORT}", 1)
    target = ROOT / "_server_mitm_test_runtime.py"
    if target.exists():
        raise RuntimeError(
            f"Refusing to overwrite existing file: {target}. "
            "Remove it only after confirming no previous test is running."
        )
    target.write_text(patched, encoding="utf-8", newline="\n")
    log(f"Created temporary Flask test copy: {target.name} (port {FLASK_UPSTREAM_PORT})")
    return target


def check_services(services: tuple[tuple[str, subprocess.Popen], ...]) -> None:
    for name, proc in services:
        code = proc.poll()
        if code is not None:
            raise RuntimeError(
                f"{name} exited unexpectedly (code {code}); check its log in logs/."
            )


def wait_for_game_exit(services: tuple[tuple[str, subprocess.Popen], ...]) -> None:
    log(f"Waiting for game process: {GAME_EXE}")
    log("Waiting for Star Trek Legends to start; launch it manually if needed.")
    while not process_running(GAME_EXE):
        check_services(services)
        time.sleep(2)

    log("Star Trek Legends detected. Monitoring until the game exits...")
    while process_running(GAME_EXE):
        check_services(services)
        time.sleep(2)
    log("Game shutdown detected — saving and exiting the launcher.")



# ----------------------------------------------------------------------
# Diagnostic supervisor entry point
# ----------------------------------------------------------------------
def main() -> int:
    if os.name != "nt":
        print("This testing supervisor is intended for Windows.")
        return 2
    if not FLASK_SCRIPT.is_file():
        print(f"Missing Flask server: {FLASK_SCRIPT}")
        return 2
    if not HTTPS_SCRIPT.is_file():
        print(f"Missing HTTPS endpoint server: {HTTPS_SCRIPT}")
        return 2
    mitmdump_command = str(MITMDUMP_EXE) if MITMDUMP_EXE.is_file() else shutil.which("mitmdump")
    if mitmdump_command is None:
        print("mitmdump was not found. Install mitmproxy in the project's .venv environment")
        print("or make mitmdump available on PATH, then run this launcher again.")
        return 2

    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # Prefer the local ignored key file; retain the environment variable as a
    # compatibility fallback for command-line users.
    secret_file = ROOT / "server" / "rotation_secret.key"
    if secret_file.is_file():
        secret_value = secret_file.read_text(encoding="ascii").strip()
        if len(secret_value.encode("utf-8")) >= 32:
            os.environ["LEGENDS_ROTATION_SECRET"] = secret_value
    session_stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    capture_path = CAPTURE_DIR / f"preservation_capture_{session_stamp}.mitm"

    flask = mitm = https = None
    runtime_server = None
    return_code = 1

    try:
        log("=" * 64)
        log("Star Trek Legends MITMPROXY DIAGNOSTIC SESSION starting.")
        log(f"Working directory: {ROOT}")
        log(f"Capture file: {capture_path}")
        log("This is a private diagnostic launcher; it is not the public launcher.")

        runtime_server = make_test_server_copy()
        flask = start_service(
            "Flask test server (port 5000)",
            [sys.executable, "-u", str(runtime_server)],
            LOG_DIR / "flask_server_mitm_test.log",
        )
        time.sleep(2)
        if flask.poll() is not None:
            raise RuntimeError(
                f"Flask test server exited during startup (code {flask.returncode}); "
                "see logs/flask_server_mitm_test.log"
            )

        mitm = start_service(
            "mitmdump reverse proxy (port 80 -> 5000)",
            [
                mitmdump_command,
                "--mode", f"reverse:http://127.0.0.1:{FLASK_UPSTREAM_PORT}@{MITM_LISTEN_PORT}",
                "--listen-host", MITM_LISTEN_HOST,
                "--listen-port", str(MITM_LISTEN_PORT),
                "-w", str(capture_path),
            ],
            LOG_DIR / "mitmproxy_test.log",
            hidden_console=True,
        )
        time.sleep(3)
        if mitm.poll() is not None:
            raise RuntimeError(
                f"mitmdump exited during startup (code {mitm.returncode}); "
                "see logs/mitmproxy_test.log. Check whether port 80 is occupied."
            )

        https = start_service(
            "HTTPS endpoint server",
            [sys.executable, "-u", str(HTTPS_SCRIPT)],
            LOG_DIR / "https_endpoint_mitm_test.log",
        )
        time.sleep(1)
        if https.poll() is not None:
            raise RuntimeError(
                f"HTTPS endpoint exited during startup (code {https.returncode}); "
                "see logs/https_endpoint_mitm_test.log"
            )

        log("All test services started.")
        log("Game API: port 80 -> mitmdump -> Flask port 5000.")
        log("HTTPS endpoint: https://127.0.0.1:443")
        log(f"Capture will be saved to: {capture_path}")
        launch_on_steam = os.environ.get("LEGENDS_LAUNCH_GAME_ON_STEAM", "1") == "1"
        exit_gui_on_quit = os.environ.get("LEGENDS_EXIT_GUI_ON_GAME_QUIT", "1") == "1"
        log(f"Launcher option - run game on Steam: {'enabled' if launch_on_steam else 'disabled'}")
        log(f"Launcher option - exit GUI when game quits: {'enabled' if exit_gui_on_quit else 'disabled'}")
        log("Launch Star Trek Legends from Steam when ready if automatic launch is disabled.")
        wait_for_game_exit((
            ("Flask test server", flask),
            ("mitmdump", mitm),
            ("HTTPS endpoint server", https),
        ))
        return_code = 0

    except KeyboardInterrupt:
        log("Supervisor interrupted by keyboard. Starting graceful shutdown.")
        return_code = 130
    except Exception as exc:
        log(f"ERROR: {exc}")
        log(traceback.format_exc())
        return_code = 1
    finally:
        # Stop the proxy first so mitmdump can flush and close the flow file.
        log("Saving MITM capture...")
        stop_service("mitmdump", mitm, timeout=25, ctrl_break=True)
        if capture_path.exists():
            log(f"Capture file closed: {capture_path} ({capture_path.stat().st_size:,} bytes)")
        else:
            log("WARNING: no capture file was created; check logs/mitmproxy_test.log.")

        log("Shutting down Flask test server...")
        stop_service(
            "Flask test server",
            flask,
            timeout=25,
            shutdown_url=f"http://127.0.0.1:{FLASK_UPSTREAM_PORT}/__preservation_shutdown",
        )
        log("Shutting down HTTPS endpoint...")
        stop_service(
            "HTTPS endpoint server",
            https,
            timeout=10,
            shutdown_url="https://127.0.0.1:443/__preservation_shutdown",
        )

        if runtime_server is not None:
            try:
                runtime_server.unlink(missing_ok=True)
                log("Removed temporary Flask test-server copy.")
            except Exception as exc:
                log(f"WARNING: could not remove temporary test-server copy: {exc}")

        log("All mitmproxy diagnostic services have been stopped.")
        log("=" * 64)

    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
