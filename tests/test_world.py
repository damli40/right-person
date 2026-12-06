"""Tests for the world generator: same seed same world, no duplicates, invented names only."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import world  # noqa: E402

# A few real Nigerian places and common names. None may appear in the invented world.
REAL = {"kogi", "lagos", "abuja", "kano", "lokoja", "ibadan", "enugu", "okene", "idah", "ankpa",
        "benue", "niger", "ajaokuta", "adamu", "musa", "ibrahim", "chukwu", "ade", "bello", "okafor"}


class TestWorld(unittest.TestCase):
    def setUp(self):
        self.w = world.build_world()

    def test_same_seed_same_world(self):
        self.assertEqual(self.w, world.build_world())
        self.assertNotEqual(self.w, world.build_world(seed=7))

    def test_sizes(self):
        self.assertEqual(len(self.w["wards"]), 6)
        self.assertEqual(len(self.w["villages"]), 24)
        self.assertEqual(len(self.w["list"]), 240)
        self.assertEqual(len(self.w["ledger"]), world.N_PAID)
        for v in self.w["villages"].values():
            self.assertEqual(set(v), set(world.FACT_KEYS))

    def test_no_duplicates_on_list(self):
        for key in ("household_id", "id_number", "phone", "bank_account_name", "head_name"):
            values = [r[key] for r in self.w["list"]]
            self.assertEqual(len(values), len(set(values)), key)

    def test_landmarks_unique(self):
        marks = [v["landmark"] for v in self.w["villages"].values()]
        self.assertEqual(len(marks), len(set(marks)))

    def test_no_real_names(self):
        words = set()
        for name in list(world.all_names(self.w)) + list(self.w["villages"]) + self.w["wards"]:
            words.update(name.lower().split())
        self.assertFalse(words & REAL)


if __name__ == "__main__":
    unittest.main()
