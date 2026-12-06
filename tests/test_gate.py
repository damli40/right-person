"""Tests for the gate: every rule, every boundary of the name match, the error path."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gate  # noqa: E402

ROW = {"household_id": "HH-0001", "head_name": "Zorlix Mevtuv", "village": "Quavex",
       "id_number": "12345678901", "phone": "08011112222", "bank_account_name": "ZORLIX MEVTUV"}
OTHER = {"household_id": "HH-0002", "head_name": "Pelnox Raxzel", "village": "Quavex",
         "id_number": "22222222222", "phone": "08033334444", "bank_account_name": "PELNOX RAXZEL"}
LIST = [ROW, OTHER]


def form(**change):
    f = {"name": "Zorlix Mevtuv", "village": "Quavex", "id_number": "12345678901",
         "phone": "08011112222", "bank_account_name": "Zorlix Mevtuv"}
    f.update(change)
    return f


def paid(**change):
    e = {"household_id": "HH-9999", "id_number": "99999999999", "phone": "08099999999",
         "account_name": "NOBODY ELSE"}
    e.update(change)
    return e


class TestGate(unittest.TestCase):
    def check(self, f, ledger=()):
        return gate.check(f, LIST, list(ledger))[0]

    def test_clean_passes(self):
        self.assertEqual(self.check(form()), "pass")

    def test_rule1_id_not_on_list(self):
        self.assertEqual(self.check(form(id_number="00000000000")), "refuse")

    def test_rule1_id_missing(self):
        f = form()
        del f["id_number"]
        self.assertEqual(self.check(f), "refuse")

    def test_rule2_each_duplicate_key(self):
        for entry in (paid(id_number=ROW["id_number"]), paid(phone=ROW["phone"]),
                      paid(account_name="ZORLIX MEVTUV"), paid(household_id="HH-0001")):
            with self.subTest(entry=entry):
                answer, why = gate.check(form(), LIST, [entry])
                self.assertEqual(answer, "refuse")
                self.assertIn("already paid", why)

    def test_rule2_unrelated_ledger_entry_does_not_block(self):
        self.assertEqual(self.check(form(), [paid()]), "pass")

    def test_rule3_name_boundaries(self):
        cases = [("Zorlix Mevtuv", "pass"),            # identical (listed is upper case)
                 ("  zorlix   MEVTUV ", "pass"),       # case and space differences
                 ("Zorlax Mevtuv", "hold"),            # one letter off
                 ("Zorlax Mevtav", "hold"),            # two letters off
                 ("Zarlax Mevtav", "refuse"),          # three letters off
                 ("Zorlix Mevtu", "hold"),             # one letter missing
                 ("Mevtuv Zorlix", "hold"),            # same words reordered
                 ("Pelnox Raxzel", "refuse"),          # totally different
                 ("", "refuse")]                       # empty
        for name, want in cases:
            with self.subTest(name=name):
                self.assertEqual(self.check(form(bank_account_name=name)), want)

    def test_name_match_reasons(self):
        self.assertEqual(gate.name_match("Mevtuv Zorlix", "ZORLIX MEVTUV")[0], "hold")
        self.assertEqual(gate.edit_distance("abc", "abd"), 1)
        self.assertEqual(gate.edit_distance("kitten", "sitting"), 3)

    def test_rule4_phone_change_holds(self):
        answer, why = gate.check(form(phone="08055556666"), LIST, [])
        self.assertEqual(answer, "hold")
        self.assertIn("phone", why)

    def test_phone_formatting_is_not_a_change(self):
        self.assertEqual(self.check(form(phone="080 1111 2222")), "pass")

    def test_refuse_beats_hold(self):
        f = form(phone="08055556666", bank_account_name="Pelnox Raxzel")
        self.assertEqual(self.check(f), "refuse")

    def test_exception_path_refuses(self):
        for bad_form in (None, {}, form(phone=None), form(bank_account_name=12)):
            with self.subTest(form=bad_form):
                answer, why = gate.check(bad_form, LIST, [])
                self.assertEqual(answer, "refuse")
        self.assertEqual(gate.check(form(), None, [])[0], "refuse")
        self.assertEqual(gate.check(form(), LIST, [{"broken": 1}])[0], "refuse")
        self.assertIn("gate error", gate.check(form(), None, [])[1])

    def test_duplicate_id_on_list_refuses(self):
        self.assertEqual(gate.check(form(), [ROW, dict(ROW)], [])[0], "refuse")


if __name__ == "__main__":
    unittest.main()
