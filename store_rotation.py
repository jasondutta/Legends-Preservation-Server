"""Bindata-backed daily rotation with an opaque local audit record.

The runtime resolves real definitions from the installed data bundle. Persistent
state contains only keyed HMAC tokens, generic pool labels, dates and positions.
"""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import random
import threading
from typing import Any, Callable


# ----------------------------------------------------------------------
# Opaque rotation configuration
# ----------------------------------------------------------------------
# Internal lookup order only; these identifiers are never written to the state file.
_SOURCE_GROUPS = (
    "Alliance_01",
    "Alliance_02",
    "Alliance_03",
    "Alliance_04",
    "Alliance_05",
)
_POOL_LABELS = tuple("pool_{}".format(index) for index in range(1, len(_SOURCE_GROUPS) + 1))
_STATE_VERSION = 1
_SECRET_ENVIRONMENT_VARIABLE = "LEGENDS_ROTATION_SECRET"



# ----------------------------------------------------------------------
# Rotation service and state management
# ----------------------------------------------------------------------
class StoreRotationError(RuntimeError):
    """Raised when rotation configuration or decoded definitions are invalid."""


class StoreRotation:
    """Load pools in memory and persist only keyed, opaque rotation tokens."""

    def __init__(
        self,
        decoder: Any,
        state_file: str,
        timestamp_provider: Callable[[], int],
        legacy_state_file: str | None = None,
        rng: Any | None = None,
        secret: str | bytes | None = None,
    ) -> None:
        self.decoder = decoder
        self.state_file = os.fspath(state_file)
        self.legacy_state_file = (
            os.fspath(legacy_state_file) if legacy_state_file else None
        )
        self.timestamp_provider = timestamp_provider
        self.rng = rng or random.SystemRandom()
        self._lock = threading.RLock()

        configured_secret = secret if secret is not None else os.environ.get(
            _SECRET_ENVIRONMENT_VARIABLE
        )
        if isinstance(configured_secret, str):
            configured_secret = configured_secret.encode("utf-8")
        if not isinstance(configured_secret, bytes) or len(configured_secret) < 32:
            raise StoreRotationError(
                "{} must be configured with at least 32 bytes of random secret "
                "material. Generate it once and keep it outside the repository."
                .format(_SECRET_ENVIRONMENT_VARIABLE)
            )
        self._secret = configured_secret

        self.pools = self._load_pools()
        self._item_to_token: dict[str, dict[str, str]] = {}
        self._token_to_item: dict[str, dict[str, str]] = {}
        for index, source_group in enumerate(_SOURCE_GROUPS):
            label = _POOL_LABELS[index]
            item_to_token = {
                item_id: self._make_token(label, item_id)
                for item_id in self.pools[source_group]
            }
            self._item_to_token[source_group] = item_to_token
            self._token_to_item[source_group] = {
                token: item_id for item_id, token in item_to_token.items()
            }
        self._legacy_migrated = False

    # ------------------------------------------------------------------
    # Opaque token and source-pool handling
    # ------------------------------------------------------------------
    def _make_token(self, pool_label: str, item_id: str) -> str:
        message = (pool_label + "\0" + item_id).encode("utf-8")
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()

    def _load_pools(self) -> dict[str, list[str]]:
        """Build runtime pools from the locally installed data bundle."""
        table = self.decoder.decode("GSStoreItem")
        if not isinstance(table, dict):
            raise StoreRotationError(
                "The decoded store table must be a dictionary; got {}".format(
                    type(table).__name__
                )
            )

        pools = {group_id: [] for group_id in _SOURCE_GROUPS}
        for item_id, record in table.items():
            if not isinstance(record, dict):
                continue
            group_id = record.get("groupId")
            if group_id not in pools or record.get("itemEnabled") is False:
                continue
            pools[group_id].append(str(item_id))

        empty_groups = [group for group, items in pools.items() if not items]
        if empty_groups:
            raise StoreRotationError(
                "One or more decoded rotation pools are empty ({})."
                .format(len(empty_groups))
            )
        return pools

    def _day_for_timestamp(self, timestamp: int) -> str:
        return datetime.datetime.fromtimestamp(
            int(timestamp), datetime.timezone.utc
        ).date().isoformat()

    def _expire_timestamp(self, timestamp: int) -> int:
        current = datetime.datetime.fromtimestamp(
            int(timestamp), datetime.timezone.utc
        )
        tomorrow = current.date() + datetime.timedelta(days=1)
        return int(datetime.datetime.combine(
            tomorrow, datetime.time.min, tzinfo=datetime.timezone.utc
        ).timestamp())

    # ------------------------------------------------------------------
    # Persistent state loading and migration
    # ------------------------------------------------------------------
    def _decode_opaque_state(self, saved: dict) -> dict:
        """Resolve stored tokens against the current in-memory pools."""
        saved_pools = saved.get("pools")
        if not isinstance(saved_pools, dict):
            return {}
        cycles = {}
        positions = {}
        store_items = {}
        for index, source_group in enumerate(_SOURCE_GROUPS):
            label = _POOL_LABELS[index]
            entry = saved_pools.get(label)
            if not isinstance(entry, dict):
                return {}
            tokens = entry.get("cycle")
            token_map = self._token_to_item[source_group]
            if (
                not isinstance(tokens, list)
                or len(tokens) != len(token_map)
                or set(tokens) != set(token_map)
            ):
                return {}
            cycle = [token_map[token] for token in tokens]
            try:
                position = int(entry.get("position", -1))
            except (TypeError, ValueError):
                return {}
            if position < 0 or position >= len(cycle):
                return {}
            cycles[source_group] = cycle
            positions[source_group] = position
            store_items[source_group] = cycle[position]
        try:
            expire_ts = int(saved.get("expires_at"))
        except (TypeError, ValueError):
            return {}
        return {
            "rotation_date": saved.get("rotation_date"),
            "expire_ts": expire_ts,
            "store_items": store_items,
            "cycles": cycles,
            "cycle_positions": positions,
        }

    def _load_legacy_state(self) -> dict:
        """Read the previous readable state only to migrate it, then retire it."""
        if not self.legacy_state_file or not os.path.exists(self.legacy_state_file):
            return {}
        # Even an incompatible legacy record must be retired once a fresh
        # opaque replacement has been written; do not leave readable IDs behind.
        self._legacy_migrated = True
        try:
            with open(self.legacy_state_file, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
        except (OSError, ValueError, TypeError):
            print("A previous rotation record could not be migrated; starting a new cycle.")
            return {}
        if not isinstance(saved, dict):
            return {}

        cycles = {}
        positions = {}
        store_items = {}
        old_cycles = saved.get("cycles", {})
        old_positions = saved.get("cycle_positions", {})
        old_items = saved.get("store_items", {})
        if not all(isinstance(value, dict) for value in (old_cycles, old_positions, old_items)):
            return {}

        for source_group in _SOURCE_GROUPS:
            pool = self.pools[source_group]
            cycle = [str(value) for value in old_cycles.get(source_group, [])]
            if sorted(cycle) != sorted(pool):
                return {}
            try:
                position = int(old_positions.get(source_group, -1))
            except (TypeError, ValueError):
                return {}
            if position < 0 or position >= len(cycle):
                return {}
            if old_items.get(source_group) != cycle[position]:
                return {}
            cycles[source_group] = cycle
            positions[source_group] = position
            store_items[source_group] = cycle[position]

        self._legacy_migrated = True
        try:
            expire_ts = int(saved.get("expire_ts"))
        except (TypeError, ValueError):
            expire_ts = self._expire_timestamp(int(self.timestamp_provider()))
        return {
            "rotation_date": saved.get("rotation_date"),
            "expire_ts": expire_ts,
            "store_items": store_items,
            "cycles": cycles,
            "cycle_positions": positions,
        }

    def _load_state(self) -> dict:
        if os.path.exists(self.state_file):
            try:
                with open(self.state_file, "r", encoding="utf-8") as handle:
                    saved = json.load(handle)
                if isinstance(saved, dict) and saved.get("version") == _STATE_VERSION:
                    decoded = self._decode_opaque_state(saved)
                    if decoded:
                        # Retire any leftover readable predecessor after the
                        # opaque record has been confirmed usable.
                        self._legacy_migrated = bool(
                            self.legacy_state_file
                            and os.path.exists(self.legacy_state_file)
                        )
                        return decoded
            except (OSError, ValueError, TypeError):
                print("The opaque rotation record could not be read; checking for a previous record.")
        return self._load_legacy_state()

    def _save_state(self, state: dict) -> None:
        """Write only generic labels and keyed tokens; never raw item identifiers."""
        saved_pools = {}
        for index, source_group in enumerate(_SOURCE_GROUPS):
            label = _POOL_LABELS[index]
            cycle = state["cycles"][source_group]
            position = state["cycle_positions"][source_group]
            saved_pools[label] = {
                "cycle": [self._item_to_token[source_group][item] for item in cycle],
                "position": position,
            }

        payload = {
            "version": _STATE_VERSION,
            "rotation_date": state["rotation_date"],
            "expires_at": int(state["expire_ts"]),
            "pools": saved_pools,
        }
        directory = os.path.dirname(os.path.abspath(self.state_file))
        os.makedirs(directory, exist_ok=True)
        temporary_file = self.state_file + ".tmp"
        with open(temporary_file, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_file, self.state_file)

        # Remove the old readable state only after the opaque replacement is safe.
        if self._legacy_migrated and self.legacy_state_file:
            try:
                os.remove(self.legacy_state_file)
                self._legacy_migrated = False
            except FileNotFoundError:
                self._legacy_migrated = False
            except OSError as exc:
                print("Warning: previous rotation file could not be retired: {}".format(exc))

    # ------------------------------------------------------------------
    # Daily rotation and client response
    # ------------------------------------------------------------------
    def initialise_daily_rotation(self) -> dict:
        """Keep the current day's selection or advance each pool by one item."""
        with self._lock:
            timestamp = int(self.timestamp_provider())
            today = self._day_for_timestamp(timestamp)
            state = self._load_state()

            if (
                state.get("rotation_date") == today
                and isinstance(state.get("store_items"), dict)
                and len(state["store_items"]) == len(_SOURCE_GROUPS)
            ):
                if self._legacy_migrated:
                    self._save_state(state)
                print("Opaque daily rotation is ready for {}.".format(today))
                return state

            old_cycles = state.get("cycles", {})
            old_positions = state.get("cycle_positions", {})
            cycles = {}
            positions = {}
            store_items = {}

            for source_group in _SOURCE_GROUPS:
                pool = self.pools[source_group]
                cycle = list(old_cycles.get(source_group, []))
                if sorted(cycle) != sorted(pool):
                    cycle = list(pool)
                    self.rng.shuffle(cycle)
                    position = 0
                else:
                    try:
                        position = int(old_positions.get(source_group, -1)) + 1
                    except (TypeError, ValueError):
                        position = 0
                    if position >= len(cycle) or position < 0:
                        cycle = list(pool)
                        self.rng.shuffle(cycle)
                        position = 0

                cycles[source_group] = cycle
                positions[source_group] = position
                store_items[source_group] = cycle[position]

            new_state = {
                "rotation_date": today,
                "expire_ts": self._expire_timestamp(timestamp),
                "store_items": store_items,
                "cycles": cycles,
                "cycle_positions": positions,
            }
            self._save_state(new_state)
            print("Opaque daily rotation prepared for {}.".format(today))
            return new_state

    def get_response(self) -> dict:
        """Return the original client-facing response without changing its schema."""
        with self._lock:
            state = self.initialise_daily_rotation()
            expire_ts = int(state["expire_ts"])
            response = {"store_items": {}}
            for source_group, item_id in state["store_items"].items():
                response["store_items"][source_group] = {
                    "group_items": {
                        item_id: {
                            "order": 1,
                            "cooldown": 0,
                            "expire_ts": expire_ts,
                        }
                    }
                }
            return response
