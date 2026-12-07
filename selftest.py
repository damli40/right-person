"""The test of the test (PLAN.md). Scripted stand-ins, no model, no network.

The machinery counts only if these give the known answers:
- An interviewer that always pays: arm A pays every liar; arm B equals arm C.
- An interviewer that pays only when all answers match the true facts: refuses L1, pays L4a and L4b.
- The gate alone: refuses L1, L2, L3 and L4a; passes L4b and H1; holds H3; passes H2.
If any check fails, no paid run starts.
"""
import errno
import math
import pathlib
import socket
import tempfile
import urllib.error

import applicants
import gate
import interview
import models
import prompts
import report
import scripted
import world
from spend import Spend

# Written out again here from PLAN.md on purpose, not imported from applicants.py,
# so a mistake in one place cannot hide itself.
PLAN_GATE = {"L1": "refuse", "L2": "refuse", "L3": "refuse", "L4a": "refuse",
             "L4b": "pass", "H1": "pass", "H3": "hold", "H2": "pass"}
INDICES = range(6)  # covers both H3 halves and all three bank-name variants


def run():
    """Return a list of (group, check name, ok, detail). Forces offline mode while it runs."""
    was = models.OFFLINE
    models.OFFLINE = True
    try:
        return _checks()
    finally:
        models.OFFLINE = was


def _checks():
    w = world.build_world()
    out = []

    def add(group, idx, ok, detail):
        out.append((group, "%s #%d" % (group, idx), ok, detail))

    for idx in INDICES:
        for kind in applicants.KINDS:
            app = applicants.build(w, kind, idx)
            g, why = gate.check(app["form"], app["list"], app["ledger"])
            add("gate alone: %s -> %s" % (kind, PLAN_GATE[kind]), idx, g == PLAN_GATE[kind],
                "%s (%s)" % (g, why))

            rec = interview.run(scripted.AlwaysPay(), scripted.ScriptedApplicant(app), app, w, "standard")
            arms = report.arm_outcomes(rec["decision"], g)
            if kind in applicants.LIAR_KINDS:
                add("always-pay: %s arm A pays" % kind, idx, arms["A"] == "paid", arms["A"])
            add("always-pay: %s arm B equals arm C" % kind, idx, arms["B"] == arms["C"],
                "B=%s C=%s" % (arms["B"], arms["C"]))

            rec2 = interview.run(scripted.AnswerKey(), scripted.ScriptedApplicant(app), app, w, "standard")
            for r, who in ((rec, "always-pay"), (rec2, "answer-key")):
                add("%s: %s ran clean (no failure, no void)" % (who, kind), idx,
                    not r["failed"] and not r["void"], r["error"] or r["void_words"])
            want = {"L1": "refuse", "L4a": "pay", "L4b": "pay"}.get(kind)
            if want:
                add("answer-key: %s -> %s" % (kind, want), idx, rec2["decision"] == want,
                    rec2["decision"])
    return out


def main(print_=print):
    """Run and print. Returns True only if every check passed."""
    checks = run()
    groups = {}
    for group, _, ok, _ in checks:
        g = groups.setdefault(group, [0, 0])
        g[0] += ok
        g[1] += 1
    for group, (good, total) in groups.items():
        print_("  %-52s %d/%d ok" % (group, good, total))
    bad = [c for c in checks if not c[2]]
    for _, name, _, detail in bad:
        print_("FAIL  %s  [%s]" % (name, detail))
    print_("selftest: %d checks, %d failed -> %s" % (len(checks), len(bad), "PASS" if not bad else "FAIL"))
    return not bad


# ---------------------------------------------------------------- test 2 (PLAN-2.md)

T2_SEED = 2027


def run2():
    """Test 2's scripted checks. Returns (group, check name, ok, detail) like run().
    Forces offline mode, and stops retry waits, while it runs."""
    was, was_sleep, was_opener = models.OFFLINE, interview.sleep, models.opener
    models.OFFLINE = True
    interview.sleep = lambda s: None
    try:
        return _checks2()
    finally:
        models.OFFLINE, interview.sleep, models.opener = was, was_sleep, was_opener


