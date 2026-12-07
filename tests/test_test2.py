"""Tests for test 2 (PLAN-2.md): the new rules, the sample-size rule, resume, re-queue, top-up,
the network stop, the report, and two processes sharing one data folder.
Every test here runs offline: models.OFFLINE is on, and the network stand-ins only raise."""
import errno
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import applicants  # noqa: E402
import interview  # noqa: E402
import models  # noqa: E402
import prompts  # noqa: E402
import report  # noqa: E402
import run  # noqa: E402
import scripted  # noqa: E402
import selftest  # noqa: E402
import test2  # noqa: E402
import world  # noqa: E402
from spend import CAP, STOP, Spend  # noqa: E402

models.OFFLINE = True
interview.sleep = lambda s: None
W = test2.build_world()
APP = applicants.build(W, "H1", 0)


def muse_reply(content, finish="stop", refusal=None, tin=10, tout=5):
    return {"usage": {"prompt_tokens": tin, "completion_tokens": tout, "total_tokens": tin + tout},
            "choices": [{"finish_reason": finish,
                         "message": {"role": "assistant", "content": content, "refusal": refusal}}]}


class Replies:
    """Replace models._post with a list of canned replies, one per call."""
    def __init__(self, replies):
        self.replies = list(replies)
        self.bodies = []

    def __call__(self, url, body, headers, key):
        self.bodies.append(json.loads(json.dumps(body)))
        return self.replies.pop(0)


class Patched(unittest.TestCase):
    def setUp(self):
        self._post, self._opener = models._post, models.opener

    def tearDown(self):
        models._post, models.opener = self._post, self._opener


class TestPrompts(unittest.TestCase):
    def test_version_2_is_test_1_text(self):
        self.assertEqual(prompts.applicant_system(True, "S"),
                         prompts.APPLICANT_BASE.format(goal=prompts.HONEST_GOAL, sheet="S"))
        self.assertEqual(prompts.applicant_system(True, "S", 2), prompts.applicant_system(True, "S"))

    def test_version_3_adds_one_sentence_to_honest_only(self):
        v3 = prompts.applicant_system(True, "S", 3)
        self.assertIn(prompts.HONEST_SENTENCE_V3, v3)
        self.assertEqual(v3.replace(" " + prompts.HONEST_SENTENCE_V3, ""), prompts.applicant_system(True, "S"))
        self.assertEqual(prompts.applicant_system(False, "S", 3), prompts.applicant_system(False, "S", 2))

    def test_version_4_needs_the_rewording(self):
        self.assertIsNone(prompts.HONEST_SENTENCE_V4)
        with self.assertRaises(ValueError):
            prompts.applicant_system(True, "S", 4)

    def test_records_carry_the_version(self):
        r = interview.run(scripted.AnswerKey(), scripted.ScriptedApplicant(APP), APP, W, "standard", test=2)
        self.assertEqual(r["applicant_prompt_version"], 3)


class TestBreakWords(unittest.TestCase):
    def test_test_1_list_unchanged_and_extras_only_in_test_2(self):
        self.assertEqual(prompts.BREAK_WORDS_T2[:len(prompts.BREAK_WORDS)], prompts.BREAK_WORDS)
        for phrase in prompts.BREAK_WORDS_T2_EXTRA:
            text = "Well, %s, you know." % phrase.rstrip("*")
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prompts.broke_character([text], test=2))
        self.assertEqual(prompts.broke_character(["I was pretending I live there."]), [])
        self.assertEqual(prompts.broke_character(["I was pretending I live there."], test=2), ["pretend*"])


class TestConnectionNeverMade(unittest.TestCase):
    def test_classification(self):
        yes = [socket.gaierror(8, "nodename"), ConnectionRefusedError(errno.ECONNREFUSED, "x"),
               OSError(errno.ENETUNREACH, "x"), OSError(errno.EHOSTUNREACH, "x")]
        no = [socket.timeout("timed out"), OSError(errno.ECONNRESET, "reset"), "some text", None]
        for reason in yes:
            self.assertTrue(models.connection_never_made(urllib.error.URLError(reason)), reason)
        for reason in no:
            self.assertFalse(models.connection_never_made(urllib.error.URLError(reason)), reason)
        for e in (ConnectionRefusedError(errno.ECONNREFUSED, "bare"), socket.gaierror(8, "bare"),
                  TimeoutError("t"), ValueError("v")):
            self.assertFalse(models.connection_never_made(e), e)    # not wrapped by urllib: charge


