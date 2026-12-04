"""Unit tests for the read-only bindata audit helpers."""

import unittest

from bindata_decoder import NRBFStructKey
from developer.diagnostics.audit_bindata import find_unrecognised_struct_keys


class UnknownStructKeyAuditTests(unittest.TestCase):
    def test_counts_unknown_struct_dictionary_keys(self):
        key = NRBFStructKey("Game.CustomKey", (("id", 7),))
        findings = find_unrecognised_struct_keys({"asset": {key: "value"}})
        self.assertEqual(findings["Game.CustomKey"]["count"], 1)
        self.assertEqual(len(findings["Game.CustomKey"]["examples"]), 1)

    def test_does_not_flag_known_tuple_keys_or_struct_values(self):
        value = {
            ("rarity", 2): {"metadata": NRBFStructKey("NotAKey", (("x", 1),))}
        }
        self.assertEqual(find_unrecognised_struct_keys(value), {})

    def test_handles_repeated_container_references(self):
        shared = {}
        shared["value"] = 1
        value = [shared, shared]
        self.assertEqual(find_unrecognised_struct_keys(value), {})


if __name__ == "__main__":
    unittest.main()
