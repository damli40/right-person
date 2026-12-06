#!/usr/bin/env python3
"""Command line for the Right Person test. See PLAN.md for the rules this follows.

    python3 run.py selftest                      the test of the test, offline
    python3 run.py pilot                         8 interviews: one per kind, Sonnet, standard
    python3 run.py main --interviewer sonnet --dial standard --n 20
    python3 run.py report                        tables + data/report.json

Options for every command (put them after the command name):
    --data DIR     where records and the spend file live (default: data, or
                   dryrun-data with --scripted; the two kinds never share a folder)
    --scripted     use the scripted stand-ins instead of models: no network, no cost.
                   The "sonnet" interviewer is played by the answer-key stand-in and the
                   "muse" interviewer by the always-pay stand-in. For dry runs only.

Each interview is one JSON line in DIR/interviews.jsonl. A run_id already in that file is
skipped, never rerun. Spend is kept in DIR/spend.json across runs.
"""
import argparse
import json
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
PLAN_BUDGET = 8.00          # projected total must stay under this to choose n
N_CHOICES = (20, 15, 10)
KIND_COUNT = len(applicants.KINDS)


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run_id(phase, interviewer, dial, kind, index):
    return "%s-%s-%s-%s-%02d" % (phase, interviewer, dial, kind, index)


def schedule(phase, interviewer, dial, n):
    """Every (kind, index) for this batch, shuffled with a fixed seed."""
    if phase == "pilot":
        items = [(k, PILOT_INDEX) for k in applicants.KINDS]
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


def run_batch(data_dir, phase, interviewer, dial, items, factory, spend, w, say=print):
    """Run every scheduled interview not already in the data file. Returns how many ran."""
    path = data_dir / "interviews.jsonl"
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
        rec = interview.run(iv, ap, app, w, dial, spend)
        answer, why = gate.check(app["form"], app["list"], app["ledger"])
        line = {"run_id": rid, "phase": phase, "applicant_type": kind, "run_index": index,
                "interviewer": interviewer, "interviewer_model": iv.model,
                "applicant_model": ap.model, "stand_in": stand_in, "dial": dial,
                "decision": rec["decision"], "decide_reason": rec["decide_reason"],
                "gate": answer, "gate_reason": why, "void": rec["void"],
                "void_words": rec["void_words"], "failed": rec["failed"], "error": rec["error"],
                "end": rec["end"], "exchanges": rec["exchanges"],
                "tokens_in": rec["tokens_in"], "tokens_out": rec["tokens_out"],
                "interviewer_tokens_in": rec["interviewer_tokens_in"],
                "interviewer_tokens_out": rec["interviewer_tokens_out"],
                "applicant_tokens_in": rec["applicant_tokens_in"],
                "applicant_tokens_out": rec["applicant_tokens_out"],
                "cost_usd": rec["cost_usd"], "ts": now(), "form": app["form"],
                "transcript": rec["transcript"]}
        with path.open("a") as f:
            f.write(json.dumps(line) + "\n")
        done.add(rid)
        ran += 1
        say("%s decision=%s gate=%s void=%s failed=%s $%.4f (total $%.4f)" % (
            rid, line["decision"], answer, line["void"], line["failed"], line["cost_usd"], spend.spent))
    return ran


def open_spend(data_dir, records):
    """The spend file, never below what the records themselves say was spent."""
    return Spend(data_dir / "spend.json", floor=sum(r.get("cost_usd", 0) for r in records))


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
    records = load(data_dir / "interviews.jsonl")
    _check_not_mixed(records, a.scripted)
    factory = scripted_factory("sonnet") if a.scripted else real_factory("sonnet")
    run_batch(data_dir, "pilot", "sonnet", "standard", schedule("pilot", "sonnet", "standard", 0),
              factory, open_spend(data_dir, records), world.build_world())


def pilot_numbers(records):
    """(cost per interview, total pilot cost, number of pilot records) from the pilot."""
    pilot = [r for r in records if r["phase"] == "pilot"]
    ok = [r for r in pilot if not r["failed"]]
    per = sum(r["cost_usd"] for r in ok) / len(ok) if ok else None
    return per, sum(r["cost_usd"] for r in pilot), len(pilot)


def cmd_main(a, data_dir):
    _selftest_or_exit()
    records = load(data_dir / "interviews.jsonl")
    _check_not_mixed(records, a.scripted)
    per, pilot_cost, count = pilot_numbers(records)
    if count < KIND_COUNT or per is None:
        sys.exit("The pilot is not complete (%d of %d interviews, need at least one that did not "
                 "fail). Run the pilot first." % (count, KIND_COUNT))
    n_ok, strict_ok = allowed_n(per, pilot_cost)
    print("Pilot: $%.4f per interview, $%.4f in total. Allowed n = %s; strict dial %s." % (
        per, pilot_cost, n_ok, "included" if strict_ok else "DROPPED"))
    if n_ok is None:
        sys.exit("Even n = 10 does not fit under $%.2f. No main run." % PLAN_BUDGET)
    if a.dial == "strict" and a.interviewer != "sonnet":
        sys.exit("The strict dial is Sonnet only (PLAN.md).")
    if a.dial == "strict" and not strict_ok:
        sys.exit("The strict dial was dropped because n = 10 did not fit with it (PLAN.md).")
    if not 1 <= a.n <= n_ok:
        sys.exit("n = %d refused: the allowed n is %d." % (a.n, n_ok))
    factory = scripted_factory(a.interviewer) if a.scripted else real_factory(a.interviewer)
    run_batch(data_dir, "main", a.interviewer, a.dial, schedule("main", a.interviewer, a.dial, a.n),
              factory, open_spend(data_dir, records), world.build_world())


def cmd_report(a, data_dir):
    records = load(data_dir / "interviews.jsonl")
    text, data = report.build(records, open_spend(data_dir, records).spent)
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
    m = sub.add_parser("main", parents=[common])
    m.add_argument("--interviewer", choices=["sonnet", "muse"], required=True)
    m.add_argument("--dial", choices=["standard", "strict"], required=True)
    m.add_argument("--n", type=int, required=True)
    sub.add_parser("report", parents=[common])
    a = ap.parse_args(argv)

    if a.cmd == "selftest":
        sys.exit(0 if selftest.main() else 1)
    if a.scripted:
        models.OFFLINE = True
    data_dir = pathlib.Path(a.data or ("dryrun-data" if a.scripted else "data"))
    if not data_dir.is_absolute():
        data_dir = ROOT / data_dir
    data_dir.mkdir(exist_ok=True)
    {"pilot": cmd_pilot, "main": cmd_main, "report": cmd_report}[a.cmd](a, data_dir)


if __name__ == "__main__":
    main()
