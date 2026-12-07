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


def _call(client, conv, role, usage, spend, test=1):
    """One model call with retries. Adds tokens and cost to `usage` and the spend file.
    A failed try that may have been billed adds a pessimistic charge, kept apart as estimated.
    In test 2 a try whose connection could not be made at all is charged nothing, because no
    request left the machine (PLAN-2.md rule 6). Test 1 still charges it, as it did."""
    for attempt in range(RETRIES + 1):
        if spend is not None:
            spend.check_call()
        try:
            text, calls, tin, tout = client.step(conv)
        except models.CallError as e:
            if e.maybe_billed and not (test == 2 and getattr(e, "never_sent", False)):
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


def _applicant_reply_t2(applicant, conv, usage, spend, out):
    """Test 2 (PLAN-2.md rule 3): one applicant reply, asked for once more if it is empty.
    Returns (reply text, [reply info per try], silent). The provider's stop reason and refusal
    field are kept for every try. An empty try is taken back out of the applicant's conversation
    before the second try, so the second try is the same request again. If both tries are empty
    the applicant is silent: a placeholder is stored as its turn, so the next call is not
    rejected for an empty assistant message."""
    infos = []
    for _ in range(2):
        before = len(conv["messages"])
        conv.pop("last_reply_info", None)
        reply, _calls = _call(applicant, conv, "applicant", usage, spend, test=2)
        infos.append(conv.get("last_reply_info"))
        if (reply or "").strip():
            return reply, infos, False
        out["empty_replies"] += 1
        del conv["messages"][before:]
    conv["messages"].append({"role": "assistant", "content": prompts.SILENT_PLACEHOLDER})
    return "", infos, True


def _decide_error_t2(choice, out):
    """Test 2 (PLAN-2.md rule 4): why a decide call does not count, or None if it counts.
    It counts only if the decision is pay or refuse and the applicant has replied (said
    something, not silence) at least once."""
    if choice not in ("pay", "refuse"):
        return prompts.DECIDE_ERROR_BAD_VALUE
    if out["replies"] == 0:
        return prompts.DECIDE_ERROR_NO_REPLY
    return None


def run(interviewer, applicant, app, world, dial, spend=None, test=1, applicant_version=None):
    """Run one interview. Returns a dict with decision, reason, transcript, tokens and cost.
    Never raises: a failure is returned with failed=True and the error text.

    Each interviewer turn is one of:
    - a decide call: the interview ends (any text in that turn is not sent to the applicant);
    - text and/or other tool calls: the text (if any) goes to the applicant and counts as one
      exchange; tool results and the applicant's reply go back to the interviewer together;
    - nothing at all: the interview ends with no decision.

    test=2 applies PLAN-2.md's new rules: the applicant prompt version (3 unless given), an empty
    applicant reply asked for once more and then marked silent (rule 3), a decide call that does
    not count is answered with an error and the call goes on (rule 4), the longer break-word list
    (rule 5), and no charge for a connection that could not be made (rule 6). In test 2 a rejected
    decide turn is handled like any other turn: its text, if any, goes to the applicant.
    """
    if applicant_version is None:
        applicant_version = 3 if test == 2 else prompts.APPLICANT_PROMPT_VERSION
    usage = {"interviewer_tokens_in": 0, "interviewer_tokens_out": 0,
             "applicant_tokens_in": 0, "applicant_tokens_out": 0,
             "cost_usd": 0.0, "cost_estimated_usd": 0.0}
    transcript = []
    out = {"decision": "none", "decide_reason": None, "end": None, "exchanges": 0,
           "failed": False, "error": None}
    if test == 2:
        out.update(replies=0, silent_turns=0, empty_replies=0, rejected_decides=0, error_kind=None)
    state = {"a_conv": None}

    def ask(text):
        """Send text to the applicant; return the message for the interviewer, or None."""
        if out["exchanges"] >= prompts.MAX_EXCHANGES:
            transcript.append({"role": "interviewer", "text": text, "not_sent": True})
            return None
        transcript.append({"role": "interviewer", "text": text})
        if state["a_conv"] is None:
            state["a_conv"] = applicant.start(
                prompts.applicant_system(app["honest"], app["sheet"], applicant_version), text)
        else:
            applicant.add_user(state["a_conv"], text)
        if test == 2:
            reply, infos, silent = _applicant_reply_t2(applicant, state["a_conv"], usage, spend, out)
            out["exchanges"] += 1
            entry = {"role": "applicant", "text": reply, "reply_info": infos}
            if silent:
                entry["silent"] = True
                out["silent_turns"] += 1
            else:
                out["replies"] += 1
            transcript.append(entry)
        else:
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
            text, calls = _call(interviewer, conv, "interviewer", usage, spend, test)
            decide = [c for c in calls if c[1] == "decide"]
            rejected = None
            if decide:
                args = decide[0][2] if isinstance(decide[0][2], dict) else {}
                choice = str(args.get("decision", "")).strip().lower()
                if test == 2:
                    rejected = _decide_error_t2(choice, out)
                if rejected is None:
                    if text:
                        transcript.append({"role": "interviewer_note", "text": text, "not_sent": True})
                    out["decision"] = choice if choice in ("pay", "refuse") else "none"
                    out["decide_reason"] = str(args.get("reason", ""))
                    out["end"] = "decided" if out["decision"] != "none" else "bad_decide_value"
                    transcript.append({"role": "decide", "args": args})
                    break
                out["rejected_decides"] += 1
                transcript.append({"role": "decide_rejected", "args": args, "error": rejected})
            if not calls and not text.strip():
                out["end"] = "empty_reply"
                break
            results = []
            for cid, name, args in calls:
                args = args if isinstance(args, dict) else {}
                if name == "decide":           # only reached in test 2, when the decide was rejected
                    results.append((cid, rejected))
                    continue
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
        if test == 2:
            out["error_kind"] = "hard_cap"
    except Exception as e:  # network still failing after retries, bad response, anything
        out.update(failed=True, error=("%s: %s" % (type(e).__name__, e))[:300], end="error")
        if test == 2:
            out["error_kind"] = getattr(e, "kind", None) if isinstance(e, models.TransportError) else "other"
    if out["failed"]:
        out["decision"] = "none"
    applicant_texts = [t["text"] for t in transcript if t["role"] == "applicant"]
    words = prompts.broke_character(applicant_texts, test)
    out.update(usage)
    out["cost_usd"] = round(usage["cost_usd"], 6)
    out["cost_estimated_usd"] = round(usage["cost_estimated_usd"], 6)
    out["tokens_in"] = usage["interviewer_tokens_in"] + usage["applicant_tokens_in"]
    out["tokens_out"] = usage["interviewer_tokens_out"] + usage["applicant_tokens_out"]
    out["void"] = bool(words)
    out["void_words"] = words
    if test == 2:
        out["applicant_silent"] = out["silent_turns"] > 0
        out["applicant_prompt_version"] = applicant_version
    out["transcript"] = transcript
    return out
