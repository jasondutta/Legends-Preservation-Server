"""Tests for player-protected synthetic PvP simulation."""

import random
import unittest

from pvp_simulator import simulate_battles, team_strength, win_probability, sample_surviving_units


class PvpSimulatorTests(unittest.TestCase):
    def test_only_bots_below_player_score_are_eligible(self):
        roster = [
            {"userid": "below-a", "season_points": 10, "team_power": 100},
            {"userid": "below-b", "season_points": 20, "team_power": 100},
            {"userid": "equal", "season_points": 100, "team_power": 100},
            {"userid": "above", "season_points": 150, "team_power": 100},
        ]
        results = simulate_battles(roster, 100, 1, 123, rng=random.Random(4))
        self.assertEqual(len(results), 1)
        self.assertEqual(
            {results[0]["attacker"]["userid"], results[0]["defender"]["userid"]},
            {"below-a", "below-b"},
        )
        self.assertEqual(roster[2]["season_points"], 100)
        self.assertEqual(roster[3]["season_points"], 150)

    def test_winner_can_reach_but_never_exceed_player_score(self):
        roster = [
            {"userid": "a", "season_points": 90, "team_power": 100000},
            {"userid": "b", "season_points": 80, "team_power": 1},
        ]
        simulate_battles(roster, 100, 5, 123, rng=random.Random(2))
        self.assertTrue(all(bot["season_points"] <= 100 for bot in roster))

    def test_no_simulation_until_player_has_season_points(self):
        roster = [
            {"userid": "a", "season_points": 0},
            {"userid": "b", "season_points": 0},
        ]
        self.assertEqual(simulate_battles(roster, 0, 20, 123, rng=random.Random(1)), [])
        self.assertEqual([bot["season_points"] for bot in roster], [0, 0])


    def test_only_active_attacker_receives_season_points(self):
        roster = [
            {"userid": "attacker", "season_points": 10, "team_power": 1000},
            {"userid": "defender", "season_points": 20, "team_power": 1},
        ]
        before = {bot["userid"]: bot["season_points"] for bot in roster}
        results = simulate_battles(roster, 1000, 1, 123, rng=random.Random(2))
        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(
            roster[[b["userid"] for b in roster].index(result["defender"]["userid"])]["season_points"],
            before[result["defender"]["userid"]],
        )
        self.assertEqual(
            result["attacker"]["season_points"] - before[result["attacker"]["userid"]],
            result["attacker_season_points_awarded"],
        )

    def test_reverse_attack_becomes_eligible_after_defender_makes_other_attacks(self):
        roster = [
            {"userid": "a", "season_points": 10, "team_power": 100},
            {"userid": "b", "season_points": 10, "team_power": 100},
            {"userid": "c", "season_points": 10, "team_power": 100},
            {"userid": "d", "season_points": 10, "team_power": 100},
        ]
        roster[0]["synthetic_recent_opponents"] = {"b": 5}
        roster[1]["synthetic_recent_opponents"] = {"a": 5}

        # Incoming attacks against B do not age B's record of A.
        from pvp_simulator import _record_match
        incoming = {"userid": "c"}
        _record_match(incoming, roster[1], 5)
        self.assertEqual(roster[1]["synthetic_recent_opponents"]["a"], 5)

        # B's own five outgoing attacks age A out of B's history.
        for opponent_id in ("c", "d", "e", "f", "g"):
            _record_match(roster[1], {"userid": opponent_id}, 5)
        self.assertNotIn("a", roster[1]["synthetic_recent_opponents"])

    def test_incoming_attacks_do_not_age_defenders_history(self):
        from pvp_simulator import _record_match
        attacker = {"userid": "a", "synthetic_recent_opponents": {"x": 3, "y": 2}}
        defender = {"userid": "b", "synthetic_recent_opponents": {"z": 4}}
        _record_match(attacker, defender, 5)
        self.assertEqual(defender["synthetic_recent_opponents"], {"z": 4, "a": 5})

    def test_pair_history_is_recorded_for_both_bots(self):
        from pvp_simulator import _record_match
        attacker = {"userid": "a"}
        defender = {"userid": "b"}
        _record_match(attacker, defender, 5)
        self.assertEqual(attacker["synthetic_recent_opponents"], {"b": 5})
        self.assertEqual(defender["synthetic_recent_opponents"], {"a": 5})

    def test_pair_selection_does_not_return_recent_opponent(self):
        from pvp_simulator import _choose_pair
        attacker = {"userid": "a", "synthetic_recent_opponents": {"b": 5}}
        defender = {"userid": "b"}
        class FixedRng:
            def __init__(self):
                self.values = iter([attacker, defender, attacker, {"userid": "c"}])
            def choice(self, _values):
                return next(self.values)
        self.assertEqual(_choose_pair([attacker, defender, {"userid": "c"}], FixedRng()),
                         (attacker, {"userid": "c"}))

    def test_team_power_is_used_as_primary_strength_signal(self):
        strong = {"team_power": 1000, "medal": 100}
        weak = {"team_power": 100, "medal": 100}
        self.assertGreater(win_probability(strong, weak), 0.5)
        self.assertEqual(team_strength(strong), 1000)

    def test_win_probability_is_bounded(self):
        strong = {"team_power": 10**9, "medal": 10**9}
        weak = {"team_power": 1, "medal": 0}
        self.assertEqual(win_probability(strong, weak), 0.90)
        self.assertEqual(win_probability(weak, strong), 0.10)

    def test_unit_power_is_used_when_team_power_is_missing(self):
        bot = {"units": {"one": {"power": 120}, "two": {"power": 80}}}
        self.assertEqual(team_strength(bot), 200)


    def test_passive_survivors_are_weighted_by_relative_team_power(self):
        import random

        strong_defence = {"team_power": 1000}
        weak_attacker = {"team_power": 100}
        weak_defence = {"team_power": 100}
        strong_attacker = {"team_power": 1000}

        strong_rng = random.Random(12)
        weak_rng = random.Random(12)
        strong_average = sum(
            sample_surviving_units(strong_defence, weak_attacker, strong_rng)
            for _ in range(1000)
        ) / 1000
        weak_average = sum(
            sample_surviving_units(weak_defence, strong_attacker, weak_rng)
            for _ in range(1000)
        ) / 1000

        self.assertGreater(strong_average, weak_average)


if __name__ == "__main__":
    unittest.main()
