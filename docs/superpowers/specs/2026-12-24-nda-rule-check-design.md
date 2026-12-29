# NDA reviews check every playbook rule

Date: 2026-12-24 · Status: **not built**. Approved 2026-12-29 with today's review plus the pane fix as the fallback; the trial before building missed a mark the same day ([decision](../../decisions/2026-12-29-nda-rule-check-stopped.md)), so the fallback stays

## Why

An NDA review asks qwen3.6 one large question: read the playbook, read the contract, write seven tables. It skips rules. On public NDAs scored blind against answer keys written beforehand, it found about 6 of 10 expected problems.

We tested a second way: first ask about each playbook rule on its own, then let the normal review judge the answers. On two public NDAs that no model had seen, one under California law and one under Swiss law, five runs each:

| | Today | Today + pane fix | With the rule check |
|---|---|---|---|
| Expected problems found | 28 of 45 | 32 of 45 | 45 of 45 |
| Serious problems rated Red | 9 of 20 | 12 of 20 | 20 of 20 |
| Ordinary US state law wrongly Red | 2 of 5 | 2 of 5 | 0 of 5 |
| Other wrong or debatable Reds, 10 reviews | 2 | 3 | 20 |
| Median time | about 1.5 min | same | about 3.5 min |

Limits of that test: two NDAs, and one person's keys and scoring (Claude's). Found later: the quick checks repeat their answers within a day, so the ten reviews with the rule check hold only about three separate sets of them. On four NDAs used for tuning, one review each, all 11 serious problems were found but only 6 were rated Red.

## Goals

1. An NDA review checks every rule in the playbook table and the NDA skill.
2. About one extra Red per review instead of two.
3. The attorney is told when some rules were not checked.
4. One switch turns it off, and the review is then exactly today's.

**Not in scope:** MSA, SOW and BAA reviews (each needs its own list of checks and its own test), chat, a new model, the seven-table format.

**What would make it a failure:** attorneys stop trusting Red, or Word gives up before the answer arrives.

## If it fails: today's review plus the pane fix

The owner's condition for trying this (2026-12-29). The pane fix (`fix/pane-lost-findings`) is separate work, and it is merged first. So the fallback is on `main` before any code for the rule check exists, and it stays there whatever happens next.

| When it fails | What we do |
|---|---|
| Word doesn't wait six minutes | Nothing is built. The owner decides whether approach C is worth a new design. |
| The wording trial misses a limit twice | Nothing is built. The numbers go into a decision note. |
| The finished version misses a limit | The owner decides: fix it, merge it switched off, or drop the branch. |
| It causes trouble in the pilot | `REVIEW_RULE_CHECK=false` in the VM's `.env`, then recreate the backend container. No new build. |

## Approaches

- **A. Every NDA review, automatically (chosen).** Nothing to learn, and every NDA gets the better review. Costs two more minutes each time.
- **B. A separate "Thorough review" button.** The quick review stays the default, but it doesn't say what it missed, so nobody would know when to press the button.
- **C. Show today's review first, add the extra findings later.** The best wait, but it needs background jobs, and the second answer can contradict the first while the attorney is already working.

qwen4 found 45 of 45 on two other NDAs without any of this, but we don't know whether it runs on Spark. If it does one day, this check may become unnecessary. So it stays in one module behind one switch.

## How it works

1. **Quick checks.** For an NDA with document text, `contract_review` calls the new `skills/contract_review/rule_check.py`. It sends 14 short questions, one at a time, without thinking, at temperature 0: one per playbook row (11), permitted use, compelled disclosure, and blank fields. The questions are built from the generated playbook files at run time, so all legal content stays the legal team's.
2. **Checks by code.** Code asks again for points left unanswered, checks that quotes are really in the contract, and merges repeats. Each candidate is labelled "Red if real" (found under a playbook red flag), "Yellow at most", or "Missing Context".
3. **The normal review.** The candidates go in as one extra system message, just before the user message. The review judges each one and writes the same seven tables with the same settings as today.

The mapping from playbook rows to skill headings lives in `rule_check.py`. A test fails when the legal team adds, removes or renames a rule, so a new playbook version cannot silently skip one.

## Fewer extra Reds

Where the 20 extra Reds came from:

