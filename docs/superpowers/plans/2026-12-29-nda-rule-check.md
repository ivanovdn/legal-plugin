# NDA Rule Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Before an NDA review, ask the model about each playbook rule on its own, and hand the possible problems to the normal review.

**Architecture:** One new module, `skills/contract_review/rule_check.py`, builds 14 short questions from the generated playbook files, asks them one at a time, checks the answers by code and returns one system message. `contract_review` inserts that message just before the user message. One setting turns it off. Three gates stop the work early if it isn't good enough; today's review plus the pane fix is then what stays.

**Tech Stack:** Python 3.12, httpx to Ollama `/api/chat`, LangGraph state, pytest; React + TypeScript pane with `tsx` assertions.

**Spec:** [2026-12-24-nda-rule-check-design.md](../specs/2026-12-24-nda-rule-check-design.md)

## Global Constraints

- The switch off, or a contract that is not an NDA, or no document text: the review's messages are identical to today's.
- The review always runs, whatever happens to the checks.
- Legal content comes from the generated playbook files at run time. Never hand-edit `skills/contract_review/playbook/`.
- Quick checks: `think: false`, temperature 0, `num_ctx` = `ollama_num_ctx` (a different value makes Ollama reload the model), `num_predict` 6144, no `format`, one at a time.
- Settings: `review_rule_check` = true, `review_rule_check_max_s` = 240.
- Pane text, exactly: `3 of 14 rule checks did not finish, so this review may miss problems.`
- Limits (gates 2 and 3): at least 9 of 10 expected problems found, at least 9 of 10 serious ones rated Red, no ordinary US state law Red, at most one extra Red per review on average.
- GitHub is public: no company names from the test NDAs, no client text and no tester names in the repo. Test contracts in the tests are invented.
- All imports at the top of the file. No merge, push or VM step without the owner's OK for that step.

## Review Focus

1. **The model server is unreachable:** 14 connection waits must not add up; the review goes on at once. (Task 4)
2. **The model answers in a slightly different shape:** bold verdict, outer pipes, a header row, verdict inside the comparison. (Task 3)
3. **A complete review after an incomplete one in the same session:** the amber line must be gone. (Task 5)
4. **A contract whose title we can't read:** it is reviewed as an NDA by default and still gets the check. (Task 5)
5. **A very long NDA:** a quick check must never need more room than the review itself, so the existing overflow notice covers both. (Task 4)

## Files

| File | Change |
|---|---|
| `skills/contract_review/rule_check.py` | new: questions, reading answers, running the checks |
| `skills/contract_review/contract_review.py` | calls it, inserts the message, records an incomplete check |
| `config.py`, `api/runtime_facts.py` | two settings, both in `RECORDED` |
| `observability/degradations.py` | `RULE_CHECK_INCOMPLETE = "rule_check_incomplete"`, announced |
| `graph/state.py`, `api/routes/query.py`, `graph/nodes/output_formatter.py` | field `rule_check_incomplete` |
| `clients/word/src/{contextNotice,api,waitMessage}.ts`, `components/FindingsTab.tsx` | amber line, wait message |
| `tests/test_rule_check.py` (new), `tests/conftest.py`, `tests/test_config.py`, `clients/word/src/{contextNotice,waitMessage}.test.ts` | tests |

---

### Task 1: Word waits six minutes (gate 1, with the owner)

**Files:** `data/case-sets/word_wait_test.py` (gitignored, already written and tried with a 2-second wait).

- [x] **Step 1: Start the stand-in**

Run: `.venv/bin/python data/case-sets/word_wait_test.py 360 <saved review> <log>`, with a saved review that has an item only in its second table, from the test NDA that exists as a Word file.
Expected in the log: `stand-in ready on port 8000, wait 360 s`

- [x] **Step 2: The owner starts the pane** with `npm run dev` in `clients/word` (it asks for the Mac password: the 30-day developer certificate has expired), opens the Word file named in the message to them, and presses Review.

- [x] **Step 3: Read the log**

Expected: `pane event turn_waited review 36xxxx` and no `client_error`. In the pane: 6 findings, one of them "Execution Block", which only the second table has (without the pane fix there would be 5).

**Result, 2026-12-29 (Word for Mac): passed.** Word waited 360.1 s and showed all 6 findings, "Execution Block" included; the owner added five of them to the document as comments. The same request without Word also took 360.0 s.

