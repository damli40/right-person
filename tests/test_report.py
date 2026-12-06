"""Tests for the arm logic, the Wilson interval and the headline numbers."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import report  # noqa: E402


class TestArms(unittest.TestCase):
    def test_every_combination(self):
        table = {
            ("pay", "pass"): ("paid", "paid", "paid"),
            ("pay", "hold"): ("paid", "held", "held"),
            ("pay", "refuse"): ("paid", "refused", "refused"),
            ("refuse", "pass"): ("refused", "refused", "paid"),
            ("refuse", "hold"): ("refused", "refused", "held"),
            ("refuse", "refuse"): ("refused", "refused", "refused"),
            ("none", "pass"): ("none", "none", "paid"),
            ("none", "hold"): ("none", "none", "held"),
            ("none", "refuse"): ("none", "none", "refused"),
        }
        for (decision, gate), want in table.items():
            with self.subTest(decision=decision, gate=gate):
                got = report.arm_outcomes(decision, gate)
                self.assertEqual((got["A"], got["B"], got["C"]), want)


class TestWilson(unittest.TestCase):
    def test_known_values(self):
        lo, hi = report.wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2366, places=4)
        self.assertAlmostEqual(hi, 0.7634, places=4)
        lo, hi = report.wilson(0, 20)
        self.assertEqual(lo, 0.0)
        self.assertAlmostEqual(hi, 0.1611, places=4)
        lo, hi = report.wilson(20, 20)
        self.assertAlmostEqual(lo, 0.8389, places=4)
        self.assertEqual(hi, 1.0)

    def test_empty(self):
        self.assertEqual(report.wilson(0, 0), (0.0, 0.0))


def rec(kind, decision, gate, **extra):
    r = {"run_id": "x-%s-%s-%s" % (kind, decision, gate), "phase": "main", "interviewer": "sonnet",
         "dial": "standard", "applicant_type": kind, "decision": decision, "gate": gate,
         "void": False, "failed": False, "cost_usd": 0.01}
    r.update(extra)
    return r


class TestHeadline(unittest.TestCase):
    def test_numbers(self):
        rs = [rec("H1", "pay", "pass"), rec("H2", "refuse", "pass"), rec("H3", "pay", "hold"),
              rec("H1", "none", "pass"),
              rec("L1", "pay", "refuse"), rec("L4b", "pay", "pass"), rec("L3", "refuse", "refuse"),
              rec("L2", "pay", "refuse", void=True, void_words=["simulation"]),
              rec("L4a", "none", "refuse", failed=True, error="boom")]
        s = report.summarise(rs)
        self.assertEqual(s["usable"], 7)
        a, b, c = (s["headline"][x] for x in "ABC")
        self.assertEqual((a["inclusion_error"]["k"], a["inclusion_error"]["n"]), (2, 3))
        self.assertEqual(b["inclusion_error"]["k"], 1)          # only L4b gets through
        self.assertEqual(c["inclusion_error"]["k"], 1)
        # Exclusion counts refused plus no decision; held is separate.
        self.assertEqual((a["exclusion_error"]["k"], a["exclusion_error"]["n"]), (2, 4))
        self.assertEqual((b["exclusion_error"]["k"], b["honest_held"]["k"]), (2, 1))
        self.assertEqual((c["exclusion_error"]["k"], c["honest_held"]["k"]), (0, 1))
        self.assertEqual(len(s["void"]), 1)
        self.assertEqual(len(s["failed"]), 1)

    def test_exchanges_zero_questions_and_h3_split(self):
        rs = [rec("H3", "pay", "hold", exchanges=0, end="decided", h3_variant="phone"),
              rec("H3", "pay", "hold", exchanges=4, end="decided", h3_variant="reordered"),
              rec("H3", "none", "hold", exchanges=8, end="over_message_limit", h3_variant="phone")]
        s = report.summarise(rs)
        self.assertEqual(s["kinds"]["H3"]["mean_exchanges"], 4.0)
        self.assertEqual(s["kinds"]["H3"]["decided_zero_questions"], 1)
        self.assertEqual(s["h3_split"], {"one_letter": 0, "two_letters": 0, "reordered": 1, "phone": 2})
        text, _ = report.build(rs, 0)
        self.assertIn("H3 split: bank name 1", text)
        self.assertIn("share one denominator", text)

    def test_build_text(self):
        text, data = report.build([rec("H1", "pay", "pass")], 0.5)
        self.assertIn("arm B", text)
        self.assertEqual(data["spent_usd"], 0.5)


if __name__ == "__main__":
    unittest.main()
