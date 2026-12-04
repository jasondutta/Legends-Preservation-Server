"""Regenerate the persistent PvP roster using the canonical bot distributions.

Run from the repository root with the local game's bindata configured through
LEGENDS_BINDATA_PATH. The game itself does not need to be running.

All bots receive a deterministic player level based on their own normal Medal
league and position. Only the 200 combat bots receive generated teams. The
combat cohort uses the same Gaussian Medal implementation as the live service.
A timestamped backup is made before the roster is replaced.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from datetime import datetime
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from bindata_decoder import decoder_from_environment
from bot_generator import BotGenerator
from pvp_bot_distribution import (
    LEVEL_DISTRIBUTION_VERSION,
    LEAGUE_LEVEL_RANGES,
    apply_combat_medal_distribution,
    assign_bot_player_level,
)

STATE_DIR = REPOSITORY_ROOT / "server"
ROSTER_FILE = STATE_DIR / "pvp_bots.json"
PVP_STATE_FILE = STATE_DIR / "pvp_state.json"

COMBAT_BOT_COUNT = 200
COMBAT_DISTRIBUTION_VERSION = 1
MEDAL_CAP = 120000

# "level" is generated for every bot; the other fields describe a combat team.
TEAM_FIELDS = (
    "level",
    "units",
    "gears",
    "accessories",
    "team_bridge",
    "team_power",
    "team_attack",
    "team_defend",
    "avatar",
)
COMBAT_TEAM_FIELDS = tuple(field for field in TEAM_FIELDS if field != "level")


def load_roster() -> tuple[dict, list[dict]]:
    if not ROSTER_FILE.is_file():
        raise FileNotFoundError(
            f"PvP roster not found: {ROSTER_FILE}\n"
            "Run the preservation server at least once to create its roster."
        )

    try:
        with ROSTER_FILE.open("r", encoding="utf-8") as roster_file:
            document = json.load(roster_file)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read {ROSTER_FILE}: {exc}") from exc

    if isinstance(document, list):
        metadata = {
            "schema_version": 1,
            "roster_version": 3,
            "description": "Canonical local preservation PvP bots.",
            "target_count": len(document),
            "generation_config": None,
        }
        bots = document
    elif isinstance(document, dict):
        metadata = {key: value for key, value in document.items() if key != "bots"}
        bots = document.get("bots")
    else:
        raise ValueError("PvP roster must contain a JSON object or a legacy JSON list.")

    if not isinstance(bots, list) or not bots:
        raise ValueError("PvP roster contains no bots; refusing to write an empty roster.")

    seen_ids = set()
    for index, bot in enumerate(bots, start=1):
        if not isinstance(bot, dict):
            raise ValueError(f"Roster entry {index} is not a JSON object.")
        userid = str(bot.get("userid", "")).strip()
        if not userid:
            raise ValueError(f"Roster entry {index} has no userid.")
        if userid in seen_ids:
            raise ValueError(f"Duplicate PvP bot userid found: {userid}")
        seen_ids.add(userid)

    return metadata, bots


def write_json_atomically(path: Path, document: dict) -> None:
    temp_path = path.with_name(path.name + ".tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as output_file:
            json.dump(document, output_file, indent=2, ensure_ascii=False)
            output_file.write("\n")
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def load_player_medal() -> int:
    """Read the human player's normal PvP Medal anchor, never their player level."""
    try:
        with PVP_STATE_FILE.open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read normal PvP state from {PVP_STATE_FILE}: {exc}") from exc

    if not isinstance(state, dict):
        raise RuntimeError("pvp_state.json must contain a JSON object.")

    # PvpStateStore persists the shared state under "updated". Accept a
    # direct "pvp" object as well for compatibility with older state layouts.
    updated = state.get("updated")
    pvp = updated.get("pvp") if isinstance(updated, dict) else None
    if not isinstance(pvp, dict):
        pvp = state.get("pvp")
    if not isinstance(pvp, dict):
        raise RuntimeError("Could not find the PvP object in pvp_state.json.")

    medal = pvp.get("medal")
    if not isinstance(medal, (int, float)) or isinstance(medal, bool):
        defence = pvp.get("defense_snapshot", {})
        items = defence.get("items", {}) if isinstance(defence, dict) else {}
        medal = items.get("Medal") if isinstance(items, dict) else None

    if not isinstance(medal, (int, float)) or isinstance(medal, bool):
        raise RuntimeError("No valid normal PvP Medal found in pvp_state.json.")
    return max(0, int(medal))

