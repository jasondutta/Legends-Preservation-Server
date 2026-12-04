"""Tests for player-level source precedence and unknown-level handling."""

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from account import AccountService


class AccountPlayerLevelTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.account_file = root / "account.json"
        self.user_data_file = root / "user_data.json"
        self.service = AccountService(
            account_file=str(self.account_file),
            user_data_file=str(self.user_data_file),
            save_lock=threading.RLock(),
            record_account_save=lambda: None,
            append_transaction_log=lambda _message: None,
        )

    def tearDown(self):
        self.service.flush_pending_account_save()
        self.temp_dir.cleanup()

    def write_json(self, path, value):
        path.write_text(json.dumps(value), encoding="utf-8")

    def read_profile(self):
        return json.loads(self.user_data_file.read_text(encoding="utf-8"))

    def write_profile(self, level, source):
        self.write_json(self.user_data_file, {
            "schema_version": 1,
            "player": {"level": level} if level is not None else {},
            "pvp": {},
            "progress": {},
            "team_bridge": {},
            "units": {},
            "accessories": {},
            "gears": {},
            "metadata": {
                "source": source,
                "player_level_source": source,
            },
        })

    def test_account_metadata_replaces_older_registry_bootstrap(self):
        self.write_profile(51, "registry-bootstrap")
        self.write_json(self.account_file, {"playerLevel": 72})

        result = self.service.initialise_player_data()

        self.assertEqual(result["player"]["level"], 72)
        self.assertEqual(result["metadata"]["player_level_source"], "account-metadata")

    def test_registry_bootstrap_refreshes_previous_registry_value(self):
        self.write_profile(51, "registry-bootstrap")
        with patch.object(self.service, "_registry_player_level", return_value=72):
            result = self.service.initialise_player_data()

        self.assertEqual(result["player"]["level"], 72)
        self.assertEqual(result["metadata"]["player_level_source"], "registry-bootstrap")

    def test_client_defence_level_is_not_overwritten_by_bootstrap_sources(self):
        self.write_profile(72, "client-defense")
        self.write_json(self.account_file, {"playerLevel": 51})
        with patch.object(self.service, "_registry_player_level", return_value=51) as registry:
            result = self.service.initialise_player_data()

        self.assertEqual(result["player"]["level"], 72)
        self.assertEqual(result["metadata"]["player_level_source"], "client-defense")
        registry.assert_not_called()

    def test_new_player_without_any_level_remains_unknown(self):
        with patch.object(self.service, "_registry_player_level", return_value=None):
            result = self.service.initialise_player_data()

        self.assertNotIn("level", result["player"])
        self.assertIsNone(result["player"].get("level"))
        self.assertEqual(
            result["metadata"]["player_level_source"], "awaiting-client-data"
        )

    def test_last_known_registry_level_is_preserved_if_registry_is_unavailable(self):
        self.write_profile(51, "registry-bootstrap")
        with patch.object(self.service, "_registry_player_level", return_value=None):
            result = self.service.initialise_player_data()

        self.assertEqual(result["player"]["level"], 51)

    def test_non_positive_client_level_is_ignored(self):
        self.assertFalse(self.service.update_player_data_from_defense({"level": 0}))
        self.assertNotIn("level", self.service.load_player_data()["player"])

    def test_unchanged_client_level_still_becomes_authoritative(self):
        self.write_profile(51, "registry-bootstrap")

        self.assertTrue(self.service.update_player_data_from_defense({"level": 51}))
        self.assertFalse(
            self.service.update_player_data_from_account({"playerLevel": 72})
        )
        result = self.read_profile()

        self.assertEqual(result["player"]["level"], 51)
        self.assertEqual(result["metadata"]["player_level_source"], "client-defense")

    def test_account_update_replaces_registry_bootstrap_level(self):
        self.write_profile(51, "registry-bootstrap")

        self.assertTrue(self.service.update_player_data_from_account({"playerLevel": 72}))
        result = self.read_profile()

        self.assertEqual(result["player"]["level"], 72)
        self.assertEqual(result["metadata"]["player_level_source"], "account-metadata")

    def test_account_update_does_not_replace_client_defence_level(self):
        self.write_profile(72, "client-defense")

        self.assertFalse(
            self.service.update_player_data_from_account({"playerLevel": 51})
        )
        result = self.read_profile()

        self.assertEqual(result["player"]["level"], 72)
        self.assertEqual(result["metadata"]["player_level_source"], "client-defense")


if __name__ == "__main__":
    unittest.main()
