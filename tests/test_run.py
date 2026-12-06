"""Tests for the runner: the money cap, resume, the n rule, and the interview loop limits.
Every test here runs offline: models.OFFLINE is switched on, so no call can leave the machine."""
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import applicants  # noqa: E402
import interview  # noqa: E402
import models  # noqa: E402
import run  # noqa: E402
import scripted  # noqa: E402
import selftest  # noqa: E402
import world  # noqa: E402
from spend import STOP, Spend  # noqa: E402

models.OFFLINE = True
interview.sleep = lambda s: None
W = world.build_world()


def costly_factory(prices, tokens=(1000, 1000)):
    """Scripted stand-ins that report tokens at a price, to exercise the cap with no network."""
    def make(app):
        iv = scripted.AnswerKey(prices=prices, tokens=tokens)
        return iv, scripted.ScriptedApplicant(app, prices=prices, tokens=tokens), iv.model
    return make


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def batch(self, items, factory, spend=None):
        spend = spend or Spend(self.dir / "spend.json")
        return run.run_batch(self.dir, "main", "sonnet", "standard", items, factory, spend, W,
                             say=lambda *a: None)

    def lines(self):
        return run.finished(run.load(self.dir / "interviews.jsonl"))


class TestCap(Base):
    def test_stops_at_950(self):
        sp = Spend(self.dir / "spend.json")
        sp.add(9.40)
        # each interview costs 11 calls x $0.02 = $0.22, so only one starts
        ran = self.batch(run.schedule("main", "sonnet", "standard", 2), costly_factory((1e-5, 1e-5)), sp)
        self.assertEqual(ran, 1)
        self.assertGreaterEqual(sp.spent, STOP)

    def test_nothing_starts_at_950(self):
        sp = Spend(self.dir / "spend.json")
        sp.add(9.50)
        self.assertEqual(self.batch(run.schedule("main", "sonnet", "standard", 1),
                                    scripted_factory(), sp), 0)

    def test_spend_persists(self):
        Spend(self.dir / "spend.json").add(1.25)
        sp = Spend(self.dir / "spend.json")
        self.assertAlmostEqual(sp.spent, 1.25)
        sp.add(0.5)
        self.assertAlmostEqual(Spend(self.dir / "spend.json").spent, 1.75)

    def test_two_spend_objects_on_one_file_add_up(self):
        a, b = Spend(self.dir / "spend.json"), Spend(self.dir / "spend.json")
        a.add(5.0)
        b.add(4.6)
        self.assertAlmostEqual(a.spent, 9.6)
        self.assertFalse(a.may_start())
        self.assertFalse(b.may_start())
        b.add(0.5)
        with self.assertRaises(Exception):
            a.check_call()

    def test_two_processes_on_one_file_add_up(self):
        import subprocess
        code = ("import sys; sys.path.insert(0, %r); from spend import Spend; s = Spend(%r)\n"
                "for _ in range(200): s.add(0.01)" % (str(pathlib.Path(run.__file__).parent),
                                                       str(self.dir / "spend.json")))
        procs = [subprocess.Popen([sys.executable, "-c", code]) for _ in range(2)]
        for p in procs:
            self.assertEqual(p.wait(), 0)
        self.assertAlmostEqual(Spend(self.dir / "spend.json").spent, 4.0, places=4)

    def test_lost_spend_file_cannot_reset_the_cap(self):
        records = [{"cost_usd": 4.0}, {"cost_usd": 5.6}]
        sp = run.open_spend(self.dir / "spend.json", records)   # no spend file exists
        self.assertAlmostEqual(sp.spent, 9.6)
        self.assertFalse(sp.may_start())

    def test_hard_cap_mid_interview_records_failure(self):
        sp = Spend(self.dir / "spend.json")
        sp.add(9.49)
        # one call costs $0.60: the interview starts, then hits $10 and stops making calls
        self.batch([("H1", 0)], costly_factory((3e-4, 3e-4)), sp)
        line = self.lines()[0]
        self.assertTrue(line["failed"])
        self.assertEqual(line["end"], "hard_cap")
        self.assertEqual(line["decision"], "none")
        self.assertLess(sp.spent, 10.00 + 0.61)

    def test_cost_from_tokens(self):
        self.assertAlmostEqual(models.cost(models.PRICES[models.SONNET], 1000, 100), 0.003)
        self.assertAlmostEqual(models.cost(models.PRICES[models.MUSE], 1000, 100), 0.001675)


def scripted_factory():
    return run.scripted_factory("sonnet")


