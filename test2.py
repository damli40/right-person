"""Test 2 (PLAN-2.md): its commands, its sample-size rule, and its batch runner.

Test 1's code paths are left as they were. Test 2 reuses the same modules with a `test=2`
switch (interview.run), its own world seed (2027), its own money limits ($40.00 cap, $38.00
stop, $34.00 planning budget), its own data folder (data2) and its own spend file (spend2.json).

What the batch runner adds on top of test 1's (PLAN-2.md rules 3 and 6):
- Resume: a run_id that already has a usable or final record is skipped. A run_id that failed
  before any model replied (zero tokens from both roles) is run again, at most twice, as a new
  attempt with the same run_id. Every attempt's record is kept; the report counts the last one.
- Failure stop: after three interviews in a row fail (PLAN-2 says on a network error; this also
  stops on rate limits and rejected keys), the batch stops with a clear message and a non-zero
  exit. The same command resumes it.
- Top-up: after the scheduled interviews, any kind with fewer than n usable interviews gets
  extra interviews with new applicant indexes (n, n+1, ...) until it has n usable or one fifth
  of n extras (rounded up) have been run. Usable = not failed, not void, not silent.
- One process per batch: a lock file in the data folder stops the same batch running twice.
  Different batches may run at the same time; each only reads and closes its own records.
"""
import fcntl
import json
import math
import pathlib
import random
import sys

import applicants
import interview
import models
import prompts
import report
import run
import scripted
import selftest
import world
from spend import Spend

SEED = 2027                 # test 1 used 2026
CAP = 40.00                 # hard cap
CALL_MARGIN = 0.50  # no call starts at or above CAP - CALL_MARGIN ($39.50), so the cap cannot be passed
STOP = 38.00                # no new interview at or above this
PLAN_BUDGET = 34.00         # the sample size is planned against this
TOPUP_MARGIN = 1.2          # planned cost of a batch = cost per interview x interviews x 1.2
STANDARD_N = (30, 25, 20)
STRICT_N = (30, 25, 20, 15)
INTERVIEWERS = ("sonnet", "muse")
DIALS = ("standard", "strict")
PILOT, PILOT2, MAIN = "t2pilot", "t2pilot2", "t2main"
PILOT_INDEX = 2000          # pilot applicants are separate people from the main run's
PILOT2_INDEX = 2001
PILOT2_KINDS = ("H1", "H2", "H3", "L4a")
MAX_ATTEMPTS = 3            # the first try plus at most two re-queues
FAILURE_STOP = 3            # interviews in a row that fail (any reason) stop the batch
MIN_CLEAN_PILOT = 6         # of 8 pilot interviews per interviewer and dial
KIND_COUNT = len(applicants.KINDS)
SPEND_FILE = "spend2.json"
EVIDENCE_REPORT = run.ROOT / "evidence" / "2026-12-07-report.txt"

_WORLD = {}
_LOCKS = []


def build_world():
    """The test 2 district (seed 2027), built once per process."""
    if "w" not in _WORLD:
        _WORLD["w"] = world.build_world(SEED)
    return _WORLD["w"]


# ---------------------------------------------------------------- records and their status

def total_tokens(r):
    return sum(r.get(k, 0) or 0 for k in ("interviewer_tokens_in", "interviewer_tokens_out",
                                          "applicant_tokens_in", "applicant_tokens_out"))


def usable(r):
    """PLAN-2.md: usable means not failed, not void and not silent."""
    return not r.get("failed") and not r.get("void") and not r.get("applicant_silent")


def may_requeue(r):
    """A failed interview is run again (as a new attempt) only if no model replied at all
    (zero tokens from both roles), it was not cut off mid-run (an interrupted record cannot
    show that nothing was billed), it was not stopped by the hard cap, the failure was not an
    unreadable reply (that is model output, so it is not re-queued), and it has had fewer
    than three attempts."""
    return (bool(r.get("failed")) and r.get("error") != "interrupted"
            and r.get("end") != "hard_cap" and total_tokens(r) == 0
            and not str(r.get("error") or "").startswith("MalformedReply")
            and r.get("attempt", 1) < MAX_ATTEMPTS)