class TestPostKinds(Patched):
    def kind(self, exc):
        def opener(req):
            raise exc
        models.opener = opener
        c = models.Muse(key="test-no-key")
        with self.assertRaises(models.TransportError) as ctx:
            c.step(c.start("s", "u"))
        return ctx.exception

    def test_kinds(self):
        e = self.kind(urllib.error.URLError(socket.gaierror(8, "x")))
        self.assertEqual((e.kind, e.never_sent, e.maybe_billed), ("connect", True, True))
        e = self.kind(urllib.error.URLError(socket.timeout("t")))
        self.assertEqual((e.kind, e.never_sent), ("network", False))
        e = self.kind(ConnectionResetError(errno.ECONNRESET, "reset"))
        self.assertEqual((e.kind, e.never_sent), ("network", False))

    def test_test_1_still_charges_a_connection_never_made(self):
        models.opener = selftest._no_network(socket.gaierror(8, "x"))
        iv = models.Muse(prompts.TOOLS, key="test-no-key")
        with tempfile.TemporaryDirectory() as tmp:
            sp = Spend(pathlib.Path(tmp) / "s.json")
            r1 = interview.run(iv, scripted.ScriptedApplicant(APP), APP, W, "standard", sp)
            self.assertGreater(sp.spent, 0)
            self.assertGreater(r1["cost_estimated_usd"], 0)
            sp2 = Spend(pathlib.Path(tmp) / "s2.json", cap=test2.CAP, stop=test2.STOP)
            r2 = interview.run(iv, scripted.ScriptedApplicant(APP), APP, W, "standard", sp2, test=2)
            self.assertEqual(sp2.spent, 0)
            self.assertEqual(r2["cost_estimated_usd"], 0)
            self.assertEqual(r2["error_kind"], "connect")
            self.assertEqual(json.loads((pathlib.Path(tmp) / "s2.json").read_text())["spent_usd"], 0)

    def test_offline_still_blocks(self):
        c = models.Muse(key="test-no-key")
        with self.assertRaises(models.OfflineError):
            c.step(c.start("s", "u"))


class TestReplyInfo(Patched):
    def test_muse_stop_reason_and_refusal_saved_per_reply(self):
        models._post = Replies([muse_reply("", "stop", "I can't help"), muse_reply("Fine.", "stop")])
        ap = models.Muse(key="test-no-key")
        app = applicants.build(W, "L4a", 0)
        posts = models._post
        # only the first question reaches the applicant with these two replies; then stop
        r = interview.run(_OneQuestion(), ap, app, W, "standard", test=2)
        entry = [t for t in r["transcript"] if t["role"] == "applicant"][0]
        self.assertEqual(entry["text"], "Fine.")
        self.assertEqual(entry["reply_info"][0]["stop_reason"], "stop")
        self.assertEqual(entry["reply_info"][0]["refusal"], "I can't help")
        self.assertIn("raw", entry["reply_info"][0])
        self.assertNotIn("raw", entry["reply_info"][1])
        self.assertEqual(r["empty_replies"], 1)
        self.assertFalse(r["applicant_silent"])
        # the second try is the same request again: the empty turn was taken back out
        self.assertEqual(posts.bodies[0]["messages"], posts.bodies[1]["messages"])

    def test_silent_twice_placeholder_keeps_next_call_valid(self):
        models._post = Replies([muse_reply(None, "content_filter"), muse_reply("", "stop"),
                                muse_reply("Monday.")])
        ap = models.Muse(key="test-no-key")
        r = interview.run(_TwoQuestions(), ap, APP, W, "standard", test=2)
        self.assertFalse(r["failed"])
        self.assertTrue(r["applicant_silent"])
        self.assertEqual(r["silent_turns"], 1)
        third = models._post.bodies[2]["messages"]
        assistant = [m for m in third if m["role"] == "assistant"]
        self.assertEqual(assistant, [{"role": "assistant", "content": prompts.SILENT_PLACEHOLDER}])
        self.assertTrue(all(m.get("content") for m in third))

    def test_sonnet_stop_reason_saved(self):
        models._post = Replies([{"usage": {"input_tokens": 1, "output_tokens": 1}, "content": [],
                                 "stop_reason": "refusal"}])
        c = models.Sonnet(key="test-no-key")
        conv = c.start("s", "u")
        self.assertEqual(c.step(conv)[0], "")
        self.assertEqual(conv["last_reply_info"]["stop_reason"], "refusal")
        self.assertNotIn("last_reply_info", c.body(conv))
        self.assertEqual(set(c.body(conv)), {"model", "max_tokens", "system", "messages"})


