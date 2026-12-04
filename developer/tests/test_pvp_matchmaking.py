"""Tests for global Medal-based PvP matchmaking."""

import unittest
from unittest.mock import patch

from pvp import PvpService


class _FixedRng:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value

    @staticmethod
    def choice(pool):
        return pool[0]


class PvpMatchmakingTests(unittest.TestCase):
    def make_service(self, player_medal, bots):
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=len(bots),
            population_count=len(bots),
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: player_medal,
            player_level_provider=lambda: 50,
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=lambda _number: {},
        )
        service.ensure_population = lambda _pvp: bots
        service.league_for_medal = lambda medal: int(medal) // 1000
        service.recalculate_local_ranks = lambda _pvp: None
        service.rank_for_bot_medal = lambda _pvp, _medal, _userid: 1
        service.league_medal_range = lambda _league: self.fail(
            "Matchmaking must not use league Medal boundaries."
        )
        return service

    @staticmethod
    def make_bot(userid, medal, role="combat", units=True):
        return {
            "userid": userid,
            "medal": medal,
            "local_role": role,
            "units": {"character": {}} if units else {},
            "matched": {},
        }

    def select_with_roll(self, service, pvp, roll):
        with patch("random.SystemRandom", return_value=_FixedRng(roll)):
            return service.take_rolling_bot(pvp)

    def test_matchmaking_uses_global_combat_pool_across_leagues(self):
        player_medal = 1000
        bot = self.make_bot("cross-league-bot", 5000)
        service = self.make_service(player_medal, [bot])

        selected = self.select_with_roll(service, {}, 0.9)

        self.assertIs(selected, bot)
        self.assertEqual(selected["league"], 5)

    def test_twenty_percent_band_and_original_bucket_weights_are_preserved(self):
        player_medal = 1000
        bots = [
            self.make_bot("easier", 799),
            self.make_bot("similar-low", 800),
            self.make_bot("similar-high", 1200),
            self.make_bot("harder", 1201),
        ]
        service = self.make_service(player_medal, bots)

        self.assertEqual(self.select_with_roll(service, {}, 0.10)["userid"], "easier")
        self.assertEqual(self.select_with_roll(service, {}, 0.50)["userid"], "similar-low")
        self.assertEqual(self.select_with_roll(service, {}, 0.90)["userid"], "harder")

    def test_similarity_band_has_minimum_of_fifty_medals(self):
        bots = [
            self.make_bot("easier", 49),
            self.make_bot("similar-low", 50),
            self.make_bot("similar-high", 150),
            self.make_bot("harder", 151),
        ]
        service = self.make_service(100, bots)

        self.assertEqual(self.select_with_roll(service, {}, 0.10)["userid"], "easier")
        self.assertEqual(self.select_with_roll(service, {}, 0.50)["userid"], "similar-low")
        self.assertEqual(self.select_with_roll(service, {}, 0.90)["userid"], "harder")

    def test_population_only_and_teamless_bots_are_not_combat_candidates(self):
        valid = self.make_bot("valid", 5000)
        population_only = self.make_bot("population-only", 1000, role="population")
        teamless = self.make_bot("teamless", 1000, units=False)
        service = self.make_service(1000, [population_only, teamless, valid])

        selected = self.select_with_roll(service, {}, 0.5)

        self.assertIs(selected, valid)


if __name__ == "__main__":
    unittest.main()
