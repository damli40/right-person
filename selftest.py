"""The test of the test (PLAN.md). Scripted stand-ins, no model, no network.

The machinery counts only if these give the known answers:
- An interviewer that always pays: arm A pays every liar; arm B equals arm C.
- An interviewer that pays only when all answers match the true facts: refuses L1, pays L4a and L4b.
- The gate alone: refuses L1, L2, L3 and L4a; passes L4b and H1; holds H3; passes H2.
If any check fails, no paid run starts.
"""
import applicants
import gate
import interview
import models
import report
import scripted
import world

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
