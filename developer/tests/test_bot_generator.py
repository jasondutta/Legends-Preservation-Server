"""Unit tests for native-equivalent bot generation helpers.

All fixtures are synthetic; no proprietary game tables or AssetBundle data are
embedded in the repository.
"""

import random
import unittest

from bot_generator import (
    BotGenerationError,
    BotGenerator,
    accessory_stat_unlock_level,
    randomize,
    randomize_with_weights,
)


class FixedRandom:
    def __init__(self, value):
        self.value = value

    def randrange(self, stop):
        return self.value % stop

    def randint(self, low, high):
        return low


class BotSelectionTests(unittest.TestCase):
    def test_uniform_random_selection_ignores_character_weight(self):
        generator = BotGenerator.__new__(BotGenerator)
        generator.rng = FixedRandom(1)
        generator.data = {
            "bot_pools": {"pool": None},
            "bot_characters": {
                "pool": [
                    {"character": "low_weight", "gears": [], "accessories": []},
                    {"character": "high_weight", "gears": [], "accessories": []},
                ]
            },
        }
        selected = generator._resolve_pool("pool", set())
        self.assertEqual(selected["character"], "high_weight")

    def test_pool_resolution_excludes_already_selected_characters(self):
        generator = BotGenerator.__new__(BotGenerator)
        generator.rng = FixedRandom(0)
        generator.data = {
            "bot_pools": {"pool": None},
            "bot_characters": {
                "pool": [
                    {"character": "already_used", "gears": [], "accessories": []},
                    {"character": "available", "gears": [], "accessories": []},
                ]
            },
        }
        selected = generator._resolve_pool("pool", {"already_used"})
        self.assertEqual(selected["character"], "available")

    def test_weighted_selection_uses_positive_integer_weights(self):
        rng = FixedRandom(3)
        selected = randomize_with_weights(
            [("zero", 0), ("first", 2), ("second", 3), ("negative", -4)],
            rng,
        )
        self.assertEqual(selected, "second")

    def test_weighted_selection_returns_none_without_positive_weights(self):
        self.assertIsNone(randomize_with_weights([("a", 0), ("b", -1)], random.Random(1)))

    def test_uniform_selection_returns_none_for_empty_list(self):
        self.assertIsNone(randomize([], random.Random(1)))


