"""Build skills/contract_review/playbook/ from the legal team's sources.

Inputs (canonical, hand-authored by legal — do not edit; data/ is gitignored):
  data/contract_review_skills/v1.1/references/contract-playbook.md   playbook v1.1
  data/contract_review_skills/v1.1/skills/trinetix-{nda,msa,sow}-review/SKILL.md
  data/contract_review_skills/v1.0/BAA Review Skill/SKILL.md        (v1.1 has no BAA skill)
  data/contract_review_skills/v1.0/BAA Review Skill/references/no_signature_checklist.md
and one app-owned, tracked input:
  skills/contract_review/review_output_format.md   the seven-table review the pane parses

Outputs (generated — committed for audit / clean diffs):
  skills/contract_review/playbook/global/*.md
  skills/contract_review/playbook/{nda,msa,sow,baa}/{SKILL.md, playbook_matrix.md, signature_gate.md}
  docs/playbook_cross_reference.md

The build never rewrites the legal team's wording. It selects playbook sections
(each contract type gets only its own rows), drops two skill sections that do not
fit our review (*Package references*: it points at files the model cannot open;
*What to deliver*: it asks for Word edits, against the seven tables), moves the
skill's *Before signature* to the end of the bundle (signature_gate.md), and turns
`[label](file)` links into `label`. A source heading that moves or is renamed stops
the build instead of silently changing the prompt.
See docs/superpowers/specs/2026-11-27-playbook-v1.1-content-design.md.

Idempotent: re-running on the same inputs produces byte-identical files.

Run:
  uv run python scripts/build_playbook.py
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "data" / "contract_review_skills"
V10_DIR = SOURCES / "v1.0"
V11_DIR = SOURCES / "v1.1"
V11_PLAYBOOK = V11_DIR / "references" / "contract-playbook.md"
V11_SKILL = {
    t: V11_DIR / "skills" / f"trinetix-{t}-review" / "SKILL.md" for t in ("nda", "msa", "sow")
}
V10_BAA_SKILL = V10_DIR / "BAA Review Skill" / "SKILL.md"
V10_BAA_CHECKLIST = V10_DIR / "BAA Review Skill" / "references" / "no_signature_checklist.md"
APP_OUTPUT_FORMAT = ROOT / "skills" / "contract_review" / "review_output_format.md"
OUT_DIR = ROOT / "skills" / "contract_review" / "playbook"
DOCS_DIR = ROOT / "docs"

TYPES = ("nda", "msa", "sow", "baa")
# Playbook v1.1 section holding each type's clause rows.
TYPE_TO_SECTION = {"msa": "5", "sow": "6", "nda": "7", "baa": "8"}
_ROW = re.compile(r"^\| (MSA|SOW|NDA|BAA)-\d{3}\b", re.M)
_TABLE_SEPARATOR = re.compile(r"^\|\s*-{3}", re.M)
PLAYBOOK_SECTIONS = tuple(str(n) for n in range(1, 13))

# The v1.1 skill sections the build drops, and the one it moves to the gate.
SKILL_DROPPED = ("Package references", "What to deliver")
SKILL_GATE = "Before signature"

# --- Layer 1: placeholder / signature-block recall cue (2026-06-16) ----------------
# A temp-0 A/B showed that the cue to raise every unfilled placeholder as its own
# Missing Context finding is what turns blank signature blocks into structured
# blockers. Its output-format half now lives in the app-owned
# review_output_format.md ("### Completeness and current wording"); its gate half is
# inserted into the BAA gate's "Automatic blockers" list (the v1.0 checklist), and
# V11_GATE_PLACEHOLDER_BLOCKER closes every gate: the v1.1 gates name placeholders
# but never say they block — measured 2026-11-27, without it v1.1 reviews rated
# blanks Yellow ("business to fill") in 4 of 28 runs (spec §6's contingency) — and
# the BAA bullet alone left the signature blocks out in 2 of 13 runs.
V11_GATE_PLACEHOLDER_BLOCKER = (
    "Unresolved placeholders, blank fields, or unfilled signature / execution blocks "
    "(for example `[__]`, `[Legal Name]`, `[Month] [Date], [Year]`, `[Address]`) are "
    "signature blockers: raise each as its own Missing Context finding."
)
NO_SIG_PLACEHOLDER_BLOCKER = (
    "- unresolved placeholders, blank fields, or unfilled signature / execution blocks "
    "(for example `[__]`, `[Legal Name]`, `[Month] [Date], [Year]`, `[Address]`);"
)
# Anchor in the v1.0 checklist's "Automatic blockers" list; the blocker bullet goes
# immediately before it. The build fails loudly if it moves.
NO_SIG_BLOCKER_ANCHOR = "- final version not checked after the latest edits."
OUTPUT_FORMAT_CUE_HEADING = "### Completeness and current wording"

# Layer 1 toggle. Default ON. `PLAYBOOK_PLACEHOLDER_CUE=0` builds the bundle
# without the cue (no completeness lines, no BAA blocker line) — e.g. to A/B the
# cue against the live model. Rebuild with the default afterwards.
LAYER1_PLACEHOLDER_CUE = os.environ.get("PLAYBOOK_PLACEHOLDER_CUE", "1") != "0"

# The v1.0 BAA skill was written for a runtime where the adjacent references/*.md
# files are readable. The whole bundle is inlined into one prompt and the model has
# no file access, so the pointers are rewritten to inline phrasing, keeping intent.
_REFERENCE_REWRITES = (
    (
        "Use `references/shared_operating_rules.md` for risk ratings, approval owners, "
        "output rules, and external-comment rules.",
        "Apply the risk ratings, approval owners, output rules, and external-comment "
        "rules in this playbook.",
    ),
    (
        "Use `references/no_signature_checklist.md` before the final recommendation.",
        "Run the No Signature Checklist in this playbook before the final recommendation.",
    ),
    (
        "Use the required final output format from `references/shared_operating_rules.md`.",
        "Use the required final output format in this playbook.",
    ),
)

_H2 = re.compile(r"^## (.+?)\s*$", re.M)
_PLAYBOOK_H2 = re.compile(r"^## (\d+)\.\s", re.M)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def _notice(source: str) -> str:
    return (
        "<!-- GENERATED by scripts/build_playbook.py — do not hand-edit. -->\n"
        f"<!-- Source: {source}. Re-run the script to update. -->\n\n"
    )


def _fail(message: str) -> None:
    raise SystemExit(f"build_playbook: {message}")


def split_playbook(md: str) -> tuple[str, dict[str, str]]:
    """The title block (text before `## 1.`) and each numbered section, heading
    included, running to the next numbered `## ` heading. Stops the build unless
    sections 1–12 each appear exactly once."""
    matches = list(_PLAYBOOK_H2.finditer(md))
    found = [m.group(1) for m in matches]
    if sorted(found, key=int) != list(PLAYBOOK_SECTIONS) or len(set(found)) != len(found):
        _fail(f"playbook sections are {found}, expected each of 1–12 exactly once")
    sections: dict[str, str] = {}
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
        sections[m.group(1)] = md[m.start():end].strip()
    if len(_TABLE_SEPARATOR.findall(sections["3"])) < 2:
        _fail("playbook §3 should hold two tables (ratings, and who to consult)")
    for t, n in TYPE_TO_SECTION.items():
        kinds = set(_ROW.findall(sections[n]))
        if kinds != {t.upper()}:
            _fail(f"playbook §{n} should hold only {t.upper()} rows, found {sorted(kinds)}")
    return md[: matches[0].start()].strip(), sections


def split_skill(md: str) -> tuple[str, str]:
    """(skill, gate): the skill without its Package references, What to deliver and
    Before signature sections, and the Before signature section itself. Each section
    runs to the next `## ` heading. Stops the build unless each of the three headings
    appears exactly once."""
    matches = list(_H2.finditer(md))
    names = [m.group(1) for m in matches]
    for name in (*SKILL_DROPPED, SKILL_GATE):
        if names.count(name) != 1:
            _fail(f"skill heading '## {name}' found {names.count(name)} times, expected once")
    kept = [md[: matches[0].start()]]
    gate = ""
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(md)
        section = md[m.start():end]
        if m.group(1) == SKILL_GATE:
            gate = section.strip()
        elif m.group(1) not in SKILL_DROPPED:
            kept.append(section)
    return re.sub(r"\n{3,}", "\n\n", "".join(kept)).strip(), gate


def strip_file_links(text: str) -> str:
    """`[label](target)` -> `label`: the model cannot open the files they point at."""
    return _LINK.sub(r"\1", text)


def assert_no_file_links(outputs: dict[Path, str]) -> None:
    """Stop the build if any generated file still links to a file the model cannot open."""
    linked = [str(p) for p, c in outputs.items() if "](" in c]
    if linked:
        _fail(f"a file link survived in {linked}")


def _rewrite_reference_pointers(text: str) -> str:
    for old, new in _REFERENCE_REWRITES:
        text = text.replace(old, new)
    return text


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, content: str) -> bool:
    """Write content if changed. Returns True if file was created or modified."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.write_text(content, encoding="utf-8")
    return True