def league_for_medal(medal: int) -> int:
    ends = (100, 300, 1300, 2700, 4600, 7000, 12700, 19400, 27000,
            35600, 45100, 60800, 77900)
    for league_id, end in enumerate(ends):
        if medal <= end:
            return league_id
    return 13


def league_medal_range(league_id: int) -> tuple[int, int]:
    ends = (100, 300, 1300, 2700, 4600, 7000, 12700, 19400, 27000,
            35600, 45100, 60800, 77900, MEDAL_CAP)
    league_id = max(0, min(13, int(league_id)))
    return (0 if league_id == 0 else ends[league_id - 1] + 1, ends[league_id])


def select_combat_bots(bots, player_medal: int, combat_count: int = COMBAT_BOT_COUNT):
    """Select the closest existing Medal identities, with stable tie-breaking."""
    valid = [
        bot for bot in bots
        if isinstance(bot, dict)
        and isinstance(bot.get("medal"), (int, float))
        and not isinstance(bot.get("medal"), bool)
    ]
    return sorted(
        valid,
        key=lambda bot: (
            abs(int(bot["medal"]) - int(player_medal)),
            str(bot.get("userid", "")),
        ),
    )[:min(max(0, int(combat_count)), len(valid))]


def prepare_roster(bots, player_medal, power_modifier, generator,
                   combat_count: int = COMBAT_BOT_COUNT):
    """Prepare a complete roster in memory; does not write any files."""
    prepared = copy.deepcopy(bots)
    combat_bots = select_combat_bots(prepared, player_medal, combat_count)
    combat_ids = {str(bot["userid"]) for bot in combat_bots}

    valid_bots = [
        bot for bot in prepared
        if isinstance(bot, dict)
        and isinstance(bot.get("medal"), (int, float))
        and not isinstance(bot.get("medal"), bool)
    ]
    for bot in valid_bots:
        is_combat = str(bot["userid"]) in combat_ids
        bot["local_role"] = "combat" if is_combat else "population"
        if not is_combat:
            for field in COMBAT_TEAM_FIELDS:
                bot.pop(field, None)

    standard_deviation = apply_combat_medal_distribution(
        combat_bots,
        player_medal,
        league_for_medal,
        version=COMBAT_DISTRIBUTION_VERSION,
        medal_cap=MEDAL_CAP,
    )

    # The level is based solely on each bot's own resulting normal Medal.
    for bot in valid_bots:
        league_id = league_for_medal(int(bot["medal"]))
        bot["league"] = league_id
        assign_bot_player_level(
            bot,
            league_id,
            int(bot["medal"]),
            league_medal_range(league_id),
        )

    # Generate only the combat cohort's teams, using each bot's assigned level.
    for index, bot in enumerate(combat_bots, start=1):
        suffix = str(bot.get("userid", "")).rsplit("-", 1)[-1]
        bot_number = int(suffix) if suffix.isdigit() else index
        generated = generator.generate_pvp_bot(
            bot_number=bot_number,
            player_level=int(bot["level"]),
            power_modifier=power_modifier,
        )
        for field in TEAM_FIELDS:
            if field in generated:
                bot[field] = generated[field]

    distribution = {
        "version": COMBAT_DISTRIBUTION_VERSION,
        "anchor_medal": max(0, int(player_medal)),
        "anchor_league": league_for_medal(max(0, int(player_medal))),
        "standard_deviation": round(standard_deviation, 2),
        "combat_count": len(combat_bots),
    }
    generation_config = {
        "level_distribution_version": LEVEL_DISTRIBUTION_VERSION,
        "power_modifier": float(power_modifier),
    }
    return prepared, combat_bots, distribution, generation_config



