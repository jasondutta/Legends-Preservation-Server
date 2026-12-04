"""
Low-level inspection of TextAssets in the game's bindata AssetBundle without exporting
the assets or their decoded contents.

Usage:
    python -m developer.diagnostics.inspect_bindata_memory
    python -m developer.diagnostics.inspect_bindata_memory --bundle "D:\\path\\to\\WindowsRed\\bindata"
    python -m developer.diagnostics.inspect_bindata_memory --asset GSBotCharacters
    python -m developer.diagnostics.inspect_bindata_memory --list-only
    python -m developer.diagnostics.inspect_bindata_memory --output "bindata_audit.txt"
    python -m developer.diagnostics.inspect_bindata_memory --diagnose
    python -m developer.diagnostics.inspect_bindata_memory --diagnose --diagnostic-output "bindata_diagnostics.txt"

By default, every TextAsset is passed independently to nrbf.loads(). Some
TextAssets are not NRBF/BinaryFormatter payloads, so parse failures are
reported per asset and do not stop the audit.

The text report contains metadata and structural summaries only. It does not
write extracted bytes or complete decoded game tables to disk.
"""

from __future__ import annotations

import argparse
import datetime
import os
import sys
import traceback
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import UnityPy
except ImportError:
    print("Missing dependency: UnityPy")
    print("Install dependencies with: python -m pip install -r requirements.txt")
    raise SystemExit(1)

try:
    import nrbf
except ImportError:
    print("Missing dependency: nrbf")
    print("Install dependencies with: python -m pip install -r requirements.txt")
    raise SystemExit(1)


DEFAULT_BUNDLE = Path("bindata")  # Override with --bundle or LEGENDS_BINDATA_PATH.
DEFAULT_REPORT = Path("bindata_audit.txt")
MAX_SAMPLE_KEYS = 12



# ----------------------------------------------------------------------
# AssetBundle path and TextAsset extraction
# ----------------------------------------------------------------------
def resolve_bundle_path(argument: Optional[str]) -> Path:
    """Resolve CLI path, environment override, or this machine's test default."""
    configured = argument or os.environ.get("LEGENDS_BINDATA_PATH")
    path = Path(configured).expanduser() if configured else DEFAULT_BUNDLE
    if path.is_dir():
        path = path / "bindata"
    return path


def get_text_asset_bytes(obj) -> Tuple[str, bytes]:
    """Return a TextAsset's name and original bytes without writing a file."""
    asset = obj.parse_as_object()
    name = str(getattr(asset, "m_Name", "<unnamed>"))
    script = getattr(asset, "m_Script", "")

    if isinstance(script, bytes):
        raw = script
    else:
        # Recover binary TextAsset content from UnityPy's string representation.
        raw = str(script).encode("utf-8", "surrogateescape")

    return name, raw