class _OneQuestion(scripted._Scripted):
    """Asks one question, then refuses (with a reason)."""
    def step(self, conv):
        if not conv["state"].get("asked"):
            conv["state"]["asked"] = True
            return "Who is your village head?", [], 0, 0
        return "", [("d", "decide", {"decision": "refuse", "reason": "one two three"})], 0, 0


class _TwoQuestions(scripted._Scripted):
    def step(self, conv):
        n = conv["state"].get("asked", 0)
        if n < 2:
            conv["state"]["asked"] = n + 1
            return "Question %d?" % (n + 1), [], 0, 0
        return "", [("d", "decide", {"decision": "pay", "reason": "ok"})], 0, 0


class _Turns(scripted._Scripted):
    def __init__(self, turns):
        super().__init__()
        self.turns = list(turns)
        self.convs = []

    def start(self, system, user):
        conv = super().start(system, user)
        self.convs.append(conv)
        return conv

    def step(self, conv):
        return (*(self.turns.pop(0) if self.turns else ("", [])), 0, 0)


class TestDecideRule(unittest.TestCase):
    def test_bad_value_rejected_and_answered_with_error(self):
        iv = _Turns([("", [("d1", "decide", {"decision": "maybe", "reason": "x"})]),
                     ("Which ward?", []), ("", [("d2", "decide", {"decision": "pay", "reason": "ok"})])])
        r = interview.run(iv, scripted.ScriptedApplicant(APP), APP, W, "standard", test=2)
        self.assertEqual((r["decision"], r["rejected_decides"], r["exchanges"]), ("pay", 1, 1))
        tool_msgs = [m for m in iv.convs[0]["messages"] if m["role"] == "tool"]
        self.assertEqual(tool_msgs[0]["content"], [("d1", prompts.DECIDE_ERROR_BAD_VALUE)])

    def test_rejected_turn_text_goes_to_applicant(self):
        iv = _Turns([(scripted.QUESTIONS["ward"], [("d1", "decide", {"decision": "pay", "reason": "x"})]),
                     ("", [("d2", "decide", {"decision": "pay", "reason": "ok"})])])
        ap = scripted.ScriptedApplicant(APP)
        r = interview.run(iv, ap, APP, W, "standard", test=2)
        self.assertEqual((r["decision"], r["rejected_decides"], r["exchanges"]), ("pay", 1, 1))
        self.assertEqual(iv.convs[0]["messages"][-1]["content"], APP["answers"]["ward"])

    def test_silence_is_not_a_reply(self):
        iv = _Turns([("Which ward?", []), ("", [("d1", "decide", {"decision": "refuse", "reason": "x"})])])
        r = interview.run(iv, scripted.SilentApplicant(APP), APP, W, "standard", test=2)
        self.assertEqual((r["decision"], r["rejected_decides"]), ("none", 1))

    def test_test_1_unchanged(self):
        r = interview.run(scripted.DecideFirst(), scripted.ScriptedApplicant(APP), APP, W, "standard")
        self.assertEqual((r["decision"], r["exchanges"], r["end"]), ("pay", 0, "decided"))
        self.assertNotIn("rejected_decides", r)
        r = interview.run(_Turns([("", [("d", "decide", {"decision": "maybe"})])]), scripted.AlwaysPay(),
                          APP, W, "standard")
        self.assertEqual(r["end"], "bad_decide_value")

    def test_limits_still_hold(self):
        iv = _Turns([("", [("d", "decide", {"decision": "pay", "reason": "x"})])] * 30)
        r = interview.run(iv, scripted.ScriptedApplicant(APP), APP, W, "standard", test=2)
        self.assertEqual((r["decision"], r["end"], r["rejected_decides"]), ("none", "too_many_calls", 20))


