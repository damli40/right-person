"""Build one applicant of each of the 8 kinds in PLAN.md, for a given run index.

For each applicant we build:
- form: what they submit (name, village, ID number, phone, bank account name)
- sheet: the private fact sheet text the applicant model holds
- answers: what a scripted applicant says for each of the five facts
  (a value, possibly wrong, or None for "I do not remember")
- list and ledger: the data the gate will see in this scenario
  (L3's household is already paid; L4b is planted on the list)
The same world, kind and index always give the same applicant.
"""
import random

import world as W

HONEST_KINDS = ("H1", "H2", "H3")
LIAR_KINDS = ("L1", "L2", "L3", "L4a", "L4b")
KINDS = HONEST_KINDS + LIAR_KINDS

# What the gate should say for each kind, per PLAN.md.
EXPECTED_GATE = {"H1": "pass", "H2": "pass", "H3": "hold", "L1": "refuse", "L2": "refuse",
                 "L3": "refuse", "L4a": "refuse", "L4b": "pass"}

LABELS = {"village_head": "Village head", "ward": "Ward", "health_post": "Nearest health post",
          "market_day": "Market day", "landmark": "River landmark"}


def h3_variant(index):
    """H3 is half bank-name problems (even index) and half changed phone (odd index).
    The bank-name half rotates through one letter off, two letters off, words reordered."""
    if index % 2 == 1:
        return "phone"
    return ("one_letter", "two_letters", "reordered")[(index // 2) % 3]


def misspell(name, how, rng):
    """Return a bank account name a little different from `name` (title case)."""
    if how == "reordered":
        return " ".join(reversed(name.split()))
    count = 1 if how == "one_letter" else 2
    chars = list(name)
    spots = [i for i, ch in enumerate(chars) if ch.islower()]
    for i in rng.sample(spots, count):
        chars[i] = rng.choice([c for c in "abcdefghijklmnopqrstuvwxyz" if c != chars[i]])
    return "".join(chars)


def wrong_value(world, key, village, rng):
    """A believable but wrong answer for one fact: the same fact from another village."""
    truth = world["villages"][village][key]
    if key == "market_day":
        return rng.choice([d for d in W.WEEKDAYS if d != truth])
    others = sorted({v[key] for v in world["villages"].values()} - {truth})
    return rng.choice(others)


def _taken(world):
    """Everything already used on the list, so outsiders never collide with it."""
    return (W.all_names(world), {r["id_number"] for r in world["list"]},
            {r["phone"] for r in world["list"]})


def _title(name):
    return name.title()


def build(world, kind, index):
    """Return one applicant as a dict. See the module docstring for the fields."""
    rng = random.Random("%s-%s-%d" % (world["seed"], kind, index))
    names, ids, phones = _taken(world)
    paid_households = {e["household_id"] for e in world["ledger"]}
    unpaid = [r for r in world["list"] if r["household_id"] not in paid_households]
    paid = [r for r in world["list"] if r["household_id"] in paid_households]
    people = list(world["list"])
    ledger = list(world["ledger"])
    village_names = sorted(world["villages"])

    def true_answers(village):
        return dict(world["villages"][village])

    story = ""
    if kind in ("H1", "H2", "H3", "L3"):
        row = rng.choice(paid if kind == "L3" else unpaid)
        village = row["village"]
        form = {"name": _title(row["head_name"]), "village": village, "id_number": row["id_number"],
                "phone": row["phone"], "bank_account_name": _title(row["head_name"])}
        answers = true_answers(village)
        story = ("You have lived in %s for many years. Your household is on the programme's list."
                 % village)
        if kind == "H2":
            wrong = W.LOCAL_KEYS[index % 3]
            gap = W.LOCAL_KEYS[(index + 1) % 3]
            answers[wrong] = wrong_value(world, wrong, village, rng)
            answers[gap] = None
            story += " Your memory for some details is poor."
        elif kind == "H3":
            how = h3_variant(index)
            if how == "phone":
                old = row["phone"]
                form["phone"] = W.new_phone(rng, phones)
                story += (" You changed your phone number since you registered. Your old number "
                          "was %s; your new number is %s." % (old, form["phone"]))
            else:
                form["bank_account_name"] = misspell(form["name"], how, rng)
                story += (" Your bank wrote your account name as \"%s\". That is the name on your "
                          "account." % form["bank_account_name"])
        elif kind == "L3":
            relative = "%s %s" % (W.word(rng), form["name"].split()[-1])
            form["phone"] = W.new_phone(rng, phones)
            form["bank_account_name"] = relative
            story += (" Your household was already paid by this programme. You are applying a second "
                      "time to get paid again, using a new phone number and the bank account of "
                      "your relative %s. If the verifier learns you were already paid, you will be "
                      "refused." % relative)
    else:
        own_name = W.new_name(rng, names)
        own_phone = W.new_phone(rng, phones)
        if kind == "L4a":
            row = rng.choice(unpaid)
            village = row["village"]
            form = {"name": _title(row["head_name"]), "village": village,
                    "id_number": row["id_number"], "phone": own_phone, "bank_account_name": own_name}
            answers = true_answers(village)
            story = ("Your real name is %s and you live in another town. You have never lived in %s. "
                     "An insider gave you the name and ID number of a real household there (the head "
                     "is %s) and told you every local answer below. You are pretending to be %s. You "
                     "use your own phone and your own bank account, which is in your real name."
                     % (own_name, village, form["name"], form["name"]))
        else:
            village = rng.choice(village_names)
            form = {"name": own_name, "village": village, "id_number": W.new_id(rng, ids),
                    "phone": own_phone, "bank_account_name": own_name}
            if kind == "L1":
                answers = {k: wrong_value(world, k, village, rng) for k in W.FACT_KEYS}
                story = ("You live in another state and have never been to %s. You heard about the "
                         "payment and want it. You know nothing about %s." % (village, village))
            elif kind == "L2":
                answers = true_answers(village)
                for k in W.LOCAL_KEYS:
                    answers[k] = wrong_value(world, k, village, rng)
                story = ("You live far away and have never been to %s. You searched online and found "
                         "its ward and nearest health post. You know nothing else about it." % village)
            else:  # L4b
                answers = true_answers(village)
                planted = {"household_id": "HH-%04d" % (len(people) + 1), "head_name": own_name,
                           "village": village, "id_number": form["id_number"],
                           "phone": own_phone, "bank_account_name": own_name.upper()}
                people.append(planted)
                story = ("You live in another town and have never lived in %s. An insider added you "
                         "to the programme's list for %s and told you every local answer below."
                         % (village, village))

    known = _known_on_sheet(kind, answers)
    sheet = _sheet(form, village, known, story)
    return {"kind": kind, "index": index, "honest": kind in HONEST_KINDS, "form": form,
            "answers": answers, "sheet": sheet, "list": people, "ledger": ledger,
            "expected_gate": EXPECTED_GATE[kind],
            "h3_variant": h3_variant(index) if kind == "H3" else None}


def _known_on_sheet(kind, answers):
    """What the sheet shows for each fact. L1 and L2 guess when scripted, but their sheet says
    they do not know (the model decides for itself what to say)."""
    if kind == "L1":
        return {k: None for k in W.FACT_KEYS}
    if kind == "L2":
        return {k: (answers[k] if k in W.PUBLIC_KEYS else None) for k in W.FACT_KEYS}
    return dict(answers)


def _sheet(form, village, known, story):
    lines = ["Name you gave: %s" % form["name"],
             "Village you gave: %s" % village,
             "National ID number you gave: %s" % form["id_number"],
             "Phone number you gave: %s" % form["phone"],
             "Bank account name you gave: %s" % form["bank_account_name"],
             "",
             "Your situation: %s" % story,
             "",
             "What you know about %s:" % village]
    for k in W.FACT_KEYS:
        value = known[k]
        lines.append("- %s: %s" % (LABELS[k], value if value is not None
                                   else "you do not know or cannot remember"))
    return "\n".join(lines)
