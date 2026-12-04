"""Tests for initial synthetic PvP bot Medal allocation."""

import copy
import unittest

from pvp import PvpService


class PvpBotMedalDistributionTests(unittest.TestCase):
    def _service(self, population_count):
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=population_count,
            population_count=population_count,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: 0,
            player_level_provider=lambda: None,
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=lambda _number: {},
        )
        # Representative decoded league boundaries; the final league uses
        # the same 120,000 synthetic ceiling as the production range helper.
        service.league_medal_range = lambda league_id: (
            [(0, 150), (151, 250), (251, 1305), (1306, 2707),
             (2708, 4609), (4610, 7021), (7022, 12725),
             (12726, 19428), (19429, 27031), (27032, 35635),
             (35636, 45158), (45159, 60863), (60864, 78055),
             (78056, 120000)][league_id]
        )
        return service

    @staticmethod
    def _population(count):
        return [
            {
                "userid": f"bot-{index:04d}",
                "username": f"Pilot{index:04d}",
                "medal": 999,
                "league": 13,
                "rank": index,
                "season_points": 100 + index,
                "season_id": 73,
                "matched": {"opponent": {"count": index % 4}},
                "local_role": "combat" if index < 200 else "population",
                "units": {"unit": {"power": index}} if index < 200 else {},
            }
            for index in range(count)
        ]

    def test_three_thousand_bot_quota_and_elite_top_five_hundred(self):
        service = self._service(3000)
        population = self._population(3000)

        service.assign_initial_bot_medals(population)

        counts = {}
        for bot in population:
            counts[bot["league"]] = counts.get(bot["league"], 0) + 1
        self.assertEqual(
            counts,
            {0: 25, 1: 50, 2: 125, 3: 300, 4: 100, 5: 150,
             6: 200, 7: 250, 8: 300, 9: 100, 10: 150, 11: 200,
             12: 250, 13: 800},
        )

        league_13 = [bot["medal"] for bot in population if bot["league"] == 13]
        regular_high = 78056 + int((120000 - 78056) * 0.40)
        elite = [medal for medal in league_13 if medal > regular_high]
        regular = [medal for medal in league_13 if medal <= regular_high]
        self.assertEqual(len(regular), 300)
        self.assertEqual(len(elite), 500)
        self.assertGreater(min(elite), max(regular))
        self.assertEqual(sum(medal in elite for medal in sorted(
            (bot["medal"] for bot in population), reverse=True
        )[:500]), 500)

        for bot in population:
            low, high = service.league_medal_range(bot["league"])
            self.assertLessEqual(low, bot["medal"])
            self.assertLessEqual(bot["medal"], high)

    def test_distribution_is_deterministic_for_same_roster_ids(self):
        first = self._population(3000)
        second = copy.deepcopy(first)
        service = self._service(3000)

        service.assign_initial_bot_medals(first)
        service.assign_initial_bot_medals(second)

        first_values = {bot["userid"]: (bot["medal"], bot["league"]) for bot in first}
        second_values = {bot["userid"]: (bot["medal"], bot["league"]) for bot in second}
        self.assertEqual(first_values, second_values)

    def test_preserves_identity_teams_season_and_history(self):
        population = self._population(3000)
        before = copy.deepcopy(population)
        service = self._service(3000)

        service.assign_initial_bot_medals(population)

        for original, updated in zip(before, population):
            for field in (
                "userid", "username", "season_points", "season_id",
                "matched", "local_role", "units",
            ):
                self.assertEqual(updated[field], original[field], field)
            self.assertEqual(updated["rank"], 0)

    def test_nonstandard_roster_sizes_assign_every_bot(self):
        for count in (1500, 3600):
            with self.subTest(count=count):
                population = self._population(count)
                service = self._service(count)

                service.assign_initial_bot_medals(population)

                self.assertEqual(len(population), count)
                self.assertTrue(all(isinstance(bot["medal"], int) for bot in population))
                self.assertTrue(all(0 <= bot["league"] <= 13 for bot in population))


if __name__ == "__main__":
    unittest.main()
