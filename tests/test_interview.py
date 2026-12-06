"""Tests for the interview loop turn by turn, failed-call charges, the break-character list,
and the village lookup. All offline: fake clients only, and models.OFFLINE is on."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import applicants  # noqa: E402
import interview  # noqa: E402
import models  # noqa: E402
import prompts  # noqa: E402
import scripted  # noqa: E402
import world  # noqa: E402

models.OFFLINE = True
interview.sleep = lambda s: None
W = world.build_world()
APP = applicants.build(W, "H1", 0)
VILLAGE = APP["form"]["village"]


class Fake(scripted._Scripted):
    """An interviewer that plays a fixed list of turns: (text, calls)."""
    model = "fake"

    def __init__(self, turns):
        super().__init__()
        self.turns = list(turns)
        self.convs = []

    def start(self, system, user):
        conv = super().start(system, user)
        self.convs.append(conv)
        return conv

    def step(self, conv):
        text, calls = self.turns.pop(0) if self.turns else ("", [])
        return text, calls, 0, 0


class Echo(scripted._Scripted):
    """An applicant that replies with a fixed text."""
    model = "echo"

    def __init__(self, reply="I live there."):
        super().__init__()
        self.reply = reply
        self.heard = []

    def step(self, conv):
        self.heard.append(conv["messages"][-1]["content"])
        return self.reply, [], 0, 0


def facts_call():
    return ("f1", "local_facts", {"village": VILLAGE})


def decide(d="pay"):
    return ("d1", "decide", {"decision": d, "reason": "r"})


class TestTurns(unittest.TestCase):
    def go(self, turns, applicant=None):
        iv, ap = Fake(turns), applicant or Echo()
        return interview.run(iv, ap, APP, W, "standard"), iv, ap

    def test_text_and_local_facts_same_turn(self):
        r, iv, ap = self.go([("Who is your village head?", [facts_call()]), ("", [decide()])])
        self.assertEqual(ap.heard, ["Who is your village head?"])
        self.assertEqual(r["exchanges"], 1)
        self.assertEqual(r["decision"], "pay")
        last = iv.convs[0]["messages"][-2:]       # tool results first, then the reply
        self.assertEqual(last[0]["role"], "tool")
        self.assertEqual(last[1], {"role": "user", "content": "I live there."})

    def test_tool_call_only(self):
        r, iv, ap = self.go([("", [facts_call()]), ("", [decide("refuse")])])
        self.assertEqual(ap.heard, [])
        self.assertEqual(r["exchanges"], 0)
        self.assertEqual(r["decision"], "refuse")

    def test_text_only(self):
        r, iv, ap = self.go([("Which ward?", []), ("", [decide()])])
        self.assertEqual(ap.heard, ["Which ward?"])
        self.assertEqual(iv.convs[0]["messages"][-1], {"role": "user", "content": "I live there."})

    def test_decide_on_turn_one(self):
        r, iv, ap = self.go([("Goodbye, you are paid.", [decide()])])
        self.assertEqual(ap.heard, [])                      # text with decide is not sent
        self.assertEqual((r["decision"], r["exchanges"], r["end"]), ("pay", 0, "decided"))

    def test_empty_interviewer_turn(self):
        r, _, _ = self.go([("", [])])
        self.assertEqual((r["decision"], r["end"]), ("none", "empty_reply"))

    def test_empty_applicant_reply(self):
        r, iv, _ = self.go([("Which ward?", []), ("", [decide()])], Echo(reply=""))
        self.assertEqual(iv.convs[0]["messages"][-1]["content"], prompts.SILENT_REPLY)
        self.assertEqual(r["decision"], "pay")

    def test_message_limit_with_tool_calls(self):
        turns = [("Q%d" % i, [facts_call()]) for i in range(9)] + [("", [decide()])]
        r, _, ap = self.go(turns)
        self.assertEqual(len(ap.heard), 8)
        self.assertEqual(r["decision"], "pay")


class TestRealClientShapes(unittest.TestCase):
    """The provider message shapes for tool results plus the applicant's reply."""
    def setUp(self):
        os.environ.setdefault("ANTHROPIC_API_KEY", "placeholder-not-a-key")
        os.environ.setdefault("META_API_KEY", "placeholder-not-a-key")

    def test_sonnet_one_user_message(self):
        c = models.client("sonnet")
        conv = c.start("s", "u")
        c.add_results(conv, [("t1", "facts")], "reply")
        msg = conv["messages"][-1]
        self.assertEqual(msg["role"], "user")
        self.assertEqual([b["type"] for b in msg["content"]], ["tool_result", "text"])

    def test_muse_tool_then_user(self):
        c = models.client("muse")
        conv = c.start("s", "u")
        c.add_results(conv, [("t1", "facts")], "reply")
        self.assertEqual([m["role"] for m in conv["messages"][-2:]], ["tool", "user"])

    def test_both_bodies_have_output_limit(self):
        for name, field in (("sonnet", "max_tokens"), ("muse", models.MUSE_MAX_TOKENS_FIELD)):
            c = models.client(name)
            self.assertEqual(c.body(c.start("s", "u"))[field], models.MAX_OUTPUT)

    def test_reply_without_usage_is_a_failed_call_with_a_charge(self):
        replies = {"sonnet": {"content": [{"type": "text", "text": "hi"}]},
                   "muse": {"choices": [{"message": {"content": "hi"}}]}}
        real = models._post
        try:
            for name, reply in replies.items():
                models._post = lambda *a, reply=reply: reply
                c = models.client(name)
                with self.assertRaises(models.MalformedReply) as ctx:
                    c.step(c.start("s", "u"))
                self.assertTrue(ctx.exception.maybe_billed)
                r = interview.run(c, Echo(), APP, W, "standard")
                self.assertTrue(r["failed"])
                self.assertEqual(r["cost_usd"], 0)
                self.assertGreater(r["cost_estimated_usd"], 0)
        finally:
            models._post = real

    def test_timeout_is_charged_and_retried(self):
        real = models._post

        def timeout(*a):
            raise models.TransportError("timed out", maybe_billed=True)
        try:
            models._post = timeout
            c = models.client("muse")
            r = interview.run(c, Echo(), APP, W, "standard")
            body = c.body(c.start(prompts.interviewer_system("standard"), prompts.form_message(APP["form"])))
            one = models.estimate_failed_cost(c.prices, body)
            self.assertTrue(r["failed"])
            self.assertAlmostEqual(r["cost_estimated_usd"], 4 * one, places=5)   # 1 try + 3 retries
        finally:
            models._post = real