def _output_format() -> str:
    text = _read(APP_OUTPUT_FORMAT)
    if not LAYER1_PLACEHOLDER_CUE:
        cut = text.find(OUTPUT_FORMAT_CUE_HEADING)
        if cut == -1:
            _fail(f"{APP_OUTPUT_FORMAT.name} has no '{OUTPUT_FORMAT_CUE_HEADING}' to drop")
        text = text[:cut]
    return text.strip() + "\n"


def _baa_gate() -> str:
    checklist = _read(V10_BAA_CHECKLIST)
    if LAYER1_PLACEHOLDER_CUE:
        if checklist.count(NO_SIG_BLOCKER_ANCHOR) != 1:
            _fail(
                f"no_signature_checklist anchor {NO_SIG_BLOCKER_ANCHOR!r} not found exactly "
                "once — update the Layer 1 injection (NO_SIG_PLACEHOLDER_BLOCKER)."
            )
        checklist = checklist.replace(
            NO_SIG_BLOCKER_ANCHOR, NO_SIG_PLACEHOLDER_BLOCKER + "\n" + NO_SIG_BLOCKER_ANCHOR, 1
        )
        # The bullet alone left the signature blocks out in 2 of 13 runs under the
        # v1.1 globals; the v1.1 gates' closing line asks for one finding per blank.
        checklist = checklist.rstrip() + "\n\n" + V11_GATE_PLACEHOLDER_BLOCKER
    return checklist.strip() + "\n"


