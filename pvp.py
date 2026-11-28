"""PvP feature configuration and services.

PvP-specific behaviour is being separated from the HTTP server. Shared bot
team generation remains in bot_generator.py; PvP owns its own roster and state.
"""

import copy
import json
import os
import threading
import time

# Matchmaking and synthetic population
PVP_LEADERBOARD_BOT_COUNT = 200
PVP_SEASON_LB_PAGE_SIZE = 20
PVP_ROLLING_COMBAT_BOT_COUNT = 200
PVP_MATCH_REFRESH_COUNT = 3
PVP_MATCHED_HISTORY_LIMIT = 5
PVP_SYNTHETIC_STARTUP_BATTLES = 20
PVP_SYNTHETIC_BATTLES_PER_UPDATE = 5
PVP_SYNTHETIC_INTERVAL_SECONDS = 15 * 60
PVP_SYNTHETIC_ACTIVITY_REDUCED_DAYS = 2
PVP_SYNTHETIC_ACTIVITY_PAUSE_DAYS = 3

# Passive defence simulation
PVP_DAILY_DEFENSE_ATTACK_COUNT = 5
PVP_DAILY_DEFENSE_INITIAL_BACKLOG = True
PVP_PASSIVE_DEFENSE_MAX_PER_DAY = PVP_DAILY_DEFENSE_ATTACK_COUNT

# Bot generation and feature progression
PVP_BOT_POWER_MODIFIER = float(
    os.environ.get("LEGENDS_PVP_BOT_POWER_MODIFIER", "1.0")
)
PVP_UNLOCK_LEVEL = 8
PVP_SEASON_BASELINE_SCORE = 0
PVP_DEFENSE_MEDAL_OFFSETS = [450, 500, 550, 600, 650]

# Persistent synthetic PvP population
PVP_SYNTHETIC_POPULATION_COUNT = 200
PVP_SYNTHETIC_ABOVE_COUNT = 100
PVP_SYNTHETIC_RANKING_VERSION = 3
PVP_BOT_MEDAL_DISTRIBUTION_VERSION = 1

# PvP history and seasons
PVP_CLIENT_ACTIVE_HISTORY_LIMIT = 12
PVP_SERVER_RESOLVED_HISTORY_LIMIT = 200
PVP_SEASON_DURATION = 14 * 24 * 60 * 60
PVP_SEASON_CHARACTER_POOL_ID = "craft_Seasons_Characters_RareToLegendary"


PVP_INTERNAL_PUBLIC_KEYS = frozenset({
    "bot_gender", "bot_language", "season_points", "season_id", "local_role",
    "local_player_userid", "local_player_username", "pvp_rank_anchor",
    "pvp_population", "pvp_population_initialised", "pvp_population_version",
    "local_last_player_activity_ts", "local_synthetic_simulation_ts",
    "next_local_pvp_bot_number", "pvp_bot_name_registry", "pvp_bot_used_names",
    "local_defense_last_date", "local_pvp_defense_last_ts", "needs_new_opponent",
    "enemiesRemaining",
})

PVP_SYNTHETIC_SESSION_STATS = {
    "battles": 0,
    "first_side_wins": 0,
    "second_side_wins": 0,
}


