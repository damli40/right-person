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
    usable = [r for r in rs if not r.get("void") and not r.get("failed")]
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