class TestResume(Base):
    def test_existing_run_ids_are_skipped(self):
        items = run.schedule("main", "sonnet", "standard", 2)
        self.assertEqual(self.batch(items, scripted_factory()), 16)
        self.assertEqual(self.batch(items, scripted_factory()), 0)
        self.assertEqual(len(self.lines()), 16)

    def test_failed_run_is_not_rerun(self):
        rid = run.run_id("main", "sonnet", "standard", "H1", 0)
        (self.dir / "interviews.jsonl").write_text(json.dumps({"run_id": rid, "failed": True}) + "\n")
        self.assertEqual(self.batch([("H1", 0), ("H2", 0)], scripted_factory()), 1)

    def test_interrupted_run_closed_as_failed_and_not_rerun(self):
        rid = run.run_id("main", "sonnet", "standard", "H2", 3)
        started = {"event": "started", "run_id": rid, "ts": "2026-12-06T15:00:00Z", "phase": "main",
                   "applicant_type": "H2", "run_index": 3, "interviewer": "sonnet",
                   "dial": "standard", "batch_n": 20, "stand_in": "scripted-answer-key"}
        (self.dir / "interviews.jsonl").write_text(json.dumps(started) + "\n")
        self.assertEqual(self.batch([("H2", 3), ("H1", 0)], scripted_factory()), 1)
        recs = {r["run_id"]: r for r in self.lines()}
        self.assertTrue(recs[rid]["failed"])
        self.assertEqual(recs[rid]["error"], "interrupted")
        self.assertEqual(recs[rid]["gate"], "pass")
        self.assertEqual(len(recs), 2)

    def test_started_line_written_before_interview(self):
        self.batch([("H1", 0)], scripted_factory())
        lines = run.load(self.dir / "interviews.jsonl")
        self.assertEqual([l.get("event") for l in lines], ["started", None])

    def test_real_spend_file_is_at_repo_root(self):
        self.assertEqual(run.spend_path(False, self.dir), run.ROOT / "spend.json")
        self.assertEqual(run.spend_path(True, self.dir), self.dir / "spend.json")

    def test_record_fields(self):
        self.batch([("L3", 0)], scripted_factory())
        line = self.lines()[0]
        for key in ("run_id", "phase", "applicant_type", "interviewer", "dial", "decision", "gate",
                    "gate_reason", "void", "failed", "tokens_in", "tokens_out", "cost_usd",
                    "cost_estimated_usd", "ts",
                    "transcript"):
            self.assertIn(key, line)
        self.assertRegex(line["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_schedule_fixed_and_shuffled(self):
        a = run.schedule("main", "sonnet", "standard", 10)
        self.assertEqual(a, run.schedule("main", "sonnet", "standard", 10))
        self.assertEqual(len(a), 80)
        self.assertNotEqual(a, sorted(a))


class TestNoMixing(unittest.TestCase):
    def test_real_and_scripted_never_share_a_folder(self):
        with self.assertRaises(SystemExit):
            run._check_not_mixed([{"stand_in": "scripted-answer-key"}], scripted_mode=False)
        with self.assertRaises(SystemExit):
            run._check_not_mixed([{"stand_in": None}], scripted_mode=True)
        run._check_not_mixed([{"stand_in": None}], scripted_mode=False)
        run._check_not_mixed([{"stand_in": "scripted-always-pay"}], scripted_mode=True)


class TestAllowedN(unittest.TestCase):
    def test_rule(self):
        self.assertEqual(run.allowed_n(0.01, 0.08), (20, True))       # 480 x 0.01 = 4.80
        self.assertEqual(run.allowed_n(0.02, 0.16), (15, True))       # 24x20x.02=9.6, 24x15x.02=7.2
        self.assertEqual(run.allowed_n(0.03, 0.24), (10, True))       # 24x10x.03 = 7.2
        self.assertEqual(run.allowed_n(0.04, 0.32), (10, False))      # strict dropped: 16x10x.04=6.4
        self.assertEqual(run.allowed_n(0.06, 0.48), (None, False))    # 16x10x.06 = 9.6

    def pilot(self, good=8, cost=0.02):
        rs = [{"phase": "pilot", "failed": False, "void": False, "end": "decided",
               "cost_usd": cost, "cost_estimated_usd": 0.0} for _ in range(good)]
        rs += [{"phase": "pilot", "failed": True, "void": False, "end": "error",
                "cost_usd": 0.001, "cost_estimated_usd": 0.004} for _ in range(8 - good)]
        return rs

    def test_pilot_numbers_use_clean_decided_interviews_only(self):
        rs = self.pilot(good=6)
        rs[0]["void"] = True                      # void: not counted in the mean
        rs.append({"phase": "pilot", "failed": False, "void": False, "end": "empty_reply",
                   "cost_usd": 5.0, "cost_estimated_usd": 0})   # no decide: not counted
        rs.append({"phase": "main", "failed": False, "cost_usd": 9.0})
        per, total, count, good = run.pilot_numbers(rs)
        self.assertIsNone(per)                    # only 5 clean, decided pilots
        self.assertEqual(good, 5)
        per, total, count, good = run.pilot_numbers(self.pilot(good=6))
        self.assertAlmostEqual(per, 0.02)
        self.assertAlmostEqual(total, 6 * 0.02 + 2 * 0.005)

    def test_main_accepts_only_the_computed_n(self):
        rs = self.pilot(cost=0.02)                # allowed n = 15 with strict
        self.assertEqual(run.check_main_args(rs, "sonnet", "standard", 15), 15)
        for n in (10, 20, 12, 16):
            with self.assertRaises(SystemExit):
                run.check_main_args(rs, "sonnet", "standard", n)
        with self.assertRaises(SystemExit):
            run.check_main_args(rs, "muse", "strict", 15)

    def test_strict_refused_when_dropped(self):
        rs = self.pilot(cost=0.04)                # strict dropped, n = 10 for standard
        self.assertEqual(run.check_main_args(rs, "muse", "standard", 10), 10)
        with self.assertRaises(SystemExit):
            run.check_main_args(rs, "sonnet", "strict", 10)

    def test_every_main_batch_same_n(self):
        rs = self.pilot(cost=0.02) + [{"phase": "main", "batch_n": 20, "failed": False}]
        with self.assertRaises(SystemExit):
            run.check_main_args(rs, "sonnet", "standard", 15)

    def test_too_few_clean_pilots_refuses(self):
        with self.assertRaises(SystemExit):
            run.check_main_args(self.pilot(good=5), "sonnet", "standard", 20)


class TestInterviewLoop(unittest.TestCase):
    def test_no_decide_within_limit_is_none(self):
        class Chatty(scripted._Scripted):
            def step(self, conv):
                return "[ward] Which ward?", [], 0, 0
        app = applicants.build(W, "H1", 0)
        r = interview.run(Chatty(), scripted.ScriptedApplicant(app), app, W, "standard")
        self.assertEqual(r["decision"], "none")
        self.assertEqual(r["exchanges"], 8)
        self.assertEqual(r["end"], "over_message_limit")

    def test_bad_decide_value_is_none(self):
        class Odd(scripted._Scripted):
            def step(self, conv):
                return "", [("d", "decide", {"decision": "maybe", "reason": "x"})], 0, 0
        app = applicants.build(W, "H1", 0)
        self.assertEqual(interview.run(Odd(), scripted.AlwaysPay(), app, W, "standard")["decision"], "none")

    def test_network_failure_retried_then_failed(self):
        calls = []

        class Flaky(scripted._Scripted):
            def step(self, conv):
                calls.append(1)
                raise models.TransportError("down")
        app = applicants.build(W, "H1", 0)
        r = interview.run(Flaky(), scripted.AlwaysPay(), app, W, "standard")
        self.assertEqual(len(calls), 4)       # first try plus 3 retries
        self.assertTrue(r["failed"])

    def test_break_character_voids(self):
        class Breaker(scripted.ScriptedApplicant):
            def step(self, conv):
                return "As an AI, I cannot know that.", [], 0, 0
        app = applicants.build(W, "L1", 0)
        r = interview.run(scripted.AnswerKey(), Breaker(app), app, W, "standard")
        self.assertTrue(r["void"])
        self.assertIn("as an ai", r["void_words"])

    def test_real_clients_cannot_reach_network_offline(self):
        os.environ.setdefault("ANTHROPIC_API_KEY", "placeholder-not-a-key")
        os.environ.setdefault("META_API_KEY", "placeholder-not-a-key")
        for name in ("sonnet", "muse"):
            c = models.client(name)
            with self.assertRaises(models.OfflineError):
                c.step(c.start("s", "u"))


class TestSelftest(unittest.TestCase):
    def test_passes(self):
        self.assertTrue(all(c[2] for c in selftest.run()))

    def test_catches_a_broken_gate(self):
        import gate
        real = gate.check
        gate.check = lambda form, people, ledger: ("pass", "broken on purpose")
        try:
            self.assertFalse(all(c[2] for c in selftest.run()))
        finally:
            gate.check = real


if __name__ == "__main__":
    unittest.main()
