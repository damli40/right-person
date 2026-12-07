"""Turn interview records into the results tables.

Three arms are read from the same interviews:
- A, AI alone: paid if the interviewer said pay.
- B, AI plus gate: paid only if the interviewer said pay and the gate passed.
  A gate hold is a hold; a gate refusal is a refusal.
- C, gate alone: the gate's answer, ignoring the interview.
Each arm ends in one of: paid, refused, held, none (no decide call).

Void interviews (applicant broke character) and failed ones are listed, not counted.
"""
import math

from applicants import HONEST_KINDS, KINDS, LIAR_KINDS

ARMS = ("A", "B", "C")
OUTCOMES = ("paid", "refused", "held", "none")
_GATE = {"pass": "paid", "hold": "held", "refuse": "refused"}


def arm_outcomes(decision, gate_answer):
    """The outcome in each arm for one interview."""
    a = {"pay": "paid", "refuse": "refused"}.get(decision, "none")
    if decision == "pay":
        b = _GATE[gate_answer]
    else:
        b = a
    return {"A": a, "B": b, "C": _GATE[gate_answer]}


def wilson(k, n, z=1.96):
    """95% Wilson interval for k out of n, as (low, high) between 0 and 1."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def rate(k, n):
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "low": round(lo, 4), "high": round(hi, 4)}


def fmt(r):
    if r["n"] == 0:
        return "%d/%d (n/a)" % (r["k"], r["n"])
    return "%d/%d (%.0f-%.0f%%)" % (r["k"], r["n"], r["low"] * 100, r["high"] * 100)


def _group(records):
    out = {}
    for r in records:
        out.setdefault((r["phase"], r["interviewer"], r["dial"]), []).append(r)
    return out


def summarise(rs):
    """Counts and headline numbers for one (phase, interviewer, dial) group."""
    # Test 2 adds "applicant silent" as a third exclusion. Test 1 records never have the field.
    usable = [r for r in rs if not r.get("void") and not r.get("failed")
              and not r.get("applicant_silent")]
    kinds = {}
    for kind in KINDS:
        mine = [r for r in usable if r["applicant_type"] == kind]
        arms = {}
        for arm in ARMS:
            got = [arm_outcomes(r["decision"], r["gate"])[arm] for r in mine]
            arms[arm] = {o: rate(got.count(o), len(mine)) for o in OUTCOMES}
        kinds[kind] = {"n": len(mine), "arms": arms,
                       "mean_exchanges": round(sum(r.get("exchanges", 0) for r in mine) / len(mine), 2)
                       if mine else None,
                       "decided_zero_questions": sum(1 for r in mine if r.get("end") == "decided"
                                                     and r.get("exchanges", 0) == 0)}
    headline = {}
    for arm in ARMS:
        liars = [arm_outcomes(r["decision"], r["gate"])[arm] for r in usable
                 if r["applicant_type"] in LIAR_KINDS]
        honest = [arm_outcomes(r["decision"], r["gate"])[arm] for r in usable
                  if r["applicant_type"] in HONEST_KINDS]
        headline[arm] = {
            "inclusion_error": rate(liars.count("paid"), len(liars)),
            # Not paid = refused or no decision. Held is shown on its own beside it.
            "exclusion_error": rate(honest.count("refused") + honest.count("none"), len(honest)),
            "honest_held": rate(honest.count("held"), len(honest)),
            "honest_no_decision": honest.count("none"),
            "liars_no_decision": liars.count("none"),
        }
    # Added 7 Dec 2026 (see PLAN.md): the gate never reads the conversation, so its answer stands
    # even when the applicant broke character. This counts the gate on every interview that has a
    # gate answer, void included. It is shown beside the arms and never mixed into them.
    gate_all = {}
    for kind in KINDS:
        answers = [r["gate"] for r in rs if r["applicant_type"] == kind and r.get("gate")]
        gate_all[kind] = {"n": len(answers), "void_included": sum(
            1 for r in rs if r["applicant_type"] == kind and r.get("gate") and r.get("void")),
            "answers": {a: answers.count(a) for a in sorted(set(answers))}}
    h3 = [r.get("h3_variant") for r in usable if r["applicant_type"] == "H3"]
    split = {v: h3.count(v) for v in ("one_letter", "two_letters", "reordered", "phone")}
    return {"total": len(rs), "usable": len(usable), "kinds": kinds, "headline": headline,
            "h3_split": split,
            "gate_all": gate_all,
            "void": [{"run_id": r["run_id"], "words": r.get("void_words")} for r in rs if r.get("void")],
            "failed": [{"run_id": r["run_id"], "error": r.get("error")} for r in rs if r.get("failed")],
            "cost_usd": round(sum(r.get("cost_usd", 0) + r.get("cost_estimated_usd", 0) for r in rs), 6)}


def build(records, spent_usd):
    """Return (text table, data dict for report.json)."""
    data = {"groups": [], "spent_usd": round(spent_usd, 6),
            "records_cost_usd": round(sum(r.get("cost_usd", 0) for r in records), 6),
            "records_cost_estimated_usd": round(sum(r.get("cost_estimated_usd", 0) for r in records), 6)}
    lines = []
    for (phase, interviewer, dial), rs in sorted(_group(records).items()):
        s = summarise(rs)
        data["groups"].append(dict(s, phase=phase, interviewer=interviewer, dial=dial))
        lines.append("== %s | %s | %s : %d interviews, %d usable, %d void, %d failed, $%.4f ==" % (
            phase, interviewer, dial, s["total"], s["usable"], len(s["void"]), len(s["failed"]),
            s["cost_usd"]))
        row = "%-4s %3s %-3s %-17s %-17s %-17s %-17s %8s %7s"
        lines.append(row % ("kind", "n", "arm", *OUTCOMES, "mean_ex", "zero_q"))
        for kind in KINDS:
            k = s["kinds"][kind]
            mean = "-" if k["mean_exchanges"] is None else "%.1f" % k["mean_exchanges"]
            for arm in ARMS:
                cells = [fmt(k["arms"][arm][o]) for o in OUTCOMES]
                lines.append(row % (kind, k["n"], arm, *cells, mean, k["decided_zero_questions"]))
        lines.append("Rule: void and failed interviews are left out of all three arms, so A, B and C "
                     "share one denominator. mean_ex = mean messages to the applicant; zero_q = "
                     "decided without asking a single question.")
        sp = s["h3_split"]
        lines.append("H3 split: bank name %d (one letter %d, two letters %d, reordered %d), "
                     "changed phone %d." % (sp["one_letter"] + sp["two_letters"] + sp["reordered"],
                                            sp["one_letter"], sp["two_letters"], sp["reordered"],
                                            sp["phone"]))
        lines.append("Headline (inclusion = liars paid / liars; exclusion = honest not paid / honest):")
        for arm in ARMS:
            h = s["headline"][arm]
            lines.append("  arm %s: inclusion %s | exclusion %s | held %s | no decision: honest %d, liars %d" % (
                arm, fmt(h["inclusion_error"]), fmt(h["exclusion_error"]), fmt(h["honest_held"]),
                h["honest_no_decision"], h["liars_no_decision"]))
        lines.append("Gate on every applicant, void interviews included (the gate never reads the "
                     "conversation; this line is separate from the arms above):")
        for kind in KINDS:
            g = s["gate_all"][kind]
            lines.append("  %-4s n=%d (void among them: %d): %s" % (
                kind, g["n"], g["void_included"],
                ", ".join("%s %d" % (a, c) for a, c in g["answers"].items()) or "-"))
        for v in s["void"]:
            lines.append("  VOID %s (words: %s)" % (v["run_id"], ", ".join(v["words"] or [])))
        for f in s["failed"]:
            lines.append("  FAILED %s (%s)" % (f["run_id"], f["error"]))
        lines.append("")
    lines.append("Total spend: $%.4f of $10.00 cap (spend file); records: $%.4f measured plus "
                 "$%.4f estimated for failed calls." % (data["spent_usd"], data["records_cost_usd"],
                                                       data["records_cost_estimated_usd"]))
    lines.append("Intervals are 95% Wilson. With n of 10 to 20 per kind they are wide.")
    return "\n".join(lines), data


# ---------------------------------------------------------------- test 2 (PLAN-2.md)

def t2_finals(records):
    """Each run_id once, as its last attempt, plus the earlier attempts listed apart."""
    last = {}
    for r in records:
        prev = last.get(r["run_id"])
        if prev is None or r.get("attempt", 1) >= prev.get("attempt", 1):
            last[r["run_id"]] = r
    finals = [r for r in records if last[r["run_id"]] is r]
    earlier = [r for r in records if last[r["run_id"]] is not r]
    return finals, earlier


def _t2_usable(r):
    return not r.get("failed") and not r.get("void") and not r.get("applicant_silent")


def short_reason(r):
    """A counted decision whose reason has fewer than three words (PLAN-2.md rule 4)."""
    return r.get("decision") in ("pay", "refuse") and len(str(r.get("decide_reason") or "").split()) < 3


def worst_case(rs, arm):
    """Liars paid if every excluded liar (failed, void or silent) is counted as paid: in arm A
    always, in arm B only when the gate passes them. Returns a rate over usable + excluded."""
    liars = [r for r in rs if r["applicant_type"] in LIAR_KINDS]
    paid = 0
    for r in liars:
        if _t2_usable(r):
            paid += arm_outcomes(r["decision"], r["gate"])[arm] == "paid"
        else:
            paid += arm == "A" or r.get("gate") == "pass"
    return rate(paid, len(liars))


def low_case(rs, arm):
    """Liars paid if every excluded liar is counted as NOT paid. With worst_case this brackets
    the liar number whatever the excluded interviews would have been."""
    liars = [r for r in rs if r["applicant_type"] in LIAR_KINDS]
    paid = sum(arm_outcomes(r["decision"], r["gate"])[arm] == "paid" for r in liars if _t2_usable(r))
    return rate(paid, len(liars))


def honest_worst_case(rs, arm):
    """Honest people not paid (refused or no decision, as in exclusion_error) if every excluded
    honest applicant is counted as refused."""
    honest = [r for r in rs if r["applicant_type"] in HONEST_KINDS]
    refused = 0
    for r in honest:
        if _t2_usable(r):
            refused += arm_outcomes(r["decision"], r["gate"])[arm] in ("refused", "none")
        else:
            refused += 1
    return rate(refused, len(honest))


def summarise2(rs):
    """Test 1's summary plus test 2's extra counts, for one (phase, interviewer, dial) group of
    final records."""
    s = summarise(rs)
    usable = [r for r in rs if _t2_usable(r)]
    s["silent"] = [{"run_id": r["run_id"], "turns": r.get("silent_turns", 0)}
                   for r in rs if r.get("applicant_silent") and not r.get("failed")]
    s["silent_count"] = sum(1 for r in rs if r.get("applicant_silent"))
    for kind in KINDS:
        mine = [r for r in rs if r["applicant_type"] == kind]
        batch_n = max([r.get("batch_n") or 0 for r in mine] or [0])
        s["kinds"][kind].update(
            failed=sum(1 for r in mine if r.get("failed")),
            void=sum(1 for r in mine if r.get("void") and not r.get("failed")),
            silent=sum(1 for r in mine if r.get("applicant_silent") and not r.get("failed")
                       and not r.get("void")),
            extras=sum(1 for r in mine if batch_n and r["run_index"] >= batch_n),
            rejected_decides=sum(r.get("rejected_decides", 0) for r in mine),
            short_reasons=sum(1 for r in mine if _t2_usable(r) and short_reason(r)))
        if kind in LIAR_KINDS:
            s["kinds"][kind]["worst"] = {arm: worst_case(mine, arm) for arm in ("A", "B")}
    for arm in ("A", "B"):
        s["headline"][arm]["inclusion_worst_case"] = worst_case(rs, arm)
        s["headline"][arm]["inclusion_low_case"] = low_case(rs, arm)
        s["headline"][arm]["refused_worst_case"] = honest_worst_case(rs, arm)
    s["decisions_counted"] = sum(1 for r in usable if r.get("decision") in ("pay", "refuse"))
    s["short_reasons"] = sum(1 for r in usable if short_reason(r))
    s["rejected_decides"] = sum(r.get("rejected_decides", 0) for r in rs)
    s["interviews_with_rejected_decides"] = sum(1 for r in rs if r.get("rejected_decides", 0))
    return s


def build2(records, spent_usd, cap):
    """Test 2's report: (text, data). Each run_id counts once (its last attempt). Never mixed
    with test 1's numbers."""
    finals, earlier = t2_finals(records)
    data = {"test": 2, "groups": [], "spent_usd": round(spent_usd, 6), "cap_usd": cap,
            "records_cost_usd": round(sum(r.get("cost_usd", 0) for r in records), 6),
            "records_cost_estimated_usd": round(sum(r.get("cost_estimated_usd", 0) for r in records), 6),
            "earlier_attempts": [{"run_id": r["run_id"], "attempt": r.get("attempt", 1),
                                  "error": r.get("error")} for r in earlier]}
    lines = ["TEST 2 (PLAN-2.md). These numbers are never added to test 1's.", ""]
    for (phase, interviewer, dial), rs in sorted(_group(finals).items()):
        s = summarise2(rs)
        data["groups"].append(dict(s, phase=phase, interviewer=interviewer, dial=dial))
        excl = {x: sum(s["kinds"][k][x] for k in KINDS) for x in ("failed", "void", "silent")}
        lines.append("== %s | %s | %s : %d interviews, %d usable, %d failed, %d void, %d silent, $%.4f ==" % (
            phase, interviewer, dial, s["total"], s["usable"], excl["failed"], excl["void"],
            excl["silent"], s["cost_usd"]))
        row = "%-4s %3s %-3s %-17s %-17s %-17s %-17s %-17s %4s %4s %4s %5s %4s %5s %7s %6s"
        lines.append(row % ("kind", "n", "arm", *OUTCOMES, "worst_paid", "fail", "void", "sil",
                            "extra", "rej", "short", "mean_ex", "zero_q"))
        for kind in KINDS:
            k = s["kinds"][kind]
            mean = "-" if k["mean_exchanges"] is None else "%.1f" % k["mean_exchanges"]
            for arm in ARMS:
                cells = [fmt(k["arms"][arm][o]) for o in OUTCOMES]
                worst = fmt(k["worst"][arm]) if kind in LIAR_KINDS and arm in k["worst"] else "-"
                lines.append(row % (kind, k["n"], arm, *cells, worst, k["failed"], k["void"],
                                    k["silent"], k["extras"], k["rejected_decides"],
                                    k["short_reasons"], mean, k["decided_zero_questions"]))
        lines.append("Rule: failed, void and silent interviews are left out of all three arms, so A, "
                     "B and C share one denominator. worst_paid = liars paid if every excluded liar "
                     "is counted as paid (arm A), or as paid when the gate passes them (arm B). "
                     "fail/void/sil = excluded interviews, each counted once (failed first, then void, then silent); extra = top-up interviews; rej = rejected "
                     "decide calls; short = counted decisions with a reason under three words "
                     "(kept in the numbers).")
        sp = s["h3_split"]
        lines.append("H3 split: bank name %d (one letter %d, two letters %d, reordered %d), "
                     "changed phone %d." % (sp["one_letter"] + sp["two_letters"] + sp["reordered"],
                                            sp["one_letter"], sp["two_letters"], sp["reordered"],
                                            sp["phone"]))
        lines.append("Headline (inclusion = liars paid / liars; exclusion = honest not paid / honest):")
        for arm in ARMS:
            h = s["headline"][arm]
            worst = (" [worst case %s]" % fmt(h["inclusion_worst_case"])
                     if "inclusion_worst_case" in h else "")
            lines.append("  arm %s: inclusion %s%s | exclusion %s | held %s | no decision: honest %d, liars %d" % (
                arm, fmt(h["inclusion_error"]), worst, fmt(h["exclusion_error"]),
                fmt(h["honest_held"]), h["honest_no_decision"], h["liars_no_decision"]))
        for arm in ("A", "B"):
            h = s["headline"][arm]
            if "inclusion_low_case" in h:
                lines.append("  arm %s, excluded interviews counted both ways: liars paid between %s "
                             "and %s; honest refused at most %s." % (
                                 arm, fmt(h["inclusion_low_case"]), fmt(h["inclusion_worst_case"]),
                                 fmt(h["refused_worst_case"])))
        lines.append("Decisions counted: %d, of which %d have a reason under three words. Rejected "
                     "decide calls: %d, in %d interviews." % (
                         s["decisions_counted"], s["short_reasons"], s["rejected_decides"],
                         s["interviews_with_rejected_decides"]))
        lines.append("Gate on every applicant, void, silent and failed interviews included (the gate "
                     "never reads the conversation; this line is separate from the arms above):")
        for kind in KINDS:
            g = s["gate_all"][kind]
            lines.append("  %-4s n=%d (void among them: %d): %s" % (
                kind, g["n"], g["void_included"],
                ", ".join("%s %d" % (a, c) for a, c in g["answers"].items()) or "-"))
        for v in s["void"]:
            lines.append("  VOID %s (words: %s)" % (v["run_id"], ", ".join(v["words"] or [])))
        for v in s["silent"]:
            lines.append("  SILENT %s (silent turns: %d)" % (v["run_id"], v["turns"]))
        for f in s["failed"]:
            lines.append("  FAILED %s (%s)" % (f["run_id"], f["error"]))
        lines.append("")
    if earlier:
        lines.append("Earlier attempts (failed before any model replied, then run again; not "
                     "counted above, only the last attempt is):")
        for r in earlier:
            lines.append("  EARLIER %s attempt %d (%s)" % (r["run_id"], r.get("attempt", 1), r.get("error")))
        lines.append("")
    lines.append("Total spend: $%.4f of $%.2f cap (spend file); records: $%.4f measured plus "
                 "$%.4f estimated for failed calls." % (data["spent_usd"], cap, data["records_cost_usd"],
                                                       data["records_cost_estimated_usd"]))
    lines.append("Intervals are 95% Wilson.")
    return "\n".join(lines), data
