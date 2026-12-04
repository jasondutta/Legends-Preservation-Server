"""Flask API server and orchestration layer for the local game services.

Feature-specific rules live in their service modules. This module owns the
HTTP boundary, request dispatch, startup/shutdown lifecycle and coordination
between services where a request spans more than one feature.
"""

import json
import os
import time
import threading
import signal
import hmac
import datetime
import copy
import sys

# Windows consoles commonly use cp1252, which cannot encode every player or
# bot name. Keep the active console encoding but escape unrepresentable
# characters so diagnostic logging cannot terminate server startup.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="backslashreplace")

from pvp_simulator import simulate_battles, win_probability, sample_surviving_units
from server_core import PvpStateStore
from store import StoreService
from account import AccountService
from alliance import AllianceService
from pvp import (
    PvpService,
    PVP_BOT_POWER_MODIFIER,
    PVP_CLIENT_ACTIVE_HISTORY_LIMIT,
    PVP_DAILY_DEFENSE_ATTACK_COUNT,
    PVP_DAILY_DEFENSE_INITIAL_BACKLOG,
    PVP_DEFENSE_MEDAL_OFFSETS,
    PVP_MATCHED_HISTORY_LIMIT,
    PVP_MATCH_REFRESH_COUNT,
    PVP_PASSIVE_DEFENSE_MAX_PER_DAY,
    PVP_PASSIVE_DEFENSE_MAX_DAYS,
    PVP_PASSIVE_DEFENSE_MAX_TOTAL,
    PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE,
    PVP_SEASON_CHARACTER_POOL_ID,
    PVP_SEASON_DURATION,
    PVP_SEASON_LB_PAGE_SIZE,
    PVP_SERVER_RESOLVED_HISTORY_LIMIT,
    PVP_SYNTHETIC_ACTIVITY_PAUSE_DAYS,
    PVP_SYNTHETIC_ACTIVITY_REDUCED_DAYS,
    PVP_SYNTHETIC_BATTLES_PER_UPDATE,
    PVP_SYNTHETIC_INTERVAL_SECONDS,
    PVP_SYNTHETIC_POPULATION_COUNT,
    PVP_SYNTHETIC_RANKING_VERSION,
    PVP_SYNTHETIC_REPEAT_OPPONENT_ATTACKS,
    PVP_SYNTHETIC_SESSION_STATS,
    PVP_SYNTHETIC_STARTUP_BATTLES,
    PVP_UNLOCK_LEVEL,
)

from flask import Flask, request, Response

# Server-time override for preservation/testing.
# None = use the real current Unix timestamp.
# Set to a Unix timestamp to make the game believe it is at that time.
SERVER_TIME_OVERRIDE = None

HOST = "127.0.0.1"
PORT = 80

# Launcher lifecycle preferences are passed through the process environment.
# Steam launching and GUI lifetime are controlled by the launcher/supervisor;
# the API server records the selected values for an auditable session banner.
LAUNCH_GAME_ON_STEAM = os.environ.get("LEGENDS_LAUNCH_GAME_ON_STEAM", "1").strip().lower() not in {"0", "false", "no"}
EXIT_GUI_ON_GAME_QUIT = os.environ.get("LEGENDS_EXIT_GUI_ON_GAME_QUIT", "1").strip().lower() not in {"0", "false", "no"}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Persistent preservation state lives in its own directory. Game resources
# are read from the installed AssetBundle using the configured game path.
SERVER_STATE_DIR = os.path.join(BASE_DIR, "server")
LOG_DIR = os.path.join(BASE_DIR, "logs")

# Runtime directories are created automatically for a fresh installation.
os.makedirs(SERVER_STATE_DIR, exist_ok=True)
os.makedirs(LOG_DIR, exist_ok=True)

ACCOUNT_FILE = os.path.join(SERVER_STATE_DIR, "account.json")
PVP_STATE_FILE = os.path.join(SERVER_STATE_DIR, "pvp_state.json")
PVP_SEASON_FILE = os.path.join(SERVER_STATE_DIR, "pvp_season.json")
PVP_BOT_ROSTER_FILE = os.path.join(SERVER_STATE_DIR, "pvp_bots.json")
ALLIANCE_BOT_ROSTER_FILE = os.path.join(SERVER_STATE_DIR, "alliance_bots.json")
USER_DATA_FILE = os.path.join(SERVER_STATE_DIR, "user_data.json")  # Client-supplied profile
ALLIANCE_STATE_FILE = os.path.join(SERVER_STATE_DIR, "alliance_local.json")
ALLIANCE_ARCHIVE_FILE = os.path.join(SERVER_STATE_DIR, "alliance_archive.json")
ROTATION_STATE_FILE = os.path.join(SERVER_STATE_DIR, "rotation_state.json")
LEGACY_ROTATION_STATE_FILE = os.path.join(SERVER_STATE_DIR, "store_local.json")
SERVER_STATE_FILE = os.path.join(SERVER_STATE_DIR, "server_state.json")

# ----------------------------------------------------------------------
# Feature-specific configuration
# ----------------------------------------------------------------------
ALLIANCE_BOT_POWER_MODIFIER = float(os.environ.get("LEGENDS_ALLIANCE_BOT_POWER_MODIFIER", "1.0"))
ALLIANCE_UNLOCK_LEVEL = 10

app = Flask(__name__)

# Private supervisor shutdown hook. The server binds to loopback only, and the
# random per-launch token prevents ordinary local requests from stopping it.
_SUPERVISOR_TOKEN = os.environ.get("LEGENDS_SUPERVISOR_TOKEN", "")



# ----------------------------------------------------------------------
# Authenticated supervisor shutdown endpoint
# ----------------------------------------------------------------------
@app.route("/__preservation_shutdown", methods=["POST"])
def _supervisor_shutdown():
    supplied = request.headers.get("X-Preservation-Token", "")
    if not _SUPERVISOR_TOKEN or not hmac.compare_digest(supplied, _SUPERVISOR_TOKEN):
        return "", 404

    def interrupt_server():
        signal.raise_signal(signal.SIGINT)

    threading.Timer(0.25, interrupt_server).start()
    return {"status": "shutting_down"}, 202



# ----------------------------------------------------------------------
# Original Steam AssetBundle delivery
# ----------------------------------------------------------------------
# Original Steam AssetBundles are served byte-for-byte without modification.

BUNDLE_URL_PREFIX = "/bundles/steam-stable1/v64"
BUNDLE_PLATFORM_PREFIX = BUNDLE_URL_PREFIX + "/Windows/WindowsRed"


def _bundle_request_log(response):
    """Log every request under the AssetBundle URL, including misses."""
    if request.path.startswith(BUNDLE_URL_PREFIX):
        message = (
            "[BUNDLE HTTP] {} {} from {} -> {} ({} bytes)".format(
                request.method,
                request.full_path.rstrip("?"),
                request.remote_addr or "unknown",
                response.status_code,
                response.calculate_content_length() or 0,
            )
        )
        print(message)
        try:
            _append_transaction_log(message)
        except Exception as exc:
            print("[BUNDLE HTTP] Could not write transaction log: {}".format(exc))
    return response


app.after_request(_bundle_request_log)


def _original_bundle_directory():
    """Resolve the installed WindowsRed directory from the configured game paths."""
    configured_manifest = os.environ.get("LEGENDS_MANIFEST_PATH")
    if configured_manifest:
        manifest_path = os.path.expandvars(os.path.expanduser(configured_manifest))
        return os.path.dirname(manifest_path)

    configured_bindata = os.environ.get("LEGENDS_BINDATA_PATH")
    if not configured_bindata:
        raise RuntimeError(
            "LEGENDS_BINDATA_PATH is not set and LEGENDS_MANIFEST_PATH was not supplied"
        )

    bindata_path = os.path.expandvars(os.path.expanduser(configured_bindata))
    if os.path.isdir(bindata_path):
        return bindata_path
    return os.path.dirname(bindata_path)


def _load_original_manifest():
    """Read the installed WindowsRed manifest bundle without modifying it."""
    configured = os.environ.get("LEGENDS_MANIFEST_PATH")
    if configured:
        manifest_path = os.path.expandvars(os.path.expanduser(configured))
    else:
        manifest_path = os.path.join(_original_bundle_directory(), "WindowsRed")

    try:
        with open(manifest_path, "rb") as manifest_file:
            data = manifest_file.read()
    except OSError as exc:
        raise FileNotFoundError(
            "Could not read the original WindowsRed manifest at {!r}: {}".format(
                manifest_path, exc
            )
        ) from exc

    print(
        "[BUNDLE] Read original WindowsRed manifest ({} bytes) from {}".format(
            len(data), manifest_path
        )
    )
    return data


@app.route(BUNDLE_PLATFORM_PREFIX + "/WindowsRed", methods=["GET"])
def serve_original_assetbundle_manifest():
    try:
        manifest_bytes = _load_original_manifest()
    except Exception as exc:
        print(
            "[BUNDLE] Could not read original manifest: {}: {}".format(
                type(exc).__name__, exc
            )
        )
        return Response(
            "The original AssetBundle manifest could not be read. "
            "See the preservation server log for details.",
            status=500,
            content_type="text/plain; charset=utf-8",
        )

    return Response(
        manifest_bytes,
        status=200,
        content_type="application/octet-stream",
        headers={"Cache-Control": "no-cache"},
    )


def _original_assetbundle_path(bundle_name):
    """Resolve an installed WindowsRed bundle without modifying the source file."""
    allowed_bundles = {
        "bindata",
        "localization",
        "windowsredsizes",
        "windowsredcatalogue",
        "utilities",
        "character_offset_data",
        "audioclips",
    }
    if bundle_name not in allowed_bundles:
        raise ValueError("Unsupported original AssetBundle: {!r}".format(bundle_name))

    return os.path.join(_original_bundle_directory(), bundle_name)


def _load_original_assetbundle(bundle_name):
    """Read one of the whitelisted original WindowsRed bundles."""
    bundle_path = _original_assetbundle_path(bundle_name)
    try:
        with open(bundle_path, "rb") as bundle_file:
            data = bundle_file.read()
    except OSError as exc:
        raise FileNotFoundError(
            "Could not read original AssetBundle {!r} at {!r}: {}".format(
                bundle_name, bundle_path, exc
            )
        ) from exc

    print(
        "[BUNDLE] Read original {} ({} bytes) from {}".format(
            bundle_name, len(data), bundle_path
        )
    )
    return data


@app.route(BUNDLE_PLATFORM_PREFIX + "/bindata", methods=["GET"])
@app.route(BUNDLE_PLATFORM_PREFIX + "/localization", methods=["GET"])
@app.route(BUNDLE_URL_PREFIX, methods=["GET"])
@app.route(BUNDLE_URL_PREFIX + "/", methods=["GET"])
@app.route(BUNDLE_PLATFORM_PREFIX + "/windowsredsizes", methods=["GET"])
@app.route(BUNDLE_PLATFORM_PREFIX + "/windowsredcatalogue", methods=["GET"])
@app.route(BUNDLE_PLATFORM_PREFIX + "/utilities", methods=["GET"])
@app.route(BUNDLE_PLATFORM_PREFIX + "/character_offset_data", methods=["GET"])
@app.route(BUNDLE_PLATFORM_PREFIX + "/audioclips", methods=["GET"])
def serve_original_assetbundle_files():
    # The manifest's root URL is an alias for the bindata bundle.
    if request.path in {BUNDLE_URL_PREFIX, BUNDLE_URL_PREFIX + "/"}:
        bundle_name = "bindata"
    else:
        bundle_name = request.path.rsplit("/", 1)[-1]
    try:
        bundle_bytes = _load_original_assetbundle(bundle_name)
    except Exception as exc:
        print(
            "[BUNDLE] Could not read original {}: {}: {}".format(
                bundle_name, type(exc).__name__, exc
            )
        )
        return Response(
            "The original AssetBundle could not be read. "
            "See the preservation server log for details.",
            status=500,
            content_type="text/plain; charset=utf-8",
        )

    return Response(
        bundle_bytes,
        status=200,
        content_type="application/octet-stream",
        headers={"Cache-Control": "no-cache"},
    )



# ----------------------------------------------------------------------
# Transaction logging and shared server lifecycle state
# ----------------------------------------------------------------------
# Serialise local JSON saves. The game can issue overlapping save requests,
# and Windows will reject os.replace() if another request is using the same
# temporary file at the same time.
SAVE_LOCK = threading.Lock()
LOG_LOCK = threading.Lock()
ACTIVITY_LOCK = threading.Lock()
LAST_ACTIVITY_WRITE_TS = 0
TRANSACTION_LOG_FILE = os.path.join(LOG_DIR, "server_transactions.log")


