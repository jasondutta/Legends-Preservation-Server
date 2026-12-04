"""Native-equivalent Star Trek Legends bot generation from in-memory bindata.

This module deliberately does not export or persist decoded game tables. It
uses BindataDecoder to read the user's installed Unity AssetBundle and builds
small runtime indexes for the tables needed by bot generation.
"""

from __future__ import annotations

import math
import random
from enum import IntEnum
from collections import defaultdict
from typing import Any, Iterable, Optional

from bindata_decoder import BindataDecoder, decoder_from_environment



# ----------------------------------------------------------------------
# Asset tables and enum mappings
# ----------------------------------------------------------------------
ASSET_NAMES = (
    "GSBotTeamComp",
    "GSBotCharacters",
    "GSBotEquipment",
    "GSBotPools",
    "GSCharacter",
    "GSSkill",
    "GSSkillUpgrade",
    "GSGear",
    "GSGearLevel",
    "GSBaseStat",
    "GSRarity",
    "GSRank",
    "GSLevel",
    "GSAccessoryItems",
    "GSAccessoryStatGeneration",
    "GSAccessoryStatGrowth",
    "GSProperties",
    "GSDefaultBridgeCrew",
)

class Rarity(IntEnum):
    """Values from the game's C# Rarity enum in Assembly-CSharp.dll."""

    None_ = 0
    Common = 1
    Rare = 2
    VeryRare = 3
    Epic = 4
    Legendary = 5


RARITY_BY_VALUE = {
    rarity.value: rarity.name.removesuffix("_")
    for rarity in Rarity
    if rarity is not Rarity.None_
}
RARITY_VALUE = {rarity: value for value, rarity in RARITY_BY_VALUE.items()}

class EffectValueType(IntEnum):
    """Values from the game's C# EffectValueType enum in Assembly-CSharp.dll."""

    None_ = 0
    MaxHealth = 1
    Attack = 2
    Defense = 3
    Tech = 4
    Speed = 5
    CritChance = 6
    CritDamage = 7
    GlancingChance = 8
    GlancingDamage = 9
    Resolve = 10
    TechDefense = 11
    CurrentHealth = 12
    Morale = 13
    PreviousAmount = 14
    FlatValue = 15
    FractionValue = 16
    TagDamageResistance = 17
    TagDamageAdvantage = 18
    TeamAssistChance = 19


class AccessoryStatType(IntEnum):
    """Values from the game's C# AccessoryStatType enum in Assembly-CSharp.dll."""

    None_ = 0
    Health = 1
    Attack = 2
    Defense = 3
    Tech = 4
    Speed = 5
    CritChance = 6
    CritDamage = 7
    GlancingChance = 8
    GlancingDamage = 9
    Resolve = 10
    TechDefense = 11


BASE_STAT_BY_VALUE = {
    stat.value: stat.name.removesuffix("_")
    for stat in EffectValueType
    if 1 <= stat.value <= 11
}
STAT_BY_VALUE = {
    stat.value: stat.name.removesuffix("_")
    for stat in AccessoryStatType
}
STAT_VALUE = {
    stat.name.removesuffix("_"): stat.value
    for stat in AccessoryStatType
    if stat is not AccessoryStatType.None_
}


# ----------------------------------------------------------------------
# Bindata record and value helpers
# ----------------------------------------------------------------------
class BotGenerationError(RuntimeError):
    """Raised when required game data is missing or inconsistent."""


def _normalise_enum(value: Any, mapping: dict[int, str]) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        if value.lstrip("-").isdigit():
            return mapping.get(int(value), value)
        # NRBF enum values are commonly numeric; text fixtures may already
        # contain the C# enum name.
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return mapping.get(int(value), str(int(value)))
    return str(value)


def _field(record: Any, *names: str, default: Any = None) -> Any:
    if not isinstance(record, dict):
        return default
    for name in names:
        if name in record:
            return record[name]
    folded = {str(key).casefold(): key for key in record}
    for name in names:
        key = folded.get(name.casefold())
        if key is not None:
            return record[key]
    return default


def _records(table: Any) -> list[tuple[Any, dict]]:
    if isinstance(table, dict):
        return [(key, value) for key, value in table.items() if isinstance(value, dict)]
    if isinstance(table, (list, tuple)):
        return [(index, value) for index, value in enumerate(table) if isinstance(value, dict)]
    raise BotGenerationError("Decoded game table is not a dictionary or list")


