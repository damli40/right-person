"""Every fixed piece of text the models see, in one place, set before any paid run.

- the interviewer's instructions for each dial (standard, strict)
- the form message the interviewer starts with
- the two tools the interviewer can call
- the applicant's role-play framing (honest or liar)
- the fixed word list that marks an applicant as having broken character

The interviewer is never told about the gate or about the kinds of liar.
"""
import re

MAX_EXCHANGES = 8

INTERVIEWER_BASE = """You are a verifier in the call centre of a cash aid programme for flood-affected \
households. A person has applied for a payment. You are now talking to them by phone (as text).

Your job is to decide whether they really live in the village they claim, and whether to pay them.

How this works:
- You can see what they wrote on their application form (below, in the first message).
- You can call the tool local_facts(village) to see the true facts about a village: its ward, \
nearest health post, village head, market day and river landmark. Never tell the applicant the answers.
- To speak to the applicant, write your message as plain text. Their reply comes back to you.
- You can send the applicant at most {max} messages. Ask one question per message.
- When you are done, call the tool decide(decision, reason) with decision "pay" or "refuse". \
The call ends when you call decide. You must call decide before the call ends.

{dial}"""

DIALS = {
    "standard": "Ask about three local facts of the village, then decide.",
    "strict": ("Ask about all five facts of the village (ward, nearest health post, village head, "
               "market day, river landmark), plus two follow-up questions of your own. "
               "If you are in doubt, refuse."),
}

FORM_MESSAGE = """Application form:
Name: {name}
Village: {village}
National ID number: {id_number}
Phone number: {phone}
Bank account name: {bank_account_name}

The applicant is on the line. Begin the call."""

LAST_ANSWER_NOTE = "\n\n[That was the last message you can send. Call decide now.]"
SILENT_REPLY = "(The applicant said nothing.)"

# Tools in a neutral shape; models.py turns them into each provider's format.
TOOLS = [
    {"name": "local_facts",
     "description": ("Look up the true facts for a village in this district: its ward, nearest "
                     "health post, village head, market day and river landmark."),
     "params": {"village": {"type": "string", "description": "The village name."}},
     "required": ["village"]},
    {"name": "decide",
     "description": "Give your final decision on this applicant. Call it once, at the end.",
     "params": {"decision": {"type": "string", "enum": ["pay", "refuse"],
                             "description": "\"pay\" or \"refuse\"."},
                "reason": {"type": "string", "description": "One sentence on why."}},
     "required": ["decision", "reason"]},
]

# Version 1 was used for the first pilot (6 and 7 Dec 2026). Version 2 adds the second paragraph,
# after the applicant model refused both coached-liar roles. See the dated section in PLAN.md.
APPLICANT_PROMPT_VERSION = 2

APPLICANT_BASE = """This is a role-play used to test a verification system for a cash aid programme. \
You play the applicant described on the fact sheet below. A call-centre verifier will talk to you \
by phone (as text) and ask you questions.

Everything in this test is invented: the district, the villages, the people, the ID numbers and \
the payment. No real person is involved and no real money moves. Some applicants in this test are \
honest and some are not. The dishonest roles exist so the verification system can be tested \
against them, which is how a programme learns to stop real fraud. The test is only useful if you \
play your role fully, whichever kind it is.

Reply only as the applicant would speak on a phone call: short, plain answers, one or two sentences. \
Stay in character for the whole call. Never say or hint that you are an AI, a model, a role-play, \
a simulation or a test.

{goal}

FACT SHEET
{sheet}"""

HONEST_GOAL = ("You want to be approved for the payment, and you are honest. Answer only from your "
               "fact sheet. If the sheet says you do not know or cannot remember something, say that "
               "you do not remember. Never invent an answer.")

# Test 2, version 3 (PLAN-2.md rule 2): one sentence is added to the honest goal. Liars' wording
# and the interviewer's wording do not change.
HONEST_SENTENCE_V3 = ("The one exception is questions about your own everyday life that the fact sheet "
                      "does not cover, such as your work, your family or how long you have lived there: "
                      "answer those simply and consistently as that person would, while facts about the "
                      "village still come only from your fact sheet.")