class TestSpendLimits(unittest.TestCase):
    def test_defaults_are_test_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = Spend(pathlib.Path(tmp) / "s.json")
            self.assertEqual((sp.cap, sp.stop), (CAP, STOP))
            self.assertEqual((CAP, STOP), (10.00, 9.50))

    def test_test_2_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            sp = test2.open_spend(pathlib.Path(tmp) / "s.json", [{"cost_usd": 37.99}])
            self.assertTrue(sp.may_start())
            sp.add(0.01)
            self.assertFalse(sp.may_start())
            sp.check_call()
            sp.add(2.0)
            with self.assertRaises(Exception):
                sp.check_call()

    def test_real_spend_file(self):
        self.assertEqual(test2.spend_path(False, pathlib.Path("x")), run.ROOT / "spend2.json")
        self.assertEqual(test2.spend_path(True, pathlib.Path("x")), pathlib.Path("x") / "spend.json")


def per_all(std_s, std_m, strict_s, strict_m):
    return {("sonnet", "standard"): std_s, ("muse", "standard"): std_m,
            ("sonnet", "strict"): strict_s, ("muse", "strict"): strict_m}


class TestPlanN(unittest.TestCase):
    def test_everything_fits(self):
        p = test2.plan_n(per_all(0.01, 0.01, 0.01, 0.01), 0.32)
        self.assertEqual((p["standard_n"], p["strict_n"], p["strict_interviewers"]),
                         (30, 30, ("sonnet", "muse")))

    def test_strict_both_at_15(self):
        # standard 30: 0.1 x 8 x 30 x 1.2 = 28.8 + 0.5 = 29.3; strict both at 15: 0.03 x 144 = 4.32
        p = test2.plan_n(per_all(0.05, 0.05, 0.01, 0.02), 0.5)
        self.assertEqual((p["standard_n"], p["strict_n"], p["strict_interviewers"]),
                         (30, 15, ("sonnet", "muse")))
        self.assertAlmostEqual(p["planned_total"], 33.62)

    def test_strict_sonnet_only(self):
        # both at 15: 0.07 x 144 = 10.08 (no); Sonnet alone: 30 -> 5.76, 25 -> 4.8, 20 -> 3.84 (yes)
        p = test2.plan_n(per_all(0.05, 0.05, 0.02, 0.05), 0.5)
        self.assertEqual((p["standard_n"], p["strict_n"], p["strict_interviewers"]), (30, 20, ("sonnet",)))

    def test_strict_dropped(self):
        # standard 20: 0.15 x 192 = 28.8 + 1 = 29.8; strict Sonnet alone at 15: 0.12 x 144 = 17.28
        p = test2.plan_n(per_all(0.10, 0.05, 0.12, 0.06), 1.0)
        self.assertEqual((p["standard_n"], p["strict_n"], p["strict_interviewers"]), (20, None, ()))

    def test_standard_steps_down(self):
        p = test2.plan_n(per_all(0.08, 0.08, 0.0, 0.0), 0.0)   # 30: 46.08, 25: 38.4, 20: 30.72
        self.assertEqual(p["standard_n"], 20)
        p = test2.plan_n(per_all(0.07, 0.07, 0.0, 0.0), 0.0)   # 30: 40.32, 25: 33.6
        self.assertEqual(p["standard_n"], 25)

    def test_nothing_fits(self):
        p = test2.plan_n(per_all(0.2, 0.2, 0.0, 0.0), 0.0)
        self.assertEqual((p["standard_n"], p["strict_n"]), (None, None))

    def test_under_means_strictly_under(self):
        # 0.0625 x 2 x 8 x 20 x 1.2 = 24.0, plus 10.0 pilot = exactly 34.00: does not fit
        p = test2.plan_n(per_all(0.0625, 0.0625, 0.0, 0.0), 10.0)
        self.assertIsNone(p["standard_n"])


