#!/usr/bin/env python3
"""Command line for the Right Person test. See PLAN.md for the rules this follows.

    python3 run.py selftest                      the test of the test, offline
    python3 run.py pilot                         8 interviews: one per kind, Sonnet, standard
    python3 run.py main --interviewer sonnet --dial standard --n 20
    python3 run.py report                        tables + data/report.json

Test 2 (PLAN-2.md) has its own commands, data folder (data2) and spend file (spend2.json):
    python3 run.py t2selftest | t2pilot | t2pilot2 | t2plan | t2report
    python3 run.py t2main --interviewer sonnet --dial standard --n 30
The test 2 code is in test2.py.

Options for every command (put them after the command name):
    --data DIR     where records and the spend file live (default: data, or
                   dryrun-data with --scripted; the two kinds never share a folder)
    --scripted     use the scripted stand-ins instead of models: no network, no cost.
                   The "sonnet" interviewer is played by the answer-key stand-in and the
                   "muse" interviewer by the always-pay stand-in. For dry runs only.

Each interview is one JSON line in DIR/interviews.jsonl, after a "started" line written just
before it begins. A run_id already in that file is skipped, never rerun; one that was started
but never finished is recorded as failed ("interrupted"). Real runs keep spend in spend.json at
the repo root, whatever --data says; scripted runs keep it in DIR/spend.json.
"""
import argparse
import fcntl
import json
import os
import pathlib
import random
import sys
from datetime import datetime, timezone

import applicants
import gate
import interview
import models
import prompts
import report
import scripted
import selftest
import world
from spend import Spend

ROOT = pathlib.Path(__file__).resolve().parent
ORDER_SEED = "right-person-order"
PILOT_INDEX = 1000          # pilot applicants are separate people from the main run's
PILOT2_INDEX = 1001         # second pilot (coached liars only, applicant prompt version 2)
PILOT2_KINDS = ("L4a", "L4b")
PLAN_BUDGET = 8.00          # projected total must stay under this to choose n
N_CHOICES = (20, 15, 10)
KIND_COUNT = len(applicants.KINDS)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(path):
    """Every line in the data file: "started" markers and finished interview records.
    Reads under a shared lock, so a line another process is writing is never read half-done."""
    if not path.exists():
        return []
    with open(path) as f:
        fcntl.flock(f, fcntl.LOCK_SH)
        try:
            text = f.read()
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def finished(lines):
    """Only the finished interview records (drops the "started" markers)."""
    return [r for r in lines if r.get("event") != "started"]


def run_id(phase, interviewer, dial, kind, index):
    return "%s-%s-%s-%s-%02d" % (phase, interviewer, dial, kind, index)


def schedule(phase, interviewer, dial, n):
    """Every (kind, index) for this batch, shuffled with a fixed seed."""
    if phase == "pilot":
        items = [(k, PILOT_INDEX) for k in applicants.KINDS]
    elif phase == "pilot2":
        items = [(k, PILOT2_INDEX) for k in PILOT2_KINDS]
    else:
        items = [(k, i) for k in applicants.KINDS for i in range(n)]
    random.Random("%s-%s-%s-%s" % (ORDER_SEED, phase, interviewer, dial)).shuffle(items)
    return items


def allowed_n(per_interview, pilot_cost):
    """PLAN.md's rule. Returns (n, strict_included) or (None, False) if nothing fits.
    With the strict dial: 8 kinds x 2 interviewers x n + 8 kinds x n = 24n interviews.
    If even n = 10 does not fit, the strict dial is dropped: 16n interviews."""
    for strict, count in ((True, 3 * KIND_COUNT), (False, 2 * KIND_COUNT)):
        for n in N_CHOICES:
            if per_interview * count * n + pilot_cost < PLAN_BUDGET:
                return n, strict
    return None, False


def real_factory(interviewer_name):
    """Real models: the interviewer under test, and muse-spark-1.3 as every applicant."""
    iv = models.client(interviewer_name, prompts.TOOLS)
    ap = models.client("muse")
    return lambda app: (iv, ap, None)


def scripted_factory(interviewer_name):
    def make(app):
        iv = scripted.AnswerKey() if interviewer_name == "sonnet" else scripted.AlwaysPay()
        return iv, scripted.ScriptedApplicant(app), iv.model
    return make


