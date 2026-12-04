"""Lifecycle regression tests for bounded passive PvP defence generation."""

import datetime
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import server


UTC = datetime.timezone.utc


def utc_ts(day, hour=12, minute=0, second=0):
    value = datetime.datetime.fromisoformat(day).replace(
        hour=hour, minute=minute, second=second, tzinfo=UTC
    )
    return int(value.timestamp())


class PassivePvpDefenceLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "updated": {"pvp": {
                "local_player_userid": "human-player",
                "rank": 1,
                "logs": {},
                "defense_snapshot": {},
            }}
        }
        self.attacker_number = 0
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

        self.stack.enter_context(patch.object(server, "_player_level_for_pvp", return_value=50))
        self.stack.enter_context(patch.object(
            server, "_ensure_current_pvp_season_for_state",
            side_effect=lambda state, now: ({"seasonid": 7}, state, False),
        ))
        self.stack.enter_context(patch.object(server, "_ensure_player_season_points", return_value=50))
        self.stack.enter_context(patch.object(server, "_ensure_pvp_population", return_value=[]))
        self.stack.enter_context(patch.object(server, "_recalculate_local_pvp_ranks"))
        self.stack.enter_context(patch.object(server, "_ensure_bot_season_points"))
        self.stack.enter_context(patch.object(server, "_get_player_season_score", return_value=50))
        self.stack.enter_context(patch.object(server, "_get_player_pvp_medal", return_value=100))
        self.stack.enter_context(patch.object(server, "_build_player_medata", return_value={"team_power": 100}))
        self.stack.enter_context(patch.object(server, "win_probability", return_value=0.5))
        self.stack.enter_context(patch.object(server, "_apply_synthetic_medal_change", return_value=0))
        self.stack.enter_context(patch.object(server, "_apply_synthetic_season_change"))
        self.stack.enter_context(patch.object(server, "_record_bot_match"))
        self.stack.enter_context(patch.object(server, "_compact_pvp_snapshot", side_effect=lambda value: dict(value)))
        self.stack.enter_context(patch.object(server, "_append_transaction_log"))
        self.stack.enter_context(patch.object(server, "save_pvp_state"))

        def choose_attacker(_pvp, _excluded=None, better_rank=None):
            self.attacker_number += 1
            return {
                "userid": f"bot-{self.attacker_number}",
                "username": f"Bot{self.attacker_number}",
                "medal": 100,
                "team_power": 100,
                "units": {},
            }

        self.stack.enter_context(patch.object(
            server, "_choose_passive_attacker", side_effect=choose_attacker
        ))
        self.stack.enter_context(patch.object(server, "_passive_bot_level", return_value=50))
        self.stack.enter_context(patch.object(server, "_choose_passive_display_rank", return_value=10))
        self.stack.enter_context(patch.object(server, "_random_passive_attack_timestamp", side_effect=self._timestamp))
        self.stack.enter_context(patch.object(server, "sample_surviving_units", return_value=2))

    def _timestamp(self, start_ts, end_ts, _rng):
        # Unique timestamps make each generated log independently addressable.
        return min(start_ts + self.attacker_number, end_ts)

    def _run(self, day, hour=12, minute=0):
        return server._simulate_daily_pvp_defenses(
            self.state, utc_ts(day, hour, minute)
        )

    def _passive_logs(self):
        return [
            log for log in self.state["updated"]["pvp"]["logs"].values()
            if isinstance(log, dict) and log.get("passive") is True
        ]

    def test_generates_exactly_twenty_attacks_for_one_utc_date(self):
        self.assertTrue(self._run("2026-12-01"))
        self.assertEqual(len(self._passive_logs()), 20)
        self.assertEqual(
            self.state["updated"]["pvp"]["local_defense_cycle_day_counts"],
            {"2026-12-01": 20},
        )

    def test_cycle_stops_at_eighty_attacks_after_four_dates(self):
        for day in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"):
            self._run(day)
        self.assertEqual(len(self._passive_logs()), 80)
        self.assertEqual(self.state["updated"]["pvp"]["local_defense_cycle_generated_count"], 80)

        self._run("2026-12-05")
        self.assertEqual(len(self._passive_logs()), 80)
        self.assertEqual(self.state["updated"]["pvp"]["local_defense_cycle_generated_count"], 80)

    def test_same_day_restart_does_not_replenish_attacks(self):
        self._run("2026-12-01", 12)
        before = len(self._passive_logs())
        changed = self._run("2026-12-01", 20)
        self.assertFalse(changed)
        self.assertEqual(len(self._passive_logs()), before)
        self.assertEqual(self.state["updated"]["pvp"]["local_defense_cycle_generated_count"], 20)

    def test_utc_midnight_starts_a_new_daily_allowance(self):
        self._run("2026-12-01", 23, 59)
        self.assertEqual(len(self._passive_logs()), 20)
        self._run("2026-12-02", 0, 1)
        self.assertEqual(len(self._passive_logs()), 40)
        self.assertEqual(
            self.state["updated"]["pvp"]["local_defense_cycle_day_counts"],
            {"2026-12-01": 20, "2026-12-02": 20},
        )

    def test_fresh_cycle_uses_only_new_cycle_state(self):
        pvp = self.state["updated"]["pvp"]

        self._run("2026-12-02")

        self.assertEqual(len(self._passive_logs()), 20)
        self.assertEqual(pvp["local_defense_cycle_start_date"], "2026-12-02")
        self.assertEqual(
            pvp["local_defense_cycle_day_counts"],
            {"2026-12-02": 20},
        )
        self.assertEqual(pvp["local_defense_cycle_generated_count"], 20)
        self.assertEqual(
            pvp["local_defense_cycle_last_processed_date"], "2026-12-02"
        )
        self.assertNotIn("local_defense_last_date", pvp)
        self.assertNotIn("local_pvp_defense_last_ts", pvp)

    def test_cycle_does_not_start_before_pvp_unlock(self):
        with patch.object(server, "_player_level_for_pvp", new=lambda: 0):
            changed = server._simulate_daily_pvp_defenses(
                self.state, utc_ts("2026-12-01")
            )

        self.assertFalse(changed)
        self.assertEqual(self.state["updated"]["pvp"]["logs"], {})
        self.assertNotIn("local_defense_cycle_start_date", self.state["updated"]["pvp"])
        self.assertNotIn("local_defense_last_date", self.state["updated"]["pvp"])


if __name__ == "__main__":
    unittest.main()