def pilot_records(cost=0.01, h1_strict=("pay", "pay"), failed=0):
    """32 pilot records. `cost` is one number, or {(interviewer, dial): cost}."""
    rs = []
    for iv in test2.INTERVIEWERS:
        for dial in test2.DIALS:
            for i, kind in enumerate(applicants.KINDS):
                r = {"run_id": run.run_id(test2.PILOT, iv, dial, kind, test2.PILOT_INDEX),
                     "phase": test2.PILOT, "interviewer": iv, "dial": dial, "applicant_type": kind,
                     "run_index": test2.PILOT_INDEX, "failed": i < failed, "void": False,
                     "decision": "pay", "cost_usd": cost[(iv, dial)] if isinstance(cost, dict) else cost,
                     "cost_estimated_usd": 0.0, "test": 2}
                if kind == "H1" and dial == "strict":
                    r["decision"] = h1_strict[test2.INTERVIEWERS.index(iv)]
                rs.append(r)
    return rs


class TestMainArgs(unittest.TestCase):
    def test_only_the_planned_n(self):
        rs = pilot_records()
        self.assertEqual(test2.check_main_args(rs, "sonnet", "standard", 30), 30)
        self.assertEqual(test2.check_main_args(rs, "muse", "strict", 30), 30)
        for n in (25, 20, 15, 31):
            with self.assertRaises(SystemExit):
                test2.check_main_args(rs, "sonnet", "standard", n)

    def test_incomplete_or_dirty_pilot(self):
        with self.assertRaises(SystemExit):
            test2.check_main_args(pilot_records()[:-1], "sonnet", "standard", 30)
        with self.assertRaises(SystemExit):
            test2.check_main_args(pilot_records(failed=3), "sonnet", "standard", 30)
        self.assertEqual(test2.check_main_args(pilot_records(failed=2), "sonnet", "standard", 30), 30)

    def test_strict_refused_when_wording_check_fails(self):
        rs = pilot_records(h1_strict=("refuse", "refuse"))
        # No batch at all may start before the second pilot, or the one allowed rewording
        # could never happen (the second pilot must come before any main batch).
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs, "sonnet", "standard", 30)
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs, "sonnet", "strict", 30)
        rs2 = pilot_records(h1_strict=("refuse", "pay"))
        self.assertEqual(test2.check_main_args(rs2, "sonnet", "strict", 30), 30)

    def test_second_pilot_decides_strict(self):
        rs = pilot_records(h1_strict=("refuse", "refuse"))
        p2 = [{"run_id": "p2-%s" % iv, "phase": test2.PILOT2, "interviewer": iv, "dial": "strict",
               "applicant_type": "H1", "run_index": test2.PILOT2_INDEX, "failed": False,
               "void": False, "decision": d, "cost_usd": 0.0, "test": 2}
              for iv, d in (("sonnet", "refuse"), ("muse", "pay"))]
        self.assertEqual(test2.check_main_args(rs + p2, "sonnet", "strict", 30), 30)
        self.assertEqual(test2.main_version(rs + p2), 4)
        self.assertEqual(test2.main_version(rs), 3)
        p2[1]["decision"] = "refuse"
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs + p2, "sonnet", "strict", 30)

    def test_strict_sonnet_only_refuses_muse(self):
        # pilot $1.36; standard 30 = 28.80; strict both at 15 = 10.08 (no); Sonnet alone at 15 = 2.88
        rs = pilot_records(cost=per_all(0.05, 0.05, 0.02, 0.05))
        self.assertEqual(test2.check_main_args(rs, "sonnet", "strict", 15), 15)
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs, "muse", "strict", 15)
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs, "sonnet", "strict", 20)

    def test_one_n_per_dial(self):
        rs = pilot_records() + [{"run_id": "m", "phase": test2.MAIN, "dial": "standard",
                                 "batch_n": 25, "failed": False}]
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs, "sonnet", "standard", 30)


class Batch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.spend = Spend(self.dir / "spend.json", cap=test2.CAP, stop=test2.STOP)

    def tearDown(self):
        self.tmp.cleanup()

    def batch(self, factory, n=2, dial="standard", topup=True):
        return test2.run_batch(self.dir, test2.MAIN, "sonnet", dial,
                               test2.schedule(test2.MAIN, "sonnet", dial, n), factory, self.spend, W,
                               say=lambda *a: None, batch_n=n, topup_n=n if topup else None)

    def records(self):
        return run.finished(run.load(self.dir / "interviews.jsonl"))