def _build_global_files(title: str, sections: dict[str, str]) -> dict[str, str]:
    src = "data/contract_review_skills/v1.1/references/contract-playbook.md"

    def section(n: str) -> str:
        return _notice(f"{src} §{n}") + strip_file_links(sections[n]) + "\n"

    return {
        "how_to_use.md": _notice(f"{src} title block + §1")
        + strip_file_links(title) + "\n\n" + strip_file_links(sections["1"]) + "\n",
        "core_principles.md": section("2"),
        "risk_rating.md": section("3"),
        "approval_matrix.md": section("9"),
        "output_format.md": _notice("skills/contract_review/review_output_format.md (app-owned)")
        + _output_format(),
        "ai_review_procedure.md": section("10"),
        "external_comments.md": section("12"),
        "contract_selection.md": section("4"),
        "clause_bank.md": section("11"),
    }


def _build_type_files(contract_type: str, sections: dict[str, str]) -> dict[str, str]:
    n = TYPE_TO_SECTION[contract_type]
    matrix = (
        _notice(f"data/contract_review_skills/v1.1/references/contract-playbook.md §{n}")
        + strip_file_links(sections[n]) + "\n"
    )
    if contract_type == "baa":
        return {
            "SKILL.md": _notice("data/contract_review_skills/v1.0/BAA Review Skill/SKILL.md")
            + _rewrite_reference_pointers(_read(V10_BAA_SKILL)).strip() + "\n",
            "playbook_matrix.md": matrix,
            "signature_gate.md": _notice(
                "data/contract_review_skills/v1.0/BAA Review Skill/references/no_signature_checklist.md"
            ) + _baa_gate(),
        }
    skill, gate = split_skill(_read(V11_SKILL[contract_type]))
    src = f"data/contract_review_skills/v1.1/skills/trinetix-{contract_type}-review/SKILL.md"
    if LAYER1_PLACEHOLDER_CUE:
        gate += "\n\n" + V11_GATE_PLACEHOLDER_BLOCKER
    return {
        "SKILL.md": _notice(src) + strip_file_links(skill) + "\n",
        "playbook_matrix.md": matrix,
        "signature_gate.md": _notice(f"{src} (Before signature) + the placeholder blocker line")
        + strip_file_links(gate) + "\n",
    }