def validate_prepared_roster(bots, combat_count: int = COMBAT_BOT_COUNT) -> dict:
    """Fail closed if the prepared roster does not meet the preservation rules."""
    if len(bots) != 3000:
        raise ValueError(f"Expected 3000 bots, found {len(bots)}.")

    combat = [bot for bot in bots if bot.get("local_role") == "combat"]
    population = [bot for bot in bots if bot.get("local_role") == "population"]
    if len(combat) != combat_count:
        raise ValueError(f"Expected {combat_count} combat bots, found {len(combat)}.")
    if len(population) != len(bots) - combat_count:
        raise ValueError("Population bot count does not match the expected roster split.")

    combat_powers = []
    combat_medals = []
    population_medals = []
    league_counts = {}

    for index, bot in enumerate(bots, start=1):
        userid = str(bot.get("userid", f"entry-{index}"))
        medal = bot.get("medal")
        if not isinstance(medal, (int, float)) or isinstance(medal, bool):
            raise ValueError(f"{userid}: invalid normal Medal value.")
        expected_league = league_for_medal(int(medal))
        if bot.get("league") != expected_league:
            raise ValueError(
                f"{userid}: league {bot.get('league')} does not match Medal "
                f"{int(medal)} (expected {expected_league})."
            )

        level = bot.get("level")
        low, high = LEAGUE_LEVEL_RANGES.get(expected_league, (97, 99))
        if not isinstance(level, int) or isinstance(level, bool) or not low <= level <= high:
            raise ValueError(
                f"{userid}: player level {level!r} is outside league "
                f"{expected_league}'s allowed range {low}-{high}."
            )

        league_counts[expected_league] = league_counts.get(expected_league, 0) + 1
        if bot.get("local_role") == "population":
            present = [field for field in COMBAT_TEAM_FIELDS if field in bot]
            if present:
                raise ValueError(f"{userid}: population bot retains team fields: {present}.")
            population_medals.append(int(medal))
            continue

        if bot.get("local_role") != "combat":
            raise ValueError(f"{userid}: missing or invalid local_role.")
        missing = [field for field in COMBAT_TEAM_FIELDS if field not in bot]
        if missing:
            raise ValueError(f"{userid}: combat bot is missing team fields: {missing}.")

        units = bot.get("units")
        attack = bot.get("team_attack")
        defend = bot.get("team_defend")
        if not isinstance(units, dict) or len(units) != 4:
            raise ValueError(f"{userid}: expected exactly four generated units.")
        if not isinstance(attack, dict) or len(attack) != 4:
            raise ValueError(f"{userid}: expected four team_attack assignments.")
        if not isinstance(defend, dict) or len(defend) != 4:
            raise ValueError(f"{userid}: expected four team_defend assignments.")
        unit_ids = set(units)
        if set(attack.values()) != unit_ids or set(defend.values()) != unit_ids:
            raise ValueError(f"{userid}: attack/defence assignments do not match its units.")

        powers = []
        for character_id, unit in units.items():
            power = unit.get("power") if isinstance(unit, dict) else None
            if not isinstance(power, (int, float)) or isinstance(power, bool) or power <= 0:
                raise ValueError(f"{userid}: unit {character_id} has invalid power {power!r}.")
            powers.append(int(power))
        team_power = bot.get("team_power")
        if not isinstance(team_power, (int, float)) or isinstance(team_power, bool) or team_power <= 0:
            raise ValueError(f"{userid}: invalid or zero team_power {team_power!r}.")
        if int(team_power) != sum(powers):
            raise ValueError(
                f"{userid}: team_power {team_power} does not equal unit power total {sum(powers)}."
            )
        if not isinstance(bot.get("gears"), dict):
            raise ValueError(f"{userid}: generated gears must be an object.")
        if not isinstance(bot.get("accessories"), dict):
            raise ValueError(f"{userid}: generated accessories must be an object.")
        if not isinstance(bot.get("team_bridge"), dict):
            raise ValueError(f"{userid}: generated team_bridge must be an object.")

        combat_powers.append(int(team_power))
        combat_medals.append(int(medal))

    if len(combat_powers) != combat_count:
        raise ValueError("Not every combat bot passed team validation.")

    return {
        "combat_min_power": min(combat_powers),
        "combat_max_power": max(combat_powers),
        "combat_average_power": round(sum(combat_powers) / len(combat_powers), 1),
        "combat_min_medal": min(combat_medals),
        "combat_max_medal": max(combat_medals),
        "combat_average_medal": round(sum(combat_medals) / len(combat_medals), 1),
        "population_min_medal": min(population_medals),
        "population_max_medal": max(population_medals),
        "league_counts": dict(sorted(league_counts.items())),
    }

