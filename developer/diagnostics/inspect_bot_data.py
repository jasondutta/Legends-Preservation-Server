"""Inspect bot-generation bindata schemas without exporting decoded tables.

Usage:
    python inspect_bot_data.py
    python inspect_bot_data.py "D:\\path\\to\\bindata"

The script prints a small, bounded sample to the terminal only. It does not
write extracted bytes or decoded game data to disk.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from pprint import pformat

from bindata_decoder import BindataDecoder


ASSETS = (
    "GSBotTeamComp",
    "GSBotCharacters",
    "GSBotEquipment",
    "GSBotPools",
    "GSBotName",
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
    "GSAccessoryUpgrading",
    "GSProperties",
)

MAX_VALUE_LENGTH = 220



# ----------------------------------------------------------------------
# Diagnostic formatting and record display
# ----------------------------------------------------------------------
def short(value):
    rendered = pformat(value, width=100, compact=True)
    if len(rendered) > MAX_VALUE_LENGTH:
        return rendered[: MAX_VALUE_LENGTH - 3] + "..."
    return rendered


def show_record(label, record):
    print(f"  {label}:")
    if not isinstance(record, dict):
        print(f"    type={type(record).__name__} value={short(record)}")
        return
    for field, value in record.items():
        if field in {"__class__", "__nrbf_struct__"}:
            continue
        print(f"    {field} [{type(value).__name__}] = {short(value)}")



# ----------------------------------------------------------------------
# Command-line entry point
# ----------------------------------------------------------------------
def main():
    configured = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("LEGENDS_BINDATA_PATH")
    if not configured:
        raise SystemExit(
            "Pass the bindata path or set LEGENDS_BINDATA_PATH."
        )

    decoder = BindataDecoder(Path(configured))
    print(f"Bindata: {decoder.bundle_path}")
    print(f"Unique TextAssets: {len(decoder.asset_names)}")
    print()

    for asset_name in ASSETS:
        if asset_name not in decoder.asset_names:
            print(f"{asset_name}: MISSING")
            continue

        try:
            table = decoder.decode(asset_name)
        except Exception as exc:
            print(f"{asset_name}: DECODE FAILED: {type(exc).__name__}: {exc}")
            continue

        print(f"{asset_name}: {type(table).__name__}, {len(table) if hasattr(table, '__len__') else '?'} entries")
        if not isinstance(table, dict) or not table:
            print()
            continue

        # Print a small number of records, with the skill tables sampled more
        # broadly because their exact key and unlock structure is required.
        sample_count = 5 if asset_name in {"GSSkill", "GSSkillUpgrade"} else 2
        for key, record in list(table.items())[:sample_count]:
            print(f"  KEY [{type(key).__name__}] = {short(key)}")
            show_record("record", record)
        if asset_name == "GSProperties":
            for key in (
                "accessory stat count Common",
                "accessory stat count Rare",
                "accessory stat count VeryRare",
                "accessory stat count Epic",
                "accessory stat count Legendary",
            ):
                if key in table:
                    show_record(key, table[key])
        print()

    # Focused diagnostics for the exact fields consumed by native bot
    # generation. This avoids dumping complete skill/effect tables.
    print("TARGETED BOT GENERATION DETAILS")
    bot_characters = decoder.decode("GSBotCharacters")
    characters = decoder.decode("GSCharacter")
    skills = decoder.decode("GSSkill")
    skill_upgrades = decoder.decode("GSSkillUpgrade")
    gears = decoder.decode("GSGear")
    gear_levels = decoder.decode("GSGearLevel")
    teamcomps = decoder.decode("GSBotTeamComp")
    base_stats = decoder.decode("GSBaseStat")

    for pool_key in list(bot_characters)[:3]:
        bot_entry = bot_characters[pool_key]
        char_id = bot_entry.get("character")
        char = characters.get(char_id, {})
        print(f"\nBOT CHARACTER {pool_key}: gearAmount={bot_entry.get('gearAmount')!r}, skillUpgrades={bot_entry.get('skillUpgrades')!r}")
        print(f"  character SkillIDs={char.get('SkillIDs')!r}")
        for skill_id in char.get("SkillIDs", []):
            levels = sorted(level for (candidate, level) in skills if candidate == skill_id)
            upgrade_levels = sorted(level for (candidate, level) in skill_upgrades if candidate == skill_id)
            print(f"  skill {skill_id}: GSSkill levels={levels}, GSSkillUpgrade levels={upgrade_levels}")

        for gear_id in bot_entry.get("gears", []):
            if not gear_id:
                continue
            gear = gears.get(gear_id, {})
            available = sorted(level for (candidate, level) in gear_levels if candidate == gear_id)
            print(f"  gear {gear_id}: m_SkillID={gear.get('m_SkillID')!r}, levels={available}")
            for level in available:
                record = gear_levels[(gear_id, level)]
                if record.get("m_Skill") or record.get("m_Trivia"):
                    print(f"    level {level}: m_Skill={record.get('m_Skill')}, m_Trivia={record.get('m_Trivia')}")

    print("\nTEAMCOMP SAMPLE")
    for key, record in list(teamcomps.items())[:3]:
        show_record(f"TeamComp {key}", record)

    print("\nALL BASE STAT ENUMS")
    for key, record in base_stats.items():
        show_record(f"BaseStat {key}", record)

    print("\nInspection complete. No files were written." )


if __name__ == "__main__":
    main()
