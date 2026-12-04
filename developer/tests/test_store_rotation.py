"""Unit tests for opaque daily Alliance store rotation state."""

import json
import os
import random
import tempfile
import unittest

from store_rotation import StoreRotation


GROUPS = (
    "Alliance_01",
    "Alliance_02",
    "Alliance_03",
    "Alliance_04",
    "Alliance_05",
)


class FakeDecoder:
    def decode(self, name):
        if name != "GSStoreItem":
            raise AssertionError("Unexpected decoded table request")
        result = {}
        for group_index, group in enumerate(GROUPS, start=1):
            for item_index in range(1, 4):
                item_id = "private_item_{}_{}".format(group_index, item_index)
                result[item_id] = {
                    "groupId": group,
                    "itemEnabled": True,
                }
        return result


class StoreRotationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_file = os.path.join(self.temp_dir.name, "rotation_state.json")
        self.legacy_file = os.path.join(self.temp_dir.name, "store_local.json")
        self.clock = [1794960000]  # Fixed UTC day for repeatable tests.
        self.secret = "test-only-secret-material-that-is-at-least-32-bytes"

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_rotation(self):
        return StoreRotation(
            decoder=FakeDecoder(),
            state_file=self.state_file,
            legacy_state_file=self.legacy_file,
            timestamp_provider=lambda: self.clock[0],
            rng=random.Random(1234),
            secret=self.secret,
        )

    def test_state_is_opaque_and_survives_same_day_restart(self):
        first = self.make_rotation()
        first_response = first.get_response()

        with open(self.state_file, "r", encoding="utf-8") as handle:
            raw_state = handle.read()

        self.assertNotIn("Alliance_", raw_state)
        self.assertNotIn("private_item_", raw_state)
        self.assertIn('"pool_1"', raw_state)

        restarted = self.make_rotation()
        self.assertEqual(first_response, restarted.get_response())

    def test_daily_rotation_advances_without_repeating_within_cycle(self):
        rotation = self.make_rotation()
        day_one = rotation.get_response()

        self.clock[0] += 86400
        day_two = self.make_rotation().get_response()

        for group in GROUPS:
            first_item = next(iter(day_one["store_items"][group]["group_items"]))
            second_item = next(iter(day_two["store_items"][group]["group_items"]))
            self.assertNotEqual(first_item, second_item)

    def test_previous_readable_state_is_migrated_and_removed(self):
        rotation = self.make_rotation()
        pools = rotation.pools
        cycles = {group: list(items) for group, items in pools.items()}
        positions = {group: 0 for group in GROUPS}
        legacy_state = {
            "rotation_date": rotation._day_for_timestamp(self.clock[0]),
            "expire_ts": rotation._expire_timestamp(self.clock[0]),
            "store_items": {group: cycles[group][0] for group in GROUPS},
            "cycles": cycles,
            "cycle_positions": positions,
        }
        with open(self.legacy_file, "w", encoding="utf-8") as handle:
            json.dump(legacy_state, handle)

        rotation.initialise_daily_rotation()

        self.assertTrue(os.path.exists(self.state_file))
        self.assertFalse(os.path.exists(self.legacy_file))
        with open(self.state_file, "r", encoding="utf-8") as handle:
            raw_state = handle.read()
        self.assertNotIn("Alliance_", raw_state)
        self.assertNotIn("private_item_", raw_state)


if __name__ == "__main__":
    unittest.main()