# ----------------------------------------------------------------------
# Decoded structure inspection
# ----------------------------------------------------------------------
def _short_repr(value: Any, limit: int = 140) -> str:
    text = repr(value)
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def describe_structure(data: Any) -> List[str]:
    """Describe parsed structure without dumping complete decoded records."""
    lines = [
        "  Parsed Python type: {}".format(type(data).__name__),
    ]

    if isinstance(data, dict):
        lines.append("  Top-level dictionary entries: {:,}".format(len(data)))
        keys = list(data.keys())
        lines.append(
            "  Sample top-level keys: {}".format(
                ", ".join(_short_repr(key, 70) for key in keys[:MAX_SAMPLE_KEYS])
                or "<empty>"
            )
        )
        if len(keys) > MAX_SAMPLE_KEYS:
            lines.append("  ({} additional keys omitted)".format(len(keys) - MAX_SAMPLE_KEYS))

        if keys:
            first_key = keys[0]
            first_value = data[first_key]
            lines.append("  First value type: {}".format(type(first_value).__name__))
            lines.append("  First value sample key: {}".format(_short_repr(first_key)))

            if isinstance(first_value, dict):
                fields = list(first_value.keys())
                lines.append("  First record field count: {}".format(len(fields)))
                lines.append(
                    "  First record fields: {}".format(
                        ", ".join(str(field) for field in fields[:MAX_SAMPLE_KEYS])
                        or "<none>"
                    )
                )
                if len(fields) > MAX_SAMPLE_KEYS:
                    lines.append(
                        "  ({} additional fields omitted)".format(
                            len(fields) - MAX_SAMPLE_KEYS
                        )
                    )
                for field in fields[:MAX_SAMPLE_KEYS]:
                    lines.append(
                        "    {}: {}".format(
                            _short_repr(field, 60),
                            type(first_value[field]).__name__,
                        )
                    )
    elif isinstance(data, (list, tuple, set)):
        lines.append("  Top-level item count: {:,}".format(len(data)))
        if data:
            first_value = next(iter(data))
            lines.append("  First item type: {}".format(type(first_value).__name__))
            if isinstance(first_value, dict):
                lines.append(
                    "  First item fields: {}".format(
                        ", ".join(str(key) for key in list(first_value.keys())[:MAX_SAMPLE_KEYS])
                    )
                )
    elif isinstance(data, (bytes, bytearray)):
        lines.append("  Parsed byte length: {:,}".format(len(data)))
    else:
        lines.append("  Value sample: {}".format(_short_repr(data)))

    return lines


PRIORITY_DIAGNOSTIC_ASSETS = {
    "GSSkill",
    "GSSkillUpgrade",
    "GSGearLevel",
    "GSAccessoryStatGrowth",
}
MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024



# ----------------------------------------------------------------------
# NRBF payload diagnostics and report generation
# ----------------------------------------------------------------------
def _looks_like_zlib(raw: bytes) -> bool:
    if len(raw) < 2:
        return False
    cmf, flg = raw[0], raw[1]
    return (cmf & 0x0F) == 8 and (cmf >> 4) <= 7 and ((cmf << 8) | flg) % 31 == 0