def _build_cross_reference() -> str:
    """docs/playbook_cross_reference.md — which source each bundle file comes from."""
    v11 = "`data/contract_review_skills/v1.1/references/contract-playbook.md`"
    return (
        _notice("data/contract_review_skills/ (v1.1, BAA from v1.0) + skills/contract_review/review_output_format.md")
        + "# Playbook Cross-Reference\n\n"
        + "Where each file of the prompt bundle in `skills/contract_review/playbook/` comes from, "
        + "and what `scripts/build_playbook.py` does to it. The legal team's wording is never "
        + "rewritten: the build selects, reorders, drops two skill sections and turns file links "
        + "into plain text.\n\n"
        + "**Sources:** the legal team's package v1.1 (7 November 2026) in "
        + "`data/contract_review_skills/v1.1/` — the playbook "
        + v11
        + " and the NDA, MSA and SOW skills in `skills/trinetix-<type>-review/SKILL.md`. v1.1 has "
        + "no BAA skill, so BAA keeps the v1.0 skill and checklist from "
        + "`data/contract_review_skills/v1.0/BAA Review Skill/`: a BAA review reads the v1.1 "
        + "playbook with the v1.0 skill and gate. The seven-table review format is app-owned "
        + "(`skills/contract_review/review_output_format.md`), because the Word pane parses it "
        + "and v1.1 dropped it. v1.0's May 2026 playbook `.docx` and skills stay in `v1.0/` for "
        + "history.\n\n"
        + "| Bundle file | Source | What the build does |\n"
        + "| --- | --- | --- |\n"
        + f"| `global/how_to_use.md` | {v11}: title block + §1 | copy |\n"
        + f"| `global/core_principles.md` | {v11} §2 | copy |\n"
        + f"| `global/risk_rating.md` | {v11} §3 | copy |\n"
        + f"| `global/approval_matrix.md` | {v11} §9 | copy |\n"
        + "| `global/output_format.md` | `skills/contract_review/review_output_format.md` (app-owned) "
        + "| copy; `PLAYBOOK_PLACEHOLDER_CUE=0` drops its completeness lines |\n"
        + f"| `global/ai_review_procedure.md` | {v11} §10 | copy |\n"
        + f"| `global/external_comments.md` | {v11} §12 | copy |\n"
        + f"| `global/contract_selection.md` | {v11} §4 | copy |\n"
        + f"| `global/clause_bank.md` | {v11} §11 | copy |\n"
        + "| `<type>/SKILL.md` (nda, msa, sow) | `v1.1/skills/trinetix-<type>-review/SKILL.md` "
        + "| drops *Package references* and *What to deliver*; moves *Before signature* to "
        + "`signature_gate.md`; file links become their text |\n"
        + "| `baa/SKILL.md` | `v1.0/BAA Review Skill/SKILL.md` | `references/` pointers rewritten "
        + "to inline phrasing |\n"
        + f"| `<type>/playbook_matrix.md` | {v11} §5 MSA, §6 SOW, §7 NDA, §8 BAA | copy |\n"
        + "| `<type>/signature_gate.md` | nda, msa, sow: the skill's *Before signature*; baa: "
        + "`v1.0/BAA Review Skill/references/no_signature_checklist.md` | copy, plus the "
        + "placeholder blocker line (Layer 1): appended to the v1.1 gates, inserted into the BAA "
        + "checklist's Automatic blockers |\n\n"
        + "## Bundle assembly order\n\n"
        + "`skills/base.py::load_bundle(contract_type)` concatenates these in the order defined by "
        + "`BUNDLE_ORDER`:\n\n"
        + "1. `global/how_to_use.md`\n"
        + "2. `global/core_principles.md`\n"
        + "3. `global/risk_rating.md`\n"
        + "4. `global/approval_matrix.md`\n"
        + "5. `global/output_format.md`\n"
        + "6. `global/ai_review_procedure.md`\n"
        + "7. `global/external_comments.md`\n"
        + "8. `global/contract_selection.md`\n"
        + "9. `global/clause_bank.md`\n"
        + "10. `<type>/SKILL.md`\n"
        + "11. `<type>/playbook_matrix.md`\n"
        + "12. `<type>/signature_gate.md`\n\n"
        + "The signature check comes last, so it is the most recent instruction the model reads "
        + "before it writes the review. The verdicts differ by type: the NDA gate offers \"DO NOT "
        + "SEND FOR SIGNATURE\", \"Ready for Legal’s final review\" and \"Signature may proceed\"; "
        + "the MSA gate the first two; the SOW and BAA gates the first and the last. The output "
        + "format's status lines take the verdict from the gate.\n"
    )


def main() -> int:
    missing = [p for p in (V11_PLAYBOOK, *V11_SKILL.values(), V10_BAA_SKILL, V10_BAA_CHECKLIST,
                           APP_OUTPUT_FORMAT) if not p.exists()]
    if missing:
        for p in missing:
            print(f"ERROR: {p} not found", file=sys.stderr)
        return 1

    title, sections = split_playbook(_read(V11_PLAYBOOK))
    outputs: dict[Path, str] = {}
    for name, content in _build_global_files(title, sections).items():
        outputs[OUT_DIR / "global" / name] = content
    for t in TYPES:
        for name, content in _build_type_files(t, sections).items():
            outputs[OUT_DIR / t / name] = content
    assert_no_file_links(outputs)

    # Wipe and regenerate playbook/ — keeps deletes / renames honest.
    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    for path, content in outputs.items():
        _write(path, content)
    _write(DOCS_DIR / "playbook_cross_reference.md", _build_cross_reference())

    print(f"build_playbook.py: wrote {len(outputs)} bundle files + cross-reference")
    print(f"  global/: {sum(1 for p in outputs if p.parent.name == 'global')} files")
    print(f"  per-type: {len(TYPES)} folders, {3 * len(TYPES)} files")
    print("  cross-reference: docs/playbook_cross_reference.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