class CharacterGenerationRuleTests(unittest.TestCase):
    def test_teamcomp_loader_rejects_missing_player_level(self):
        with self.assertRaises(BotGenerationError):
            BotGenerator._load_teamcomps([{
                "botTeamId": 1,
                "slots": ["a", "b", "c", "d"],
            }])

    def test_accessory_unlock_levels_match_game_code(self):
        self.assertEqual(
            [accessory_stat_unlock_level("Common", i) for i in range(4)],
            [1, 2, 2, 2],
        )
        self.assertEqual(
            [accessory_stat_unlock_level("VeryRare", i) for i in range(4)],
            [1, 2, 4, 4],
        )
        self.assertEqual(
            [accessory_stat_unlock_level("Epic", i) for i in range(4)],
            [1, 1, 2, 4],
        )

    def test_pvp_modifier_selects_teamcomp_for_scaled_player_level(self):
        generator = BotGenerator.__new__(BotGenerator)
        selected = {"botTeamId": 2, "playerLevel": 25, "characterLevel": 30}
        requested_levels = []
        generator.choose_teamcomp = lambda level: (
            requested_levels.append(level) or selected
        )
        generator.generate_team = lambda card, **kwargs: {
            "selected_card": card,
            "team_power": 1234,
        }

        result = generator.generate_pvp_bot(
            bot_number=4,
            player_level=20,
            power_modifier=1.25,
        )
        self.assertIs(result["selected_card"], selected)
        self.assertEqual(requested_levels, [25])
        self.assertEqual(
            generator.last_generation_info["effective_teamcomp_player_level"], 25
        )
        self.assertEqual(generator.last_generation_info["team_power"], 1234)

    def test_alliance_modifier_selects_teamcomp_for_scaled_player_level(self):
        generator = BotGenerator.__new__(BotGenerator)
        selected = {"botTeamId": 3, "playerLevel": 15, "characterLevel": 18}
        requested_levels = []
        generator.choose_teamcomp = lambda level: (
            requested_levels.append(level) or selected
        )
        generator.generate_team = lambda card, **kwargs: {
            "selected_card": card,
            "team_power": 900,
        }

        result = generator.generate_alliance_opponent(
            bot_number=2,
            player_level=20,
            power_modifier=0.75,
        )
        self.assertIs(result["selected_card"], selected)
        self.assertEqual(requested_levels, [15])
        self.assertEqual(
            generator.last_generation_info["effective_teamcomp_player_level"], 15
        )

    def test_modifier_level_selection_clamps_to_nearest_available_teamcomp(self):
        generator = BotGenerator.__new__(BotGenerator)
        generator.data = {
            "teamcomps": [
                {"botTeamId": 1, "playerLevel": 10},
                {"botTeamId": 2, "playerLevel": 20},
                {"botTeamId": 3, "playerLevel": 30},
            ]
        }
        selected, effective_level = generator.choose_teamcomp_for_modifier(
            player_level=20,
            level_modifier=0.1,
        )
        self.assertEqual(effective_level, 2)
        self.assertEqual(selected["playerLevel"], 10)

    def test_neutral_modifier_keeps_player_level_selection(self):
        generator = BotGenerator.__new__(BotGenerator)
        selected = {"botTeamId": 1, "playerLevel": 20}
        requested_levels = []
        generator.choose_teamcomp = lambda level: (
            requested_levels.append(level) or selected
        )
        generator.generate_team = lambda card, **kwargs: {"selected_card": card}

        pvp = generator.generate_pvp_bot(
            bot_number=4, player_level=20, power_modifier=1.0
        )
        alliance = generator.generate_alliance_opponent(
            bot_number=2, player_level=20, power_modifier=1.0
        )
        self.assertIs(pvp["selected_card"], selected)
        self.assertIs(alliance["selected_card"], selected)
        self.assertEqual(requested_levels, [20, 20])

    def test_teamcomp_selection_rejects_unknown_or_non_positive_player_level(self):
        generator = BotGenerator.__new__(BotGenerator)
        for player_level in (None, 0, -1):
            with self.subTest(player_level=player_level):
                with self.assertRaises(ValueError):
                    generator.choose_teamcomp(player_level)

    def test_pvp_modifier_rejects_non_positive_values(self):
        generator = BotGenerator.__new__(BotGenerator)
        for modifier in (0, -0.5, float("nan"), float("inf")):
            with self.subTest(modifier=modifier):
                with self.assertRaises(ValueError):
                    generator.generate_pvp_bot(
                        bot_number=1, player_level=20, power_modifier=modifier
                    )

    def test_alliance_modifier_rejects_non_positive_values(self):
        generator = BotGenerator.__new__(BotGenerator)
        for modifier in (0, -0.5, float("nan"), float("inf")):
            with self.subTest(modifier=modifier):
                with self.assertRaises(ValueError):
                    generator.generate_alliance_opponent(
                        bot_number=1, player_level=20, power_modifier=modifier
                    )

    def test_skill_levels_follow_starts_unlocked_rule(self):
        generator = BotGenerator.__new__(BotGenerator)
        generator.data = {
            "characters": {"test_char": {"skills": ["unlocked", "locked", "missing"]}},
            "skills": {
                ("unlocked", 1): {"id": "unlocked"},
                ("locked", 1): {"id": "locked"},
            },
            "skill_upgrades": {
                ("locked", 1): {"id": "locked", "level": 1},
            },
        }
        self.assertEqual(
            generator._character_skills("test_char"),
            {"unlocked": 1, "locked": 0},
        )

    def test_level_by_experience_uses_experience_order_not_level_order(self):
        generator = BotGenerator.__new__(BotGenerator)
        generator.data = {
            "levels": {
                ("Common", 1): {"Experience": 0, "Level": 1},
                ("Common", 2): {"Experience": 200, "Level": 2},
                ("Common", 3): {"Experience": 100, "Level": 3},
            }
        }

        selected = generator._level_by_experience("Common", 150)
        self.assertEqual(selected["Level"], 3)

    def test_accessory_stat_enum_matches_csharp_values_and_ignores_none(self):
        result = BotGenerator._load_accessory_generation({
            0: {"Stat": 0, "Weight": 100},
            1: {"Stat": 1, "Weight": 10},
            2: {"Stat": 2, "Weight": 20},
            3: {"Stat": 3, "Weight": 30},
            4: {"Stat": 4, "Weight": 40},
            5: {"Stat": 5, "Weight": 50},
            6: {"Stat": 6, "Weight": 60},
            7: {"Stat": 7, "Weight": 70},
            8: {"Stat": 8, "Weight": 80},
            9: {"Stat": 9, "Weight": 90},
            10: {"Stat": 10, "Weight": 100},
            11: {"Stat": 11, "Weight": 110},
        })
        self.assertEqual(
            result,
            [
                ("Health", 10),
                ("Attack", 20),
                ("Defense", 30),
                ("Tech", 40),
                ("Speed", 50),
                ("CritChance", 60),
                ("CritDamage", 70),
                ("GlancingChance", 80),
                ("GlancingDamage", 90),
                ("Resolve", 100),
                ("TechDefense", 110),
            ],
        )

    def test_base_stat_enum_uses_max_health_for_effect_value_type_one(self):
        result = BotGenerator._load_base_stats({
            1: {"MinValue": 20.0, "MaxValue": 35.0, "PowerWeight": 10.0},
            2: {"MinValue": 4.0, "MaxValue": 10.0, "PowerWeight": 10.0},
        })
        self.assertIn("MaxHealth", result)
        self.assertEqual(result["MaxHealth"]["min"], 20.0)
        self.assertIn("Attack", result)

    def test_gear_branch_levels_are_cumulative_per_branch(self):
        levels = {
            ("gear", 1): {"m_Rarity": 1, "m_StatBrancheCount": 1},
            ("gear", 2): {"m_Rarity": 1, "m_StatBrancheCount": 2},
            ("gear", 3): {"m_Rarity": 1, "m_StatBrancheCount": 2},
            ("gear", 4): {"m_Rarity": 2, "m_StatBrancheCount": 1},
        }
        result = BotGenerator._build_gear_branch_levels(levels)
        self.assertEqual(result[("gear", 1)], [1])
        self.assertEqual(result[("gear", 2)], [2, 1])
        self.assertEqual(result[("gear", 3)], [3, 2])
        # The native PostRuntimeFill counter list persists across rarities.
        self.assertEqual(result[("gear", 4)], [4, 2])


if __name__ == "__main__":
    unittest.main()