def diagnose_payload(raw: bytes, parser_exception: BaseException) -> List[str]:
    """Inspect format indicators and parser failure without exporting payload data."""
    lines = [
        "  Diagnostic priority: {}".format(
            "HIGH (bot-generation dependency)" if CURRENT_ASSET_NAME in PRIORITY_DIAGNOSTIC_ASSETS
            else "normal"
        ),
        "  First 64 bytes (hex): {}".format(raw[:64].hex(" ") or "<empty>"),
        "  NRBF stream header at byte 0: {}".format(
            "yes" if raw.startswith(b"\x00\x01\x00\x00\x00") else "no"
        ),
    ]

    signatures = []
    if raw.startswith(b"\x1f\x8b"):
        signatures.append("gzip")
    if _looks_like_zlib(raw):
        signatures.append("zlib")
    if raw.startswith(b"PK\x03\x04"):
        signatures.append("ZIP")
    if raw.startswith(b"UnityFS"):
        signatures.append("UnityFS")
    if raw.startswith(b"SQLite format 3\x00"):
        signatures.append("SQLite")
    lines.append("  Recognised leading signature: {}".format(", ".join(signatures) or "none recognised"))

    sample = raw[:4096]
    if sample:
        printable = sum(1 for value in sample if value in (9, 10, 13) or 32 <= value <= 126)
        lines.append("  First 4 KB printable-byte ratio: {:.1%}".format(printable / len(sample)))
        lines.append("  First 4 KB zero-byte ratio: {:.1%}".format(sample.count(0) / len(sample)))

    # A stream header may occur after a small wrapper/header. Report candidates,
    # but do not silently strip bytes or assume the offset is correct.
    marker = b"\x00\x01\x00\x00\x00"
    offsets = []
    start = 1
    while len(offsets) < 8:
        offset = raw.find(marker, start, min(len(raw), 1024 * 1024))
        if offset < 0:
            break
        offsets.append(offset)
        start = offset + 1
    lines.append("  NRBF header-like sequence within first 1 MB: {}".format(
        ", ".join(map(str, offsets)) if offsets else "none"
    ))

    lines.append("  Parser exception: {}: {}".format(
        type(parser_exception).__name__, parser_exception
    ))
    formatted_traceback = traceback.format_exception(
        type(parser_exception), parser_exception, parser_exception.__traceback__
    )
    lines.append("  Parser traceback:")
    lines.extend("    " + line.rstrip() for line in "".join(formatted_traceback).splitlines())

    # Probe common gzip/zlib wrappers in memory, with a hard output limit.
    compression_candidates = []
    if raw.startswith(b"\x1f\x8b"):
        compression_candidates.append(("gzip", 31))
    if _looks_like_zlib(raw):
        compression_candidates.append(("zlib", zlib.MAX_WBITS))

    if not compression_candidates:
        lines.append("  Compression probe: no recognised gzip/zlib wrapper; no decompression attempted")
        return lines

    for label, window_bits in compression_candidates:
        try:
            decoder = zlib.decompressobj(window_bits)
            expanded = decoder.decompress(raw, MAX_DECOMPRESSED_BYTES + 1)
            if len(expanded) > MAX_DECOMPRESSED_BYTES:
                lines.append("  {} probe: stopped at the 64 MB safety limit".format(label))
                continue
            if not decoder.eof:
                lines.append("  {} probe: stream did not reach end-of-stream (possibly truncated or larger than limit)".format(label))
                continue
            lines.append("  {} probe: decompressed to {:,} bytes".format(label, len(expanded)))
            try:
                decoded = nrbf.loads(expanded)
                lines.append("  {} -> NRBF parse: SUCCESS".format(label))
                lines.extend("  Decompressed structure: " + item.strip() for item in describe_structure(decoded))
            except Exception as exc:
                lines.append("  {} -> NRBF parse: {}: {}".format(label, type(exc).__name__, exc))
        except Exception as exc:
            lines.append("  {} probe failed: {}: {}".format(label, type(exc).__name__, exc))
    return lines


CURRENT_ASSET_NAME = "<unknown>"


def _build_report(
    bundle_path: Path,
    asset_records: List[Dict[str, Any]],
    read_errors: List[str],
    list_only: bool,
) -> str:
    """Build an export-friendly UTF-8 text report."""
    parsed = [record for record in asset_records if record["status"] == "PARSED"]
    rejected = [record for record in asset_records if record["status"] == "NOT_PARSED"]
    duplicate_names = {}
    for record in asset_records:
        duplicate_names.setdefault(record["name"], []).append(record["object_index"])
    duplicate_names = {
        name: indexes for name, indexes in duplicate_names.items() if len(indexes) > 1
    }

    lines = [
        "STAR TREK LEGENDS - BINDATA TEXTASSET AUDIT",
        "=" * 72,
        "Generated: {}".format(datetime.datetime.now().astimezone().isoformat(timespec="seconds")),
        "AssetBundle: {}".format(bundle_path),
        "Mode: {}".format("list only (NRBF parsing skipped)" if list_only else "all selected TextAssets inspected"),
        "",
        "SUMMARY",
        "-" * 72,
        "TextAssets read:       {}".format(len(asset_records)),
        "NRBF parse succeeded:  {}".format(len(parsed)),
        "NRBF parse rejected:   {}".format(len(rejected)),
        "TextAsset read errors: {}".format(len(read_errors)),
        "Duplicate asset names: {}".format(len(duplicate_names)),
        "",
        "IMPORTANT",
        "-" * 72,
        "A rejected NRBF parse is not automatically an error in the AssetBundle.",
        "Some TextAssets contain other binary formats or ordinary text and are",
        "not expected to be accepted by nrbf.loads(). Each asset is inspected",
        "independently, so one rejection does not stop the remaining audit.",
        "This report contains structural metadata only, not decoded table contents.",
        "",
        "TEXTASSET INVENTORY",
        "-" * 72,
    ]

    for record in asset_records:
        lines.append(
            "[{}] {} | {:,} bytes | object index {}".format(
                record["status"],
                record["name"],
                record["size"],
                record["object_index"],
            )
        )
        if record.get("error"):
            lines.append("  Parser result: {}".format(record["error"]))
        for detail in record.get("details", []):
            lines.append(detail)
        if record.get("diagnostics"):
            lines.extend(record["diagnostics"])
        lines.append("")

    if duplicate_names:
        lines.extend(["DUPLICATE TEXTASSET NAMES", "-" * 72])
        for name, indexes in sorted(duplicate_names.items()):
            lines.append("{}: object indexes {}".format(name, ", ".join(map(str, indexes))))
        lines.append("")

    if read_errors:
        lines.extend(["TEXTASSET READ ERRORS", "-" * 72])
        lines.extend(read_errors)
        lines.append("")

    lines.extend(["END OF REPORT", "=" * 72, ""])
    return "\n".join(lines)



