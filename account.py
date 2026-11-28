"""Account storage and client-supplied player profile data."""

from __future__ import annotations

import atexit
import copy
import json
import os
import threading
import time
from typing import Any, Callable


class AccountService:
    """Own the saved account snapshot and the local player profile."""

    PLAYER_DATA_SCHEMA_VERSION = 1
    ACCOUNT_SAVE_DEBOUNCE_SECONDS = 1.0
    ACCOUNT_SAVE_MAX_DELAY_SECONDS = 5.0

    def __init__(
        self,
        account_file: str,
        user_data_file: str,
        save_lock: Any,
        record_account_save: Callable[[], None],
        append_transaction_log: Callable[[str], None],
    ) -> None:
        self.account_file = os.fspath(account_file)
        self.user_data_file = os.fspath(user_data_file)
        self._save_lock = save_lock
        self._record_account_save = record_account_save
        self._append_transaction_log = append_transaction_log

        self._save_lock_internal = threading.RLock()
        self._save_pending: dict | None = None
        self._save_timer: threading.Timer | None = None
        self._save_first_pending_ts: float | None = None
        self.fresh_player_mode = False

        atexit.register(self.flush_pending_account_save)

    def set_fresh_player_mode(self, enabled: bool) -> None:
        self.fresh_player_mode = bool(enabled)

    # ------------------------------------------------------------------
    # Client-supplied player profile
    # ------------------------------------------------------------------

    def _empty_player_data(self) -> dict:
        return {
            "schema_version": self.PLAYER_DATA_SCHEMA_VERSION,
            "player": {},
            "pvp": {},
            "progress": {},
            "team_bridge": {},
            "units": {},
            "accessories": {},
            "gears": {},
            "metadata": {},
        }

    def load_player_data(self) -> dict:
        """Load the current client-supplied profile schema."""
        if not os.path.exists(self.user_data_file):
            return self._empty_player_data()
        try:
            with open(self.user_data_file, "r", encoding="utf-8") as handle:
                document = json.load(handle)
        except (OSError, ValueError, TypeError):
            return self._empty_player_data()
        if (
            not isinstance(document, dict)
            or document.get("schema_version") != self.PLAYER_DATA_SCHEMA_VERSION
        ):
            return self._empty_player_data()
        return document

    def _save_player_data(self, document: dict) -> None:
        """Atomically persist the current client-supplied player profile."""
        with self._save_lock:
            temporary_file = self.user_data_file + ".tmp"
            with open(temporary_file, "w", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2, ensure_ascii=False)
            os.replace(temporary_file, self.user_data_file)

    def _registry_player_level(self) -> int | None:
        """Read the public player-level value from the game's registry bootstrap data."""
        if os.name != "nt":
            return None
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"SOFTWARE\Tilting Point\Star Trek"
            ) as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _kind = winreg.EnumValue(key, index)
                    if name.casefold().startswith("0 playerlevel"):
                        level = int(value)
                        return level if level > 0 else None
        except (OSError, TypeError, ValueError, OverflowError):
            return None
        return None

    @staticmethod
    def _valid_player_level(value: Any) -> int | None:
        """Return a positive integer level, or None when the value is unavailable."""
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            level = int(value)
        except (OverflowError, TypeError, ValueError):
            return None
        return level if level > 0 else None

    def initialise_player_data(self) -> dict:
        """Refresh bootstrap levels without overwriting newer client-supplied data."""
        document = None
        if os.path.exists(self.user_data_file):
            try:
                with open(self.user_data_file, "r", encoding="utf-8") as handle:
                    existing = json.load(handle)
                if (
                    isinstance(existing, dict)
                    and existing.get("schema_version") == self.PLAYER_DATA_SCHEMA_VERSION
                ):
                    document = existing
            except (OSError, ValueError, TypeError):
                pass
        if document is None:
            document = self._empty_player_data()

        player = document.setdefault("player", {})
        metadata = document.setdefault("metadata", {})
        current_level = self._valid_player_level(player.get("level"))
        level_source = metadata.get("player_level_source") or metadata.get("source")

        # A level supplied by the live client is authoritative. Registry and
        # account bootstrap data must never overwrite it.
        if current_level is not None and level_source == "client-defense":
            return document

        account_level = None
        if os.path.exists(self.account_file):
            account = self.load_account()
            account_level = (
                self._valid_player_level(account.get("playerLevel"))
                if isinstance(account, dict) else None
            )

        changed = False
        if account_level is not None:
            if (
                current_level != account_level
                or level_source != "account-metadata"
            ):
                player["level"] = account_level
                metadata["player_level_source"] = "account-metadata"
                metadata["source"] = "account-metadata"
                changed = True
        elif current_level is None:
            registry_level = self._registry_player_level()
            if registry_level is not None:
                player["level"] = int(registry_level)
                metadata["player_level_source"] = "registry-bootstrap"
                metadata["source"] = "registry-bootstrap"
                changed = True
            else:
                player.pop("level", None)
                if level_source != "awaiting-client-data":
                    metadata["player_level_source"] = "awaiting-client-data"
                    metadata["source"] = metadata.get("source") or "awaiting-client-data"
                    changed = True
        elif level_source == "registry-bootstrap":
            # Keep the last known registry value if the registry is temporarily
            # unavailable; refresh it whenever a newer value becomes available.
            registry_level = self._registry_player_level()
            if registry_level is not None and current_level != int(registry_level):
                player["level"] = int(registry_level)
                metadata["player_level_source"] = "registry-bootstrap"
                metadata["source"] = "registry-bootstrap"
                changed = True

        if changed:
            metadata["last_updated"] = int(time.time())
            self._save_player_data(document)
        return document

    def update_player_data_from_account(self, account: dict) -> bool:
        """Capture public AccountSlotData metadata."""
        if not isinstance(account, dict):
            return False
        document = self.load_player_data()
        changed = False
        player = document.setdefault("player", {})
        for source_key, target_key in (
            ("playerName", "saved_player_name"),
            ("title", "title"),
        ):
            value = account.get(source_key)
            if value is not None and player.get(target_key) != value:
                player[target_key] = copy.deepcopy(value)
                changed = True
        metadata = document.setdefault("metadata", {})
        candidate = self._valid_player_level(account.get("playerLevel"))
        level_source = metadata.get("player_level_source") or metadata.get("source")
        if candidate is not None and level_source != "client-defense":
            if player.get("level") != candidate or level_source != "account-metadata":
                player["level"] = candidate
                metadata["player_level_source"] = "account-metadata"
                changed = True
        for key, value in {
            "local_version": account.get("localVersion"),
            "last_played": account.get("timeLastPlayed"),
            "play_duration": account.get("playDuration"),
            "new_user": account.get("newUser"),
        }.items():
            if value is not None and metadata.get(key) != value:
                metadata[key] = copy.deepcopy(value)
                changed = True
        if changed:
            metadata["source"] = "account-metadata"
            metadata["last_updated"] = int(time.time())
            self._save_player_data(document)
        return changed

    def update_player_data_from_defense(self, defense: dict) -> bool:
        """Merge validated fields supplied by the game's normal defence snapshot."""
        if not isinstance(defense, dict) or not defense:
            return False
        document = self.load_player_data()
        changed = False
        level_updated = False
        mappings = {
            "player": {
                "username": "username",
                "level": "level",
                "avatar": "avatar",
                "campaign_pct": "campaign_pct",
            },
            "pvp": {
                "team_power": "team_power",
                "team_attack": "team_attack",
                "team_defend": "team_defend",
            },
            "progress": {
                "unit_count": "unit_count",
                "battle_won_count": "battle_won_count",
                "gear_count": "gear_count",
                "accessory_count": "accessory_count",
                "strongest_unit": "strongest_unit",
                "highest_mission": "highest_mission",
            },
        }
        numeric = {
            "level",
            "team_power",
            "unit_count",
            "battle_won_count",
            "gear_count",
            "accessory_count",
        }
        for section, fields in mappings.items():
            target = document.setdefault(section, {})
            for target_key, source_key in fields.items():
                value = defense.get(source_key)
                if value is None:
                    continue
                if target_key in numeric:
                    if not isinstance(value, (int, float)) or isinstance(value, bool):
                        continue
                    if target_key == "level" and value <= 0:
                        continue
                    try:
                        value = int(value)
                    except (OverflowError, TypeError, ValueError):
                        continue
                elif target_key in {"team_attack", "team_defend"} and not isinstance(value, dict):
                    continue
                if target.get(target_key) != value:
                    target[target_key] = copy.deepcopy(value)
                    changed = True
                if section == "player" and target_key == "level":
                    level_updated = True
        if level_updated:
            metadata = document.setdefault("metadata", {})
            if metadata.get("player_level_source") != "client-defense":
                metadata["player_level_source"] = "client-defense"
                changed = True

        items = defense.get("items")
        if isinstance(items, dict):
            medal = items.get("Medal")
            if isinstance(medal, (int, float)) and not isinstance(medal, bool):
                medal = max(0, int(medal))
                target = document.setdefault("pvp", {})
                if target.get("medal") != medal:
                    target["medal"] = medal
                    changed = True
            xp = items.get("Player XP")
            if isinstance(xp, (int, float)) and not isinstance(xp, bool):
                xp = max(0, int(xp))
                target = document.setdefault("progress", {})
                if target.get("player_xp") != xp:
                    target["player_xp"] = xp
                    changed = True
        for key in ("team_bridge", "units", "accessories", "gears"):
            value = defense.get(key)
            if isinstance(value, dict) and document.get(key) != value:
                document[key] = copy.deepcopy(value)
                changed = True
        if changed:
            metadata = document.setdefault("metadata", {})
            metadata["source"] = "client-defense"
            if level_updated:
                metadata["player_level_source"] = "client-defense"
            metadata["last_updated"] = int(time.time())
            self._save_player_data(document)
        return changed

    # ------------------------------------------------------------------
    # Saved account snapshot
    # ------------------------------------------------------------------

    def _write_account_snapshot(self, account: dict) -> None:
        """Atomically write one complete account snapshot to disk."""
        temporary_file = self.account_file + ".tmp"
        with open(temporary_file, "w", encoding="utf-8") as handle:
            json.dump(account, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_file, self.account_file)

    def flush_pending_account_save(self) -> None:
        """Flush the newest queued account snapshot; retry if disk I/O fails."""
        with self._save_lock_internal:
            self._save_timer = None
            if self._save_pending is None:
                return

            snapshot = self._save_pending
            try:
                self._write_account_snapshot(snapshot)
            except Exception as exc:
                message = f"Account save failed; latest snapshot retained for retry: {exc}"
                print(message)
                try:
                    self._append_transaction_log(message)
                except Exception:
                    pass

                retry = threading.Timer(2.0, self.flush_pending_account_save)
                retry.daemon = True
                self._save_timer = retry
                retry.start()
                return

            self._save_pending = None
            self._save_first_pending_ts = None
            self._record_account_save()

    def load_account(self) -> dict | None:
        """Load the newest account snapshot, including one awaiting disk flush."""
        with self._save_lock_internal:
            if self._save_pending is not None:
                return copy.deepcopy(self._save_pending)

        if not os.path.exists(self.account_file):
            print(f"WARNING: {self.account_file} does not exist.")
            return None

        with open(self.account_file, "r", encoding="utf-8") as handle:
            return json.load(handle)

    def save_account(self, account: dict) -> None:
        """Queue the latest account snapshot for a coalesced atomic disk write."""
        snapshot = copy.deepcopy(account)
        with self._save_lock_internal:
            if self._save_pending == snapshot:
                return

            if self._save_pending is None:
                self._save_first_pending_ts = time.monotonic()

            self._save_pending = snapshot
            if self._save_timer is not None:
                self._save_timer.cancel()

            max_deadline = (
                self._save_first_pending_ts + self.ACCOUNT_SAVE_MAX_DELAY_SECONDS
            )
            remaining_max_delay = max(0.0, max_deadline - time.monotonic())
            delay = min(self.ACCOUNT_SAVE_DEBOUNCE_SECONDS, remaining_max_delay)
            timer = threading.Timer(delay, self.flush_pending_account_save)
            timer.daemon = True
            self._save_timer = timer
            timer.start()

    def validate_existing_account_file(self) -> bool:
        """Refuse to start if an existing preservation account is unreadable."""
        if not os.path.exists(self.account_file):
            return False

        try:
            with open(self.account_file, "r", encoding="utf-8") as handle:
                account = json.load(handle)
        except Exception as exc:
            raise RuntimeError(
                f"Existing save game is present but {self.account_file} could not be read: {exc}"
            ) from exc

        if not isinstance(account, dict) or not account:
            raise RuntimeError(
                f"Existing save game file {self.account_file} is empty or invalid. "
                "Refusing to start so the preservation save cannot be replaced."
            )
        return True

    # ------------------------------------------------------------------
    # Client API handlers
    # ------------------------------------------------------------------

    def handle_get_account_data(self) -> dict:
        """Return the saved account in the response shape expected by the client."""
        account = self.load_account()
        if account is None:
            if self.fresh_player_mode and not os.path.exists(self.account_file):
                return {"accountdata_list": {}}
            raise RuntimeError(
                f"Preservation account is missing: {self.account_file}. "
                "Refusing to initialise a replacement account."
            )

        slot = account.get("slot", 0)
        return {"accountdata_list": {str(slot): account}}

    def handle_save_account_data(self, payload: dict) -> dict:
        """Preserve the complete account object supplied by the game."""
        account = payload.get("accountdata")
        if account is None:
            raise ValueError("user.save_account_data received no accountdata")

        slot = account.get("slot", 0)
        print()
        print(f"Saving account slot {slot}...")

        self.save_account(account)
        self.update_player_data_from_account(account)

        if self.fresh_player_mode:
            self.fresh_player_mode = False
            self._append_transaction_log(
                "INITIAL_ACCOUNT_MODE ended after first successful user.save_account_data"
            )

        return {"accountdata_list": {str(slot): account}}

    def handle_get_chat_token(self, request_json: dict) -> dict:
        """Return a local chat token for the single-player client."""
        userid = request_json.get("userid", "local-user")
        now_ms = int(time.time() * 1000)
        capability = json.dumps(
            {f"SteamProd:System:{userid}": ["subscribe"]},
            separators=(",", ":"),
        )
        return {
            "token_info": {
                "token": "LOCAL_CHAT_TOKEN",
                "expires": now_ms + (24 * 60 * 60 * 1000),
                "issued": now_ms,
                "capability": capability,
                "clientId": userid,
            }
        }
