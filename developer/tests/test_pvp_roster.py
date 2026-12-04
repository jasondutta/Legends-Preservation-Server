"""Tests for safe regeneration of persistent PvP bot teams."""

import unittest
from unittest.mock import Mock, patch

import server
from pvp import PvpService


class PvpRosterRegenerationTests(unittest.TestCase):
    def test_missing_player_level_remains_unknown(self):
        with patch.object(
            server._ACCOUNT_SERVICE,
            "load_player_data",
            return_value={"player": {}, "metadata": {}},
        ):
            self.assertIsNone(server._player_level_for_pvp())

    def test_regeneration_replaces_team_fields_but_preserves_roster_state(self):
        bot = {
            "userid": "bid-pvp-pop-0001",
            "username": "Persistent Pilot",
            "level": 38,
            "units": {"old-character": {"power": 100}},
            "gears": {"1": {"gearid": "old-gear"}},
            "accessories": {},
            "team_bridge": {},
            "team_power": 400,
            "team_attack": {"_0": "old-character"},
            "team_defend": {"_0": "old-character"},
            "medal": 12345,
            "league": 8,
            "rank": 17,
            "season_points": 250,
            "season_id": 69,
            "matched": {"opponent": {"count": 3}},
            "local_role": "population",
        }
        generated = {
            "userid": "bid-local-001",
            "username": "Local Bot 1",
            "level": 36,
            "units": {"new-character": {"power": 50}},
            "gears": {"1": {"gearid": "new-gear"}},
            "accessories": {"1": {"accessoryid": "new-accessory"}},
            "team_bridge": {"new": True},
            "team_power": 200,
            "team_attack": {"_0": "new-character"},
            "team_defend": {"_0": "new-character"},
            "medal": 0,
            "rank": 2124,
        }

        generate = Mock(return_value=generated)
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=1,
            population_count=1,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: 0,
            player_level_provider=Mock(return_value=72),
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=generate,
        )

        count = service.regenerate_bot_teams([bot])

        self.assertEqual(count, 1)
        generate.assert_called_once_with(1, player_level=38)
        self.assertEqual(bot["level"], 36)
        self.assertEqual(bot["units"], generated["units"])
        self.assertEqual(bot["team_power"], 200)
        self.assertEqual(bot["gears"], generated["gears"])
        self.assertEqual(bot["accessories"], generated["accessories"])
        self.assertEqual(bot["team_attack"], generated["team_attack"])
        self.assertEqual(bot["team_defend"], generated["team_defend"])

        for field, expected in {
            "userid": "bid-pvp-pop-0001",
            "username": "Persistent Pilot",
            "medal": 12345,
            "league": 8,
            "rank": 17,
            "season_points": 250,
            "season_id": 69,
            "matched": {"opponent": {"count": 3}},
            "local_role": "population",
        }.items():
            self.assertEqual(bot[field], expected, field)

    def test_non_dictionary_roster_entries_are_skipped(self):
        generate = Mock()
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=1,
            population_count=1,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: 0,
            player_level_provider=lambda: 72,
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=generate,
        )

        count = service.regenerate_bot_teams([None, "invalid"])
        self.assertEqual(count, 0)
        generate.assert_not_called()

    def test_rolling_bot_generation_uses_its_own_medal_league_level(self):
        generate = Mock(return_value={"units": {"unit": {}}, "level": 8})
        player_level_provider = Mock(return_value=72)
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=1,
            population_count=0,
            combat_count=0,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: 0,
            player_level_provider=player_level_provider,
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=generate,
        )

        # An empty population isolates rolling-opponent generation from the
        # persistent roster's separate team-generation path during rank calculation.
        # Keep this unit test independent of the installed game bindata.
        # The league boundaries themselves are covered by the distribution tests.
        with (
            patch.object(service, "league_for_medal", return_value=7),
            patch.object(service, "league_medal_range", return_value=(12701, 19400)),
        ):
            bot = service.make_rolling_bot({}, 19400)

        generate.assert_called_once()
        args, kwargs = generate.call_args
        self.assertEqual(args, (1,))
        self.assertGreaterEqual(kwargs["player_level"], 65)
        self.assertLessEqual(kwargs["player_level"], 99)
        self.assertEqual(bot["level"], kwargs["player_level"])
        self.assertEqual(bot["league"], 7)
        player_level_provider.assert_not_called()

    def test_passive_attacker_level_comes_from_attacker_not_human_player(self):
        player_level_provider = Mock(return_value=72)
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=1,
            population_count=1,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: 0,
            player_level_provider=player_level_provider,
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=Mock(),
        )

        self.assertEqual(service.passive_bot_level({"level": 44, "medal": 5000}), 44)
        player_level_provider.assert_not_called()


if __name__ == "__main__":
    unittest.main()
