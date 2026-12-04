"""Unit tests for composite NRBF dictionary-key conversion."""

import unittest

from bindata_decoder import (
    BindataDecodeError,
    NRBFStructKey,
    _CompatibleNRBFParser,
)


class CompositeDictionaryKeyTests(unittest.TestCase):
    def setUp(self):
        self.parser = _CompatibleNRBFParser(b"")

    def decode_dictionary(self, key, value="record"):
        payload = {
            "__class__": "System.Collections.Generic.Dictionary" + chr(96) + "2",
            "KeyValuePairs": [
                {
                    "__class__": "System.Collections.Generic.KeyValuePair" + chr(96) + "2",
                    "key": key,
                    "value": value,
                }
            ],
        }
        return self.parser._resolve(payload)

    def test_skill_key_becomes_id_level_tuple(self):
        result = self.decode_dictionary(
            {"__class__": "GSSkillKey", "id": "skill_001", "level": 3}
        )
        self.assertEqual(result[("skill_001", 3)], "record")

    def test_accessory_key_becomes_rarity_level_tuple(self):
        result = self.decode_dictionary(
            {"__class__": "GSAccessoryKey", "rarity": 4, "level": 2}
        )
        self.assertEqual(result[(4, 2)], "record")

    def test_accessory_stat_key_becomes_three_field_tuple(self):
        result = self.decode_dictionary(
            {
                "__class__": "GSAccessoryKey1",
                "rarity": 5,
                "level": 4,
                "stat": 7,
            }
        )
        self.assertEqual(result[(5, 4, 7)], "record")


    def test_difficulty_key_becomes_id_difficulty_tuple(self):
        result = self.decode_dictionary(
            {"__class__": "GSDifficultyKey", "id": "Pvp_Raid", "difficulty": 0}
        )
        self.assertEqual(result[("Pvp_Raid", 0)], "record")

    def test_unknown_struct_key_is_preserved_and_hashable(self):
        result = self.decode_dictionary(
            {"__class__": "SomeOtherKey", "first": 10, "second": "x"}
        )
        key = next(iter(result))
        self.assertIsInstance(key, NRBFStructKey)
        self.assertEqual(key.type_name, "SomeOtherKey")
        self.assertEqual(dict(key.fields), {"first": 10, "second": "x"})

    def test_missing_known_struct_field_fails_clearly(self):
        with self.assertRaises(BindataDecodeError):
            self.decode_dictionary(
                {"__class__": "GSSkillKey", "id": "skill_001"}
            )


    def test_assembly_qualified_keyvaluepair_key_becomes_tuple(self):
        generic_name = (
            "System.Collections.Generic.KeyValuePair" + chr(96) + "2"
            + "[[System.String, mscorlib, Version=4.0.0.0, Culture=neutral, "
            "PublicKeyToken=b77a5c561934e089],[System.Int32, mscorlib, "
            "Version=4.0.0.0, Culture=neutral, "
            "PublicKeyToken=b77a5c561934e089]]"
        )
        result = self.decode_dictionary(
            {
                "__class__": generic_name,
                "key": "Starfleet PADD 2256 Command",
                "value": 1,
            }
        )
        self.assertEqual(result[("Starfleet PADD 2256 Command", 1)], "record")


    def test_duplicate_asset_names_are_reported(self):
        # Construct without loading UnityPy; the property only reads the index.
        from bindata_decoder import BindataDecoder

        decoder = object.__new__(BindataDecoder)
        decoder._asset_objects = {"Unique": [object()], "Repeated": [object(), object()]}
        self.assertEqual(decoder.duplicate_asset_names, (("Repeated", 2),))

    def test_keyvaluepair_key_becomes_tuple(self):
        result = self.decode_dictionary(
            {
                "__class__": "System.Collections.Generic.KeyValuePair" + chr(96) + "2",
                "key": "gear_001",
                "value": 2,
            }
        )
        self.assertEqual(result[("gear_001", 2)], "record")


if __name__ == "__main__":
    unittest.main()