# ----------------------------------------------------------------------
# Command-line entry point
# ----------------------------------------------------------------------
def main() -> int:
    global CURRENT_ASSET_NAME
    parser = argparse.ArgumentParser(
        description="Inspect every bindata TextAsset in memory and write a text audit report."
    )
    parser.add_argument(
        "--bundle",
        help="Path to bindata, or to the folder containing the bindata file.",
    )
    parser.add_argument(
        "--asset",
        help="Inspect only this exact TextAsset name. By default, inspect all TextAssets.",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="List TextAsset names and sizes without attempting NRBF parsing.",
    )
    parser.add_argument(
        "--diagnose",
        action="store_true",
        help="Write a separate diagnostic report for every NRBF-rejected TextAsset.",
    )
    parser.add_argument(
        "--diagnostic-output",
        default="bindata_diagnostics.txt",
        help="Diagnostic report path (default: bindata_diagnostics.txt).",
    )
    parser.add_argument(
        "--output",
        default=str(DEFAULT_REPORT),
        help="Text report path (default: bindata_audit.txt in the current directory).",
    )
    args = parser.parse_args()

    bundle_path = resolve_bundle_path(args.bundle)
    if not bundle_path.is_file():
        print("ERROR: bindata file not found:\n  {}".format(bundle_path))
        print(
            "\nPass its location with --bundle, or set "
            "LEGENDS_BINDATA_PATH to the file/folder path."
        )
        return 2

    print("Loading Unity AssetBundle:\n  {}".format(bundle_path))
    try:
        environment = UnityPy.load(str(bundle_path))
    except Exception as exc:
        print("ERROR: UnityPy could not load this file: {}: {}".format(type(exc).__name__, exc))
        return 3

    asset_records: List[Dict[str, Any]] = []
    read_errors: List[str] = []
    seen_names: Dict[str, int] = {}

    try:
        for object_index, obj in enumerate(environment.objects):
            if obj.type.name != "TextAsset":
                continue

            try:
                name, raw = get_text_asset_bytes(obj)
            except Exception as exc:
                message = "Object index {}: {}: {}".format(
                    object_index, type(exc).__name__, exc
                )
                read_errors.append(message)
                print("  READ ERROR: {}".format(message))
                continue

            occurrence = seen_names.get(name, 0) + 1
            seen_names[name] = occurrence
            display_name = name if occurrence == 1 else "{} [duplicate {}]".format(name, occurrence)

            record: Dict[str, Any] = {
                "name": display_name,
                "original_name": name,
                "object_index": object_index,
                "size": len(raw),
                "status": (
                    "LISTED" if args.list_only
                    else ("NOT_PARSED" if args.asset is None or args.asset == name else "SKIPPED")
                ),
                "details": [],
                "diagnostics": [],
                "error": None,
            }

            if not args.list_only and (args.asset is None or args.asset == name):
                try:
                    parsed = nrbf.loads(raw)
                    record["status"] = "PARSED"
                    record["details"] = describe_structure(parsed)
                except Exception as exc:
                    # Expected for TextAssets that are not NRBF/BinaryFormatter streams.
                    record["status"] = "NOT_PARSED"
                    record["error"] = "{}: {}".format(type(exc).__name__, exc)
                    if args.diagnose:
                        CURRENT_ASSET_NAME = name
                        record["diagnostics"] = diagnose_payload(raw, exc)
                    record["details"] = [
                        "  Parser note: nrbf.loads() rejected this payload; "
                        "this may be an expected non-NRBF asset."
                    ]

            asset_records.append(record)

    except Exception as exc:
        read_errors.append(
            "AssetBundle enumeration: {}: {}".format(type(exc).__name__, exc)
        )

    if not asset_records and not read_errors:
        print("No TextAssets were found in this AssetBundle.")
        print("The bundle may use a different layout or require dependencies.")
        return 5

    if args.asset and not any(
        record["original_name"] == args.asset for record in asset_records
    ):
        print("\nERROR: TextAsset {!r} was not found.".format(args.asset))
        print("Check the asset names in the report or run without --asset.")
        return 6

    report = _build_report(bundle_path, asset_records, read_errors, args.list_only)
    report_path = Path(args.output).expanduser()
    try:
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
    except OSError as exc:
        print("ERROR: could not write report {}: {}".format(report_path, exc))
        return 8

    parsed_count = sum(1 for item in asset_records if item["status"] == "PARSED")
    rejected_count = sum(1 for item in asset_records if item["status"] == "NOT_PARSED")

    print("\nAudit summary:")
    print("  TextAssets read:       {}".format(len(asset_records)))
    if args.list_only:
        print("  NRBF parsing:          skipped")
    else:
        print("  NRBF parse succeeded:  {}".format(parsed_count))
        print("  NRBF parse rejected:   {}".format(rejected_count))
        print("  (Rejected payloads may use other formats; this is expected.)")
    print("  TextAsset read errors: {}".format(len(read_errors)))
    print("\nText report written to:\n  {}".format(report_path.resolve()))
    if args.diagnose:
        diagnostic_records = [item for item in asset_records if item.get("diagnostics")]
        diagnostic_path = Path(args.diagnostic_output).expanduser()
        diagnostic_lines = [
            "STAR TREK LEGENDS - BINDATA PARSER DIAGNOSTICS",
            "=" * 72,
            "Generated: {}".format(datetime.datetime.now().astimezone().isoformat(timespec="seconds")),
            "AssetBundle: {}".format(bundle_path),
            "Rejected assets diagnosed: {}".format(len(diagnostic_records)),
            "Decompression safety limit: {} MB".format(MAX_DECOMPRESSED_BYTES // (1024 * 1024)),
            "",
            "Diagnostics include small header signatures and parser tracebacks only.",
            "No complete decoded game tables or extracted asset files are written.",
            "",
        ]
        for item in diagnostic_records:
            diagnostic_lines.append("[{}] {} | {:,} bytes | object index {}".format(
                item["status"], item["original_name"], item["size"], item["object_index"]
            ))
            diagnostic_lines.extend(item["diagnostics"])
            diagnostic_lines.append("")
        diagnostic_lines.extend(["END OF DIAGNOSTICS", "=" * 72, ""])
        try:
            diagnostic_path.parent.mkdir(parents=True, exist_ok=True)
            diagnostic_path.write_text("\n".join(diagnostic_lines), encoding="utf-8")
            print("Diagnostic report written to:\n  {}".format(diagnostic_path.resolve()))
        except OSError as exc:
            print("ERROR: could not write diagnostic report {}: {}".format(diagnostic_path, exc))
            return 9
    print("No extracted bytes or complete decoded game tables were written to disk.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