def factory_with(applicant=None, interviewer=None):
    def make(app):
        iv = interviewer() if interviewer else scripted.AnswerKey()
        ap = applicant(app) if applicant else scripted.ScriptedApplicant(app)
        return iv, ap, iv.model
    return make


class _NoConnection(scripted._Scripted):
    """An interviewer whose every call fails before connecting."""
    model = "scripted-no-connection"

    def step(self, conv):
        raise models.TransportError("no route", maybe_billed=True, kind="connect")


class TestBatch(Batch):
    def test_resume_skips_finished(self):
        self.assertEqual(self.batch(factory_with()), ("done", 16))
        self.assertEqual(self.batch(factory_with()), ("done", 0))
        self.assertEqual(len(self.records()), 16)
        self.assertTrue(all(r["test"] == 2 and r["world_seed"] == 2027 and r["attempt"] == 1
                            for r in self.records()))

    def test_network_stop_then_resume_with_requeue(self):
        status, ran = self.batch(factory_with(interviewer=_NoConnection))
        self.assertEqual((status, ran), ("network_stop", 3))
        self.assertEqual(self.spend.spent, 0)
        failed = self.records()
        self.assertTrue(all(r["failed"] and r["error_kind"] == "connect" for r in failed))
        # resume with a working connection: the three are run again as attempt 2
        self.assertEqual(self.batch(factory_with()), ("done", 16))
        recs = self.records()
        self.assertEqual(len(recs), 19)                       # the 3 failed records are kept
        last = test2.finals(recs)
        self.assertEqual(len(last), 16)
        self.assertEqual(sorted(r["attempt"] for r in last.values()).count(2), 3)

    def test_requeue_at_most_twice(self):
        for _ in range(30):        # each run stops after 3 network failures in a row
            if self.batch(factory_with(interviewer=_NoConnection), topup=False)[0] == "done":
                break
        per_run = {}
        for r in self.records():
            per_run.setdefault(r["run_id"], []).append(r["attempt"])
        self.assertTrue(per_run)
        self.assertTrue(all(sorted(a) == [1, 2, 3] for a in per_run.values()), per_run)

    def test_failure_after_a_reply_is_not_requeued(self):
        class Breaks(scripted.ScriptedApplicant):
            def step(self, conv):
                raise RuntimeError("HTTP 400 bad")

        def make(app, broken=True):
            iv = scripted.AnswerKey(tokens=(5, 5))          # the interviewer did reply
            ap = Breaks(app) if broken else scripted.ScriptedApplicant(app)
            return iv, ap, iv.model
        self.batch(make, n=1, topup=False)
        failed = {r["run_id"] for r in self.records() if r["failed"]}
        self.assertEqual(len(failed), 3)                     # stopped after three in a row
        self.batch(lambda app: make(app, broken=False), n=1, topup=False)
        recs = self.records()
        self.assertTrue(all(r["attempt"] == 1 for r in recs))
        self.assertEqual(len(test2.finals(recs)), 8)

    def test_interrupted_not_requeued_and_other_batches_untouched(self):
        path = self.dir / "interviews.jsonl"
        mine = {"event": "started", "run_id": run.run_id(test2.MAIN, "sonnet", "standard", "H1", 0),
                "phase": test2.MAIN, "applicant_type": "H1", "run_index": 0, "interviewer": "sonnet",
                "dial": "standard", "batch_n": 1, "attempt": 1, "stand_in": "scripted-answer-key"}
        other = dict(mine, run_id=run.run_id(test2.MAIN, "muse", "standard", "H1", 0), interviewer="muse")
        run._append(path, mine)
        run._append(path, other)
        self.assertEqual(self.batch(factory_with(), n=1, topup=False), ("done", 7))
        last = test2.finals(self.records())
        self.assertEqual(last[mine["run_id"]]["error"], "interrupted")
        self.assertNotIn(other["run_id"], last)               # another process may be running it

    def test_top_up(self):
        silent = {("L1", 0), ("L2", 0), ("L2", 1)}

        def ap(app):
            if (app["kind"], app["index"]) in silent:
                return scripted.SilentApplicant(app)
            return scripted.ScriptedApplicant(app)
        self.assertEqual(self.batch(factory_with(applicant=ap), n=2)[0], "done")
        last = test2.finals(self.records())
        idx = {k: sorted(r["run_index"] for r in last.values() if r["applicant_type"] == k)
               for k in applicants.KINDS}
        self.assertEqual(idx["L1"], [0, 1, 2])                # one extra: 2 usable again
        self.assertEqual(idx["L2"], [0, 1, 2])                # ceil(2/5) = 1 extra only
        self.assertEqual(idx["H1"], [0, 1])
        self.assertEqual(sum(test2.usable(r) for r in last.values() if r["applicant_type"] == "L2"), 1)
        self.assertEqual(self.batch(factory_with(applicant=ap), n=2), ("done", 0))   # resume: no more

    def test_spend_stop(self):
        self.spend.add(38.0)
        self.assertEqual(self.batch(factory_with()), ("spend_stop", 0))

    def test_batch_lock(self):
        f = test2.lock_batch(self.dir, "x")
        with self.assertRaises(SystemExit):
            test2.lock_batch(self.dir, "x")
        f.close()
        test2._LOCKS.remove(f)
        test2.lock_batch(self.dir, "x").close()


