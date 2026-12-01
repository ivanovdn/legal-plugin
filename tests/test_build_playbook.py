# tests/test_build_playbook.py
"""Tests for scripts/build_playbook.py.

The script is the seam between the legal team's sources and the in-prompt
bundle. Since v1.1 it reads the Markdown playbook and the NDA/MSA/SOW skills
from data/contract_review_skills/v1.1/, the BAA skill and checklist from v1.0/,
and the app-owned seven-table format from skills/contract_review/. We verify
each bundle file comes from the right source, that the legal wording is only
selected, reordered or trimmed (never rewritten), that the signature check is
the last thing the model reads, that a renamed source heading fails loudly,
and that re-running on the same inputs is byte-identical.
See docs/superpowers/specs/2026-11-27-playbook-v1.1-content-design.md.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.build_playbook import (
    NO_SIG_PLACEHOLDER_BLOCKER,
    V11_GATE_PLACEHOLDER_BLOCKER,
    assert_no_file_links,
    split_playbook,
    split_skill,
    strip_file_links,
)
from skills.base import _CEILING_SUFFIX, _clean_for_prompt, load_bundle


ROOT = Path(__file__).resolve().parent.parent
PLAYBOOK = ROOT / "skills" / "contract_review" / "playbook"
CROSSREF = ROOT / "docs" / "playbook_cross_reference.md"
APP_FORMAT = ROOT / "skills" / "contract_review" / "review_output_format.md"
V11_PLAYBOOK = ROOT / "data" / "contract_review_skills" / "v1.1" / "references" / "contract-playbook.md"
TYPES = ("nda", "msa", "sow", "baa")


def _run_build(env: dict[str, str] | None = None):
    """Invoke the build script via the same Python interpreter running tests."""
    return subprocess.run(
        [sys.executable, "scripts/build_playbook.py"],
        cwd=str(ROOT),
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.fixture(scope="module", autouse=True)
def _built():
    _run_build()


def _read(rel: str) -> str:
    return (PLAYBOOK / rel).read_text(encoding="utf-8")


def test_global_files_are_the_v11_playbook_sections():
    assert {p.name for p in (PLAYBOOK / "global").glob("*.md")} == {
        "how_to_use.md", "core_principles.md", "risk_rating.md", "approval_matrix.md",
        "output_format.md", "ai_review_procedure.md", "external_comments.md",
        "contract_selection.md", "clause_bank.md",
    }
    how = _read("global/how_to_use.md")
    assert "Version: 1.1" in how and "## 1. How to Use This Playbook" in how
    assert "## 2. Core Contracting Principles" in _read("global/core_principles.md")
    risk = _read("global/risk_rating.md")
    assert "## 3. Risk Rating and Escalation System" in risk
    assert "Missing Context" in risk and "| CLCO |" in risk
    assert "## 4. Contract Selection Matrix" in _read("global/contract_selection.md")
    assert "## 9. Approval Matrix" in _read("global/approval_matrix.md")
    proc = _read("global/ai_review_procedure.md")
    assert "### 10.1 Review Rules" in proc and "### 10.4 SOW Readiness Check" in proc
    assert "## 11. Clause Bank Naming Convention" in _read("global/clause_bank.md")
    assert "## 12. External Comment Examples" in _read("global/external_comments.md")


def test_each_type_gets_only_its_own_playbook_rows():
    nda = _read("nda/playbook_matrix.md")
    assert "NDA-001" in nda and "NDA-011" in nda
    assert not any(other in nda for other in ("MSA-001", "SOW-001", "BAA-001"))
    msa = _read("msa/playbook_matrix.md")
    assert "MSA-028" in msa and "NDA-001" not in msa
    sow = _read("sow/playbook_matrix.md")
    assert "SOW-016" in sow and "A cap on T&M fees does not create a commitment" in sow
    baa = _read("baa/playbook_matrix.md")
    assert "BAA-012" in baa and "45 C.F.R. § 164.504(e)" in baa


@pytest.mark.parametrize("ctype", ["nda", "msa", "sow"])
def test_v11_skills_lose_package_references_and_what_to_deliver_and_keep_their_rules(ctype: str):
    skill = _read(f"{ctype}/SKILL.md")
    for gone in ("## Package references", "## What to deliver", "## Before signature"):
        assert gone not in skill, gone
    for kept in ("## Clause review rules", "## Choose the workflow", "## External comments"):
        assert kept in skill, kept


def test_v11_skills_carry_the_template_positions():
    assert "In a mutual NDA, review the exposure in both directions" in _read("nda/SKILL.md")
    assert "12 times the average monthly amounts" in _read("msa/SKILL.md")


def test_signature_gate_is_the_skills_before_signature():
    nda = _read("nda/signature_gate.md")
    assert "## Before signature" in nda
    assert "DO NOT SEND FOR SIGNATURE." in nda and "Ready for Legal’s final review." in nda
    assert "ready for Legal’s final review" in _read("msa/signature_gate.md")
    sow = _read("sow/signature_gate.md")
    assert "Signature may proceed" in sow and "**Complete**" in sow and "**Open**" in sow


@pytest.mark.parametrize("ctype", TYPES)
def test_every_gate_ends_with_the_placeholder_blocker(ctype: str):
    # Measured 2026-11-27: without it, v1.1 reviews rated blanks Yellow ("business
    # to fill") in 4 of 28 runs; spec §6's contingency. The BAA's v1.0 checklist
    # bullet alone left its signature blocks out in 2 of 13 runs under the v1.1 globals.
    assert _read(f"{ctype}/signature_gate.md").rstrip().endswith(V11_GATE_PLACEHOLDER_BLOCKER)


def test_baa_keeps_its_v10_skill_and_checklist():
    skill = _read("baa/SKILL.md")
    assert "# BAA Review Skill" in skill
    assert "Run the No Signature Checklist in this playbook before the final recommendation." in skill
    gate = _read("baa/signature_gate.md")
    assert "## Automatic blockers" in gate and NO_SIG_PLACEHOLDER_BLOCKER in gate


def test_output_format_is_the_app_owned_file():
    generated = _clean_for_prompt(_read("global/output_format.md")).strip()
    assert generated == _clean_for_prompt(APP_FORMAT.read_text(encoding="utf-8")).strip()
    status_lines = [line for line in generated.splitlines() if line.startswith("Overall status:")]
    assert len(status_lines) == 2
    assert all("the verdict from the signature check at the end of this playbook" in line
               for line in status_lines)
    low = generated.lower()
    assert "### completeness and current wording" in low
    assert "placeholder" in low and "missing context" in low and "quote" in low and "wording" in low


def test_the_app_owned_formats_comments_never_reach_the_prompt():
    assert "App-owned" not in load_bundle(PLAYBOOK, "nda")


def test_placeholder_cue_toggle_drops_the_completeness_lines_and_the_baa_blocker():
    try:
        _run_build({**os.environ, "PLAYBOOK_PLACEHOLDER_CUE": "0"})
        assert "Completeness and current wording" not in _read("global/output_format.md")
        assert NO_SIG_PLACEHOLDER_BLOCKER not in _read("baa/signature_gate.md")
        for ctype in TYPES:
            assert V11_GATE_PLACEHOLDER_BLOCKER not in _read(f"{ctype}/signature_gate.md"), ctype
    finally:
        _run_build()
    assert "Completeness and current wording" in _read("global/output_format.md")


def test_no_bundle_file_links_to_a_file():
    # What reaches the prompt: the generated notice (which names the source path) is
    # stripped at load, so only the legal text is checked.
    for path in PLAYBOOK.rglob("*.md"):
        text = _clean_for_prompt(path.read_text(encoding="utf-8"))
        assert "](" not in text, path
        assert "assets/" not in text and "references/" not in text, path


@pytest.mark.parametrize("ctype", TYPES)
def test_the_signature_gate_is_the_last_thing_the_model_reads(ctype: str):
    bundle = load_bundle(PLAYBOOK, ctype)
    assert bundle.endswith(_CEILING_SUFFIX)
    body = bundle[: -len(_CEILING_SUFFIX)]
    assert body.endswith(_clean_for_prompt(_read(f"{ctype}/signature_gate.md")).strip())


_SKILL = (
    "---\nname: x\n---\n# X\n## Package references\np\n## Shared rules\ns\n"
    "## What to deliver\nw\n## Before signature\ng\n## External comments\ne\n"
)


def test_split_skill_returns_the_skill_without_three_sections_and_the_gate():
    skill, gate = split_skill(_SKILL)
    assert "## Shared rules\ns" in skill and "## External comments\ne" in skill
    for gone in ("Package references", "What to deliver", "Before signature"):
        assert gone not in skill, gone
    assert gate.strip() == "## Before signature\ng"


@pytest.mark.parametrize("broken", [
    _SKILL.replace("## Before signature", "## Before Signature"),
    _SKILL.replace("## What to deliver\nw\n", ""),
    _SKILL + "## Package references\nagain\n",
])
def test_split_skill_fails_loudly_on_a_missing_heading(broken: str):
    with pytest.raises(SystemExit):
        split_skill(broken)


def test_split_playbook_returns_the_title_block_and_twelve_sections():
    title, sections = split_playbook(V11_PLAYBOOK.read_text(encoding="utf-8"))
    assert "Version: 1.1" in title and "## 1." not in title
    assert sorted(sections, key=int) == [str(n) for n in range(1, 13)]
    assert sections["9"].startswith("## 9. Approval Matrix")
    assert "## 10." not in sections["9"]


def test_split_playbook_fails_loudly_on_a_missing_section():
    text = V11_PLAYBOOK.read_text(encoding="utf-8").replace("## 9. Approval Matrix", "## Approval Matrix")
    with pytest.raises(SystemExit):
        split_playbook(text)


def test_split_playbook_fails_loudly_when_a_type_section_holds_other_rows():
    # A reissue that swapped §7 and §8 would give NDA reviews the BAA rows.
    text = V11_PLAYBOOK.read_text(encoding="utf-8")
    with pytest.raises(SystemExit):
        split_playbook(text.replace("| NDA-0", "| BAA-0"))


def test_split_playbook_fails_loudly_when_risk_rating_loses_a_table():
    text = V11_PLAYBOOK.read_text(encoding="utf-8")
    assert "| **Consult** | **When** |\n| --- | --- |\n" in text
    with pytest.raises(SystemExit):
        split_playbook(text.replace("| **Consult** | **When** |\n| --- | --- |\n", ""))


def test_a_file_link_in_any_output_stops_the_build():
    assert_no_file_links({PLAYBOOK / "nda" / "SKILL.md": "no links here"})
    with pytest.raises(SystemExit):
        assert_no_file_links({PLAYBOOK / "nda" / "SKILL.md": "see the [model](assets/model.docx)"})


def test_strip_file_links_keeps_the_label():
    assert (strip_file_links("Use the [Playbook v1.1](../../references/contract-playbook.md) now")
            == "Use the Playbook v1.1 now")


def test_cross_reference_names_both_versions():
    text = CROSSREF.read_text(encoding="utf-8")
    assert "# Playbook Cross-Reference" in text
    for needle in ("v1.1/references/contract-playbook.md", "v1.0", "BAA", "signature_gate.md"):
        assert needle in text, needle


def test_build_is_idempotent():
    """Re-running the script on the same inputs produces byte-identical files."""
    snapshot = {p: p.read_bytes() for p in list(PLAYBOOK.rglob("*.md")) + [CROSSREF]}
    _run_build()
    for p, original in snapshot.items():
        assert p.read_bytes() == original, f"{p} changed on second build"
