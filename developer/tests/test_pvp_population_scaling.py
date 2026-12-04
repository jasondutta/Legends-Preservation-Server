"""Tests for the lightweight PvP population and combat-ready subset."""

import json
import tempfile
import unittest
from pathlib import Path

from pvp import PvpService, PVP_LEADERBOARD_BOT_COUNT, PVP_ROLLING_COMBAT_BOT_COUNT


class PvpPopulationScalingTests(unittest.TestCase):
    def _service(self, roster_file, generator, *, population_count=5, combat_count=2):
        service = PvpService(
            state_store=None,
            roster_file=roster_file,
            roster_version=1,
            roster_target_count=population_count,
            population_count=population_count,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: 100,
            player_level_provider=lambda: 50,
            next_bot_name_provider=lambda _pvp: ("PilotOne", "male", "en"),
            bot_generator_provider=generator,
            combat_count=combat_count,
        )
        service.league_for_medal = lambda _medal: 0
        service.league_medal_range = lambda _league: (0, 1000)
        return service

    def test_population_target_and_combat_subset_are_separate(self):
        self.assertEqual(PVP_LEADERBOARD_BOT_COUNT, 3000)
        self.assertEqual(PVP_ROLLING_COMBAT_BOT_COUNT, 200)

    def test_active_combat_count_is_clamped_to_total_population(self):
        service = self._service("unused.json", lambda _number: {}, population_count=5, combat_count=8)
        self.assertEqual(service._combat_count, 5)
        self.assertTrue(service._combat_count_was_clamped)

    def test_active_combat_count_is_not_changed_when_within_population(self):
        service = self._service("unused.json", lambda _number: {}, population_count=5, combat_count=3)
        self.assertEqual(service._combat_count, 3)
        self.assertFalse(service._combat_count_was_clamped)

    def test_only_combat_subset_receives_generated_teams(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            roster_file = str(Path(temp_dir) / "pvp_bots.json")

            def generate(number, *, player_level):
                return {
                    "units": {f"character-{number}": {"power": 100}},
                    "team_power": 100,
                    "level": player_level,
                    "gears": {},
                    "accessories": {},
                    "team_bridge": {},
                    "team_attack": {},
                    "team_defend": {},
                }

            from unittest.mock import Mock
            generator = Mock(side_effect=generate)
            service = self._service(roster_file, generator)

            roster = service.ensure_population({})

            self.assertEqual(len(roster), 5)
            self.assertEqual(generator.call_count, 2)
            combat_bots = [bot for bot in roster if bot["local_role"] == "combat"]
            population_bots = [bot for bot in roster if bot["local_role"] == "population"]

            self.assertEqual(len(combat_bots), 2)
            self.assertEqual(len(population_bots), 3)
            for bot in combat_bots:
                self.assertTrue(bot["units"])
                self.assertIn("team_power", bot)
            for bot in population_bots:
                self.assertNotIn("units", bot)
                self.assertNotIn("team_power", bot)
                self.assertNotIn("team_attack", bot)

            with open(roster_file, "r", encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(len(saved["bots"]), 5)

    def test_active_matchmaking_uses_only_combat_ready_bots(self):
        service = self._service("unused.json", lambda _number: {})
        combat_bot = {
            "userid": "combat-1", "username": "CombatPilot", "medal": 100,
            "local_role": "combat", "units": {"one": {"power": 100}},
        }
        population_bot = {
            "userid": "population-1", "username": "LeaderboardPilot", "medal": 100,
            "local_role": "population",
        }
        service.ensure_population = lambda _pvp: [population_bot, combat_bot]
        service.league_medal_range = lambda _league: (0, 1000)
        service.recalculate_local_ranks = lambda _pvp: None
        service.rank_for_bot_medal = lambda *_args: 1

        selected = service.take_rolling_bot({})

        self.assertIs(selected, combat_bot)

    def test_passive_defence_uses_only_combat_ready_bots(self):
        service = self._service("unused.json", lambda _number: {})
        combat_bot = {
            "userid": "combat-1", "username": "CombatPilot", "medal": 40,
            "local_role": "combat", "units": {"one": {"power": 100}},
        }
        population_bot = {
            "userid": "population-1", "username": "LeaderboardPilot", "medal": 50,
            "local_role": "population",
        }
        service.ensure_population = lambda _pvp: [population_bot, combat_bot]

        selected = service.choose_passive_attacker({}, better_rank=False)

        self.assertIs(selected, combat_bot)


if __name__ == "__main__":
    unittest.main()