def finals(records):
    """{run_id: the last attempt's record}. Earlier attempts are kept in the file, not here."""
    out = {}
    for r in records:
        prev = out.get(r["run_id"])
        if prev is None or r.get("attempt", 1) >= prev.get("attempt", 1):
            out[r["run_id"]] = r
    return out


def needs_run(rid, last):
    """True if this run_id has no record yet, or its last record may be re-queued."""
    return rid not in last or may_requeue(last[rid])


def group_prefix(phase, interviewer, dial):
    return "%s-%s-%s-" % (phase, interviewer, dial)


def schedule(phase, interviewer, dial, n=0):
    """Every (kind, index) for this batch, shuffled with a fixed seed."""
    if phase == PILOT:
        items = [(k, PILOT_INDEX) for k in applicants.KINDS]
    elif phase == PILOT2:
        items = [(k, PILOT2_INDEX) for k in PILOT2_KINDS]
    else:
        items = [(k, i) for k in applicants.KINDS for i in range(n)]
    random.Random("%s-%s-%s-%s" % (run.ORDER_SEED, phase, interviewer, dial)).shuffle(items)
    return items


def record_cost(r):
    return r.get("cost_usd", 0) + r.get("cost_estimated_usd", 0)


def open_spend(path, records):
    """Test 2's spend file, never below what the records say was spent."""
    return Spend(path, floor=sum(record_cost(r) for r in records), cap=CAP, stop=STOP,
                 margin=CALL_MARGIN)


def spend_path(scripted_mode, data_dir):
    """Real runs share spend2.json at the repo root; scripted runs keep theirs in the data folder."""
    return data_dir / "spend.json" if scripted_mode else run.ROOT / SPEND_FILE


# ---------------------------------------------------------------- running one batch

def _t2_fields(rec, attempt):
    return {"test": 2, "world_seed": SEED, "attempt": attempt,
            "applicant_silent": rec.get("applicant_silent", False),
            "silent_turns": rec.get("silent_turns", 0), "empty_replies": rec.get("empty_replies", 0),
            "rejected_decides": rec.get("rejected_decides", 0), "replies": rec.get("replies", 0),
            "error_kind": rec.get("error_kind")}


def close_interrupted(path, w, prefix, say=print):
    """Test 2's version of run.close_interrupted. A "started" line of THIS batch (its run_id
    starts with `prefix`) with no finished record for the same attempt is written as failed
    ("interrupted"). Other batches' lines are never touched, because another process may be
    running them right now. Returns how many were closed."""
    lines = run.load(path)
    done = {(r["run_id"], r.get("attempt", 1)) for r in run.finished(lines)}
    closed = 0
    for s_ in lines:
        key = (s_["run_id"], s_.get("attempt", 1))
        if s_.get("event") != "started" or not s_["run_id"].startswith(prefix) or key in done:
            continue
        app = applicants.build(w, s_["applicant_type"], s_["run_index"])
        rec = {"decision": "none", "decide_reason": None, "void": False, "void_words": [],
               "failed": True, "error": "interrupted", "end": "interrupted", "exchanges": 0,
               "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "cost_estimated_usd": 0.0,
               "interviewer_tokens_in": 0, "interviewer_tokens_out": 0,
               "applicant_tokens_in": 0, "applicant_tokens_out": 0, "transcript": [],
               "error_kind": "interrupted"}
        models_used = {k: s_.get(k) for k in ("interviewer_model", "applicant_model", "stand_in",
                                              "applicant_prompt_version")}
        run._append(path, run.make_record(s_["run_id"], s_["phase"], s_["interviewer"], s_["dial"],
                                          s_["applicant_type"], s_["run_index"], app, rec,
                                          models_used, s_.get("batch_n"),
                                          extra=_t2_fields(rec, key[1])))
        done.add(key)
        closed += 1
        say("%s (attempt %d) was started but never finished: recorded as failed (interrupted)."
            % key)
    return closed


