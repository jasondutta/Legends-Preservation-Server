"""Alliance membership, bot progression and raid services."""

from __future__ import annotations

import datetime
import json
import os
import random
import threading
import time
from typing import Any, Callable


class AllianceService:
    """Own Alliance state, membership operations, simulated bots and raids."""

    ALLIANCE_ID = 1
    ALLIANCE_BOT_DAILY_ACTIVITY = True
    ALLIANCE_BOT_FOCUS_CHANCE = 0.70
    ALLIANCE_PARTICIPATION_TARGET = 150

    def __init__(
        self,
        *,
        state_file: str,
        bot_roster_file: str,
        archive_file: str,
        server_state_dir: str,
        transaction_log_file: str,
        save_lock: Any,
        log_lock: Any,
        player_data_provider: Callable[[], dict],
        decoder_provider: Callable[[], Any],
        bot_generator_provider: Callable[[], Any],
        bot_generator_lock: Any,
        record_bot_generation: Callable[[Any, dict, str], None],
        player_level_provider: Callable[[], int | None],
        pvp_state_store: Any,
        store_player_defense_snapshot: Callable[[dict, dict], None],
        append_transaction_log: Callable[[str], None],
        next_bot_name: Callable[[dict], tuple],
        unlock_level: int = 10,
        bot_power_modifier: float = 1.0,
    ) -> None:
        self._state_file = os.fspath(state_file)
        self._bot_roster_file = os.fspath(bot_roster_file)
        self._archive_file = os.fspath(archive_file)
        self._server_state_dir = os.fspath(server_state_dir)
        self._transaction_log_file = os.fspath(transaction_log_file)
        self._save_lock = save_lock
        self._log_lock = log_lock
        self._player_data_provider = player_data_provider
        self._decoder_provider = decoder_provider
        self._bot_generator_provider = bot_generator_provider
        self._bot_generator_lock = bot_generator_lock
        self._record_bot_generation = record_bot_generation
        self._player_level_provider = player_level_provider
        self._pvp_state_store = pvp_state_store
        self._store_player_defense_snapshot = store_player_defense_snapshot
        self._append_transaction_log = append_transaction_log
        self._next_bot_name = next_bot_name
        self._alliance_rewards_cache = None
        self._alliance_rewards_lock = threading.Lock()
        self._alliance_raid_definitions_cache = None
        self._alliance_raid_definitions_lock = threading.Lock()
        self._raid_node_ids_cache = None
        self._raid_node_ids_lock = threading.Lock()
        self._unlock_level = int(unlock_level)
        self._bot_power_modifier = float(bot_power_modifier)

    # ------------------------------------------------------------------
    # General helpers and Alliance state
    # ------------------------------------------------------------------

    def initialise_startup(
        self,
        fresh_player_mode: bool,
        player_level: int | None,
        previous_shutdown_ts: int | None,
        startup_ts: int,
    ) -> None:
        """Prepare saved Alliance bots, raid rotation and offline activity."""
        if fresh_player_mode:
            print("Alliance skipped: fresh player has not created a save yet.")
            self._append_transaction_log("Alliance skipped at startup: fresh-player mode")
            return

        if player_level is None:
            print("Alliance skipped: player level is not yet available.")
            self._append_transaction_log(
                "Alliance skipped at startup: player level is not yet available"
            )
            return

        if player_level < self._unlock_level:
            print(
                f"Alliance skipped: player level {player_level} is below "
                f"unlock level {self._unlock_level}."
            )
            self._append_transaction_log(
                f"Alliance skipped at startup: player level {player_level} < {self._unlock_level}"
            )
            return

        state = self._load_alliance_state()
        if not isinstance(state, dict) or not isinstance(state.get("alliance"), dict):
            print("Alliance skipped: no Alliance has been created by this player.")
            self._append_transaction_log("Alliance skipped at startup: no saved Alliance")
            return

        # Refresh progression records without changing Alliance membership.
        if self._sync_alliance_bot_roster(state):
            self._save_alliance_state(state)

        # Rotate first so offline activity applies to the raid the player sees.
        self._check_alliance_raid_rotation(state, startup_ts)
        self._initialise_daily_alliance_activity(previous_shutdown_ts, startup_ts)

    def _alliance_bot_activity_date(self):
        """Return the UTC calendar date used to prevent duplicate startup runs."""
        return datetime.datetime.now(datetime.timezone.utc).date().isoformat()

    # ------------------------------------------------------------------
    # Raid definitions, node progress and weekly rotation
    # ------------------------------------------------------------------


    def _raid_participation_total(self, raid):
        """Return participation earned in the current raid.

        The current raid's node_points are authoritative for the aggregate raid
        progress.  This avoids carrying an old raid's member-participation total
        into a newly selected raid when testing or repairing preserved state.
        """
        return sum(
            int(points)
            for points in raid.get("node_points", {}).values()
            if isinstance(points, (int, float))
        )


    def _choose_bot_raid_node(self, raid, rng):
        """Choose an unfinished node from the current raid using Focus behaviour."""
        node_points = raid.get("node_points", {})
        nodes = list(node_points.keys())
        if not nodes:
            print(f"Warning: current raid {raid.get('raidid')!r} has no node_points; skipping bot attack.")
            return None

        requirements = self._raid_node_requirements_for_id(raid.get("raidid"))
        if set(nodes) != set(requirements):
            print(
                f"Warning: raid {raid.get('raidid')!r} node_points do not match "
                "its decoded definition; skipping bot attack."
            )
            return None

        unfinished = [
            nodeid for nodeid in nodes
            if int(node_points.get(nodeid, 0)) < requirements[nodeid]
        ]

        if unfinished:
            focus = raid.get("focus_nodeid")
            if focus in unfinished and rng.random() < self.ALLIANCE_BOT_FOCUS_CHANCE:
                return focus

            alternatives = [nodeid for nodeid in unfinished if nodeid != focus]
            if alternatives:
                return rng.choice(alternatives)
            return unfinished[0]

        # All current nodes are complete. Focus no longer matters; continue
        # attacking random current nodes until the participation target is reached.
        return rng.choice(nodes)


    def _load_alliance_raid_rewards(self):
        """Decode and cache Alliance raid reward thresholds and currency amounts."""
        if self._alliance_rewards_cache is not None:
            return dict(self._alliance_rewards_cache)

        with self._alliance_rewards_lock:
            if self._alliance_rewards_cache is not None:
                return dict(self._alliance_rewards_cache)

            try:
                decoded = self._decoder_provider().decode("GSAllianceRaidReward")
            except Exception as exc:
                raise RuntimeError(
                    "Could not decode GSAllianceRaidReward from the local game bindata. "
                    "Check LEGENDS_BINDATA_PATH and the installed game files."
                ) from exc

            if not isinstance(decoded, dict):
                raise TypeError(
                    "GSAllianceRaidReward decoded to an unexpected structure: "
                    f"{type(decoded).__name__}; expected a dictionary."
                )

            rewards = {}
            for reward_id, details in decoded.items():
                if (not isinstance(reward_id, str) or not reward_id
                        or not isinstance(details, dict)):
                    raise TypeError(
                        "GSAllianceRaidReward contains an invalid reward dictionary entry."
                    )

                record_id = details.get("id")
                if record_id != reward_id:
                    raise ValueError(
                        f"GSAllianceRaidReward key {reward_id!r} does not match "
                        f"its record ID {record_id!r}."
                    )

                required = details.get("pointsRequired")
                if (not isinstance(required, (int, float)) or isinstance(required, bool)
                        or int(required) != required or int(required) <= 0):
                    raise ValueError(
                        f"GSAllianceRaidReward entry {reward_id!r} has an invalid "
                        "pointsRequired value."
                    )

                reward = details.get("reward")
                all_items = reward.get("AllItems") if isinstance(reward, dict) else None
                if not isinstance(all_items, dict) or len(all_items) != 1:
                    raise ValueError(
                        f"GSAllianceRaidReward entry {reward_id!r} must contain "
                        "exactly one AllItems reward value."
                    )

                amount = next(iter(all_items.values()))
                if (not isinstance(amount, (int, float)) or isinstance(amount, bool)
                        or int(amount) != amount or int(amount) <= 0):
                    raise ValueError(
                        f"GSAllianceRaidReward entry {reward_id!r} has an invalid "
                        "Alliance Currency amount."
                    )

                rewards[reward_id] = (int(required), int(amount))

            if not rewards:
                raise ValueError(
                    "GSAllianceRaidReward decoded successfully but contained no usable rewards."
                )

            self._alliance_rewards_cache = rewards
            print(
                "Alliance raid rewards loaded from bindata: "
                f"{len(rewards)} rewards."
            )
            return dict(rewards)


    def _current_week_start_ts(self):
        """Return Monday 00:00:00 UTC, matching the game's cur_week_ts format."""
        now = datetime.datetime.now(datetime.timezone.utc)
        monday = (now - datetime.timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return int(monday.timestamp())


    def _raid_rotation_state(self, state):
        """Return the persistent 20-week rotation state from the alliance file."""
        rotation = state.setdefault("raid_rotation", {})
        return rotation


    def _raid_family(self, raid_id):
        """Return the family encoded in a shipped raid ID."""
        parts = str(raid_id or "").split("_", 2)
        if len(parts) == 3 and parts[0] == "Raid":
            return parts[1]
        return "unknown"


    def _new_raid_rotation(self, rng, previous_raid_id=None):
        """Create a shuffled cycle with no adjacent raids from the same family."""
        raids = list(self._load_alliance_raid_definitions())
        if not raids:
            raise RuntimeError("No Alliance raid definitions were found in bindata.")

        for _ in range(10000):
            rng.shuffle(raids)
            if previous_raid_id and self._raid_family(raids[0]) == self._raid_family(previous_raid_id):
                continue
            if all(self._raid_family(raids[i]) != self._raid_family(raids[i - 1])
                   for i in range(1, len(raids))):
                return raids
        raise RuntimeError("Could not construct a raid rotation without adjacent matching families.")


    def _load_alliance_raid_definitions(self):
        """Decode and cache only raid node groups and requirements from bindata."""
        if self._alliance_raid_definitions_cache is not None:
            return dict(self._alliance_raid_definitions_cache)

        with self._alliance_raid_definitions_lock:
            if self._alliance_raid_definitions_cache is not None:
                return dict(self._alliance_raid_definitions_cache)

            try:
                decoded = self._decoder_provider().decode("GSAllianceRaid")
            except Exception as exc:
                raise RuntimeError(
                    "Could not decode GSAllianceRaid from the local game bindata. "
                    "Check LEGENDS_BINDATA_PATH and the installed game files."
                ) from exc

            if not isinstance(decoded, dict):
                raise TypeError(
                    "GSAllianceRaid decoded to an unexpected structure: "
                    f"{type(decoded).__name__}; expected a dictionary."
                )

            definitions = {}
            for raid_id, details in decoded.items():
                if not isinstance(raid_id, str) or not raid_id or not isinstance(details, dict):
                    raise TypeError("GSAllianceRaid contains an invalid raid dictionary entry.")

                record_id = details.get("id")
                if record_id != raid_id:
                    raise ValueError(
                        f"GSAllianceRaid key {raid_id!r} does not match its record ID "
                        f"{record_id!r}."
                    )

                nodes = details.get("nodes")
                if not isinstance(nodes, (list, tuple)) or not nodes:
                    raise ValueError(
                        f"GSAllianceRaid entry {raid_id!r} has no usable node definitions."
                    )

                parsed_nodes = []
                for node in nodes:
                    if not isinstance(node, dict):
                        raise TypeError(
                            f"GSAllianceRaid entry {raid_id!r} contains an invalid node record."
                        )
                    group_id = node.get("powerupGroup")
                    requirement = node.get("requirement")
                    if not isinstance(group_id, str) or not group_id:
                        raise ValueError(
                            f"GSAllianceRaid entry {raid_id!r} contains a node without powerupGroup."
                        )
                    if (not isinstance(requirement, (int, float))
                            or isinstance(requirement, bool) or int(requirement) <= 0):
                        raise ValueError(
                            f"GSAllianceRaid entry {raid_id!r} has an invalid requirement "
                            f"for node group {group_id!r}."
                        )
                    parsed_nodes.append((group_id, int(requirement)))

                definitions[raid_id] = tuple(parsed_nodes)

            if not definitions:
                raise ValueError("GSAllianceRaid decoded successfully but contained no usable raids.")

            self._alliance_raid_definitions_cache = definitions
            print(
                "Alliance raid definitions loaded from bindata: "
                f"{len(definitions)} raids."
            )
            return dict(definitions)


    def _load_raid_node_ids(self):
        """Decode and cache Alliance raid node-to-Powerup IDs in memory."""
        if self._raid_node_ids_cache is not None:
            return dict(self._raid_node_ids_cache)

        with self._raid_node_ids_lock:
            if self._raid_node_ids_cache is not None:
                return dict(self._raid_node_ids_cache)

            try:
                powerups = self._decoder_provider().decode("GSAllianceRaidPowerup")
            except Exception as exc:
                raise RuntimeError(
                    "Could not decode GSAllianceRaidPowerup from the local game "
                    "bindata. Check LEGENDS_BINDATA_PATH and the installed game files."
                ) from exc

            if not isinstance(powerups, dict):
                raise TypeError(
                    "GSAllianceRaidPowerup decoded to an unexpected structure: "
                    f"{type(powerups).__name__}; expected a dictionary."
                )

            mapping = {}
            for powerup_id, details in powerups.items():
                if not isinstance(details, dict):
                    continue
                group_id = details.get("groupId")
                if isinstance(group_id, str) and group_id:
                    mapping[group_id] = str(powerup_id)

            if not mapping:
                raise ValueError(
                    "GSAllianceRaidPowerup decoded successfully but contained no "
                    "usable groupId-to-Powerup mappings."
                )

            self._raid_node_ids_cache = mapping
            print(
                "Alliance raid Powerup mappings loaded from bindata: "
                f"{len(mapping)} node groups."
            )
            return dict(mapping)


    def _raid_node_requirements_for_id(self, raid_id):
        """Return concrete node IDs and their point requirements for one raid."""
        definitions = self._load_alliance_raid_definitions()
        nodes = definitions.get(raid_id)
        if nodes is None:
            raise ValueError(f"Unknown Alliance raid ID: {raid_id!r}")

        mapping = self._load_raid_node_ids()
        requirements = {}
        missing = []
        for group_id, requirement in nodes:
            node_id = mapping.get(group_id)
            if node_id is None:
                missing.append(group_id)
                continue
            if node_id in requirements:
                raise ValueError(
                    f"Raid {raid_id!r} resolves multiple node groups to Powerup ID {node_id!r}."
                )
            requirements[node_id] = requirement

        if missing:
            raise ValueError(
                f"No concrete Powerup ID mapping for raid {raid_id}: {', '.join(missing)}. "
                "Check that the local bindata contains GSAllianceRaidPowerup."
            )
        return requirements


    def _ensure_alliance_raid_node_state(self, raid):
        """Keep persisted node progress aligned with the raid ID's decoded nodes."""
        requirements = self._raid_node_requirements_for_id(raid.get("raidid"))
        current = raid.get("node_points")
        if isinstance(current, dict) and set(current) == set(requirements):
            if raid.get("focus_nodeid") in requirements or raid.get("focus_nodeid") is None:
                return False
            raid["focus_nodeid"] = None
            return True

        current = current if isinstance(current, dict) else {}
        raid["node_points"] = {
            node_id: max(0, int(current.get(node_id, 0)))
            if isinstance(current.get(node_id, 0), (int, float))
            and not isinstance(current.get(node_id, 0), bool)
            else 0
            for node_id in requirements
        }
        if raid.get("focus_nodeid") not in requirements:
            raid["focus_nodeid"] = None
        return True


    def _reset_alliance_raid_for_week(self, raid, raid_id, week_ts):
        """Replace weekly raid progress with a fresh instance of raid_id."""
        requirements = self._raid_node_requirements_for_id(raid_id)
        if not requirements:
            raise ValueError(f"Cannot create raid {raid_id!r}: no node mapping exists.")

        raid.clear()
        raid.update({
            "raidid": raid_id,
            "create_ts": int(time.time()),
            "cur_week_ts": int(week_ts),
            "cur_week": 0,
            "focus_nodeid": None,
            "participated": {},
            "node_points": {node_id: 0 for node_id in requirements},
        })



    def _clear_weekly_raid_rewards(self, alliance):
        """Raid reward claims belong to the completed weekly raid."""
        alliance["rewarded_rewardids"] = {}


    def _check_alliance_raid_rotation(self, state, startup_ts=None):
        """Apply the bindata-backed raid rotation after offline bot activity is complete."""
        if startup_ts is None:
            startup_ts = int(time.time())
        current_week_ts = self._current_week_start_ts()
        alliance = state["alliance"]
        raid = alliance.setdefault("raid", {})
        rotation = self._raid_rotation_state(state)

        import random
        rng = random.SystemRandom()

        raid_ids = list(self._load_alliance_raid_definitions())
        rotation_size = len(raid_ids)
        stored_raids = rotation.get("raids")
        stored_index = rotation.get("index")
        rotation_invalid = (
            not isinstance(stored_raids, list)
            or len(stored_raids) != rotation_size
            or not all(isinstance(item, str) for item in stored_raids)
            or set(stored_raids) != set(raid_ids)
            or not isinstance(stored_index, int)
            or isinstance(stored_index, bool)
            or not 0 <= stored_index < rotation_size
        )

        # First run/migration: create a complete cycle from the raid definitions
        # shipped in bindata. Preserve an existing raid if it belongs to this week.
        if rotation_invalid:
            existing_raid = raid.get("raidid")
            raids = self._new_raid_rotation(rng)
            if existing_raid in raids and raid.get("cur_week_ts") == current_week_ts:
                raids.remove(existing_raid)
                raids.insert(0, existing_raid)
                if any(self._raid_family(raids[i]) == self._raid_family(raids[i - 1])
                       for i in range(1, len(raids))):
                    remainder = [item for item in raids if item != existing_raid]
                    for _ in range(10000):
                        rng.shuffle(remainder)
                        candidate = [existing_raid] + remainder
                        if all(self._raid_family(candidate[i]) != self._raid_family(candidate[i - 1])
                               for i in range(1, len(candidate))):
                            raids = candidate
                            break
                    else:
                        raise RuntimeError(
                            "Could not repair preserved raid rotation without adjacent matching families."
                        )

            rotation["raids"] = raids
            rotation["index"] = 0
            rotation["cycle"] = int(rotation.get("cycle", 0)) + 1
            rotation["current_week_ts"] = current_week_ts
            rotation["current_raid_id"] = raids[0]

            if raid.get("cur_week_ts") != current_week_ts or raid.get("raidid") != raids[0]:
                self._reset_alliance_raid_for_week(raid, raids[0], current_week_ts)
                self._clear_weekly_raid_rewards(alliance)
            elif self._ensure_alliance_raid_node_state(raid):
                print(f"Alliance raid {raid.get('raidid')!r}: repaired node progress keys.")

            self._save_alliance_state(state)
            print(
                f"Alliance raid rotation initialized: cycle {rotation['cycle']}, "
                f"week 1/{rotation_size} -> {raids[0]}"
            )
            return

        stored_week_ts = int(rotation.get("current_week_ts", raid.get("cur_week_ts", 0) or 0))
        if stored_week_ts == current_week_ts:
            index = int(rotation.get("index", 0))
            selected_raid = rotation["raids"][index]
            changed = False

            if rotation.get("current_raid_id") != selected_raid:
                rotation["current_raid_id"] = selected_raid
                changed = True

            if raid.get("raidid") != selected_raid:
                self._reset_alliance_raid_for_week(raid, selected_raid, current_week_ts)
                self._clear_weekly_raid_rewards(alliance)
                changed = True
            elif self._ensure_alliance_raid_node_state(raid):
                print(f"Alliance raid {selected_raid!r}: repaired node progress keys.")
                changed = True

            if changed:
                self._save_alliance_state(state)

            # The week has not changed, so preserve valid raid progress exactly.
            return

        if stored_week_ts > current_week_ts:
            # This can only happen if the computer clock was moved backwards.
            # Do not destroy the current raid state in that case.
            print(
                f"Alliance raid rotation skipped: stored week {stored_week_ts} "
                f"is newer than current week {current_week_ts}."
            )
            return

        weeks_elapsed = (current_week_ts - stored_week_ts) // 604800
        if weeks_elapsed < 1:
            return

        index = int(rotation.get("index", 0))
        cycle = int(rotation.get("cycle", 1))
        raids = list(rotation["raids"])

        for _ in range(weeks_elapsed):
            index += 1
            if index >= rotation_size:
                previous_raid = raids[-1] if raids else None
                raids = self._new_raid_rotation(rng, previous_raid)
                index = 0
                cycle += 1
                print(
                    f"Alliance raid rotation: {rotation_size}-week cycle exhausted; "
                    f"shuffled new cycle {cycle}."
                )

        selected_raid = raids[index]
        self._reset_alliance_raid_for_week(raid, selected_raid, current_week_ts)
        self._clear_weekly_raid_rewards(alliance)

        rotation["raids"] = raids
        rotation["index"] = index
        rotation["cycle"] = cycle
        rotation["current_week_ts"] = current_week_ts
        rotation["current_raid_id"] = selected_raid
        self._save_alliance_state(state)

        week_in_cycle = index + 1
        print(
            f"Alliance raid rotation: week {week_in_cycle}/{rotation_size}, "
            f"cycle {cycle} -> {selected_raid}"
        )


    # ------------------------------------------------------------------
    # General request identity and persistence
    # ------------------------------------------------------------------

    def _current_request_identity(self, request_json):
        """Return the online ID and username supplied by the game request."""
        userid = request_json.get("userid") or "local-player-1"
        username = request_json.get("gameplayerid") or "Local Player"
        return str(userid), str(username)


    def _user_level(self, user):
        """Extract a known level from the saved player profile, if available."""
        player = user.get("player") if isinstance(user, dict) else None
        value = player.get("level") if isinstance(player, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return int(value)
        return None


    def _load_alliance_state(self):
        if os.path.exists(self._state_file):
            with open(self._state_file, "r", encoding="utf-8") as f:
                return json.load(f)
        return None


    def _save_alliance_state(self, state):
        with self._save_lock:
            temp_file = self._state_file + ".tmp"
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(state, f, indent=2, ensure_ascii=False)
            os.replace(temp_file, self._state_file)


    # ------------------------------------------------------------------
    # Bot roster and progression
    # ------------------------------------------------------------------

    def _load_alliance_bot_roster(self):
        """Load the independent, persistent Alliance bot progression database."""
        if not os.path.exists(self._bot_roster_file):
            return {"schema_version": 1, "bots": {}}
        try:
            with open(self._bot_roster_file, "r", encoding="utf-8") as f:
                document = json.load(f)
            if not isinstance(document, dict):
                raise ValueError("root must be an object")
            bots = document.get("bots")
            if not isinstance(bots, dict):
                document["bots"] = {}
            document.setdefault("schema_version", 1)
            return document
        except (OSError, ValueError, TypeError) as exc:
            print("Warning: alliance_bots.json could not be read; rebuilding bot profiles: {}".format(exc))
            return {"schema_version": 1, "bots": {}}


    def _save_alliance_bot_roster(self, document):
        """Atomically save Alliance bot identities, power progression and raid history."""
        os.makedirs(self._server_state_dir, exist_ok=True)
        with self._save_lock:
            temp_file = self._bot_roster_file + ".tmp"
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(document, f, indent=2, ensure_ascii=False)
            os.replace(temp_file, self._bot_roster_file)


    def _sync_alliance_bot_roster(self, state):
        """Keep 29 persistent bot profiles progressing alongside the local player."""
        import random
        alliance = state.setdefault("alliance", {})
        members = alliance.setdefault("members", {})
        bot_members = {
            str(userid): member
            for userid, member in members.items()
            if str(userid).startswith("alliance-bot-") and isinstance(member, dict)
        }
        document = self._load_alliance_bot_roster()
        bots = document.setdefault("bots", {})
        user = self._player_data_provider()
        player_level = self._user_level(user)
        if player_level is None or player_level < self._unlock_level:
            return False
        player_power = self._player_team_power(user)
        previous_level_reference = document.get("player_level_reference")
        fallback_power_is_stale = (
            document.get("player_power_reference_source") == "level-derived-fallback"
            and previous_level_reference != int(player_level)
        )

        if player_power is None and (
            not document.get("player_power_reference") or fallback_power_is_stale
        ):
            # A level-derived native bot is a temporary calibration fallback. If
            # the saved account later exposes its actual team power, that replaces
            # this reference without resetting any Alliance bot history.
            try:
                generator = self._bot_generator_provider()
                with self._bot_generator_lock:
                    baseline = generator.generate_pvp_bot(
                        bot_number=9001,
                        player_level=player_level,
                        power_modifier=1.0,
                    )
                    self._record_bot_generation(generator, baseline, "alliance-power-baseline")
                document["player_power_reference"] = int(baseline.get("team_power", 0)) or None
                document["player_power_reference_source"] = "level-derived-fallback"
            except Exception as exc:
                print("Alliance bot power baseline unavailable: {}".format(exc))

        reference_power = player_power or document.get("player_power_reference")
        changed = False
        for userid, member in sorted(bot_members.items()):
            record = bots.get(userid)
            if not isinstance(record, dict):
                identity_rng = random.Random("alliance-bot-profile:" + userid)
                raid = alliance.get("raid", {})
                participation = raid.get("participated", {}).get(userid, {})
                prior_raid_attacks = int(participation.get("point", 0) or 0)
                prior_total_attacks = int(member.get("point", 0) or 0)
                raid_history = {}
                if raid.get("raidid") and prior_raid_attacks:
                    raid_history[str(raid["raidid"])] = prior_raid_attacks
                record = {
                    "userid": userid,
                    "power_ratio": round(identity_rng.uniform(0.90, 1.10), 4),
                    "level_offset": identity_rng.randint(-2, 2),
                    "attacks_total": max(prior_total_attacks, prior_raid_attacks),
                    "node_attacks": {},
                    "raid_history": raid_history,
                    "last_attack_ts": int(participation.get("ts", 0) or 0),
                    "last_nodeid": participation.get("last_nodeid"),
                    "migrated_from_alliance_state": True,
                }
                bots[userid] = record
                changed = True

            username = str(member.get("username") or userid)
            if record.get("username") != username:
                record["username"] = username
                changed = True

            bot_level = max(1, int(player_level) + int(record.get("level_offset", 0)))
            if record.get("level") != bot_level:
                record["level"] = bot_level
                changed = True
            if member.get("level") != bot_level:
                member["level"] = bot_level
                changed = True

            if reference_power:
                bot_power = max(1, round(int(reference_power) * float(record.get("power_ratio", 1.0))))
                if record.get("power") != bot_power:
                    record["power"] = bot_power
                    changed = True
                if record.get("power_reference") != int(reference_power):
                    record["power_reference"] = int(reference_power)
                    changed = True
                source = "player-account" if player_power else document.get("player_power_reference_source", "level-derived-fallback")
                if record.get("power_reference_source") != source:
                    record["power_reference_source"] = source
                    changed = True

            defaults = {
                "power_ratio": 1.0,
                "level_offset": 0,
                "attacks_total": 0,
                "node_attacks": {},
                "raid_history": {},
                "last_attack_ts": 0,
                "last_nodeid": None,
            }
            for key, default in defaults.items():
                if key not in record:
                    record[key] = default
                    changed = True

        if player_power:
            if document.get("player_power_reference") != int(player_power):
                document["player_power_reference"] = int(player_power)
                changed = True
            if document.get("player_power_reference_source") != "player-account":
                document["player_power_reference_source"] = "player-account"
                changed = True
        if document.get("player_level_reference") != int(player_level):
            document["player_level_reference"] = int(player_level)
            changed = True

        # Keep only profiles corresponding to the currently preserved 29 members.
        for userid in list(bots):
            if userid not in bot_members:
                bots.pop(userid, None)
                changed = True

        if changed:
            self._save_alliance_bot_roster(document)
        return changed


    def _record_alliance_bot_attacks(self, raid_id, attack_events):
        """Persist bot raid activity independently of alliance_local.json."""
        if not attack_events:
            return
        document = self._load_alliance_bot_roster()
        bots = document.setdefault("bots", {})
        raid_key = str(raid_id or "unknown-raid")
        for userid, nodeid, attack_ts in attack_events:
            record = bots.get(str(userid))
            if not isinstance(record, dict):
                continue
            record["attacks_total"] = int(record.get("attacks_total", 0)) + 1
            node_attacks = record.setdefault("node_attacks", {})
            node_attacks[str(nodeid)] = int(node_attacks.get(str(nodeid), 0)) + 1
            raid_history = record.setdefault("raid_history", {})
            raid_history[raid_key] = int(raid_history.get(raid_key, 0)) + 1
            record["last_attack_ts"] = int(attack_ts)
            record["last_nodeid"] = str(nodeid)
        self._save_alliance_bot_roster(document)


    # ------------------------------------------------------------------
    # Alliance creation and membership state
    # ------------------------------------------------------------------

    def _make_alliance_state(self, request_json, payload):
        """Create a new local Alliance only after an explicit alliance.create call."""
        user = self._player_data_provider()
        userid, username = self._current_request_identity(request_json)
        level = self._user_level(user)
        if level is None:
            raise ValueError(
                "Alliance creation requires a known player level. "
                "The game must supply the level before an Alliance can be created."
            )
        if level < self._unlock_level:
            raise ValueError(
                "Alliance creation unlocks at account level {}".format(self._unlock_level)
            )

        name = str(payload.get("name") or "").strip()
        alliance_type = str(payload.get("type") or "public").strip().lower()
        emblem = str(payload.get("emblem") or "").strip()
        try:
            min_level = int(payload.get("min_level", 0))
        except (TypeError, ValueError):
            raise ValueError("Alliance minimum level must be an integer")

        if not name:
            raise ValueError("Alliance name cannot be empty")
        if alliance_type not in {"public", "private"}:
            raise ValueError("Alliance type must be public or private")
        if min_level < 0:
            raise ValueError("Alliance minimum level cannot be negative")
        if not emblem:
            raise ValueError("Alliance emblem cannot be empty")

        now = int(time.time())
        members = {
            userid: {
                "username": username,
                "create_ts": now,
                "active_ts": now,
                "level": level,
                "position": "leader",
                "point": 0,
                "muted": False,
            }
        }

        # The 29 simulated members are created only as part of this explicit
        # player action. They are not added to existing or legacy Alliances.
        temp_name_state = {"alliance_bot_used_names": []}
        for i in range(1, 30):
            bot_name, gender, language = self._next_bot_name(temp_name_state)
            bot_id = f"alliance-bot-{i:02d}"
            bot_level = max(1, level - 5 - ((i - 1) % 6))
            members[bot_id] = {
                "username": bot_name,
                "bot_gender": gender,
                "bot_language": language,
                "create_ts": now - i * 86400,
                "active_ts": now - (i % 4) * 3600,
                "level": bot_level,
                "position": "crew",
                "point": 0,
                "muted": False,
            }

        state = {
            "owner_userid": userid,
            "alliance_bot_used_names": sorted(
                member["username"] for member_id, member in members.items()
                if str(member_id).startswith("alliance-bot-")
            ),
            "alliance": {
                "allianceid": self.ALLIANCE_ID,
                "name": name,
                "type": alliance_type,
                "min_level": min_level,
                "point": 0,
                "emblem": emblem,
                "members": members,
                "activity_logs": {},
                "join_requests": {},
                "raid": {},
                "rewarded_rewardids": {},
                "muted_userids": {},
                "team_attack": {},
            }
        }
        # The caller commits the completed state after the raid rotation and
        # independent bot roster have both been prepared.
        return state


    def _ensure_alliance_state(self, request_json):
        """Load the current player's existing Alliance without creating membership."""
        state = self._load_alliance_state()
        if not isinstance(state, dict) or not isinstance(state.get("alliance"), dict):
            raise ValueError("The player does not currently belong to an Alliance")

        userid, _username = self._current_request_identity(request_json)
        alliance = state["alliance"]
        members = alliance.get("members")
        if not isinstance(members, dict):
            raise ValueError("Saved Alliance membership data is invalid")

        # Migrate the old startup placeholder only when it is the sole human
        # membership. Never replace a different real player's membership.
        if (
            userid != "local-player-1"
            and userid not in members
            and "local-player-1" in members
            and not state.get("owner_userid")
        ):
            other_humans = [
                str(member_id) for member_id in members
                if not str(member_id).startswith("alliance-bot-")
                and str(member_id) != "local-player-1"
            ]
            if not other_humans:
                members[userid] = members.pop("local-player-1")
                raid = alliance.setdefault("raid", {})
                participated = raid.get("participated", {})
                if "local-player-1" in participated:
                    participated[userid] = participated.pop("local-player-1")
                muted = alliance.setdefault("muted_userids", {})
                if "local-player-1" in muted:
                    muted[userid] = muted.pop("local-player-1")
                for log in alliance.get("activity_logs", {}).values():
                    if not isinstance(log, dict):
                        continue
                    if log.get("userid") == "local-player-1":
                        log["userid"] = userid
                    if log.get("by_userid") == "local-player-1":
                        log["by_userid"] = userid
                state["owner_userid"] = userid
                self._save_alliance_state(state)

        if userid not in members:
            raise ValueError("The player does not currently belong to an Alliance")

        # Membership is authoritative. A returning player may be a member of
        # a legacy Alliance created by somebody else; do not change their rank or
        # deny access merely because the saved creator ID differs.
        if not state.get("owner_userid"):
            state["owner_userid"] = userid

        # Keep the existing independent bot progression records in step with
        # current membership. This synchronises profiles; it does not add members.
        if self._sync_alliance_bot_roster(state):
            self._save_alliance_state(state)
        elif state.get("owner_userid") == userid:
            self._save_alliance_state(state)

        return state


    def _empty_alliance_payload(self):
        """Return the null-alliance shape consumed by the original client."""
        return {
            "alliance": None,
            "updated": {
                "alliance": {
                    "allianceid": 0,
                    "cur_week_ts": 0,
                    "join_requests": {},
                    "muted_userids": {},
                    "rewarded_rewardids": {},
                    "team_attack": {},
                }
            },
        }


    def _archive_and_clear_alliance_state(self):
        """Archive the departing Alliance before clearing its active runtime files."""
        state = self._load_alliance_state()
        bot_roster = self._load_alliance_bot_roster()
        if state is not None or bot_roster.get("bots"):
            archive = {"schema_version": 1, "archives": []}
            if os.path.exists(self._archive_file):
                with open(self._archive_file, "r", encoding="utf-8") as source:
                    existing = json.load(source)
                if not isinstance(existing, dict) or not isinstance(existing.get("archives"), list):
                    raise ValueError("Alliance archive file has an invalid structure")
                archive = existing
                archive.setdefault("schema_version", 1)

            archive["archives"].append({
                "archived_ts": int(time.time()),
                "owner_userid": state.get("owner_userid") if isinstance(state, dict) else None,
                "alliance_state": state,
                "bot_roster": bot_roster,
            })
            os.makedirs(self._server_state_dir, exist_ok=True)
            with self._save_lock:
                temp_path = self._archive_file + ".tmp"
                with open(temp_path, "w", encoding="utf-8") as target:
                    json.dump(archive, target, indent=2, ensure_ascii=False)
                os.replace(temp_path, self._archive_file)

        # Only clear active files after the archive has been written successfully.
        paths = (
            self._state_file,
            self._state_file + ".tmp",
            self._bot_roster_file,
            self._bot_roster_file + ".tmp",
        )
        with self._save_lock:
            for path in paths:
                try:
                    os.remove(path)
                except FileNotFoundError:
                    pass


    def _redact_transaction_log_userid(self, userid):
        """Retain diagnostic history while removing a departing player's logged ID."""
        if not userid or userid == "local-player-1" or not os.path.exists(self._transaction_log_file):
            return
        try:
            with self._log_lock:
                with open(self._transaction_log_file, "r", encoding="utf-8") as source:
                    contents = source.read()
                contents = contents.replace("userid={}".format(userid), "userid=<redacted>")
                temp_path = self._transaction_log_file + ".tmp"
                with open(temp_path, "w", encoding="utf-8") as target:
                    target.write(contents)
                os.replace(temp_path, self._transaction_log_file)
        except OSError as exc:
            print("Could not redact departing Alliance player ID from transaction log: {}".format(exc))

    # ------------------------------------------------------------------
    # Alliance payloads, activity logs and permissions
    # ------------------------------------------------------------------

    def _raid_total_points(self, raid):
        return sum(int(v) for v in raid.get("node_points", {}).values())


    def _append_alliance_log(self, alliance, log_type, userid, username, **kwargs):
        logs = alliance.setdefault("activity_logs", {})
        # String IDs match the API's dictionary-of-log-info shape.
        numeric_ids = []
        for key in logs:
            try:
                numeric_ids.append(int(key))
            except (TypeError, ValueError):
                pass
        log_id = str(max(numeric_ids + [0]) + 1)
        log = {
            "type": log_type,
            "ts": int(kwargs.get("ts", time.time())),
            "userid": userid,
            "username": username,
            "user_position": alliance.get("members", {}).get(userid, {}).get("position", "crew"),
            "by_userid": kwargs.get("by_userid", userid),
            "by_username": kwargs.get("by_username", username),
            "emote": kwargs.get("emote", ""),
            "focus_nodeid": kwargs.get("focus_nodeid", ""),
            "attack_nodeid": kwargs.get("attack_nodeid", ""),
            "units": kwargs.get("units", {}),
            "message": kwargs.get("message", ""),
        }
        logs[log_id] = log


    def _alliance_updated_payload(self, state):
        alliance = state["alliance"]
        return {
            "allianceid": alliance.get("allianceid", self.ALLIANCE_ID),
            "cur_week_ts": alliance.get("raid", {}).get("cur_week_ts", 0),
            "join_requests": alliance.get("join_requests", {}),
            "muted_userids": alliance.get("muted_userids", {}),
            "rewarded_rewardids": alliance.get("rewarded_rewardids", {}),
            "team_attack": alliance.get("team_attack", {}),
        }

    def _alliance_payload(self, state):
        return {
            "alliance": state["alliance"],
            "updated": {"alliance": self._alliance_updated_payload(state)},
        }


    def _alliance_rank_value(self, member):
        ranks = {"crew": 1, "officer": 2, "leader": 3}
        return ranks.get(str((member or {}).get("position") or "crew").lower(), 0)


    def _require_alliance_leader(self, alliance, request_json):
        userid, _username = self._current_request_identity(request_json)
        member = alliance.get("members", {}).get(userid)
        if self._alliance_rank_value(member) < 3:
            raise ValueError("Only the Alliance Leader can edit Alliance settings")


    def _require_higher_alliance_rank(self, alliance, request_json, target):
        userid, _username = self._current_request_identity(request_json)
        members = alliance.get("members", {})
        actor = members.get(userid)
        target_member = members.get(target)
        if target_member is None:
            raise ValueError("Alliance member not found")
        if userid == target or self._alliance_rank_value(actor) <= self._alliance_rank_value(target_member):
            raise ValueError("You do not have permission to manage this Alliance member")


    # ------------------------------------------------------------------
    # Bot opponent generation
    # ------------------------------------------------------------------

    def _player_team_power(self, user):
        """Return the explicit team power supplied by the game client."""
        pvp = user.get("pvp") if isinstance(user, dict) else None
        value = pvp.get("team_power") if isinstance(pvp, dict) else None
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return int(value)
        return None


    def _get_alliance_raid_opponent(self, bot_number, player_level):
        """Generate an Alliance raid opponent using modifier-adjusted TeamComp level."""
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or player_level < self._unlock_level
        ):
            raise RuntimeError(
                "Alliance opponent generation requires a known player level "
                f"at or above {self._unlock_level}."
            )
        generator = self._bot_generator_provider()
        with self._bot_generator_lock:
            bot = generator.generate_alliance_opponent(
                bot_number=int(bot_number),
                player_level=int(player_level),
                power_modifier=self._bot_power_modifier,
            )
            self._record_bot_generation(generator, bot, "alliance")
            return bot


    # ------------------------------------------------------------------
    # Alliance membership and activity API handlers
    # ------------------------------------------------------------------

    def handle_alliance_create(self, payload, request_json):
        """Create a fresh 30-member local Alliance from the client's form values."""
        existing = self._load_alliance_state()
        if existing is not None:
            userid, _username = self._current_request_identity(request_json)
            members = (
                existing.get("alliance", {}).get("members", {})
                if isinstance(existing, dict) else {}
            )
            if userid in members:
                raise ValueError("The player already belongs to an Alliance")

        # Validate and prepare the requested Alliance before archiving any previous
        # state. Invalid form data must never cause a returning player's history to
        # be moved out of the active file.
        state = self._make_alliance_state(request_json, payload)

        if existing is not None:
            # A different local account may have left saved Alliance data on this
            # installation. Creating a new Alliance is an explicit choice to move
            # that unrelated state into the private archive, never to overwrite it.
            self._archive_and_clear_alliance_state()

        # A bot roster without an active Alliance is orphaned state. Start this
        # new Alliance with a clean progression database, never a previous roster.
        self._save_alliance_bot_roster({"schema_version": 1, "bots": {}})
        self._sync_alliance_bot_roster(state)
        self._check_alliance_raid_rotation(state, int(time.time()))
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_leave(self, request_json):
        """Leave this local Alliance, archiving its history before clearing active state."""
        state = self._ensure_alliance_state(request_json)
        userid, _username = self._current_request_identity(request_json)
        # The client can leave an Alliance as a member; preserve the complete
        # former roster and history in the archive before clearing active state.
        self._archive_and_clear_alliance_state()
        self._redact_transaction_log_userid(userid)
        return self._empty_alliance_payload()


    def handle_alliance_search(self, payload, request_json):
        """The local server has no other player Alliances to discover."""
        return {
            "alliance": None,
            "alliances_searched": {},
        }


    def handle_alliance_join(self, payload, request_json):
        raise ValueError("No other Alliances are available on the local preservation server")


    def handle_alliance_request_join(self, payload, request_json):
        raise ValueError("No other Alliances are available on the local preservation server")


    def handle_alliance_get_members(self, payload, request_json):
        raise ValueError("No other Alliances are available to inspect on the local preservation server")


    def handle_alliance_accept(self, payload, request_json):
        raise ValueError("There are no pending Alliance join requests")


    def handle_alliance_reject(self, payload, request_json):
        raise ValueError("There are no pending Alliance join requests")


    def handle_alliance_edit(self, payload, request_json):
        """Persist the editable alliance profile fields used by the client."""
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        self._require_alliance_leader(alliance, request_json)
        if "name" in payload:
            alliance["name"] = str(payload["name"])
        if "type" in payload:
            value = payload["type"]
            alliance["type"] = str(value).lower() if not isinstance(value, int) else ("public" if value == 0 else "private")
        if "min_level" in payload:
            alliance["min_level"] = int(payload["min_level"])
        if "emblem" in payload:
            alliance["emblem"] = str(payload["emblem"])
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_get_logs(self, request_json):
        """Return activity logs alongside Alliance data required by the client."""
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        response = self._alliance_payload(state)
        response["activity_logs"] = alliance.get("activity_logs", {})
        return response


    def handle_alliance_add_activity_log(self, payload, request_json):
        """Accept the client's chat/emote/other activity-log requests.

        Chat itself is not needed for preservation, but accepting the command
        prevents the Alliance activity UI from producing an API error.
        """
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        userid = str(payload.get("userid") or self._current_request_identity(request_json)[0])
        username = str(payload.get("username") or self._current_request_identity(request_json)[1])
        log_type = str(payload.get("type") or "message")
        self._append_alliance_log(
            alliance, log_type, userid, username,
            by_userid=str(payload.get("by_userid") or userid),
            by_username=str(payload.get("by_username") or username),
            emote=str(payload.get("emote") or ""),
            message=str(payload.get("message") or ""),
            focus_nodeid=str(payload.get("focus_nodeid") or ""),
            attack_nodeid=str(payload.get("attack_nodeid") or ""),
            units=payload.get("units") or {},
        )
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_set_position(self, payload, request_json):
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        userid, username = self._current_request_identity(request_json)
        target = str(payload.get("userid") or "")
        self._require_higher_alliance_rank(alliance, request_json, target)

        position = str(payload.get("position") or "crew").lower()
        if position not in {"crew", "officer", "leader"}:
            raise ValueError(f"Invalid alliance position: {position}")

        # The local preservation alliance has one real player. Do not allow a
        # bot to become leader and accidentally make the UI's real player lose
        # its management controls. Otherwise preserve the requested position.
        if position == "leader" and target != userid:
            raise ValueError("Cannot transfer local alliance leadership")

        alliance["members"][target]["position"] = position
        self._append_alliance_log(
            alliance, "promoted" if position == "officer" else "demoted",
            target, alliance["members"][target].get("username", target),
        )
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_kickout(self, payload, request_json):
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        userid, username = self._current_request_identity(request_json)
        target = str(payload.get("userid") or "")
        members = alliance.get("members", {})
        if target not in members:
            raise ValueError("Alliance member not found")
        self._require_higher_alliance_rank(alliance, request_json, target)

        target_member = members.pop(target)
        self._append_alliance_log(
            alliance, "kicked", target, target_member.get("username", target),
            by_userid=userid, by_username=username,
        )
        alliance.setdefault("muted_userids", {}).pop(target, None)
        alliance.setdefault("raid", {}).setdefault("participated", {}).pop(target, None)
        self._sync_alliance_bot_roster(state)
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def _set_alliance_mute(self, payload, request_json, muted):
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        target = str(payload.get("target_userid") or self._current_request_identity(request_json)[0])
        if target not in alliance.get("members", {}):
            raise ValueError("Alliance member not found")
        muted_ids = alliance.setdefault("muted_userids", {})
        if muted:
            muted_ids[target] = True
        else:
            muted_ids.pop(target, None)
        alliance["members"][target]["muted"] = bool(muted)
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_mute_user(self, payload, request_json):
        return self._set_alliance_mute(payload, request_json, True)


    def handle_alliance_unmute_user(self, payload, request_json):
        return self._set_alliance_mute(payload, request_json, False)


    def handle_alliance_mute_user_for_all(self, payload, request_json):
        return self._set_alliance_mute(payload, request_json, True)


    def handle_alliance_unmute_user_for_all(self, payload, request_json):
        return self._set_alliance_mute(payload, request_json, False)

    # ------------------------------------------------------------------
    # Offline bot activity
    # ------------------------------------------------------------------

    def _initialise_daily_alliance_activity(self, previous_shutdown_ts=None, startup_ts=None):
        """Simulate Alliance bot activity that occurred while the server was offline.

        Bots attack during the previous-shutdown -> current-startup interval.
        While nodes remain unfinished, the selected node follows the 70% Focus /
        30% alternative behaviour. Once all nodes reach 15 points, bots continue
        attacking random nodes until total Alliance participation reaches 150.

        Every simulated attack gets a distinct timestamp inside the offline
        interval and is written to the normal Alliance activity log.
        """
        if not self.ALLIANCE_BOT_DAILY_ACTIVITY:
            print("Offline Alliance bot activity disabled.")
            return

        if startup_ts is None:
            startup_ts = int(time.time())

        # Startup has no authenticated request identity. Use the saved state
        # directly and never manufacture a membership or Alliance at this stage.
        state = self._load_alliance_state()
        if not isinstance(state, dict) or not isinstance(state.get("alliance"), dict):
            print("Offline Alliance bot simulation skipped: no saved Alliance.")
            return
        alliance = state["alliance"]
        raid = alliance.setdefault("raid", {})

        if previous_shutdown_ts is None:
            print("Offline Alliance bot simulation skipped: no previous shutdown timestamp.")
            return

        try:
            previous_shutdown_ts = int(previous_shutdown_ts)
            startup_ts = int(startup_ts)
        except (TypeError, ValueError):
            print("Offline Alliance bot simulation skipped: invalid lifecycle timestamps.")
            return

        if startup_ts <= previous_shutdown_ts:
            print("Offline Alliance bot simulation skipped: no positive offline interval.")
            return

        lifecycle_key = f"{previous_shutdown_ts}-{startup_ts}"
        if state.get("bot_offline_lifecycle_key") == lifecycle_key:
            print(f"Alliance offline bot activity already processed for {lifecycle_key}.")
            return

        import random
        rng = random.Random(
            f"alliance-offline-bots-{previous_shutdown_ts}-{startup_ts}-{raid.get('raidid', '')}"
        )

        bot_members = [
            (userid, member)
            for userid, member in alliance.get("members", {}).items()
            if str(userid).startswith("alliance-bot-")
        ]

        if not bot_members:
            print("Offline Alliance bot simulation skipped: no bot members found.")
            state["bot_offline_lifecycle_key"] = lifecycle_key
            self._save_alliance_state(state)
            return

        current_participation = self._raid_participation_total(raid)
        remaining_participation = max(0, self.ALLIANCE_PARTICIPATION_TARGET - current_participation)

        if remaining_participation == 0:
            print(f"Alliance participation already at target ({current_participation}/{self.ALLIANCE_PARTICIPATION_TARGET}).")
            state["bot_offline_lifecycle_key"] = lifecycle_key
            self._save_alliance_state(state)
            return

        # Limit bot activity to a believable daily amount instead of using every
        # available second in the offline interval.  Each 24-hour period (including
        # a partial day) gets its own random 30-60 attack allowance.  The total is
        # still capped by the remaining participation needed to reach 150.
        #
        # For example:
        #   ~1 hour offline  -> 30-60 attacks
        #   ~1 day offline   -> 30-60 attacks
        #   ~2 days offline  -> 60-120 attacks
        #   ~3 days offline  -> 90-180 attacks
        #
        # The timestamps are then spread across the entire offline interval.
        offline_seconds = startup_ts - previous_shutdown_ts
        offline_days = max(1, (offline_seconds + 86400 - 1) // 86400)

        daily_attack_allowances = [
            rng.randint(30, 60)
            for _ in range(offline_days)
        ]
        max_daily_attacks = sum(daily_attack_allowances)

        timestamp_pool = list(range(previous_shutdown_ts + 1, startup_ts))
        attack_count = min(
            remaining_participation,
            max_daily_attacks,
            len(timestamp_pool),
        )

        if attack_count <= 0:
            print("Offline Alliance bot simulation skipped: offline interval is too short for an attack timestamp.")
            return

        attack_timestamps = rng.sample(timestamp_pool, attack_count)
        attack_timestamps.sort()

        # Shuffle the bot list once, then cycle through it.  This allows the bots
        # to make multiple attacks when more participation is required than there
        # are bot members, without changing the persistent membership list.
        bot_order = bot_members[:]
        rng.shuffle(bot_order)

        changed = 0
        attack_details = []
        bot_attack_events = []

        for index, attack_ts in enumerate(attack_timestamps):
            userid, member = bot_order[index % len(bot_order)]
            nodeid = self._choose_bot_raid_node(raid, rng)
            if nodeid is None:
                break

            node_points = raid.setdefault("node_points", {})
            node_points[nodeid] = int(node_points.get(nodeid, 0)) + 1

            participation = raid.setdefault("participated", {}).setdefault(userid, {
                "last_nodeid": nodeid,
                "point": 0,
                "ts": 0,
            })
            participation["last_nodeid"] = nodeid
            participation["point"] = int(participation.get("point", 0)) + 1
            participation["ts"] = attack_ts

            member["point"] = int(member.get("point", 0)) + 1
            member["active_ts"] = attack_ts

            self._append_alliance_log(
                alliance,
                "attack",
                userid,
                member.get("username", userid),
                by_userid=None,
                by_username=None,
                attack_nodeid=nodeid,
                units={},
                focus_nodeid=None,
                message=None,
                ts=attack_ts,
            )

            changed += 1
            attack_details.append((attack_ts, member.get("username", userid), nodeid))
            bot_attack_events.append((userid, nodeid, attack_ts))

        state["bot_offline_lifecycle_key"] = lifecycle_key
        self._record_alliance_bot_attacks(raid.get("raidid"), bot_attack_events)
        self._save_alliance_state(state)

        final_participation = self._raid_participation_total(raid)
        print(f"Offline Alliance bot simulation: {changed} bot attacks applied.")
        print(f"Offline interval: {startup_ts - previous_shutdown_ts} seconds")
        print(f"Participation: {final_participation}/{self.ALLIANCE_PARTICIPATION_TARGET}")
        print(f"Node points: {raid.get('node_points', {})}")
        print(f"Activity logs added: {changed}")
        for attack_ts, username, nodeid in attack_details:
            print(f"  {attack_ts}: {username} attacked {nodeid}")


    # ------------------------------------------------------------------
    # Alliance retrieval and raid API handlers
    # ------------------------------------------------------------------

    def handle_alliance_get(self, request_json):
        # alliance.get also carries the current client defence/profile snapshot.
        incoming_payload = (request_json or {}).get("payload", {})
        defense = incoming_payload.get("defense") if isinstance(incoming_payload, dict) else None
        if isinstance(defense, dict) and defense:
            pvp_state = self._pvp_state_store.load_pvp_state()
            pvp = self._pvp_state_store.get_pvp_object(pvp_state)
            self._store_player_defense_snapshot(pvp, defense)
            self._pvp_state_store.save_pvp_state(pvp_state)

        # A missing or foreign Alliance is represented by a genuine null value.
        # It must not create membership as a side effect of opening the menu.
        try:
            state = self._ensure_alliance_state(request_json)
        except ValueError:
            return self._empty_alliance_payload()

        userid, username = self._current_request_identity(request_json)
        member = state["alliance"]["members"][userid]
        member["active_ts"] = int(time.time())
        member["username"] = username
        player_level = self._player_level_provider()
        if player_level is not None:
            member["level"] = int(player_level)
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_start_battle(self, payload, request_json):
        player_level = self._player_level_provider()
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or player_level < self._unlock_level
        ):
            raise RuntimeError(
                "Alliance raids are unavailable until a valid player level "
                f"at or above {self._unlock_level} is known."
            )
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        raid = alliance["raid"]
        nodeid = payload.get("nodeid")
        if nodeid not in raid["node_points"]:
            raise ValueError(f"Unknown alliance raid node: {nodeid}")
        raid["last_nodeid"] = nodeid
        bot_number = int(raid.get("next_opponent", 1))
        raid["next_opponent"] = bot_number + 1
        opponent = self._get_alliance_raid_opponent(bot_number, player_level)
        # The live API returns the opponent separately from the alliance update.
        self._save_alliance_state(state)
        return {"alliance_oppdata": opponent, "alliance": alliance}


    def handle_alliance_finish_battle(self, payload, request_json):
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        raid = alliance["raid"]
        userid, username = self._current_request_identity(request_json)
        win = bool(payload.get("win", False))
        nodeid = raid.get("last_nodeid")
        if win:
            # The remote captures show +1 personal contribution and +1 node point
            # for a win, while a defeat produces no changes.
            if not nodeid:
                nodeid = raid.get("focus_nodeid") or next(iter(raid["node_points"]), None)
            raid["node_points"][nodeid] = int(raid["node_points"].get(nodeid, 0)) + 1
            part = raid.setdefault("participated", {}).setdefault(userid, {
                "last_nodeid": nodeid, "point": 0, "ts": 0
            })
            part["last_nodeid"] = nodeid
            part["point"] = int(part.get("point", 0)) + 1
            part["ts"] = int(time.time())
            # _ensure_alliance_state has already verified membership. Never
            # recreate a departed player as a side effect of finishing a battle.
            member = alliance["members"][userid]
            member["point"] = int(member.get("point", 0)) + 1
            member["active_ts"] = int(time.time())
            self._append_alliance_log(alliance, "attack", userid, username,
                                 attack_nodeid=nodeid, units=payload.get("units", {}))
        else:
            # Record participation only if the original user had an entry; a loss
            # does not award a contribution point.
            part = raid.setdefault("participated", {}).get(userid)
            if part:
                part["last_nodeid"] = nodeid or part.get("last_nodeid")
                part["ts"] = int(time.time())
        raid.pop("last_nodeid", None)
        self._save_alliance_state(state)
        return self._alliance_payload(state)


    def handle_alliance_claim_reward(self, payload, request_json):
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        raid = alliance["raid"]
        rewardid = payload.get("rewardid")
        alliance_rewards = self._load_alliance_raid_rewards()
        if rewardid not in alliance_rewards:
            raise ValueError(f"Unknown alliance raid reward: {rewardid}")
        required, amount = alliance_rewards[rewardid]
        if self._raid_total_points(raid) < required:
            raise ValueError("Alliance raid reward not unlocked")
        # Raid reward eligibility is alliance-wide once the required raid
        # participation points have been reached.  Bot activity can therefore
        # unlock rewards for the player even if the player did not personally
        # complete a raid battle.
        claimed = alliance.setdefault("rewarded_rewardids", {})
        if claimed.get(rewardid):
            raise ValueError("Alliance raid reward already claimed")
        # The client applies the reward and saves the updated player account.
        # The server only records that the Alliance reward has been claimed.
        claimed[rewardid] = True
        self._save_alliance_state(state)
        return {
            "updated": {
                "alliance": {
                    "allianceid": alliance["allianceid"],
                    "cur_week_ts": alliance.get("raid", {}).get("cur_week_ts", 0),
                    "join_requests": alliance.get("join_requests", {}),
                    "muted_userids": alliance.get("muted_userids", {}),
                    "rewarded_rewardids": claimed,
                    "team_attack": alliance.get("team_attack", {}),
                }
            },
            "alliance": alliance,
        }


    def handle_alliance_set_focus(self, payload, request_json):
        state = self._ensure_alliance_state(request_json)
        alliance = state["alliance"]
        raid = alliance["raid"]
        nodeid = payload.get("nodeid")
        if nodeid not in raid["node_points"]:
            raise ValueError(f"Unknown alliance raid node: {nodeid}")
        userid, username = self._current_request_identity(request_json)
        raid["focus_nodeid"] = nodeid
        self._append_alliance_log(alliance, "focus", userid, username, focus_nodeid=nodeid)
        self._save_alliance_state(state)
        return self._alliance_payload(state)
