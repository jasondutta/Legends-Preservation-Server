"""Shared server infrastructure used by multiple feature services.

PvP state is stored here because both PvP and Alliance need to read and update
the same player defence/profile data. PvP gameplay rules remain in pvp.py.
"""

import json
import os
from typing import Any



# ----------------------------------------------------------------------
# Shared PvP state persistence
# ----------------------------------------------------------------------
class PvpStateStore:
    """Load, access and persist the single shared player PvP state."""

    def __init__(self, *, state_file: str, save_lock: Any):
        self._state_file = os.fspath(state_file)
        self._save_lock = save_lock

    def load_pvp_state(self):
        """Load persistent PvP state, creating an empty state when absent."""
        if os.path.exists(self._state_file):
            with open(self._state_file, "r", encoding="utf-8") as state_file:
                return json.load(state_file)

        # A fresh install legitimately has no PvP state yet. Never fall back
        # to an old root-level pvp.json from an unrelated local save.
        state = {"updated": {"pvp": {}}}
        self.save_pvp_state(state)
        return state

    def get_pvp_object(self, state):
        """Return the mutable PvP object inside a loaded state dictionary."""
        return state.setdefault("updated", {}).setdefault("pvp", {})

    def save_pvp_state(self, state):
        """Atomically save shared PvP player state.

        The PvP feature service owns its separate synthetic bot roster file;
        this shared store only persists the player state used by PvP and Alliance.
        """
        with self._save_lock:
            persisted = dict(state) if isinstance(state, dict) else state
            if isinstance(persisted, dict) and isinstance(state.get("updated"), dict):
                persisted["updated"] = dict(state["updated"])
                if isinstance(state["updated"].get("pvp"), dict):
                    pvp_copy = dict(state["updated"]["pvp"])
                    pvp_copy.pop("pvp_population", None)
                    persisted["updated"]["pvp"] = pvp_copy
            temp_file = self._state_file + ".tmp"
            with open(temp_file, "w", encoding="utf-8") as state_file:
                json.dump(persisted, state_file, indent=2, ensure_ascii=False)
            os.replace(temp_file, self._state_file)