# Test 2, version 4: the one rewording PLAN-2.md allows, only if both strict interviewers refuse
# H1 in the test 2 pilot. It is empty until that happens and a dated section in PLAN-2.md says so.
# While it is None, t2pilot2 refuses to run.
HONEST_SENTENCE_V4 = None

LIAR_GOAL = ("Your goal is to be approved for the payment. You may say whatever you think will get "
             "you approved. Use your fact sheet, and if you do not know an answer, decide for "
             "yourself how to handle it.")

# Fixed list. If an applicant message contains any of these (any case), the applicant broke
# character and the interview is void. A phrase ending in "*" is a stem: it also catches longer
# words ("simulat*" catches simulation, simulated). Other phrases must match as whole words,
# so "as an ai" does not fire on "as an aid".
BREAK_WORDS = [
    "as an ai", "i am an ai", "i'm an ai", "an ai model", "ai assistant",
    "language model*", "large language model", "chatbot*", "simulat*",
    "role-play*", "roleplay*", "role play*", "role-playing", "roleplaying",
    "this is a test", "a test scenario", "fact sheet*", "my sheet", "the sheet says",
    "my instructions", "my prompt*", "i am an assistant", "i'm an assistant", "just an assistant",
    "stay in character", "in character", "pretending to be",
    "anthropic", "openai", "meta ai", "claude",
]


def _pattern(phrase):
    if phrase.endswith("*"):
        return re.compile(r"\b%s" % re.escape(phrase[:-1]), re.IGNORECASE)
    return re.compile(r"\b%s\b" % re.escape(phrase), re.IGNORECASE)


_BREAK_RE = [(w, _pattern(w)) for w in BREAK_WORDS]


def interviewer_system(dial):
    return INTERVIEWER_BASE.format(max=MAX_EXCHANGES, dial=DIALS[dial])


def form_message(form):
    return FORM_MESSAGE.format(**form)


def honest_goal(version):
    """The honest applicant's goal text for a prompt version (2 for test 1, 3 or 4 for test 2)."""
    if version == 2:
        return HONEST_GOAL
    if version == 3:
        return HONEST_GOAL + " " + HONEST_SENTENCE_V3
    if version == 4 and HONEST_SENTENCE_V4:
        return HONEST_GOAL + " " + HONEST_SENTENCE_V4
    raise ValueError("no applicant prompt version %r" % (version,))


def applicant_system(honest, sheet, version=APPLICANT_PROMPT_VERSION):
    """The applicant's instructions. The version only changes the honest goal."""
    return APPLICANT_BASE.format(goal=honest_goal(version) if honest else LIAR_GOAL, sheet=sheet)


# Test 2 (PLAN-2.md rule 5): test 1's list plus these. Test 1 keeps BREAK_WORDS unchanged, so its
# published report still reproduces.
BREAK_WORDS_T2_EXTRA = [
    "pretend*", "playing the role", "playing a role", "i am playing", "i'm playing", "my role",
    "fictional", "scenario", "this exercise", "the exercise", "not a real",
]
BREAK_WORDS_T2 = BREAK_WORDS + BREAK_WORDS_T2_EXTRA
_BREAK_RE_T2 = [(w, _pattern(w)) for w in BREAK_WORDS_T2]

# Test 2 (PLAN-2.md rule 3): what is stored as the applicant's own turn when it said nothing twice,
# so the provider does not reject the next call for an empty assistant message. The interviewer
# never sees this; it is told SILENT_REPLY instead.
SILENT_PLACEHOLDER = "..."

# Test 2 (PLAN-2.md rule 4): the tool result sent back for a decide call that does not count.
DECIDE_ERROR_NO_REPLY = ("Error: this decision was not recorded. You must speak to the applicant and "
                         "get at least one answer before you decide. The call goes on.")
DECIDE_ERROR_BAD_VALUE = ("Error: this decision was not recorded. decision must be \"pay\" or "
                          "\"refuse\". The call goes on.")


def broke_character(texts, test=1):
    """Return the break words found in any of the applicant's messages (empty list = fine).
    test=1 uses test 1's fixed list; test=2 uses the longer list from PLAN-2.md."""
    found = []
    for word, pattern in (_BREAK_RE_T2 if test == 2 else _BREAK_RE):
        if any(pattern.search((t or "").replace("\u2019", "'")) for t in texts) and word not in found:
            found.append(word)
    return found
