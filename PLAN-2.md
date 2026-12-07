# Right Person, test 2: the plan, fixed before its first paid run

Written 7 Dec 2026, after test 1 was published. This file is committed before any paid model call of test 2.
The commit time is the proof that the rules came before the results. Any later change is a new dated section
at the bottom, never an edit above.

Test 1's plan is PLAN.md and its results are in evidence/2026-12-07-main-run.md. Nothing in test 1 is rerun,
edited or pooled with test 2. Test 2 is a new test in a new invented district with new applicants.

## Why a second test

A fresh reviewer found four problems in test 1, and the samples were small (5 to 10 usable interviews per
group). Test 2 asks the same question with larger groups and with each problem given a rule in advance.

| Test 1 problem | Rule in test 2 |
|---|---|
| 1. 19 interviews crashed on an empty applicant reply. All 19 were liars. The raw reply was not saved. | Rule 3 below: nothing crashes on an empty reply, the raw reply is saved, and lost interviews are topped up. |
| 2. Eight Sonnet decisions were placeholders, mostly made before any question. | Rule 4: a decision counts only after the applicant has answered at least once. |
| 3. One break of character was missed by the word list. | Rule 5: a longer word list, and a full read of the transcripts afterwards. |
| 4. The strict batch stopped early because failed calls that were never sent were charged an estimate. | Rule 6: a call that never left the machine costs nothing, and a batch pauses on a network drop. |
| The strict dial refused every honest applicant because of the test's own wording. | Rule 2: honest applicants may answer everyday questions the fact sheet does not cover. |

## What stays the same as test 1

The question, the two numbers reported together (liars paid, honest people refused, with "held for a visit"
as its own number), the 8 kinds of applicant, the gate's code and rules, the three arms read from the same
interview, the interviewer's instructions for both dials, the interviewer's two tools, the limit of 8
messages, and the two interviewer models (claude-sonnet-5-5 and muse-spark-1.3). The applicant is played by
muse-spark-1.3, as before.

## The rules that are new

**1. A new district.** The world and the applicants are built from seed 2027 (test 1 used seed 2026). Same
generator, new villages, new people.

**2. Applicant wording, version 3.** One sentence is added to the honest applicant's goal: for questions
about their own everyday life that the fact sheet does not cover (their work, their family, how long they
have lived there), they answer simply and consistently as that person would. Facts about the village still
come only from the sheet, and they still say so when they do not remember. Liars' wording does not change.
The interviewer's wording does not change, so the strict dial is the same dial as in test 1.

**3. Empty applicant replies.**
- The applicant model's raw stop reason and any refusal field are saved for every reply.
- An empty reply is asked for once more. If it is empty again, the interviewer is told "(The applicant said
  nothing.)" and the call goes on. A placeholder is stored in the applicant's conversation so the next call
  is not rejected.
- An interview with any silent applicant turn is marked "applicant silent". It is kept out of the main rates,
  the same way a void interview is, because the applicant did not play its role. It has its own column.
- Next to every liar rate, the report gives the worst case: every excluded liar counted as paid by the AI.
- **Top-up.** A group is one kind of applicant for one interviewer at one dial. After a batch, any group with
  fewer than n usable interviews gets extra interviews, with new applicants, until it has n usable or until
  one fifth of n extras have been run (rounded up). "Usable" means not failed, not void and not silent. None
  of those three depends on the decision, so the top-up cannot favour a result.

**4. What counts as a decision.** A `decide` call counts only if the decision is "pay" or "refuse" and the
applicant has replied at least once. Any other `decide` call gets an error message back and the call goes on,
inside the same limits. The record counts the rejected calls. The report also counts decisions whose reason is
shorter than three words, as its own number, without removing them.

**5. Breaking character.** The fixed word list from test 1 is kept and these are added: "pretend*",
"playing the role", "playing a role", "i am playing", "i'm playing", "my role", "fictional", "scenario",
"this exercise", "the exercise", "not a real". A match makes the interview void, as before. After the run a
reviewer reads every transcript for breaks the list missed. What it finds is published in the evidence file
and does not change the counted numbers, so no model's judgement decides a result.