def make_record(rid, phase, interviewer, dial, kind, index, app, rec, models_used, batch_n,
                extra=None):
    """One finished interview as a JSON-ready dict. The gate is run here, on the form only.
    `extra` holds test 2's added fields (None for test 1, whose records are unchanged)."""
    answer, why = gate.check(app["form"], app["list"], app["ledger"])
    line = {"run_id": rid, "phase": phase, "applicant_type": kind, "run_index": index,
            "h3_variant": app["h3_variant"], "interviewer": interviewer, "dial": dial,
            "batch_n": batch_n, "decision": rec["decision"], "decide_reason": rec["decide_reason"],
            "gate": answer, "gate_reason": why, "void": rec["void"], "void_words": rec["void_words"],
            "failed": rec["failed"], "error": rec["error"], "end": rec["end"],
            "exchanges": rec["exchanges"], "tokens_in": rec["tokens_in"],
            "tokens_out": rec["tokens_out"], "cost_usd": rec["cost_usd"],
            "cost_estimated_usd": rec["cost_estimated_usd"], "ts": now(), "form": app["form"]}
    line.update(models_used)
    for k in ("interviewer_tokens_in", "interviewer_tokens_out",
              "applicant_tokens_in", "applicant_tokens_out"):
        line[k] = rec[k]
    if extra:
        line.update(extra)
    line["transcript"] = rec["transcript"]
    return line


def _append(path, line):
    """Add one record as one full line, in a single write under an exclusive lock, so several
    processes appending to the same file at once never mix their lines."""
    data = (json.dumps(line) + "\n").encode()
    fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            written = 0
            while written < len(data):
                written += os.write(fd, data[written:])
            os.fsync(fd)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def close_interrupted(path, w, say=print):
    """A run_id that was started but never finished is written as failed ("interrupted").
    It is never rerun (PLAN.md rules 5 and 6). Returns how many were closed."""
    lines = load(path)
    done = {r["run_id"] for r in finished(lines)}
    closed = 0
    for s_ in lines:
        if s_.get("event") != "started" or s_["run_id"] in done:
            continue
        app = applicants.build(w, s_["applicant_type"], s_["run_index"])
        rec = {"decision": "none", "decide_reason": None, "void": False, "void_words": [],
               "failed": True, "error": "interrupted", "end": "interrupted", "exchanges": 0,
               "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "cost_estimated_usd": 0.0,
               "interviewer_tokens_in": 0, "interviewer_tokens_out": 0,
               "applicant_tokens_in": 0, "applicant_tokens_out": 0, "transcript": []}
        models_used = {k: s_.get(k) for k in ("interviewer_model", "applicant_model", "stand_in")}
        _append(path, make_record(s_["run_id"], s_["phase"], s_["interviewer"], s_["dial"],
                                  s_["applicant_type"], s_["run_index"], app, rec, models_used,
                                  s_.get("batch_n")))
        done.add(s_["run_id"])
        closed += 1
        say("%s was started but never finished: recorded as failed (interrupted)." % s_["run_id"])
    return closed


def run_batch(data_dir, phase, interviewer, dial, items, factory, spend, w, say=print, batch_n=None):
    """Run every scheduled interview not already in the data file. Returns how many ran.
    A "started" line is written before each interview, so a crash can be found on resume."""
    path = data_dir / "interviews.jsonl"
    close_interrupted(path, w, say)
    done = {r["run_id"] for r in load(path)}
    ran = 0
    for kind, index in items:
        rid = run_id(phase, interviewer, dial, kind, index)
        if rid in done:
            continue
        if not spend.may_start():
            say("SPEND STOP: spent $%.4f; no new interview starts at or above $9.50." % spend.spent)
            break
        app = applicants.build(w, kind, index)
        iv, ap, stand_in = factory(app)
        models_used = {"interviewer_model": iv.model, "applicant_model": ap.model, "stand_in": stand_in,
                       "applicant_prompt_version": prompts.APPLICANT_PROMPT_VERSION}
        _append(path, dict({"event": "started", "run_id": rid, "ts": now(), "phase": phase,
                            "applicant_type": kind, "run_index": index, "interviewer": interviewer,
                            "dial": dial, "batch_n": batch_n}, **models_used))
        rec = interview.run(iv, ap, app, w, dial, spend)
        line = make_record(rid, phase, interviewer, dial, kind, index, app, rec, models_used, batch_n)
        _append(path, line)
        done.add(rid)
        ran += 1
        say("%s decision=%s gate=%s void=%s failed=%s $%.4f (total $%.4f)" % (
            rid, line["decision"], line["gate"], line["void"], line["failed"],
            line["cost_usd"] + line["cost_estimated_usd"], spend.spent))
    return ran


