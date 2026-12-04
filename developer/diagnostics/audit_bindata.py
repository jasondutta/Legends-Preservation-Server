"""Read-only audit of every TextAsset in the local Legends bindata bundle.

Decoded payloads are inspected in memory only. No game data or report files are
written to disk. The audit reports decode failures, duplicate asset names and
unrecognised .NET struct dictionary keys.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from typing import Any

from bindata_decoder import BindataDecoder, NRBFStructKey



# ----------------------------------------------------------------------
# NRBF structure audit
# ----------------------------------------------------------------------
def find_unrecognised_struct_keys(
    value: Any, max_examples: int = 5
) -> dict[str, dict[str, Any]]:
    """Count NRBFStructKey dictionary keys and retain a few example paths."""
    findings: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"count": 0, "examples": []}
    )
    visited: set[int] = set()

    def walk(item: Any, path: str) -> None:
        if isinstance(item, NRBFStructKey):
            # NRBFStructKey is only a finding when it is encountered as a
            # dictionary key; its fields are still traversed for nested values.
            for field_name, field_value in item.fields:
                walk(field_value, "{}.<{}>".format(path, field_name))
            return

        if isinstance(item, dict):
            identity = id(item)
            if identity in visited:
                return
            visited.add(identity)
            for key, child in item.items():
                if isinstance(key, NRBFStructKey):
                    entry = findings[key.type_name]
                    entry["count"] += 1
                    if len(entry["examples"]) < max_examples:
                        entry["examples"].append(
                            "{} -> {}".format(path, repr(key))
                        )
                walk(key, "{}.<key>".format(path))
                walk(child, "{}[{}]".format(path, repr(key)[:100]))
            return

        if isinstance(item, (list, tuple, set, frozenset)):
            identity = id(item)
            if identity in visited:
                return
            visited.add(identity)
            for index, child in enumerate(item):
                walk(child, "{}[{}]".format(path, index))

    walk(value, "$")
    return dict(findings)



# ----------------------------------------------------------------------
# AssetBundle audit execution
# ----------------------------------------------------------------------
def run_audit(bundle_path: str, max_asset_bytes: int, verbose: bool = False) -> int:
    decoder = BindataDecoder(bundle_path, max_asset_bytes=max_asset_bytes)
    names = decoder.asset_names
    duplicates = decoder.duplicate_asset_names

    print("Bindata:", decoder.bundle_path)
    print("Unique TextAsset names:", len(names))
    print("Duplicate names:", len(duplicates))
    if duplicates:
        for name, count in duplicates:
            print("  DUPLICATE: {!r} ({} occurrences)".format(name, count))

    successes = 0
    failures: list[tuple[str, str]] = []
    unknown_keys: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"count": 0, "examples": []}
    )

    for name in names:
        try:
            decoded = decoder.decode(name)
            findings = find_unrecognised_struct_keys(decoded)
            for type_name, detail in findings.items():
                target = unknown_keys[type_name]
                target["count"] += detail["count"]
                for example in detail["examples"]:
                    if len(target["examples"]) < 5:
                        target["examples"].append(
                            "{}: {}".format(name, example)
                        )
            successes += 1
            if verbose:
                print("OK      {}".format(name))
            del decoded
        except Exception as exc:
            message = "{}: {}".format(type(exc).__name__, exc)
            failures.append((name, message))
            print("FAILED  {} — {}".format(name, message))
        finally:
            # Keep peak memory down; the Unity bundle itself remains loaded.
            decoder.clear_cache(name)

    print()
    print("Decode summary")
    print("  Successful: {}".format(successes))
    print("  Failed:     {}".format(len(failures)))
    print("  Duplicates: {}".format(len(duplicates)))
    print("  Unrecognised struct-key types: {}".format(len(unknown_keys)))

    if unknown_keys:
        print()
        print("Unrecognised struct dictionary keys (preserved as hashable keys):")
        for type_name in sorted(unknown_keys):
            detail = unknown_keys[type_name]
            print("  {} — {} occurrence(s)".format(type_name, detail["count"]))
            for example in detail["examples"]:
                print("    {}".format(example))

    if failures:
        print()
        print("Decode failures:")
        for name, message in failures:
            print("  {} — {}".format(name, message))

    if failures or duplicates or unknown_keys:
        print()
        print("AUDIT RESULT: REVIEW REQUIRED")
        return 1

    print()
    print("AUDIT RESULT: ALL ASSETS DECODED; NO DUPLICATES OR UNKNOWN STRUCT KEYS")
    return 0



# ----------------------------------------------------------------------
# Command-line entry point
# ----------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description="Decode and audit every TextAsset in the local bindata bundle."
    )
    parser.add_argument(
        "bundle_path",
        nargs="?",
        default=os.environ.get("LEGENDS_BINDATA_PATH"),
        help=(
            "Path to bindata or its containing folder. Defaults to "
            "LEGENDS_BINDATA_PATH."
        ),
    )
    parser.add_argument(
        "--max-asset-bytes",
        type=int,
        default=128 * 1024 * 1024,
        help="Maximum allowed size of an individual TextAsset (default: 128 MiB).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print the name of every successfully decoded TextAsset.",
    )
    args = parser.parse_args()

    if not args.bundle_path:
        parser.error(
            "provide the bindata path or set the LEGENDS_BINDATA_PATH environment variable"
        )
    if args.max_asset_bytes <= 0:
        parser.error("--max-asset-bytes must be greater than zero")

    try:
        return run_audit(args.bundle_path, args.max_asset_bytes, args.verbose)
    except Exception as exc:
        print(
            "Could not start bindata audit: {}: {}".format(type(exc).__name__, exc),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
