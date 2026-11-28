"""Alliance store API and daily rotation service."""

from __future__ import annotations

import threading
from typing import Any, Callable

from store_rotation import StoreRotation



# ----------------------------------------------------------------------
# Alliance store API service
# ----------------------------------------------------------------------
class StoreService:
    """Provide the store API using the shared game-data decoder and local rotation state."""

    def __init__(
        self,
        decoder_provider: Callable[[], Any],
        state_file: str,
        legacy_state_file: str,
        timestamp_provider: Callable[[], int],
    ) -> None:
        self._decoder_provider = decoder_provider
        self._state_file = state_file
        self._legacy_state_file = legacy_state_file
        self._timestamp_provider = timestamp_provider
        self._rotation: StoreRotation | None = None
        self._lock = threading.Lock()

    def _get_rotation(self) -> StoreRotation:
        """Create the process-wide rotation on first use."""
        if self._rotation is None:
            with self._lock:
                if self._rotation is None:
                    self._rotation = StoreRotation(
                        decoder=self._decoder_provider(),
                        state_file=self._state_file,
                        legacy_state_file=self._legacy_state_file,
                        timestamp_provider=self._timestamp_provider,
                    )
                    print("Alliance store definitions loaded from the local Unity AssetBundle.")
        return self._rotation

    def initialise_daily_rotation(self) -> dict:
        """Prepare the bindata-backed Alliance store rotation for the current UTC day."""
        return self._get_rotation().initialise_daily_rotation()

    def handle_store_get(self) -> dict:
        """Return the currently selected daily Alliance store items."""
        return self._get_rotation().get_response()