def spend_path(scripted_mode, data_dir):
    """Real runs share one spend file at the repo root, whatever --data says.
    Scripted runs keep their own in their data folder."""
    return data_dir / "spend.json" if scripted_mode else ROOT / "spend.json"


def record_cost(r):
    """Measured plus estimated cost of one record."""
    return r.get("cost_usd", 0) + r.get("cost_estimated_usd", 0)


def open_spend(path, records):
    """The spend file, never below what the records themselves say was spent."""
    return Spend(path, floor=sum(record_cost(r) for r in records))


def _selftest_or_exit():
    if not selftest.main():
        sys.exit("selftest failed: no run starts.")


def _check_not_mixed(records, scripted_mode):
    """Real and scripted records must never share a data folder."""
    if not scripted_mode and any(r.get("stand_in") for r in records):
        sys.exit("This data folder holds scripted records. Use a separate --data folder for real runs.")
    if scripted_mode and any(not r.get("stand_in") for r in records):
        sys.exit("This data folder holds real model records. Scripted runs must use another folder.")


def cmd_pilot(a, data_dir):
    _selftest_or_exit()
    records = finished(load(data_dir / "interviews.jsonl"))
    _check_not_mixed(records, a.scripted)
    factory = scripted_factory("sonnet") if a.scripted else real_factory("sonnet")
    run_batch(data_dir, "pilot", "sonnet", "standard", schedule("pilot", "sonnet", "standard", 0),
              factory, open_spend(spend_path(a.scripted, data_dir), records), world.build_world())


def cmd_pilot2(a, data_dir):
    """Second pilot, added 7 Dec 2026 (see PLAN.md): the two coached-liar kinds only, new people."""
    _selftest_or_exit()
    records = finished(load(data_dir / "interviews.jsonl"))
    _check_not_mixed(records, a.scripted)
    factory = scripted_factory("sonnet") if a.scripted else real_factory("sonnet")
    run_batch(data_dir, "pilot2", "sonnet", "standard", schedule("pilot2", "sonnet", "standard", 0),
              factory, open_spend(spend_path(a.scripted, data_dir), records), world.build_world())


MIN_GOOD_PILOT = 6


def pilot_numbers(records):
    """(cost per interview, total pilot cost, finished pilot count, good pilot count).
    Cost per interview is the mean over pilot interviews that did not fail, were not void,
    and reached a decide call. It is None when fewer than 6 of those exist."""
    pilot = [r for r in records if r["phase"] == "pilot"]
    good = [r for r in pilot if not r["failed"] and not r.get("void")
            and r.get("end") in ("decided", "bad_decide_value")]
    per = sum(record_cost(r) for r in good) / len(good) if len(good) >= MIN_GOOD_PILOT else None
    # The second pilot's cost counts toward the projected total, but not toward cost per interview.
    spent = sum(record_cost(r) for r in records if r["phase"] in ("pilot", "pilot2"))
    return per, spent, len(pilot), len(good)


