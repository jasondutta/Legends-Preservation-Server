"""Tests for the independent passive PvP player-loss setting."""

import unittest
from unittest.mock import patch

import server


class PassivePlayerLossChanceTests(unittest.TestCase):
    class FixedRng:
        def __init__(self, value):
            self.value = value

        def random(self):
            return self.value

    def test_zero_chance_prevents_passive_player_losses(self):
        with patch.object(server, "PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE", 0.0):
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.0)))
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.5)))
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.999)))

    def test_full_chance_always_causes_passive_player_losses(self):
        with patch.object(server, "PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE", 1.0):
            self.assertTrue(server._passive_player_loses(self.FixedRng(0.0)))
            self.assertTrue(server._passive_player_loses(self.FixedRng(0.999)))

    def test_partial_chance_uses_configured_threshold(self):
        with patch.object(server, "PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE", 0.25):
            self.assertTrue(server._passive_player_loses(self.FixedRng(0.24)))
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.25)))
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.75)))

    def test_invalid_or_out_of_range_chance_is_safely_normalised(self):
        with patch.object(server, "PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE", "invalid"):
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.0)))
        with patch.object(server, "PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE", -1):
            self.assertFalse(server._passive_player_loses(self.FixedRng(0.0)))
        with patch.object(server, "PVP_PASSIVE_DEFENSE_PLAYER_LOSS_CHANCE", 2):
            self.assertTrue(server._passive_player_loses(self.FixedRng(0.999)))


if __name__ == "__main__":
    unittest.main()
