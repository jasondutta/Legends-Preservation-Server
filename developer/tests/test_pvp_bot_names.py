"""Tests for high-capacity, case-insensitive PvP gamer-tag generation."""

import re
import unittest

from server import _next_pvp_bot_name


class PvpBotNameTests(unittest.TestCase):
    def test_generates_three_thousand_unique_ascii_gamer_tags(self):
        state = {}
        generated = [_next_pvp_bot_name(state)[0] for _ in range(3000)]

        self.assertEqual(len(generated), 3000)
        self.assertEqual(len({name.casefold() for name in generated}), 3000)
        self.assertTrue(all(name.isascii() for name in generated))
        self.assertTrue(all(3 <= len(name) <= 24 for name in generated))
        self.assertTrue(all(re.fullmatch(r"[A-Za-z0-9_]+", name) for name in generated))
        forbidden_terms = (
            "starfleet", "phaser", "vulcan", "klingon", "romulan",
            "tribble", "warp", "redshirt", "awayteam", "impulsedrive",
            "quantumdrift", "nebularider",
        )
        self.assertTrue(
            all(
                not any(term.replace(" ", "") in name.casefold() for term in forbidden_terms)
                for name in generated
            )
        )
        self.assertEqual(len(state["pvp_bot_name_registry"]), 3000)

    def test_existing_names_are_reserved_case_insensitively(self):
        state = {
            "pvp_bot_used_names": ["jason1990", "Xx_John_xX"],
            "pvp_bot_name_registry": {},
        }

        for _ in range(100):
            generated, _gender, _language = _next_pvp_bot_name(state)
            self.assertNotIn(generated.casefold(), {"jason1990", "xx_john_xx"})

    def test_allocator_repairs_invalid_registry_shape(self):
        state = {
            "pvp_bot_used_names": [],
            "pvp_bot_name_registry": [],
        }

        name, _gender, _language = _next_pvp_bot_name(state)

        self.assertTrue(name)
        self.assertIsInstance(state["pvp_bot_name_registry"], dict)


if __name__ == "__main__":
    unittest.main()