- [x] **Step 4: Gate.** Passed; `fix/pane-lost-findings` merged and pushed to GitHub on 2026-12-29 with the owner's OK (Azure DevOps waits for the owner to sign in). Fail: write down after how many seconds Word gave up, send the same request with `curl` through the dev server to rule out the server, stop here and ask the owner.

---

### Task 2: Wording trial (gate 2, no product code)

**Files:** `data/case-sets/review_options.py`, `data/case-sets/review_params.py` (gitignored). `public-ndas/runs/frozen4/` stays untouched.

**Produces:** `public-ndas/runs/frozen5/review_options.py`, the wording Tasks 3 and 4 port word for word.

- [x] **Step 1: Make the round 1 changes in `review_options.py`**

1. Two checks that read their rule too widely (one-minute spot checks on Spark, 2026-12-29):
   - NDA-011: a note that closes the question (inside the rule text the model ignored it): `- A limit on what the confidential information may be used for, such as "not use Confidential Information to compete", is a confidentiality duty: answer OK. A non-compete is a promise not to compete at all, whether or not confidential information is used.`
   - NDA-001: no wording worked (three tried). When "Trinetix" is not in the text, code does not ask this question; it passes on one Missing Context line, to be reported inside the finding about the missing party name.
2. `RESULTS_HEAD`, end of point 2: `Candidates from different rules that say the same protection is missing become one finding, in the clause where the fix belongs.`
3. `parse`: a PROBLEM line with only one cell between number and verdict, and that cell not in quotation marks, has no quote. The cell is the comparison. The point is asked again; if the third try still has no quote, the answer is used with `NO_QUOTE`, unless `_says_no`.
4. One rule, one entry: a `YELLOW AT MOST` candidate of a rule that also has a `RED IF REAL` one is folded into the first of those, as ` / Also short of the preferred position: <reason>`.

- [x] **Step 2: Replay the saved answers** (`runs/thinking/*.opt4.*.json`, `tune/thinking/*.opt4.*.json`) through the new `parse`

Expected: exactly the 7 known lines lose their quote, all in NDA-002; every other answer reads the same as with `frozen4`.

- [x] **Step 3: Run round 1** (2026-12-29: missed all four limits: 54 of 62 found, 25 of 30 serious ones Red, state law Red 4 times, 18 extra Reds) on Spark: the seven NDAs, two reviews each (`VARIANTS_ONLY=opt4`, about 50 minutes, in the background). Score against `expected-answers.md` with the pane's parser.

> **2026-12-29, waiting for the owner:** the question in step 4 does not work. In a short test it answered NO to "No legal retention copy" on three contracts that have none, so it would turn real Reds into Yellows. The same points asked as protections ("May the recipient keep a copy for legal purposes?") were right 58 of 70 times in one 3-9 second call. Using those instead changes the design (a written question list, not text generated from the playbook), so it needs approval.
>
> The quick checks repeat their answers within one state of the model server and change between states, so the two reviews of a contract must differ slightly (spacing) to count as two samples.

- [ ] **Step 4: Only if round 1 misses "serious problems rated Red", run round 2** with one more change: each `RED IF REAL` candidate gets one more quick question, `Is this red flag, read literally, true of this contract? Answer YES or NO, then the contract's words that decide it.` YES becomes `RED, CONFIRMED TWICE`, with this line in `RESULTS_HEAD`: `RED, CONFIRMED TWICE is Red. Rate it lower only when you can quote the contract wording that gives the protection, and put that quote in the Issue cell.` NO becomes `YELLOW AT MOST`. All checks together must stay under 240 seconds.

- [ ] **Step 5: Gate.** A round that meets all four limits: copy the file to `runs/frozen5/`, note its sha256 in `rule-coverage-2026-12-24.md`, and go on. If it was round 2, also add the confirming question to the spec and to Task 4 (test: a NO turns the label into `YELLOW AT MOST`) and tell the owner. Both rounds miss: go to Task 8, step 5.

---

### Task 3: Questions and answers (`rule_check.py`, no model calls)

**Files:** Create `skills/contract_review/rule_check.py`, `tests/test_rule_check.py`.

**Interfaces, produces:**