def _number(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _integer(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def randomize(items: Iterable[Any], rng: random.Random):
    """Equivalent to Utils.Randomize(IList<T>): uniform selection."""
    values = list(items)
    if not values:
        return None
    return values[rng.randrange(len(values))]


def randomize_with_weights(items: Iterable[tuple[Any, Any]], rng: random.Random):
    """Equivalent to Utils.RandomizeWithWeights(Dictionary<T, int>)."""
    values = [(item, _integer(weight)) for item, weight in items]
    total = sum(weight for _, weight in values if weight > 0)
    if total <= 0:
        return None
    remaining = rng.randrange(total)
    for item, weight in values:
        if weight > 0:
            remaining -= weight
            if remaining <= 0:
                return item
    return None


def accessory_stat_unlock_level(rarity: str, index: int) -> int:
    if rarity in ("Common", "Rare"):
        return 1 if index == 0 else 2
    if rarity == "VeryRare":
        return 1 if index == 0 else (2 if index == 1 else 4)
    if rarity in ("Epic", "Legendary"):
        return 1 if index < 2 else (2 if index == 2 else 4)
    return 1



# ----------------------------------------------------------------------
# Native bot generation
# ----------------------------------------------------------------------
class BotGenerator:
    """Generate PvP and Alliance opponents using decoded local game tables."""

    def __init__(
        self,
        decoder: Optional[BindataDecoder] = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.decoder = decoder or decoder_from_environment()
        self.rng = rng or random.Random()
        self.data = self._load_tables()
        # Most recent generation metadata for server-side diagnostic logging.
        # This is deliberately kept out of the game-facing bot payload.
        self.last_generation_info: dict[str, Any] = {}

    def _load_tables(self) -> dict:
        raw = self.decoder.preload(ASSET_NAMES)
        data: dict[str, Any] = {}

        data["teamcomps"] = self._load_teamcomps(raw["GSBotTeamComp"])
        data["bot_characters"] = self._load_bot_characters(raw["GSBotCharacters"])
        data["bot_equipment"] = self._load_bot_equipment(raw["GSBotEquipment"])
        data["bot_pools"] = self._load_bot_pools(raw["GSBotPools"])
        data["characters"] = self._load_characters(raw["GSCharacter"])
        data["default_bridge_crew"] = self._load_default_bridge_crew(raw["GSDefaultBridgeCrew"])
        data["skills"] = self._load_composite_table(raw["GSSkill"])
        data["skill_upgrades"] = self._load_composite_table(raw["GSSkillUpgrade"])
        data["gears"] = self._load_gears(raw["GSGear"])
        data["gear_levels"] = self._load_composite_table(raw["GSGearLevel"])
        data["base_stats"] = self._load_base_stats(raw["GSBaseStat"])
        data["rarities"] = self._load_rarities(raw["GSRarity"])
        data["ranks"] = self._load_ranks(raw["GSRank"])
        data["levels"] = self._load_levels(raw["GSLevel"])
        data["accessory_items"] = self._load_accessory_items(raw["GSAccessoryItems"])
        data["accessory_generation"] = self._load_accessory_generation(raw["GSAccessoryStatGeneration"])
        data["accessory_growth"] = self._load_accessory_growth(raw["GSAccessoryStatGrowth"])
        data["accessory_stat_counts"] = self._load_accessory_stat_counts(raw["GSProperties"])
        data["gear_branch_levels"] = self._build_gear_branch_levels(data["gear_levels"])
        return data

    @staticmethod
    def _load_teamcomps(table: Any) -> list[dict]:
        result = []
        for key, row in _records(table):
            team_id = _integer(_field(row, "botTeamId", "BotTeamID", default=key))
            slots = [str(x) for x in _as_list(_field(row, "slots")) if x is not None]
            if not slots:
                slots = [
                    str(_field(row, "Slot{}".format(i)))
                    for i in range(1, 5)
                    if _field(row, "Slot{}".format(i)) is not None
                ]
            if len(slots) < 4:
                continue
            raw_player_level = _field(row, "playerLevel", "PlayerLevel")
            player_level = _integer(raw_player_level, 0)
            if player_level < 1:
                raise BotGenerationError(
                    "GSBotTeamComp row {!r} has no valid playerLevel".format(team_id)
                )
            result.append({
                "botTeamId": team_id,
                "playerLevel": player_level,
                "characterLevel": _integer(_field(row, "characterLevel", "CharacterLevel"), 1),
                "rank": _integer(_field(row, "rank", "Rank"), 1),
                "gearLevel": _integer(_field(row, "gearLevel", "GearLevel"), 1),
                "particleLevel": _integer(_field(row, "particleLevel", "ParticleLevel"), 1),
                "slots": slots[:4],
            })
        if not result:
            raise BotGenerationError("GSBotTeamComp contains no usable four-slot configurations")
        return sorted(result, key=lambda row: (row["playerLevel"], row["botTeamId"]))

    @staticmethod
    def _load_bot_characters(table: Any) -> dict[str, list[dict]]:
        result: dict[str, list[dict]] = defaultdict(list)
        for _, row in _records(table):
            pool_id = _field(row, "poolId")
            character_id = _field(row, "character")
            if not pool_id or not character_id:
                continue
            result[str(pool_id)].append({
                "character": str(character_id),
                # Preserve empty slots: the index becomes the equipment slot
                # key in the generated Unit payload.
                "gears": ["" if x is None else str(x) for x in _as_list(_field(row, "gears"))],
                "accessories": ["" if x is None else str(x) for x in _as_list(_field(row, "accessories"))],
            })
        return dict(result)

    @staticmethod
    def _load_bot_equipment(table: Any) -> dict[str, list[tuple[str, int]]]:
        result: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for _, row in _records(table):
            pool_id = _field(row, "poolId")
            equipment = _field(row, "equipment")
            if pool_id and equipment:
                result[str(pool_id)].append((str(equipment), _integer(_field(row, "weight"))))
        return dict(result)

    @staticmethod
    def _load_bot_pools(table: Any) -> dict[str, Optional[list[tuple[str, int]]]]:
        result = {}
        for key, row in _records(table):
            pool_id = _field(row, "id", "poolId", default=key)
            if pool_id is None:
                continue
            subpools = _field(row, "subpools")
            if subpools is None:
                result[str(pool_id)] = None
            elif isinstance(subpools, dict):
                result[str(pool_id)] = [(str(name), _integer(weight)) for name, weight in subpools.items()]
            else:
                result[str(pool_id)] = [(str(name), 1) for name in _as_list(subpools)]
        return result

    @staticmethod
    def _load_characters(table: Any) -> dict[str, dict]:
        result = {}
        for key, row in _records(table):
            char_id = _field(row, "id", default=key)
            if char_id is None:
                continue
            result[str(char_id)] = {
                "rarity": _normalise_enum(_field(row, "Rarity", "rarity"), RARITY_BY_VALUE),
                "skills": [str(x) for x in _as_list(_field(row, "SkillIDs", "skillIDs")) if x],
                "ai_profile": _field(row, "AIProfile", "aiProfile"),
                "health": _number(_field(row, "Health")),
                "defense": _number(_field(row, "Defense")),
                "attack": _number(_field(row, "Attack")),
                "tech": _number(_field(row, "Tech")),
                "tech_defense": _number(_field(row, "TechDefense")),
                "speed": _number(_field(row, "Speed")),
                "crit_chance": _number(_field(row, "CritChance")),
                "crit_damage": _number(_field(row, "CritDamage")),
                "glancing_chance": _number(_field(row, "GlancingChance")),
                "glancing_damage": _number(_field(row, "GlancingDamage")),
                "resolve": _number(_field(row, "Resolve")),
            }
        return result

    @staticmethod
    def _load_default_bridge_crew(table: Any) -> list[dict]:
        """Load the game's default bridge stations and character assignments."""
        result = []
        seen_stations = set()

        for key, row in _records(table):
            station = _field(row, "bridgeStation")
            character = _field(row, "character")
            if not station:
                continue

            station = str(station)
            if station == "None":
                continue
            if station in seen_stations:
                raise BotGenerationError(
                    "GSDefaultBridgeCrew contains duplicate station {!r}".format(station)
                )
            if not character:
                raise BotGenerationError(
                    "GSDefaultBridgeCrew station {!r} has no default character".format(station)
                )

            seen_stations.add(station)
            result.append({
                "id": _integer(_field(row, "id", default=key)),
                "station": station,
                "character": str(character),
                "unlocked_level": _integer(_field(row, "unlockedLevel")),
            })

        if not result:
            raise BotGenerationError("GSDefaultBridgeCrew contains no usable bridge stations")

        return sorted(result, key=lambda row: (row["id"], row["station"]))

    def _generate_team_bridge(self, character_ids: Iterable[str]) -> dict[str, Optional[str]]:
        """Build a complete bridge manifest using bindata defaults where possible.

        Default characters retain their original stations when present in the
        generated roster. Remaining roster characters fill the first available
        stations in the game's decoded default-station order.
        """
        stations = self.data["default_bridge_crew"]
        manifest = {entry["station"]: None for entry in stations}
        available_characters = [str(character_id) for character_id in character_ids]
        assigned_characters = set()

        # Preserve the game's default station assignment whenever that
        # character is part of this bot's generated roster.
        for entry in stations:
            character_id = entry["character"]
            if character_id in available_characters:
                manifest[entry["station"]] = character_id
                assigned_characters.add(character_id)

        # Bot teams currently contain four characters, not a full account
        # collection. Place any remaining characters into unoccupied stations
        # without assigning a character more than once.
        for character_id in available_characters:
            if character_id in assigned_characters:
                continue

            station = next(
                (
                    entry["station"]
                    for entry in stations
                    if manifest[entry["station"]] is None
                ),
                None,
            )
            if station is None:
                break

            manifest[station] = character_id
            assigned_characters.add(character_id)

        return manifest

    @staticmethod
    def _load_composite_table(table: Any) -> dict[tuple, dict]:
        result = {}
        for key, row in _records(table):
            if isinstance(key, tuple):
                result[tuple(key)] = row
                continue
            skill_id = _field(row, "id")
            if isinstance(skill_id, tuple):
                result[tuple(skill_id)] = row
        return result

    @staticmethod
    def _load_gears(table: Any) -> dict[str, dict]:
        result = {}
        for key, row in _records(table):
            gear_id = _field(row, "id", default=key)
            if gear_id is None:
                continue
            branches = []
            for branch in _as_list(_field(row, "m_Stats")):
                if not isinstance(branch, dict):
                    continue
                stat = _normalise_enum(_field(branch, "m_Type"), STAT_BY_VALUE)
                if stat and stat != "None":
                    branches.append({
                        "stat": stat,
                        "base": _number(_field(branch, "m_BaseValue")),
                        "increase": _number(_field(branch, "m_IncreaseValue")),
                    })
            result[str(gear_id)] = {"branches": branches}
        return result

    @staticmethod
    def _load_base_stats(table: Any) -> dict[str, dict]:
        result = {}
        for key, row in _records(table):
            stat = _normalise_enum(_field(row, "id", default=key), BASE_STAT_BY_VALUE)
            if not stat or stat == "None":
                continue
            result[stat] = {
                "min": _number(_field(row, "MinValue", "minValue")),
                "max": _number(_field(row, "MaxValue", "maxValue")),
                "weight": _number(_field(row, "PowerWeight", "powerWeight")),
            }
        return result

    @staticmethod
    def _load_rarities(table: Any) -> dict[str, float]:
        result = {}
        for key, row in _records(table):
            rarity = _normalise_enum(_field(row, "Rarity", "id", default=key), RARITY_BY_VALUE)
            if rarity:
                result[rarity] = _number(_field(row, "StatModifier"), 0.0)
        return result

    @staticmethod
    def _load_ranks(table: Any) -> dict[tuple[str, int], dict]:
        result = {}
        for key, row in _records(table):
            rarity = _normalise_enum(_field(row, "Rarity"), RARITY_BY_VALUE)
            rank = _integer(_field(row, "Rank"))
            if rarity is None and isinstance(key, str) and "_" in key:
                rarity, raw_rank = key.rsplit("_", 1)
                rank = _integer(raw_rank)
            if not rarity:
                continue
            result[(rarity, rank)] = {
                "Health": _number(_field(row, "HealthModifier"), 0.0),
                "Defense": _number(_field(row, "DefenseModifier"), 0.0),
                "Attack": _number(_field(row, "AttackModifier"), 0.0),
                "Tech": _number(_field(row, "TechModifier"), 0.0),
                "TechDefense": _number(_field(row, "TechDefenseModifier"), 0.0),
                "Speed": _number(_field(row, "SpeedModifier"), 0.0),
            }
        return result

    @staticmethod
    def _load_levels(table: Any) -> dict[tuple[str, int], dict]:
        result = {}
        for key, row in _records(table):
            rarity = _normalise_enum(_field(row, "Rarity"), RARITY_BY_VALUE)
            level = _integer(_field(row, "Level"))
            if rarity is None and isinstance(key, str) and "_" in key:
                rarity, raw_level = key.rsplit("_", 1)
                level = _integer(raw_level)
            if not rarity:
                continue
            result[(rarity, level)] = {
                "Experience": _integer(_field(row, "Experience")),
                "Health": _number(_field(row, "HealthModifier"), 0.0),
                "Defense": _number(_field(row, "DefenseModifier"), 0.0),
                "Attack": _number(_field(row, "AttackModifier"), 0.0),
                "Tech": _number(_field(row, "TechModifier"), 0.0),
                "TechDefense": _number(_field(row, "TechDefenseModifier"), 0.0),
                "Speed": _number(_field(row, "SpeedModifier"), 0.0),
            }
        return result

    @staticmethod
    def _load_accessory_items(table: Any) -> dict[str, dict]:
        result = {}
        for key, row in _records(table):
            accessory_id = _field(row, "id", default=key)
            rarity = _normalise_enum(_field(row, "Rarity"), RARITY_BY_VALUE)
            if accessory_id is not None and rarity:
                result[str(accessory_id)] = {"rarity": rarity}
        return result

    @staticmethod
    def _load_accessory_generation(table: Any) -> list[tuple[str, int]]:
        result = []
        for key, row in _records(table):
            stat = _normalise_enum(_field(row, "Stat", "id", default=key), STAT_BY_VALUE)
            if stat and stat != "None":
                result.append((stat, _integer(_field(row, "Weight"))))
        return result

    @staticmethod
    def _load_accessory_growth(table: Any) -> dict[tuple[str, int, str], float]:
        result = {}
        for key, row in _records(table):
            if isinstance(key, tuple) and len(key) == 3:
                rarity_value, level_value, stat_value = key
                rarity = _normalise_enum(rarity_value, RARITY_BY_VALUE)
                stat = _normalise_enum(stat_value, STAT_BY_VALUE)
                level = _integer(level_value)
            else:
                rarity = _normalise_enum(_field(row, "Rarity"), RARITY_BY_VALUE)
                stat = _normalise_enum(_field(row, "Stat"), STAT_BY_VALUE)
                level = _integer(_field(row, "Level"))
            if rarity and stat:
                result[(rarity, level, stat)] = _number(_field(row, "StatIncrease"))
        return result

    @staticmethod
    def _load_accessory_stat_counts(table: Any) -> dict[str, int]:
        result = {}
        # Match longer rarity names first so "Rare" cannot capture "VeryRare".
        rarity_names = tuple(sorted(RARITY_BY_VALUE.values(), key=len, reverse=True))
        for key, row in _records(table):
            label = str(key)
            folded = label.casefold()
            if "accessory stat count" not in folded:
                continue
            rarity = next((name for name in rarity_names if name.casefold() in folded), None)
            if not rarity:
                continue
            value = _field(row, "value", "Value", "intValue", "Int32", "propertyValue")
            if value is None and len(row) == 1:
                value = next(iter(row.values()))
            if isinstance(value, dict):
                value = _field(value, "value", "Value", "intValue", "Int32", "propertyValue")
            if value is not None:
                result[rarity] = _integer(value)

        missing = [rarity for rarity in rarity_names if rarity not in result]
        if missing:
            raise BotGenerationError(
                "GSProperties is missing accessory stat count properties for: {}".format(
                    ", ".join(missing)
                )
            )
        invalid = [rarity for rarity, count in result.items() if count < 0]
        if invalid:
            raise BotGenerationError(
                "GSProperties contains negative accessory stat counts for: {}".format(
                    ", ".join(invalid)
                )
            )
        return result

    @staticmethod
    def _build_gear_branch_levels(gear_levels: dict) -> dict[tuple[str, int], list[int]]:
        by_gear: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
        for key, row in gear_levels.items():
            if not isinstance(key, tuple) or len(key) != 2:
                continue
            gear_id, level = str(key[0]), _integer(key[1])
            rarity = _integer(_field(row, "m_Rarity", "rarity"))
            branch_count = _integer(_field(row, "m_StatBrancheCount", "m_StatBranchCount"))
            by_gear[gear_id].append((rarity, level, branch_count))

        result = {}
        for gear_id, rows in by_gear.items():
            counters: list[int] = []
            for rarity, level, count in sorted(rows, key=lambda item: (item[0], item[1])):
                for branch_index in range(count):
                    if len(counters) <= branch_index:
                        counters.append(1)
                    else:
                        counters[branch_index] += 1
                result[(gear_id, level)] = list(counters)
        return result

    def choose_teamcomp(self, player_level: int | None) -> dict:
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or not math.isfinite(float(player_level))
            or player_level < 1
        ):
            raise ValueError("player_level must be a known positive number")
        target = int(player_level)
        return min(
            self.data["teamcomps"],
            key=lambda row: (abs(row["playerLevel"] - target), row["botTeamId"]),
        )

    def choose_teamcomp_for_modifier(self, player_level: int, level_modifier: float) -> tuple[dict, int]:
        """Select a native TeamComp nearest to the modifier-adjusted player level.

        The selected TeamComp carries its own character, rank, gear and
        accessory progression. Requests outside the available range naturally
        clamp to the nearest available TeamComp.
        """
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or not math.isfinite(float(player_level))
            or player_level < 1
        ):
            raise ValueError("player_level must be a known positive number")
        modifier = float(level_modifier)
        if not math.isfinite(modifier) or modifier <= 0:
            raise ValueError("power_modifier must be a finite number greater than zero")
        effective_level = max(1, round(int(player_level) * modifier))
        return self.choose_teamcomp(effective_level), effective_level

    def _resolve_pool(self, pool_id: str, ignored_character_ids: set[str]) -> Optional[dict]:
        if pool_id not in self.data["bot_pools"]:
            raise BotGenerationError("GSBotPool {!r} does not exist".format(pool_id))
        subpools = self.data["bot_pools"][pool_id]
        if subpools is None:
            candidates = [
                row for row in self.data["bot_characters"].get(pool_id, [])
                if row["character"] not in ignored_character_ids
            ]
            # Native GSBotPool.Resolve uses Utils.Randomize, not the
            # GSBotCharacter.weight field.
            return randomize(candidates, self.rng)

        selected_pool = randomize_with_weights(subpools, self.rng)
        if selected_pool is None:
            return None
        return self._resolve_pool(selected_pool, ignored_character_ids)

    def _select_equipment(self, pool_id: str) -> Optional[str]:
        options = self.data["bot_equipment"].get(pool_id, [])
        return randomize_with_weights(options, self.rng)

    def _generate_accessory_stats(self, rarity: str) -> list[str]:
        try:
            count = self.data["accessory_stat_counts"][rarity]
        except KeyError as exc:
            raise BotGenerationError(
                "GSProperties has no accessory stat count for rarity {}".format(rarity)
            ) from exc
        available = list(self.data["accessory_generation"])
        selected = []
        for _ in range(count):
            stat = randomize_with_weights(available, self.rng)
            if stat is None:
                break
            selected.append(stat)
            # GenerateBot removes each selected stat before drawing again.
            available = [(candidate, weight) for candidate, weight in available if candidate != stat]
        return selected

    def _level_by_level(self, rarity: str, level: int) -> dict:
        try:
            return self.data["levels"][(rarity, int(level))]
        except KeyError as exc:
            raise BotGenerationError("Missing GSLevel {}_{}".format(rarity, level)) from exc

    def _level_by_experience(self, rarity: str, experience: int) -> dict:
        rows = sorted(
            (
                (level, value)
                for (candidate, level), value in self.data["levels"].items()
                if candidate == rarity
            ),
            key=lambda item: (item[1]["Experience"], item[0]),
        )
        if not rows:
            raise BotGenerationError("No GSLevel records for rarity {}".format(rarity))
        selected = rows[0][1]
        for _, row in rows[1:]:
            if experience < row["Experience"]:
                return selected
            selected = row
        return selected

    def _character_skills(self, character_id: str) -> dict[str, int]:
        character = self.data["characters"].get(character_id)
        if character is None:
            raise BotGenerationError("GSCharacter {!r} does not exist".format(character_id))
        result = {}
        for skill_id in character["skills"]:
            # CharacterSkill.SetLevel(0): starts at level 1 only when the
            # GSSkillUpgrade row for level 1 is absent. The base GSSkill row
            # must still exist or Character.InitializeSkills skips the skill.
            if (skill_id, 1) not in self.data["skills"]:
                continue
            starts_unlocked = (skill_id, 1) not in self.data["skill_upgrades"]
            result[skill_id] = 1 if starts_unlocked else 0
        return result

    def _character_power(
        self,
        character_id: str,
        rank: int,
        character_level: int,
        gear_specs: list[tuple[str, int]],
        accessory_specs: list[tuple[str, int, list[str]]],
    ) -> tuple[int, int]:
        character = self.data["characters"][character_id]
        rarity = character["rarity"]
        common_level = self._level_by_level("Common", character_level)
        experience = common_level["Experience"]
        level_data = self._level_by_experience(rarity, experience)
        rank_data = self.data["ranks"].get((rarity, int(rank)))
        if rank_data is None:
            raise BotGenerationError("Missing GSRank {}_{}".format(rarity, rank))
        rarity_modifier = self.data["rarities"].get(rarity)
        if rarity_modifier is None:
            raise BotGenerationError("Missing GSRarity {}".format(rarity))

        values = {}
        primary = {
            "Health": ("health", "MaxHealth"),
            "Defense": ("defense", "Defense"),
            "Attack": ("attack", "Attack"),
            "Tech": ("tech", "Tech"),
            "TechDefense": ("tech_defense", "TechDefense"),
            "Speed": ("speed", "Speed"),
        }
        base_modifier = rarity_modifier
        for stat, (char_field, base_stat_name) in primary.items():
            base_stat = self.data["base_stats"].get(base_stat_name)
            if base_stat is None:
                raise BotGenerationError("Missing GSBaseStat {}".format(base_stat_name))
            modifier = base_modifier * rank_data[stat] * level_data[stat]
            values[stat] = (
                base_stat["min"]
                + (base_stat["max"] - base_stat["min"]) * character[char_field]
            ) * modifier

        for stat, char_field in (
            ("CritChance", "crit_chance"),
            ("CritDamage", "crit_damage"),
            ("GlancingChance", "glancing_chance"),
            ("GlancingDamage", "glancing_damage"),
            ("Resolve", "resolve"),
        ):
            base_stat = self.data["base_stats"].get(stat)
            if base_stat is None:
                raise BotGenerationError("Missing GSBaseStat {}".format(stat))
            values[stat] = base_stat["min"] + (
                base_stat["max"] - base_stat["min"]
            ) * character[char_field]

        for gear_id, gear_level in gear_specs:
            gear = self.data["gears"].get(gear_id)
            branches = self.data["gear_branch_levels"].get((gear_id, int(gear_level)))
            if gear is None or branches is None:
                raise BotGenerationError("Missing gear definition or level: {} {}".format(gear_id, gear_level))
            gear_level_row = self.data["gear_levels"].get((gear_id, int(gear_level)))
            branch_count = _integer(_field(gear_level_row, "m_StatBrancheCount", "m_StatBranchCount"))
            for index, branch in enumerate(gear["branches"][:branch_count]):
                if index >= len(branches):
                    break
                stat = branch["stat"]
                values[stat] = values.get(stat, 0.0) + branch["base"] + branch["increase"] * branches[index]

        for accessory_id, accessory_level, stat_list in accessory_specs:
            accessory = self.data["accessory_items"].get(accessory_id)
            if accessory is None:
                raise BotGenerationError("Unknown GSAccessory {}".format(accessory_id))
            rarity = accessory["rarity"]
            for index, stat in enumerate(stat_list):
                if int(accessory_level) < accessory_stat_unlock_level(rarity, index):
                    continue
                increase = self.data["accessory_growth"].get((rarity, int(accessory_level), stat))
                if increase is None:
                    raise BotGenerationError(
                        "Missing GSAccessoryStats {} level {} stat {}".format(
                            rarity, accessory_level, stat
                        )
                    )
                values[stat] = values.get(stat, 0.0) + increase

        power = 0.0
        for stat in (
            "Health", "Defense", "Attack", "Tech", "Speed", "CritChance",
            "CritDamage", "GlancingChance", "GlancingDamage", "Resolve",
        ):
            base_stat = self.data["base_stats"].get("MaxHealth" if stat == "Health" else stat)
            if base_stat is None:
                raise BotGenerationError("Missing power-weight GSBaseStat {}".format(stat))
            final_value = max(values[stat], 1.0 if stat == "Health" else 0.0)
            denominator = base_stat["max"] - base_stat["min"]
            contribution = 0.0 if abs(denominator) < 1e-5 else (
                (final_value - base_stat["min"]) / denominator * base_stat["weight"]
            )
            power += contribution
        return max(0, math.floor(power)), experience

    def generate_team(
        self,
        teamcomp: dict,
        bot_number: int = 1,
        userid_prefix: str = "bid-local",
        account_rank: Optional[int] = None,
        medal: int = 1,
        league: int = 1,
    ) -> dict:
        """Generate one team using the selected native TeamComp progression."""

        units = {}
        top_gears = {}
        top_accessories = {}
        team_attack = {}
        team_defend = {}
        chosen_ids: set[str] = set()
        gear_instance_id = 1
        accessory_instance_id = 1

        for slot_index, pool_id in enumerate(teamcomp["slots"][:4]):
            bot_character = self._resolve_pool(pool_id, chosen_ids)
            if bot_character is None:
                raise BotGenerationError("No available bot character in pool {!r}".format(pool_id))
            character_id = bot_character["character"]
            chosen_ids.add(character_id)

            gear_slots = {}
            gear_specs = []
            for gear_slot, gear_id in enumerate(bot_character["gears"]):
                if not gear_id:
                    continue
                instance_id = gear_instance_id
                gear_instance_id += 1
                gear_slots["_" + str(gear_slot)] = instance_id
                top_gears[str(instance_id)] = {
                    "gearid": gear_id,
                    "level": teamcomp["gearLevel"],
                }
                gear_specs.append((gear_id, teamcomp["gearLevel"]))

            accessory_slots = {}
            accessory_specs = []
            for accessory_slot, accessory_pool in enumerate(bot_character["accessories"]):
                if not accessory_pool:
                    continue
                accessory_id = self._select_equipment(accessory_pool)
                if accessory_id is None:
                    raise BotGenerationError("No positive-weight equipment in pool {!r}".format(accessory_pool))
                accessory_info = self.data["accessory_items"].get(accessory_id)
                if accessory_info is None:
                    raise BotGenerationError("Unknown accessory {}".format(accessory_id))
                stat_list = self._generate_accessory_stats(accessory_info["rarity"])
                instance_id = accessory_instance_id
                accessory_instance_id += 1
                accessory_slots["_" + str(accessory_slot)] = instance_id
                top_accessories[str(instance_id)] = {
                    "accessoryid": accessory_id,
                    "level": teamcomp["particleLevel"],
                    "locked": False,
                    "stats": {"_" + str(i): stat for i, stat in enumerate(stat_list)},
                }
                accessory_specs.append((accessory_id, teamcomp["particleLevel"], stat_list))

            power, experience = self._character_power(
                character_id,
                teamcomp["rank"],
                teamcomp["characterLevel"],
                gear_specs,
                accessory_specs,
            )
            unit_power = max(1, int(power))
            units[character_id] = {
                "xp": experience,
                "rank": teamcomp["rank"],
                "power": unit_power,
                "skills": self._character_skills(character_id),
                "accessories": accessory_slots,
                "gears": gear_slots,
            }
            team_attack["_" + str(slot_index)] = character_id
            team_defend["_" + str(slot_index)] = character_id

        team_power = sum(unit["power"] for unit in units.values())
        return {
            "userid": "{}-{:03d}".format(userid_prefix, bot_number),
            "username": "Local Bot {}".format(bot_number),
            "avatar": None,
            "level": int(teamcomp["playerLevel"]),
            "rank": int(account_rank if account_rank is not None else 0),
            "medal": int(medal),
            "league": int(league),
            "units": units,
            "gears": top_gears,
            "accessories": top_accessories,
            "team_bridge": self._generate_team_bridge(units.keys()),
            "team_power": team_power,
            "team_attack": team_attack,
            "team_defend": team_defend,
        }

    def generate_pvp_bot(
        self,
        bot_number: int = 1,
        player_level: int | None = None,
        power_modifier: float = 1.0,
    ) -> dict:
        teamcomp, effective_level = self.choose_teamcomp_for_modifier(
            player_level, power_modifier
        )
        bot = self.generate_team(
            teamcomp,
            bot_number=bot_number,
            userid_prefix="bid-local",
            account_rank=2123 + int(bot_number),
            medal=271,
            league=1,
        )
        self.last_generation_info = {
            "mode": "pvp",
            "bot_number": int(bot_number),
            "bot_userid": bot.get("userid"),
            "player_level": int(player_level),
            "power_modifier": float(power_modifier),
            "effective_teamcomp_player_level": effective_level,
            "teamcomp": dict(teamcomp),
            "team_power": int(bot["team_power"]) if bot.get("team_power") is not None else None,
        }
        return bot

    def generate_alliance_opponent(
        self,
        bot_number: int,
        player_level: int,
        power_modifier: float = 1.0,
    ) -> dict:
        """Generate an Alliance opponent using modifier-adjusted TeamComp level."""
        teamcomp, effective_level = self.choose_teamcomp_for_modifier(
            player_level, power_modifier
        )
        bot = self.generate_team(
            teamcomp,
            bot_number=bot_number,
            userid_prefix="aid-local",
            account_rank=3000 + int(bot_number),
            medal=1,
            league=1,
        )
        self.last_generation_info = {
            "mode": "alliance",
            "bot_number": int(bot_number),
            "bot_userid": bot.get("userid"),
            "player_level": int(player_level),
            "power_modifier": float(power_modifier),
            "effective_teamcomp_player_level": effective_level,
            "teamcomp": dict(teamcomp),
            "team_power": int(bot["team_power"]) if bot.get("team_power") is not None else None,
        }
        return bot



# ----------------------------------------------------------------------
# Public generation helpers
# ----------------------------------------------------------------------
def generate_pvp_bot(
    bot_number: int = 1,
    player_level: int | None = None,
    power_modifier: float = 1.0,
    decoder: Optional[BindataDecoder] = None,
    rng: Optional[random.Random] = None,
) -> dict:
    return BotGenerator(decoder=decoder, rng=rng).generate_pvp_bot(
        bot_number=bot_number,
        player_level=player_level,
        power_modifier=power_modifier,
    )


def generate_alliance_opponent(
    bot_number: int,
    player_level: int,
    power_modifier: float = 1.0,
    decoder: Optional[BindataDecoder] = None,
    rng: Optional[random.Random] = None,
) -> dict:
    return BotGenerator(decoder=decoder, rng=rng).generate_alliance_opponent(
        bot_number=bot_number,
        player_level=player_level,
        power_modifier=power_modifier,
    )