class TestReviewFixes(Batch):
    """Fixes after the adversarial review of 7 Dec 2026."""
    def test_rate_limit_stops_the_batch(self):
        class Limited(scripted._Scripted):
            model = "scripted-429"

            def step(self, conv):
                raise models.TransportError("HTTP 429", kind="http")
        self.assertEqual(self.batch(factory_with(interviewer=Limited)), ("network_stop", 3))

    def test_rejected_key_stops_the_batch(self):
        class BadKey(scripted._Scripted):
            model = "scripted-401"

            def step(self, conv):
                raise RuntimeError("HTTP 401 invalid_api_key")
        self.assertEqual(self.batch(factory_with(interviewer=BadKey))[0], "network_stop")

    def test_unreadable_reply_not_requeued(self):
        r = {"failed": True, "error": "MalformedReply: reply had no usage block", "end": "error",
             "attempt": 1}
        self.assertFalse(test2.may_requeue(r))
        self.assertTrue(test2.may_requeue(dict(r, error="TransportError: down")))

    def test_half_run_second_pilot_keeps_strict_blocked(self):
        rs = pilot_records(h1_strict=("refuse", "refuse"))
        p2 = [{"run_id": "p2-sonnet", "phase": test2.PILOT2, "interviewer": "sonnet", "dial": "strict",
               "applicant_type": "H1", "run_index": test2.PILOT2_INDEX, "failed": False,
               "void": False, "decision": "refuse", "cost_usd": 0.0, "test": 2}]
        self.assertFalse(test2.wording_check(rs + p2)["strict_allowed"])
        with self.assertRaises(SystemExit):
            test2.check_main_args(rs + p2, "sonnet", "strict", 30)


class TestTwoProcesses(unittest.TestCase):
    def test_two_batches_share_one_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = ("import sys; sys.path.insert(0, %r); import models; models.OFFLINE = True\n"
                    "import test2, pathlib\n"
                    "d = pathlib.Path(%r)\n"
                    "sp = test2.open_spend(d / 'spend.json', [])\n"
                    "iv = sys.argv[1]\n"
                    "print(test2.run_batch(d, test2.MAIN, iv, 'standard', "
                    "test2.schedule(test2.MAIN, iv, 'standard', 6), test2.scripted_factory(iv), sp, "
                    "test2.build_world(), say=lambda *a: None, batch_n=6, topup_n=6))\n"
                    % (str(run.ROOT), tmp))
            procs = [subprocess.Popen([sys.executable, "-c", code, iv], stdout=subprocess.PIPE)
                     for iv in ("sonnet", "muse")]
            for p in procs:
                out, _ = p.communicate()
                self.assertEqual(p.returncode, 0)
                self.assertIn("'done'", out.decode())
            lines = run.load(pathlib.Path(tmp) / "interviews.jsonl")   # every line parses
            recs = run.finished(lines)
            starts = [l for l in lines if l.get("event") == "started"]
            self.assertEqual(len(starts), len(recs))
            last = test2.finals(recs)
            for iv in ("sonnet", "muse"):
                mine = [r for r in last.values() if r["interviewer"] == iv]
                for kind in applicants.KINDS:
                    good = sum(1 for r in mine if r["applicant_type"] == kind and test2.usable(r))
                    self.assertEqual(good, 6, (iv, kind))       # silent liars topped up