```python
class RuleUnit(NamedTuple):   id: str; topic: str; rule: str; points: tuple[str, ...]
class Answer(NamedTuple):     verdict: str; section: str; quote: str; comparison: str; fix: str
def build_units(matrix: str, skill: str, completeness: str) -> list[RuleUnit]   # ValueError naming what is not mapped
def nda_units() -> list[RuleUnit]                                               # reads the playbook files, 14 units
def system_prompt(unit: RuleUnit) -> str
def read_answers(text: str, n_points: int) -> dict[int, Answer]
def quote_in_contract(quote: str, contract: str) -> bool
TOTAL_CHECKS = 14
```

- [ ] **Step 1: Write the failing tests**

```python
def test_every_playbook_rule_and_skill_heading_is_asked():
    units = nda_units()
    assert len(units) == TOTAL_CHECKS == 14
    assert [u.id for u in units if u.id.startswith("NDA-")] == re.findall(r"^\| (NDA-\d{3}) ", MATRIX, re.M)
    headings = re.findall(r"^### (.+)$", CLAUSE_RULES, re.M)
    assert sorted(re.findall(r"^SKILL, (.+)$", "\n".join(u.rule for u in units), re.M)) == sorted(headings)

def test_every_red_flag_is_a_question_of_its_own():
    points = [p for u in nda_units() for p in u.points]
    flags = [f.strip().rstrip(".") for row in MATRIX_ROWS for f in row["red"].split(";")]
    assert [p for p in points if p.startswith("Red flag: ")] == [f"Red flag: {f}." for f in flags]
    red_sentences = [s for s in re.split(r"(?<=[.!?])\s+", CLAUSE_RULES) if re.search(r"\bas Red\b", s)]
    assert sum(p.startswith("Look for (Red): ") for p in points) == len(red_sentences)

@pytest.mark.parametrize("matrix, skill, named", [
    (MATRIX + "| NDA-012 New rule | a | b | c | d | e |\n", SKILL, "NDA-012"),
    (MATRIX, SKILL.replace("### Permitted use\n", "### Allowed use\n"), "Allowed use"),
    (MATRIX.replace("| NDA-007 ", "| NDA-070 "), SKILL, "NDA-007"),
])
def test_a_new_renamed_or_removed_rule_is_refused_by_name(matrix, skill, named):
    with pytest.raises(ValueError, match=named):
        build_units(matrix, skill, COMPLETENESS)

@pytest.mark.parametrize("line", [
    '2 | "may keep no copy" | legal copy: no | PROBLEM | 5 | add a legal copy',
    '| 2 | "may keep no copy" | legal copy: no | **PROBLEM** | 5 | add a legal copy |',
    '2. | "may keep no copy" | legal copy: no. Verdict: PROBLEM | 5 | add a legal copy',
])
def test_the_answer_shapes_seen_so_far_are_read(line):
    text = f"<number> | quote | comparison | verdict | section | fix\n{line}\n9 | \"x\" | y | OK | 1 | -"
    got = read_answers(text, n_points=3)
    assert list(got) == [2]
    assert (got[2].verdict, got[2].section, got[2].fix) == ("PROBLEM", "5", "add a legal copy")
    assert "may keep no copy" in got[2].quote

def test_an_answer_that_skips_the_quote_has_an_empty_quote():
    got = read_answers("1 | unrestricted use: No | PROBLEM | Section 2", 1)
    assert (got[1].quote, got[1].comparison) == ("", "unrestricted use: No")

@pytest.mark.parametrize("quote, found", [
    ('"the Recipient’s employees"', True),            # curly quotes and a line break in the contract
    ('"shall return … all copies"', True),
    ('"not in the contract"', True),
    ('"shall keep one archival copy"', False),
    ('"the"', False),
])
def test_quotes_are_checked_against_the_contract(quote, found):
    contract = "Only the Recipient's\nemployees may see it. Recipient shall return on request all copies."
    assert quote_in_contract(quote, contract) is found
```

`MATRIX`, `SKILL` and `COMPLETENESS` are read from the generated files at the top of the test file, `CLAUSE_RULES` is the skill's "Clause review rules" section, and `MATRIX_ROWS` is parsed in the test with its own two-line split, not with the module's.

- [ ] **Step 2: Run them.** `uv run pytest tests/test_rule_check.py -q` → FAIL, `No module named 'skills.contract_review.rule_check'`.

- [ ] **Step 3: Implement by porting `runs/frozen5/review_options.py`**: `RATING`, `CHECK_SYSTEM`, `RESULTS_HEAD`, `BLANKS`, `UNITS["nda"]`, the notes, `units`, `_point`, `parse`, `quote_ok`, `_says_no`. Prompt text word for word; option 1, grouping (`groups`, `calls`) and the `ctype` parameter are left out. Replace the `assert` with the `ValueError`.

