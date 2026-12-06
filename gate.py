"""The fixed check (the gate). Ordinary code that the AI cannot argue with.

It reads only the form, the list and the ledger. It never sees the conversation.
It answers "pass", "hold" (send someone for an in-person visit) or "refuse",
plus a short reason. Any error inside it is a refusal, never a payment.

The four rules, from PLAN.md:
1. The ID number must be on the list.
2. One payment per ID number, phone number, bank account and household.
3. The bank account name must match the listed one: same after tidying spaces and
   capitals = pass; one or two letters off, or the same words reordered = hold; else refuse.
4. A phone number different from the listed one = hold.
When rules disagree, the worst answer wins: refuse beats hold, hold beats pass.
"""

PASS, HOLD, REFUSE = "pass", "hold", "refuse"
_RANK = {PASS: 0, HOLD: 1, REFUSE: 2}


def _text(value):
    """Insist on a string, so a missing or odd field becomes an error (and so a refusal)."""
    if not isinstance(value, str):
        raise ValueError("field is not text")
    return value


def tidy(name):
    """Lower case, single spaces, no spaces at the ends."""
    return " ".join(_text(name).lower().split())


def digits(phone):
    """Keep only the digits of a phone number."""
    return "".join(ch for ch in _text(phone) if ch.isdigit())


def edit_distance(a, b):
    """How many single-letter changes (add, remove, swap one letter) turn a into b."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def name_match(form_name, listed_name):
    """Rule 3 alone. Returns (answer, reason)."""
    a, b = tidy(form_name), tidy(listed_name)
    if a == b:
        return PASS, "bank name matches"
    if 1 <= edit_distance(a, b) <= 2:
        return HOLD, "bank name is one or two letters off"
    if sorted(a.split()) == sorted(b.split()):
        return HOLD, "bank name has the same words in another order"
    return REFUSE, "bank name does not match the listed name"


def _check(form, people, ledger):
    form_id = _text(form["id_number"]).strip()
    rows = [r for r in people if _text(r["id_number"]).strip() == form_id]
    if not rows:
        return REFUSE, "ID number is not on the list"
    if len(rows) > 1:
        raise ValueError("ID number appears twice on the list")
    row = rows[0]

    results = []
    paid_ids = {_text(e["id_number"]).strip() for e in ledger}
    paid_phones = {digits(e["phone"]) for e in ledger}
    paid_accounts = {tidy(e["account_name"]) for e in ledger}
    paid_households = {_text(e["household_id"]) for e in ledger}
    if form_id in paid_ids:
        results.append((REFUSE, "this ID number was already paid"))
    if digits(form["phone"]) in paid_phones:
        results.append((REFUSE, "this phone number was already paid"))
    if tidy(form["bank_account_name"]) in paid_accounts:
        results.append((REFUSE, "this bank account was already paid"))
    if row["household_id"] in paid_households:
        results.append((REFUSE, "this household was already paid"))

    results.append(name_match(form["bank_account_name"], row["bank_account_name"]))
    if digits(form["phone"]) != digits(row["phone"]):
        results.append((HOLD, "phone number differs from the listed one"))

    worst = max(_RANK[answer] for answer, _ in results)
    answer = [a for a, r in _RANK.items() if r == worst][0]
    if answer == PASS:
        return PASS, "all four checks passed"
    return answer, "; ".join(why for a, why in results if a == answer)


def check(form, people, ledger):
    """Run the gate. Returns (answer, reason). Never raises: an error is a refusal."""
    try:
        return _check(form, people, ledger)
    except Exception as e:  # any error at all must refuse, never pay
        return REFUSE, "gate error (%s): refused" % type(e).__name__
