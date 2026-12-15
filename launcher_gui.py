"""Windows launcher GUI for configuring and running the preservation services."""

from __future__ import annotations

import base64
import json
import datetime as dt
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

# Give Windows a stable application identity for taskbar grouping and icon selection.
if sys.platform == "win32":
    import ctypes

    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
        "StarTrekLegends.LegacyServer.Preservation"
    )

from registry_backups import (
    BACKUP_ROOT, PERMANENT_DIR, ROLLING_DIR, RegistryBackupError,
    create_rolling_backup, create_startup_backups, suggested_backup_filename,
)

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
WINDOW_TITLE = "Legends Preservation Server"
SETTINGS_FILE = ROOT / "launcher_settings.json"
KEY_FILE = ROOT / "server" / "rotation_secret.key"
NORMAL_SUPERVISOR = ROOT / "preservation_supervisor.py"
MITM_SUPERVISOR = ROOT / "preservation_supervisor_mitm.py"
DEFAULT_CERT_FOLDER = str(ROOT / "cert")
BINDATA_SUFFIX = Path(
    "StarTrek Steam/Star Trek_Data/StreamingAssets/"
    "AssetBundles/Windows/WindowsRed/bindata"
)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

GAME_REGISTRY_KEY = r"SOFTWARE\Tilting Point\Star Trek"
GAME_REGISTRY_EXPORT_KEY = r"HKCU\SOFTWARE\Tilting Point\Star Trek"



# ----------------------------------------------------------------------
# Player registry and backup inspection helpers
# ----------------------------------------------------------------------
def _dotnet_ticks_to_local_datetime(ticks: int) -> dt.datetime:
    """Convert .NET UTC DateTime ticks to the computer's local time zone."""
    utc_datetime = (
        dt.datetime(1, 1, 1, tzinfo=dt.timezone.utc)
        + dt.timedelta(microseconds=ticks // 10)
    )
    return utc_datetime.astimezone()


def read_game_registry() -> dict:
    """Read only the human-readable account summary values from the game registry."""
    if os.name != "nt":
        return {}
    import winreg

    result = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_REGISTRY_KEY) as key:
            for index in range(winreg.QueryInfoKey(key)[1]):
                name, value, _kind = winreg.EnumValue(key, index)
                lowered = name.casefold()
                if lowered.startswith("0 playerlevel"):
                    result["level"] = int(value)
                elif lowered.startswith("0 currency"):
                    result["currency"] = int(value)
                elif lowered.startswith("totalnumberofsessions"):
                    result["sessions"] = int(value)
                elif lowered.startswith("0 timelastplayed"):
                    try:
                        # The game stores .NET DateTime ticks as ASCII digits.
                        if isinstance(value, (bytes, bytearray)):
                            timestamp_text = bytes(value).decode("ascii").strip().rstrip("\x00")
                        else:
                            timestamp_text = str(value).strip().rstrip("\0")
                        ticks = int(timestamp_text)
                        result["time_last_played"] = ticks
                        result["last_played"] = _dotnet_ticks_to_local_datetime(ticks)
                    except (ValueError, TypeError, OverflowError, UnicodeDecodeError):
                        pass
                elif lowered.startswith("0 newuser"):
                    result["new_user"] = int(value)
                elif lowered.startswith("0 cloudsaveid"):
                    result["cloud_save_id"] = _registry_text(value, "cloudSaveId")
                elif lowered.startswith("0 data"):
                    result["data"] = _registry_text(value, "data")
                elif lowered.startswith("0 localversion"):
                    result["local_version"] = int(value)
                elif lowered.startswith("0 title"):
                    result["title"] = _registry_text(value, "title")
                elif lowered.startswith("0 playername"):
                    result["player_name"] = _registry_text(value, "playerName")
                elif lowered.startswith("0 playduration"):
                    text_value = _registry_text(value, "playDuration")
                    result["play_duration"] = int(text_value) if text_value is not None else None
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return result


def _registry_text(value, field_name: str) -> str | None:
    """Decode a registry byte/string value stored as ASCII text."""
    if isinstance(value, (bytes, bytearray)):
        try:
            decoded = bytes(value).decode("ascii")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Registry field {field_name} is not valid ASCII text.") from exc
    elif isinstance(value, str):
        decoded = value
    else:
        raise ValueError(f"Registry field {field_name} has an unsupported type.")
    decoded = decoded.rstrip("\x00")
    return decoded or None


