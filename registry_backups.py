"""Create and validate protected Windows registry save backups."""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import subprocess
import sys

# ----------------------------------------------------------------------
# Paths and registry configuration
# ----------------------------------------------------------------------
# In a PyInstaller one-file launcher, __file__ points into the temporary
# extraction directory. Keep GUI-created backups beside the executable instead.
ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
BACKUP_ROOT = ROOT / "savegamebackups"
PERMANENT_DIR = BACKUP_ROOT / "permanent"
ROLLING_DIR = BACKUP_ROOT / "rolling"
ROLLING_BACKUP_LIMIT = 10
REGISTRY_EXPORT_KEY = r"HKCU\SOFTWARE\Tilting Point\Star Trek"
EXPECTED_REGISTRY_HEADER = "[HKEY_CURRENT_USER\\SOFTWARE\\Tilting Point\\Star Trek]"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)



# ----------------------------------------------------------------------
# Backup validation and naming
# ----------------------------------------------------------------------
class RegistryBackupError(RuntimeError):
    """Raised when a registry backup cannot be safely created."""


def suggested_backup_filename(level: object = None, now: dt.datetime | None = None) -> str:
    timestamp = (now or dt.datetime.now().astimezone()).strftime("%Y-%m-%d_%H-%M-%S")
    try:
        level_number = int(level)
        level_text = str(level_number) if level_number >= 0 else "Unknown"
    except (TypeError, ValueError, OverflowError):
        level_text = "Unknown"
    return f"{timestamp}_Level_{level_text}.reg"


def validate_registry_export(path: Path) -> bool:
    try:
        content = path.read_text(encoding="utf-16", errors="replace")
    except (OSError, UnicodeError):
        try:
            content = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return False
    return EXPECTED_REGISTRY_HEADER.casefold() in content.casefold()



# ----------------------------------------------------------------------
# Registry export helpers
# ----------------------------------------------------------------------
def _current_player_level() -> int | None:
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"SOFTWARE\Tilting Point\Star Trek") as key:
            for index in range(winreg.QueryInfoKey(key)[1]):
                name, value, _kind = winreg.EnumValue(key, index)
                if name.casefold().startswith("0 playerlevel"):
                    return int(value)
    except (OSError, TypeError, ValueError):
        return None
    return None


def _unique_destination(folder: Path, level: int | None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    filename = suggested_backup_filename(level)
    destination = folder / filename
    suffix = 1
    while destination.exists():
        timestamp_part, level_part = filename[:-4].rsplit("_Level_", 1)
        destination = folder / f"{timestamp_part}_{suffix:02d}_Level_{level_part}.reg"
        suffix += 1
    return destination


def _export_registry(destination: Path) -> Path:
    if os.name != "nt":
        raise RegistryBackupError("Registry exports are available on Windows only.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["reg.exe", "export", REGISTRY_EXPORT_KEY, str(destination), "/y"],
        capture_output=True, text=True, creationflags=CREATE_NO_WINDOW, check=False,
    )
    if result.returncode != 0 or not validate_registry_export(destination):
        try:
            destination.unlink(missing_ok=True)
        except OSError:
            pass
        detail = (result.stderr or result.stdout or "The exported file failed validation.").strip()
        raise RegistryBackupError(detail)
    return destination



# ----------------------------------------------------------------------
# Backup lifecycle
# ----------------------------------------------------------------------
def create_permanent_backup() -> Path:
    """Create the protected baseline only when no valid permanent export exists."""
    if os.name != "nt":
        raise RegistryBackupError("Registry exports are available on Windows only.")
    PERMANENT_DIR.mkdir(parents=True, exist_ok=True)
    for candidate in sorted(PERMANENT_DIR.glob("*.reg"), key=lambda item: item.stat().st_mtime):
        if validate_registry_export(candidate):
            return candidate
    return _export_registry(_unique_destination(PERMANENT_DIR, _current_player_level()))


def create_rolling_backup() -> Path:
    """Create a validated rolling export, then retain only the newest ten."""
    if os.name != "nt":
        raise RegistryBackupError("Registry exports are available on Windows only.")
    ROLLING_DIR.mkdir(parents=True, exist_ok=True)
    destination = _unique_destination(ROLLING_DIR, _current_player_level())
    temporary = destination.with_name(f".{destination.stem}.exporting.reg")
    try:
        _export_registry(temporary)
        os.replace(temporary, destination)
    except Exception:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    backups = sorted(
        (item for item in ROLLING_DIR.glob("*.reg") if validate_registry_export(item)),
        key=lambda item: (item.stat().st_mtime_ns, item.name.casefold()),
        reverse=True,
    )
    for obsolete in backups[ROLLING_BACKUP_LIMIT:]:
        try:
            obsolete.unlink()
        except OSError as exc:
            raise RegistryBackupError(
                f"Created {destination.name}, but could not remove old backup {obsolete.name}: {exc}"
            ) from exc
    return destination


def create_startup_backups() -> dict[str, object]:
    """Create registry backups when a game registry save exists."""
    result: dict[str, object] = {
        "permanent": None,
        "rolling": None,
        "warnings": [],
        "registry_present": None,
    }
    if os.name != "nt":
        result["warnings"].append("Registry backups are available on Windows only.")
        return result

    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"SOFTWARE\Tilting Point\Star Trek"
        ):
            pass
        result["registry_present"] = True
    except FileNotFoundError:
        result["registry_present"] = False
        return result
    except OSError as exc:
        result["warnings"].append(
            f"Could not inspect the Star Trek Legends registry key: {exc}"
        )
        return result

    try:
        result["permanent"] = create_permanent_backup()
    except (RegistryBackupError, OSError) as exc:
        result["warnings"].append(f"Permanent backup was not created: {exc}")
    try:
        result["rolling"] = create_rolling_backup()
    except (RegistryBackupError, OSError) as exc:
        result["warnings"].append(f"Rolling backup was not created: {exc}")
    return result
