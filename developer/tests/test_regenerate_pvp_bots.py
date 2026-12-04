"""Tests for Gaussian combat Medals and league-based bot levels."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from developer import regenerate_pvp_bots as regen
from pvp_bot_distribution import (
    LEAGUE_LEVEL_RANGES,
    apply_combat_medal_distribution,
    assign_bot_player_level,
)


class FakeGenerator:
    def __init__(self):
        self.calls = []

    def generate_pvp_bot(self, *, bot_number, player_level, power_modifier):
        self.calls.append((bot_number, player_level, power_modifier))
        units = {
            f"unit-{index}": {"power": player_level * 10}
            for index in range(4)
        }
        assignments = {
            f"_{index}": character_id
            for index, character_id in enumerate(units)
        }
        return {
            "level": player_level,
            "avatar": None,
            "units": units,
            "gears": {},
            "accessories": {},
            "team_bridge": {},
            "team_power": player_level * 40,
            "team_attack": assignments,
            "team_defend": dict(assignments),
        }


def make_roster(count=3000):
    return [
        {
            "userid": f"bid-pvp-pop-{index + 1:04d}",
            "username": f"Pilot {index + 1}",
            "medal": index * 40,
            "league": regen.league_for_medal(index * 40),
            "rank": index + 1,
            "season_points": 100,
        }
        for index in range(count)
    ]


class BotLevelDistributionTests(unittest.TestCase):
    def test_league_ranges_match_agreed_distribution(self):
        self.assertEqual(LEAGUE_LEVEL_RANGES, {
            0: (8, 11), 1: (8, 30), 2: (12, 40), 3: (18, 52),
            4: (28, 65), 5: (38, 78), 6: (50, 90), 7: (65, 99),
            8: (75, 99), 9: (85, 99), 10: (90, 99), 11: (94, 99),
            12: (96, 99), 13: (97, 99),
        })

    def test_level_assignment_is_deterministic_for_bot_identity(self):
        bot_a = {"userid": "bot-stable-001"}
        bot_b = {"userid": "bot-stable-001"}
        first = assign_bot_player_level(bot_a, 7, 18000, (12701, 19400))
        second = assign_bot_player_level(bot_b, 7, 18000, (12701, 19400))
        self.assertEqual(first, second)

    def test_bronze_one_uses_the_agreed_weighted_levels(self):
        counts = {level: 0 for level in range(8, 12)}
        for index in range(2000):
            bot = {"userid": f"bronze-{index:04d}"}
            level = assign_bot_player_level(bot, 0, 50, (0, 100))
            counts[level] += 1
        self.assertGreater(counts[8] / 2000, 0.65)
        self.assertLess(counts[8] / 2000, 0.75)
        middle = (counts[9] + counts[10]) / 2000
        self.assertGreater(middle, 0.15)
        self.assertLess(middle, 0.25)
        self.assertGreater(counts[11] / 2000, 0.05)
        self.assertLess(counts[11] / 2000, 0.15)

    def test_gold_two_and_higher_can_reach_level_99(self):
        found_99 = False
        for index in range(1000):
            bot = {"userid": f"gold-two-{index:04d}"}
            level = assign_bot_player_level(bot, 7, 19400, (12701, 19400))
            found_99 = found_99 or level == 99
        self.assertTrue(found_99)


class CombatDistributionTests(unittest.TestCase):
    def test_gaussian_distribution_is_deterministic_and_centred(self):
        first = [
            {"userid": f"combat-{index:03d}", "medal": 3000}
            for index in range(200)
        ]
        second = [dict(bot) for bot in first]
        sigma_a = apply_combat_medal_distribution(first, 4000, regen.league_for_medal)
        sigma_b = apply_combat_medal_distribution(second, 4000, regen.league_for_medal)

        self.assertEqual(sigma_a, 600.0)
        self.assertEqual(sigma_a, sigma_b)
        self.assertEqual(
            [bot["medal"] for bot in first],
            [bot["medal"] for bot in second],
        )
        self.assertAlmostEqual(
            sum(bot["medal"] for bot in first) / len(first),
            4000,
            delta=1.0,
        )
        self.assertTrue(all(0 <= bot["medal"] <= regen.MEDAL_CAP for bot in first))

    def test_gaussian_uses_minimum_sigma_at_low_medals(self):
        bots = [{"userid": f"low-{i}", "medal": 0} for i in range(200)]
        sigma = apply_combat_medal_distribution(bots, 100, regen.league_for_medal)
        self.assertEqual(sigma, 50.0)

    def test_combat_cohort_selects_closest_medal_identities(self):
        bots = [
            {"userid": f"bot-{i:04d}", "medal": i * 100}
            for i in range(300)
        ]
        selected = regen.select_combat_bots(bots, 15000, 200)
        self.assertEqual(len(selected), 200)
        self.assertEqual(
            selected,
            sorted(bots, key=lambda b: (abs(b["medal"] - 15000), b["userid"]))[:200],
        )


class RosterPreparationTests(unittest.TestCase):
    def test_3000_roster_has_200_combat_and_2800_population(self):
        bots = make_roster()
        generator = FakeGenerator()
        prepared, combat, distribution, config = regen.prepare_roster(
            bots, 4000, 1.0, generator
        )

        combat_bots = [bot for bot in prepared if bot["local_role"] == "combat"]
        population_bots = [bot for bot in prepared if bot["local_role"] == "population"]
        self.assertEqual(len(prepared), 3000)
        self.assertEqual(len(combat_bots), 200)
        self.assertEqual(len(population_bots), 2800)
        self.assertEqual(len(generator.calls), 200)
        self.assertEqual(distribution["combat_count"], 200)
        self.assertEqual(config["level_distribution_version"], 1)

    def test_prepared_roster_validation_reports_team_and_medal_ranges(self):
        prepared, _combat, _distribution, _config = regen.prepare_roster(
            make_roster(), 4000, 1.0, FakeGenerator()
        )
        report = regen.validate_prepared_roster(prepared)
        self.assertEqual(report["combat_min_power"] > 0, True)
        self.assertEqual(report["combat_max_power"] >= report["combat_min_power"], True)
        self.assertEqual(report["combat_min_medal"] <= report["combat_max_medal"], True)
        self.assertEqual(sum(report["league_counts"].values()), 3000)

    def test_prepared_roster_validation_rejects_missing_combat_units(self):
        prepared, _combat, _distribution, _config = regen.prepare_roster(
            make_roster(), 4000, 1.0, FakeGenerator()
        )
        combat_bot = next(bot for bot in prepared if bot["local_role"] == "combat")
        combat_bot["units"] = {}
        with self.assertRaisesRegex(ValueError, "exactly four generated units"):
            regen.validate_prepared_roster(prepared)

    def test_population_bots_keep_levels_but_have_no_team_fields(self):
        prepared, combat, _distribution, _config = regen.prepare_roster(
            make_roster(), 4000, 1.0, FakeGenerator()
        )
        population = [bot for bot in prepared if bot["local_role"] == "population"]
        self.assertEqual(len(population), 2800)
        for bot in population:
            self.assertIn("level", bot)
            self.assertGreaterEqual(bot["level"], 8)
            self.assertLessEqual(bot["level"], 99)
            for field in regen.COMBAT_TEAM_FIELDS:
                self.assertNotIn(field, bot)

    def test_combat_generator_receives_each_bots_assigned_level(self):
        generator = FakeGenerator()
        prepared, combat, _distribution, _config = regen.prepare_roster(
            make_roster(), 4000, 1.0, generator
        )
        levels = {bot["userid"]: bot["level"] for bot in combat}
        for bot_number, level, modifier in generator.calls:
            self.assertIn(level, levels.values())
            self.assertEqual(modifier, 1.0)
        for bot in combat:
            self.assertTrue(bot.get("units"))
            self.assertEqual(bot["level"], levels[bot["userid"]])

    def test_all_bot_levels_follow_their_resulting_league_range(self):
        prepared, _combat, _distribution, _config = regen.prepare_roster(
            make_roster(), 4000, 1.0, FakeGenerator()
        )
        for bot in prepared:
            low, high = LEAGUE_LEVEL_RANGES[bot["league"]]
            self.assertGreaterEqual(bot["level"], low)
            self.assertLessEqual(bot["level"], high)


class DryRunSafetyTests(unittest.TestCase):
    def test_dry_run_does_not_write_roster_or_create_backup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            roster_path = Path(temp_dir) / "pvp_bots.json"
            original = make_roster(3000)
            generator = FakeGenerator()
            with (
                patch.object(regen, "ROSTER_FILE", roster_path),
                patch.object(regen, "load_roster", return_value=({}, original)),
                patch.object(regen, "load_player_medal", return_value=4000),
                patch.object(regen, "decoder_from_environment", return_value=None),
                patch.object(regen, "BotGenerator", return_value=generator),
            ):
                count = regen.regenerate(power_modifier=1.0, dry_run=True)

            self.assertEqual(count, 200)
            self.assertFalse(roster_path.exists())
            self.assertEqual(list(Path(temp_dir).glob("pvp_bots.json.backup-*")), [])


if __name__ == "__main__":
    unittest.main()