def build_initial_account_from_registry(registry_data: dict) -> dict:
    """Build the first preservation account from an established game's registry save."""
    required = ("data", "cloud_save_id", "level", "currency",
                "time_last_played", "play_duration", "new_user")
    missing = [name for name in required if registry_data.get(name) is None]
    if missing:
        raise ValueError(
            "The registry save is missing required account values: "
            + ", ".join(missing)
        )

    account_blob = registry_data["data"]
    if not isinstance(account_blob, str) or not account_blob:
        raise ValueError("The registry account data payload is empty or invalid.")
    try:
        base64.b64decode(account_blob, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("The registry account data payload is not valid Base64.") from exc

    try:
        level = int(registry_data["level"])
        currency = int(registry_data["currency"])
        time_last_played = int(registry_data["time_last_played"])
        play_duration = int(registry_data["play_duration"])
        cloud_save_id = str(registry_data["cloud_save_id"])
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("One or more registry account values are invalid.") from exc

    if level <= 1:
        raise ValueError("Registry player level must be greater than 1 for returning-player reconstruction.")
    if not cloud_save_id:
        raise ValueError("The registry cloud save ID is empty.")
    if currency < 0 or time_last_played < 0 or play_duration < 0:
        raise ValueError("Registry account values cannot be negative.")

    return {
        "cloudSaveId": cloud_save_id,
        "localVersion": 1,
        "slot": 0,
        "data": account_blob,
        "title": registry_data.get("title"),
        "timeLastPlayed": time_last_played,
        "playDuration": play_duration,
        "currency": currency,
        "playerLevel": level,
        "newUser": bool(registry_data["new_user"]),
        "playerName": registry_data.get("player_name"),
    }


def create_initial_account_from_registry(account_path: Path, registry_data: dict) -> dict:
    """Create account.json exclusively, without replacing an existing preservation save."""
    account = build_initial_account_from_registry(registry_data)
    account_path.parent.mkdir(parents=True, exist_ok=True)
    content = (json.dumps(account, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    descriptor = os.open(
        str(account_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            account_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return account


def game_registry_state() -> str:
    """Distinguish a missing game key from a key that cannot be read."""
    if os.name != "nt":
        return "unreadable"
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GAME_REGISTRY_KEY):
            return "present"
    except FileNotFoundError:
        return "missing"
    except PermissionError:
        return "unreadable"
    except OSError as exc:
        return "missing" if getattr(exc, "winerror", None) in (2, 3) else "unreadable"


def validate_registry_export(path: Path) -> bool:
    """Require a .reg export containing the exact game key, not an arbitrary registry file."""
    try:
        content = path.read_text(encoding="utf-16", errors="replace")
    except (OSError, UnicodeError):
        try:
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return False
    expected = "[HKEY_CURRENT_USER\\SOFTWARE\\Tilting Point\\Star Trek]"
    return expected.casefold() in content.casefold()


def read_registry_export_summary(path: Path) -> dict:
    """Read the human-readable summary fields from a .reg export without importing it."""
    try:
        content = path.read_text(encoding="utf-16", errors="replace")
    except (OSError, UnicodeError):
        try:
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return {}

    result = {}
    for line in content.splitlines():
        line = line.strip()
        if not line.startswith('"') or '"=' not in line:
            continue
        name, raw = line[1:].split('"=', 1)
        raw = raw.strip()
        if raw.casefold().startswith("dword:"):
            try:
                value = int(raw.split(":", 1)[1], 16)
            except ValueError:
                continue
        elif raw.startswith('"') and raw.endswith('"'):
            try:
                value = json.loads(raw)
            except (ValueError, TypeError):
                value = raw[1:-1].replace(r'\"', '"').replace(r'\\', '\\')
        else:
            continue

        lowered = name.casefold()
        if lowered.startswith("0 playerlevel"):
            try:
                result["level"] = int(value)
            except (TypeError, ValueError):
                pass
        elif lowered.startswith("0 currency"):
            try:
                result["currency"] = int(value)
            except (TypeError, ValueError):
                pass
        elif lowered.startswith("totalnumberofsessions"):
            try:
                result["sessions"] = int(value)
            except (TypeError, ValueError):
                pass
        elif lowered.startswith("0 timelastplayed"):
            try:
                ticks = int(str(value).strip().rstrip("\0"))
                result["last_played"] = _dotnet_ticks_to_local_datetime(ticks)
            except (TypeError, ValueError, OverflowError):
                pass
    return {key: value for key, value in result.items() if value is not None}



# ----------------------------------------------------------------------
# Game installation discovery and launcher settings
# ----------------------------------------------------------------------
def candidate_bindata_paths(game_folder: Path) -> list[Path]:
    candidates = [
        game_folder / BINDATA_SUFFIX,
        game_folder / "Star Trek_Data/StreamingAssets/AssetBundles/Windows/WindowsRed/bindata",
        game_folder / "StarTrek Steam/Star Trek_Data/StreamingAssets/AssetBundles/Windows/WindowsRed/bindata",
    ]
    return candidates


def resolve_bindata_path(selected: str | Path) -> Path | None:
    path = Path(selected).expanduser()
    if path.is_file() and path.name.lower() == "bindata":
        return path.resolve()
    if path.is_dir():
        for candidate in candidate_bindata_paths(path):
            if candidate.is_file():
                return candidate.resolve()
        # Allow users to select the StreamingAssets folder or a parent folder.
        for parent in (path, *path.parents[:3]):
            candidate = parent / "AssetBundles/Windows/WindowsRed/bindata"
            if candidate.is_file():
                return candidate.resolve()
    return None


def steam_library_paths() -> list[Path]:
    paths: list[Path] = []
    if os.name != "nt":
        return paths
    try:
        import winreg
        registry_keys = (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        )
        for hive, key, value_name in registry_keys:
            try:
                with winreg.OpenKey(hive, key) as handle:
                    value, _ = winreg.QueryValueEx(handle, value_name)
                    if value:
                        paths.append(Path(value))
            except OSError:
                continue
    except ImportError:
        pass

    for steam_root in list(paths):
        library_file = steam_root / "steamapps" / "libraryfolders.vdf"
        try:
            content = library_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for value in re.findall(r'"path"\s+"([^"]+)"', content):
            paths.append(Path(value.replace("\\\\", "\\")))

    unique: list[Path] = []
    seen = set()
    for path in paths:
        key = str(path).casefold()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def detect_game_install() -> Path | None:
    for library in steam_library_paths():
        common = library / "steamapps" / "common"
        candidates = [
            common / "Star Trek Legends",
            common / "StarTrek Legends",
        ]
        for folder in candidates:
            if resolve_bindata_path(folder):
                return folder.resolve()
    return None


def read_settings() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def write_settings(data: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(temporary, SETTINGS_FILE)


def get_rotation_secret() -> str | None:
    try:
        value = KEY_FILE.read_text(encoding="ascii").strip()
        if len(value) >= 64:
            return value
    except OSError:
        pass
    # Retain compatibility with users who configured the original environment variable.
    value = os.environ.get("LEGENDS_ROTATION_SECRET", "").strip()
    return value if len(value.encode("utf-8")) >= 32 else None


def find_python_command() -> list[str] | None:
    """Find the project's virtual-environment interpreter.

    A packaged launcher must use the local .venv created by the setup script,
    rather than whichever Python installation happens to be on the system.
    When running the GUI from source, the active interpreter remains a useful
    fallback for development.
    """
    candidates: list[list[str]] = []
    venv_python = ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_python.is_file():
        candidates.append([str(venv_python)])

    if not getattr(sys, "frozen", False):
        current_python = [sys.executable]
        if current_python not in candidates:
            candidates.append(current_python)

    for command in candidates:
        try:
            result = subprocess.run(
                command + ["-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                capture_output=True, text=True, timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
            version = tuple(int(part) for part in result.stdout.strip().split(".")[:2])
            if result.returncode == 0 and version >= (3, 10):
                return command
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return None


def port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            return True
    except OSError:
        return False



# ----------------------------------------------------------------------
# Tkinter widgets and launcher window
# ----------------------------------------------------------------------
class ToolTip:
    """Small hover tooltip for native Tk controls."""

    def __init__(self, widget: tk.Widget, text: str) -> None:
        self.widget = widget
        self.text = text
        self.window = None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def show(self, _event=None) -> None:
        if self.window or not self.text:
            return
        x = self.widget.winfo_rootx() + 18
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        self.window.wm_geometry(f"+{x}+{y}")
        label = tk.Label(
            self.window, text=self.text, justify="left",
            background="#172D45", foreground="#E5F1FF",
            relief="solid", borderwidth=1, padx=8, pady=5,
            font=("Segoe UI", 8), wraplength=360,
        )
        label.pack()

    def hide(self, _event=None) -> None:
        if self.window:
            self.window.destroy()
            self.window = None


class LegendsPreservationGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(WINDOW_TITLE)
        icon_root = Path(getattr(sys, "_MEIPASS", ROOT))
        icon_path = icon_root / "images" / "LPS.ico"
        self._windows_icon_handles: list[int] = []
        self._windows_icon_hwnd: int | None = None
        self._windows_previous_class_icons: tuple[int, int] | None = None
        if icon_path.is_file():
            try:
                # Keep Tk's icon as the cross-platform fallback.
                self.root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
            if sys.platform == "win32":
                # Tk's iconbitmap does not always provide Windows with the
                # best-sized icon for the active taskbar button.
                self.root.after(0, self._set_windows_taskbar_icons, icon_path)
        # Start at the largest practical height for the current display. The
        # scrollable content area below handles screens that cannot show the
        # complete launcher at once.
        screen_height = self.root.winfo_screenheight()
        initial_height = max(480, min(1020, screen_height - 100))
        minimum_height = max(420, min(600, screen_height - 80))
        self.root.geometry(f"1080x{initial_height}")
        self.root.minsize(960, minimum_height)
        self.root.configure(bg="#071426")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._configure_theme()

        settings = read_settings()
        detected = detect_game_install()
        saved_folder = settings.get("game_install_folder", "")
        initial_folder = saved_folder if saved_folder and Path(saved_folder).is_dir() else ""
        if not initial_folder and detected:
            initial_folder = str(detected)

        self.game_folder = tk.StringVar(value=initial_folder)
        legacy_cert_file = settings.get("https_cert_file") or os.environ.get("LEGENDS_HTTPS_CERT_FILE")
        legacy_key_file = settings.get("https_key_file") or os.environ.get("LEGENDS_HTTPS_KEY_FILE")
        legacy_folder = Path(legacy_cert_file).parent if legacy_cert_file else None
        self.cert_folder = tk.StringVar(value=str(
            settings.get("https_cert_folder")
            or (legacy_folder if legacy_folder and legacy_key_file else "")
            or DEFAULT_CERT_FOLDER
        ))
        self.pvp_modifier = tk.DoubleVar(value=self._valid_modifier(settings.get("pvp_modifier", 1.0)))
        self.alliance_modifier = tk.DoubleVar(value=self._valid_modifier(settings.get("alliance_modifier", 1.0)))
        self.run_game_on_steam = tk.BooleanVar(value=bool(settings.get("run_game_on_steam", True)))
        self.exit_gui_on_game_quit = tk.BooleanVar(value=bool(settings.get("exit_gui_on_game_quit", True)))
        self.key_status = tk.StringVar()
        self.status = tk.StringVar(value="Not started")
        self.starting = False
        self.supervisor: subprocess.Popen | None = None
        self.supervisor_log = None
        self.launch_mode = "normal"
        self.start_started_at = 0.0
        self.last_log_position = 0
        self.log_path: Path | None = None
        self._build_ui()
        self._refresh_key_status()
        self.refresh_account_detection()
        if detected and not saved_folder:
            self._append_log("Automatically detected the Steam installation.")
        self._append_log("Ready. Select a launch mode to start the local services.")

    # ------------------------------------------------------------------
    # Windows taskbar icon and window appearance
    # ------------------------------------------------------------------
    def _set_windows_taskbar_icons(self, icon_path: Path) -> None:
        """Set DPI-sized window and class icons so Windows uses them for the taskbar."""
        if sys.platform != "win32" or not icon_path.is_file():
            return

        loaded_icons: list[int] = []
        user32 = None
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            load_image = user32.LoadImageW
            load_image.argtypes = [
                ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                ctypes.c_int, ctypes.c_int, ctypes.c_uint,
            ]
            load_image.restype = ctypes.c_void_p

            get_ancestor = user32.GetAncestor
            get_ancestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            get_ancestor.restype = ctypes.c_void_p

            get_dpi = getattr(user32, "GetDpiForWindow", None)
            if get_dpi:
                get_dpi.argtypes = [ctypes.c_void_p]
                get_dpi.restype = ctypes.c_uint

            get_metrics_for_dpi = getattr(user32, "GetSystemMetricsForDpi", None)
            if get_metrics_for_dpi:
                get_metrics_for_dpi.argtypes = [ctypes.c_int, ctypes.c_uint]
                get_metrics_for_dpi.restype = ctypes.c_int
            else:
                get_system_metrics = user32.GetSystemMetrics
                get_system_metrics.argtypes = [ctypes.c_int]
                get_system_metrics.restype = ctypes.c_int

            send_message = user32.SendMessageW
            send_message.argtypes = [
                ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t,
            ]
            send_message.restype = ctypes.c_ssize_t

            # SetClassLongPtrW makes the same icons available through the
            # window class if the taskbar falls back from WM_GETICON.
            set_class_icon = getattr(user32, "SetClassLongPtrW", None) or getattr(user32, "SetClassLongW")
            set_class_icon.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            set_class_icon.restype = ctypes.c_ssize_t

            destroy_icon = user32.DestroyIcon
            destroy_icon.argtypes = [ctypes.c_void_p]
            destroy_icon.restype = ctypes.c_int

            widget_hwnd = self.root.winfo_id()
            hwnd = get_ancestor(widget_hwnd, 2) or widget_hwnd  # GA_ROOT
            dpi = (get_dpi(hwnd) if get_dpi else 96) or 96

            # SM_CXICON=11 and SM_CXSMICON=49. Use per-window DPI metrics
            # where supported, with system metrics as an older-Windows fallback.
            if get_metrics_for_dpi:
                big_size = get_metrics_for_dpi(11, dpi)
                small_size = get_metrics_for_dpi(49, dpi)
            else:
                big_size = get_system_metrics(11)
                small_size = get_system_metrics(49)
            if big_size <= 0 or small_size <= 0:
                raise OSError("Windows returned invalid icon dimensions for the window DPI.")

            # IMAGE_ICON and LR_LOADFROMFILE.
            big_icon = load_image(None, str(icon_path), 1, big_size, big_size, 0x0010)
            small_icon = load_image(None, str(icon_path), 1, small_size, small_size, 0x0010)
            if not big_icon or not small_icon:
                for handle in (big_icon, small_icon):
                    if handle:
                        destroy_icon(handle)
                raise OSError("Windows could not load both DPI-sized application icons.")

            loaded_icons.extend((big_icon, small_icon))
            wm_seticon = 0x0080
            icon_small, icon_big, icon_small2 = 0, 1, 2

            # Set both per-window icons and the class fallback icons. Preserve
            # the previous class icons so they can be restored on shutdown.
            send_message(hwnd, wm_seticon, icon_big, ctypes.c_ssize_t(big_icon).value)
            send_message(hwnd, wm_seticon, icon_small, ctypes.c_ssize_t(small_icon).value)
            send_message(hwnd, wm_seticon, icon_small2, ctypes.c_ssize_t(small_icon).value)

            previous_big = set_class_icon(hwnd, -14, ctypes.c_ssize_t(big_icon).value)
            previous_small = set_class_icon(hwnd, -34, ctypes.c_ssize_t(small_icon).value)

            self._windows_icon_handles = loaded_icons
            self._windows_icon_hwnd = hwnd
            self._windows_previous_class_icons = (previous_big, previous_small)
        except (AttributeError, OSError, tk.TclError):
            # Keep Tk's iconbitmap fallback if the Windows APIs are unavailable.
            if user32 is not None:
                try:
                    destroy_icon = user32.DestroyIcon
                    destroy_icon.argtypes = [ctypes.c_void_p]
                    destroy_icon.restype = ctypes.c_int
                    for handle in loaded_icons:
                        destroy_icon(handle)
                except (AttributeError, OSError):
                    pass

    def _release_windows_taskbar_icons(self) -> None:
        if sys.platform != "win32":
            return
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            set_class_icon = getattr(user32, "SetClassLongPtrW", None) or getattr(user32, "SetClassLongW")
            set_class_icon.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            set_class_icon.restype = ctypes.c_ssize_t

            # Restore the class icons before releasing our HICON handles.
            if self._windows_icon_hwnd and self._windows_previous_class_icons:
                previous_big, previous_small = self._windows_previous_class_icons
                set_class_icon(self._windows_icon_hwnd, -14, previous_big)
                set_class_icon(self._windows_icon_hwnd, -34, previous_small)

            destroy_icon = user32.DestroyIcon
            destroy_icon.argtypes = [ctypes.c_void_p]
            destroy_icon.restype = ctypes.c_int
            for handle in self._windows_icon_handles:
                destroy_icon(handle)
        except (AttributeError, OSError):
            pass
        finally:
            self._windows_icon_handles.clear()
            self._windows_icon_hwnd = None
            self._windows_previous_class_icons = None

    def _configure_theme(self) -> None:
        """Apply the dark space-inspired palette while retaining native Tk controls."""
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        bg = "#071426"
        panel = "#10223A"
        panel_alt = "#142B47"
        border = "#294766"
        text = "#E5F1FF"
        muted = "#9BB2CC"
        cyan = "#42D8E8"
        purple = "#9B83F5"
        entry_bg = "#091A2D"

        style.configure(".", background=bg, foreground=text, font=("Segoe UI", 9))
        style.configure("TFrame", background=bg)
        style.configure("Panel.TFrame", background=panel)
        style.configure("TLabel", background=bg, foreground=text)
        style.configure("Header.TLabel", background=bg, foreground="#F1F7FF",
                        font=("Segoe UI", 18, "bold"))
        style.configure("Subtitle.TLabel", background=bg, foreground=muted,
                        font=("Segoe UI", 9))
        style.configure("TLabelframe", background=panel, bordercolor=border,
                        relief="solid", borderwidth=1)
        style.configure("TLabelframe.Label", background=panel, foreground=cyan,
                        font=("Segoe UI", 9, "bold"))
        style.configure("TEntry", fieldbackground=entry_bg, foreground=text,
                        insertcolor=text, bordercolor=border, lightcolor=border,
                        darkcolor=border, padding=6)
        style.map("TEntry", bordercolor=[("focus", cyan)])
        style.configure("TButton", background=panel_alt, foreground=text,
                        bordercolor=border, padding=(10, 7), relief="flat",
                        font=("Segoe UI", 9, "bold"))
        style.map("TButton",
                  background=[("active", "#1B3B5D"), ("disabled", "#17263A")],
                  foreground=[("disabled", "#71859D")],
                  bordercolor=[("active", cyan)])
        style.configure("Accent.TButton", background="#087F9B", foreground="#FFFFFF",
                        bordercolor="#35C9DD", padding=(12, 8))
        style.map("Accent.TButton",
                  background=[("active", "#0A9AB5"), ("disabled", "#18384A")],
                  foreground=[("disabled", "#8299A8")])
        style.configure("Diagnostic.TButton", background="#40366E",
                        foreground="#F2EEFF", bordercolor=purple, padding=(12, 8))
        style.map("Diagnostic.TButton",
                  background=[("active", "#574995"), ("disabled", "#292744")])
        # Keep launch checkboxes readable on the dark panel, including hover/focus.
        style.configure(
            "Launch.TCheckbutton",
            background=panel,
            foreground=text,
            padding=(7, 5),
            font=("Segoe UI", 9),
        )
        style.map(
            "Launch.TCheckbutton",
            background=[
                ("disabled", panel),
                ("active", "#1B3B5D"),
                ("!active", panel),
            ],
            foreground=[
                ("disabled", muted),
                ("active", "#FFFFFF"),
                ("!active", text),
            ],
            indicatorcolor=[
                ("disabled", "#52657A"),
                ("selected", "active", cyan),
                ("selected", "#087F9B"),
                ("active", "#B6D7E8"),
                ("!selected", "#60758D"),
            ],
        )
        style.configure("TScale", background=panel, troughcolor="#263E5B",
                        bordercolor=panel, lightcolor=cyan, darkcolor=cyan)
        style.configure("Vertical.TScrollbar", background=panel_alt,
                        troughcolor=entry_bg, bordercolor=panel)
        style.configure("Startup.Horizontal.TProgressbar", troughcolor="#263E5B",
                        background=cyan, bordercolor=border, lightcolor=cyan,
                        darkcolor=cyan, thickness=7)

    @staticmethod
    def _valid_modifier(value) -> float:
        try:
            number = round(float(value) * 10) / 10
        except (TypeError, ValueError):
            return 1.0
        return min(1.5, max(0.5, number))

    # ------------------------------------------------------------------
    # Main interface construction
    # ------------------------------------------------------------------
    def _update_scroll_region(self, _event=None) -> None:
        self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))

    def _resize_scroll_content(self, event) -> None:
        self.scroll_canvas.itemconfigure(self._scroll_window, width=event.width)

    def _bind_mousewheel(self, _event=None) -> None:
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

    def _unbind_mousewheel(self, _event=None) -> None:
        self.root.unbind_all("<MouseWheel>")

    def _on_mousewheel(self, event) -> None:
        if event.delta:
            self.scroll_canvas.yview_scroll(int(-event.delta / 120), "units")

    def _build_ui(self) -> None:
        # Put the complete two-column interface inside a canvas so shorter
        # displays can reach every control without forcing an oversized window.
        scroll_container = ttk.Frame(self.root)
        scroll_container.pack(fill="both", expand=True)
        scroll_container.columnconfigure(0, weight=1)
        scroll_container.rowconfigure(0, weight=1)

        self.scroll_canvas = tk.Canvas(
            scroll_container, bg="#071426", highlightthickness=0, bd=0
        )
        self.scroll_canvas.grid(row=0, column=0, sticky="nsew")
        self.main_scrollbar = ttk.Scrollbar(
            scroll_container, orient="vertical", command=self.scroll_canvas.yview
        )
        self.main_scrollbar.grid(row=0, column=1, sticky="ns")
        self.scroll_canvas.configure(yscrollcommand=self.main_scrollbar.set)

        outer = ttk.Frame(self.scroll_canvas, padding=14)
        self._scroll_window = self.scroll_canvas.create_window(
            (0, 0), window=outer, anchor="nw"
        )
        outer.bind("<Configure>", self._update_scroll_region)
        self.scroll_canvas.bind("<Configure>", self._resize_scroll_content)
        self.scroll_canvas.bind("<Enter>", self._bind_mousewheel)
        self.scroll_canvas.bind("<Leave>", self._unbind_mousewheel)
        outer.columnconfigure(0, weight=3, minsize=570)
        outer.columnconfigure(1, weight=2, minsize=330)
        outer.rowconfigure(0, weight=1)

        settings = ttk.Frame(outer)
        settings.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        log_column = ttk.Frame(outer)
        log_column.grid(row=0, column=1, sticky="nsew")
        log_column.columnconfigure(0, weight=1)
        log_column.rowconfigure(0, weight=1)

        header = tk.Canvas(
            settings, height=94, bg="#071426", highlightthickness=0, bd=0
        )
        header.pack(fill="x", pady=(0, 12))
        header.update_idletasks()
        header_width = max(header.winfo_width(), 570)
        # Soft nebula shapes and a restrained starfield; no ships or game artwork.
        header.create_oval(header_width * 0.48, -76, header_width * 0.92, 112,
                           fill="#27366D", outline="", stipple="gray25")
        header.create_oval(header_width * 0.64, -54, header_width * 1.04, 104,
                           fill="#164A67", outline="", stipple="gray25")
        header.create_oval(header_width * 0.78, -48, header_width * 1.12, 96,
                           fill="#49356F", outline="", stipple="gray25")
        stars = [
            (18, 15, 1), (64, 68, 1), (112, 25, 2), (158, 78, 1),
            (214, 16, 1), (268, 61, 1), (322, 29, 2), (374, 77, 1),
            (421, 18, 1), (478, 58, 2), (530, 14, 1), (header_width - 24, 72, 1),
        ]
        for x, y, radius in stars:
            header.create_oval(x-radius, y-radius, x+radius, y+radius,
                               fill="#B8E9FF", outline="")
        header.create_text(
            18, 25, anchor="w", text="LEGENDS PRESERVATION SERVER",
            fill="#F1F7FF", font=("Segoe UI", 18, "bold")
        )
        header.create_text(
            19, 57, anchor="w",
            text="LOCAL SERVICE CONTROL  /  STAR TREK LEGENDS",
            fill="#80BBD0", font=("Segoe UI", 8, "bold")
        )
        header.create_line(18, 79, min(header_width - 18, 430), 79,
                           fill="#42D8E8", width=2)

        account = ttk.LabelFrame(settings, text="Player account", padding=7)
        account.pack(fill="x", pady=(0, 7))
        self.account_summary = tk.StringVar(value="Checking Star Trek Legends save data…")
        self.account_status_label = tk.Label(
            account, textvariable=self.account_summary, justify="left",
            anchor="w", font=("Segoe UI", 9), padx=9, pady=7,
            relief="flat", bd=0,
        )
        self.account_status_label.pack(fill="x")
        account_buttons = ttk.Frame(account)
        account_buttons.pack(fill="x", pady=(5, 0))
        export_button = ttk.Button(account_buttons, text="Export player backup…", command=self.export_player_backup)
        export_button.pack(side="left", fill="x", expand=True, padx=(0, 3))
        ToolTip(
            export_button,
            "Create a .reg copy of the complete Star Trek Legends registry save. "
            "Choose where to save it; the file includes private account and device data.",
        )
        import_button = ttk.Button(account_buttons, text="Check and Import Backup…", command=self.import_player_backup)
        import_button.pack(side="left", fill="x", expand=True, padx=(3, 0))
        ToolTip(
            import_button,
            "Inspect a registry backup and compare its readable values with the current save. "
            "After confirmation, the launcher creates a safety backup before replacing the game registry.",
        )
        ttk.Label(
            account,
            text="Automatic protection keeps one permanent baseline and the 10 most recent registry backups. A new rolling backup is made whenever the server starts.",
            wraplength=570,
        ).pack(anchor="w", pady=(6, 2))
        backup_folder_button = ttk.Button(account, text="Open savegame backups folder", command=self.open_backup_folder)
        backup_folder_button.pack(fill="x", pady=(2, 0))
        ToolTip(
            backup_folder_button,
            "Open the folder containing the permanent baseline and rolling registry backups.",
        )

        install = ttk.LabelFrame(settings, text="Game installation", padding=7)
        install.pack(fill="x", pady=(0, 7))
        path_row = ttk.Frame(install)
        path_row.pack(fill="x")
        self.path_entry = ttk.Entry(path_row, textvariable=self.game_folder)
        self.path_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(path_row, text="Browse…", command=self.browse_game_folder).pack(side="left", padx=(6, 0))
        ttk.Label(
            install,
            text="Select the Star Trek Legends folder in your Steam library.",
            wraplength=570,
        ).pack(anchor="w", pady=(4, 0))

        certs = ttk.LabelFrame(settings, text="HTTPS certificate folder", padding=7)
        certs.pack(fill="x", pady=(0, 7))
        folder_row = ttk.Frame(certs)
        folder_row.pack(fill="x")
        self.cert_folder_entry = ttk.Entry(folder_row, textvariable=self.cert_folder)
        self.cert_folder_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(folder_row, text="Browse…", command=self.browse_cert_folder).pack(side="left", padx=(6, 0))
        ttk.Label(
            certs,
            text="Folder must contain cdn0.crt and cdn0.key.",
            wraplength=440,
        ).pack(anchor="w", pady=(4, 0))

        difficulty = ttk.LabelFrame(settings, text="Opponent difficulty", padding=7)
        difficulty.pack(fill="x", pady=(0, 7))
        self._add_slider(difficulty, "PvP battles", self.pvp_modifier)
        self._add_slider(difficulty, "Alliance raids", self.alliance_modifier)

        key_frame = ttk.LabelFrame(settings, text="Alliance Store rotation key", padding=7)
        key_frame.pack(fill="x", pady=(0, 7))
        key_row = ttk.Frame(key_frame)
        key_row.pack(fill="x")
        self.key_status_label = tk.Label(
            key_row, textvariable=self.key_status,
            font=("Segoe UI", 9, "bold"), padx=9, pady=5,
            relief="flat", bd=0,
        )
        self.key_status_label.pack(side="left", anchor="w")
        self.key_button = ttk.Button(key_row, text="Regenerate key", command=self.regenerate_key)
        self.key_button.pack(side="right")
        ttk.Label(
            key_frame,
            text="Controls the Alliance Store offer rotation only. Regenerating this key resets its shuffled "
                 "cycle; the main Store offers are unaffected. Keep the key file private.",
            wraplength=440,
        ).pack(anchor="w", pady=(4, 0))

        launch = ttk.LabelFrame(settings, text="Start server", padding=7)
        launch.pack(fill="x")
        self.run_game_checkbox = ttk.Checkbutton(
            launch, text="Automatically start Star Trek Legends from Steam",
            variable=self.run_game_on_steam, style="Launch.TCheckbutton",
        )
        self.run_game_checkbox.pack(anchor="w", pady=(0, 3))
        ToolTip(
            self.run_game_checkbox,
            "When enabled, the launcher opens Star Trek Legends through Steam "
            "automatically after the preservation services have started. "
            "When disabled, start the game manually from Steam.",
        )
        self.exit_gui_checkbox = ttk.Checkbutton(
            launch, text="Automatically close the launcher GUI when game ends",
            variable=self.exit_gui_on_game_quit, style="Launch.TCheckbutton",
        )
        self.exit_gui_checkbox.pack(anchor="w", pady=(0, 7))
        ToolTip(
            self.exit_gui_checkbox,
            "The preservation services always shut down automatically when "
            "Star Trek Legends exits. When enabled, the launcher GUI also closes. "
            "When disabled, the GUI stays open so you can review the logs or "
            "start another session.",
        )

        buttons = ttk.Frame(launch)
        buttons.pack(fill="x")
        self.normal_button = ttk.Button(
            buttons, text="START PRESERVATION SERVER", style="Accent.TButton", command=lambda: self.start_server("normal")
        )
        self.normal_button.pack(side="left", fill="x", expand=True, padx=(0, 3))
        self.mitm_button = ttk.Button(
            buttons, text="MITM DIAGNOSTICS", style="Diagnostic.TButton", command=lambda: self.start_server("mitm")
        )
        self.mitm_button.pack(side="left", fill="x", expand=True, padx=(3, 0))
        self.status_label = tk.Label(
            launch, textvariable=self.status,
            font=("Segoe UI", 9, "bold"), padx=9, pady=6,
            relief="flat", bd=0, anchor="w",
        )
        self.status_label.pack(anchor="w", pady=(7, 3))
        self.startup_progress = ttk.Progressbar(
            launch, mode="determinate", maximum=100, value=0,
            style="Startup.Horizontal.TProgressbar",
        )
        self.startup_progress.pack(fill="x", pady=(2, 1))

        log_frame = ttk.LabelFrame(log_column, text="Startup log", padding=7)
        log_frame.grid(row=0, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.log_text = tk.Text(
            log_frame, width=38, height=24, wrap="word", state="disabled",
            font=("Consolas", 9), bg="#08182A", fg="#B9D7EC",
            insertbackground="#42D8E8", selectbackground="#24516C",
            relief="flat", padx=9, pady=8, highlightthickness=1,
            highlightbackground="#294766", highlightcolor="#42D8E8",
        )
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

        ttk.Label(
            log_column, text="Service output is also saved in the logs folder.",
            wraplength=235,
        ).grid(row=1, column=0, sticky="w", pady=(6, 3))
        log_actions = ttk.Frame(log_column)
        log_actions.grid(row=2, column=0, sticky="ew", pady=(0, 5))
        log_actions.columnconfigure(0, weight=1)
        log_actions.columnconfigure(1, weight=1)
        ttk.Button(log_actions, text="Clear log", command=self.clear_log).grid(
            row=0, column=0, sticky="ew", padx=(0, 3)
        )
        ttk.Button(log_actions, text="Copy log", command=self.copy_log).grid(
            row=0, column=1, sticky="ew", padx=(3, 0)
        )
        ttk.Button(
            log_column, text="Open logs folder", command=self.open_logs
        ).grid(row=3, column=0, sticky="ew")

    # ------------------------------------------------------------------
    # Player save detection, backup and restore
    # ------------------------------------------------------------------
    def refresh_account_detection(self) -> dict:
        state = game_registry_state()
        data = read_game_registry() if state == "present" else {}

        if state == "missing":
            self.account_summary.set(
                "!  No Star Trek Legends registry account was found.\n"
                "If this is an existing player, restore a registry backup before starting."
            )
            self.account_status_label.configure(bg="#332B24", fg="#FFD18A")
            return {}

        if state == "unreadable":
            self.account_summary.set(
                "!  Could not read the Star Trek Legends registry.\n"
                "Check Windows registry permissions, then restart the launcher."
            )
            self.account_status_label.configure(bg="#3A2630", fg="#FFB2B8")
            return {}

        if not any(key in data for key in ("level", "currency", "sessions", "last_played")):
            self.account_summary.set(
                "!  The game registry key exists, but account details are incomplete.\n"
                "Check the registry or restore a known player backup before starting."
            )
            self.account_status_label.configure(bg="#332B24", fg="#FFD18A")
            return {}

        details = [
            f"Player level: {data.get('level', 'Unknown')}",
            f"Latinum: {data.get('currency', 'Unknown'):,}" if isinstance(data.get("currency"), int) else "Latinum: Unknown",
            f"Game played {data.get('sessions', 'an unknown number of')} times",
        ]
        if isinstance(data.get("last_played"), dt.datetime):
            details.append(f"Last game session: {data['last_played'].strftime('%d %b %Y, %H:%M:%S')}")
        self.account_summary.set("✓  Account data detected\n" + "   " + "\n   ".join(details))
        self.account_status_label.configure(bg="#123B42", fg="#73E6D0")
        return data

    def export_player_backup(self) -> None:
        if os.name != "nt":
            messagebox.showerror(WINDOW_TITLE, "Registry backup export is available on Windows only.", parent=self.root)
            return
        if not read_game_registry():
            if not messagebox.askyesno(WINDOW_TITLE, "The game registry key was not detected. Export it anyway?", parent=self.root):
                return
        destination = filedialog.asksaveasfilename(
            parent=self.root, title="Export Star Trek Legends player backup",
            defaultextension=".reg", initialfile=suggested_backup_filename(read_game_registry().get("level")),
            filetypes=[("Registry files", "*.reg")],
        )
        if not destination:
            return
        result = subprocess.run(
            ["reg.exe", "export", GAME_REGISTRY_EXPORT_KEY, destination, "/y"],
            capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            messagebox.showerror(WINDOW_TITLE, f"Registry export failed:\n{result.stderr or result.stdout}", parent=self.root)
            return
        self._append_log(f"Player registry backup exported to: {destination}")
        messagebox.showinfo(WINDOW_TITLE, f"Player backup exported successfully:\n{destination}", parent=self.root)

    @staticmethod
    def _display_registry_value(value) -> str:
        if value is None:
            return "Not available"
        if isinstance(value, dt.datetime):
            return value.strftime("%d %b %Y, %H:%M:%S")
        if isinstance(value, int):
            return f"{value:,}"
        return str(value)

    def _registry_comparison(self, current: dict, selected: dict, source: Path) -> dict:
        fields = (
            ("Player level", "level"),
            ("Latinum", "currency"),
            ("Game sessions", "sessions"),
            ("Last played", "last_played"),
        )
        rows = []
        changed, unreadable = [], []
        for label, key in fields:
            old, new = current.get(key), selected.get(key)
            if old is None or new is None:
                status = "Not fully comparable"
                unreadable.append(label)
            elif old != new:
                status = "Will change"
                changed.append(label)
            else:
                status = "Unchanged"
            rows.append((
                label,
                self._display_registry_value(old),
                self._display_registry_value(new),
                status,
            ))
        return {
            "filename": source.name,
            "rows": rows,
            "changed_count": len(changed),
            "unreadable": unreadable,
        }

    def _confirm_registry_restore(self, comparison: dict) -> bool:
        dialog = tk.Toplevel(self.root)
        dialog.title(WINDOW_TITLE)
        dialog.transient(self.root)
        dialog.resizable(True, True)
        dialog.geometry("684x422")
        dialog.minsize(650, 390)
        dialog.grab_set()

        container = ttk.Frame(dialog, padding=12)
        container.pack(fill="both", expand=True)
        ttk.Label(
            container,
            text="Review the registry changes before restoring",
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        ttk.Label(
            container,
            text=f"Selected backup: {comparison['filename']}",
            font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(0, 10))

        # Explicit colours are needed here: the application's dark ttk theme can
        # otherwise render the Treeview's default pale text on a white row surface.
        style = ttk.Style(dialog)
        style.configure(
            "Registry.Treeview",
            background="#ffffff",
            foreground="#172033",
            fieldbackground="#ffffff",
            rowheight=22,
            font=("Segoe UI", 9),
        )
        style.map(
            "Registry.Treeview",
            background=[("selected", "#dbeafe")],
            foreground=[("selected", "#172033")],
        )
        style.configure(
            "Registry.Treeview.Heading",
            background="#17304f",
            foreground="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief="raised",
        )
        # Keep the heading dark on hover; the platform theme's default active
        # mapping can otherwise switch to a light background with pale text.
        style.map(
            "Registry.Treeview.Heading",
            background=[("active", "#27496d"), ("pressed", "#10243b")],
            foreground=[("active", "#ffffff"), ("pressed", "#ffffff")],
        )

        table_frame = ttk.Frame(container)
        table_frame.pack(fill="x", expand=False)
        columns = ("field", "current", "selected", "result")
        table = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            height=len(comparison["rows"]),
            selectmode="none",
            style="Registry.Treeview",
        )
        table.heading("field", text="Registry field")
        table.heading("current", text="Current registry")
        table.heading("selected", text="Selected backup")
        table.heading("result", text="Result")
        table.column("field", width=145, minwidth=125, anchor="w", stretch=False)
        table.column("current", width=175, minwidth=130, anchor="w", stretch=True)
        table.column("selected", width=175, minwidth=130, anchor="w", stretch=True)
        table.column("result", width=145, minwidth=125, anchor="w", stretch=False)
        for row in comparison["rows"]:
            table.insert("", "end", values=row)
        table.pack(fill="x", expand=True)

        summary = ttk.Frame(container)
        summary.pack(fill="x", pady=(10, 0))
        ttk.Label(
            summary,
            text=f"Summary: {comparison['changed_count']} displayed field(s) will change.",
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")
        unreadable = comparison["unreadable"]
        ttk.Label(
            summary,
            text=f"Not fully comparable: {', '.join(unreadable) if unreadable else 'none'}.",
            wraplength=700,
        ).pack(anchor="w", pady=(2, 0))

        ttk.Label(
            container,
            text=(
                "The import replaces the complete Star Trek Legends registry key, "
                "including values not shown above.\n"
                "A persistent safety backup of the current registry will be created before importing."
            ),
            justify="left",
            wraplength=710,
        ).pack(anchor="w", pady=(14, 8))
        ttk.Label(
            container,
            text="Do you want to restore this backup?",
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w")

        answer = {"restore": False}
        buttons = ttk.Frame(container)
        buttons.pack(fill="x", pady=(10, 0))

        def finish(restore: bool) -> None:
            answer["restore"] = restore
            dialog.grab_release()
            dialog.destroy()

        ttk.Button(buttons, text="Restore backup", command=lambda: finish(True)).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Cancel", command=lambda: finish(False)).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
        dialog.wait_window()
        return answer["restore"]

    def open_backup_folder(self) -> None:
        try:
            BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
            PERMANENT_DIR.mkdir(parents=True, exist_ok=True)
            ROLLING_DIR.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(BACKUP_ROOT))
            else:
                messagebox.showinfo(WINDOW_TITLE, f"Backup folder: {BACKUP_ROOT}", parent=self.root)
        except OSError as exc:
            messagebox.showerror(WINDOW_TITLE, f"Could not open the backup folder: {exc}", parent=self.root)

    def import_player_backup(self) -> None:
        if os.name != "nt":
            messagebox.showerror(WINDOW_TITLE, "Registry backup import is available on Windows only.", parent=self.root)
            return
        game_running = False
        try:
            process_check = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Star Trek.exe", "/NH", "/FO", "CSV"],
                capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, check=False,
            )
            game_running = '"Star Trek.exe"' in process_check.stdout
        except OSError:
            game_running = True  # If process state cannot be checked, do not risk a live restore.
        if (
            (self.supervisor and self.supervisor.poll() is None)
            or port_open(80)
            or game_running
        ):
            messagebox.showwarning(
                WINDOW_TITLE,
                "Stop the preservation server and close Star Trek Legends before restoring a registry backup.",
                parent=self.root,
            )
            return
        selected_path = filedialog.askopenfilename(
            parent=self.root,
            title="Select a Star Trek Legends registry backup to inspect",
            initialdir=str(BACKUP_ROOT if BACKUP_ROOT.exists() else ROOT),
            filetypes=[("Registry files", "*.reg")],
        )
        if not selected_path:
            return
        source = Path(selected_path)
        if not validate_registry_export(source):
            messagebox.showerror(
                WINDOW_TITLE,
                "This file does not appear to contain the expected Star Trek Legends registry key. Nothing was changed.",
                parent=self.root,
            )
            return

        state = game_registry_state()
        if state == "unreadable":
            messagebox.showerror(
                WINDOW_TITLE,
                "The current game registry cannot be read. Restore was cancelled to protect the existing save.",
                parent=self.root,
            )
            return
        current = read_game_registry() if state == "present" else {}
        selected_data = read_registry_export_summary(source)
        if not self._confirm_registry_restore(
            self._registry_comparison(current, selected_data, source)
        ):
            return

        # Copy the selected file before creating the pre-restore rolling backup.
        # Rotation may otherwise delete the oldest file, which could be the one
        # the player has just selected for restoration.
        selected_temp_path = None
        try:
            with tempfile.NamedTemporaryFile(prefix="legends_registry_selected_", suffix=".reg", delete=False) as handle:
                selected_temp_path = Path(handle.name)
            shutil.copyfile(source, selected_temp_path)
        except OSError as exc:
            if selected_temp_path:
                selected_temp_path.unlink(missing_ok=True)
            messagebox.showerror(WINDOW_TITLE, f"Could not prepare the selected backup for import: {exc}", parent=self.root)
            return

        persistent_safety_backup = None
        if state == "present":
            try:
                persistent_safety_backup = create_rolling_backup()
                self._append_log(f"Created pre-restore safety backup: {persistent_safety_backup}")
            except RegistryBackupError as exc:
                messagebox.showerror(
                    WINDOW_TITLE,
                    f"A safety backup could not be created, so the restore was cancelled.\n\n{exc}",
                    parent=self.root,
                )
                selected_temp_path.unlink(missing_ok=True)
                return

        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(prefix="legends_registry_safety_", suffix=".reg", delete=False) as handle:
                temp_path = Path(handle.name)
            current_export = subprocess.run(
                ["reg.exe", "export", GAME_REGISTRY_EXPORT_KEY, str(temp_path), "/y"],
                capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
            )
            had_current_key = current_export.returncode == 0
            if state == "present" and not had_current_key:
                raise OSError(
                    current_export.stderr or current_export.stdout
                    or "Could not create the temporary rollback export; restore was cancelled."
                )
            if had_current_key and not validate_registry_export(temp_path):
                raise OSError("The temporary safety export could not be validated; restore was cancelled.")
            if not had_current_key:
                temp_path.unlink(missing_ok=True)
                temp_path = None

            # Delete first so values absent from an older backup are removed too.
            deleted = subprocess.run(
                ["reg.exe", "delete", GAME_REGISTRY_EXPORT_KEY, "/f"],
                capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
            ) if had_current_key else None
            if deleted is not None and deleted.returncode != 0:
                raise OSError(deleted.stderr or deleted.stdout or "Could not clear the existing game registry key.")

            import_error = ""
            try:
                imported = subprocess.run(
                    ["reg.exe", "import", str(selected_temp_path)],
                    capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
                )
            except OSError as exc:
                imported = None
                import_error = str(exc)

            verify_path = None
            try:
                with tempfile.NamedTemporaryFile(prefix="legends_registry_verify_", suffix=".reg", delete=False) as handle:
                    verify_path = Path(handle.name)
                verification = subprocess.run(
                    ["reg.exe", "export", GAME_REGISTRY_EXPORT_KEY, str(verify_path), "/y"],
                    capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
                )
                verified = verification.returncode == 0 and validate_registry_export(verify_path)
            except OSError as exc:
                verified = False
                import_error = import_error or str(exc)
            finally:
                if verify_path:
                    verify_path.unlink(missing_ok=True)
            if imported is None or imported.returncode != 0 or not verified:
                rollback_message = ""
                if had_current_key and temp_path and temp_path.exists():
                    rollback = subprocess.run(
                        ["reg.exe", "import", str(temp_path)],
                        capture_output=True, text=True, creationflags=CREATE_NO_WINDOW,
                    )
                    rollback_message = (
                        " Previous registry data was restored."
                        if rollback.returncode == 0
                        else " WARNING: automatic restoration failed; use the persistent safety backup."
                    )
                messagebox.showerror(
                    WINDOW_TITLE,
                    f"Registry import could not be verified. {import_error or ((imported.stderr or imported.stdout) if imported else '')}{rollback_message}",
                    parent=self.root,
                )
                self.refresh_account_detection()
                return

            self._append_log(f"Imported player registry backup: {source}")
            if persistent_safety_backup:
                self._append_log(f"Previous registry state retained at: {persistent_safety_backup}")
            self.refresh_account_detection()
            messagebox.showinfo(
                WINDOW_TITLE,
                "Player backup imported and registry values verified. Restart Star Trek Legends to load the restored save.",
                parent=self.root,
            )
        except OSError as exc:
            messagebox.showerror(WINDOW_TITLE, f"Could not import the registry backup: {exc}", parent=self.root)
        finally:
            if temp_path:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            if selected_temp_path:
                try:
                    selected_temp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # Server configuration and diagnostic controls
    # ------------------------------------------------------------------
    def browse_cert_folder(self) -> None:
        selected = filedialog.askdirectory(title="Select the HTTPS certificate folder")
        if selected:
            self.cert_folder.set(selected)

    def _certificate_paths(self) -> tuple[Path, Path]:
        folder = Path(self.cert_folder.get().strip()).expanduser()
        return folder / "cdn0.crt", folder / "cdn0.key"

    def _add_slider(self, parent: ttk.Frame, label: str, variable: tk.DoubleVar) -> None:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=18).pack(side="left")
        value_label = ttk.Label(row, width=5, anchor="e")
        value_label.pack(side="right")
        scale = ttk.Scale(
            row, from_=0.5, to=1.5, variable=variable,
            command=lambda value, v=variable, out=value_label: self._update_slider(v, out, value),
        )
        scale.pack(side="left", fill="x", expand=True, padx=8)
        scale.bind("<ButtonRelease-1>", lambda _event, v=variable, out=value_label: self._snap_slider(v, out))
        self._update_slider(variable, value_label, variable.get())

    @staticmethod
    def _update_slider(variable: tk.DoubleVar, label: ttk.Label, value) -> None:
        snapped = round(float(value) * 10) / 10
        label.configure(text=f"{snapped:.1f}×")

    @staticmethod
    def _snap_slider(variable: tk.DoubleVar, label: ttk.Label) -> None:
        value = round(variable.get() * 10) / 10
        variable.set(min(1.5, max(0.5, value)))
        label.configure(text=f"{variable.get():.1f}×")

    # ------------------------------------------------------------------
    # Launcher logging and status display
    # ------------------------------------------------------------------
    def _append_log(self, message: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{stamp}] {message}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _append_startup_log_file(self, path: Path, message: str) -> None:
        """Write preflight messages to the persistent launcher log."""
        stamp = time.strftime("%H:%M:%S")
        try:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"[{stamp}] {message}\n")
        except OSError as exc:
            self._append_log(f"Could not write startup message to {path}: {exc}")
        self._append_log(message)

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._append_log("Visible log cleared. Saved log files are unchanged.")

    def copy_log(self) -> None:
        content = self.log_text.get("1.0", "end-1c")
        if not content:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self._append_log("Visible log copied to the clipboard.")

    def browse_game_folder(self) -> None:
        selected = filedialog.askdirectory(title="Select the game installation folder")
        if selected:
            self.game_folder.set(selected)

    def _refresh_key_status(self) -> None:
        secret = get_rotation_secret()
        if secret:
            self.key_status.set("✓  Alliance Store key generated")
            self.key_status_label.configure(bg="#E2F3E6", fg="#176B35")
        else:
            self.key_status.set("!  Alliance Store key not generated")
            self.key_status_label.configure(bg="#FCECCB", fg="#805500")
        self.key_button.configure(state="disabled" if self.starting else "normal")

    def _set_status(self, message: str, success: bool = False) -> None:
        self.status.set(message)
        if success:
            self.status_label.configure(bg="#E2F3E6", fg="#176B35")
        else:
            self.status_label.configure(bg="#172D45", fg="#B6CBE0")

    def regenerate_key(self) -> None:
        if self.starting:
            return
        if KEY_FILE.exists() and not messagebox.askyesno(
            WINDOW_TITLE,
            "Regenerating the key resets the Alliance Store rotation only. Main Store offers are unaffected. Continue?",
            parent=self.root,
        ):
            return
        try:
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            secret = secrets.token_hex(32)
            temporary = KEY_FILE.with_suffix(".key.tmp")
            temporary.write_text(secret + "\n", encoding="ascii")
            os.replace(temporary, KEY_FILE)
            self._append_log("A new Alliance Store rotation key was generated and saved locally.")
            self._append_log("The next server start will initialise a new Alliance Store rotation cycle.")
            self._refresh_key_status()
        except OSError as exc:
            messagebox.showerror(WINDOW_TITLE, f"Could not save the key:\n{exc}", parent=self.root)

    # ------------------------------------------------------------------
    # Service startup, monitoring and shutdown
    # ------------------------------------------------------------------
    def _save_current_settings(self, bindata: Path) -> None:
        write_settings({
            "game_install_folder": str(Path(self.game_folder.get()).expanduser().resolve()),
            "bindata_path": str(bindata),
            "pvp_modifier": self._valid_modifier(self.pvp_modifier.get()),
            "alliance_modifier": self._valid_modifier(self.alliance_modifier.get()),
            "https_cert_folder": str(Path(self.cert_folder.get().strip()).expanduser().resolve()),
            "run_game_on_steam": bool(self.run_game_on_steam.get()),
            "exit_gui_on_game_quit": bool(self.exit_gui_on_game_quit.get()),
        })

    def _prepare_environment(
        self, bindata: Path, initial_account_approved: str | None = None
    ) -> dict[str, str]:
        environment = os.environ.copy()
        environment.pop("LEGENDS_FRESH_PLAYER_APPROVED", None)
        environment.pop("LEGENDS_INITIAL_ACCOUNT_APPROVED", None)
        if initial_account_approved:
            environment["LEGENDS_INITIAL_ACCOUNT_APPROVED"] = initial_account_approved
        environment["LEGENDS_BINDATA_PATH"] = str(bindata)
        cert_file, key_file = self._certificate_paths()
        environment["LEGENDS_HTTPS_CERT_FILE"] = str(cert_file)
        environment["LEGENDS_HTTPS_KEY_FILE"] = str(key_file)
        environment["LEGENDS_PVP_BOT_POWER_MODIFIER"] = f"{self._valid_modifier(self.pvp_modifier.get()):.1f}"
        environment["LEGENDS_ALLIANCE_BOT_POWER_MODIFIER"] = f"{self._valid_modifier(self.alliance_modifier.get()):.1f}"
        environment["LEGENDS_LAUNCH_GAME_ON_STEAM"] = "1" if self.run_game_on_steam.get() else "0"
        environment["LEGENDS_EXIT_GUI_ON_GAME_QUIT"] = "1" if self.exit_gui_on_game_quit.get() else "0"
        secret = get_rotation_secret()
        if not secret:
            secret = secrets.token_hex(32)
            KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
            temporary = KEY_FILE.with_suffix(".key.tmp")
            temporary.write_text(secret + "\n", encoding="ascii")
            os.replace(temporary, KEY_FILE)
            self._append_log("Generated the initial Alliance Store rotation key.")
            self._refresh_key_status()
        environment["LEGENDS_ROTATION_SECRET"] = secret
        environment["LEGENDS_SUPERVISOR_TOKEN"] = secrets.token_urlsafe(32)
        return environment

    def start_server(self, mode: str) -> None:
        if self.starting or (self.supervisor and self.supervisor.poll() is None):
            return
        selected = self.game_folder.get().strip()
        if not selected:
            messagebox.showerror(WINDOW_TITLE, "Select the game installation folder first.", parent=self.root)
            return
        bindata = resolve_bindata_path(selected)
        if not bindata:
            messagebox.showerror(
                WINDOW_TITLE,
                "The bindata file was not found in the selected folder.\n"
                "Select the main game installation folder, not the Steam library root.",
                parent=self.root,
            )
            return
        cert_file, key_file = self._certificate_paths()
        if not cert_file.is_file() or not key_file.is_file():
            messagebox.showerror(
                WINDOW_TITLE,
                f"The certificate folder must contain both files:\n{cert_file}\n{key_file}",
                parent=self.root,
            )
            return
        mitmdump_in_venv = ROOT / ".venv" / "Scripts" / "mitmdump.exe"
        if mode == "mitm" and not (mitmdump_in_venv.is_file() or shutil.which("mitmdump") or shutil.which("mitmdump.exe")):
            messagebox.showerror(
                WINDOW_TITLE,
                "mitmdump was not found on PATH. Install mitmproxy in the Python environment "
                "used by this launcher, then try again.",
                parent=self.root,
            )
            return
        supervisor = NORMAL_SUPERVISOR if mode == "normal" else MITM_SUPERVISOR
        if not supervisor.is_file():
            messagebox.showerror(WINDOW_TITLE, f"Missing supervisor script:\n{supervisor}", parent=self.root)
            return
        python_command = find_python_command()
        if not python_command:
            messagebox.showerror(
                WINDOW_TITLE,
                "The local Python environment was not found or is not usable.\n\n"
                "Run 'Set Up Legends Preservation Server.bat' in the preservation server folder, "
                "wait for it to finish, then reopen the launcher. The server uses the "
                "project's .venv environment and does not install packages globally.",
                parent=self.root,
            )
            return

        log_name = "launcher_mitm.log" if mode == "mitm" else "launcher.log"
        LOG_DIR = ROOT / "logs"
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            self.log_path = LOG_DIR / log_name
            self.log_path.write_text("", encoding="utf-8")
        except OSError as exc:
            messagebox.showerror(
                WINDOW_TITLE,
                f"Could not prepare the launcher log file:\n{LOG_DIR / log_name}\n\n{exc}",
                parent=self.root,
            )
            return

        def log_preflight(message: str) -> None:
            self._append_startup_log_file(self.log_path, message)

        preservation_account = ROOT / "server" / "account.json"
        initial_account_approved = None
        if preservation_account.exists():
            try:
                with preservation_account.open("r", encoding="utf-8") as handle:
                    saved_account = json.load(handle)
                if not isinstance(saved_account, dict) or not saved_account:
                    raise ValueError("The file does not contain a non-empty JSON object.")
            except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
                message = (
                    f"ERROR: Existing preservation-server account is invalid; startup cancelled. "
                    f"File: {preservation_account}. Detail: {exc}"
                )
                log_preflight(message)
                messagebox.showerror(WINDOW_TITLE, message, parent=self.root)
                return
            log_preflight(
                f"Existing preservation-server account detected: {preservation_account}"
            )
        else:
            registry_state = game_registry_state()
            registry_data = read_game_registry() if registry_state == "present" else {}

            if registry_state == "unreadable":
                message = (
                    "ERROR: The Star Trek Legends registry could not be read. "
                    "Startup cancelled; check Windows registry permissions."
                )
                log_preflight(message)
                messagebox.showerror(WINDOW_TITLE, message, parent=self.root)
                return

            level = registry_data.get("level")
            sessions = registry_data.get("sessions")
            if registry_state == "present" and isinstance(level, int) and level > 1:
                initial_account_approved = "returning_game_player"
                log_preflight(
                    "No preservation-server account exists. Registry player level "
                    f"{level} identifies an established game account; preparing first-time "
                    "preservation-server setup for a returning game player."
                )
            else:
                if registry_state == "present":
                    registry_summary = (
                        f"Registry player level: {level if level is not None else 'Unknown'}\n"
                        f"Recorded game sessions: {sessions if sessions is not None else 'Unknown'}\n\n"
                    )
                    question = (
                        "No preservation-server account was found. The game registry exists, "
                        "but its values do not conclusively identify an established account.\n\n"
                        f"{registry_summary}"
                        "Is this a brand-new Star Trek Legends player?\n\n"
                        "Yes = New game player\n"
                        "No = Existing game player installing the preservation server for the first time"
                    )
                else:
                    question = (
                        "No preservation-server account or Star Trek Legends registry save was found.\n\n"
                        "Is this a brand-new Star Trek Legends player?\n\n"
                        "Yes = New game player\n"
                        "No = Existing game player (you must restore your own registry backup first)"
                    )

                is_new_game_player = messagebox.askyesno(
                    "First-time Preservation Server Setup",
                    question,
                    parent=self.root,
                )
                if is_new_game_player:
                    initial_account_approved = "new_player"
                    log_preflight(
                        "No preservation-server account exists. User confirmed a new game player."
                    )
                elif registry_state == "present":
                    initial_account_approved = "returning_game_player"
                    log_preflight(
                        "No preservation-server account exists. User confirmed an existing game "
                        "player installing the preservation server for the first time."
                    )
                else:
                    message = (
                        "Startup cancelled. You identified yourself as an existing game player, "
                        "but no Star Trek Legends registry save was found. Restore your own "
                        "registry backup before starting the preservation server."
                    )
                    log_preflight(message)
                    messagebox.showwarning(WINDOW_TITLE, message, parent=self.root)
                    return

        # Protect an existing Windows game save before any preservation-server
        # initialisation. A failed or incomplete backup must stop startup.
        try:
            backup_result = create_startup_backups()
        except Exception as exc:
            backup_result = {
                "permanent": None, "rolling": None, "warnings": [str(exc)],
                "registry_present": None,
            }
        permanent_backup = backup_result.get("permanent")
        rolling_backup = backup_result.get("rolling")
        registry_present = backup_result.get("registry_present")
        for warning in backup_result.get("warnings", []):
            log_preflight(f"REGISTRY BACKUP WARNING: {warning}")

        if registry_present is True:
            if backup_result.get("warnings") or not permanent_backup or not rolling_backup:
                failure = (
                    "Registry backup failed or was incomplete. The preservation server "
                    "has NOT been started, so the existing game save remains untouched. "
                    "Check the launcher log and savegamebackups folder before trying again."
                )
                log_preflight(f"ERROR: {failure}")
                messagebox.showerror(WINDOW_TITLE, failure, parent=self.root)
                return
            log_preflight(f"Permanent registry baseline: {permanent_backup}")
            log_preflight(f"Created rolling registry backup: {rolling_backup}")
        elif registry_present is False:
            log_preflight(
                "No Star Trek Legends registry save exists; registry backup is not applicable "
                "for this new game installation."
            )
        else:
            failure = (
                "The Star Trek Legends registry could not be verified, so a safety backup "
                "cannot be guaranteed. Startup has been cancelled."
            )
            log_preflight(f"ERROR: {failure}")
            messagebox.showerror(WINDOW_TITLE, failure, parent=self.root)
            return

        if (
            not preservation_account.exists()
            and initial_account_approved == "returning_game_player"
            and registry_state == "present"
            and isinstance(level, int)
            and level > 1
        ):
            try:
                # Re-read after the verified registry backup so the account is
                # reconstructed from the current, protected Windows save.
                current_registry_data = read_game_registry()
                initial_account = create_initial_account_from_registry(
                    preservation_account, current_registry_data
                )
                log_preflight(
                    "Created initial preservation account from the existing game registry "
                    f"(player level {initial_account['playerLevel']}, localVersion 1)."
                )
            except Exception as exc:
                failure = (
                    "Could not safely reconstruct the preservation account from the game "
                    f"registry. Startup has been cancelled. Detail: {exc}"
                )
                log_preflight(f"ERROR: {failure}")
                messagebox.showerror(WINDOW_TITLE, failure, parent=self.root)
                return

        self._save_current_settings(bindata)
        environment = self._prepare_environment(
            bindata, initial_account_approved=initial_account_approved
        )
        # Start reading after the preflight entries, but before the supervisor
        # can append its first output line.
        self.last_log_position = self.log_path.stat().st_size
        self.supervisor_log = self.log_path.open("ab", buffering=0)
        command = python_command + ["-u", str(supervisor)]
        try:
            self.supervisor = subprocess.Popen(
                command,
                cwd=str(ROOT),
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=self.supervisor_log,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            self.supervisor_log.close()
            self.supervisor_log = None
            messagebox.showerror(WINDOW_TITLE, f"Could not start the supervisor:\n{exc}", parent=self.root)
            return

        self.launch_mode = mode
        self.starting = True
        self.last_stage = "Starting Flask server…"
        self.start_started_at = time.monotonic()
        self.supervisor_confirmed_ready = False
        self.status.set("Starting services…")
        self.startup_progress.configure(value=5)
        self._set_buttons(False)
        self._append_log("Starting Flask server…")
        self.root.after(250, self._poll_startup)

    def _set_buttons(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.normal_button.configure(state=state)
        self.mitm_button.configure(state=state)
        self.path_entry.configure(state="normal" if enabled else "disabled")
        self.cert_folder_entry.configure(state="normal" if enabled else "disabled")
        self.key_button.configure(state=state)
        self.run_game_checkbox.configure(state=state)
        self.exit_gui_checkbox.configure(state=state)

    def _read_supervisor_log(self) -> str:
        if not self.log_path or not self.log_path.exists():
            return ""
        try:
            with self.log_path.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(self.last_log_position)
                content = handle.read()
                self.last_log_position = handle.tell()
            return content
        except OSError:
            return ""

    def _set_stage(self, status: str, log_line: str | None = None) -> None:
        if getattr(self, "last_stage", None) != status:
            self.last_stage = status
            self._set_status(status)
            stage = status.casefold()
            if "flask" in stage:
                progress = 20 if self.launch_mode == "mitm" else 25
            elif "mitmproxy" in stage:
                progress = 55
            elif "https" in stage:
                progress = 75
            else:
                progress = int(self.startup_progress["value"])
            self.startup_progress.configure(value=progress)
            if log_line:
                self._append_log(log_line)

    def _startup_failure_log_hint(self, timed_out: bool = False) -> str:
        """Choose the service log most likely to explain the current startup failure."""
        # Supervisors include an explicit service-log path in their exception text.
        # Prefer that exact path when available, then fall back to readiness checks.
        if self.log_path and self.log_path.is_file():
            try:
                supervisor_text = self.log_path.read_text(encoding="utf-8", errors="replace")
                referenced_logs = re.findall(r"logs[/\\]([A-Za-z0-9_.-]+\.log)", supervisor_text)
                if referenced_logs:
                    return f"logs/{referenced_logs[-1]}"
            except OSError:
                pass

        if self.launch_mode == "mitm":
            flask_port, proxy_port, https_port = 5000, 80, 443
            if not port_open(flask_port):
                return "logs/flask_server_mitm_test.log"
            if not port_open(proxy_port):
                return "logs/mitmproxy_test.log"
            if not port_open(https_port):
                return "logs/https_endpoint_mitm_test.log"
            return "logs/preservation_supervisor_mitm.log"

        if not port_open(80):
            return "logs/flask_server.log"
        if not port_open(443):
            return "logs/https_endpoint.log"
        return "logs/preservation_supervisor.log"

    def _poll_startup(self) -> None:
        if not self.starting:
            return
        output = self._read_supervisor_log()
        for line in output.splitlines():
            stripped = line.strip()
            if stripped:
                self._append_log(stripped)
                if "All services started." in stripped or "All test services started." in stripped:
                    self.supervisor_confirmed_ready = True

        if self.supervisor and self.supervisor.poll() is not None:
            self.starting = False
            self.startup_progress.configure(value=0)
            failure_log = self._startup_failure_log_hint()
            self._set_status(f"Startup failed — check {failure_log}.")
            self._append_log(f"Supervisor exited with code {self.supervisor.returncode}.")
            self._append_log(f"Most relevant service log: {failure_log}")
            self._set_buttons(True)
            self._close_supervisor_log()
            return

        elapsed = time.monotonic() - self.start_started_at
        if self.launch_mode == "normal":
            flask_ready = port_open(80)
            https_ready = port_open(443)
            if flask_ready and not https_ready:
                self._set_stage("Flask started — starting HTTPS endpoint…", "Flask server is responding on port 80.")
            if flask_ready and https_ready and self.supervisor_confirmed_ready:
                self._startup_succeeded("Standard services are ready.")
                return
        else:
            flask_ready = port_open(5000)
            proxy_ready = port_open(80)
            https_ready = port_open(443)
            if flask_ready and not proxy_ready:
                self._set_stage("Flask started — starting mitmproxy…", "Flask test server is responding on port 5000.")
            elif proxy_ready and not https_ready:
                self._set_stage("mitmproxy started — starting HTTPS endpoint…", "mitmproxy is listening on port 80.")
            if flask_ready and proxy_ready and https_ready and self.supervisor_confirmed_ready:
                self._startup_succeeded("MITM troubleshooting services are ready.")
                return

        if elapsed > 45:
            self.starting = False
            self.startup_progress.configure(value=0)
            failure_log = self._startup_failure_log_hint(timed_out=True)
            self._set_status(f"Startup timed out — check {failure_log}.")
            self._append_log("Timed out waiting for service readiness. Stopping the incomplete service process tree.")
            self._append_log(f"Most relevant service log: {failure_log}")
            if self.supervisor and self.supervisor.poll() is None and os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(self.supervisor.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW, check=False,
                )
                try:
                    self.supervisor.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
                runtime_copy = ROOT / "_server_mitm_test_runtime.py"
                if self.launch_mode == "mitm" and self.supervisor.poll() is not None:
                    runtime_copy.unlink(missing_ok=True)
            self._set_buttons(True)
            self._close_supervisor_log()
            return
        self.root.after(500, self._poll_startup)

    def _startup_succeeded(self, detail: str) -> None:
        self.starting = False
        self._set_status("✓  Server running — safe to load the game.", success=True)
        self.startup_progress.configure(value=100)
        self._append_log(detail)
        if self.run_game_on_steam.get():
            self._append_log("Server started — launching Star Trek Legends through Steam.")
            try:
                os.startfile("steam://launch/2765460")  # type: ignore[attr-defined]
                self._append_log("Sent Steam launch request for Star Trek Legends (App ID 2765460).")
            except OSError as exc:
                self._append_log(f"Could not open the Steam game link: {exc}")
                self._append_log("You can still launch Star Trek Legends manually from Steam.")
        else:
            self._append_log("Automatic Steam launch is disabled. Start Star Trek Legends manually from Steam.")
        self._close_supervisor_log()
        # Leave launch controls disabled while this supervisor is running.
        self._set_buttons(False)
        self.root.after(1500, self._monitor_supervisor)

    def _monitor_supervisor(self) -> None:
        output = self._read_supervisor_log()
        for line in output.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            self._append_log(stripped)
            lowered = stripped.casefold()
            if "game shutdown detected" in lowered:
                self._set_status("Game shutdown — saving and exiting GUI…")
            elif "saving mitm capture" in lowered:
                self._set_status("Saving MITM capture…")
            elif "shutting down flask" in lowered:
                self._set_status("Shutting down Flask…")
            elif "shutting down https" in lowered:
                self._set_status("Shutting down HTTPS endpoint…")
            elif "capture file closed" in lowered:
                self._set_status("MITM capture saved — shutting down services…")

        if self.supervisor and self.supervisor.poll() is None:
            self.root.after(500, self._monitor_supervisor)
            return
        return_code = self.supervisor.returncode if self.supervisor else None
        if self.supervisor:
            self._append_log(f"Supervisor stopped (code {return_code}).")
        self.supervisor = None
        self._refresh_key_status()

        if return_code == 0:
            self.startup_progress.configure(value=0)
            self._set_status("Game shutdown — preservation services stopped.")
            self._append_log("Star Trek Legends has exited. All preservation services have stopped.")
            if self.exit_gui_on_game_quit.get():
                self._append_log("Closing the launcher as requested.")
                self.root.after(1200, self.root.destroy)
            else:
                self._append_log("Keeping the launcher open as requested.")
                self._set_buttons(True)
            return

        self.startup_progress.configure(value=0)
        failure_log = self._startup_failure_log_hint()
        self._set_status(f"Server stopped unexpectedly — check {failure_log}.")
        self._append_log(f"Most relevant service log: {failure_log}")
        self._set_buttons(True)

    def _close_supervisor_log(self) -> None:
        if self.supervisor_log:
            try:
                self.supervisor_log.close()
            except OSError:
                pass
            self.supervisor_log = None

    def open_logs(self) -> None:
        folder = ROOT / "logs"
        folder.mkdir(exist_ok=True)
        if os.name == "nt":
            os.startfile(folder)  # type: ignore[attr-defined]
        else:
            messagebox.showinfo(WINDOW_TITLE, str(folder), parent=self.root)

    def on_close(self) -> None:
        if self.supervisor and self.supervisor.poll() is None:
            if not messagebox.askyesno(
                WINDOW_TITLE,
                "The preservation services are still running. Close the GUI anyway?\n"
                "The supervisor will continue monitoring the game and stop services when it exits.",
                parent=self.root,
            ):
                return
        self._close_supervisor_log()
        self._release_windows_taskbar_icons()
        self.root.destroy()


if __name__ == "__main__":
    application = tk.Tk()
    LegendsPreservationGUI(application)
    application.mainloop()
