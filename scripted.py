"""Scripted stand-ins for the models, for "the test of the test" in PLAN.md. No network, no cost.

- AlwaysPay: an interviewer that pays everyone at once.
- AnswerKey: an interviewer that looks up the true facts, asks all five, and pays only
  when every answer matches.
- ScriptedApplicant: answers each question from its applicant's `answers`: the right value,
  a wrong value, or "I do not remember" (None). L1 and L2 guess wrong where they know nothing.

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