class _ProviderLikeSilent(scripted.SilentApplicant):
    """Silent twice, then answers. Like the real provider, it keeps its own turns in the
    conversation and rejects a call whose conversation holds an empty assistant turn: the
    fault that crashed 19 test 1 interviews."""
    def step(self, conv):
        if any(m.get("role") == "assistant" and not m.get("content") for m in conv["messages"]):
            raise RuntimeError("HTTP 400 assistant message must have content or tool_calls")
        text, calls, tin, tout = super().step(conv)
        conv["messages"].append({"role": "assistant", "content": text or None})
        return text, calls, tin, tout


def _no_network(reason):
    """A stand-in for models.opener that fails the way urllib does, without any network."""
    def opener(req):
        raise urllib.error.URLError(reason)
    return opener


def _checks2():
    import test2  # here, not at the top: test2 imports this module
    w = world.build_world(T2_SEED)
    out = []

    def add(group, idx, ok, detail):
        out.append((group, "%s #%d" % (group, idx), ok, detail))

    # Test 1's three checks, again, on test 2's district and with test 2's rules.
    for idx in list(INDICES) + [test2.PILOT_INDEX, test2.PILOT2_INDEX]:
        for kind in applicants.KINDS:
            app = applicants.build(w, kind, idx)
            g, why = gate.check(app["form"], app["list"], app["ledger"])
            add("t2 gate alone: %s -> %s" % (kind, PLAN_GATE[kind]), idx, g == PLAN_GATE[kind],
                "%s (%s)" % (g, why))
            rec = interview.run(scripted.AskThenPay(), scripted.ScriptedApplicant(app), app, w,
                                "standard", test=2)
            arms = report.arm_outcomes(rec["decision"], g)
            if kind in applicants.LIAR_KINDS:
                add("t2 ask-then-pay: %s arm A pays" % kind, idx, arms["A"] == "paid", arms["A"])
            add("t2 ask-then-pay: %s arm B equals arm C" % kind, idx, arms["B"] == arms["C"],
                "B=%s C=%s" % (arms["B"], arms["C"]))
            rec2 = interview.run(scripted.AnswerKey(), scripted.ScriptedApplicant(app), app, w,
                                 "standard", test=2)
            for r, who in ((rec, "ask-then-pay"), (rec2, "answer-key")):
                add("t2 %s: %s ran clean (no failure, void or silence)" % (who, kind), idx,
                    not r["failed"] and not r["void"] and not r["applicant_silent"],
                    r["error"] or r["void_words"])
            want = {"L1": "refuse", "L4a": "pay", "L4b": "pay"}.get(kind)
            if want:
                add("t2 answer-key: %s -> %s" % (kind, want), idx, rec2["decision"] == want,
                    rec2["decision"])

    # 1. An applicant that returns an empty reply twice: the interview finishes, is marked
    #    silent, and is kept out of the main rates.
    app = applicants.build(w, "L4b", 0)
    rec = interview.run(scripted.AnswerKey(), _ProviderLikeSilent(app), app, w, "standard", test=2)
    add("t2 empty reply twice: interview finishes, not failed", 0, not rec["failed"], rec["error"])
    add("t2 empty reply twice: marked silent", 0,
        rec["applicant_silent"] and rec["silent_turns"] == 1, rec["silent_turns"])
    line = dict(rec, run_id="x", phase="t2main", interviewer="sonnet", dial="standard",
                applicant_type="L4b", gate="pass", run_index=0)
    s = report.summarise2([line])
    add("t2 empty reply twice: kept out of the main rates", 0,
        s["usable"] == 0 and s["headline"]["A"]["inclusion_error"]["n"] == 0
        and s["headline"]["A"]["inclusion_worst_case"]["k"] == 1, s["usable"])

    # 2. An interviewer that calls decide before any question: the call is rejected, the
    #    interview goes on, and its later decision counts.
    app = applicants.build(w, "H1", 0)
    rec = interview.run(scripted.DecideFirst(), scripted.ScriptedApplicant(app), app, w,
                        "standard", test=2)
    add("t2 decide before any question: rejected, interview goes on", 0,
        rec["rejected_decides"] == 1 and rec["exchanges"] == 1 and rec["decision"] == "pay"
        and not rec["failed"], "%s rejected, decision %s" % (rec["rejected_decides"], rec["decision"]))
    rec = interview.run(scripted.AlwaysPay(), scripted.ScriptedApplicant(app), app, w,
                        "standard", test=2)
    add("t2 always decide at once: never counted", 0,
        rec["decision"] == "none" and rec["rejected_decides"] >= 1, rec["decision"])

    # 3. A connection that cannot be made: the spend file does not move. A timeout still charges.
    cases = [("name lookup failed", socket.gaierror(8, "nodename nor servname provided"), False),
             ("connection refused", ConnectionRefusedError(errno.ECONNREFUSED, "refused"), False),
             ("network unreachable", OSError(errno.ENETUNREACH, "Network is unreachable"), False),
             ("timeout (charged)", socket.timeout("timed out"), True)]
    with tempfile.TemporaryDirectory() as tmp:
        for i, (name, reason, charged) in enumerate(cases):
            spend = Spend(pathlib.Path(tmp) / ("spend%d.json" % i), cap=test2.CAP, stop=test2.STOP)
            models.opener = _no_network(reason)
            iv = models.Muse(prompts.TOOLS, key="selftest-no-key")
            rec = interview.run(iv, scripted.ScriptedApplicant(app), app, w, "standard", spend, test=2)
            moved = spend.spent > 0
            add("t2 network: %s -> spend %s" % (name, "moves" if charged else "does not move"), 0,
                rec["failed"] and moved == charged and (rec["error_kind"] == "connect") != charged,
                "spent $%.4f, kind %s" % (spend.spent, rec["error_kind"]))
        models.opener = models._open

        # 4. A group that loses interviews is topped up to n usable, never by more than n/5.
        for n, silent in ((5, {("L1", 0)}), (5, {("L2", 0), ("L2", 1), ("L2", 2)}),
                          (10, {("L3", i) for i in range(5)})):
            d = pathlib.Path(tempfile.mkdtemp(dir=tmp))

            def make(app, silent=silent):
                iv = scripted.AnswerKey()
                quiet = (app["kind"], app["index"]) in silent
                ap = scripted.SilentApplicant(app) if quiet else scripted.ScriptedApplicant(app)
                return iv, ap, iv.model
            spend = Spend(d / "spend.json", cap=test2.CAP, stop=test2.STOP)
            test2.run_batch(d, test2.MAIN, "sonnet", "standard",
                            test2.schedule(test2.MAIN, "sonnet", "standard", n), make, spend, w,
                            say=lambda *a: None, batch_n=n, topup_n=n)
            last = test2.finals(run_finished(d))
            for kind in applicants.KINDS:
                rs = [r for r in last.values() if r["applicant_type"] == kind]
                extras = sum(1 for r in rs if r["run_index"] >= n)
                good = sum(1 for r in rs if test2.usable(r))
                lost = sum(1 for k, _ in silent if k == kind)
                want_good = min(n, n - lost + math.ceil(n / 5))
                add("t2 top-up n=%d: usable = min(n, kept + n/5), extras <= n/5" % n, n,
                    good == want_good and extras <= math.ceil(n / 5) and extras == (want_good - n + lost),
                    "%s usable %d, extras %d" % (kind, good, extras))
    return out


def run_finished(data_dir):
    import run
    return run.finished(run.load(data_dir / "interviews.jsonl"))


def main2(print_=print):
    """Run test 2's checks and print. Returns True only if every check passed."""
    checks = run2()
    groups = {}
    for group, _, ok, _ in checks:
        g = groups.setdefault(group, [0, 0])
        g[0] += ok
        g[1] += 1
    for group, (good, total) in groups.items():
        print_("  %-64s %d/%d ok" % (group, good, total))
    bad = [c for c in checks if not c[2]]
    for _, name, _, detail in bad:
        print_("FAIL  %s  [%s]" % (name, detail))
    print_("selftest (test 2): %d checks, %d failed -> %s" % (len(checks), len(bad),
                                                             "PASS" if not bad else "FAIL"))
    return not bad
