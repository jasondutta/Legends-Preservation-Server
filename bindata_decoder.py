"""Load selected Star Trek Legends TextAssets from bindata in memory.

The decoder uses UnityPy to read the local AssetBundle and the project's
pinned nrbf dependency to parse NRBF payloads. It fixes the nrbf 0.1.x
Dictionary conversion failure for .NET value-type/composite keys by
converting those keys to immutable Python representations.

No extracted payloads or decoded tables are written to disk.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

import nrbf



# ----------------------------------------------------------------------
# Decoder errors and NRBF key compatibility
# ----------------------------------------------------------------------
class BindataDecodeError(RuntimeError):
    """Raised when a requested bindata TextAsset cannot be decoded."""


@dataclass(frozen=True)
class NRBFStructKey:
    """Lossless, hashable representation of an unfamiliar .NET struct key."""

    type_name: str
    fields: tuple[tuple[str, Any], ...]


# These field orders are confirmed by the game's C# definitions.
_KNOWN_KEY_FIELDS = {
    "GSSkillKey": ("id", "level"),
    "GSAccessoryKey": ("rarity", "level"),
    "GSAccessoryKey1": ("rarity", "level", "stat"),
    "GSDifficultyKey": ("id", "difficulty"),
}

_GENERIC_DICTIONARY = "System.Collections.Generic.Dictionary" + chr(96) + "2"
_GENERIC_KEY_VALUE_PAIR = "System.Collections.Generic.KeyValuePair" + chr(96) + "2"



# ----------------------------------------------------------------------
# NRBF compatibility helpers
# ----------------------------------------------------------------------
def _short_type_name(value: str) -> str:
    return value.rsplit(".", 1)[-1]


def _freeze_key(value: Any) -> Any:
    """Convert nested NRBF values into immutable, hashable key components."""
    if isinstance(value, dict):
        type_name = value.get("__nrbf_struct__") or value.get("__class__")
        if type_name:
            full_type_name = str(type_name)
            short_name = _short_type_name(full_type_name)

            # Assembly-qualified generic names contain dots inside their
            # type arguments, so rsplit(".", 1) cannot identify their short
            # type name. Match KeyValuePair before attempting that reduction.
            if full_type_name.startswith(_GENERIC_KEY_VALUE_PAIR) or short_name.startswith("KeyValuePair"):
                return (
                    _freeze_key(value.get("key")),
                    _freeze_key(value.get("value")),
                )

            if short_name in _KNOWN_KEY_FIELDS:
                fields = _KNOWN_KEY_FIELDS[short_name]
                missing = [field for field in fields if field not in value]
                if missing:
                    raise BindataDecodeError(
                        "Struct key {!r} is missing fields: {}".format(
                            short_name, ", ".join(missing)
                        )
                    )
                return tuple(_freeze_key(value[field]) for field in fields)


            field_values = tuple(
                (name, _freeze_key(item))
                for name, item in value.items()
                if name not in {"__class__", "__nrbf_struct__"}
            )
            return NRBFStructKey(str(type_name), field_values)

        return tuple(
            (str(name), _freeze_key(item))
            for name, item in value.items()
        )

    if isinstance(value, (list, tuple)):
        return tuple(_freeze_key(item) for item in value)

    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_key(item) for item in value)

    try:
        hash(value)
    except TypeError as exc:
        raise BindataDecodeError(
            "Unsupported unhashable .NET dictionary key of type {}".format(
                type(value).__name__
            )
        ) from exc
    return value



# ----------------------------------------------------------------------
# NRBF parser integration
# ----------------------------------------------------------------------
class _CompatibleNRBFParser(nrbf.NRBFParser):
    """NRBFParser with safe conversion of .NET generic dictionary keys."""

    def _resolve(self, value: Any) -> Any:
        if isinstance(value, dict) and tuple(value) == ("__ref__",):
            ref_id = value["__ref__"]
            if ref_id not in self.objects:
                raise nrbf.ParseError("Unresolved object reference: ID {}".format(ref_id))
            return self._resolve(self.objects[ref_id])

        if isinstance(value, dict):
            class_name = str(value.get("__class__", ""))

            if class_name.startswith(_GENERIC_DICTIONARY):
                pairs = self._resolve(value.get("KeyValuePairs") or [])
                result = {}
                for pair in pairs:
                    if not isinstance(pair, dict) or "key" not in pair or "value" not in pair:
                        raise BindataDecodeError(
                            "Malformed KeyValuePairs entry in {}".format(class_name)
                        )
                    key = _freeze_key(pair["key"])
                    if key in result:
                        raise BindataDecodeError(
                            "Duplicate dictionary key encountered while decoding {}".format(
                                class_name
                            )
                        )
                    result[key] = pair["value"]
                return result

            resolved = {key: self._resolve(item) for key, item in value.items()}

            # Preserve the KeyValuePair type marker until its parent dictionary
            # has a chance to convert it into a hashable tuple.
            resolved_class = str(resolved.get("__class__", ""))
            if resolved_class.startswith(_GENERIC_KEY_VALUE_PAIR):
                resolved["__nrbf_struct__"] = resolved_class
                return resolved

            return nrbf._unwrap_collection(resolved)

        if isinstance(value, list):
            return [self._resolve(item) for item in value]

        return value



# ----------------------------------------------------------------------
# Unity AssetBundle TextAsset decoder
# ----------------------------------------------------------------------
class BindataDecoder:
    """Index a local bindata bundle and decode named TextAssets on demand.

    Args:
        bundle_path: Path to the game's bindata file, or its containing folder.
        max_asset_bytes: Refuse an individual TextAsset larger than this limit.
    """

    def __init__(
        self,
        bundle_path: os.PathLike | str,
        max_asset_bytes: int = 128 * 1024 * 1024,
    ) -> None:
        try:
            import UnityPy
        except ImportError as exc:
            raise BindataDecodeError(
                "UnityPy is required. Install project dependencies with "
                "'python -m pip install -r requirements.txt'."
            ) from exc

        path = Path(bundle_path).expanduser()
        if path.is_dir():
            path = path / "bindata"
        if not path.is_file():
            raise FileNotFoundError("bindata file not found: {}".format(path))

        self.bundle_path = path.resolve()
        self.max_asset_bytes = int(max_asset_bytes)
        if self.max_asset_bytes <= 0:
            raise ValueError("max_asset_bytes must be greater than zero")

        try:
            self._environment = UnityPy.load(str(self.bundle_path))
        except Exception as exc:
            raise BindataDecodeError(
                "UnityPy could not load {!s}: {}: {}".format(
                    self.bundle_path, type(exc).__name__, exc
                )
            ) from exc

        self._asset_objects: dict[str, list[Any]] = {}
        self._cache: dict[str, Any] = {}
        self._lock = threading.RLock()
        self._index_text_assets()

    @staticmethod
    def _read_text_asset(obj: Any) -> tuple[str, bytes]:
        asset = obj.parse_as_object()
        name = str(getattr(asset, "m_Name", "")).strip()
        if not name:
            raise BindataDecodeError("Encountered a TextAsset with an empty name")

        script = getattr(asset, "m_Script", b"")
        if isinstance(script, bytes):
            raw = script
        elif isinstance(script, bytearray):
            raw = bytes(script)
        else:
            raw = str(script).encode("utf-8", "surrogateescape")
        return name, raw

    def _index_text_assets(self) -> None:
        for object_index, obj in enumerate(self._environment.objects):
            if getattr(getattr(obj, "type", None), "name", None) != "TextAsset":
                continue
            try:
                name, _ = self._read_text_asset(obj)
            except Exception as exc:
                raise BindataDecodeError(
                    "Could not index TextAsset at object {}: {}: {}".format(
                        object_index, type(exc).__name__, exc
                    )
                ) from exc
            self._asset_objects.setdefault(name, []).append(obj)

    @property
    def asset_names(self) -> tuple[str, ...]:
        """Return the unique TextAsset names present in the bundle."""
        return tuple(sorted(self._asset_objects))

    @property
    def duplicate_asset_names(self) -> tuple[tuple[str, int], ...]:
        """Return TextAsset names that occur more than once and their counts."""
        return tuple(
            sorted(
                (name, len(objects))
                for name, objects in self._asset_objects.items()
                if len(objects) > 1
            )
        )

    def decode(self, asset_name: str) -> Any:
        """Decode one named TextAsset and cache the result in memory."""
        name = str(asset_name)
        with self._lock:
            if name in self._cache:
                return self._cache[name]

            matches = self._asset_objects.get(name)
            if not matches:
                raise KeyError("TextAsset {!r} was not found in bindata".format(name))
            if len(matches) != 1:
                raise BindataDecodeError(
                    "TextAsset {!r} occurs {} times; refusing an ambiguous lookup".format(
                        name, len(matches)
                    )
                )

            try:
                actual_name, raw = self._read_text_asset(matches[0])
                if actual_name != name:
                    raise BindataDecodeError(
                        "TextAsset name changed after indexing: {!r} became {!r}".format(
                            name, actual_name
                        )
                    )
                if len(raw) > self.max_asset_bytes:
                    raise BindataDecodeError(
                        "TextAsset {!r} is {:,} bytes; configured limit is {:,}".format(
                            name, len(raw), self.max_asset_bytes
                        )
                    )
                decoded = _CompatibleNRBFParser(raw).parse()
            except Exception as exc:
                if isinstance(exc, BindataDecodeError):
                    raise
                raise BindataDecodeError(
                    "Failed to decode TextAsset {!r}: {}: {}".format(
                        name, type(exc).__name__, exc
                    )
                ) from exc

            self._cache[name] = decoded
            return decoded

    def preload(self, asset_names: Iterable[str]) -> dict[str, Any]:
        """Decode and cache several named TextAssets."""
        return {name: self.decode(name) for name in asset_names}

    def clear_cache(self, asset_name: Optional[str] = None) -> None:
        """Release cached decoded objects; the Unity AssetBundle remains loaded."""
        with self._lock:
            if asset_name is None:
                self._cache.clear()
            else:
                self._cache.pop(str(asset_name), None)



# ----------------------------------------------------------------------
# Environment-based decoder construction
# ----------------------------------------------------------------------
def decoder_from_environment(
    environment_variable: str = "LEGENDS_BINDATA_PATH",
) -> BindataDecoder:
    """Create a decoder using the configured bindata path."""
    configured = os.environ.get(environment_variable)
    if not configured:
        raise BindataDecodeError(
            "{} is not set; pass the bindata path to BindataDecoder or set "
            "the environment variable.".format(environment_variable)
        )
    return BindataDecoder(configured)
