"""Tests for bindata-backed PvP season scoring and leaderboard tiers."""

import unittest

from pvp import PvpService


class FakeDecoder:
    def __init__(self):
        self.calls = []
        self.assets = {
            "GSSeasonsPoints": {
                "Win": {"enemiesRemaining": 0, "points": 50},
                "Loss_ER1": {"enemiesRemaining": 1, "points": 35},
                "Loss_ER2": {"enemiesRemaining": 2, "points": 25},
                "Loss_ER3": {"enemiesRemaining": 3, "points": 15},
                "Loss_ER4": {"enemiesRemaining": 4, "points": 5},
            },
            "GSPvPLeagues": {
                **{
                    league_id: {
                        "id": league_id,
                        "medalEnd": (league_id + 1) * 1000,
                        "rankLimit": 100000,
                    }
                    for league_id in range(14)
                },
                14: {"id": 14, "medalEnd": 15000, "rankLimit": 500},
                15: {"id": 15, "medalEnd": 16000, "rankLimit": 30},
            },
            "GSSeasonsLeaderboard": {
                "Tier 01": {"requirement": 100, "rewardId": "Tier 01", "number": 1},
                "Tier 02": {"requirement": 500, "rewardId": "Tier 02", "number": 2},
                "Tier 03": {"requirement": 1000, "rewardId": "Tier 03", "number": 3},
                "Tier 04": {"requirement": 5000, "rewardId": "Tier 04", "number": 4},
                "Tier 05": {"requirement": 10000, "rewardId": "Tier 05", "number": 5},
                "Tier 06": {"requirement": -1, "rewardId": "Tier 06", "number": 6},
            },
        }

    def decode(self, asset_name):
        self.calls.append(asset_name)
        return self.assets[asset_name]


class PvpSeasonBindataTests(unittest.TestCase):
    def setUp(self):
        self.decoder = FakeDecoder()
        self.service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=1,
            population_count=1,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda pvp: 0,
            player_level_provider=lambda: 1,
            next_bot_name_provider=lambda pvp: ("Test", "male", "en"),
            bot_generator_provider=lambda number: {},
            decoder_provider=lambda: self.decoder,
        )

    def test_season_points_use_decoded_table(self):
        self.assertEqual(self.service.calculate_season_points(True, None), 50)
        self.assertEqual(self.service.calculate_season_points(False, 1), 35)
        self.assertEqual(self.service.calculate_season_points(False, 2), 25)
        self.assertEqual(self.service.calculate_season_points(False, 3), 15)
        self.assertEqual(self.service.calculate_season_points(False, 4), 5)
        self.assertEqual(self.service.calculate_season_points(False, None), 0)
        self.assertEqual(self.service.calculate_season_points(False, 0), 0)
        self.assertEqual(self.service.calculate_season_points(False, 5), 0)

    def test_season_points_table_is_cached(self):
        self.service.calculate_season_points(True, None)
        self.service.calculate_season_points(False, 1)
        self.assertEqual(self.decoder.calls.count("GSSeasonsPoints"), 1)

    def test_season_points_baselines_match_effective_leagues(self):
        expected = {
            **{league_id: 50 for league_id in range(4)},
            **{league_id: 100 for league_id in range(4, 9)},
            **{league_id: 200 for league_id in range(9, 14)},
            14: 300,
            15: 300,
        }
        for league_id, score in expected.items():
            with self.subTest(league_id=league_id):
                self.assertEqual(self.service.season_points_baseline(league_id), score)

    def test_omega_leagues_use_combined_local_medal_rank_not_rank_anchor(self):
        roster = [
            {"userid": f"bot-{index:04d}", "medal": 20000 - index if index < 500 else 1000}
            for index in range(501)
        ]
        pvp = {"local_player_userid": "player", "pvp_rank_anchor": 900000}
        self.service._player_medal_provider = lambda current: 0
        assignments, player_league = self.service.season_league_assignments(pvp, roster)
        self.assertEqual(player_league, 0)
        self.assertEqual(assignments["bot-0000"], 15)
        self.assertEqual(assignments["bot-0029"], 15)
        self.assertEqual(assignments["bot-0030"], 14)
        self.assertEqual(assignments["bot-0499"], 14)
        self.assertEqual(assignments["bot-0500"], 0)

    def test_bot_season_points_use_effective_league_baseline_and_preserve_existing(self):
        roster = [
            {"userid": f"bot-{index:04d}", "medal": 20000 - index if index < 500 else 1000,
             "season_id": None, "season_points": None}
            for index in range(501)
        ]
        roster.append({
            "userid": "existing", "medal": 10000,
            "season_id": 8, "season_points": 777,
        })
        pvp = {"local_player_userid": "player"}
        self.service._player_medal_provider = lambda current: 0
        self.service.ensure_bot_season_points(roster, 8, pvp)
        self.assertEqual(roster[0]["season_points"], 300)
        self.assertEqual(roster[30]["season_points"], 300)
        self.assertEqual(roster[500]["season_points"], 50)
        self.assertEqual(roster[-1]["season_points"], 777)
        roster[-1]["season_points"] = 812
        self.service.ensure_bot_season_points(roster, 8, pvp)
        self.assertEqual(roster[-1]["season_points"], 812)

    def test_tier_thresholds_use_decoded_table(self):
        cases = (
            (0, "Tier 06"),
            (99, "Tier 06"),
            (100, "Tier 01"),
            (499, "Tier 01"),
            (500, "Tier 02"),
            (999, "Tier 02"),
            (1000, "Tier 03"),
            (4999, "Tier 03"),
            (5000, "Tier 04"),
            (9999, "Tier 04"),
            (10000, "Tier 05"),
        )
        for score, expected in cases:
            with self.subTest(score=score):
                self.assertEqual(self.service.season_tier_for_score(score), expected)

    def test_tier_table_is_cached(self):
        self.service.season_tier_for_score(100)
        self.service.season_tier_for_score(500)
        self.assertEqual(self.decoder.calls.count("GSSeasonsLeaderboard"), 1)


if __name__ == "__main__":
    unittest.main()