def regenerate(*, power_modifier: float, dry_run: bool) -> int:
    metadata, original_bots = load_roster()
    player_medal = load_player_medal()
    generator = BotGenerator(decoder=decoder_from_environment())
    bots, combat_bots, distribution, generation_config = prepare_roster(
        original_bots, player_medal, power_modifier, generator
    )
    validation = validate_prepared_roster(bots)

    population_count = len(bots) - len(combat_bots)
    print(f"Roster: {ROSTER_FILE}")
    print(
        f"Total bots: {len(bots)} "
        f"(combat: {len(combat_bots)}, population: {population_count})"
    )
    print(f"Combat Gaussian anchor: {player_medal} normal Medals")
    print(f"Combat Gaussian standard deviation: {distribution['standard_deviation']:.2f}")
    print("All bots assigned league-based player levels; population bots remain teamless.")
    print(
        "Combat team power: "
        f"min {validation['combat_min_power']:,}, "
        f"average {validation['combat_average_power']:,}, "
        f"max {validation['combat_max_power']:,}"
    )
    print(
        "Combat Medal range: "
        f"{validation['combat_min_medal']:,}-{validation['combat_max_medal']:,} "
        f"(mean {validation['combat_average_medal']:,})"
    )
    print(
        "Population Medal range: "
        f"{validation['population_min_medal']:,}-"
        f"{validation['population_max_medal']:,}"
    )
    print(
        "League population: "
        + ", ".join(
            f"{league}: {count}"
            for league, count in validation["league_counts"].items()
        )
    )
    print("Validation: all combat teams and all bot levels passed.")

    metadata["bots"] = bots
    metadata["target_count"] = max(
        int(metadata.get("target_count", len(bots)) or len(bots)), len(bots)
    )
    metadata["combat_distribution"] = distribution
    metadata["generation_config"] = generation_config

    if dry_run:
        print("\nDry run complete. No files were changed.")
        return len(combat_bots)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = ROSTER_FILE.with_name(f"{ROSTER_FILE.name}.backup-{stamp}")
    backup.write_bytes(ROSTER_FILE.read_bytes())
    write_json_atomically(ROSTER_FILE, metadata)
    print(
        f"Regenerated {len(combat_bots)} combat teams; "
        f"{population_count} population bots remain teamless."
    )
    print(f"Original roster backup: {backup}")
    return len(combat_bots)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate combat PvP bots using Gaussian Medals and league-based player levels."
    )
    parser.add_argument(
        "--power-modifier",
        type=float,
        default=float(os.environ.get("LEGENDS_PVP_BOT_POWER_MODIFIER", "1.0")),
        help="PvP bot power modifier (default: LEGENDS_PVP_BOT_POWER_MODIFIER, or 1.0).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate all teams and validate the process without changing any files.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the final confirmation prompt.",
    )
    args = parser.parse_args()

    if args.power_modifier <= 0:
        parser.error("--power-modifier must be greater than zero")

    try:
        if args.dry_run:
            regenerate(power_modifier=args.power_modifier, dry_run=True)
            return 0

        if not args.yes:
            print("WARNING: Stop the preservation server before continuing.")
            print("This recalculates normal Medals, league-based levels and combat teams.")
            print("Population-only bots retain levels but have no generated teams.")
            print("A timestamped backup of pvp_bots.json will be created.")
            confirmation = input('Type "REGENERATE" to continue: ').strip()
            if confirmation != "REGENERATE":
                print("Cancelled. No files were changed.")
                return 1

        regenerate(power_modifier=args.power_modifier, dry_run=False)
        return 0
    except KeyboardInterrupt:
        print("\nCancelled by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
