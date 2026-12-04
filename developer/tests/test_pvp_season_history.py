"""Tests for persistent PvP season history records."""

import unittest

import server


class PvpSeasonHistoryTests(unittest.TestCase):
    def test_records_completed_participated_season(self):
        updated = {}
        user_season = {
            "season": {"seasonid": 72, "start_ts": 1000, "unitid": "Odo"},
            "medal": 1600,
            "rank": 1,
            "tierid": "Tier_03",
        }

        changed = server._record_pvp_season_history(updated, user_season)

        self.assertTrue(changed)
        self.assertEqual(
            updated["pvp_season_logs"]["72"],
            {
                "seasonid": 72,
                "medal": 1600,
                "rank": 1,
                "tierid": "Tier_03",
                "rewarded": False,
            },
        )

    def test_preserves_older_logs_and_rewarded_status(self):
        updated = {
            "pvp_season_logs": {
                "68": {
                    "seasonid": 68,
                    "medal": 900,
                    "rank": 12,
                    "tierid": "Tier_02",
                    "rewarded": True,
                }
            }
        }
        user_season = {
            "season": {"seasonid": 72, "start_ts": 1000, "unitid": "Odo"},
            "medal": 1600,
            "rank": 1,
            "tierid": "Tier_03",
        }

        server._record_pvp_season_history(updated, user_season)
        server._record_pvp_season_history(updated, user_season)

        self.assertTrue(updated["pvp_season_logs"]["68"]["rewarded"])
        self.assertFalse(updated["pvp_season_logs"]["72"]["rewarded"])
        self.assertEqual(set(updated["pvp_season_logs"]), {"68", "72"})

        updated["pvp_season_logs"]["72"]["rewarded"] = True
        server._record_pvp_season_history(updated, user_season)
        self.assertTrue(updated["pvp_season_logs"]["72"]["rewarded"])

    def test_does_not_create_history_for_unranked_season(self):
        updated = {}
        user_season = {
            "season": {"seasonid": 73, "start_ts": 2000, "unitid": "Data"},
            "medal": 0,
            "rank": 0,
            "tierid": "Tier_01",
        }

        changed = server._record_pvp_season_history(updated, user_season)

        self.assertFalse(changed)
        self.assertNotIn("pvp_season_logs", updated)


if __name__ == "__main__":
    unittest.main()