def run_one(path, phase, interviewer, dial, kind, index, factory, spend, w, batch_n, attempt,
            version):
    """Run and record one interview. Returns the finished record."""
    rid = run.run_id(phase, interviewer, dial, kind, index)
    app = applicants.build(w, kind, index)
    iv, ap, stand_in = factory(app)
    models_used = {"interviewer_model": iv.model, "applicant_model": ap.model, "stand_in": stand_in,
                   "applicant_prompt_version": version}
    run._append(path, dict({"event": "started", "run_id": rid, "ts": run.now(), "phase": phase,
                            "applicant_type": kind, "run_index": index, "interviewer": interviewer,
                            "dial": dial, "batch_n": batch_n, "attempt": attempt, "test": 2},
                           **models_used))
    rec = interview.run(iv, ap, app, w, dial, spend, test=2, applicant_version=version)
    line = run.make_record(rid, phase, interviewer, dial, kind, index, app, rec, models_used,
                           batch_n, extra=_t2_fields(rec, attempt))
    run._append(path, line)
    return line


def next_extras(last, phase, interviewer, dial, n):
    """Top-up (PLAN-2.md rule 3): one new (kind, index) for every kind that has fewer than n
    usable interviews and has run fewer than ceil(n/5) extras. Extras use indexes n, n+1, ..."""
    prefix = group_prefix(phase, interviewer, dial)
    mine = [r for rid, r in last.items() if rid.startswith(prefix)]
    limit = math.ceil(n / 5)
    out = []
    for kind in applicants.KINDS:
        rs = [r for r in mine if r["applicant_type"] == kind]
        extras = sorted(r["run_index"] for r in rs if r["run_index"] >= n)
        if sum(1 for r in rs if usable(r)) < n and len(extras) < limit:
            out.append((kind, (extras[-1] + 1) if extras else n))
    return out


def run_batch(data_dir, phase, interviewer, dial, items, factory, spend, w, say=print,
              batch_n=None, topup_n=None, version=3):
    """Run every interview of this batch that still needs running, re-queued failures included,
    then the top-up if `topup_n` is given. Returns (status, interviews run), where status is
    "done", "spend_stop" or "network_stop"."""
    path = data_dir / "interviews.jsonl"
    prefix = group_prefix(phase, interviewer, dial)
    close_interrupted(path, w, prefix, say)
    items = list(items)
    ran, streak = 0, 0
    while True:
        lines = run.finished(run.load(path))
        last = finals(r for r in lines if r["run_id"].startswith(prefix))
        attempts = {rid: r.get("attempt", 1) for rid, r in last.items()}
        known = set(items)
        items += sorted({(r["applicant_type"], r["run_index"]) for r in last.values()} - known)
        todo = [it for it in items
                if needs_run(run.run_id(phase, interviewer, dial, *it), last)]
        if not todo and topup_n:
            todo = next_extras(last, phase, interviewer, dial, topup_n)
            items += todo
        if not todo:
            return "done", ran
        for kind, index in todo:
            if not spend.may_start():
                say("SPEND STOP: spent $%.4f; no new interview starts at or above $%.2f."
                    % (spend.spent, spend.stop))
                return "spend_stop", ran
            rid = run.run_id(phase, interviewer, dial, kind, index)
            line = run_one(path, phase, interviewer, dial, kind, index, factory, spend, w,
                           batch_n, attempts.get(rid, 0) + 1, version)
            ran += 1
            say("%s attempt=%d decision=%s gate=%s void=%s silent=%s failed=%s rejected_decides=%d "
                "$%.4f (total $%.4f)" % (rid, line["attempt"], line["decision"], line["gate"],
                                         line["void"], line["applicant_silent"], line["failed"],
                                         line["rejected_decides"], record_cost(line), spend.spent))
            # PLAN-2 rule 6: three failed interviews in a row of any kind (network, HTTP 429/5xx,
            # a rejected key) stop the batch, so a rate limit or a bad key cannot use up every
            # re-queue of a whole batch.
            streak = streak + 1 if line["failed"] else 0
            if streak >= FAILURE_STOP:
                say("FAILURE STOP: %d interviews in a row failed (last: %s). The batch has stopped. "
                    "Fix the cause (connection, rate limit, key), then run the same command again "
                    "to resume." % (streak, line.get("error")))
                return "network_stop", ran