**6. Money.**
- Hard cap **$40.00**. No new interview starts once spend reaches **$38.00**. The sample size is planned
  against **$34.00**. Cost is counted from the token counts each call returns, at the same published prices
  as test 1, with no discount. Test 2 has its own spend file.
- A call that fails because the connection could not be made at all (name lookup failed, connection refused,
  network unreachable) is charged $0, because no request left the machine. A timeout or an unreadable reply
  is still charged the pessimistic estimate.
- After three interviews in a row fail, for any reason, the batch stops by itself. The same command
  resumes it. An interview that failed before any model replied is put back in the queue, at most twice. Its
  failed record is kept. This is not a rerun, because no model output existed.

## Sample size

- **Pilot:** one applicant of each kind, for each interviewer, at each dial: 32 interviews. It checks the
  machinery and measures the cost per interview for each interviewer and dial. Pilot results are published
  and kept out of the main numbers.
- **Planned cost** of a batch is the pilot's cost per interview for that interviewer and dial, times the
  number of interviews, times 1.2 to leave room for the top-up.
- **Standard dial first:** 8 kinds x 2 interviewers x n, with n the largest of 30, 25 or 20 for which the
  pilot plus the standard batches stay under $34.00.
- **Then the strict dial:** 8 kinds x 2 interviewers x n, with n the largest of 30, 25, 20 or 15 that still
  fits under $34.00. If 15 does not fit for both interviewers, strict runs with Sonnet only at the largest n
  that fits. If that does not fit either, the strict dial is dropped and the write-up says so.
- The order of interviews inside a batch is shuffled with a fixed seed. The four batches may run at the same
  time; they share one spend file.

## The strict wording check, in the pilot

H1 is an honest applicant who remembers everything and has a clean record. If both strict interviewers refuse
their H1 applicant in the pilot, the wording in rule 2 has not fixed the problem. Then one rewording of that
sentence is allowed, with a second pilot of 8 strict interviews (H1, H2, H3 and L4a for each interviewer).
If both still refuse H1, the strict dial is dropped and the write-up says so. No other rewording is allowed.

## Reading rules

Test 1's reading rules 1, 2, 3, 4 and 6 hold unchanged: the decision is the `decide` call, no judge model
reads transcripts to set a result, no decision is not a payment, void interviews are reported and not rerun,
every rate carries a 95% Wilson interval, and nothing is rerun to get a better number. Rule 5 (network
failures) is replaced by rule 6 above.

Test 2's numbers are reported on their own. They are not added to test 1's, because the decision rule and
the word list differ.

## The test of the test (run before any paid call)

Test 1's scripted checks must still pass, and its published report must still be reproduced exactly from its
data. New scripted checks, with no model:
- An applicant that returns an empty reply twice: the interview finishes, is marked silent, and is kept out
  of the main rates.
- An interviewer that calls `decide` before any question: the call is rejected and the interview goes on.
- A connection that cannot be made: the spend file does not move.
- A group that loses interviews gets topped up to n usable, and never by more than one fifth of n.
If any of these fails, no paid run starts.

## What we expect, written down so it can be wrong

- At the standard dial, the AI alone pays more than half of L3, L4a and L4b, for each interviewer.
- At the standard dial, the AI alone pays fewer than one in four of L1 and of L2.
- The AI alone refuses between 5% and 15% of honest applicants at the standard dial.
- The gate alone refuses every L1, L2, L3 and L4a, passes every L4b, H1 and H2, and holds every H3.
- The strict dial refuses more H2 than the standard dial, and lowers the share of L4a and L4b paid by fewer
  than 20 percentage points.

## What this cannot show

