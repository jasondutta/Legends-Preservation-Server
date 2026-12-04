#!/usr/bin/env python3
"""Inspect Alliance Raid TextAssets directly from the original bindata bundle.

Usage:
    python -m developer.diagnostics.inspect_alliance_raid
    python -m developer.diagnostics.inspect_alliance_raid "D:\\path\\to\\bindata"
    python -m developer.diagnostics.inspect_alliance_raid --samples 12

The original TextAsset bytes are decoded in memory by BindataDecoder. No JSON
export, extracted asset, or decoded table is written to disk.
"""
from __future__ import annotations

import argparse
import os
from pprint import pformat
from typing import Any

from bindata_decoder import BindataDecoder, BindataDecodeError

POWERUP_FIELD_HINTS = ("powerupgroup", "groupid", "powerup")



# ----------------------------------------------------------------------
# Diagnostic value formatting and record inspection
# ----------------------------------------------------------------------
def short(value: Any, limit: int = 240) -> str:
    rendered = pformat(value, width=100, compact=True)
    return rendered if len(rendered) <= limit else rendered[: limit - 3] + "..."


def record_fields(value: Any) -> dict:
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items()
            if key not in {"__class__", "__nrbf_struct__"}}


def show_sample(asset_name: str, table: Any, sample_count: int) -> None:
    print("\n=== {} ===".format(asset_name))
    print("Decoded type: {}".format(type(table).__name__))
    if isinstance(table, dict):
        print("Record count: {:,}".format(len(table)))
        for index, (key, value) in enumerate(table.items()):
            if index >= sample_count:
                break
            fields = record_fields(value)
            print("\n[{}] key = {}".format(index + 1, short(key)))
            if fields:
                for field, item in fields.items():
                    print("  {} [{}] = {}".format(field, type(item).__name__, short(item, 320)))
            else:
                print("  value [{}] = {}".format(type(value).__name__, short(value, 500)))
    elif isinstance(table, (list, tuple)):
        print("Record count: {:,}".format(len(table)))
        for index, value in enumerate(table[:sample_count]):
            print("[{}] {}".format(index + 1, short(value, 500)))
    else:
        print("Value: {}".format(short(table, 1000)))


def find_powerup_fields(value: Any, path: str = "$", depth: int = 0,
                        visited: set[int] | None = None):
    """Yield likely power-up/group fields without assuming a specific schema."""
    if visited is None:
        visited = set()
    if depth > 8:
        return
    if isinstance(value, dict):
        identity = id(value)
        if identity in visited:
            return
        visited.add(identity)
        for key, child in value.items():
            key_text = str(key)
            lowered = key_text.lower().replace("_", "")
            if any(hint in lowered for hint in POWERUP_FIELD_HINTS):
                yield "{}.{}".format(path, key_text), child
            yield from find_powerup_fields(child, "{}.{}".format(path, key_text),
                                           depth + 1, visited)
    elif isinstance(value, (list, tuple)):
        identity = id(value)
        if identity in visited:
            return
        visited.add(identity)
        for index, child in enumerate(value):
            yield from find_powerup_fields(child, "{}[{}]".format(path, index),
                                           depth + 1, visited)



# ----------------------------------------------------------------------
# Asset inspection and command-line entry point
# ----------------------------------------------------------------------
def inspect_asset(decoder: BindataDecoder, asset_name: str, samples: int):
    if asset_name not in decoder.asset_names:
        print("\n{}: MISSING from this bindata bundle".format(asset_name))
        return None
    try:
        table = decoder.decode(asset_name)
    except Exception as exc:
        print("\n{}: DECODE FAILED: {}: {}".format(asset_name, type(exc).__name__, exc))
        return None
    show_sample(asset_name, table, samples)
    return table


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspect Alliance Raid data directly from the game's bindata bundle."
    )
    parser.add_argument("bundle", nargs="?",
                        help="Path to bindata or its containing folder; defaults to LEGENDS_BINDATA_PATH.")
    parser.add_argument("--samples", type=int, default=8,
                        help="Maximum top-level records to display per asset (default: 8).")
    args = parser.parse_args()
    configured = args.bundle or os.environ.get("LEGENDS_BINDATA_PATH")
    if not configured:
        parser.error("Pass the bindata path or set LEGENDS_BINDATA_PATH.")
    if args.samples < 1:
        parser.error("--samples must be at least 1")

    try:
        decoder = BindataDecoder(configured)
    except (OSError, BindataDecodeError, ValueError) as exc:
        print("ERROR: could not load bindata: {}: {}".format(type(exc).__name__, exc))
        return 2

    print("Bindata: {}".format(decoder.bundle_path))
    print("Unique TextAssets: {}".format(len(decoder.asset_names)))
    print("Duplicate names: {}".format(len(decoder.duplicate_asset_names)))
    for name, count in decoder.duplicate_asset_names:
        if name in {"GSAllianceRaid", "GSAllianceRaidPowerup"}:
            print("  {} occurs {} times; ambiguous lookup will be rejected".format(name, count))

    raid = inspect_asset(decoder, "GSAllianceRaid", args.samples)
    powerups = inspect_asset(decoder, "GSAllianceRaidPowerup", args.samples)

    for asset_name, table in (("GSAllianceRaid", raid),
                              ("GSAllianceRaidPowerup", powerups)):
        if table is None:
            continue
        print("\n=== {} power-up/group references ===".format(asset_name))
        findings = list(find_powerup_fields(table))
        if not findings:
            print("No fields with power-up/group identifiers were found.")
            continue
        for path, value in findings[:100]:
            print("{} = {}".format(path, short(value, 320)))
        if len(findings) > 100:
            print("... {} additional matching fields omitted".format(len(findings) - 100))

    if raid is None:
        print("\nRaid inspection could not complete; check the asset name and decoder output above.")
        return 1
    print("\nInspection complete. Decoded data remained in memory; no files were written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