| Extra Red | Count | What we do |
|---|---|---|
| "Not to use it to compete" read as a non-compete | 5 | Ours: tell the check that a limit on using the confidential information is confidentiality, not a separate covenant |
| Party not named, although the name is only blank | 3 | Ours: when "Trinetix" is not in the text, code skips the question about party roles and passes on "roles not confirmed yet" as Missing Context, which is the skill's own rule |
| Missing trade-secret protection reported twice | 2 | Ours: one missing protection is one finding, in the clause where the fix belongs |
| No use for internal training or examples | 5 | Question 1 for Legal |
| Definition doesn't mention derived materials | 3 | Question 2 for Legal |
| Purpose too narrow | 2 | Question 3 for Legal |

One more fault of ours: when an answer skips its quote column, "unrestricted use: No" was read as a problem. Such an answer will count as unanswered and be asked again. If the last try still has no quote, the problem is passed on marked as having none.

**Questions for Legal.** Until they answer, the playbook's literal words stand, so those findings stay Red.
1. The NDA allows use only "to evaluate internally" whether to do business. Is that a "total ban on internal training where needed" (Red), or nothing to report until the business needs it?
2. The definition doesn't mention materials derived from the information. Is that Red on its own?
3. The playbook accepts a narrow purpose "if tied to a specific deal", and calls it Red when it "blocks due diligence, affiliates, advisors". Which applies to an NDA for evaluating one deal?
4. Please confirm: a ban on using the confidential information to compete is not a non-compete.

## When something goes wrong

- **A check fails, or time runs out.** The quick checks get 240 seconds in total (they took 104–174 in 55 test runs). Whatever is finished is used, and the review always runs.
- **The attorney is told.** An amber line on the Findings tab: "3 of 14 rule checks did not finish, so this review may miss problems." The turn records a new degradation code, `rule_check_incomplete`. The value is reset at the start of every turn, so an old warning can't reappear.
- **The longer wait.** Pilot reviews have taken 110 seconds at most, and the slowest test review took almost five minutes. Neither the pane nor Caddy sets a time limit of its own, but Word's built-in browser might. So the first step, before anything else is built, is a test in Word on the Mac: the owner presses Review against a stand-in backend that answers after six minutes. Its answer is a saved review that also shows the pane fix, so one press tests both. Windows can only be checked in the pilot; the switch is the way back.
- **Spark is shared.** Fourteen more calls mean more chances that the compliance bot makes the model reload (about 5 seconds each time), and that bot may wait longer.

## What changes

- **Backend:** `rule_check.py` (new), `contract_review.py`, two settings (`review_rule_check`, on; `review_rule_check_max_s`, 240), the state field and report field for the warning, one degradation code. Each quick check is its own model call in the trace and in `turn_log`.
- **Pane:** the amber line, and a new wait message. The type isn't known before the review, so for any contract it reads "reviews usually take about 1½ minutes, NDAs up to 5", which stays true with the switch off. "Still working" now starts at 5 minutes instead of 3, or every NDA review would show it.
- **Docs:** architecture, operations, observability, shipped log, and a decision note with the measurements.

Built after `fix/pane-lost-findings` is merged; this branch starts from it.

## Before it is built

A wording trial with the experiment code, because the tested wording would miss the second limit below on the older NDAs (6 of 11 serious problems rated Red). All seven NDAs we have, two reviews each, about 50 minutes on Spark, scored against the same limits. Two rounds at most. If both miss, nothing is built.

## Before it ships

1. **Tests without a model:** every playbook row and skill heading is mapped; answers in all the shapes seen so far are read correctly; a failed or late check still gives a review and the warning; MSA, SOW and BAA requests, and NDA requests with the switch off, are identical to today's.
2. **The seven NDAs we have** (six public ones and our own), three reviews each with the product code.
3. **Two new public NDAs**, keys written first, five reviews each.

Both rounds must reach: at least 9 of 10 expected problems found, at least 9 of 10 serious ones rated Red, no ordinary US state law Red, at most one extra Red per review on average. Rounds 2 and 3 take about two hours on Spark. If a limit is missed, the owner decides; it doesn't ship by default.

4. **One review in Word on the Mac** by the owner, then the usual question before any VM deploy.
