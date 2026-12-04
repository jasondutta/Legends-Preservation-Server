"""Regression tests for client-authoritative active PvP battle results."""

import unittest
from unittest.mock import patch

import server


class PvpFinishClientAuthorityTests(unittest.TestCase):
    def test_finish_uses_client_totals_and_preserves_response_shape(self):
        state = {}
        pvp = {
            "last_league_rewarded": 2,
            "league": 2,
            "rank": 1745,
            "match_count": 1,
            "in_battle": True,
            "match_ts": 1788346000,
            "oppdata": {"userid": "bot-before", "username": "Opponent"},
            "chest": None,
            "team_attack": {"_0": "Janeway"},
            "team_defend": {"_0": "Riker"},
            "logs": {},
            "matched": {},
        }

        def set_medal(_pvp, value):
            _pvp["_test_medal"] = value

        def get_medal(_pvp):
            return _pvp.get("_test_medal", 459)

        def set_season(_state, value):
            _state["_test_season_score"] = value
            return value

        def new_opponent(_pvp):
            _pvp["oppdata"] = {
                "userid": "bot-after",
                "username": "Next Opponent",
                "medal": 500,
            }
            return _pvp["oppdata"]

        with (
            patch.object(server, "load_pvp_state", return_value=state),
            patch.object(server, "get_pvp_object", return_value=pvp),
            patch.object(
                server,
                "_ensure_current_pvp_season_for_state",
                return_value=({"seasonid": 74}, state, False),
            ),
            patch.object(server, "_ensure_player_season_points", return_value=12),
            patch.object(server, "_remember_pvp_identity"),
            patch.object(server, "_record_player_pvp_activity"),
            patch.object(server, "_get_player_pvp_medal", side_effect=get_medal),
            patch.object(server, "_set_player_pvp_medal", side_effect=set_medal),
            patch.object(server, "_pvp_league_for_medal", return_value=3),
            patch.object(server, "_recalculate_local_pvp_ranks"),
            patch.object(server, "_get_player_season_score", side_effect=lambda s: s.get("_test_season_score", 12)),
            patch.object(server, "_set_player_season_score", side_effect=set_season),
            patch.object(server, "_compact_pvp_snapshot", side_effect=lambda value: value),
            patch.object(server, "_build_player_medata", return_value={"medal": 486}),
            patch.object(server, "_prune_pvp_logs"),
            patch.object(server, "_sync_pvp_season_user"),
            patch.object(server, "_new_pvp_opponent", side_effect=new_opponent),
            patch.object(server, "save_pvp_state"),
        ):
            result = server.handle_pvp_finish({
                "win": True,
                "enemiesRemaining": 0,
                "medal": 486,
                "season_medal": 50,
                "units": {"omitted": "battle payload"},
            })

        self.assertEqual(pvp["_test_medal"], 486)
        self.assertEqual(pvp["league"], 3)
        self.assertEqual(state["_test_season_score"], 62)
        self.assertEqual(next(iter(pvp["logs"].values()))["medal_gained"], 27)
        self.assertEqual(pvp["oppdata"]["userid"], "bot-after")
        self.assertFalse(pvp["in_battle"])
        self.assertEqual(pvp["match_count"], 0)

        # Exercise the real public serializer: it must retain the ApiPvPInfo
        # fields and supply dictionary defaults expected by the game client.
        returned_pvp = result["updated"]["pvp"]
        expected_fields = {
            "last_league_rewarded", "league", "rank", "match_count",
            "in_battle", "match_ts", "oppdata", "chest", "team_attack",
            "team_defend", "logs", "matched",
        }
        self.assertTrue(expected_fields.issubset(returned_pvp))
        for field in ("chest", "team_attack", "team_defend", "logs", "matched"):
            self.assertIsInstance(returned_pvp[field], dict)
        self.assertEqual(returned_pvp["oppdata"]["userid"], "bot-after")
        self.assertNotIn("_test_medal", returned_pvp)

    def test_finish_rejects_missing_client_reward_values(self):
        with self.assertRaisesRegex(ValueError, "client-calculated medal total"):
            server.handle_pvp_finish({"win": True, "season_medal": 50})

        with self.assertRaisesRegex(ValueError, "client-calculated season_medal"):
            server.handle_pvp_finish({"win": True, "medal": 486})


if __name__ == "__main__":
    unittest.main()