class PvpService:
    """Own PvP gameplay while using the shared server state store."""

    def __init__(
        self, *, state_store, roster_file, roster_version, roster_target_count,
        population_count, ranking_version, medal_distribution_version,
        bot_power_modifier, player_medal_provider, player_level_provider,
        next_bot_name_provider, bot_generator_provider, decoder_provider=None
    ):
        self._state_store = state_store
        self._roster_file = os.fspath(roster_file)
        self._roster_version = int(roster_version)
        self._roster_target_count = int(roster_target_count)
        self._population_count = int(population_count)
        self._ranking_version = int(ranking_version)
        self._medal_distribution_version = int(medal_distribution_version)
        self._bot_power_modifier = float(bot_power_modifier)
        self._player_medal_provider = player_medal_provider
        self._player_level_provider = player_level_provider
        self._next_bot_name_provider = next_bot_name_provider
        self._bot_generator_provider = bot_generator_provider
        self._decoder_provider = decoder_provider
        self._roster_cache = None
        self._roster_distribution_version = 0
        self._roster_generation_config = None
        self._roster_lock = threading.RLock()
        self._league_definitions_cache = None
        self._league_definitions_lock = threading.Lock()
        self._season_points_cache = None
        self._season_tiers_cache = None
        self._season_config_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Roster configuration and persistence
    # ------------------------------------------------------------------
    @property
    def roster_distribution_version(self):
        return self._roster_distribution_version

    @roster_distribution_version.setter
    def roster_distribution_version(self, value):
        self._roster_distribution_version = int(value)

    @property
    def roster_generation_config(self):
        return self._roster_generation_config

    @roster_generation_config.setter
    def roster_generation_config(self, value):
        self._roster_generation_config = value

    def load_bot_roster(self):
        """Load and validate the canonical PvP bot roster from its JSON file."""
        with self._roster_lock:
            if isinstance(self._roster_cache, list):
                return self._roster_cache

            self._roster_distribution_version = 0
            self._roster_generation_config = None
            candidate = []

            if os.path.exists(self._roster_file):
                try:
                    with open(self._roster_file, "r", encoding="utf-8") as roster_file:
                        document = json.load(roster_file)

                    if isinstance(document, dict):
                        try:
                            self._roster_distribution_version = max(
                                0, int(document.get("medal_distribution_version", 0) or 0)
                            )
                        except (TypeError, ValueError):
                            self._roster_distribution_version = 0

                        generation_config = document.get("generation_config")
                        self._roster_generation_config = (
                            generation_config if isinstance(generation_config, dict) else None
                        )
                        candidate = document.get("bots", [])
                    elif isinstance(document, list):
                        candidate = document

                    if not isinstance(candidate, list):
                        candidate = []
                except (OSError, ValueError, TypeError) as exc:
                    print(
                        "PvP roster JSON could not be loaded; "
                        f"a new roster will be generated: {exc}"
                    )

            self._roster_cache = []
            seen_ids = set()
            for bot in candidate:
                if not isinstance(bot, dict):
                    continue
                userid = str(bot.get("userid", "")).strip()
                if not userid or userid in seen_ids:
                    continue
                seen_ids.add(userid)
                self._roster_cache.append(copy.deepcopy(bot))

            if not self._roster_cache:
                print("PvP bot roster is empty; a new roster will be generated.")

            return self._roster_cache

    def save_bot_roster(self):
        """Atomically persist the canonical synthetic PvP bot roster."""
        with self._roster_lock:
            if not isinstance(self._roster_cache, list):
                return
            os.makedirs(os.path.dirname(self._roster_file) or ".", exist_ok=True)
            temp_file = self._roster_file + ".tmp"
            payload = {
                "schema_version": 1,
                "roster_version": self._roster_version,
                "description": (
                    "Canonical local preservation PvP bots. Names, teams, normal "
                    "Medals, seasonal scores and bounded match history persist here."
                ),
                "target_count": self._roster_target_count,
                "medal_distribution_version": self._roster_distribution_version,
                "generation_config": self._roster_generation_config,
                "bots": self._roster_cache,
            }
            with open(temp_file, "w", encoding="utf-8") as roster_file:
                json.dump(payload, roster_file, indent=2, ensure_ascii=False)
            os.replace(temp_file, self._roster_file)

    def load_state(self):
        return self._state_store.load_pvp_state()

    def save_state(self, state):
        # The canonical synthetic bot roster is PvP-owned data, not shared
        # player state. Persist it here before saving the shared state object.
        self.save_bot_roster()
        return self._state_store.save_pvp_state(state)

    def get_pvp_object(self, state):
        return self._state_store.get_pvp_object(state)


    # ------------------------------------------------------------------
    # Synthetic roster generation and population maintenance
    # ------------------------------------------------------------------
    def rebalance_bot_medals_once(self, population):
        """Spread persistent bot Medals across normal leagues once."""
        import random

        bots = [bot for bot in population if isinstance(bot, dict) and bot.get("userid")]
        if not bots:
            self._roster_distribution_version = self._medal_distribution_version
            return

        seed = "stl-pvp-medal-distribution-v1:" + "|".join(
            sorted(str(bot["userid"]) for bot in bots)
        )
        rng = random.Random(seed)
        bots = sorted(bots, key=lambda bot: str(bot["userid"]))
        rng.shuffle(bots)

        lower_quota = {0: 3, 1: 3, 2: 6}
        quotas = {league: min(count, len(bots)) for league, count in lower_quota.items()}
        remaining = max(0, len(bots) - sum(quotas.values()))
        higher_leagues = list(range(3, 14))
        for i in range(remaining):
            league = higher_leagues[i % len(higher_leagues)]
            quotas[league] = quotas.get(league, 0) + 1

        cursor = 0
        for league_id in range(14):
            count = quotas.get(league_id, 0)
            if count <= 0:
                continue
            low, high = self.league_medal_range(league_id)
            assigned = bots[cursor:cursor + count]
            cursor += count
            for index, bot in enumerate(assigned):
                if count == 1:
                    medal = (low + high) // 2
                else:
                    medal = low + round((index + 1) * (high - low) / (count + 1))
                bot["medal"] = int(medal)
                bot["league"] = int(league_id)
                bot["rank"] = 0

        self._roster_distribution_version = self._medal_distribution_version

    def regenerate_bot_teams(self, population):
        """Replace generated team fields while retaining bot identity and history."""
        team_fields = (
            "level", "units", "gears", "accessories", "team_bridge",
            "team_power", "team_attack", "team_defend",
        )
        regenerated = 0
        for index, bot in enumerate(population):
            if not isinstance(bot, dict):
                continue
            generated = self._bot_generator_provider(index + 1)
            for field in team_fields:
                if field in generated:
                    bot[field] = generated[field]
            regenerated += 1
        return regenerated

    def ensure_population(self, pvp):
        """Return the canonical PvP roster, completing teams only when needed."""
        import random

        rng = random.SystemRandom()
        population = self.load_bot_roster()
        player_medal = self._player_medal_provider(pvp)
        player_league = self.league_for_medal(player_medal)
        existing_names = {
            str(bot.get("username", "")) for bot in population
            if isinstance(bot, dict) and str(bot.get("username", "")).isascii()
        }
        pvp["pvp_bot_used_names"] = sorted(
            set(str(x) for x in pvp.get("pvp_bot_used_names", [])) | existing_names
        )

        while len(population) < self._population_count:
            bot_number = len(population) + 1
            name, gender, language = self._next_bot_name_provider(pvp)
            population.append({
                "userid": f"bid-pvp-pop-{bot_number:04d}",
                "username": name,
                "bot_gender": gender,
                "bot_language": language,
                "medal": None,
                "season_points": None,
                "season_id": None,
                "rank": 0,
                "league": None,
                "matched": {},
                "local_role": "population",
            })

        had_existing_teams = any(
            isinstance(bot, dict) and isinstance(bot.get("units"), dict) and bool(bot.get("units"))
            for bot in population
        )

        player_level = self._player_level_provider()
        can_generate_teams = (
            isinstance(player_level, (int, float))
            and not isinstance(player_level, bool)
            and int(player_level) >= PVP_UNLOCK_LEVEL
        )

        for index, bot in enumerate(population):
            if not isinstance(bot, dict):
                continue
            if (
                can_generate_teams
                and (not isinstance(bot.get("units"), dict) or not bot.get("units"))
            ):
                generated = self._bot_generator_provider(index + 1)
                for key, value in generated.items():
                    bot.setdefault(key, value)
                if not isinstance(bot.get("units"), dict) or not bot.get("units"):
                    bot["units"] = generated.get("units", {})
                for key in (
                    "gears", "accessories", "team_bridge", "team_power",
                    "team_attack", "team_defend", "level", "avatar"
                ):
                    if bot.get(key) is None:
                        bot[key] = generated.get(key)
            if not bot.get("userid"):
                bot["userid"] = f"bid-pvp-pop-{index + 1:04d}"
            if not bot.get("username") or not str(bot.get("username")).isascii():
                name, gender, language = self._next_bot_name_provider(pvp)
                bot["username"] = name
                bot["bot_gender"] = gender
                bot["bot_language"] = language
            if not bot.get("bot_language"):
                bot["bot_language"] = "en"
            if not bot.get("bot_gender"):
                bot["bot_gender"] = "male"
            if not isinstance(bot.get("matched"), dict):
                bot["matched"] = {}

            if not isinstance(bot.get("medal"), (int, float)):
                spread = 540 + player_league * 180
                offset = rng.randint(-spread, spread)
                medal = max(0, player_medal + offset)
                bot["medal"] = int(medal)
            bot["medal"] = max(0, int(bot.get("medal", 0)))
            bot["league"] = self.league_for_medal(bot["medal"])
            bot["local_role"] = "population"
            if not isinstance(bot.get("rank"), (int, float)):
                bot["rank"] = 0
            if not isinstance(bot.get("season_points"), (int, float)):
                bot["season_points"] = None

        if self._roster_distribution_version < self._medal_distribution_version:
            self.rebalance_bot_medals_once(population)
            print(
                "PvP bot Medal distribution migrated once to version 1; identities, "
                "teams, names, season scores and match history preserved."
            )

        if can_generate_teams:
            current_generation_config = {
                "player_level": int(player_level),
                "power_modifier": self._bot_power_modifier,
            }
            if self._roster_generation_config != current_generation_config:
                should_regenerate = (
                    self._roster_generation_config is not None or had_existing_teams
                )
                if should_regenerate:
                    print(
                        "PvP bot generation settings changed "
                        f"({self._roster_generation_config!r} -> {current_generation_config!r}); "
                        f"regenerating {len(population)} bot teams."
                    )
                    regenerated = self.regenerate_bot_teams(population)
                    print(f"Regenerated PvP teams for {regenerated} persistent bots.")
                else:
                    print(
                        "PvP bot generation settings recorded for the newly created roster: "
                        f"{current_generation_config!r}."
                    )
                self._roster_generation_config = current_generation_config
        pvp["pvp_population"] = population
        pvp["pvp_population_version"] = self._ranking_version
        pvp["pvp_population_initialised"] = True
        self.save_bot_roster()
        return population







    # ------------------------------------------------------------------
    # Synthetic activity and battle-log management
    # ------------------------------------------------------------------
    @staticmethod
    def record_player_activity(pvp, now_ts=None):
        if now_ts is None:
            now_ts = int(time.time())
        pvp["local_last_player_activity_ts"] = int(now_ts)

    @staticmethod
    def record_bot_match(bot, opponent_id, ts):
        matched = bot.setdefault("matched", {})
        if not isinstance(matched, dict):
            matched = {}
            bot["matched"] = matched
        matched[str(opponent_id)] = {"ts": int(ts)}
        rows = sorted(
            (
                (str(key), int(value.get("ts", 0)) if isinstance(value, dict) else 0)
                for key, value in matched.items()
            ),
            key=lambda item: item[1],
        )
        while len(rows) > PVP_MATCHED_HISTORY_LIMIT:
            old_id, _ = rows.pop(0)
            matched.pop(old_id, None)

    def apply_synthetic_medal_change(self, bot, opponent, win, player_medal=None):
        """Apply normal Medal changes independently of the player's Medal total."""
        current = max(0, int(bot.get("medal", 0)))
        opponent_medal = max(0, int(opponent.get("medal", 0)))
        change = _calculate_pvp_medal_change(current, opponent_medal)
        if win:
            bot["medal"] = current + change
        else:
            loss = change if current > 100 else 0
            bot["medal"] = max(0, current - loss)
        bot["league"] = self.league_for_medal(bot["medal"])

    def claim_log_reward(self, state, payload):
        """Apply pvp.claim_log_reward to the shared PvP state."""
        pvp = self._state_store.get_pvp_object(state)
        logs = pvp.setdefault("logs", {})
        log_ids = payload.get("logids", payload.get("logIds", []))
        if not isinstance(log_ids, list):
            raise ValueError("pvp.claim_log_reward requires payload.logids[]")
        for log_id in log_ids:
            key = str(log_id)
            if key not in logs:
                raise ValueError(f"pvp.claim_log_reward: unknown log id {log_id}")
            logs[key]["rewarded"] = True
        self.prune_logs(pvp)
        self._state_store.save_pvp_state(state)
        return {"updated": {"pvp": {"logs": {}}}}

    def set_log_read_flags(self, state, payload):
        """Apply pvp.set_log_read_flags to the shared PvP state."""
        pvp = self._state_store.get_pvp_object(state)
        logs = pvp.setdefault("logs", {})
        log_ids = payload.get("logids", payload.get("logIds", []))
        if not isinstance(log_ids, list):
            raise ValueError("pvp.set_log_read_flags requires payload.logids[]")
        for log_id in log_ids:
            key = str(log_id)
            if key in logs:
                logs[key]["read"] = True
        self.prune_logs(pvp)
        self._state_store.save_pvp_state(state)
        return {"updated": {"pvp": {"logs": {}}}}

    # ------------------------------------------------------------------
    # Battle-log compaction and client-facing PvP payloads
    # ------------------------------------------------------------------
    @staticmethod
    def compact_snapshot(snapshot):
        """Return the minimal snapshot supported by the PvP history UI."""
        if not isinstance(snapshot, dict):
            return {}
        compact = {
            key: snapshot[key]
            for key in ("userid", "username", "avatar", "level")
            if key in snapshot
        }
        units = snapshot.get("units")
        compact_units = {}
        if isinstance(units, dict):
            for unit_id, unit in units.items():
                if not isinstance(unit, dict):
                    continue
                compact_units[str(unit_id)] = {
                    key: unit[key]
                    for key in ("rank", "skills", "power")
                    if key in unit
                }
        compact["units"] = compact_units
        return compact

    @classmethod
    def compact_log(cls, log):
        """Keep the protocol's eight log fields and compact both snapshots."""
        if not isinstance(log, dict):
            return log
        compact = {
            key: log[key]
            for key in ("ts", "win", "attack", "medal_gained", "read", "rewarded")
            if key in log
        }
        compact["medata"] = cls.compact_snapshot(log.get("medata"))
        compact["oppdata"] = cls.compact_snapshot(log.get("oppdata"))
        return compact

    @staticmethod
    def prune_logs(pvp, limit=PVP_SERVER_RESOLVED_HISTORY_LIMIT):
        """Prune the oldest resolved logs without deleting pending records."""
        if not isinstance(pvp, dict):
            return 0
        logs = pvp.get("logs")
        if not isinstance(logs, dict):
            return 0
        resolved_rows = []
        for log_id, log in logs.items():
            if not isinstance(log, dict):
                continue
            is_attack = bool(log.get("attack", False))
            is_win = log.get("win") is True
            is_read = bool(log.get("read", False))
            rewarded = bool(log.get("rewarded", False))
            if not is_read:
                continue
            if is_attack:
                resolved = True
            elif is_win:
                resolved = rewarded
            else:
                resolved = True
            if not resolved:
                continue
            try:
                timestamp = int(log.get("ts", 0) or 0)
            except (TypeError, ValueError):
                timestamp = 0
            resolved_rows.append((timestamp, str(log_id)))
        resolved_rows.sort(key=lambda row: (row[0], row[1]))
        excess = max(0, len(resolved_rows) - max(0, int(limit)))
        for _, log_id in resolved_rows[:excess]:
            logs.pop(log_id, None)
        return excess

    @classmethod
    def client_visible_logs(cls, logs):
        """Expose pending defence rewards and a rolling window of active battles."""
        if not isinstance(logs, dict):
            return {}
        active_rows = []
        visible = {}
        for log_id, log in logs.items():
            if not isinstance(log, dict):
                continue
            is_attack = bool(log.get("attack", False))
            is_win = log.get("win") is True
            is_read = bool(log.get("read", False))
            rewarded = bool(log.get("rewarded", False))
            if is_attack:
                try:
                    timestamp = int(log.get("ts", 0) or 0)
                except (TypeError, ValueError):
                    timestamp = 0
                active_rows.append((timestamp, str(log_id), log))
                continue
            claimable_defence = is_win and not rewarded
            unread_defence_loss = log.get("win") is False and not is_read
            other_unrewarded_defence = not rewarded and not is_win
            if claimable_defence or unread_defence_loss or other_unrewarded_defence:
                visible[str(log_id)] = cls.compact_log(log)
        active_rows.sort(key=lambda row: (row[0], row[1]), reverse=True)
        for _, log_id, log in active_rows[:PVP_CLIENT_ACTIVE_HISTORY_LIMIT]:
            visible[log_id] = cls.compact_log(log)
        return visible

    def build_player_medata(self, pvp):
        """Build battle-history medata from the last client-supplied defence."""
        defense = pvp.get("defense_snapshot")
        if not isinstance(defense, dict):
            defense = {}
        player_userid = pvp.get("local_player_userid", "local-player-1")
        player_level = defense.get("level")
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or player_level <= 0
        ):
            player_level = self._player_level_provider()
        data = {
            "userid": str(player_userid),
            "username": defense.get(
                "username", pvp.get("local_player_username", "Local Player")
            ),
            "avatar": copy.deepcopy(defense.get("avatar")),
        }
        if (
            isinstance(player_level, (int, float))
            and not isinstance(player_level, bool)
            and player_level > 0
        ):
            data["level"] = int(player_level)
        team_defend = defense.get("team_defend")
        if not isinstance(team_defend, dict):
            team_defend = pvp.get("team_defend")
        if not isinstance(team_defend, dict):
            team_defend = {}
        user_units = defense.get("units")
        if not isinstance(user_units, dict):
            user_units = {}
        compact_units = {}
        for character_id in team_defend.values():
            character_id = str(character_id)
            unit = user_units.get(character_id)
            if isinstance(unit, dict):
                compact_units[character_id] = {
                    key: copy.deepcopy(unit[key])
                    for key in ("rank", "skills", "power")
                    if key in unit
                }
        data["units"] = compact_units
        return data

    @staticmethod
    def _strip_internal_fields_recursive(value):
        if isinstance(value, dict):
            return {
                key: PvpService._strip_internal_fields_recursive(item)
                for key, item in value.items()
                if key not in PVP_INTERNAL_PUBLIC_KEYS
            }
        if isinstance(value, list):
            return [PvpService._strip_internal_fields_recursive(item) for item in value]
        return value

    @staticmethod
    def strip_internal_fields(value):
        return PvpService._strip_internal_fields_recursive(value)

    @classmethod
    def public_payload(cls, pvp):
        """Return only fields belonging to the client's ApiPvPInfo schema."""
        public_keys = (
            "last_league_rewarded", "league", "rank", "match_count",
            "in_battle", "match_ts", "oppdata", "chest", "team_attack",
            "team_defend", "logs", "matched",
        )
        payload = {key: pvp[key] for key in public_keys if key in pvp}
        if isinstance(payload.get("logs"), dict):
            payload["logs"] = cls.client_visible_logs(payload["logs"])
        return cls.strip_internal_fields(payload)

    @staticmethod
    def normalise_unitids(unitids):
        """Convert pvp.start unitids into the API's keyed team shape."""
        if isinstance(unitids, dict):
            return copy.deepcopy(unitids)
        if isinstance(unitids, (list, tuple)):
            return {f"_{index}": str(unit_id) for index, unit_id in enumerate(unitids)}
        return None

    # ------------------------------------------------------------------
    # Opponent generation and rolling matchmaking pool
    # ------------------------------------------------------------------
    def next_bot_number(self, pvp):
        number = int(pvp.get("next_local_pvp_bot_number", 1))
        pvp["next_local_pvp_bot_number"] = number + 1
        return number

    def make_rolling_bot(self, pvp, medal, bot_role="combat"):
        """Generate one native/static bot with a persistent human identity."""
        player_level = self._player_level_provider()
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or player_level < PVP_UNLOCK_LEVEL
        ):
            raise RuntimeError(
                "PvP bot generation requires a known player level "
                f"at or above {PVP_UNLOCK_LEVEL}."
            )
        bot_number = self.next_bot_number(pvp)
        bot = self._bot_generator_provider(bot_number)
        name, gender, language = self._next_bot_name_provider(pvp)

        bot["userid"] = f"bid-pvp-{bot_number:04d}"
        bot["username"] = name
        bot["bot_gender"] = gender
        bot["bot_language"] = language
        bot["medal"] = max(0, int(medal))
        bot["level"] = self._player_level_provider()
        bot["local_role"] = bot_role
        bot["rank"] = self.rank_for_bot_medal(pvp, bot["medal"], bot["userid"])
        bot["league"] = int(pvp.get("league", bot.get("league", 1)))
        return bot

    def take_rolling_bot(self, pvp):
        """Select a persistent same-league opponent with Medal-proximity variety."""
        import random

        player_level = self._player_level_provider()
        if (
            not isinstance(player_level, (int, float))
            or isinstance(player_level, bool)
            or player_level < PVP_UNLOCK_LEVEL
        ):
            raise RuntimeError(
                "PvP matchmaking is unavailable until a valid player level "
                f"at or above {PVP_UNLOCK_LEVEL} is known."
            )
        population = self.ensure_population(pvp)
        player_medal = self._player_medal_provider(pvp)
        player_league = self.league_for_medal(player_medal)
        matched = pvp.setdefault("matched", {})
        if not isinstance(matched, dict):
            matched = {}
            pvp["matched"] = matched
        excluded = set(str(x) for x in matched.keys())
        current = pvp.get("oppdata") or {}
        current_id = str(current.get("userid", "")) if isinstance(current, dict) else ""
        if current_id:
            excluded.add(current_id)

        def same_league_candidates():
            return [
                bot for bot in population
                if isinstance(bot, dict)
                and str(bot.get("userid", "")) not in excluded
                and self.league_for_medal(bot.get("medal", 0)) == player_league
            ]

        eligible = same_league_candidates()
        if not eligible:
            ordered = sorted(
                (
                    (str(userid), int((value or {}).get("ts", 0)) if isinstance(value, dict) else 0)
                    for userid, value in matched.items() if str(userid) != current_id
                ),
                key=lambda item: item[1],
            )
            while ordered and not eligible:
                userid, _ = ordered.pop(0)
                matched.pop(userid, None)
                excluded.discard(userid)
                eligible = same_league_candidates()

        if not eligible:
            matched.clear()
            excluded.clear()
            if current_id:
                excluded.add(current_id)
            eligible = same_league_candidates()
        if not eligible:
            raise ValueError(
                f"No same-league synthetic PvP opponent found for league {player_league}"
            )

        low, high = self.league_medal_range(player_league)
        similar_band = max(50, int((high - low) * 0.20))
        easier = [
            bot for bot in eligible
            if int(bot.get("medal", 0)) < player_medal - similar_band
        ]
        similar = [
            bot for bot in eligible
            if abs(int(bot.get("medal", 0)) - player_medal) <= similar_band
        ]
        harder = [
            bot for bot in eligible
            if int(bot.get("medal", 0)) > player_medal + similar_band
        ]

        buckets = [(easier, 0.30), (similar, 0.40), (harder, 0.30)]
        buckets = [(bucket, weight) for bucket, weight in buckets if bucket]
        rng = random.SystemRandom()
        if len(buckets) == 1:
            pool = buckets[0][0]
        else:
            total = sum(weight for _, weight in buckets)
            pick = rng.random() * total
            pool = buckets[-1][0]
            for bucket, weight in buckets:
                pick -= weight
                if pick <= 0:
                    pool = bucket
                    break
        bot = rng.choice(pool)
        bot["league"] = self.league_for_medal(bot.get("medal", 0))
        self.recalculate_local_ranks(pvp)
        bot["rank"] = self.rank_for_bot_medal(
            pvp, bot.get("medal", 0), bot.get("userid", "bid-active")
        )
        return bot

    def record_match(self, pvp, bot, ts=None):
        """Record a recent human-opponent match in the client's bounded matched map."""
        if ts is None:
            ts = int(time.time())
        userid = str(bot.get("userid", ""))
        if not userid:
            return
        matched = pvp.setdefault("matched", {})
        if not isinstance(matched, dict):
            matched = {}
            pvp["matched"] = matched
        matched[userid] = {"ts": int(ts)}
        rows = sorted(
            (
                (str(key), int(value.get("ts", 0)) if isinstance(value, dict) else 0)
                for key, value in matched.items()
            ),
            key=lambda item: item[1],
        )
        while len(rows) > PVP_MATCHED_HISTORY_LIMIT:
            old_id, _ = rows.pop(0)
            matched.pop(old_id, None)

        player_id = str(pvp.get("local_player_userid", "local-player-1"))
        bot_matched = bot.setdefault("matched", {})
        if isinstance(bot_matched, dict):
            bot_matched[player_id] = {"ts": int(ts)}
            bot_rows = sorted(
                (
                    (str(key), int(value.get("ts", 0)) if isinstance(value, dict) else 0)
                    for key, value in bot_matched.items()
                ),
                key=lambda item: item[1],
            )
            while len(bot_rows) > PVP_MATCHED_HISTORY_LIMIT:
                old_id, _ = bot_rows.pop(0)
                bot_matched.pop(old_id, None)

    @staticmethod
    def opponent_client_snapshot(bot):
        """Copy a canonical bot into an ApiOpponentInfo-compatible snapshot."""
        snapshot = copy.deepcopy(bot) if isinstance(bot, dict) else {}
        snapshot.pop("matched", None)
        snapshot.pop("season_points", None)
        snapshot.pop("season_id", None)
        return snapshot

    def new_opponent(self, pvp):
        """Select the next fresh rolling combat opponent and update match state."""
        bot = self.take_rolling_bot(pvp)
        now = int(time.time())
        pvp["oppdata"] = self.opponent_client_snapshot(bot)
        pvp["match_ts"] = now
        pvp["in_battle"] = False
        self.record_match(pvp, bot, now)
        return bot

    # ------------------------------------------------------------------
    # Passive defence matchmaking and ranking
    # ------------------------------------------------------------------
    def passive_rank_bounds(self, pvp):
        """Return the observed-style passive attacker rank window: +/-20%."""
        current = max(1, int(pvp.get("rank", 1) or 1))
        lower = max(1, int(round(current * 0.80)))
        upper = max(lower, int(round(current * 1.20)))
        return current, lower, upper

    def choose_passive_attacker(self, pvp, excluded_userids=None, better_rank=None):
        """Choose a persistent synthetic bot above or below the player."""
        import random

        population = self.ensure_population(pvp)
        player_medal = self._player_medal_provider(pvp)
        excluded = {str(x) for x in (excluded_userids or set())}
        player_id = str(pvp.get("local_player_userid", "local-player-1"))

        if better_rank is None:
            better_rank = bool(random.SystemRandom().randrange(2))

        if better_rank:
            candidates = [
                bot for bot in population
                if isinstance(bot, dict)
                and int(bot.get("medal", 0)) > player_medal
                and str(bot.get("userid", "")) not in excluded
                and player_id not in (
                    bot.get("matched", {}) if isinstance(bot.get("matched"), dict) else {}
                )
            ]
        else:
            candidates = [
                bot for bot in population
                if isinstance(bot, dict)
                and int(bot.get("medal", 0)) < player_medal
                and str(bot.get("userid", "")) not in excluded
                and player_id not in (
                    bot.get("matched", {}) if isinstance(bot.get("matched"), dict) else {}
                )
            ]

        if not candidates:
            candidates = [
                bot for bot in population
                if isinstance(bot, dict)
                and str(bot.get("userid", "")) not in excluded
                and int(bot.get("medal", 0)) != player_medal
            ]
        if not candidates:
            return None
        return random.SystemRandom().choice(candidates)

    def choose_passive_display_rank(self, pvp, attacker_medal, rng):
        """Choose a displayed attacker rank inside +/-20% of the player's rank."""
        current, lower, upper = self.passive_rank_bounds(pvp)
        player_medal = self._player_medal_provider(pvp)
        better = int(attacker_medal) > player_medal

        if better and lower < current:
            return rng.randint(lower, current - 1)
        if not better and current < upper:
            return rng.randint(current + 1, upper)
        return current

    def passive_bot_level(self, pvp, rng):
        """Return a passive attacker's player level inside +/-20% of ours."""
        current = self._player_level_provider()
        if (
            not isinstance(current, (int, float))
            or isinstance(current, bool)
            or current < PVP_UNLOCK_LEVEL
        ):
            raise RuntimeError(
                "Passive PvP requires a known player level at or above "
                f"{PVP_UNLOCK_LEVEL}."
            )
        current = int(current)
        lower = max(1, int(round(current * 0.80)))
        upper = max(lower, int(round(current * 1.20)))
        return rng.randint(lower, upper)

    def apply_passive_bot_loss(self, pvp, bot):
        """Apply the normal Medal loss to a synthetic passive attacker."""
        attacker_medal = max(0, int(bot.get("medal", 0)))
        player_medal = self._player_medal_provider(pvp)

        if attacker_medal <= 100:
            loss = 0
        else:
            loss = _calculate_pvp_medal_change(attacker_medal, player_medal)

        bot["medal"] = max(0, attacker_medal - loss)
        return int(loss)

    def sync_population_after_passive_battle(self, pvp):
        """Update bot leagues and ranks after a passive result."""
        self.recalculate_local_ranks(pvp)
        for bot in self.ensure_population(pvp):
            bot["league"] = self.league_for_medal(bot.get("medal", 0))
        return int(pvp.get("rank", 0) or 0)

    def local_rank_rows(self, pvp, include_active_bot=None):
        """Return player/population rows sorted like a global normal-PvP ladder."""
        player_userid = str(pvp.get("local_player_userid", "local-player-1"))
        rows = [{
            "userid": player_userid,
            "medal": self._player_medal_provider(pvp),
            "_is_player": True,
        }]

        for bot in self.ensure_population(pvp):
            if isinstance(bot, dict):
                rows.append({
                    "userid": str(bot.get("userid", "")),
                    "medal": max(0, int(bot.get("medal", 0))),
                    "_bot": bot,
                })

        if isinstance(include_active_bot, dict):
            rows.append({
                "userid": str(include_active_bot.get("userid", "")),
                "medal": max(0, int(include_active_bot.get("medal", 0))),
                "_bot": include_active_bot,
                "_active": True,
            })

        rows.sort(
            key=lambda row: (
                -int(row["medal"]),
                0 if row.get("_is_player") else 1,
                str(row["userid"]),
            )
        )
        return rows

    def recalculate_local_ranks(self, pvp):
        """Rebuild synthetic normal-PvP ranks after a Medal change."""
        rows = self.local_rank_rows(pvp)
        player_position = 0
        player_userid = str(pvp.get("local_player_userid", "local-player-1"))

        if "pvp_rank_anchor" not in pvp:
            current_rank = int(pvp.get("rank", 10) or 10)
            player_position = next(
                (i for i, row in enumerate(rows) if row.get("_is_player")),
                0,
            )
            pvp["pvp_rank_anchor"] = max(1, current_rank - player_position)

        anchor = int(pvp.get("pvp_rank_anchor", 1))
        for index, row in enumerate(rows):
            rank = anchor + index
            if row.get("_is_player"):
                pvp["rank"] = int(rank)
                player_position = index
            elif isinstance(row.get("_bot"), dict):
                row["_bot"]["rank"] = int(rank)

        return int(pvp.get("rank", anchor + player_position))

    def rank_for_bot_medal(self, pvp, medal, userid="bid-active"):
        """Return the synthetic global rank a temporary active bot would have."""
        temp = {
            "userid": str(userid),
            "medal": max(0, int(medal)),
        }
        rows = self.local_rank_rows(pvp, include_active_bot=temp)
        anchor = int(pvp.get("pvp_rank_anchor", 1))
        if "pvp_rank_anchor" not in pvp:
            self.recalculate_local_ranks(pvp)
            rows = self.local_rank_rows(pvp, include_active_bot=temp)
            anchor = int(pvp.get("pvp_rank_anchor", 1))
        index = next(i for i, row in enumerate(rows) if row.get("_active"))
        return anchor + index

    # ------------------------------------------------------------------
    # Season history and synthetic Season Point maintenance
    # ------------------------------------------------------------------
    @staticmethod
    def record_season_history(updated, user_season):
        """Archive a completed PvP season while preserving its claim state."""
        if not isinstance(updated, dict) or not isinstance(user_season, dict):
            return False

        season_info = user_season.get("season")
        if not isinstance(season_info, dict):
            return False

        season_id = season_info.get("seasonid")
        if season_id is None:
            return False

        try:
            season_id = int(season_id)
            rank = int(user_season.get("rank", 0) or 0)
            medal = int(user_season.get("medal", 0) or 0)
        except (TypeError, ValueError):
            return False

        if rank <= 0:
            return False

        season_logs = updated.get("pvp_season_logs")
        if not isinstance(season_logs, dict):
            season_logs = {}
            updated["pvp_season_logs"] = season_logs

        history_key = str(season_id)
        existing = season_logs.get(history_key)
        if not isinstance(existing, dict):
            existing = season_logs.get(season_id)
        if not isinstance(existing, dict):
            existing = {}

        history_entry = dict(existing)
        history_entry.update({
            "seasonid": season_id,
            "medal": medal,
            "rank": rank,
            "tierid": user_season.get("tierid"),
            "rewarded": bool(existing.get("rewarded", False)),
        })

        changed = (
            season_logs.get(history_key) != history_entry
            or season_id in season_logs
        )
        if not changed:
            return False

        season_logs[history_key] = history_entry
        season_logs.pop(season_id, None)
        return True

    def ensure_bot_season_points(self, roster, season_id, player_score=None):
        """Initialise seasonal bot scores without flattening bots above the player."""
        grouped = {}
        for bot in roster:
            if not isinstance(bot, dict):
                continue
            bot["league"] = self.league_for_medal(bot.get("medal", 0))
            grouped.setdefault(int(bot["league"]), []).append(bot)

        for league_id, members in grouped.items():
            members.sort(
                key=lambda bot: (
                    -int(bot.get("medal", 0)),
                    str(bot.get("userid", "")),
                )
            )
            count = len(members)
            for index, bot in enumerate(members):
                if (
                    bot.get("season_id") != int(season_id)
                    or not isinstance(bot.get("season_points"), (int, float))
                ):
                    if count <= 1:
                        score = 50
                    else:
                        # Small 0-100 scale; no synthetic scores in the thousands.
                        score = int(round(100 * (1 - index / (count - 1))))
                    bot["season_points"] = score
                    bot["season_id"] = int(season_id)

    def load_season_points(self):
        """Decode and cache the official PvP season scoring table."""
        if self._season_points_cache is not None:
            return dict(self._season_points_cache)

        with self._season_config_lock:
            if self._season_points_cache is not None:
                return dict(self._season_points_cache)

            try:
                decoded = self._decoder_provider().decode("GSSeasonsPoints")
            except Exception as exc:
                raise RuntimeError(
                    "Could not decode GSSeasonsPoints from the local game bindata. "
                    "Check LEGENDS_BINDATA_PATH and the installed game files."
                ) from exc

            if not isinstance(decoded, dict):
                raise TypeError(
                    "GSSeasonsPoints decoded to an unexpected structure: "
                    f"{type(decoded).__name__}; expected a dictionary."
                )

            definitions = {}
            for entry_name, details in decoded.items():
                if not isinstance(entry_name, str) or not isinstance(details, dict):
                    raise TypeError("GSSeasonsPoints contains an invalid scoring entry.")

                enemies_remaining = details.get("enemiesRemaining")
                points = details.get("points")
                if (not isinstance(enemies_remaining, int)
                        or isinstance(enemies_remaining, bool)):
                    raise ValueError(
                        f"GSSeasonsPoints entry {entry_name!r} has an invalid enemiesRemaining value."
                    )
                if not isinstance(points, int) or isinstance(points, bool) or points < 0:
                    raise ValueError(
                        f"GSSeasonsPoints entry {entry_name!r} has an invalid points value."
                    )
                if enemies_remaining in definitions:
                    raise ValueError(
                        "GSSeasonsPoints contains duplicate enemiesRemaining value "
                        f"{enemies_remaining}."
                    )
                definitions[enemies_remaining] = points

            if 0 not in definitions:
                raise ValueError("GSSeasonsPoints does not define the win result (0 enemies remaining).")
            if not definitions:
                raise ValueError("GSSeasonsPoints decoded successfully but contained no scoring entries.")

            self._season_points_cache = definitions
            print(
                "PvP season scoring loaded from bindata: "
                f"{len(definitions)} result definitions."
            )
            return dict(definitions)

    def calculate_season_points(self, win, enemies_remaining):
        """Return Season Points using the decoded GSSeasonsPoints table."""
        definitions = self.load_season_points()
        if bool(win):
            return definitions[0]
        if enemies_remaining is None:
            return 0
        try:
            remaining = int(enemies_remaining)
        except (TypeError, ValueError, OverflowError):
            return 0
        if remaining <= 0:
            return 0
        return definitions.get(remaining, 0)

    def load_season_tiers(self):
        """Decode and cache the official PvP season leaderboard tiers."""
        if self._season_tiers_cache is not None:
            return [dict(tier) for tier in self._season_tiers_cache]

        with self._season_config_lock:
            if self._season_tiers_cache is not None:
                return [dict(tier) for tier in self._season_tiers_cache]

            try:
                decoded = self._decoder_provider().decode("GSSeasonsLeaderboard")
            except Exception as exc:
                raise RuntimeError(
                    "Could not decode GSSeasonsLeaderboard from the local game bindata. "
                    "Check LEGENDS_BINDATA_PATH and the installed game files."
                ) from exc

            if not isinstance(decoded, dict):
                raise TypeError(
                    "GSSeasonsLeaderboard decoded to an unexpected structure: "
                    f"{type(decoded).__name__}; expected a dictionary."
                )

            tiers = []
            seen_ids = set()
            for tier_key, details in decoded.items():
                if not isinstance(tier_key, str) or not isinstance(details, dict):
                    raise TypeError("GSSeasonsLeaderboard contains an invalid tier entry.")

                requirement = details.get("requirement")
                reward_id = details.get("rewardId")
                number = details.get("number")
                if (not isinstance(requirement, int) or isinstance(requirement, bool)):
                    raise ValueError(
                        f"GSSeasonsLeaderboard tier {tier_key!r} has an invalid requirement."
                    )
                if not isinstance(reward_id, str) or not reward_id.strip():
                    raise ValueError(
                        f"GSSeasonsLeaderboard tier {tier_key!r} has an invalid rewardId."
                    )
                if (not isinstance(number, int) or isinstance(number, bool) or number <= 0):
                    raise ValueError(
                        f"GSSeasonsLeaderboard tier {tier_key!r} has an invalid number."
                    )
                if reward_id in seen_ids:
                    raise ValueError(
                        f"GSSeasonsLeaderboard contains duplicate rewardId {reward_id!r}."
                    )
                seen_ids.add(reward_id)
                tiers.append({
                    "requirement": requirement,
                    "reward_id": reward_id,
                    "number": number,
                })

            if not tiers:
                raise ValueError("GSSeasonsLeaderboard decoded successfully but contained no tiers.")
            if sum(1 for tier in tiers if tier["requirement"] == -1) != 1:
                raise ValueError(
                    "GSSeasonsLeaderboard must contain exactly one -1 fallback tier."
                )

            tiers.sort(
                key=lambda tier: (
                    tier["requirement"] == -1,
                    -tier["requirement"],
                    tier["number"],
                )
            )
            self._season_tiers_cache = tiers
            print(
                "PvP season leaderboard tiers loaded from bindata: "
                f"{len(tiers)} tiers."
            )
            return [dict(tier) for tier in tiers]

    def season_tier_for_score(self, score):
        """Return the decoded reward tier for a Season Points total."""
        score = int(score)
        tiers = self.load_season_tiers()
        for tier in tiers:
            requirement = tier["requirement"]
            if requirement >= 0 and score >= requirement:
                return tier["reward_id"]
        return next(
            tier["reward_id"] for tier in tiers
            if tier["requirement"] == -1
        )

    def load_league_definitions(self):
        """Decode and cache normal-PvP league IDs and Medal boundaries."""
        if self._league_definitions_cache is not None:
            return dict(self._league_definitions_cache)

        with self._league_definitions_lock:
            if self._league_definitions_cache is not None:
                return dict(self._league_definitions_cache)

            try:
                decoded = self._decoder_provider().decode("GSPvPLeagues")
            except Exception as exc:
                raise RuntimeError(
                    "Could not decode GSPvPLeagues from the local game bindata. "
                    "Check LEGENDS_BINDATA_PATH and the installed game files."
                ) from exc

            if not isinstance(decoded, dict):
                raise TypeError(
                    "GSPvPLeagues decoded to an unexpected structure: "
                    f"{type(decoded).__name__}; expected a dictionary."
                )

            parsed = {}
            rank_limits = []
            for league_key, details in decoded.items():
                if (not isinstance(league_key, int) or isinstance(league_key, bool)
                        or not isinstance(details, dict)):
                    raise TypeError("GSPvPLeagues contains an invalid league dictionary entry.")

                league_id = details.get("id")
                if (not isinstance(league_id, int) or isinstance(league_id, bool)
                        or league_id != league_key):
                    raise ValueError(
                        f"GSPvPLeagues key {league_key!r} does not match its record ID "
                        f"{league_id!r}."
                    )

                medal_end = details.get("medalEnd")
                rank_limit = details.get("rankLimit")
                if (not isinstance(medal_end, int) or isinstance(medal_end, bool)
                        or medal_end <= 0):
                    raise ValueError(
                        f"GSPvPLeagues entry {league_id} has an invalid medalEnd value."
                    )
                if (not isinstance(rank_limit, int) or isinstance(rank_limit, bool)
                        or rank_limit <= 0):
                    raise ValueError(
                        f"GSPvPLeagues entry {league_id} has an invalid rankLimit value."
                    )

                parsed[league_id] = {
                    "medal_end": medal_end,
                    "rank_limit": rank_limit,
                }
                rank_limits.append(rank_limit)

            if not parsed:
                raise ValueError("GSPvPLeagues decoded successfully but contained no leagues.")

            normal_rank_limit = max(rank_limits)
            definitions = {
                league_id: details
                for league_id, details in sorted(parsed.items())
                if details["rank_limit"] == normal_rank_limit
            }
            league_ids = list(definitions)
            if not league_ids or league_ids != list(range(len(league_ids))):
                raise ValueError(
                    "GSPvPLeagues does not contain a contiguous set of normal Medal leagues "
                    "starting at league 0."
                )

            medal_ends = [details["medal_end"] for details in definitions.values()]
            if any(current <= previous for previous, current in zip(medal_ends, medal_ends[1:])):
                raise ValueError("GSPvPLeagues normal Medal boundaries are not strictly increasing.")

            self._league_definitions_cache = definitions
            print(
                "PvP league definitions loaded from bindata: "
                f"{len(definitions)} normal Medal leagues."
            )
            return dict(definitions)

    def league_for_medal(self, medal):
        """Return the decoded normal-PvP league ID for a normal Medal total."""
        medal = max(0, int(medal or 0))
        definitions = self.load_league_definitions()
        for league_id, details in definitions.items():
            if medal <= details["medal_end"]:
                return league_id
        return next(reversed(definitions))

    def league_medal_range(self, league_id):
        """Return the inclusive Medal range for a normal league's local bot distribution."""
        definitions = self.load_league_definitions()
        league_ids = list(definitions)
        index = max(0, min(int(league_id), len(league_ids) - 1))
        selected_id = league_ids[index]
        previous_end = definitions[league_ids[index - 1]]["medal_end"] if index > 0 else -1
        low = previous_end + 1
        high = definitions[selected_id]["medal_end"]

        # The final league's official medalEnd is the Int32 maximum. Keep the
        # existing 120,000 ceiling for synthetic bot distribution only.
        if index == len(league_ids) - 1:
            high = min(high, 120000)

        return low, high



# ----------------------------------------------------------------------
# PvP reward and season scoring calculations
# ----------------------------------------------------------------------
def _calculate_pvp_medal_change(player_medal, opponent_medal):
    """Recovered normal-PvP medal formula from PvpController.Finish()."""
    player_medal = int(player_medal)
    opponent_medal = int(opponent_medal)
    diff = opponent_medal - player_medal

    # C# integer division truncates toward zero; Python // would be wrong for
    # negative differences, so explicitly truncate a real quotient.
    bucket = int(diff / 400)
    import math
    value = 5.0 + 45.0 * (1.0 - 1.0 / (1.0 + math.pow(10.0, bucket)))
    return int(value)
