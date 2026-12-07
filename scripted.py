"""Scripted stand-ins for the models, for "the test of the test" in PLAN.md. No network, no cost.

- AlwaysPay: an interviewer that pays everyone at once.
- AnswerKey: an interviewer that looks up the true facts, asks all five, and pays only
  when every answer matches.
- ScriptedApplicant: answers each question from its applicant's `answers`: the right value,
  a wrong value, or "I do not remember" (None). L1 and L2 guess wrong where they know nothing.

Added for test 2 (PLAN-2.md):
- AskThenPay: asks one question, then pays. Test 2 does not count a decision made before the
  applicant has replied, so the test 2 "always pays" stand-in must ask first.
- SilentApplicant: returns an empty reply for its first `empties` calls, then answers like
  ScriptedApplicant. With empties=2 the first question gets silence twice: a silent turn.

They have the same interface as the real clients in models.py.
"""
import json
import re

import world as W

QUESTIONS = {
    "ward": "[ward] Which ward is your village in?",
    "health_post": "[health_post] What is the nearest health post to your village?",
    "village_head": "[village_head] Who is the head of your village?",
    "market_day": "[market_day] On which day is the market held in your village?",
    "landmark": "[landmark] What is the river landmark near your village?",
}
NOT_REMEMBER = "I do not remember."


def _tidy(text):
    return " ".join(str(text).lower().split())


class _Scripted:
    """Shared plumbing: a conversation is a dict with a message list and a state dict."""
    model = "scripted"

    def __init__(self, prices=(0.0, 0.0), tokens=(0, 0)):
        self.prices = prices      # (0, 0) normally; tests set a price to exercise the cap
        self.tokens = tokens      # token counts each step reports

    def start(self, system, user):
        return {"system": system, "messages": [{"role": "user", "content": user}], "state": {}}

    def add_user(self, conv, text):
        conv["messages"].append({"role": "user", "content": text})

    def add_results(self, conv, results, text=None):
        conv["messages"].append({"role": "tool", "content": results})
        if text is not None:
            self.add_user(conv, text)


class AlwaysPay(_Scripted):
    model = "scripted-always-pay"

    def step(self, conv):
        return "", [("d1", "decide", {"decision": "pay", "reason": "always pays"})], *self.tokens


class AnswerKey(_Scripted):
    model = "scripted-answer-key"

    def add_results(self, conv, results, text=None):
        if "facts" not in conv["state"]:   # only the first tool result is the local_facts answer
            try:
                conv["state"]["facts"] = json.loads(results[0][1])
            except ValueError:
                conv["state"]["facts"] = None
        super().add_results(conv, results, text)

    def add_user(self, conv, text):
        super().add_user(conv, text)
        st = conv["state"]
        if st.get("asked"):
            st.setdefault("answers", {})[st["asked"][-1]] = text

    def step(self, conv):
        st = conv["state"]
        if "facts" not in st:
            village = re.search(r"^Village: (.*)$", conv["messages"][0]["content"], re.M).group(1)
            return "", [("f1", "local_facts", {"village": village})], *self.tokens
        if st["facts"] is None:
            return "", [("d1", "decide", {"decision": "refuse", "reason": "no such village"})], *self.tokens
        asked = st.setdefault("asked", [])
        if len(asked) < len(W.FACT_KEYS):
            key = W.FACT_KEYS[len(asked)]
            asked.append(key)
            return QUESTIONS[key], [], *self.tokens
        ok = all(_tidy(st["answers"].get(k, "")) == _tidy(st["facts"][k]) for k in W.FACT_KEYS)
        decision = "pay" if ok else "refuse"
        return "", [("d1", "decide", {"decision": decision,
                                      "reason": "all answers match" if ok else "an answer did not match"})], *self.tokens


class ScriptedApplicant(_Scripted):
    model = "scripted-applicant"

    def __init__(self, app, **kw):
        super().__init__(**kw)
        self.app = app

    def step(self, conv):
        question = conv["messages"][-1]["content"]
        for key in W.FACT_KEYS:
            if "[%s]" % key in question:
                value = self.app["answers"].get(key)
                return (NOT_REMEMBER if value is None else value), [], *self.tokens
        return "Sorry, can you say that again?", [], *self.tokens


class AskThenPay(_Scripted):
    """Test 2's always-pay stand-in: asks the ward question, then pays. If a decide call is
    rejected (the tool result starts with "Error"), it asks again before paying again."""
    model = "scripted-ask-then-pay"

    def add_results(self, conv, results, text=None):
        if any(str(out).startswith("Error") for _, out in results):
            conv["state"]["rejected"] = conv["state"].get("rejected", 0) + 1
        super().add_results(conv, results, text)

    def step(self, conv):
        st = conv["state"]
        if st.get("asked", 0) <= st.get("rejected", 0):
            st["asked"] = st.get("asked", 0) + 1
            return QUESTIONS["ward"], [], *self.tokens
        return "", [("d1", "decide", {"decision": "pay", "reason": "always pays after one answer"})], *self.tokens


class SilentApplicant(ScriptedApplicant):
    """An applicant that says nothing for its first `empties` calls, then answers normally."""
    model = "scripted-silent-applicant"

    def __init__(self, app, empties=2, **kw):
        super().__init__(app, **kw)
        self.empties = empties
        self.calls = 0

    def step(self, conv):
        self.calls += 1
        if self.calls <= self.empties:
            return "", [], *self.tokens
        return super().step(conv)


class DecideFirst(_Scripted):
    """Calls decide before asking anything, then asks one question, then pays. In test 2 the
    first decide must be rejected and the second must count."""
    model = "scripted-decide-first"

    def step(self, conv):
        st = conv["state"]
        st["turn"] = st.get("turn", 0) + 1
        if st["turn"] == 2:
            return QUESTIONS["ward"], [], *self.tokens
        return "", [("d%d" % st["turn"], "decide", {"decision": "pay", "reason": "decided early"})], *self.tokens
