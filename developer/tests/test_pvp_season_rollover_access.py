"""Regression tests for current-season checks in live PvP paths."""

import unittest
from unittest.mock import patch

import server


class PvpSeasonRolloverAccessTests(unittest.TestCase):
    def test_state_helper_advances_the_supplied_state(self):
        state = {"updated": {"marker": "same-state"}}
        season = {"seasonid": 73, "start_ts": 1000}
        now_ts = 2000

        with patch.object(server, "load_pvp_season", return_value=season), patch.object(
            server,
            "_advance_pvp_season_if_needed",
            return_value=(season, False),
        ) as advance:
            result = server._ensure_current_pvp_season_for_state(state, now_ts)

        self.assertEqual(result, (season, state, False))
        advance.assert_called_once_with(season, state, now_ts)

    def test_synthetic_simulation_checks_season_before_level_early_exit(self):
        state = {"pvp": {}}
        now_ts = 123456

        with patch.object(
            server,
            "_ensure_current_pvp_season_for_state",
            return_value=({"seasonid": 73}, state, False),
        ) as ensure_season, patch.object(
            server, "_ensure_player_season_points", return_value=50
        ), patch.object(
            server, "_player_level_for_pvp", return_value=None
        ):
            changed = server._simulate_synthetic_bot_battles(state, now_ts)

        self.assertFalse(changed)
        ensure_season.assert_called_once_with(state, now_ts)

    def test_active_battle_checks_season_before_awarding_points(self):
        state = {"pvp": {"oppdata": {}, "logs": {}}}
        order = []

        def ensure_season(current_state, now_ts):
            order.append("ensure")
            return ({"seasonid": 74}, current_state, False)

        def set_season_score(current_state, score):
            order.append("award")
            return score

        with patch.object(server, "load_pvp_state", return_value=state), patch.object(
            server, "_ensure_current_pvp_season_for_state", side_effect=ensure_season
        ), patch.object(
            server, "_ensure_player_season_points", return_value=50
        ), patch.object(
            server, "get_pvp_object", return_value=state["pvp"]
        ), patch.object(
            server, "_remember_pvp_identity"
        ), patch.object(
            server, "_record_player_pvp_activity"
        ), patch.object(
            server, "_get_player_pvp_medal", return_value=0
        ), patch.object(
            server, "_pvp_league_for_medal", return_value=0
        ), patch.object(
            server, "_set_player_pvp_medal"
        ), patch.object(
            server, "_recalculate_local_pvp_ranks"
        ), patch.object(
            server, "_set_player_season_score", side_effect=set_season_score
        ), patch.object(
            server, "_get_player_season_score", return_value=0
        ), patch.object(
            server, "_compact_pvp_snapshot", return_value={}
        ), patch.object(
            server, "_build_player_medata", return_value={}
        ), patch.object(
            server, "_prune_pvp_logs"
        ), patch.object(
            server, "_sync_pvp_season_user"
        ), patch.object(
            server, "_new_pvp_opponent"
        ), patch.object(
            server, "save_pvp_state"
        ), patch.object(
            server, "_public_pvp_payload", return_value={}
        ):
            server.handle_pvp_finish({
                "win": True,
                "enemiesRemaining": 0,
                "medal": 0,
                "season_medal": 50,
            })

        self.assertEqual(order, ["ensure", "award"])

    def test_leaderboard_builder_checks_season_before_reading_roster(self):
        state = {"pvp": {}}
        season = {"seasonid": 74, "start_ts": 1000, "unitid": "test-unit"}
        pvp = state["pvp"]

        with patch.object(
            server,
            "_ensure_current_pvp_season_for_state",
            return_value=(season, state, False),
        ) as ensure_season, patch.object(
            server, "get_pvp_object", return_value=pvp
        ), patch.object(
            server, "_ensure_pvp_population", return_value=[]
        ), patch.object(
            server, "_get_player_season_score", return_value=50
        ), patch.object(
            server, "_player_level_for_pvp", return_value=None
        ), patch.object(
            server._PVP_SERVICE, "season_tier_for_score", return_value="Tier 01"
        ), patch.object(
            server._PVP_SERVICE, "season_league_assignments", return_value=({}, 0)
        ), patch.object(
            server._PVP_SERVICE, "season_points_baseline", return_value=50
        ), patch.object(
            server, "_save_pvp_bot_roster"
        ):
            leaderboard = server._build_pvp_season_leaderboard(state)

        ensure_season.assert_called_once_with(state, unittest.mock.ANY)
        self.assertIn("users", leaderboard)
        self.assertEqual(state["updated"]["pvp_season_user"]["medal"], 50)


if __name__ == "__main__":
    unittest.main()