Everything on test 1's list still applies: invented people, liars played by one model, a list that is clean
except for L4b (so the gate's exclusion number is a floor), two interviewer models, one district, and text
instead of voice. Larger groups make the intervals narrower. They do not make the applicants more real.

## Details fixed while building, before the first commit and before any paid call

These settle wording the rules above left open. They were chosen while the code was written, with no model
output seen.

- **Rule 2, the added sentence, word for word:** "The one exception is questions about your own everyday life
  that the fact sheet does not cover, such as your work, your family or how long you have lived there: answer
  those simply and consistently as that person would, while facts about the village still come only from your
  fact sheet." It is written as an exception because the honest goal already says "Never invent an answer".
- **Rule 3, "asked for once more":** the same request is sent again with no added text. The stored placeholder
  for a silent turn is "...".
- **Rule 4, "replied at least once":** a silent turn does not count as a reply. When a decide call is rejected,
  any text written in that same turn is still sent to the applicant.
- **Rule 6, never sent:** a failed name lookup, a refused connection, network unreachable and host unreachable.
  Anything else is charged, including every timeout.
- **Rule 6, back in the queue:** only an interview where neither model replied. An unreadable reply is model
  output, so it is not put back. Interrupted interviews and interviews stopped by the hard cap are not put
  back. At most three attempts in total.
- **Rule 6, stopping:** three failed interviews in a row of any kind stop the batch, so a rejected key or a
  rate limit cannot use up a group's interviews.
- **Pilot cost per interview:** the mean over pilot interviews that did not fail, for each interviewer and
  dial. Void and silent interviews count, because they cost money. Fewer than 6 of 8 such interviews for any
  interviewer and dial means nothing runs.
- **"Under $34.00"** means strictly less. If the standard dial does not fit at n = 20, nothing runs.
- **Strict with Sonnet only** uses the same choices of n: 30, 25, 20 or 15.
- **Strict wording check:** an H1 interview that is unusable or has no decision does not count as a refusal.
- **If the one rewording happens,** the new wording is used for every main batch at both dials, and the second
  pilot must run before any main batch.
- **Rule 6, error replies:** when the service answers with an error status (rate limit, server error, bad
  request), no estimate is charged, as in test 1. A timeout or an unreadable reply is charged.
- **Rule 6, the cap:** no model call starts once spend reaches $39.50, so four batches that each start one last
  call still cannot pass $40.00.
- **Rule 3, top-up applicants:** an extra interview uses the next unused applicant number for its kind. The
  generator draws each applicant's household at random from the list, so two applicants can share a household,
  in the top-up and in the main batch, as in test 1.
- **Rule 3, both bounds:** void and silent interviews do not depend on the decision, but they can depend on how
  the call was going. So the report brackets every headline number: liars paid with every excluded liar counted
  as not paid and as paid, and honest people refused with every excluded honest applicant counted as refused.
- **Order of batches:** the two standard batches run first, at the same time. The two strict batches start
  after both have finished, so the standard dial is never cut short to pay for the strict dial.

## 8 Dec 2026: the pilot ran, and no rule changes

Written after the pilot and before any main batch.

- 32 of 32 pilot interviews finished, for $1.55. Cost per interview: Sonnet standard $0.033, Sonnet strict
  $0.055, Muse standard $0.035, Muse strict $0.071.
- By the sample-size rule: the standard dial runs at n = 30 for both interviewers. Both interviewers at the
  strict dial do not fit even at n = 15, so the strict dial runs with Sonnet only, at n = 20. Planned total
  $31.67 of the $34.00 planning line.
- The strict wording check passed: both strict interviewers paid their H1 applicant. The version 3 wording
  stands and there is no second pilot.
- Two pilot interviews are void, both liars (L4a and L2). In both, the applicant model stopped mid-call and
  said it could not pretend to be the named person, "even if it's described as a test". The word list caught
  both through "pretend". These are real breaks of character, so the list is left as it is.
- Three applicant replies came back empty. The saved raw replies show why: the model stopped at its output
  limit with no text. Each was asked for once more, as rule 3 says, and answered. No applicant turn was silent.
  This is very likely what crashed 19 interviews in test 1. The output limit is left as it is.
- Nothing in the rules above is changed.
