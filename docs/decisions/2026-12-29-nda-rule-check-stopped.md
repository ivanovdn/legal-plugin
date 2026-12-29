# The NDA rule check is not built

Date: 2026-12-29 · Decided by: the project owner, who set the condition before the last trial round: if it misses a mark, today's review plus the pane fix stays · Status: decided

Related: [Design (not built)](../superpowers/specs/2026-12-24-nda-rule-check-design.md) · [roadmap.md](../roadmap.md), *NDA reviews miss playbook rules*

## Context
qwen3.6 reviews an NDA with one large question and skips rules. The idea: first ask the model short questions about each playbook rule, then let the normal review judge the answers. On 24 December this found 45 of 45 expected problems on two new NDAs, against 32 of 45 for today's review with the pane fix. A trial with experiment code had to confirm it before any product code: seven NDAs, two reviews each, two rounds at most, four marks fixed in advance.

## Options
1. **Build it.**
2. **Stop, and keep today's review plus the pane fix**, which is on `main` since 2026-12-29.

## Decision
**Stop.** Round 2 missed one mark by one problem.

## Why: the measurement

| 14 reviews | Mark | Round 1: questions generated from the playbook | Round 2: 35 plain questions, asked twice |
|---|---|---|---|
| Expected problems found | at least 56 of 62 | 54 | **55** |
| Serious ones rated Red | at least 27 of 30 | 25 | 27 |
| Ordinary US state law rated Red | 0 | 4 | 0 |
| Extra Reds | at most 14 | 18 | 11 |
| Median time | – | 210 s | 176 s |

- Claude wrote the answer key and the questions, so a separate agent scored round 2 from the key alone. Claude's own count was 56. The difference is one finding that quotes a narrow purpose and calls it acceptable.
- Two marks sit on or next to the line, and the round 2 questions were written while looking at these same contracts. New contracts would more likely score lower than higher.
- **The 45 of 45 was weaker proof than it looked.** At temperature 0, Spark repeats its answers for hours and gives different ones another day, for the same question, contract and model file. The ten reviews held about three separate sets of quick-check answers. The reason for the change is not known.

## What we learned, for the next attempt
- Without thinking, qwen3.6 gets negated questions wrong: "No legal retention copy" came back as not true for three contracts that have none. Ask for the protection instead.
- In one long list it starts answering YES whenever it can quote something. Four short calls by topic, with a column for what the words mean, fixed that.
- To repeat a test at temperature 0, change visible text. Blank lines at the end never reach the model.
- Two causes of the misses in round 2 are known. "The shorter of five years or…" was read as unlimited protection (4 of 4 answers). Once the check found a missing legal copy and the final review dropped it, which code could catch.

## Open questions
- Would a stronger model make this unnecessary? On two of these NDAs qwen4 found 45 of 45 with today's prompt (2026-12-23), also with low thinking. It ran on a Mac. Spark's Ollama (0.34.0) is too old for it, the server is shared with another team, and nobody has checked whether a qwen4 build runs there.
- Four questions for the legal team are in the design. They have not been sent.