def _append_transaction_log(message):
    """Append one timestamped line to the persistent server transaction log."""
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    line = f"[{timestamp}] {message}"
    with LOG_LOCK:
        with open(TRANSACTION_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")

SYNTHETIC_PVP_LOG_FILE = os.path.join(LOG_DIR, "pvp_synthetic_battles.log")
SYNTHETIC_PVP_LOG_SEPARATOR = "-" * 60
SYNTHETIC_PVP_LOG_COUNT = None


def _append_synthetic_pvp_battle_log(result, medal_change):
    """Append one human-readable synthetic PvP battle record."""
    global SYNTHETIC_PVP_LOG_COUNT
    attacker = result["attacker"]
    defender = result["defender"]
    attacker_name = str(attacker.get("username") or attacker.get("userid") or "Unknown")
    defender_name = str(defender.get("username") or defender.get("userid") or "Unknown")
    attacker_name = attacker_name[:26]
    defender_name = defender_name[:26]

    attacker_level = max(0, int(attacker.get("level", 0) or 0))
    defender_level = max(0, int(defender.get("level", 0) or 0))
    attacker_medal = max(0, int(attacker.get("medal", 0) or 0))
    defender_medal = max(0, int(defender.get("medal", 0) or 0))
    attacker_season_points = max(
        0, int(result.get("attacker_season_points_after", attacker.get("season_points", 0)) or 0)
    )
    defender_season_points = max(
        0, int(result.get("defender_season_points_at_battle", defender.get("season_points", 0)) or 0)
    )
    season_points_change = int(result.get("attacker_season_points_awarded", 0) or 0)
    outcome = "VICTORY" if result.get("attacker_won") else "DEFEAT"

    attacker_line = (
        f"{attacker_name:<26} Level: {attacker_level:>2}   "
        f"Medals: {attacker_medal:>5} ({medal_change:+d})   "
        f"Season Points: {attacker_season_points:>5} ({season_points_change:+d})"
    )
    defender_line = (
        f"{defender_name:<26} Level: {defender_level:>2}   "
        f"Medals: {defender_medal:>5}         "
        f"Season Points: {defender_season_points:>5}"
    )

    with LOG_LOCK:
        if SYNTHETIC_PVP_LOG_COUNT is None:
            SYNTHETIC_PVP_LOG_COUNT = 0
            if os.path.exists(SYNTHETIC_PVP_LOG_FILE):
                with open(SYNTHETIC_PVP_LOG_FILE, "r", encoding="utf-8") as existing_log:
                    SYNTHETIC_PVP_LOG_COUNT = sum(
                        1 for line in existing_log
                        if line.startswith("[SYNTHETIC PVP] BATTLE ")
                    )
        SYNTHETIC_PVP_LOG_COUNT += 1
        battle_number = SYNTHETIC_PVP_LOG_COUNT
        timestamp = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        with open(SYNTHETIC_PVP_LOG_FILE, "a", encoding="utf-8") as log_file:
            log_file.write(
                f"[{timestamp}]\n"
                f"[SYNTHETIC PVP] BATTLE {battle_number:03d}\n"
                f"{outcome}\n"
                f"{attacker_line}\n"
                f"{defender_line}\n"
                f"{SYNTHETIC_PVP_LOG_SEPARATOR}\n"
            )


def _log_server_startup_banner():
    _append_transaction_log("=" * 70)
    _append_transaction_log("Legends Preservation Server")
    _append_transaction_log("=" * 70)
    _append_transaction_log("")
    _append_transaction_log("Persistent server log:")
    _append_transaction_log(f"  {TRANSACTION_LOG_FILE}")
    _append_transaction_log("Account file:")
    _append_transaction_log(f"  {ACCOUNT_FILE}")
    _append_transaction_log(f"PvP bot roster:")
    _append_transaction_log(f"  {PVP_BOT_ROSTER_FILE}")



def _record_client_activity(now_ts=None):
    """Persist game-client activity at most once every five minutes."""
    global LAST_ACTIVITY_WRITE_TS
    if now_ts is None:
        now_ts = int(time.time())
    now_ts = int(now_ts)
    with ACTIVITY_LOCK:
        if LAST_ACTIVITY_WRITE_TS and now_ts - LAST_ACTIVITY_WRITE_TS < 300:
            return False
        state = _load_server_state()
        previous = int(state.get("last_client_activity_ts", 0) or 0)
        if now_ts - previous >= 300:
            state["last_client_activity_ts"] = now_ts
            _save_server_state(state)
        LAST_ACTIVITY_WRITE_TS = now_ts
        return True


def _load_server_state():
    if not os.path.exists(SERVER_STATE_FILE):
        return {}
    try:
        with open(SERVER_STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError, TypeError):
        print("Warning: server_state.json could not be read; rebuilding lifecycle state.")
        return {}


def _save_server_state(state):
    with SAVE_LOCK:
        temp_file = SERVER_STATE_FILE + ".tmp"
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(temp_file, SERVER_STATE_FILE)


def _record_server_startup():
    now = int(time.time())
    state = _load_server_state()
    previous_shutdown = state.get("last_server_shutdown_ts")
    state["last_server_startup_ts"] = now
    _save_server_state(state)
    print(f"Server startup timestamp: {now}")
    _append_transaction_log(f"Server startup timestamp: {now}")
    if previous_shutdown is None:
        print("Previous server shutdown timestamp: none (first lifecycle record)")
    else:
        offline = max(0, now - int(previous_shutdown))
        print(f"Previous server shutdown timestamp: {int(previous_shutdown)}")
        _append_transaction_log(f"Previous server shutdown timestamp: {int(previous_shutdown)}")
        print(f"Offline interval: {offline} seconds")
        _append_transaction_log(f"Offline interval: {offline} seconds")
    return state, now, previous_shutdown


def _record_server_shutdown():
    now = int(time.time())
    state = _load_server_state()
    state["last_server_shutdown_ts"] = now
    _save_server_state(state)
    print(f"Server shutdown timestamp: {now}")
    _append_transaction_log(f"Server shutdown timestamp: {now}")


def _record_account_save():
    now = int(time.time())
    state = _load_server_state()
    state["last_account_save_ts"] = now
    _save_server_state(state)
    print(f"Last account save timestamp: {now}")


_ACCOUNT_SERVICE = AccountService(
    account_file=ACCOUNT_FILE,
    user_data_file=USER_DATA_FILE,
    save_lock=SAVE_LOCK,
    record_account_save=_record_account_save,
    append_transaction_log=_append_transaction_log,
)



# ----------------------------------------------------------------------
# Startup preservation-account validation and initialisation
# ----------------------------------------------------------------------
def _confirm_initial_account_start():
    """Confirm first-time preservation setup for a new or returning game player."""
    approved_mode = os.environ.get("LEGENDS_INITIAL_ACCOUNT_APPROVED", "").strip().lower()
    if approved_mode in {"new_player", "returning_game_player"}:
        description = (
            "new game player" if approved_mode == "new_player"
            else "returning game player installing the preservation server for the first time"
        )
        print(f"Initial preservation-account setup approved for a {description}.")
        _append_transaction_log(
            f"STARTUP initial preservation-account setup approved: {approved_mode}"
        )
        return True

    print()
    print("NO PRESERVATION-SERVER ACCOUNT FOUND")
    print(f"Expected save file: {ACCOUNT_FILE}")
    print()
    print("Is this a brand-new Star Trek Legends player? y / n")
    print("(No means an existing game player installing the preservation server for the first time.)")

    while True:
        try:
            answer = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = "n"
            print()

        if answer in {"y", "yes"}:
            _append_transaction_log(
                "STARTUP initial preservation-account setup approved: new_player"
            )
            return True

        if answer in {"n", "no", ""}:
            _append_transaction_log(
                "STARTUP initial preservation-account setup approved: returning_game_player"
            )
            return True

        print("Please answer y or n.")


def _prepare_startup_save_mode():
    """Validate an existing preservation save or approve first-time initialisation."""
    if os.path.exists(ACCOUNT_FILE):
        _ACCOUNT_SERVICE.validate_existing_account_file()
        print(f"Existing save game detected: {ACCOUNT_FILE}")
        _append_transaction_log(f"STARTUP existing save detected: {ACCOUNT_FILE}")
        return True

    return _confirm_initial_account_start()


# ----------------------------------------------------------------------
# Response helpers
# ----------------------------------------------------------------------

def success_response(cmd, payload):
    return {
        "cmd": cmd,
        "payload": payload,
        "errorcode": 0,
        "error": None,
        "dbg": None,
    }


def error_response(cmd, errorcode, message):
    return {
        "cmd": cmd,
        "payload": {},
        "errorcode": errorcode,
        "error": message,
        "dbg": None,
    }


# ----------------------------------------------------------------------
# Command handlers
# ----------------------------------------------------------------------

def handle_get_time():
    """
    server.get_time
    """

    ts = (
        SERVER_TIME_OVERRIDE
        if SERVER_TIME_OVERRIDE is not None
        else int(time.time())
    )

    return {
        "server_info": {
            "ts": int(ts)
        }
    }



# ----------------------------------------------------------------------
# Shared PvP state compatibility wrappers
# ----------------------------------------------------------------------
def load_pvp_state():
    """Compatibility entry point for the PvP service state loader."""
    return _PVP_SERVICE.load_state()


def _save_pvp_bot_roster():
    """Compatibility entry point for PvP-owned roster persistence."""
    return _PVP_SERVICE.save_bot_roster()


def save_pvp_state(state):
    """Compatibility entry point for the PvP service state saver."""
    return _PVP_SERVICE.save_state(state)


def get_pvp_object(state):
    return _PVP_SERVICE.get_pvp_object(state)



# ----------------------------------------------------------------------
# Native game-data services
# ----------------------------------------------------------------------
# Bot generation and Alliance store rotation read the installed Unity
# AssetBundle in memory through the shared BindataDecoder instance.

_BOT_GENERATOR = None
_BOT_GENERATOR_LOCK = threading.Lock()
_BINDATA_DECODER = None
_BINDATA_DECODER_LOCK = threading.Lock()


def _get_bindata_decoder():
    """Return the process-wide decoder shared by store and bot data loaders."""
    global _BINDATA_DECODER
    if _BINDATA_DECODER is None:
        with _BINDATA_DECODER_LOCK:
            if _BINDATA_DECODER is None:
                from bindata_decoder import decoder_from_environment
                _BINDATA_DECODER = decoder_from_environment()
                print("Unity AssetBundle decoder loaded.")
    return _BINDATA_DECODER


_STORE_SERVICE = StoreService(
    decoder_provider=_get_bindata_decoder,
    state_file=ROTATION_STATE_FILE,
    legacy_state_file=LEGACY_ROTATION_STATE_FILE,
    timestamp_provider=lambda: int(
        SERVER_TIME_OVERRIDE
        if SERVER_TIME_OVERRIDE is not None
        else time.time()
    ),
)


def _get_bot_generator():
    """Return the process-wide in-memory bindata-backed bot generator."""
    global _BOT_GENERATOR
    if _BOT_GENERATOR is None:
        with _BOT_GENERATOR_LOCK:
            if _BOT_GENERATOR is None:
                from bot_generator import BotGenerator
                _BOT_GENERATOR = BotGenerator(decoder=_get_bindata_decoder())
                print("Bot generator loaded from the local Unity AssetBundle.")
    return _BOT_GENERATOR


def _record_bot_generation(generator, bot, mode):
    """Log concise diagnostics for a bot that was actually generated."""
    info = dict(getattr(generator, "last_generation_info", {}) or {})
    teamcomp = info.get("teamcomp") or {}
    event = {
        "event": "BOT_GENERATED",
        "mode": str(mode),
        "bot_userid": bot.get("userid"),
        "bot_username": bot.get("username"),
        "player_level": info.get("player_level"),
        "teamcomp_id": teamcomp.get("botTeamId"),
        "teamcomp_player_level": teamcomp.get("playerLevel"),
        "character_level": teamcomp.get("characterLevel"),
        "rank": teamcomp.get("rank"),
        "gear_level": teamcomp.get("gearLevel"),
        "particle_level": teamcomp.get("particleLevel"),
        "team_power": bot.get("team_power"),
    }
    for key in (
        "power_modifier", "effective_teamcomp_player_level",
    ):
        if key in info:
            event[key] = info[key]

    message = "BOT_GENERATED " + json.dumps(event, sort_keys=True, separators=(",", ":"))
    print(message)
    _append_transaction_log(message)


def _generate_bindata_bot(bot_number=1, power_modifier=None, player_level=None):
    """Generate a PvP bot using its assigned synthetic level, never the human level."""
    if power_modifier is None:
        power_modifier = PVP_BOT_POWER_MODIFIER
    if not isinstance(player_level, (int, float)) or isinstance(player_level, bool):
        raise ValueError("A bot-specific player_level is required for PvP generation.")
    player_level = max(8, min(99, int(player_level)))
    generator = _get_bot_generator()
    with _BOT_GENERATOR_LOCK:
        bot = generator.generate_pvp_bot(bot_number=int(bot_number), player_level=player_level, power_modifier=float(power_modifier))
        _record_bot_generation(generator, bot, "pvp")
        return bot


def generate_local_bot(bot_number=1, power_modifier=None, player_level=None):
    """Generate a PvP opponent using its own league-assigned player level."""
    return _generate_bindata_bot(bot_number, power_modifier, player_level)


# ----------------------------------------------------------------------
# Player identity and PvP profile helpers
# ----------------------------------------------------------------------
def _get_player_pvp_medal(pvp):
    """Return the player's normal PvP Medal from dedicated PvP state."""
    value = pvp.get("medal")
    if isinstance(value, (int, float)):
        return max(0, int(value))

    defense = pvp.get("defense_snapshot")
    items = defense.get("items", {}) if isinstance(defense, dict) else {}
    value = items.get("Medal") if isinstance(items, dict) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return max(0, int(value))
    return 0


def _set_player_pvp_medal(pvp, medal):
    """Persist normal PvP Medal only in dedicated PvP state."""
    medal = max(0, int(medal))
    pvp["medal"] = medal
    return medal


def _get_player_season_score(state):
    """Return the player's current season score (API field: medal)."""
    updated = state.setdefault("updated", {})
    user_season = updated.get("pvp_season_user")
    if isinstance(user_season, dict) and isinstance(user_season.get("medal"), (int, float)):
        return max(0, int(user_season["medal"]))

    # Season Points are owned by dedicated PvP state.
    pvp = get_pvp_object(state)
    value = pvp.get("season_medal")
    if isinstance(value, (int, float)):
        return max(0, int(value))

    return 0


def _set_player_season_score(state, score):
    """Persist season score in dedicated PvP season state only."""
    score = max(0, int(score))
    updated = state.setdefault("updated", {})
    user_season = updated.setdefault("pvp_season_user", {})
    user_season["medal"] = score

    get_pvp_object(state)["season_medal"] = score
    return score


def _remember_pvp_identity(pvp, request_json):
    """Remember the real player's identity for synthetic leaderboard entries."""
    if request_json:
        userid = request_json.get("userid") or pvp.get("local_player_userid") or "local-player-1"
        username = request_json.get("gameplayerid") or pvp.get("local_player_username") or "Local Player"
    else:
        userid = pvp.get("local_player_userid") or "local-player-1"
        username = pvp.get("local_player_username") or "Local Player"

    pvp["local_player_userid"] = str(userid)
    pvp["local_player_username"] = str(username)
    return str(userid), str(username)


def _player_level_for_pvp(user=None):
    """Return the latest known player level, or None until one is available."""
    if user is None:
        user = _ACCOUNT_SERVICE.load_player_data()
    player = user.get("player") if isinstance(user, dict) else None
    value = player.get("level") if isinstance(player, dict) else None
    return _ACCOUNT_SERVICE._valid_player_level(value)


def _next_pvp_bot_number(pvp):
    """Compatibility entry point for PvP bot identity sequencing."""
    return _PVP_SERVICE.next_bot_number(pvp)


# ----------------------------------------------------------------------
# Persistent local PvP bot names
# ----------------------------------------------------------------------
# 20 language groups x 10 male + 10 female first names + 10 surnames.
# Names are deliberately kept inside their language group so a generated
# name never mixes unrelated naming pools. The game may fall back or show
# missing glyphs for scripts not present in its active Unity font.
PVP_BOT_NAME_POOLS = {
    'en': {
        'male': ['Aaron', 'Adrian', 'Alistair', 'Caleb', 'Callum', 'Declan', 'Edward', 'Elliot', 'Finley', 'Frederick'],
        'female': ['Abigail', 'Amelia', 'Alice', 'Chloe', 'Clara', 'Eleanor', 'Eliza', 'Florence', 'Grace', 'Isabelle'],
        'last': ['Anderson', 'Bailey', 'Bennett', 'Bishop', 'Brooks', 'Carter', 'Collins', 'Dawson', 'Foster', 'Hughes'],
    },
    'es': {
        'male': ['Alejandro', 'Alvaro', 'Bruno', 'Carlos', 'Diego', 'Esteban', 'Felipe', 'Gabriel', 'Hector', 'Javier'],
        'female': ['Adriana', 'Beatriz', 'Camila', 'Carmen', 'Elena', 'Ines', 'Lucia', 'Marina', 'Noelia', 'Valeria'],
        'last': ['Alonso', 'Castillo', 'Cortes', 'Delgado', 'Dominguez', 'Fernandez', 'Gimenez', 'Molina', 'Navarro', 'Vega'],
    },
    'fr': {
        'male': ['Adrien', 'Antoine', 'Bastien', 'Corentin', 'Etienne', 'Florian', 'Gaspard', 'Hugo', 'Julien', 'Lucien'],
        'female': ['Amelie', 'Audrey', 'Celine', 'Colette', 'Elodie', 'Emilie', 'Juliette', 'Leonie', 'Manon', 'Sophie'],
        'last': ['Bernard', 'Blanchard', 'Chevalier', 'Fontaine', 'Garnier', 'Marchand', 'Moreau', 'Perrot', 'Renaud', 'Simon'],
    },
    'de': {
        'male': ['Adrian', 'Anton', 'Bastian', 'Emil', 'Fabian', 'Felix', 'Hannes', 'Jonas', 'Konrad', 'Leon'],
        'female': ['Anna', 'Clara', 'Elise', 'Frieda', 'Hanna', 'Helena', 'Johanna', 'Lena', 'Luisa', 'Marlene'],
        'last': ['Bauer', 'Becker', 'Fischer', 'Hartmann', 'Kaiser', 'Keller', 'Krause', 'Neumann', 'Schmidt', 'Vogel'],
    },
    'it': {
        'male': ['Alessio', 'Andrea', 'Carlo', 'Davide', 'Edoardo', 'Enrico', 'Fabio', 'Lorenzo', 'Marco', 'Matteo'],
        'female': ['Alessia', 'Chiara', 'Elena', 'Francesca', 'Giulia', 'Martina', 'Serena', 'Silvia', 'Valentina', 'Veronica'],
        'last': ['Bianchi', 'Conti', 'DeLuca', 'Esposito', 'Ferrari', 'Marino', 'Moretti', 'Ricci', 'Rinaldi', 'Rossi'],
    },
    'pt': {
        'male': ['Afonso', 'Andre', 'Bruno', 'Diogo', 'Henrique', 'Joao', 'Manuel', 'Pedro', 'Rafael', 'Tiago'],
        'female': ['Beatriz', 'Carolina', 'Clara', 'Ines', 'Joana', 'Leonor', 'Mafalda', 'Mariana', 'Raquel', 'Teresa'],
        'last': ['Almeida', 'Barbosa', 'Carvalho', 'Coelho', 'Costa', 'Martins', 'Monteiro', 'Oliveira', 'Pereira', 'Sousa'],
    },
    'sv': {
        'male': ['Albin', 'Axel', 'Bjorn', 'Carl', 'Elias', 'Gustav', 'Hugo', 'Ludvig', 'Markus', 'Oskar'],
        'female': ['Agnes', 'Alva', 'Elsa', 'Elvira', 'Freja', 'Linnea', 'Maj', 'Selma', 'Sigrid', 'Vera'],
        'last': ['Andersson', 'Berg', 'Hedlund', 'Lind', 'Lund', 'Nilsson', 'Nordstrom', 'Sjostrom', 'Sundberg', 'Wahlberg'],
    },
    'no': {
        'male': ['Anders', 'Bendik', 'Eirik', 'Hakon', 'Joakim', 'Kristian', 'Magnus', 'Olav', 'Sindre', 'Torsten'],
        'female': ['Astrid', 'Elin', 'Ingrid', 'Karina', 'Kristine', 'Liv', 'Marit', 'Silje', 'Thea', 'Vilde'],
        'last': ['Bakke', 'Dahl', 'Hagen', 'Hansen', 'Johansen', 'Larsen', 'Nilsen', 'Solberg', 'Strand', 'Thorsen'],
    },
    'pl': {
        'male': ['Adam', 'Bartek', 'Cezary', 'Dawid', 'Kacper', 'Kamil', 'Marcin', 'Mateusz', 'Piotr', 'Szymon'],
        'female': ['Agnieszka', 'Aneta', 'Emilia', 'Karolina', 'Kinga', 'Magdalena', 'Natalia', 'Oliwia', 'Weronika', 'Zuzanna'],
        'last': ['Dabrowski', 'Kaczmarek', 'Kowalczyk', 'Kowalski', 'Mazur', 'Nowak', 'Piotrowski', 'Sikora', 'Wisniewski', 'Zielinski'],
    },
    'cs': {
        'male': ['Adam', 'Jakub', 'Jan', 'Filip', 'Matyas', 'Ondrej', 'Patrik', 'Radek', 'Tomas', 'Vojtech'],
        'female': ['Adela', 'Barbora', 'Eliska', 'Karolina', 'Kristyna', 'Lucie', 'Marketa', 'Nikola', 'Petra', 'Tereza'],
        'last': ['Cerny', 'Dvorak', 'Horak', 'Jelinek', 'Kolar', 'Krejci', 'Novak', 'Prochazka', 'Urban', 'Vesely'],
    },
    'tr': {
        'male': ['Ahmet', 'Arda', 'Berk', 'Can', 'Emir', 'Kerem', 'Mert', 'Onur', 'Selim', 'Tolga'],
        'female': ['Asli', 'Bahar', 'Defne', 'Ece', 'Elif', 'Esra', 'Melis', 'Nazli', 'Selin', 'Zeynep'],
        'last': ['Aydin', 'Celik', 'Demir', 'Kaya', 'Kilic', 'Ozdemir', 'Sahin', 'Simsek', 'Tas', 'Yildiz'],
    },
    'el': {
        'male': ['Αλέξανδρος', 'Ανδρέας', 'Χρήστος', 'Δημήτρης', 'Ευάγγελος', 'Γιώργος', 'Κωνσταντίνος', 'Παναγιώτης', 'Πέτρος', 'Σταύρος'],
        'female': ['Αγάπη', 'Άννα', 'Δάφνη', 'Ειρήνη', 'Κατερίνα', 'Μελίνα', 'Νίκη', 'Σοφία', 'Βασιλική', 'Ζωή'],
        'last': ['Αντωνίου', 'Γεωργίου', 'Ιωαννίδης', 'Καραγιάννης', 'Κωνσταντίνου', 'Νικολαΐδης', 'Παπαδάκης', 'Παπαδόπουλος', 'Σταυρίδης', 'Βλάχος'],
    },
    'ru': {
        'male': ['Алексей', 'Антон', 'Артём', 'Даниил', 'Денис', 'Кирилл', 'Максим', 'Николай', 'Павел', 'Сергей'],
        'female': ['Алина', 'Анастасия', 'Дарья', 'Елена', 'Ирина', 'Ксения', 'Марина', 'Наталья', 'Полина', 'Вероника'],
        'last': ['Антонов', 'Белов', 'Фёдоров', 'Иванов', 'Кузнецов', 'Морозов', 'Петров', 'Смирнов', 'Соколов', 'Волков'],
    },
    'ar': {
        'male': ['عادل', 'أمير', 'أنس', 'فارس', 'هادي', 'حمزة', 'خالد', 'نبيل', 'عمر', 'سمير'],
        'female': ['عائشة', 'أمل', 'داليا', 'هناء', 'ليلى', 'مريم', 'نادية', 'رانيا', 'سلمى', 'ياسمين'],
        'last': ['عباس', 'فاروق', 'حداد', 'حكيم', 'حسن', 'إبراهيم', 'خليل', 'منصور', 'نجار', 'صالح'],
    },
    'fa': {
        'male': ['آرش', 'آرمان', 'بابک', 'داریوش', 'فرهاد', 'حامد', 'کاوه', 'نوید', 'پیام', 'شایان'],
        'female': ['آیدا', 'آناهیتا', 'آزاده', 'دریا', 'لیلا', 'مهسا', 'نازنین', 'پریسا', 'رویا', 'شیرین'],
        'last': ['احمدی', 'آذری', 'فرهادی', 'حسینی', 'جعفری', 'کریمی', 'مرادی', 'رحیمی', 'رضایی', 'شیرازی'],
    },
    'vi': {
        'male': ['An', 'Binh', 'Duc', 'Hieu', 'Khai', 'Khoa', 'Long', 'Minh', 'Quang', 'Tuan'],
        'female': ['Anh', 'Chi', 'Ha', 'Huong', 'Linh', 'Mai', 'Ngoc', 'Phuong', 'Thao', 'Trang'],
        'last': ['Bui', 'Do', 'Hoang', 'Huynh', 'Le', 'Nguyen', 'Pham', 'Phan', 'Tran', 'Vo'],
    },
    'ko': {
        'male': ['민준', '서준', '도윤', '시우', '지후', '현우', '준서', '건우', '우진', '지훈'],
        'female': ['서연', '지우', '하윤', '서현', '민서', '수빈', '예은', '유나', '채원', '다은'],
        'last': ['김', '이', '박', '최', '정', '강', '조', '윤', '장', '임'],
    },
    'ja': {
        'male': ['はると', 'れん', 'そうた', 'ゆうと', 'かいと', 'りく', 'だいき', 'なおき', 'しょうた', 'とうま'],
        'female': ['あおい', 'ゆい', 'さくら', 'ひな', 'みお', 'あかり', 'めい', 'りん', 'ななみ', 'こはる'],
        'last': ['森', '鈴木', '高橋', '田中', '渡辺', '伊藤', '山本', '中村', '小林', '加藤'],
    },
    'zh': {
        'male': ['Wei', 'Hao', 'Jun', 'Lei', 'Ming', 'Bo', 'Chen', 'Jie', 'Tao', 'Yu'],
        'female': ['Mei', 'Li', 'Lin', 'Yan', 'Xia', 'Jing', 'Ning', 'Qiao', 'Shan', 'Yue'],
        'last': ['王', '李', '张', '刘', '陈', '杨', '黄', '赵', '吴', '周'],
    },
}

PVP_BOT_NAME_LANGS = tuple(PVP_BOT_NAME_POOLS.keys())

def _next_human_bot_name(state, used_key, registry_key=None):
    """Assign a persistent, unique human-style name from the shared pool."""
    if registry_key:
        state.setdefault(registry_key, {})
    used = set(str(x) for x in state.setdefault(used_key, []))
    import random
    rng = random.SystemRandom()
    languages = list(PVP_BOT_NAME_LANGS)
    rng.shuffle(languages)
    for lang in languages:
        pool = PVP_BOT_NAME_POOLS[lang]
        first_gender = [("male", x) for x in pool["male"]] + [("female", x) for x in pool["female"]]
        rng.shuffle(first_gender)
        surnames = list(pool["last"])
        rng.shuffle(surnames)
        for gender, first in first_gender:
            for last in surnames:
                name = f"{first} {last}"
                if name not in used:
                    used.add(name)
                    state[used_key] = sorted(used)
                    return name, gender, lang
    raise ValueError("Human bot name pool exhausted")

# PvP names use ASCII gamer-tag styles rather than relying solely on the
# finite first-name/surname combinations. Existing saved names are retained;
# new names are checked case-insensitively against both the used-name list and
# the registry so a 3,000-entry roster cannot exhaust the original name pool.
PVP_GAMER_TAG_GIVEN_NAMES = (
    "Jason", "Steve", "John", "Alex", "Sam", "Chris", "Jordan", "Taylor",
    "Morgan", "Jamie", "Riley", "Drew", "Casey", "Avery", "Blake", "Cameron",
    "Dylan", "Ethan", "Liam", "Noah", "Oliver", "Mason", "Logan", "Aiden",
    "Ryan", "Nathan", "Luke", "Jack", "Emma", "Olivia", "Mia", "Chloe",
    "Sophie", "Zoe", "Luna", "Nova", "Raven", "Jax", "Kai", "Zane", "Max",
    "Leo", "Finn", "Aria", "Ivy", "Skye", "Jade", "Ash", "Quinn", "Kira",
)
PVP_GAMER_TAG_HANDLE_WORDS = (
    "PixelPilot", "NightOwl", "FrostByte", "ShadowRunner", "SilentEcho",
    "CloudNine", "RetroGamer", "PixelPanda", "TurboTurtle", "LuckyLlama",
    "MellowFellow", "SideQuest", "LevelHead", "Midnight", "SunnySide",
    "QuickSilver", "BlueMonday", "HappyCamper", "ChillFactor",
)
PVP_GAMER_TAG_PREFIXES = (
    "The", "Real", "Its", "iAm", "Mr", "Dr", "OG", "Captain", "Sir",
)
PVP_GAMER_TAG_SUFFIXES = (
    "X", "Xx", "TV", "YT", "Plays", "Gaming", "HD", "GG", "77", "99",
)
PVP_GAMER_TAG_NUMBERS = (
    "7", "13", "21", "42", "77", "88", "99", "123", "1990", "1992",
    "1995", "1998", "2000", "2001", "2004", "2005", "2007", "2010",
)
PVP_GAMER_TAG_NAME_LANGS = tuple(
    lang for lang, pool in PVP_BOT_NAME_POOLS.items()
    if all(
        str(name).isascii()
        for group in (pool["male"], pool["female"], pool["last"])
        for name in group
    )
)


def _next_pvp_bot_name(pvp):
    """Assign a persistent, unique ASCII gamer tag to a PvP bot."""
    import random

    if not isinstance(pvp, dict):
        raise TypeError("PvP name generation requires a state dictionary.")

    rng = random.SystemRandom()
    used_values = pvp.setdefault("pvp_bot_used_names", [])
    if not isinstance(used_values, list):
        used_values = []
    used = {str(value).casefold() for value in used_values}
    registry = pvp.setdefault("pvp_bot_name_registry", {})
    if not isinstance(registry, dict):
        registry = {}
        pvp["pvp_bot_name_registry"] = registry
    used.update(str(value).casefold() for value in registry.keys())

    leet_table = str.maketrans({
        "a": "4", "e": "3", "i": "1", "o": "0", "s": "5", "t": "7",
        "A": "4", "E": "3", "I": "1", "O": "0", "S": "5", "T": "7",
    })

    for _ in range(12000):
        language = rng.choice(PVP_GAMER_TAG_NAME_LANGS)
        pool = PVP_BOT_NAME_POOLS[language]
        gender = rng.choice(("male", "female"))
        first = rng.choice(pool[gender])
        last = rng.choice(pool["last"])
        gamer_name = rng.choice(PVP_GAMER_TAG_GIVEN_NAMES)
        handle_word = rng.choice(PVP_GAMER_TAG_HANDLE_WORDS)
        number = rng.choice(PVP_GAMER_TAG_NUMBERS)
        suffix = rng.choice(PVP_GAMER_TAG_SUFFIXES)
        prefix = rng.choice(PVP_GAMER_TAG_PREFIXES)

        style = rng.randrange(10)
        if style == 0:
            candidate = first + last
        elif style == 1:
            candidate = gamer_name + number
            language, gender = "en", "male"
        elif style == 2:
            candidate = prefix + gamer_name + suffix
            language, gender = "en", "male"
        elif style == 3:
            candidate = f"Xx_{gamer_name}_xX"
            language, gender = "en", "male"
        elif style == 4:
            candidate = f"The{gamer_name}{last[0]}"
            language, gender = "en", "male"
        elif style == 5:
            candidate = f"{first}_{last}"
        elif style == 6:
            candidate = first + last + number
        elif style == 7:
            candidate = (first + last).translate(leet_table)
        elif style == 8:
            candidate = handle_word + number
            language, gender = "en", "male"
        else:
            candidate = handle_word + suffix
            language, gender = "en", "male"

        if (
            not candidate
            or len(candidate) > 24
            or not candidate.isascii()
            or not all(char.isalnum() or char == "_" for char in candidate)
        ):
            continue

        key = candidate.casefold()
        if key in used:
            continue

        used.add(key)
        used_values = sorted(set(str(value) for value in used_values) | {candidate})
        pvp["pvp_bot_used_names"] = used_values
        registry[key] = candidate
        return candidate, gender, language

    # A numeric fallback keeps allocation possible even if the random style
    # combinations are heavily occupied by an older or externally edited save.
    base = rng.choice(PVP_GAMER_TAG_GIVEN_NAMES)
    for number in range(1, 1000000):
        candidate = f"{base}{number}"
        key = candidate.casefold()
        if key not in used:
            used.add(key)
            pvp["pvp_bot_used_names"] = sorted(
                set(str(value) for value in used_values) | {candidate}
            )
            registry[key] = candidate
            return candidate, "male", "en"

    raise ValueError("PvP gamer-tag name allocation exhausted")
# PvP state is shared infrastructure: Alliance updates the player's defence
# snapshot through this same store, while PvP owns the gameplay operations.
_PVP_STATE_STORE = PvpStateStore(
    state_file=PVP_STATE_FILE,
    save_lock=SAVE_LOCK,
)

_ALLIANCE_SERVICE = AllianceService(
    state_file=ALLIANCE_STATE_FILE,
    bot_roster_file=ALLIANCE_BOT_ROSTER_FILE,
    archive_file=ALLIANCE_ARCHIVE_FILE,
    server_state_dir=SERVER_STATE_DIR,
    transaction_log_file=TRANSACTION_LOG_FILE,
    save_lock=SAVE_LOCK,
    log_lock=LOG_LOCK,
    player_data_provider=_ACCOUNT_SERVICE.load_player_data,
    decoder_provider=_get_bindata_decoder,
    bot_generator_provider=_get_bot_generator,
    bot_generator_lock=_BOT_GENERATOR_LOCK,
    record_bot_generation=_record_bot_generation,
    player_level_provider=lambda: _player_level_for_pvp(),
    pvp_state_store=_PVP_STATE_STORE,
    store_player_defense_snapshot=lambda pvp, defense: _store_player_defense_snapshot(pvp, defense),
    append_transaction_log=_append_transaction_log,
    next_bot_name=lambda state: _next_human_bot_name(
        state, "alliance_bot_used_names", "alliance_bot_name_registry"
    ),
    unlock_level=ALLIANCE_UNLOCK_LEVEL,
    bot_power_modifier=ALLIANCE_BOT_POWER_MODIFIER,
)


# ----------------------------------------------------------------------
# Feature service initialisation
# ----------------------------------------------------------------------
_PVP_SERVICE = PvpService(
    state_store=_PVP_STATE_STORE,
    roster_file=PVP_BOT_ROSTER_FILE,
    roster_version=PVP_SYNTHETIC_RANKING_VERSION,
    roster_target_count=PVP_SYNTHETIC_POPULATION_COUNT,
    population_count=PVP_SYNTHETIC_POPULATION_COUNT,
    ranking_version=PVP_SYNTHETIC_RANKING_VERSION,
    bot_power_modifier=PVP_BOT_POWER_MODIFIER,
    player_medal_provider=_get_player_pvp_medal,
    player_level_provider=_player_level_for_pvp,
    next_bot_name_provider=_next_pvp_bot_name,
    bot_generator_provider=generate_local_bot,
    decoder_provider=_get_bindata_decoder,
)

if _PVP_SERVICE._combat_count_was_clamped:
    _append_transaction_log(
        "PVP CONFIG: requested active combat bot count exceeded the total "
        f"population; clamped to {_PVP_SERVICE._combat_count}."
    )


# ----------------------------------------------------------------------
# PvP service adapters and passive-defence orchestration
# ----------------------------------------------------------------------
def _load_pvp_league_definitions():
    """Compatibility entry point for PvP-owned league definitions."""
    return _PVP_SERVICE.load_league_definitions()

def _pvp_league_for_medal(medal):
    """Compatibility entry point for normal-PvP Medal league lookup."""
    return _PVP_SERVICE.league_for_medal(medal)


def _league_medal_range(league_id):
    """Compatibility entry point for normal-PvP league Medal boundaries."""
    return _PVP_SERVICE.league_medal_range(league_id)


def _load_pvp_bot_roster():
    """Compatibility entry point for PvP-owned roster loading."""
    return _PVP_SERVICE.load_bot_roster()


def _regenerate_pvp_bot_teams(population):
    """Compatibility entry point for PvP-owned team regeneration."""
    return _PVP_SERVICE.regenerate_bot_teams(population)


def _ensure_pvp_population(pvp):
    """Compatibility entry point for PvP-owned synthetic population management."""
    return _PVP_SERVICE.ensure_population(pvp)


def _local_pvp_rank_rows(pvp, include_active_bot=None):
    """Compatibility entry point for PvP-owned rank row generation."""
    return _PVP_SERVICE.local_rank_rows(pvp, include_active_bot=include_active_bot)


def _recalculate_local_pvp_ranks(pvp):
    """Compatibility entry point for PvP-owned rank recalculation."""
    return _PVP_SERVICE.recalculate_local_ranks(pvp)


def _rank_for_bot_medal(pvp, medal, userid="bid-active"):
    """Compatibility entry point for PvP-owned temporary bot rank calculation."""
    return _PVP_SERVICE.rank_for_bot_medal(pvp, medal, userid=userid)


def _passive_rank_bounds(pvp):
    """Compatibility entry point for PvP-owned passive rank bounds."""
    return _PVP_SERVICE.passive_rank_bounds(pvp)


def _choose_passive_attacker(pvp, excluded_userids=None, better_rank=None):
    """Compatibility entry point for PvP-owned passive opponent selection."""
    return _PVP_SERVICE.choose_passive_attacker(
        pvp, excluded_userids=excluded_userids, better_rank=better_rank
    )


def _choose_passive_display_rank(pvp, attacker_medal, rng):
    """Compatibility entry point for PvP-owned passive display ranks."""
    return _PVP_SERVICE.choose_passive_display_rank(pvp, attacker_medal, rng)


def _passive_bot_level(bot):
    """Return a passive attacker's own league-assigned player level."""
    return _PVP_SERVICE.passive_bot_level(bot)


def _apply_passive_bot_loss(pvp, bot):
    """Compatibility entry point for PvP-owned passive Medal loss."""
    return _PVP_SERVICE.apply_passive_bot_loss(pvp, bot)


def _sync_pvp_population_after_passive_battle(pvp):
    """Compatibility entry point for PvP-owned post-battle population sync."""
    return _PVP_SERVICE.sync_population_after_passive_battle(pvp)


def _make_rolling_pvp_bot(pvp, medal, bot_role="combat"):
    """Compatibility entry point for PvP-owned rolling bot generation."""
    return _PVP_SERVICE.make_rolling_bot(pvp, medal, bot_role=bot_role)


def _take_rolling_pvp_bot(pvp):
    """Compatibility entry point for PvP-owned opponent selection."""
    return _PVP_SERVICE.take_rolling_bot(pvp)


def _record_pvp_match(pvp, bot, ts=None):
    """Compatibility entry point for PvP-owned match history."""
    return _PVP_SERVICE.record_match(pvp, bot, ts=ts)


def _pvp_opponent_client_snapshot(bot):
    """Compatibility entry point for client-safe opponent snapshots."""
    return _PVP_SERVICE.opponent_client_snapshot(bot)


def _new_pvp_opponent(pvp):
    """Compatibility entry point for PvP-owned opponent lifecycle."""
    return _PVP_SERVICE.new_opponent(pvp)


def _compact_pvp_snapshot(snapshot):
    return _PVP_SERVICE.compact_snapshot(snapshot)


def _compact_pvp_log(log):
    return _PVP_SERVICE.compact_log(log)


def _prune_pvp_logs(pvp, limit=PVP_SERVER_RESOLVED_HISTORY_LIMIT):
    return _PVP_SERVICE.prune_logs(pvp, limit=limit)


def _client_visible_pvp_logs(logs):
    return _PVP_SERVICE.client_visible_logs(logs)


def _build_player_medata(pvp):
    return _PVP_SERVICE.build_player_medata(pvp)


def _random_passive_attack_timestamp(start_ts, end_ts, rng):
    """Pick a random historical timestamp in an inclusive offline interval."""
    start_ts = int(start_ts)
    end_ts = int(end_ts)
    if end_ts <= start_ts:
        return start_ts
    return rng.randint(start_ts, end_ts)


def _passive_player_loses(rng):
    """Roll the configured human loss chance for a passive PvP defence."""
    try:
        loss_chance = float(PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE)
    except (TypeError, ValueError, OverflowError):
        loss_chance = 0.0
    loss_chance = max(0.0, min(1.0, loss_chance))
    return rng.random() < loss_chance


def _simulate_daily_pvp_defenses(state, now_ts=None, previous_shutdown_ts=None):
    """Simulate passive defence logs without changing the human's PvP Medals.

    A synthetic attacker is treated as the active participant: when the human
    defends successfully, the bot can lose Medals and earn the appropriate
    Season Points for its simulated loss. The human receives no active-PvP
    Medal or Season Point change from a passive result.
    """
    import random

    # New accounts do not receive passive PvP attacks before PvP unlocks.
    # Advance the bookkeeping timestamp so they do not receive a backlog of
    # synthetic attacks for time spent below the unlock level.
    player_level = _player_level_for_pvp()
    if player_level is None or player_level < PVP_UNLOCK_LEVEL:
        if now_ts is None:
            now_ts = int(time.time())
        now_ts = int(now_ts)
        # Do not initialise or advance the passive cycle before PvP unlock.
        # Its four-day window begins only when the player first becomes eligible.
        reason = "not yet available" if player_level is None else f"below unlock ({PVP_UNLOCK_LEVEL})"
        print(f"Passive PvP skipped: player level {reason}.")
        return False

    if now_ts is None:
        now_ts = int(time.time())
    now_ts = int(now_ts)
    if previous_shutdown_ts is not None:
        previous_shutdown_ts = int(previous_shutdown_ts)

    # Keep passive bot Season Points aligned with the season containing now_ts.
    season, state, _ = _ensure_current_pvp_season_for_state(state, now_ts)

    now_dt = datetime.datetime.fromtimestamp(now_ts, datetime.timezone.utc)
    now_date = now_dt.date()

    pvp = get_pvp_object(state)
    _ensure_player_season_points(state, season)
    roster = _ensure_pvp_population(pvp)
    _recalculate_local_pvp_ranks(pvp)
    season_id = int(season["seasonid"])
    _ensure_bot_season_points(roster, season_id, pvp, _get_player_season_score(state))

    # Passive defence is a calendar-day mechanic, not an offline-session
    # mechanic. Once today's batch has been generated, restarting the server
    # later on the same UTC date must NOT generate another batch.
    #
    # The cycle uses only its current state fields. A fresh cycle begins on
    # the first eligible UTC date; no historical logs are inspected to infer
    # earlier activity.
    cycle_start_value = pvp.get("local_defense_cycle_start_date")
    try:
        cycle_start_date = datetime.date.fromisoformat(str(cycle_start_value))
    except (TypeError, ValueError):
        cycle_start_date = now_date
        pvp["local_defense_cycle_start_date"] = cycle_start_date.isoformat()

    last_processed_value = pvp.get("local_defense_cycle_last_processed_date")
    try:
        last_processed_date = datetime.date.fromisoformat(str(last_processed_value))
    except (TypeError, ValueError):
        # The first eligible run processes the cycle's starting date.
        last_processed_date = cycle_start_date - datetime.timedelta(days=1)

    cycle_end_date = cycle_start_date + datetime.timedelta(
        days=PVP_PASSIVE_DEFENSE_MAX_DAYS - 1
    )
    day_counts = pvp.get("local_defense_cycle_day_counts")
    if not isinstance(day_counts, dict):
        day_counts = {}
    # Normalise persisted counters so a damaged or older state value cannot
    # interrupt server startup.
    normalised_day_counts = {}
    for key, value in day_counts.items():
        try:
            normalised_day_counts[str(key)] = max(0, int(value))
        except (TypeError, ValueError, OverflowError):
            continue
    day_counts = normalised_day_counts
    pvp["local_defense_cycle_day_counts"] = day_counts

    generated_count = pvp.get("local_defense_cycle_generated_count")
    try:
        generated_count = max(0, int(generated_count))
    except (TypeError, ValueError, OverflowError):
        generated_count = sum(day_counts.values())
    generated_count = min(PVP_PASSIVE_DEFENSE_MAX_TOTAL, generated_count)
    pvp["local_defense_cycle_generated_count"] = generated_count

    first_unprocessed_date = last_processed_date + datetime.timedelta(days=1)

    if first_unprocessed_date > now_date:
        pvp["local_defense_cycle_last_processed_date"] = now_date.isoformat()
        # Persist cycle metadata even when today's batch was already processed
        # and no new battle log was created.
        save_pvp_state(state)
        print("Passive PvP results added before Flask startup: 0")
        _append_transaction_log("Passive PvP results added before Flask startup: 0")
        return False

    rng = random.SystemRandom()
    changed = False
    total_added = 0
    total_wins = 0
    total_losses = 0
    current_date = first_unprocessed_date

    while (current_date <= now_date and current_date <= cycle_end_date
           and generated_count < PVP_PASSIVE_DEFENSE_MAX_TOTAL):
        day_start = datetime.datetime.combine(
            current_date, datetime.time(0, 0, 0), tzinfo=datetime.timezone.utc
        )
        next_day = day_start + datetime.timedelta(days=1)
        day_start_ts = int(day_start.timestamp())
        day_end_ts = min(now_ts, int(next_day.timestamp()) - 1)

        # Each missing UTC date receives its own batch.  Do not use the
        # previous startup timestamp here: doing so would make the current
        # day's batch partially regenerate on every restart.
        eligible_start = day_start_ts
        if eligible_start <= day_end_ts:
            used_timestamps = set()
            used_attackers_today = set()

            day_key = current_date.isoformat()
            already_generated_today = max(0, int(day_counts.get(day_key, 0) or 0))
            daily_remaining = max(
                0, PVP_PASSIVE_DEFENSE_MAX_PER_DAY - already_generated_today
            )
            cycle_remaining = max(
                0, PVP_PASSIVE_DEFENSE_MAX_TOTAL - generated_count
            )
            attacks_today = min(daily_remaining, cycle_remaining)
            for result_index in range(attacks_today):
                better_rank = False
                attacker = _choose_passive_attacker(
                    pvp, used_attackers_today, better_rank=better_rank
                )
                if attacker is None:
                    print("Passive PvP: no eligible synthetic attacker remains.")
                    break

                used_attackers_today.add(str(attacker.get("userid", "")))

                attack_ts = _random_passive_attack_timestamp(
                    eligible_start, day_end_ts, rng
                )
                attempts = 0
                while attack_ts in used_timestamps and attempts < 20:
                    attack_ts = _random_passive_attack_timestamp(
                        eligible_start, day_end_ts, rng
                    )
                    attempts += 1
                used_timestamps.add(attack_ts)

                attacker_snapshot = dict(attacker)
                attacker_snapshot["level"] = _passive_bot_level(attacker)
                attacker_snapshot["rank"] = _choose_passive_display_rank(
                    pvp, int(attacker.get("medal", 0)), rng
                )

                # Resolve the passive battle using the same team-power model
                # as bot-versus-bot simulation. The player's power is the
                # value captured from the unchanged pvp.get defence snapshot.
                player_medal = _get_player_pvp_medal(pvp)
                # Build power from the characters actually assigned to
                # team_defend, not every owned unit or an unverified payload
                # field. build_player_medata resolves those IDs against the
                # saved defence snapshot.
                player_team = _build_player_medata(pvp)
                player_team["medal"] = player_medal
                # Passive defence uses its own player-loss setting. This does
                # not affect the separate bot-versus-bot active-PvP simulator.
                is_loss = _passive_player_loses(rng)

                # Apply the normal Medal change to the synthetic participant
                # only. The human's permanent Medal and Season Points remain
                # untouched by passive attacks.
                player_before = {"medal": player_medal}
                if is_loss:
                    bot_medal_change = _apply_synthetic_medal_change(
                        attacker, player_before, True
                    )
                    season_points_delta = 50
                else:
                    bot_medal_change = _apply_synthetic_medal_change(
                        attacker, player_before, False
                    )
                    surviving_units = sample_surviving_units(
                        player_team, attacker, rng=rng
                    )
                    season_points_delta = {1: 35, 2: 25, 3: 15, 4: 5}[surviving_units]

                _apply_synthetic_season_change(
                    attacker,
                    season_points_delta,
                    _get_player_season_score(state),
                    season_id,
                )
                _record_bot_match(
                    attacker, str(pvp.get("local_player_userid", "local-player-1")), attack_ts
                )
                _recalculate_local_pvp_ranks(pvp)
                player_rank = int(pvp.get("rank", 0) or 0)

                logs = pvp.setdefault("logs", {})
                base_id = f"{attack_ts}_{attacker['userid']}"
                log_id = base_id
                suffix = 1
                while log_id in logs:
                    log_id = f"{base_id}_{suffix}"
                    suffix += 1

                logs[log_id] = {
                    "oppdata": _compact_pvp_snapshot(attacker_snapshot),
                    "medata": _build_player_medata(pvp),
                    "win": not is_loss,
                    "attack": False,
                    "read": False,
                    "rewarded": bool(is_loss),
                    "ts": attack_ts,
                    "medal_gained": 0,
                    "passive": True,
                }

                generated_count += 1
                day_counts[day_key] = already_generated_today + result_index + 1
                pvp["local_defense_cycle_generated_count"] = generated_count
                pvp["local_defense_cycle_day_counts"] = day_counts
                total_added += 1
                changed = True
                if is_loss:
                    total_losses += 1
                else:
                    total_wins += 1

                print(
                    "Passive PvP result simulated: "
                    f"{attacker_snapshot.get('username')} | "
                    f"level {attacker_snapshot.get('level')} | "
                    f"rank {attacker_snapshot.get('rank')} | "
                    f"Medal {attacker_snapshot.get('medal')} | "
                    f"{'WIN' if is_loss else 'LOSS'} | "
                    f"attacker Medal change {bot_medal_change:+d} | "
                    f"player Medal unchanged at {player_medal}, rank {player_rank}"
                )

        current_date += datetime.timedelta(days=1)

    pvp["local_defense_cycle_generated_count"] = generated_count
    pvp["local_defense_cycle_day_counts"] = day_counts
    pvp["local_defense_cycle_last_processed_date"] = now_date.isoformat()
    if total_added:
        print(
            "Passive PvP results added before Flask startup: "
            f"{total_added} ({total_wins} wins, {total_losses} losses)"
        )
        _append_transaction_log(
            f"Passive PvP results added before Flask startup: {total_added} "
            f"({total_wins} wins, {total_losses} losses)"
        )
    else:
        print("Passive PvP results added before Flask startup: 0")
        _append_transaction_log("Passive PvP results added before Flask startup: 0")
    # Persist cycle counters and the processed UTC date alongside any new
    # logs. The caller also saves when changed; this protects exhausted-cycle
    # state and the processed-date marker.
    save_pvp_state(state)
    return changed


def _strip_pvp_internal_fields(value):
    return _PVP_SERVICE.strip_internal_fields(value)


def _public_pvp_payload(pvp):
    return _PVP_SERVICE.public_payload(pvp)


def _store_player_defense_snapshot(pvp, defense):
    """Persist the complete defence snapshot supplied by the live client."""
    if not isinstance(defense, dict) or not defense:
        return False
    pvp["defense_snapshot"] = copy.deepcopy(defense)
    _ACCOUNT_SERVICE.update_player_data_from_defense(defense)
    supplied_items = defense.get("items")
    medal = supplied_items.get("Medal") if isinstance(supplied_items, dict) else None
    if isinstance(medal, (int, float)) and not isinstance(medal, bool):
        _set_player_pvp_medal(pvp, medal)
    # The client sends both PvP teams in its defence snapshot. pvp.get
    # copies updated.pvp.team_attack back into User.pvp.team_attack, so
    # omitting this field leaves the client's attack team as None.
    team_attack = defense.get("team_attack")
    if isinstance(team_attack, dict):
        pvp["team_attack"] = copy.deepcopy(team_attack)

    team_defend = defense.get("team_defend")
    if isinstance(team_defend, dict):
        pvp["team_defend"] = copy.deepcopy(team_defend)

    # Keep the client's reported overall team power in dedicated PvP state
    # for synthetic matchmaking and passive-defence strength comparisons.
    # This is a server-side snapshot only; the pvp.get request/response
    # payload contract is not changed.
    team_power = defense.get("team_power")
    if isinstance(team_power, (int, float)) and not isinstance(team_power, bool):
        pvp["team_power"] = max(0, int(team_power))
    else:
        pvp.pop("team_power", None)
    return True


def _normalise_pvp_unitids(unitids):
    return _PVP_SERVICE.normalise_unitids(unitids)


def handle_pvp_get(request_json=None):
    """Return the player's PvP state and current synthetic opponent."""
    state = load_pvp_state()
    pvp = get_pvp_object(state)
    _remember_pvp_identity(pvp, request_json or {})
    incoming_payload = (request_json or {}).get("payload", {})
    if isinstance(incoming_payload, dict):
        _store_player_defense_snapshot(pvp, incoming_payload.get("defense"))
    season, state, _ = _ensure_current_pvp_season_for_state(state, int(time.time()))
    _ensure_player_season_points(state, season)
    _simulate_synthetic_bot_battles(state, int(time.time()))
    _record_player_pvp_activity(pvp)

    # Persist the activity timestamp even if the same current opponent remains.
    # This is also important when the simulator intentionally pauses.
    # Passive defence is simulated during server startup so the PvP menu only
    # has to read the resulting state. This also makes the unread defence logs
    # available before the client enters PvP, improving notification behaviour.
    population = _ensure_pvp_population(pvp)
    current_opp = pvp.get("oppdata")
    if isinstance(current_opp, dict) and not pvp.get("in_battle"):
        current_id = str(current_opp.get("userid", ""))
        canonical = next((bot for bot in population if str(bot.get("userid", "")) == current_id), None)
        if canonical is not None:
            pvp["oppdata"] = _pvp_opponent_client_snapshot(canonical)
    _recalculate_local_pvp_ranks(pvp)
    # The client resolves this normal-Medal league through GSPvPLeague.ByID().
    # Always include it in pvp.get; an absent value becomes -1 client-side and
    # causes the PvP league and battle-log UI setup to fail.
    pvp["league"] = _pvp_league_for_medal(_get_player_pvp_medal(pvp))

    if (
        (not pvp.get("oppdata") or pvp.pop("needs_new_opponent", False))
        and (player_level := _player_level_for_pvp()) is not None
        and player_level >= PVP_UNLOCK_LEVEL
    ):
        _new_pvp_opponent(pvp)
        pvp["match_count"] = 0
    save_pvp_state(state)
    bot = pvp.get("oppdata", {})
    print()
    print("Current local PvP opponent:")
    print(f"  User ID: {bot.get('userid')}")
    print(f"  Name: {bot.get('username')}")
    print(f"  Level: {bot.get('level')}")
    print(f"  Medal: {bot.get('medal')}")
    print(f"  Team: {', '.join(bot.get('units', {}))}")

    # Keep the server's internal bot roster out of the client response.
    # Only the selected opponent is included in the PvP data returned below.

    # The client also expects the season-user record and the accompanying
    # items and timestamps alongside updated.pvp.
    updated = state.setdefault("updated", {})
    season_user = updated.get("pvp_season_user")
    if not isinstance(season_user, dict):
        # Rebuild the season-user record using the same local season machinery
        # already used by pvp.get_season.
        season, _, _ = _ensure_current_pvp_season(int(time.time()))
        updated = state.setdefault("updated", {})
        season_user = updated.get("pvp_season_user")
        if not isinstance(season_user, dict):
            season_user = {
                "season": {
                    "seasonid": int(season["seasonid"]),
                    "start_ts": int(season["start_ts"]),
                    "unitid": season["unitid"],
                },
                "medal": _get_player_season_score(state),
                "rank": 0,
                "tierid": _PVP_SERVICE.season_tier_for_score(_get_player_season_score(state)),
            }
            updated["pvp_season_user"] = season_user

    result = {
        "updated": {
            "pvp": _public_pvp_payload(pvp),
            "pvp_season_user": season_user,
            "items": updated.get("items", {}),
            "timestamps": updated.get("timestamps", {}),
        }
    }

    return result


_PVP_SEASON_CHARACTERS_CACHE = None
_PVP_SEASON_CHARACTERS_LOCK = threading.Lock()


# ----------------------------------------------------------------------
# PvP season data and rollover orchestration
# ----------------------------------------------------------------------
def _season_data_field(record, field_name):
    """Read a named field from a decoded game-data record."""
    if not isinstance(record, dict):
        return None
    if field_name in record:
        return record[field_name]
    folded_name = field_name.casefold()
    for key, value in record.items():
        if str(key).casefold() == folded_name:
            return value
    return None


def _load_pvp_season_characters():
    """Load eligible seasonal characters from the local game's crafting pool."""
    global _PVP_SEASON_CHARACTERS_CACHE
    if _PVP_SEASON_CHARACTERS_CACHE is not None:
        return list(_PVP_SEASON_CHARACTERS_CACHE)

    with _PVP_SEASON_CHARACTERS_LOCK:
        if _PVP_SEASON_CHARACTERS_CACHE is not None:
            return list(_PVP_SEASON_CHARACTERS_CACHE)

        try:
            crafting_table = _get_bindata_decoder().decode("GSCrafting")
        except Exception as exc:
            raise RuntimeError(
                "Could not decode GSCrafting from the local game bindata. "
                "Check LEGENDS_BINDATA_PATH and the installed game files."
            ) from exc

        if not isinstance(crafting_table, dict):
            raise TypeError(
                "GSCrafting decoded to an unexpected structure: "
                f"{type(crafting_table).__name__}; expected a dictionary."
            )

        pool = crafting_table.get(PVP_SEASON_CHARACTER_POOL_ID)
        if not isinstance(pool, dict):
            raise KeyError(
                "GSCrafting does not contain the seasonal character pool "
                f"{PVP_SEASON_CHARACTER_POOL_ID!r}."
            )

        reward = _season_data_field(pool, "Reward")
        item_groups = _season_data_field(reward, "ItemGroups")
        if not isinstance(item_groups, (list, tuple)) or not item_groups:
            raise ValueError(
                "The seasonal character crafting pool has no valid Reward.ItemGroups."
            )

        characters = []
        for group in item_groups:
            items = _season_data_field(group, "Items")
            if not isinstance(items, (list, tuple)):
                raise ValueError(
                    "The seasonal character crafting pool contains an invalid item group."
                )

            for item in items:
                if not isinstance(item, dict):
                    raise ValueError(
                        "The seasonal character crafting pool contains an invalid reward item."
                    )

                character_id = _season_data_field(item, "CharacterId")
                if character_id is None:
                    continue
                if not isinstance(character_id, str) or not character_id.strip():
                    raise ValueError(
                        "The seasonal character crafting pool contains an invalid CharacterId."
                    )

                amount_min = _season_data_field(item, "AmountMin")
                amount_max = _season_data_field(item, "AmountMax")
                if (
                    not isinstance(amount_min, int) or isinstance(amount_min, bool)
                    or not isinstance(amount_max, int) or isinstance(amount_max, bool)
                ):
                    raise ValueError(
                        f"Seasonal character {character_id!r} has invalid amount bounds."
                    )

                # The source pool also contains character records with 0..0
                # amounts. Those are not eligible entries in the rotation.
                if amount_min == 1 and amount_max == 1:
                    characters.append(character_id.strip())

        if not characters:
            raise ValueError(
                "The seasonal character crafting pool contains no eligible 1..1 characters."
            )
        if len(characters) != len(set(characters)):
            raise ValueError(
                "The seasonal character crafting pool contains duplicate eligible characters."
            )
        if "Martok" not in characters:
            raise ValueError(
                "The seasonal character pool does not contain Martok, which is required "
                "by the initial local season state."
            )

        _PVP_SEASON_CHARACTERS_CACHE = tuple(characters)
        print(
            "PvP seasonal character pool loaded from bindata: "
            f"{len(characters)} eligible characters."
        )
        return list(_PVP_SEASON_CHARACTERS_CACHE)


def _get_pvp_season_characters():
    """Return a copy of the cached bindata-backed seasonal character pool."""
    return _load_pvp_season_characters()


# Season 66 is the last official season that was live before the original
# game servers shut down. Its exact start timestamp is known, and its featured
# character was Martok, so it provides a reliable historical bootstrap point.
# PvP seasons have a fixed duration of 14 days; this duration does not change.
PVP_SEASON_BOOTSTRAP_ID = 66
PVP_SEASON_BOOTSTRAP_START_TS = 1787241600


def _initial_pvp_season_state(season_characters):
    """Build the confirmed Season 66 baseline used when local season state is absent or invalid."""
    return {
        "seasonid": PVP_SEASON_BOOTSTRAP_ID,
        "start_ts": PVP_SEASON_BOOTSTRAP_START_TS,
        "unitid": "Martok",
        "character_rotation": {
            "characters": list(season_characters),
            "index": season_characters.index("Martok") + 1,
        },
    }


def load_pvp_season():
    """Load persistent local PvP season state, rebuilding invalid timelines from Season 66."""
    season_characters = _get_pvp_season_characters()
    if os.path.exists(PVP_SEASON_FILE):
        try:
            with open(PVP_SEASON_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError, TypeError) as exc:
            print(
                "Warning: PvP season state could not be read; "
                f"rebuilding from confirmed Season {PVP_SEASON_BOOTSTRAP_ID} baseline: {exc}"
            )
            state = None

        valid_state = isinstance(state, dict)
        if valid_state:
            season_id = state.get("seasonid")
            start_ts = state.get("start_ts")
            valid_state = (
                isinstance(season_id, int)
                and not isinstance(season_id, bool)
                and season_id >= PVP_SEASON_BOOTSTRAP_ID
                and isinstance(start_ts, int)
                and not isinstance(start_ts, bool)
                and start_ts >= PVP_SEASON_BOOTSTRAP_START_TS
            )

        if valid_state:
            return state

        print(
            "Warning: PvP season state is missing a valid season ID or start timestamp; "
            f"rebuilding from confirmed Season {PVP_SEASON_BOOTSTRAP_ID} baseline."
        )

    state = _initial_pvp_season_state(season_characters)
    save_pvp_season(state)
    return state


def save_pvp_season(state):
    """Atomically save persistent local PvP season state."""
    with SAVE_LOCK:
        temp_file = PVP_SEASON_FILE + ".tmp"
        with open(temp_file, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        os.replace(temp_file, PVP_SEASON_FILE)


def _record_pvp_season_history(updated, user_season):
    return _PVP_SERVICE.record_season_history(updated, user_season)


def _advance_pvp_season_if_needed(season, state, now_ts):
    """Advance the persistent PvP season to the period containing now_ts."""
    start_ts = int(season["start_ts"])
    now_ts = int(now_ts)
    elapsed = now_ts - start_ts

    if elapsed < PVP_SEASON_DURATION:
        return season, False

    elapsed_seasons = elapsed // PVP_SEASON_DURATION
    old_season = dict(season)
    old_season["character_rotation"] = dict(season.get("character_rotation", {}))

    # Use the current installed game's pool for each new season. Preserve
    # the current character's position when the pool order or membership changes.
    characters = _get_pvp_season_characters()
    rotation = season.get("character_rotation", {})
    current_unit_id = season.get("unitid")
    if current_unit_id in characters:
        current_index = characters.index(current_unit_id) + 1
    else:
        current_index = int(rotation.get("index", 1))
    if current_index < 1 or current_index > len(characters):
        current_index = 1

    new_index = ((current_index - 1 + elapsed_seasons) % len(characters)) + 1
    new_seasonid = int(season["seasonid"]) + elapsed_seasons
    new_start_ts = start_ts + elapsed_seasons * PVP_SEASON_DURATION
    new_unitid = characters[new_index - 1]

    season["seasonid"] = new_seasonid
    season["start_ts"] = new_start_ts
    season["unitid"] = new_unitid
    season["character_rotation"] = {
        "characters": characters,
        "index": new_index,
    }

    updated = state.setdefault("updated", {})
    user_season = updated.get("pvp_season_user")
    if isinstance(user_season, dict):
        previous = dict(user_season)
        previous_season = previous.get("season")
        if not isinstance(previous_season, dict):
            previous_season = {}
        previous["season"] = {
            "seasonid": int(old_season["seasonid"]),
            "start_ts": int(old_season["start_ts"]),
            "unitid": old_season["unitid"],
        }
        updated["pvp_season_user_prev"] = previous
        # Archive the completed season independently of its outstanding
        # reward entitlement. Older entries remain in pvp_season_logs.
        _record_pvp_season_history(updated, previous)

    # Preserve bot identities, permanent Medals and history across rollover.
    # Only temporary Season Points are reset and then reinitialised from the
    # effective league determined by the combined local Medal ranking.
    pvp = get_pvp_object(state)
    roster = _ensure_pvp_population(pvp)
    for bot in roster:
        bot["season_points"] = None
        bot["season_id"] = None
    # Leave the score unset so the initialiser assigns the new league baseline.
    updated["pvp_season_user"] = {
        "season": {
            "seasonid": new_seasonid,
            "start_ts": new_start_ts,
            "unitid": new_unitid,
        },
        "rank": 0,
    }
    _ensure_player_season_points(state, season)
    _ensure_bot_season_points(roster, new_seasonid, pvp)
    pvp["needs_new_opponent"] = True

    save_pvp_season(season)
    save_pvp_state(state)

    print("PvP season rollover:")
    print(f"  Previous season: {old_season['seasonid']} ({old_season['unitid']})")
    print(f"  New season: {new_seasonid} ({new_unitid})")
    print(f"  New start timestamp: {new_start_ts}")
    print(f"  Elapsed seasons: {elapsed_seasons}")

    return season, True


def _ensure_current_pvp_season_for_state(state, now_ts):
    """Catch the persistent season up using the caller's current PvP state."""
    season = load_pvp_season()
    season, changed = _advance_pvp_season_if_needed(season, state, now_ts)
    return season, state, changed


def _ensure_current_pvp_season(now_ts):
    """Load PvP state and catch the persistent season up to now_ts."""
    return _ensure_current_pvp_season_for_state(load_pvp_state(), now_ts)


def _ensure_bot_season_points(roster, season_id, pvp, player_score=None):
    return _PVP_SERVICE.ensure_bot_season_points(
        roster, season_id, pvp, player_score=player_score
    )


def _ensure_player_season_points(state, season):
    """Initialise the player's Season Points once for the current season.

    A valid score already attached to this season is retained, including zero:
    this avoids rewriting accumulated or otherwise legitimate in-season scores.
    """
    updated = state.setdefault("updated", {})
    user_season = updated.get("pvp_season_user")
    season_id = int(season["seasonid"])
    existing_season_id = None
    if isinstance(user_season, dict) and isinstance(user_season.get("season"), dict):
        try:
            existing_season_id = int(user_season["season"].get("seasonid"))
        except (TypeError, ValueError):
            existing_season_id = None
    if (
        existing_season_id == season_id
        and isinstance(user_season.get("medal"), (int, float))
        and not isinstance(user_season.get("medal"), bool)
    ):
        return max(0, int(user_season["medal"]))

    pvp = get_pvp_object(state)
    roster = _ensure_pvp_population(pvp)
    _, effective_league = _PVP_SERVICE.season_league_assignments(pvp, roster)
    baseline = _PVP_SERVICE.season_points_baseline(effective_league)
    user_season = {
        "season": {
            "seasonid": season_id,
            "start_ts": int(season["start_ts"]),
            "unitid": season["unitid"],
        },
        "medal": baseline,
        "rank": 0,
        "tierid": _PVP_SERVICE.season_tier_for_score(baseline),
    }
    updated["pvp_season_user"] = user_season
    _set_player_season_score(state, baseline)
    return baseline


def _apply_synthetic_season_change(bot, points_delta, player_season_score, season_id):
    """Award Season Points to a synthetic attacker without changing the player.

    Passive results update only the bot's score. Do not clamp it to the human
    player's score: bots may legitimately have more Season Points already.
    """
    if not isinstance(bot, dict):
        return 0

    current = max(0, int(bot.get("season_points", 0) or 0))
    delta = max(0, int(points_delta))
    updated = current + delta
    bot["season_points"] = updated

    bot["season_id"] = int(season_id)
    return updated - current


def _build_pvp_season_leaderboard(state):
    """Build the seasonal leaderboard from the same persistent roster as PvP battles."""
    season, state, _ = _ensure_current_pvp_season_for_state(state, int(time.time()))
    pvp = get_pvp_object(state)
    _ensure_player_season_points(state, season)
    roster = _ensure_pvp_population(pvp)
    season_id = int(season["seasonid"])
    player_score = _get_player_season_score(state)
    _ensure_bot_season_points(roster, season_id, pvp, player_score)

    user_season = state.setdefault("updated", {}).setdefault("pvp_season_user", {})
    player_userid = str(pvp.get("local_player_userid", "local-player-1"))
    player_username = str(pvp.get("local_player_username", "Local Player"))
    player_level = _player_level_for_pvp()

    users = []
    for bot in roster:
        if not isinstance(bot, dict):
            continue
        bot_level = _ACCOUNT_SERVICE._valid_player_level(bot.get("level")) or player_level
        row = {
            "userid": str(bot.get("userid", "")),
            "username": str(bot.get("username", "Player")),
            "medal": int(bot.get("season_points", 0) or 0),
            "rank": 0,
            "tierid": _PVP_SERVICE.season_tier_for_score(int(bot.get("season_points", 0) or 0)),
            "_is_player": False,
        }
        if bot_level is not None:
            row["level"] = int(bot_level)
        users.append(row)
    player_row = {
        "userid": player_userid,
        "username": player_username,
        "medal": player_score,
        "rank": 0,
        "tierid": _PVP_SERVICE.season_tier_for_score(player_score),
        "_is_player": True,
    }
    if player_level is not None:
        player_row["level"] = int(player_level)
    users.append(player_row)

    # On equal Season Points, put the human first. Synthetic battles therefore
    # cannot push the player down through tie-breaking alone.
    users.sort(key=lambda item: (-int(item["medal"]), 0 if item["_is_player"] else 1, item["userid"]))
    result = {}
    player_rank = None
    for rank, user in enumerate(users, 1):
        user["rank"] = rank
        if user["_is_player"]:
            player_rank = rank
        user.pop("_is_player", None)
        result[str(rank)] = user

    user_season["medal"] = player_score
    user_season["rank"] = int(player_rank or 0)
    user_season["tierid"] = _PVP_SERVICE.season_tier_for_score(player_score)
    _save_pvp_bot_roster()
    return {"users": result, "prev_medal_key": 0, "next_medal_key": 0}




# ----------------------------------------------------------------------
# Synthetic PvP activity and leaderboard orchestration
# ----------------------------------------------------------------------
def _record_player_pvp_activity(pvp, now_ts=None):
    return _PVP_SERVICE.record_player_activity(pvp, now_ts=now_ts)


def _record_bot_match(bot, opponent_id, ts):
    return _PVP_SERVICE.record_bot_match(bot, opponent_id, ts)


def _apply_synthetic_medal_change(bot, opponent, win, player_medal=None):
    return _PVP_SERVICE.apply_synthetic_medal_change(
        bot, opponent, win, player_medal=player_medal
    )


def _simulate_synthetic_bot_battles(state, now_ts=None, force=False, battle_budget=None):
    """Run a bounded batch of attacker-authoritative synthetic PvP battles."""
    if now_ts is None:
        now_ts = int(time.time())
    now_ts = int(now_ts)
    # The simulator can run while the server remains online across a rollover.
    season, state, _ = _ensure_current_pvp_season_for_state(state, now_ts)
    pvp = get_pvp_object(state)
    player_level = _player_level_for_pvp()
    if player_level is None or player_level < PVP_UNLOCK_LEVEL:
        return False
    _ensure_player_season_points(state, season)
    roster = _ensure_pvp_population(pvp)
    if pvp.get("in_battle") or len(roster) < 2:
        return False

    last_activity = int(pvp.get("local_last_player_activity_ts", 0) or 0)
    try:
        general_activity = int(_load_server_state().get("last_client_activity_ts", 0) or 0)
    except Exception:
        general_activity = 0
    last_activity = max(last_activity, general_activity)
    inactive_seconds = max(0, now_ts - last_activity) if last_activity else 10**12
    pause_after = PVP_SYNTHETIC_ACTIVITY_PAUSE_DAYS * 86400
    reduce_after = PVP_SYNTHETIC_ACTIVITY_REDUCED_DAYS * 86400

    if not force and not last_activity:
        return False
    if not force and inactive_seconds > pause_after:
        pvp["local_synthetic_simulation_ts"] = now_ts
        return False

    last_sim = int(pvp.get("local_synthetic_simulation_ts", 0) or 0)
    if not force and last_sim and now_ts - last_sim < PVP_SYNTHETIC_INTERVAL_SECONDS:
        return False

    if battle_budget is None:
        battle_budget = (
            max(1, PVP_SYNTHETIC_BATTLES_PER_UPDATE // 4)
            if inactive_seconds > reduce_after
            else PVP_SYNTHETIC_BATTLES_PER_UPDATE
        )

    player_score = _get_player_season_score(state)
    season_id = int(season["seasonid"])
    _ensure_bot_season_points(roster, season_id, pvp, player_score)

    results = simulate_battles(
        roster,
        player_score=player_score,
        battle_budget=battle_budget,
        now_ts=now_ts,
        history_limit=PVP_SYNTHETIC_REPEAT_OPPONENT_ATTACKS,
    )

    for result in results:
        attacker = result["attacker"]
        defender = result["defender"]
        defender_medal_snapshot = {"medal": max(0, int(defender.get("medal", 0)))}
        medal_change = _apply_synthetic_medal_change(
            attacker, defender_medal_snapshot, bool(result["attacker_won"])
        )
        _append_synthetic_pvp_battle_log(result, medal_change)

    pvp["local_synthetic_simulation_ts"] = now_ts
    if results:
        _recalculate_local_pvp_ranks(pvp)
        _build_pvp_season_leaderboard(state)
        _save_pvp_bot_roster()

        PVP_SYNTHETIC_SESSION_STATS["battles"] += len(results)
        PVP_SYNTHETIC_SESSION_STATS["first_side_wins"] += sum(
            1 for result in results if result["attacker_won"]
        )
        PVP_SYNTHETIC_SESSION_STATS["second_side_wins"] += sum(
            1 for result in results if not result["attacker_won"]
        )
        eligible_count = sum(
            1 for bot in roster
            if isinstance(bot, dict)
            and int(bot.get("season_points", 0) or 0) < player_score
        )
        print(
            f"Synthetic PvP: {len(results)} battles; "
            f"{eligible_count} bots remain eligible."
        )
    return bool(results)


def _sync_pvp_season_user(state):
    leaderboard = _build_pvp_season_leaderboard(state)
    save_pvp_state(state)
    return leaderboard


def handle_pvp_get_season(request_json=None):
    """
    pvp.get_season

    Return the persistent local season and dynamically calculated player rank.
    """
    season, state, _ = _ensure_current_pvp_season(int(time.time()))
    pvp = get_pvp_object(state)
    _remember_pvp_identity(pvp, request_json or {})
    _ensure_player_season_points(state, season)
    updated = state.setdefault("updated", {})

    user_season = updated.get("pvp_season_user")
    if not isinstance(user_season, dict):
        user_season = {
            "season": dict(season),
            "medal": _get_player_season_score(state),
            "rank": 0,
            "tierid": _PVP_SERVICE.season_tier_for_score(_get_player_season_score(state)),
        }
        updated["pvp_season_user"] = user_season

    expected_season = {
        "seasonid": season["seasonid"],
        "start_ts": season["start_ts"],
        "unitid": season["unitid"],
    }
    user_season["season"] = expected_season

    # Backfill the previous-season history record for existing saves created
    # before rollover history was implemented. A pending previous-season
    # entitlement proves the reward has not yet been claimed.
    if _record_pvp_season_history(updated, updated.get("pvp_season_user_prev")):
        save_pvp_state(state)

    _sync_pvp_season_user(state)

    return {
        "updated": {
            "pvp_season": dict(expected_season),
            "pvp_season_user": state["updated"]["pvp_season_user"],
            "pvp_season_user_prev": updated.get("pvp_season_user_prev"),
            "pvp_season_logs": updated.get("pvp_season_logs", {}),
        }
    }


def _paginate_pvp_season_leaderboard(leaderboard, request_payload=None):
    """
    Return one 20-entry page using a local 64-bit composite medal cursor.

    The original service's lower 32-bit cursor algorithm is unknown. The
    preservation server uses the Season Points value in the upper 32 bits and
    a deterministic per-score tie-breaker in the lower 32 bits. The client
    starts with medal_key=0 and requests subsequent pages with search_op="down".
    """
    request_payload = request_payload if isinstance(request_payload, dict) else {}
    try:
        medal_key = int(request_payload.get("medal_key", 0) or 0)
    except (TypeError, ValueError, OverflowError):
        medal_key = 0

    # A zero cursor with no search operation is the initial leaderboard
    # request. A zero cursor with "down" means the client has reached the end;
    # return an empty page rather than restarting from rank 1.
    medal_key = max(0, medal_key)
    search_op = str(request_payload.get("search_op", "") or "").strip().lower()
    if medal_key == 0 and search_op == "down":
        return {
            "users": {},
            "prev_medal_key": 0,
            "next_medal_key": 0,
        }

    # Non-zero cursors are exclusive: the next page contains entries with a
    # smaller composite key.
    users = leaderboard.get("users", {})
    if not isinstance(users, dict):
        users = {}

    # Keep the canonical rank order. Within an equal-score group, this order
    # already reflects the leaderboard's human-first / userid tie-breaking.
    ranked_users = list(users.items())
    ranked_users.sort(key=lambda item: int(item[1].get("rank", item[0])))

    # Compose a signed-64-bit-safe cursor:
    #     (Season Points << 32) | tie_breaker
    # The lower half counts down from 0xFFFFFFFF within each equal-score group,
    # so the composite cursor decreases in the same order as leaderboard rank.
    lower_mask = 0xFFFFFFFF
    max_signed_long = 0x7FFFFFFFFFFFFFFF
    cursor_entries = []
    previous_medal = None
    tie_index = 0

    for key, user in ranked_users:
        score = max(0, int(user.get("medal", 0) or 0))
        if score != previous_medal:
            previous_medal = score
            tie_index = 0

        if score > 0x7FFFFFFF:
            raise ValueError(
                "Season Points exceed the signed 64-bit leaderboard cursor range"
            )
        if tie_index > lower_mask:
            raise ValueError("Too many equal-score entries for leaderboard cursor")

        tie_breaker = lower_mask - tie_index
        cursor = (score << 32) | tie_breaker
        if cursor > max_signed_long:
            raise ValueError("Leaderboard cursor exceeds the signed 64-bit range")

        cursor_entries.append((cursor, key, user))
        tie_index += 1

    if medal_key == 0:
        eligible_entries = cursor_entries
    else:
        eligible_entries = [
            entry for entry in cursor_entries if entry[0] < medal_key
        ]

    page_size = PVP_SEASON_LB_PAGE_SIZE
    page = eligible_entries[:page_size]
    page_users = {
        str(key): value
        for _, key, value in page
    }

    # The client only issues downward pagination requests. Keep the previous
    # cursor field for API compatibility, but do not implement an "up" mode.
    previous_key = 0
    next_key = page[-1][0] if len(eligible_entries) > page_size and page else 0

    return {
        "users": page_users,
        "prev_medal_key": previous_key,
        "next_medal_key": next_key,
    }


def handle_pvp_get_season_lb(request_json=None):
    """
    pvp.get_season_lb

    Return one page of the seasonal leaderboard. Initial requests use cursor
    zero; the client's "down" requests use the previous page's final cursor.
    """
    request_json = request_json if isinstance(request_json, dict) else {}
    request_payload = request_json.get("payload", {})
    _, state, _ = _ensure_current_pvp_season(int(time.time()))
    pvp = get_pvp_object(state)
    _remember_pvp_identity(pvp, request_json)
    synthetic_changed = _simulate_synthetic_bot_battles(state, int(time.time()))
    if synthetic_changed:
        save_pvp_state(state)
    leaderboard = _sync_pvp_season_user(state)
    page = _paginate_pvp_season_leaderboard(leaderboard, request_payload)
    return {"updated": {"pvp_season_lb": page}}



# ----------------------------------------------------------------------
# Active PvP battle and battle-log API handlers
# ----------------------------------------------------------------------
def handle_pvp_start(payload, request_json=None):
    """
    pvp.start

    Preserve the live client's defence snapshot and attacking unitids.
    """
    state = load_pvp_state()
    pvp = get_pvp_object(state)
    _remember_pvp_identity(pvp, request_json or {})
    _record_player_pvp_activity(pvp)

    _store_player_defense_snapshot(pvp, payload.get("defense"))

    team_attack = _normalise_pvp_unitids(payload.get("unitids"))
    if team_attack is None:
        team_attack = _normalise_pvp_unitids(
            payload.get("teamAttack") or payload.get("team_attack")
        )
    if team_attack is not None:
        pvp["team_attack"] = team_attack

    pvp["in_battle"] = True
    pvp["match_ts"] = int(time.time())
    save_pvp_state(state)

    return {"updated": {"pvp": {
        "team_attack": pvp["team_attack"],
        "in_battle": pvp["in_battle"],
        "match_ts": pvp["match_ts"],
    }}}


def handle_pvp_finish(payload, request_json=None):
    """
    pvp.finish

    The live game client calculates and submits the authoritative post-battle
    Medal total and the Season Points awarded for the battle. The server stores
    those values, updates rankings/history, and returns the normal PvP state.
    Bot-vs-bot reward calculations remain in the synthetic simulator.
    """
    # The original client supplies both values on completed battles. Do not
    # silently substitute preservation-server reward calculations if either
    # field is absent: that would diverge from the original client behaviour.
    medal_value = payload.get("medal")
    season_value = payload.get("season_medal")
    if (
        not isinstance(medal_value, (int, float))
        or isinstance(medal_value, bool)
    ):
        raise ValueError("pvp.finish requires the client-calculated medal total")
    if (
        not isinstance(season_value, (int, float))
        or isinstance(season_value, bool)
    ):
        raise ValueError("pvp.finish requires the client-calculated season_medal award")

    state = load_pvp_state()
    season, state, _ = _ensure_current_pvp_season_for_state(state, int(time.time()))
    _ensure_player_season_points(state, season)
    pvp = get_pvp_object(state)
    _remember_pvp_identity(pvp, request_json or {})
    _record_player_pvp_activity(pvp)

    win = bool(payload.get("win", False))
    enemies_remaining = payload.get("enemiesRemaining")
    previous_player_medal = _get_player_pvp_medal(pvp)

    completed_opponent = pvp.get("oppdata")
    if isinstance(completed_opponent, dict):
        completed_opponent = dict(completed_opponent)

    pvp["in_battle"] = False
    pvp["match_count"] = 0
    pvp["needs_new_opponent"] = True

    if "match_ts" not in pvp or not pvp["match_ts"]:
        pvp["match_ts"] = int(time.time())

    if enemies_remaining is not None:
        pvp["enemiesRemaining"] = enemies_remaining

    # The client submits the full post-battle total, not a Medal delta.
    # Preserve it as supplied; calculate the difference only for battle history.
    new_player_medal = int(medal_value)
    medal_gained = new_player_medal - previous_player_medal
    _set_player_pvp_medal(pvp, new_player_medal)
    # League is a server-owned part of ApiPvPInfo. Resolve it from the game's
    # decoded league table so the response reflects the submitted total.
    pvp["league"] = _pvp_league_for_medal(new_player_medal)

    # Rebuild normal-PvP ranks from the client's updated Medal total.
    _recalculate_local_pvp_ranks(pvp)

    # season_medal is the award for this battle, so add it to the stored total.
    season_delta = int(season_value)
    new_season_score = _set_player_season_score(
        state,
        _get_player_season_score(state) + season_delta,
    )

    logs = pvp.setdefault("logs", {})
    log_id = str(int(time.time() * 1000))
    logs[log_id] = {
        "oppdata": _compact_pvp_snapshot(completed_opponent or {}),
        "medata": _build_player_medata(pvp),
        "win": win,
        "attack": True,
        "read": False,
        "rewarded": False,
        "ts": int(time.time()),
        "medal_gained": medal_gained,
    }
    _prune_pvp_logs(pvp)

    # Rebuild the shared seasonal leaderboard after the real player changes
    # Season Points; synthetic bot results are handled by the separate simulator.
    _sync_pvp_season_user(state)

    # Prepare the next opponent before responding. Keep this lifecycle step
    # intact: the client expects a fresh oppdata after a completed battle.
    _new_pvp_opponent(pvp)
    pvp["match_count"] = 0
    pvp["needs_new_opponent"] = False

    save_pvp_state(state)

    print()
    print("PvP battle finished:")
    print(f"  Win: {win}")
    print(f"  Enemies remaining: {enemies_remaining}")
    print(f"  Normal Medal change: {medal_gained:+d} -> {_get_player_pvp_medal(pvp)}")
    print(f"  Season Points change: {season_delta:+d} -> {new_season_score}")

    # Keep the existing ApiPvPInfo-shaped payload. public_payload() supplies
    # required empty dictionaries and strips server-only fields.
    return {"updated": {"pvp": _public_pvp_payload(pvp)}}


def handle_pvp_refresh_opponent(payload, request_json=None):
    """
    pvp.refresh_opponent

    Consume one of the three free refreshes, then serve a fresh bot from the
    rolling pool. No currency is charged.
    """
    state = load_pvp_state()
    pvp = get_pvp_object(state)
    _remember_pvp_identity(pvp, request_json or {})
    _record_player_pvp_activity(pvp)

    match_count = int(pvp.get("match_count", 0))
    if match_count >= PVP_MATCH_REFRESH_COUNT:
        raise ValueError("NotEnoughMatchRefreshCount")

    bot = _new_pvp_opponent(pvp)
    pvp["match_count"] = match_count + 1

    save_pvp_state(state)
    print(
        f"Refreshed PvP opponent: {bot['userid']} / {bot['username']} "
        f"(refresh {pvp['match_count']}/{PVP_MATCH_REFRESH_COUNT})"
    )
    return {"updated": {"pvp": _public_pvp_payload(pvp)}}


def handle_pvp_claim_log_reward(payload):
    """Compatibility entry point for the PvP log-reward API."""
    state = load_pvp_state()
    return _PVP_SERVICE.claim_log_reward(state, payload)


def handle_pvp_set_log_read_flags(payload):
    """Compatibility entry point for the PvP log-read API."""
    state = load_pvp_state()
    return _PVP_SERVICE.set_log_read_flags(state, payload)


def handle_pvp_claim_season_reward(payload):
    """
    pvp.claim_season_reward

    Consume the previous-season reward entitlement and mark the corresponding
    season-history entry as rewarded.
    """
    state = load_pvp_state()
    updated = state.setdefault("updated", {})
    previous = updated.get("pvp_season_user_prev")

    if previous is None:
        # Match the game's "Already given" behaviour when no previous
        # season reward record is available.
        raise ValueError("Already given")

    # The previous-season entitlement is consumed by the claim. Also mark
    # the corresponding season-history entry as rewarded so that returning
    # to the Seasons screen does not show the claim button again.
    # Ensure older saves also have a history row before consuming the
    # entitlement, then retain that row permanently as rewarded.
    _record_pvp_season_history(updated, previous)
    previous_season = previous.get("season", {})
    previous_season_id = previous_season.get("seasonid") if isinstance(previous_season, dict) else None
    if previous_season_id is not None:
        season_logs = updated.setdefault("pvp_season_logs", {})
        history_key = str(previous_season_id)
        history_entry = season_logs.get(history_key)
        if isinstance(history_entry, dict):
            history_entry["rewarded"] = True

    updated["pvp_season_user_prev"] = None
    save_pvp_state(state)

    return {
        "updated": {
            "pvp_season_user_prev": previous
        }
    }


# ----------------------------------------------------------------------
# Faction event endpoint
# ----------------------------------------------------------------------

def handle_event_faction_get_points(_payload):
    """Keep the client endpoint registered but report that it is unsupported."""
    raise NotImplementedError(
        "Faction event points are not implemented by this preservation server"
    )


# ----------------------------------------------------------------------
# Command dispatcher
# ----------------------------------------------------------------------

def handle_command(cmd, payload, request_json):
    """Dispatch one API command."""

    if cmd == "server.get_time":
        return handle_get_time()

    if cmd == "user.get_account_data":
        return _ACCOUNT_SERVICE.handle_get_account_data()

    if cmd == "user.save_account_data":
        return _ACCOUNT_SERVICE.handle_save_account_data(payload)

    if cmd == "user.get_chat_token":
        return _ACCOUNT_SERVICE.handle_get_chat_token(request_json)

    if cmd == "store.get":
        return _STORE_SERVICE.handle_store_get()

    if cmd == "pvp.get":
        return handle_pvp_get(request_json)

    if cmd == "pvp.get_season":
        return handle_pvp_get_season(request_json)

    if cmd == "pvp.get_season_lb":
        return handle_pvp_get_season_lb(request_json)

    if cmd == "pvp.start":
        return handle_pvp_start(payload, request_json)

    if cmd == "pvp.finish":
        return handle_pvp_finish(payload, request_json)

    if cmd == "pvp.refresh_opponent":
        return handle_pvp_refresh_opponent(payload, request_json)

    if cmd == "pvp.claim_log_reward":
        return handle_pvp_claim_log_reward(payload)

    if cmd == "pvp.set_log_read_flags":
        return handle_pvp_set_log_read_flags(payload)

    if cmd == "pvp.claim_season_reward":
        return handle_pvp_claim_season_reward(payload)

    if cmd == "event_faction.get_points":
        return handle_event_faction_get_points(payload)

    if cmd == "alliance.get":
        return _ALLIANCE_SERVICE.handle_alliance_get(request_json)

    if cmd == "alliance.create":
        return _ALLIANCE_SERVICE.handle_alliance_create(payload, request_json)

    if cmd == "alliance.leave":
        return _ALLIANCE_SERVICE.handle_alliance_leave(request_json)

    if cmd == "alliance.search":
        return _ALLIANCE_SERVICE.handle_alliance_search(payload, request_json)

    if cmd == "alliance.join":
        return _ALLIANCE_SERVICE.handle_alliance_join(payload, request_json)

    if cmd == "alliance.request_join":
        return _ALLIANCE_SERVICE.handle_alliance_request_join(payload, request_json)

    if cmd == "alliance.get_members":
        return _ALLIANCE_SERVICE.handle_alliance_get_members(payload, request_json)

    if cmd == "alliance.accept":
        return _ALLIANCE_SERVICE.handle_alliance_accept(payload, request_json)
    if cmd == "alliance.reject":
        return _ALLIANCE_SERVICE.handle_alliance_reject(payload, request_json)

    if cmd == "alliance.edit":
        return _ALLIANCE_SERVICE.handle_alliance_edit(payload, request_json)

    if cmd == "alliance.get_activity_logs":
        return _ALLIANCE_SERVICE.handle_alliance_get_logs(request_json)

    if cmd == "alliance.add_activity_log":
        return _ALLIANCE_SERVICE.handle_alliance_add_activity_log(payload, request_json)

    if cmd == "alliance.set_position":
        return _ALLIANCE_SERVICE.handle_alliance_set_position(payload, request_json)

    if cmd == "alliance.kickout":
        return _ALLIANCE_SERVICE.handle_alliance_kickout(payload, request_json)

    if cmd == "alliance.mute_user":
        return _ALLIANCE_SERVICE.handle_alliance_mute_user(payload, request_json)

    if cmd == "alliance.unmute_user":
        return _ALLIANCE_SERVICE.handle_alliance_unmute_user(payload, request_json)

    if cmd == "alliance.mute_user_for_all":
        return _ALLIANCE_SERVICE.handle_alliance_mute_user_for_all(payload, request_json)

    if cmd == "alliance.unmute_user_for_all":
        return _ALLIANCE_SERVICE.handle_alliance_unmute_user_for_all(payload, request_json)

    if cmd == "alliance.start_battle":
        return _ALLIANCE_SERVICE.handle_alliance_start_battle(payload, request_json)

    if cmd == "alliance.finish_battle":
        return _ALLIANCE_SERVICE.handle_alliance_finish_battle(payload, request_json)

    if cmd == "alliance.claim_reward":
        return _ALLIANCE_SERVICE.handle_alliance_claim_reward(payload, request_json)

    if cmd == "alliance.set_focus_nodeid":
        return _ALLIANCE_SERVICE.handle_alliance_set_focus(payload, request_json)

    raise NotImplementedError(
        f"Command not implemented: {cmd}"
    )


# ----------------------------------------------------------------------
# HTTP endpoint
# ----------------------------------------------------------------------

@app.route("/", methods=["POST"])
def api_request():

    request_started = time.perf_counter()
    raw_body = request.get_data(as_text=True)
    request_json = None
    cmd = "<unknown>"
    userid = "<unknown>"

    try:
        # Requests are received as plaintext JSON.
        # ServerCallEncryption is not used by this server.

        plaintext = raw_body

        request_json = json.loads(plaintext)

        cmd = request_json.get("cmd") or "<unknown>"
        payload = request_json.get("payload") or {}
        userid = str(request_json.get("userid") or request_json.get("user_id") or "<unknown>")

        request_bytes = len(raw_body.encode("utf-8"))
        payload_keys = (
            ",".join(sorted(str(k) for k in payload.keys()))
            if isinstance(payload, dict) else ""
        )
        print(f"[REQ] {cmd}  ({request_bytes} bytes)")
        _append_transaction_log(
            f"REQUEST cmd={cmd} userid=<redacted> bytes={request_bytes} "
            f"payload_keys={payload_keys}"
        )

        if not cmd:
            raise ValueError("Request has no cmd")

        response_payload = handle_command(
            cmd,
            payload,
            request_json,
        )

        response_json = success_response(
            cmd,
            response_payload,
        )

    except NotImplementedError as exc:

        cmd = (
            request_json.get("cmd", "<unknown>")
            if "request_json" in locals()
            else "<unknown>"
        )

        print(f"[ERROR] {cmd}: UNIMPLEMENTED: {exc}")

        response_json = error_response(
            cmd,
            404,
            str(exc),
        )

    except Exception as exc:

        cmd = (
            request_json.get("cmd", "<unknown>")
            if "request_json" in locals()
            else "<unknown>"
        )

        print(f"[ERROR] {cmd}: {type(exc).__name__}: {exc}")

        response_json = error_response(
            cmd,
            1,
            str(exc),
        )

    # Record broad game-client activity after command handling. The timestamp is
    # throttled to one disk write per five minutes and lets synthetic PvP pause
    # after the player stops using the game, not merely after they leave PvP.
    _record_client_activity()

    # --------------------------------------------------------------
    # Return plaintext JSON.
    # --------------------------------------------------------------

    response_plaintext = json.dumps(
        response_json,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    elapsed_ms = (time.perf_counter() - request_started) * 1000.0
    errorcode = response_json.get("errorcode", "?") if isinstance(response_json, dict) else "?"
    error_value = response_json.get("error") if isinstance(response_json, dict) else None
    response_bytes = len(response_plaintext.encode("utf-8"))

    # Record the actual API-level error fields, not merely the server's HTTP
    # status.  These are the fields RemoteServer.SendRequest<T>() consumes
    # before it calls AsyncResult.Complete() or Fail().
    if error_value is None:
        error_text = "<null>"
    else:
        error_text = str(error_value).replace("\n", "\\n")
    status_text = "OK" if errorcode == 0 else f"ERROR {errorcode}: {error_text}"
    print(f"[RES] {cmd}  {status_text}  ({response_bytes} bytes, {elapsed_ms:.1f} ms)")
    _append_transaction_log(
        f"RESPONSE cmd={cmd} http=200 errorcode={errorcode} "
        f"error={error_text} bytes={response_bytes} elapsed_ms={elapsed_ms:.1f}"
    )

    return Response(
        response_plaintext,
        status=200,
        content_type="application/json",
    )


# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------

if __name__ == "__main__":

    print("=" * 70)
    print("Star Trek Legends Preservation Server")
    print("=" * 70)

    _log_server_startup_banner()
    print(f"Launcher option — run game on Steam: {'enabled' if LAUNCH_GAME_ON_STEAM else 'disabled'}")
    print(f"Launcher option — exit GUI when game quits: {'enabled' if EXIT_GUI_ON_GAME_QUIT else 'disabled'}")
    _append_transaction_log(f"Launcher option — run game on Steam: {'enabled' if LAUNCH_GAME_ON_STEAM else 'disabled'}")
    _append_transaction_log(f"Launcher option — exit GUI when game quits: {'enabled' if EXIT_GUI_ON_GAME_QUIT else 'disabled'}")
    _append_transaction_log("")

    print()
    print("Implemented API endpoints:")

    print()
    print("  SERVER")
    print("    server.get_time")
    print("      Provides the current server timestamp.")

    print()
    print("  PLAYER ACCOUNT")
    print("    user.get_account_data")
    print("      Retrieves the player's account data.")
    print("    user.save_account_data")
    print("      Handles account-save requests.")
    print("    user.get_chat_token")
    print("      Provides the token required for chat services.")

    print()
    print("  STORE")
    print("    store.get")
    print("      Provides the current store offers and rotation.")

    print()
    print("  PLAYER VS PLAYER")
    print("    pvp.get")
    print("      Retrieves the player's PvP state, opponents and battle history.")
    print("    pvp.get_season / pvp.get_season_lb")
    print("      Provides seasonal information and leaderboard data.")
    print("    pvp.start / pvp.finish")
    print("      Handles PvP battle setup and results.")
    print("    pvp.refresh_opponent")
    print("      Refreshes the available PvP opponent.")
    print("    pvp.claim_log_reward / pvp.set_log_read_flags")
    print("      Handles PvP battle-log rewards and read status.")
    print("    pvp.claim_season_reward")
    print("      Processes PvP season reward claims.")
    print("    - Canonical 3,000-entry PvP population in server/pvp_bots.json")
    print("    - 200 combat-ready bots shared by active matchmaking and passive defence")
    print("    - Shared active, passive and seasonal bot identities")
    print("    - Bounded bot-versus-bot active-PvP simulation with human rank protection")
    print(f"    - {PVP_PASSIVE_DEFENSE_MAX_PER_DAY} passive defence logs per UTC calendar day; human Medals and Season Points unchanged")
    print(f"    - Client PvP history: all pending passive wins plus latest {PVP_CLIENT_ACTIVE_HISTORY_LIMIT} active battles")
    print(f"    - Server PvP history: latest {PVP_SERVER_RESOLVED_HISTORY_LIMIT} resolved logs; unread and pending logs protected")

    print()
    print("  ALLIANCE")
    print("    alliance.get / alliance.create / alliance.leave")
    print("      Retrieves, creates and leaves Alliances.")
    print("    alliance.search / alliance.join / alliance.request_join")
    print("      Handles Alliance discovery and membership requests.")
    print("    alliance.get_members / alliance.accept / alliance.reject")
    print("      Manages Alliance membership and applications.")
    print("    alliance.edit / alliance.set_position / alliance.kickout")
    print("      Handles Alliance settings and member management.")
    print("    alliance.get_activity_logs / alliance.add_activity_log")
    print("      Retrieves and records Alliance activity.")
    print("    alliance.mute_user / alliance.unmute_user")
    print("    alliance.mute_user_for_all / alliance.unmute_user_for_all")
    print("      Handles Alliance member muting.")
    print("    alliance.start_battle / alliance.finish_battle")
    print("      Handles Alliance raid battles and progress.")
    print("    alliance.claim_reward")
    print("      Processes Alliance raid reward claims.")
    print("    alliance.set_focus_nodeid")
    print("      Sets the selected Alliance raid node.")

    print()
    print("  REGISTERED BUT UNSUPPORTED")
    print("    event_faction.get_points")
    print("      Retained as an endpoint, but returns an unsupported-command error.")

    print()
    print("Account file:")
    print(f"  {ACCOUNT_FILE}")

    # A missing account is ambiguous: it can mean a deliberately fresh install,
    # or it can mean the preservation save was pointed at the wrong directory.
    # Never silently treat the latter as a new player.
    if not _prepare_startup_save_mode():
        raise SystemExit(0)

    # Registry protection is independent of server JSON state. If a game
    # registry save exists, both backups must succeed before the API starts.
    try:
        from registry_backups import create_startup_backups
        registry_backup_result = create_startup_backups()
        if registry_backup_result.get("registry_present") is True:
            for backup_warning in registry_backup_result.get("warnings", []):
                print(f"ERROR: {backup_warning}")
                _append_transaction_log(f"REGISTRY BACKUP ERROR: {backup_warning}")
            if (
                registry_backup_result.get("warnings")
                or not registry_backup_result.get("permanent")
                or not registry_backup_result.get("rolling")
            ):
                raise RuntimeError(
                    "A required registry backup is missing or incomplete. "
                    "The preservation server will not start."
                )
            print(f"Permanent registry backup: {registry_backup_result['permanent']}")
            print(f"Rolling registry backup: {registry_backup_result['rolling']}")
        elif registry_backup_result.get("registry_present") is False:
            print("No game registry save exists; registry backup is not applicable.")
            _append_transaction_log(
                "REGISTRY BACKUP: skipped because no Star Trek Legends registry save exists"
            )
        else:
            raise RuntimeError(
                "; ".join(registry_backup_result.get("warnings", []))
                or "The Star Trek Legends registry could not be verified."
            )
    except Exception as backup_error:
        message = f"REGISTRY BACKUP ERROR: {backup_error}"
        print(f"ERROR: {message}")
        _append_transaction_log(message)
        raise SystemExit(1)

    _ACCOUNT_SERVICE.initialise_player_data()
    fresh_player_mode = not os.path.exists(ACCOUNT_FILE)
    _ACCOUNT_SERVICE.set_fresh_player_mode(fresh_player_mode)

    # Record this lifecycle before Flask accepts requests.
    startup_state, startup_ts, previous_shutdown_ts = _record_server_startup()

    # Catch the persistent PvP season up using the same server lifecycle
    # timestamp used for offline simulation.  This means a server that is
    # restarted after weeks or months still lands on the correct 14-day season.
    _ensure_current_pvp_season(startup_ts)

    # IMPORTANT: passive PvP is processed BEFORE Flask starts when an
    # established preservation account exists. A first-time preservation
    # installation has no User object yet, so defer simulation until the
    # client has supplied and saved its first account snapshot.
    if fresh_player_mode:
        print("Initial preservation-account setup: PvP/Alliance background simulation deferred until the first save.")
        _append_transaction_log(
            "STARTUP initial preservation-account mode: PvP/Alliance background simulation deferred"
        )
    else:
        pvp_startup_state = load_pvp_state()
        startup_pvp = get_pvp_object(pvp_startup_state)
        startup_pruned = _prune_pvp_logs(startup_pvp)
        if startup_pruned:
            print(f"PvP history pruning: removed {startup_pruned} old resolved logs before simulation.")
        pvp_defence_changed = _simulate_daily_pvp_defenses(
            pvp_startup_state,
            startup_ts,
            previous_shutdown_ts,
        )
        startup_pruned_after_simulation = _prune_pvp_logs(get_pvp_object(pvp_startup_state))
        if startup_pruned_after_simulation:
            print(f"PvP history pruning: removed {startup_pruned_after_simulation} old resolved logs after simulation.")
        if pvp_defence_changed or startup_pruned or startup_pruned_after_simulation:
            save_pvp_state(pvp_startup_state)
        else:
            # Persist the startup timestamp even when no attacks were generated,
            # so repeated same-day restarts cannot replay the same interval.
            save_pvp_state(pvp_startup_state)
        # Synthetic active-PvP population advances only in small bounded batches
        # while the human has been active recently; no catch-up backlog is replayed.
        synthetic_changed = _simulate_synthetic_bot_battles(
            pvp_startup_state,
            startup_ts,
            force=True,
            battle_budget=PVP_SYNTHETIC_STARTUP_BATTLES,
        )
        if synthetic_changed:
            save_pvp_state(pvp_startup_state)
        pvp_defence_logs = get_pvp_object(pvp_startup_state).get("logs", {})
        pvp_defence_added = sum(
            1 for value in pvp_defence_logs.values()
            if isinstance(value, dict) and value.get("attack") is False
        )
        _append_transaction_log(
            f"PvP passive defence state ready before Flask; passive_logs_total={pvp_defence_added}"
        )

    # Alliance startup work is owned by the Alliance service.
    player_level = _player_level_for_pvp()
    _ALLIANCE_SERVICE.initialise_startup(
        fresh_player_mode=fresh_player_mode,
        player_level=player_level,
        previous_shutdown_ts=previous_shutdown_ts,
        startup_ts=startup_ts,
    )

    if fresh_player_mode:
        print("Alliance store rotation deferred until the first save.")
    else:
        _STORE_SERVICE.initialise_daily_rotation()

    print()
    print(f"Listening on http://{HOST}:{PORT}/")
    print()
    try:
        app.run(
            host=HOST,
            port=PORT,
            debug=False,
            threaded=True,
        )
    except KeyboardInterrupt:
        print()
        print("Server stopped by Ctrl+C.")
    finally:
        session_battles = int(PVP_SYNTHETIC_SESSION_STATS.get("battles", 0) or 0)
        if session_battles:
            print(f"Synthetic PvP session total: {session_battles} bot-vs-bot battles.")
        _record_server_shutdown()