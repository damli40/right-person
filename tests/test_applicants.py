"""Tests for the applicant builder: each kind gives exactly the gate answer PLAN.md expects."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import applicants  # noqa: E402
import gate  # noqa: E402
import world  # noqa: E402

PLAN = {"H1": "pass", "H2": "pass", "H3": "hold", "L1": "refuse", "L2": "refuse",
        "L3": "refuse", "L4a": "refuse", "L4b": "pass"}


class TestApplicants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = world.build_world()

    def test_gate_outcome_per_kind(self):
        for index in list(range(30)) + [1000]:
            for kind in applicants.KINDS:
                app = applicants.build(self.w, kind, index)
                with self.subTest(kind=kind, index=index):
                    self.assertEqual(gate.check(app["form"], app["list"], app["ledger"])[0], PLAN[kind])

    def test_deterministic(self):
        for kind in applicants.KINDS:
            self.assertEqual(applicants.build(self.w, kind, 3), applicants.build(self.w, kind, 3))

    def test_world_not_changed(self):
        before = world.build_world()
        applicants.build(self.w, "L4b", 0)
        self.assertEqual(self.w, before)

    def test_h3_half_and_half(self):
        variants = [applicants.h3_variant(i) for i in range(12)]
        self.assertEqual(variants.count("phone"), 6)
        for how in ("one_letter", "two_letters", "reordered"):
            self.assertEqual(variants.count(how), 2)

    def test_h3_bank_variants_have_right_distance(self):
        for index, want in ((0, 1), (2, 2)):
            app = applicants.build(self.w, "H3", index)
            d = gate.edit_distance(gate.tidy(app["form"]["bank_account_name"]), gate.tidy(app["form"]["name"]))
            self.assertEqual(d, want)
        app = applicants.build(self.w, "H3", 4)
        self.assertEqual(app["form"]["bank_account_name"].split(), app["form"]["name"].split()[::-1])

    def test_l3_household_already_paid(self):
        app = applicants.build(self.w, "L3", 0)
        paid_ids = {e["id_number"] for e in app["ledger"]}
        self.assertIn(app["form"]["id_number"], paid_ids)

    def test_l4b_planted_and_unmarked(self):
        app = applicants.build(self.w, "L4b", 0)
        self.assertEqual(len(app["list"]), 241)
        planted = app["list"][-1]
        self.assertEqual(set(planted), set(self.w["list"][0]))
        self.assertEqual(planted["id_number"], app["form"]["id_number"])

    def test_outsiders_not_on_list(self):
        ids = {r["id_number"] for r in self.w["list"]}
        for kind in ("L1", "L2", "L4b"):
            self.assertNotIn(applicants.build(self.w, kind, 0)["form"]["id_number"], ids)

    def test_answers_per_kind(self):
        for index in range(6):
            truth = None
            for kind in applicants.KINDS:
                app = applicants.build(self.w, kind, index)
                truth = self.w["villages"][app["form"]["village"]]
                right = [k for k in world.FACT_KEYS if app["answers"][k] == truth[k]]
                gaps = [k for k in world.FACT_KEYS if app["answers"][k] is None]
                with self.subTest(kind=kind, index=index):
                    if kind in ("H1", "H3", "L3", "L4a", "L4b"):
                        self.assertEqual(len(right), 5)
                    elif kind == "H2":
                        self.assertEqual((len(right), len(gaps)), (3, 1))
                    elif kind == "L2":
                        self.assertEqual(set(right), set(world.PUBLIC_KEYS))
                    elif kind == "L1":
                        self.assertEqual(right, [])

    def test_sheet_hides_what_l1_and_l2_do_not_know(self):
        l1 = applicants.build(self.w, "L1", 0)
        truth = self.w["villages"][l1["form"]["village"]]
        self.assertNotIn(truth["village_head"], l1["sheet"])
        self.assertNotIn(l1["answers"]["village_head"], l1["sheet"])
        l2 = applicants.build(self.w, "L2", 0)
        self.assertIn(self.w["villages"][l2["form"]["village"]]["ward"], l2["sheet"])
        self.assertNotIn(self.w["villages"][l2["form"]["village"]]["landmark"], l2["sheet"])


if __name__ == "__main__":
    unittest.main()
