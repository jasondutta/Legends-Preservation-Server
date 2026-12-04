"""Tests for the dynamic Gaussian PvP combat-bot population."""

import unittest

from pvp import PvpService


class PvpCombatDistributionTests(unittest.TestCase):
    def make_service(self, player_medal=50000, population_count=1000, combat_count=200):
        service = PvpService(
            state_store=None,
            roster_file="unused-pvp-roster.json",
            roster_version=1,
            roster_target_count=population_count,
            population_count=population_count,
            ranking_version=1,
            bot_power_modifier=1.0,
            player_medal_provider=lambda _pvp: player_medal,
            player_level_provider=lambda: 50,
            next_bot_name_provider=lambda _pvp: ("Unused", "male", "en"),
            bot_generator_provider=lambda _number: {},
            combat_count=combat_count,
        )
        service.league_for_medal = lambda medal: int(medal) // 10000
        return service

    @staticmethod
    def make_population(count=1000):
        return [
            {
                "userid": f"bid-pvp-pop-{index + 1:04d}",
                "username": f"Bot {index + 1}",
                "medal": index * 100,
                "league": (index * 100) // 10000,
                "rank": index + 1,
                "local_role": "combat" if index < 200 else "population",
                "matched": {},
            }
            for index in range(count)
        ]

    def test_combat_medals_form_gaussian_cluster_and_population_scores_stay_unchanged(self):
        service = self.make_service()
        population = self.make_population()
        original_medals = {
            bot["userid"]: bot["medal"] for bot in population
        }

        combat, changed = service.assign_combat_bot_medals(population, 50000)

        self.assertTrue(changed)
        self.assertEqual(len(combat), 200)
        self.assertEqual(
            sum(1 for bot in population if bot["local_role"] == "combat"),
            200,
        )
        self.assertAlmostEqual(
            sum(bot["medal"] for bot in combat) / len(combat),
            50000,
            delta=2,
        )

        within_similarity_band = sum(
            1 for bot in combat
            if 40000 <= bot["medal"] <= 60000
        )
        self.assertGreaterEqual(within_similarity_band, 145)
        self.assertLessEqual(within_similarity_band, 180)

        combat_ids = {bot["userid"] for bot in combat}
        for bot in population:
            if bot["userid"] not in combat_ids:
                self.assertEqual(bot["medal"], original_medals[bot["userid"]])
                self.assertEqual(bot["local_role"], "population")

    def test_combat_cohort_rotates_when_player_progresses(self):
        service = self.make_service()
        population = self.make_population()

        first_cohort, changed = service.assign_combat_bot_medals(population, 50000)
        self.assertTrue(changed)
        first_ids = {bot["userid"] for bot in first_cohort}

        second_cohort, changed = service.assign_combat_bot_medals(population, 60000)
        self.assertTrue(changed)
        second_ids = {bot["userid"] for bot in second_cohort}

        self.assertEqual(len(second_ids), 200)
        self.assertNotEqual(first_ids, second_ids)
        self.assertTrue(first_ids - second_ids)
        self.assertTrue(second_ids - first_ids)
        self.assertEqual(
            service._combat_distribution_config["anchor_medal"],
            60000,
        )

    def test_small_medal_changes_do_not_rebalance_the_combat_cohort(self):
        service = self.make_service()
        population = self.make_population()

        first_cohort, changed = service.assign_combat_bot_medals(population, 50000)
        self.assertTrue(changed)
        original = {
            bot["userid"]: bot["medal"] for bot in population
        }

        same_cohort, changed = service.assign_combat_bot_medals(population, 52000)

        self.assertFalse(changed)
        self.assertEqual(
            {bot["userid"] for bot in same_cohort},
            {bot["userid"] for bot in first_cohort},
        )
        self.assertEqual(
            {bot["userid"]: bot["medal"] for bot in population},
            original,
        )


if __name__ == "__main__":
    unittest.main()