- [ ] **Step 4: Run them.** Expected: PASS.

- [ ] **Step 5: Prove the port.** Compare `system_prompt(u)` for all 14 units with `groups("nda", 14)` of `frozen5`. Expected: 14 of 14 identical.

- [ ] **Step 6: Commit.** `feat: questions for checking every NDA playbook rule`

---

### Task 4: Running the checks

**Files:** Modify `skills/contract_review/rule_check.py`, `config.py`, `api/runtime_facts.py`; test `tests/test_rule_check.py`, `tests/test_config.py`.

**Interfaces, produces:**

```python
class RuleCheck(NamedTuple):  message: str; total: int; unfinished: int
def run_rule_check(contract_text: str) -> RuleCheck
```

- [ ] **Step 1: Write the failing tests.** One fixture, `model(reply)`, patches `skills.contract_review.rule_check.httpx.post`, records every payload and timeout, and answers with `reply(unit_id, try_number)` in Ollama's JSON shape. `ok(unit)` answers every point `OK`; `problem(unit, point, quote)` makes one point a PROBLEM.

| Test | Asserts |
|---|---|
| `test_a_clean_contract_takes_one_call_per_rule` | contract naming Trinetix: 14 calls; each has `think is False`, `options == {"temperature": 0.0, "num_ctx": 131072, "num_predict": 6144}`, `stream is False`, no `format`; result `total == 14`, `unfinished == 0`, message ends with `- none` |
| `test_an_unnamed_party_is_missing_context_not_a_wrong_role` | contract without "Trinetix": 13 calls, none for NDA-001; one `[NDA-001 Correct form; MISSING CONTEXT]` line; `total == 14`, `unfinished == 0` |
| `test_only_the_missing_points_are_asked_again` | first answer lacks points 2 and 3 → second request's last message contains `Points without an answer: 2, 3.` |
| `test_a_check_still_incomplete_after_three_tries_is_counted` | one unit never answers point 1 → 3 calls for it, `unfinished == 1`, its other answers are in the message |
| `test_a_problem_without_a_quote_is_asked_again_then_passed_on` | 3 calls; the candidate carries `(the first check gave no wording from the contract: find the clause yourself)`; `unfinished == 0` |
| `test_a_wrong_quote_does_not_drop_the_problem` | same text in the candidate, 1 call |
| `test_an_answer_saying_the_red_flag_is_absent_is_dropped` | comparison `No legal retention copy: No` marked PROBLEM → not in the message |
| `test_labels` | red-flag point → `RED IF REAL, red flag "No legal retention copy"`; preferred-position point → `YELLOW AT MOST`; blank field → `MISSING CONTEXT` |
| `test_one_rule_gives_one_entry` | a red-flag and a preferred-position problem of NDA-008 → one line starting `- [NDA-008`, containing `Also short of the preferred position` |
| `test_one_failed_check_does_not_stop_the_others` | HTTP 500 for one unit → 14 units asked, `unfinished == 1` |
| `test_an_unreadable_reply_counts_as_unfinished` | JSON without `message` → no exception, `unfinished == 1` |
| `test_an_unreachable_server_ends_the_checks_at_once` | `httpx.ConnectError` → exactly 1 call, `unfinished == 14`; the timeout passed has `connect == 5.0` |
| `test_the_time_limit_covers_all_checks_together` | fake clock, 50 s per answer, `httpx.ReadTimeout` when less than that is allowed, limit 240 → 5 calls, the last with a read timeout of 40 s, `unfinished == 10` |
| `test_a_check_never_needs_more_room_than_the_review` | longest `system_prompt(u)` is shorter than `load_playbook_bundle("nda")` |
| `test_each_check_is_its_own_model_call_in_the_trace` | 14 spans of kind LLM named `rule_check:<unit id>`; `turn_facts()["llm_detail"]` inside a `@traced` root has 14 entries with token counts |

In `tests/test_config.py`: `Settings(_env_file=None)` has `review_rule_check is True` and `review_rule_check_max_s == 240`.

- [ ] **Step 2: Run them.** Expected: FAIL, `run_rule_check` not defined; `Settings` has no `review_rule_check`.