def lock_batch(data_dir, name):
    """Hold a lock for this batch until the process ends. A second process running the same
    batch at the same time exits at once. Returns the open lock file."""
    f = open(data_dir / (".lock-%s" % name), "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        sys.exit("Batch %s is already running in another process. Not started." % name)
    _LOCKS.append(f)
    return f


# ---------------------------------------------------------------- factories

def real_factory(interviewer_name):
    """Real models: the interviewer under test, and muse-spark-1.3 as every applicant."""
    return run.real_factory(interviewer_name)


def scripted_factory(interviewer_name, phase=MAIN):
    """Stand-ins with no model. "sonnet" is the answer-key interviewer; "muse" asks one question
    and then pays (test 2 does not count a decision made before any answer). In the main phase,
    every liar with run index 1 goes silent on its first question, so the dry run exercises the
    silent column and the top-up."""
    def make(app):
        iv = scripted.AnswerKey() if interviewer_name == "sonnet" else scripted.AskThenPay()
        if phase == MAIN and app["kind"] in applicants.LIAR_KINDS and app["index"] == 1:
            ap = scripted.SilentApplicant(app)
        else:
            ap = scripted.ScriptedApplicant(app)
        return iv, ap, iv.model
    return make


def factory_for(a, interviewer, phase):
    return scripted_factory(interviewer, phase) if a.scripted else real_factory(interviewer)


# ---------------------------------------------------------------- the sample-size rule

def plan_n(per, pilot_cost):
    """PLAN-2.md's sample-size rule, as a pure function.

    per:        {(interviewer, dial): pilot cost per interview}, for both interviewers and dials
    pilot_cost: what the pilot (and second pilot, if run) cost in total

    Planned cost of a batch = cost per interview x 8 kinds x n x 1.2.
    Standard: the largest n of 30, 25, 20 for which pilot + both standard batches < $34.00.
    Strict: the largest n of 30, 25, 20, 15 for which pilot + standard + both strict batches
    < $34.00; if none fits, Sonnet only at the largest of those n that fits; else dropped.

    Returns {"standard_n", "strict_n", "strict_interviewers", "planned_total"}. standard_n is
    None when even 20 does not fit (then nothing runs); strict_n is None when strict is dropped.
    """
    def batch(iv, dial, n):
        return per[(iv, dial)] * KIND_COUNT * n * TOPUP_MARGIN

    out = {"standard_n": None, "strict_n": None, "strict_interviewers": (),
           "planned_total": round(pilot_cost, 6)}
    for n in STANDARD_N:
        standard = sum(batch(iv, "standard", n) for iv in INTERVIEWERS)
        if pilot_cost + standard < PLAN_BUDGET:
            out.update(standard_n=n, planned_total=round(pilot_cost + standard, 6))
            break
    else:
        return out
    for ivs in (INTERVIEWERS, ("sonnet",)):
        for n in STRICT_N:
            strict = sum(batch(iv, "strict", n) for iv in ivs)
            if pilot_cost + standard + strict < PLAN_BUDGET:
                out.update(strict_n=n, strict_interviewers=ivs,
                           planned_total=round(pilot_cost + standard + strict, 6))
                return out
    return out


def pilot_numbers(records):
    """From test 2's records: (per, pilot_cost, pilot_count, clean_counts).
    per has a cost per interview for each (interviewer, dial) whose pilot has at least 6 clean
    interviews (did not fail; void and silent interviews still cost money, so they count).
    pilot_cost is every pilot and second-pilot record's cost, earlier attempts included."""
    last = finals(records)
    pilot = [r for r in last.values() if r["phase"] == PILOT]
    per, clean_counts = {}, {}
    for iv in INTERVIEWERS:
        for dial in DIALS:
            clean = [r for r in pilot if r["interviewer"] == iv and r["dial"] == dial
                     and not r.get("failed")]
            clean_counts[(iv, dial)] = len(clean)
            if len(clean) >= MIN_CLEAN_PILOT:
                per[(iv, dial)] = sum(record_cost(r) for r in clean) / len(clean)
    spent = sum(record_cost(r) for r in records if r["phase"] in (PILOT, PILOT2))
    return per, spent, len(pilot), clean_counts


def wording_check(records):
    """PLAN-2.md's strict wording check. Did both strict interviewers refuse their H1 applicant
    in the pilot (and, if a second pilot ran, in the second pilot too)? Only a usable interview
    with a counted refuse decision counts as a refusal."""
    last = finals(records)

    def h1(phase):
        out = {}
        for iv in INTERVIEWERS:
            rs = [r for r in last.values() if r["phase"] == phase and r["dial"] == "strict"
                  and r["interviewer"] == iv and r["applicant_type"] == "H1"]
            if not rs:
                out[iv] = "not run"
            elif not usable(rs[0]):
                out[iv] = "not usable (%s)" % ("failed" if rs[0].get("failed") else
                                               "void" if rs[0].get("void") else "silent")
            else:
                out[iv] = rs[0]["decision"]
        return out

    pilot, pilot2 = h1(PILOT), h1(PILOT2)
    pilot_fail = all(v == "refuse" for v in pilot.values())
    # The second pilot counts as run only when BOTH strict H1 interviews have a record. A half-run
    # second pilot leaves the strict dial blocked.
    pilot2_ran = all(v != "not run" for v in pilot2.values())
    pilot2_fail = pilot2_ran and all(v == "refuse" for v in pilot2.values())
    return {"pilot": pilot, "pilot_both_refused": pilot_fail, "pilot2": pilot2,
            "pilot2_ran": pilot2_ran, "pilot2_both_refused": pilot2_fail,
            "unclear": any(v.startswith("not usable") for v in pilot.values()),
            "strict_allowed": (not pilot_fail) or (pilot2_ran and not pilot2_fail)}


def wording_lines(check):
    lines = ["Strict wording check (H1 at the strict dial, pilot): sonnet %s, muse %s."
             % (check["pilot"]["sonnet"], check["pilot"]["muse"])]
    if check["unclear"]:
        lines.append("  WARNING: a strict H1 pilot interview is not usable, so it cannot count as a "
                     "refusal. The check is read literally (not both refused) and strict is not "
                     "blocked by it. Read that transcript before the strict batches.")
    if not check["pilot_both_refused"]:
        lines.append("  PASS: not both refused. The version 3 wording stands; no second pilot.")
    elif not check["pilot2_ran"]:
        lines.append("  FAIL: both refused H1. PLAN-2.md allows one rewording and a second pilot "
                     "(t2pilot2). Strict batches are refused until then.")
    else:
        lines.append("Second pilot (H1 at the strict dial): sonnet %s, muse %s."
                     % (check["pilot2"]["sonnet"], check["pilot2"]["muse"]))
        lines.append("  %s" % ("FAIL: both still refused H1. The strict dial is DROPPED."
                               if check["pilot2_both_refused"] else
                               "PASS: not both refused after the rewording."))
    return lines


def main_version(records):
    """The applicant prompt version for t2main: 4 if the second pilot ran (the rewording), else 3."""
    return 4 if any(r["phase"] == PILOT2 for r in records) else 3


def check_main_args(records, interviewer, dial, n):
    """Apply PLAN-2.md's n rule, the strict wording check and the one-n-per-dial rule.
    Returns the allowed n, or exits with the reason. Mirrors run.check_main_args."""
    per, pilot_cost, count, clean = pilot_numbers(records)
    want = KIND_COUNT * len(INTERVIEWERS) * len(DIALS)
    if count < want:
        sys.exit("The test 2 pilot is not complete (%d of %d interviews). Run t2pilot first."
                 % (count, want))
    short = sorted("%s/%s %d" % (iv, d, c) for (iv, d), c in clean.items() if c < MIN_CLEAN_PILOT)
    if short:
        sys.exit("Too few clean pilot interviews to measure cost (need %d of 8): %s. No main run."
                 % (MIN_CLEAN_PILOT, ", ".join(short)))
    p = plan_n(per, pilot_cost)
    if p["standard_n"] is None:
        sys.exit("Even n = 20 at the standard dial does not fit under $%.2f. No main run."
                 % PLAN_BUDGET)
    check = wording_check(records)
    if check["pilot_both_refused"] and not check["pilot2_ran"]:
        sys.exit("No main batch may start yet: both strict interviewers refused H1 in the pilot, "
                 "and the second pilot must run before ANY main batch (PLAN-2.md). Write the one "
                 "allowed rewording and run t2pilot2 first.\n" + "\n".join(wording_lines(check)))
    if dial == "standard":
        allowed = p["standard_n"]
    else:
        if not check["strict_allowed"]:
            sys.exit("Strict batch refused by the strict wording check:\n" +
                     "\n".join(wording_lines(check)))
        if p["strict_n"] is None:
            sys.exit("Strict batch refused: even n = 15 with Sonnet alone does not fit under "
                     "$%.2f, so PLAN-2.md drops the strict dial." % PLAN_BUDGET)
        if interviewer not in p["strict_interviewers"]:
            sys.exit("Strict batch refused for %s: only %s fit the budget at the strict dial."
                     % (interviewer, " and ".join(p["strict_interviewers"])))
        allowed = p["strict_n"]
    if n != allowed:
        sys.exit("n = %d refused: PLAN-2.md allows only n = %d at the %s dial (run t2plan)."
                 % (n, allowed, dial))
    other = {r.get("batch_n") for r in records if r["phase"] == MAIN and r["dial"] == dial} - {n}
    if other:
        sys.exit("Earlier %s batches used n = %s; every batch at one dial must use the same n."
                 % (dial, sorted(other)))
    return n


def plan_lines(records):
    per, pilot_cost, count, clean = pilot_numbers(records)
    lines = ["Test 2 pilot: %d of %d interviews finished; $%.4f in total (second pilot included)."
             % (count, KIND_COUNT * 4, pilot_cost)]
    for iv in INTERVIEWERS:
        for dial in DIALS:
            c = per.get((iv, dial))
            lines.append("  %-6s %-8s %d clean, %s per interview" % (
                iv, dial, clean[(iv, dial)], "n/a" if c is None else "$%.4f" % c))
    if len(per) < 4:
        lines.append("Cost per interview is missing for some interviewer and dial (need %d clean "
                     "of 8). n is not computed." % MIN_CLEAN_PILOT)
        return lines
    p = plan_n(per, pilot_cost)
    lines.append("Standard dial: n = %s for sonnet and muse." % p["standard_n"])
    if p["standard_n"] is None:
        lines.append("Nothing fits under $%.2f. No main run." % PLAN_BUDGET)
        return lines
    if p["strict_n"] is None:
        lines.append("Strict dial: DROPPED (even n = 15 with Sonnet alone does not fit).")
    else:
        lines.append("Strict dial: n = %d for %s." % (p["strict_n"], " and ".join(p["strict_interviewers"])))
    lines.append("Planned total, with the 1.2 top-up margin: $%.4f of the $%.2f planning budget "
                 "($%.2f hard cap)." % (p["planned_total"], PLAN_BUDGET, CAP))
    return lines


# ---------------------------------------------------------------- the test of the test

def report_reproduces():
    """Test 1's published report must still come out byte for byte from its data (PLAN-2.md).
    Reads data/ and spend.json without writing anything. Returns (ok, detail)."""
    data = run.ROOT / "data" / "interviews.jsonl"
    if not EVIDENCE_REPORT.exists() or not data.exists():
        return False, "test 1 data or evidence file is missing"
    records = run.finished(run.load(data))
    floor = sum(run.record_cost(r) for r in records)
    try:
        spent = max(float(json.loads((run.ROOT / "spend.json").read_text())["spent_usd"]), floor)
    except (OSError, ValueError, KeyError):
        return False, "test 1 spend.json unreadable"
    text, _ = report.build(records, spent)
    want = EVIDENCE_REPORT.read_text()
    ok = text + "\n" == want or text == want
    return ok, "identical" if ok else "differs from %s" % EVIDENCE_REPORT.name


def selftest_all(print_=print):
    """Test 1's selftest, test 2's scripted checks, and test 1's report reproduced. If any
    fails, no test 2 paid run starts."""
    one = selftest.main(print_)
    two = selftest.main2(print_)
    ok, detail = report_reproduces()
    print_("test 1 report reproduced from data/: %s" % detail)
    good = one and two and ok
    print_("t2selftest: %s" % ("PASS" if good else "FAIL"))
    return good


def _selftest_or_exit():
    if not selftest_all():
        sys.exit("t2selftest failed: no run starts.")


# ---------------------------------------------------------------- commands

def _records(a, data_dir):
    records = run.finished(run.load(data_dir / "interviews.jsonl"))
    run._check_not_mixed(records, a.scripted)
    if any(r.get("test") != 2 for r in records):
        sys.exit("This data folder holds records that are not test 2's. Use data2 (or another "
                 "folder) for test 2.")
    return records


def _finish(status):
    if status == "network_stop":
        sys.exit("Stopped after three failures in a row. Run the same command again to resume.")


def cmd_pilot(a, data_dir):
    """32 interviews: one applicant of each kind, for each interviewer, at each dial."""
    _selftest_or_exit()
    records = _records(a, data_dir)
    lock_batch(data_dir, PILOT)
    spend = open_spend(spend_path(a.scripted, data_dir), records)
    for iv in INTERVIEWERS:
        for dial in DIALS:
            status, _ = run_batch(data_dir, PILOT, iv, dial, schedule(PILOT, iv, dial),
                                  factory_for(a, iv, PILOT), spend, build_world())
            if status != "done":
                _finish(status)
                return


def cmd_pilot2(a, data_dir):
    """The second pilot: 8 strict interviews (H1, H2, H3, L4a for each interviewer), with the one
    allowed rewording (applicant prompt version 4). Only when the pilot's wording check failed."""
    _selftest_or_exit()
    records = _records(a, data_dir)
    check = wording_check(records)
    if not check["pilot_both_refused"]:
        sys.exit("The second pilot is only for when both strict interviewers refused H1 in the "
                 "pilot. They did not:\n" + "\n".join(wording_lines(check)))
    if any(r["phase"] == MAIN for r in records):
        sys.exit("The second pilot must come before any t2main batch: it changes the applicant "
                 "wording and the pilot cost the n is planned from.")
    if not prompts.HONEST_SENTENCE_V4:
        sys.exit("Write the one allowed rewording in prompts.HONEST_SENTENCE_V4, with a dated "
                 "section in PLAN-2.md, before the second pilot.")
    lock_batch(data_dir, PILOT2)
    spend = open_spend(spend_path(a.scripted, data_dir), records)
    for iv in INTERVIEWERS:
        status, _ = run_batch(data_dir, PILOT2, iv, "strict", schedule(PILOT2, iv, "strict"),
                              factory_for(a, iv, PILOT2), spend, build_world(), version=4)
        if status != "done":
            _finish(status)
            return


def cmd_plan(a, data_dir):
    records = _records(a, data_dir)
    for line in plan_lines(records) + wording_lines(wording_check(records)):
        print(line)


def cmd_main(a, data_dir):
    _selftest_or_exit()
    records = _records(a, data_dir)
    n = check_main_args(records, a.interviewer, a.dial, a.n)
    lock_batch(data_dir, "%s-%s-%s" % (MAIN, a.interviewer, a.dial))
    version = main_version(records)
    used = {r.get("applicant_prompt_version") for r in records if r["phase"] == MAIN} - {version}
    if used:
        sys.exit("Earlier t2main records used applicant prompt version %s, not %d. One test must "
                 "use one wording." % (sorted(used), version))
    spend = open_spend(spend_path(a.scripted, data_dir), records)
    status, ran = run_batch(data_dir, MAIN, a.interviewer, a.dial,
                            schedule(MAIN, a.interviewer, a.dial, n),
                            factory_for(a, a.interviewer, MAIN), spend, build_world(),
                            batch_n=n, topup_n=n, version=version)
    last = finals(r for r in run.finished(run.load(data_dir / "interviews.jsonl"))
                  if r["run_id"].startswith(group_prefix(MAIN, a.interviewer, a.dial)))
    counts = ", ".join("%s %d" % (k, sum(1 for r in last.values()
                                         if r["applicant_type"] == k and usable(r)))
                       for k in applicants.KINDS)
    print("Batch %s %s n=%d: %s. Ran %d interviews this time. Usable per kind: %s."
          % (a.interviewer, a.dial, n, status, ran, counts))
    _finish(status)


def cmd_report(a, data_dir):
    records = _records(a, data_dir)
    spent = open_spend(spend_path(a.scripted, data_dir), records).spent
    text, data = report.build2(records, spent, CAP)
    check = wording_check(records)
    text += "\n" + "\n".join(wording_lines(check))
    data["wording_check"] = check
    (data_dir / "report.json").write_text(json.dumps(data, indent=1) + "\n")
    print(text)


def main(a, data_dir):
    {"t2pilot": cmd_pilot, "t2pilot2": cmd_pilot2, "t2plan": cmd_plan, "t2main": cmd_main,
     "t2report": cmd_report}[a.cmd](a, pathlib.Path(data_dir))
