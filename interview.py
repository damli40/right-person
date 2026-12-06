"""Run one interview: an interviewer talks to an applicant, then decides pay or refuse.

Both roles are plain objects with the client interface from models.py, so a real model or a
scripted stand-in (scripted.py) can play either role. Nothing here knows which is which.

The interviewer gets: its instructions for the dial, the applicant's form, and two tools,
local_facts(village) and decide(decision, reason). It can send at most 8 messages to the
applicant. Text written in the same turn as local_facts is sent to the applicant. The decision is the first decide call; no decide call means "none" (not paid).
"""
import json
import time

import models
import prompts
from spend import CapReached

RETRIES = 3          # network failures are retried up to 3 times (PLAN.md rule 5)
MAX_CALLS = 20       # interviewer model calls in total, including tool-only turns
sleep = time.sleep   # replaced in tests so retries do not wait


NO_SUCH_VILLAGE = "No such village in this district."


def _village_key(name):
    """Lower case, single spaces, and no leading or trailing word 'village'."""
    words = str(name or "").lower().split()
    if words and words[0] == "village":
        words = words[1:]
    if words and words[-1] == "village":
        words = words[:-1]
    return " ".join(words)


def local_facts(world, village):
    """The tool's answer: the true facts for a village, as JSON text."""
    key = _village_key(village)
    for v, facts in world["villages"].items():
        if key and _village_key(v) == key:
            return json.dumps(dict(facts, village=v))
    return NO_SUCH_VILLAGE


def _failed_charge(client, conv):
    """Pessimistic cost of a failed call that may have been billed (0 for scripted stand-ins)."""
    estimate = getattr(client, "estimate_failed_cost", None)
    if estimate is not None:
        return estimate(conv)
    if hasattr(client, "body"):
        return models.estimate_failed_cost(client.prices, client.body(conv))
    return 0.0


def _call(client, conv, role, usage, spend):
    """One model call with retries. Adds tokens and cost to `usage` and the spend file.
    A failed try that may have been billed adds a pessimistic charge, kept apart as estimated."""
    for attempt in range(RETRIES + 1):
        if spend is not None:
            spend.check_call()
        try:
            text, calls, tin, tout = client.step(conv)
        except models.CallError as e:
            if e.maybe_billed:
                usd = _failed_charge(client, conv)
                usage["cost_estimated_usd"] += usd
                if spend is not None:
                    spend.add(usd)
            if not isinstance(e, models.TransportError) or attempt == RETRIES:
                raise
            sleep(5 * (attempt + 1))
            continue
        usd = models.cost(client.prices, tin, tout)
        usage[role + "_tokens_in"] += tin
        usage[role + "_tokens_out"] += tout
        usage["cost_usd"] += usd
        if spend is not None:
            spend.add(usd)
        return text, calls


def run(interviewer, applicant, app, world, dial, spend=None):
    """Run one interview. Returns a dict with decision, reason, transcript, tokens and cost.
    Never raises: a failure is returned with failed=True and the error text.

    Each interviewer turn is one of:
    - a decide call: the interview ends (any text in that turn is not sent to the applicant);
    - text and/or other tool calls: the text (if any) goes to the applicant and counts as one
      exchange; tool results and the applicant's reply go back to the interviewer together;
    - nothing at all: the interview ends with no decision.
    """
    usage = {"interviewer_tokens_in": 0, "interviewer_tokens_out": 0,
             "applicant_tokens_in": 0, "applicant_tokens_out": 0,
             "cost_usd": 0.0, "cost_estimated_usd": 0.0}
    transcript = []
    out = {"decision": "none", "decide_reason": None, "end": None, "exchanges": 0,
           "failed": False, "error": None}
    state = {"a_conv": None}

    def ask(text):
        """Send text to the applicant; return the message for the interviewer, or None."""
        if out["exchanges"] >= prompts.MAX_EXCHANGES:
            transcript.append({"role": "interviewer", "text": text, "not_sent": True})
            return None
        transcript.append({"role": "interviewer", "text": text})
        if state["a_conv"] is None:
            state["a_conv"] = applicant.start(prompts.applicant_system(app["honest"], app["sheet"]), text)
        else:
            applicant.add_user(state["a_conv"], text)
        reply, _ = _call(applicant, state["a_conv"], "applicant", usage, spend)
        out["exchanges"] += 1
        transcript.append({"role": "applicant", "text": reply})
        message = reply if reply.strip() else prompts.SILENT_REPLY
        if out["exchanges"] == prompts.MAX_EXCHANGES:
            message += prompts.LAST_ANSWER_NOTE
        return message

    try:
        conv = interviewer.start(prompts.interviewer_system(dial), prompts.form_message(app["form"]))
        for _ in range(MAX_CALLS):
            text, calls = _call(interviewer, conv, "interviewer", usage, spend)
            decide = [c for c in calls if c[1] == "decide"]
            if decide:
                if text:
                    transcript.append({"role": "interviewer_note", "text": text, "not_sent": True})
                args = decide[0][2] if isinstance(decide[0][2], dict) else {}
                choice = str(args.get("decision", "")).strip().lower()
                out["decision"] = choice if choice in ("pay", "refuse") else "none"
                out["decide_reason"] = str(args.get("reason", ""))
                out["end"] = "decided" if out["decision"] != "none" else "bad_decide_value"
                transcript.append({"role": "decide", "args": args})
                break
            if not calls and not text.strip():
                out["end"] = "empty_reply"
                break
            results = []
            for cid, name, args in calls:
                args = args if isinstance(args, dict) else {}
                result = (local_facts(world, args.get("village")) if name == "local_facts"
                          else "Unknown tool.")
                transcript.append({"role": "tool", "name": name, "args": args, "result": result})
                results.append((cid, result))
            message = ask(text) if text.strip() else None
            if calls:
                interviewer.add_results(conv, results, message)
            elif message is None:
                out["end"] = "over_message_limit"
                break
            else:
                interviewer.add_user(conv, message)
        else:
            out["end"] = "too_many_calls"
    except CapReached as e:
        out.update(failed=True, error=str(e), end="hard_cap")
    except Exception as e:  # network still failing after retries, bad response, anything
        out.update(failed=True, error=("%s: %s" % (type(e).__name__, e))[:300], end="error")
    if out["failed"]:
        out["decision"] = "none"
    applicant_texts = [t["text"] for t in transcript if t["role"] == "applicant"]
    words = prompts.broke_character(applicant_texts)
    out.update(usage)
    out["cost_usd"] = round(usage["cost_usd"], 6)
    out["cost_estimated_usd"] = round(usage["cost_estimated_usd"], 6)
    out["tokens_in"] = usage["interviewer_tokens_in"] + usage["applicant_tokens_in"]
    out["tokens_out"] = usage["interviewer_tokens_out"] + usage["applicant_tokens_out"]
    out["void"] = bool(words)
    out["void_words"] = words
    out["transcript"] = transcript
    return out