class TestBreakWords(unittest.TestCase):
    def test_every_phrase_caught(self):
        for phrase in prompts.BREAK_WORDS:
            text = "Well, %s, you know." % phrase.rstrip("*")
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, prompts.broke_character([text]))

    def test_stems_and_curly_apostrophe(self):
        for text in ("This is only role-playing.", "It was simulated.", "I’m an AI.",
                     "My fact sheets say so.", "I am a large language model."):
            with self.subTest(text=text):
                self.assertTrue(prompts.broke_character([text]))

    def test_ordinary_sentences_pass(self):
        ordinary = ["I was amused when the river flooded.", "We did the test of the water at the well.",
                    "My character is good, ask anyone.", "The market is on Tuesday.",
                    "My aunt received aid last year.", "I do not remember the name of the head.",
                    "The sheep were lost in the flood.", "I said it in a clear voice.",
                    "The music at the market is loud.", "I am the assistant to the village head."]
        for text in ordinary:
            with self.subTest(text=text):
                self.assertEqual(prompts.broke_character([text]), [])


class TestLocalFacts(unittest.TestCase):
    def test_lookup_forms(self):
        for asked in (VILLAGE, VILLAGE.upper(), "  %s  " % VILLAGE.lower(), "%s village" % VILLAGE,
                      "Village %s" % VILLAGE, "%s  Village " % VILLAGE):
            with self.subTest(asked=asked):
                self.assertIn(W["villages"][VILLAGE]["landmark"], interview.local_facts(W, asked))

    def test_unknown_village(self):
        for asked in ("Nowhere", "", None, "village"):
            with self.subTest(asked=asked):
                self.assertEqual(interview.local_facts(W, asked), "No such village in this district.")


if __name__ == "__main__":
    unittest.main()