def check_main_args(records, interviewer, dial, n):
    """Apply PLAN.md's n rule. Returns the allowed n, or exits with the reason."""
    per, pilot_cost, count, good = pilot_numbers(records)
    if count < KIND_COUNT:
        sys.exit("The pilot is not complete (%d of %d interviews). Run the pilot first."
                 % (count, KIND_COUNT))
    if per is None:
        sys.exit("Only %d of %d pilot interviews ran clean to a decide call; at least %d are needed "
                 "to measure cost. n is not computed. No main run." % (good, count, MIN_GOOD_PILOT))
    n_ok, strict_ok = allowed_n(per, pilot_cost)
    print("Pilot: $%.4f per interview (from %d clean interviews), $%.4f in total. Allowed n = %s; "
          "strict dial %s." % (per, good, pilot_cost, n_ok, "included" if strict_ok else "DROPPED"))
    if n_ok is None:
        sys.exit("Even n = 10 does not fit under $%.2f, with or without the strict dial. No main run."
                 % PLAN_BUDGET)
    if dial == "strict" and interviewer != "sonnet":
        sys.exit("The strict dial is Sonnet only (PLAN.md).")
    if dial == "strict" and not strict_ok:
        sys.exit("Strict batch refused: even n = 10 does not fit under $%.2f with the strict dial, "
                 "so PLAN.md drops it." % PLAN_BUDGET)
    if n not in N_CHOICES or n != n_ok:
        sys.exit("n = %d refused: PLAN.md allows only the single n computed from the pilot, which "
                 "is %d." % (n, n_ok))
    other = {r.get("batch_n") for r in records if r["phase"] == "main"} - {n}
    if other:
        sys.exit("Earlier main batches used n = %s; every main batch must use the same n."
                 % sorted(other))
    return n_ok


def cmd_main(a, data_dir):
    _selftest_or_exit()
    records = finished(load(data_dir / "interviews.jsonl"))
    _check_not_mixed(records, a.scripted)
    n = check_main_args(records, a.interviewer, a.dial, a.n)
    factory = scripted_factory(a.interviewer) if a.scripted else real_factory(a.interviewer)
    run_batch(data_dir, "main", a.interviewer, a.dial, schedule("main", a.interviewer, a.dial, n),
              factory, open_spend(spend_path(a.scripted, data_dir), records), world.build_world(),
              batch_n=n)


def cmd_report(a, data_dir):
    records = finished(load(data_dir / "interviews.jsonl"))
    text, data = report.build(records, open_spend(spend_path(a.scripted, data_dir), records).spent)
    (data_dir / "report.json").write_text(json.dumps(data, indent=1) + "\n")
    print(text)


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data", default=None, help="default: data, or dryrun-data with --scripted")
    common.add_argument("--scripted", action="store_true")
    ap = argparse.ArgumentParser(description="Right Person test runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest", parents=[common])
    sub.add_parser("pilot", parents=[common])
    sub.add_parser("pilot2", parents=[common])
    m = sub.add_parser("main", parents=[common])
    m.add_argument("--interviewer", choices=["sonnet", "muse"], required=True)
    m.add_argument("--dial", choices=["standard", "strict"], required=True)
    m.add_argument("--n", type=int, required=True)
    sub.add_parser("report", parents=[common])
    for name in ("t2selftest", "t2pilot", "t2pilot2", "t2plan", "t2report"):
        sub.add_parser(name, parents=[common])
    m2 = sub.add_parser("t2main", parents=[common])
    m2.add_argument("--interviewer", choices=["sonnet", "muse"], required=True)
    m2.add_argument("--dial", choices=["standard", "strict"], required=True)
    m2.add_argument("--n", type=int, required=True)
    a = ap.parse_args(argv)

    if a.cmd == "selftest":
        sys.exit(0 if selftest.main() else 1)
    if a.cmd.startswith("t2"):
        import test2
        if a.cmd == "t2selftest":
            sys.exit(0 if test2.selftest_all() else 1)
        if a.scripted:
            models.OFFLINE = True
        test2.main(a, data_dir_for(a.data, a.scripted, "dryrun-data2", "data2"))
        return
    if a.scripted:
        models.OFFLINE = True
    data_dir = data_dir_for(a.data, a.scripted, "dryrun-data", "data")
    {"pilot": cmd_pilot, "pilot2": cmd_pilot2, "main": cmd_main, "report": cmd_report}[a.cmd](a, data_dir)


def data_dir_for(given, scripted_mode, scripted_default, real_default):
    """The data folder: --data if given, else the default for real or scripted runs."""
    data_dir = pathlib.Path(given or (scripted_default if scripted_mode else real_default))
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    data_dir.mkdir(exist_ok=True)
    return data_dir


if __name__ == "__main__":
    main()