- [ ] **Step 3: Implement.** Loop and merging as in `frozen5` (`_check_group`, `rule_check`). The parts that are new:
  - Each request runs in `@traced("rule_check", kind="LLM")` and calls `set_gen_attributes(name=f"rule_check:{unit.id}", input=…, output=…, model=…, usage=ollama_usage(data), timings=ollama_timings(data))`.
  - Deadline from `time.monotonic()` at the start; before each request, stop if nothing is left; timeout `httpx.Timeout(remaining, connect=5.0)`.
  - `httpx.ConnectError` and `httpx.ConnectTimeout` end all checks. Any other exception ends that check only, keeps the answers it already has, and is logged with the unit id and exception type, never with contract text.
  - One INFO line at the end: `[rule_check] 14 checks, 0 unfinished, 17 calls, 6 candidates in 112.4s`.
  - Both settings go on `RECORDED`.

- [ ] **Step 4: Run** `uv run pytest tests/test_rule_check.py tests/test_config.py tests/test_runtime_facts.py -q`. Expected: PASS.

- [ ] **Step 5: Commit.** `feat: run the NDA rule checks within one time limit`

---

### Task 5: Into the review, with the switch and the warning

**Files:** Modify `skills/contract_review/contract_review.py`, `graph/state.py`, `api/routes/query.py`, `graph/nodes/output_formatter.py`, `observability/degradations.py`, `tests/conftest.py`; test `tests/test_rule_check.py`, `tests/test_nodes.py`, `tests/test_api.py`.

**Interfaces, produces:** `state["rule_check_incomplete"]` and `report["rule_check_incomplete"]`: `{"unfinished": int, "total": int}` or `None`.

- [ ] **Step 1:** In `tests/conftest.py`, next to `TRACING_ENABLED`: `os.environ.setdefault("REVIEW_RULE_CHECK", "false")`, so no existing test reaches a model. Tests below turn it on.

- [ ] **Step 2: Write the failing tests**

```python
def test_the_candidates_go_in_just_before_the_contract(review):          # review(text, on=True, result=...) runs the node
    off, on = review(NDA, on=False), review(NDA, result=RuleCheck("CANDIDATES", 14, 0))
    assert on["messages"][-2] == {"role": "system", "content": "CANDIDATES"}
    assert on["messages"][:-2] + on["messages"][-1:] == off["messages"]
    assert on["rule_check_incomplete"] is None

@pytest.mark.parametrize("text, on", [(NDA, False), (MSA, True), (SOW, True), (BAA, True), ("", True)])
def test_no_check_and_no_change_for_anything_else(review, text, on):
    result = review(text, on=on)
    assert result["rule_check_calls"] == 0
    assert result["messages"] == review(text, on=False)["messages"]

def test_a_contract_without_a_readable_title_still_gets_the_check(review):
    assert review("The parties agree to keep information secret.")["rule_check_calls"] == 1

def test_unfinished_checks_are_reported(review):
    result = review(NDA, result=RuleCheck("CANDIDATES", 14, 3))
    assert result["rule_check_incomplete"] == {"unfinished": 3, "total": 14}
    assert recorded_degradation() == ("rule_check_incomplete", True, "3 of 14")

def test_a_crash_in_the_check_still_gives_todays_review(review):
    result = review(NDA, result=ValueError("NDA-012"))
    assert result["messages"] == review(NDA, on=False)["messages"]
    assert result["rule_check_incomplete"] == {"unfinished": 14, "total": 14}
```

In `test_nodes.py`: `output_formatter` maps the field, and gives `None` when it is absent. In `test_api.py`, after the existing `context_truncated` pair: a first NDA review with 3 unfinished checks, then a chat turn in the same session; the second report's `rule_check_incomplete` is `None`.

- [ ] **Step 3: Run them.** Expected: FAIL on the missing key and the unchanged messages.

- [ ] **Step 4: Implement.** `contract_review` sets the field to `None` first, then runs the check after the messages are built, when the type is `nda`, there is document text and the setting is on; any exception is logged and counts as 14 of 14 unfinished. Seed `None` in `initial_state`. Add the code to `ANNOUNCED_REASONS`; `detail=f"{unfinished} of {total}"`.

- [ ] **Step 5: Run** `uv run pytest tests/ -q` and `uv run python scripts/check_degradation_vocabulary.py`. Expected: PASS; 25 codes.

- [ ] **Step 6: Commit.** `feat: NDA reviews check every playbook rule first`

---

### Task 6: The pane