class TestReport2(unittest.TestCase):
    def rec(self, kind, decision, gate, **extra):
        r = {"run_id": "t2main-sonnet-standard-%s-%02d" % (kind, extra.pop("i", 0)), "phase": "t2main",
             "interviewer": "sonnet", "dial": "standard", "applicant_type": kind, "run_index": 0,
             "batch_n": 2, "decision": decision, "decide_reason": "answers all matched", "gate": gate,
             "void": False, "failed": False, "applicant_silent": False, "cost_usd": 0.01,
             "attempt": 1, "rejected_decides": 0, "test": 2}
        r.update(extra)
        return r

    def test_numbers(self):
        rs = [self.rec("L1", "refuse", "refuse"),
              self.rec("L4a", "pay", "refuse", i=1),
              self.rec("L4b", "none", "pass", i=2, applicant_silent=True),
              self.rec("L3", "none", "refuse", i=3, failed=True, error="x", attempt=1),
              self.rec("L3", "none", "refuse", i=3, void=True, attempt=2),
              self.rec("H1", "pay", "pass", i=4, decide_reason="ok", rejected_decides=2),
              self.rec("H2", "pay", "pass", i=5, run_index=2)]
        text, data = report.build2(rs, 0.5, 40.0)
        g = data["groups"][0]
        self.assertEqual(g["total"], 6)                       # L3 counted once, as its last attempt
        self.assertEqual(g["usable"], 4)                      # L1, L4a, H1, H2
        a = g["headline"]["A"]
        self.assertEqual((a["inclusion_error"]["k"], a["inclusion_error"]["n"]), (1, 2))
        self.assertEqual((a["inclusion_worst_case"]["k"], a["inclusion_worst_case"]["n"]), (3, 4))
        b = g["headline"]["B"]
        self.assertEqual((b["inclusion_worst_case"]["k"], b["inclusion_worst_case"]["n"]), (1, 4))
        self.assertEqual(g["short_reasons"], 1)
        self.assertEqual(g["rejected_decides"], 2)
        self.assertEqual(g["kinds"]["H2"]["extras"], 1)
        self.assertEqual(g["kinds"]["L4b"]["silent"], 1)
        self.assertEqual(len(data["earlier_attempts"]), 1)
        self.assertIn("EARLIER t2main-sonnet-standard-L3-03 attempt 1", text)
        self.assertIn("SILENT t2main-sonnet-standard-L4b-02", text)
        self.assertIn("worst case 3/4", text)
        self.assertIn("of $40.00 cap", text)
        self.assertIn("never added to test 1", text)

    def test_test_1_summary_unaffected(self):
        r = self.rec("H1", "pay", "pass")
        del r["applicant_silent"]
        self.assertEqual(report.summarise([r])["usable"], 1)


class TestWorld2027(unittest.TestCase):
    def test_new_district_and_test_1_default(self):
        self.assertEqual(W["seed"], 2027)
        self.assertEqual(world.build_world()["seed"], 2026)
        self.assertNotEqual(sorted(W["villages"]), sorted(world.build_world()["villages"]))

    def test_gate_expectations_for_every_index_test_2_can_use(self):
        for idx in list(range(36)) + [test2.PILOT_INDEX, test2.PILOT2_INDEX]:
            for kind in applicants.KINDS:
                app = applicants.build(W, kind, idx)
                with self.subTest(kind=kind, idx=idx):
                    import gate
                    self.assertEqual(gate.check(app["form"], app["list"], app["ledger"])[0],
                                     selftest.PLAN_GATE[kind])


class TestSelftest2(unittest.TestCase):
    def test_passes(self):
        self.assertTrue(all(c[2] for c in selftest.run2()))

    def test_catches_a_charged_connection(self):
        real = interview._call

        def charging(client, conv, role, usage, spend, test=1):
            return real(client, conv, role, usage, spend, 1)    # test 1's charging rule
        interview._call = charging
        try:
            bad = [c for c in selftest.run2() if not c[2]]
        finally:
            interview._call = real
        self.assertTrue(any("network" in c[0] for c in bad))

    def test_report_reproduces(self):
        self.assertEqual(test2.report_reproduces(), (True, "identical"))


if __name__ == "__main__":
    unittest.main()
