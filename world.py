"""Build the invented district: wards, villages, the list of households, and the ledger.

The same seed always gives the same world. Every name is built from made-up syllables
(lots of v, x, q and z), so no real place or real person is named.
"""
import random

SEED = 2026
SYLLABLES = ["vex", "qua", "zor", "lix", "mev", "tuv", "rax", "quo", "zel", "vir",
             "xan", "pel", "dov", "yuz", "fen", "kyr", "jux", "wob", "zif", "nox"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
FEATURES = ["stone bridge", "old ferry", "fig tree", "fishing jetty", "broken dam",
            "sand bank", "rope bridge", "twin rocks"]

# The five facts every village has. Public ones are assumed findable online.
FACT_KEYS = ("ward", "health_post", "village_head", "market_day", "landmark")
PUBLIC_KEYS = ("ward", "health_post")
LOCAL_KEYS = ("village_head", "market_day", "landmark")

N_WARDS = 6
VILLAGES_PER_WARD = 4
HOUSEHOLDS_PER_VILLAGE = 10
N_PAID = 48  # households already paid before the test starts (20% of 240)


def word(rng, syllables=2):
    """One made-up word, like 'Zorlix'."""
    return "".join(rng.choice(SYLLABLES) for _ in range(syllables)).capitalize()


def new_name(rng, taken):
    """A new person name ('First Last') not already in `taken`. Adds it to `taken`."""
    while True:
        first, last = word(rng), word(rng)
        name = "%s %s" % (first, last)
        if first != last and name not in taken:
            taken.add(name)
            return name


def new_id(rng, taken):
    """A new 11-digit national ID number not already in `taken`."""
    while True:
        value = str(rng.randrange(10**10, 10**11))
        if value not in taken:
            taken.add(value)
            return value


def new_phone(rng, taken):
    """A new phone number (080 plus 8 digits) not already in `taken`."""
    while True:
        value = "080%08d" % rng.randrange(10**8)
        if value not in taken:
            taken.add(value)
            return value


def _unique_word(rng, taken, syllables):
    while True:
        w = word(rng, syllables)
        if w not in taken:
            taken.add(w)
            return w


def build_world(seed=SEED):
    """Return the whole district as plain dicts and lists."""
    rng = random.Random(seed)
    words, names, ids, phones, landmarks = set(), set(), set(), set(), set()
    wards = [_unique_word(rng, words, 3) for _ in range(N_WARDS)]
    rivers = [_unique_word(rng, words, 2) for _ in range(N_WARDS)]
    posts = {w: ["%s Health Post" % _unique_word(rng, words, 2) for _ in range(2)] for w in wards}

    villages = {}
    for ward in wards:
        for _ in range(VILLAGES_PER_WARD):
            name = _unique_word(rng, words, 2)
            while True:
                landmark = "the %s on the %s river" % (rng.choice(FEATURES), rng.choice(rivers))
                if landmark not in landmarks:
                    landmarks.add(landmark)
                    break
            villages[name] = {"ward": ward, "health_post": rng.choice(posts[ward]),
                              "village_head": new_name(rng, names),
                              "market_day": rng.choice(WEEKDAYS), "landmark": landmark}

    rows = []
    for village in villages:
        for _ in range(HOUSEHOLDS_PER_VILLAGE):
            head = new_name(rng, names)
            rows.append({"household_id": "HH-%04d" % (len(rows) + 1), "head_name": head,
                         "village": village, "id_number": new_id(rng, ids),
                         "phone": new_phone(rng, phones), "bank_account_name": head.upper()})

    ledger = [ledger_entry(r) for r in rng.sample(rows, N_PAID)]
    return {"seed": seed, "wards": wards, "health_posts": posts, "villages": villages,
            "list": rows, "ledger": ledger}


def ledger_entry(row):
    """What the ledger records when a listed household is paid."""
    return {"household_id": row["household_id"], "id_number": row["id_number"],
            "phone": row["phone"], "account_name": row["bank_account_name"]}


def all_names(world):
    """Every person name used in the world (heads of villages and households)."""
    out = {v["village_head"] for v in world["villages"].values()}
    out.update(r["head_name"] for r in world["list"])
    return out