**Files:** Modify `clients/word/src/contextNotice.ts`, `api.ts`, `waitMessage.ts`, `components/FindingsTab.tsx`, `scripts/check.sh`; test `contextNotice.test.ts`, `waitMessage.test.ts`.

**Interfaces, consumes:** `report.rule_check_incomplete` from Task 5. **Produces:** `ruleCheckNotice(rc: RuleCheckIncomplete | null | undefined): string | null`.

- [ ] **Step 1: Write the failing tests**

```ts
assert(ruleCheckNotice(null) === null, "all rule checks finished -> no notice");
assert(ruleCheckNotice(undefined) === null, "an older backend sends nothing -> no notice");
assert(ruleCheckNotice({ unfinished: 0, total: 14 }) === null, "0 unfinished -> no notice");
assert(
  ruleCheckNotice({ unfinished: 3, total: 14 }) ===
    "3 of 14 rule checks did not finish, so this review may miss problems.",
  "unfinished checks -> the exact sentence",
);
```

In `waitMessage.test.ts` change the three review checks: the normal line reads `Reviewing 12,905 characters… 0:42 — reviews usually take about 1½ minutes, NDAs up to 5.`; it still shows at 299 s; at 305 s it reads `Still working — 5:05. …`.

- [ ] **Step 2: Run them.** `npx tsx src/contextNotice.test.ts` and `npx tsx src/waitMessage.test.ts` in `clients/word`. Expected: FAIL.

- [ ] **Step 3: Implement.** `REVIEW_STILL_WORKING_S = 300`. `FindingsTab` keeps the notice in state, sets it only where `truncated` is set (so it describes the review on screen), and shows it as `.status.warning` with `role="alert"`, prefixed `⚠ `. Update the comment above the thresholds with the new measurements. `EXPECTED_PASS_COUNT` 442 → 446.

- [ ] **Step 4: Run** both files and `npx tsc --noEmit`. Expected: PASS, no type errors.

- [ ] **Step 5: Commit.** `feat: the pane says when rule checks did not finish`

---

### Task 7: Test rounds with the product code (gate 3)

**Files:** `data/case-sets/review_params.py` and `public-ndas/` (gitignored).

- [ ] **Step 1:** Add variant `built`: no override and no `add_option`; the runner sets `REVIEW_RULE_CHECK` to `true` for it and `false` for every other variant before `get_settings.cache_clear()`.
- [ ] **Step 2: Find two new public NDAs** no model here has seen, from companies not used before, one under US state law and one with a problem the older keys lack. Write both keys in `expected-answers.md` before any run.
- [ ] **Step 3: Run** the seven known NDAs × 3 and the two new ones × 5, about two hours on Spark, in the background. Keep the wording as it is, whatever comes out.
- [ ] **Step 4: Score** the new ones blind with `blind.py`, together with five `deployed` reviews of each, so "today + pane fix" is measured on the same contracts.
- [ ] **Step 5: Gate.** Report found / serious rated Red / state law / extra Reds / time for both sides. All four limits met in both rounds: go on. Otherwise stop and ask the owner: fix, merge switched off, or drop.

---

### Task 8: Docs and finish

- [ ] **Step 1: Docs.** `architecture.md` (module, state field, review step), `operations.md` (two settings), `observability.md` (25 codes, the new spans), `context_and_memory_audit.md` (the extra system message), `testing-observability.md` if it lists the banners, `tester-setup.md` row "A review takes several minutes" (NDAs up to 5 minutes), `docs/decisions/2026-12-29-nda-rule-check.md` with the measurements and the four questions for Legal, `shipped-log.md` + date in `wiki.md`, `CLAUDE.md` (one bullet, at most 150 lines in total; 24 → 25 codes), spec status and `specs/README.md`. Delete this plan and the spec's link to it.
- [ ] **Step 2: Full check.** `bash scripts/check.sh` with Docker running. Expected: `==> all checks passed`.
- [ ] **Step 3: Whole-branch review** by a fresh reviewer; fix Critical and Important findings, each with a test that failed first.
- [ ] **Step 4: The owner reviews one NDA in Word** against the real model, then decides on merge and push, and later on the VM deploy (backend and caddy images; way back: `REVIEW_RULE_CHECK=false` in the VM's `.env`, recreate `backend`).
- [ ] **Step 5: If a gate failed instead:** a decision note with the numbers and why it stopped, a roadmap row, spec status "not built", delete this plan. `main` already has today's review plus the pane fix.
