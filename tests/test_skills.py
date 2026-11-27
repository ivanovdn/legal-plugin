# tests/test_skills.py
"""Tests for skill implementations."""

import importlib
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from langchain_core.messages import ToolMessage

from config import get_settings
from graph.nodes.risk_assessor import _check_citations
from skills.compliance_check import compliance_check
from skills.contract_generation import contract_generation
from skills.contract_review.contract_review import contract_review
from skills.drafting import drafting
from skills.grounding import detect_contract_type
from skills.legal_research import legal_research
from skills.legal_research.edit_parsing import _sanitize_history
from skills.base import (
    _CEILING_PREFIX, _CEILING_SUFFIX, _CHAT_CEILING_PREFIX, _CHAT_CEILING_SUFFIX,
    load_bundle, load_chat_bundle,
)
import skills.grounding as _grounding_module
import skills.legal_research.prompts as _prompts

_MSA_MATRIX = Path(__file__).parent.parent / "skills/contract_review/playbook/msa/playbook_matrix.md"
_PLAYBOOK_ROOT = Path(__file__).parent.parent / "skills/contract_review/playbook"


def _make_state(**overrides):
    base = {
        "request": "test request",
        "user_id": "attorney-1",
        "uploaded_docs": [],
        "task_type": "contract_generation",
        "skill_plan": ["contract_generation"],
        "retrieval_query": "",
        "retrieved_chunks": [],
        "filters": {"client_id": "internal"},
        "messages": [],
        "chat_history": [],
        "llm_response": "",
        "risk_level": "",
        "risk_flags": [],
        "awaiting_review": False,
        "attorney_notes": "",
        "report": {},
        "session_id": "test-sess",
        "checkpoint_ref": "",
        "trace_id": "",
        "review_iterations": 0,
        "report_notes_unincorporated": "",
    }
    base.update(overrides)
    return base


def test_contract_generation_calls_agent(monkeypatch):
    """contract_generation invokes the ReAct agent and sets llm_response."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    from config import get_settings
    get_settings.cache_clear()

    fake_msg = MagicMock()
    fake_msg.content = "Here is the generated contract:\n\n**SERVICE AGREEMENT**\n\nThis Agreement is entered into..."
    fake_agent_result = {"messages": [fake_msg]}

    with patch("skills.contract_generation.contract_generation._build_agent") as mock_build:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = fake_agent_result
        mock_build.return_value = mock_agent

        from skills.contract_generation import contract_generation
        state = _make_state(
            request="Generate a service agreement for Client X",
            filters={"client_id": "client-x", "jurisdiction": "US-DE"},
        )
        result = contract_generation(state)

    assert result["llm_response"] != ""
    assert "SERVICE AGREEMENT" in result["llm_response"]


def test_contract_generation_handles_agent_error(monkeypatch):
    """contract_generation handles agent errors gracefully."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    from config import get_settings
    get_settings.cache_clear()

    with patch("skills.contract_generation.contract_generation._build_agent") as mock_build:
        mock_agent = MagicMock()
        mock_agent.invoke.side_effect = Exception("LLM unavailable")
        mock_build.return_value = mock_agent

        from skills.contract_generation import contract_generation
        state = _make_state(request="Generate a contract")
        result = contract_generation(state)

    assert "Error" in result["llm_response"]


def test_contract_generation_extracts_source_docs(monkeypatch):
    """contract_generation extracts doc_ids from agent messages."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    from config import get_settings
    get_settings.cache_clear()

    tool_msg = ToolMessage(content="Found contract (doc_id: abc12345-6789-0000-1111-222233334444)", tool_call_id="call-1")
    final_msg = MagicMock()
    final_msg.content = "Generated contract based on doc_id: abc12345-6789-0000-1111-222233334444"
    fake_agent_result = {"messages": [tool_msg, final_msg]}

    with patch("skills.contract_generation.contract_generation._build_agent") as mock_build:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = fake_agent_result
        mock_build.return_value = mock_agent

        from skills.contract_generation import contract_generation
        state = _make_state(request="Generate a contract")
        result = contract_generation(state)

    assert len(result["retrieved_chunks"]) > 0
    assert result["retrieved_chunks"][0]["doc_id"] == "abc12345-6789-0000-1111-222233334444"


def test_contract_generation_keeps_readable_doc_ids(monkeypatch):
    """A doc_id that isn't a UUID is collected whole, not dropped.

    The demo contracts in case_history have ids like svc_acme_2022; a hex-only
    pattern found nothing in them, so every turn citing one looked unsourced.
    """
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    tool_msg = ToolMessage(content="[1] Acme Services (doc_id: svc_acme_2022, type: contract, jurisdiction: US)", tool_call_id="call-1")
    final_msg = MagicMock(content="Drafted from the Acme agreement (doc_id: svc_acme_2022).")
    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [tool_msg, final_msg]}

    with patch("skills.contract_generation.contract_generation._build_agent", return_value=fake_agent):
        result = contract_generation(_make_state(request="Generate a contract"))

    assert {c["doc_id"] for c in result["retrieved_chunks"]} == {"svc_acme_2022"}


def test_legal_research_flags_answer_that_omits_a_readable_doc_id(monkeypatch):
    """A readable doc_id must be cited in full for the citation check to pass.

    A hex-only pattern kept just the leading "c" of "circ92-ch1-n1", and "c" is
    in almost any answer, so the check passed whether or not the source was cited.
    """
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    tool_msg = ToolMessage(content="[1] Circular 92 (doc_id: circ92-ch1-n1, type: legislation, jurisdiction: US)", tool_call_id="call-1")
    final_msg = MagicMock(content="Fair use covers criticism and comment.")
    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [tool_msg, final_msg]}

    with patch("skills.legal_research.legal_research._build_agent", return_value=fake_agent):
        result = legal_research(_make_state(request="What does fair use cover?", task_type="research"))

    assert {c["doc_id"] for c in result["retrieved_chunks"]} == {"circ92-ch1-n1"}
    flags = _check_citations(result["llm_response"], result["retrieved_chunks"])
    assert [f["reason"] for f in flags] == [
        "No citation found — response does not reference any retrieved document"
    ]


def test_contract_generation_ignores_doc_ids_only_the_answer_names(monkeypatch):
    """Only search results count as sources; an id the draft names without any
    search having returned it is not a retrieved document."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {
        "messages": [MagicMock(content="Drafted from the Acme agreement (doc_id: made_up_id_42).")]
    }

    with patch("skills.contract_generation.contract_generation._build_agent", return_value=fake_agent):
        result = contract_generation(_make_state(request="Generate a contract"))

    assert result["retrieved_chunks"] == []


def test_legal_research_flags_an_answer_citing_a_doc_id_no_search_returned(monkeypatch):
    """An id the answer names without any search having returned it must not
    satisfy the citation check: the turn has no source and is flagged."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {
        "messages": [MagicMock(content="Per the Acme agreement (doc_id: made_up_id_42), the cap is 2x.")]
    }

    with patch("skills.legal_research.legal_research._build_agent", return_value=fake_agent):
        result = legal_research(_make_state(request="What is the cap?", task_type="research"))

    assert result["retrieved_chunks"] == []
    flags = _check_citations(result["llm_response"], result["retrieved_chunks"])
    assert [f["reason"] for f in flags] == ["No citation possible — no chunks retrieved"]


# --- contract_review ---

def test_contract_review_sets_prompt_and_query():
    """contract_review prepares state for rag_retriever + llm_caller."""
    from skills.contract_review import contract_review
    state = _make_state(
        request="Review the indemnification clauses in our latest NDA",
        task_type="contract_review",
    )
    result = contract_review(state)

    assert result["retrieval_query"] != ""
    assert len(result["messages"]) > 0
    assert result["messages"][0]["role"] == "system"
    assert "clause" in result["messages"][0]["content"].lower()


# --- compliance_check ---

def test_compliance_check_sets_prompt_and_query():
    """compliance_check prepares state for policy verification."""
    from skills.compliance_check import compliance_check
    state = _make_state(
        request="Check if our data retention policy complies with GDPR",
        task_type="compliance",
    )
    result = compliance_check(state)

    assert result["retrieval_query"] != ""
    assert len(result["messages"]) > 0
    assert result["messages"][0]["role"] == "system"
    assert "compliance" in result["messages"][0]["content"].lower()


# --- drafting ---

def test_drafting_sets_prompt_and_query():
    """drafting prepares state for document generation."""
    from skills.drafting import drafting
    state = _make_state(
        request="Draft an NDA for a consulting engagement with Acme Corp",
        task_type="drafting",
        filters={"client_id": "internal", "jurisdiction": "US-DE"},
    )
    result = drafting(state)

    assert result["retrieval_query"] != ""
    assert len(result["messages"]) > 0
    assert result["messages"][0]["role"] == "system"
    assert "draft" in result["messages"][0]["content"].lower()


# --- legal_research ---

def test_legal_research_calls_agent(monkeypatch):
    """legal_research invokes the ReAct agent and sets llm_response."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    from config import get_settings
    get_settings.cache_clear()

    fake_msg = MagicMock()
    fake_msg.content = "Based on the analysis of Contract A (doc_id: d1), the indemnification standard requires..."

    with patch("skills.legal_research.legal_research._build_agent") as mock_build:
        mock_agent = MagicMock()
        mock_agent.invoke.return_value = {"messages": [fake_msg]}
        mock_build.return_value = mock_agent

        from skills.legal_research import legal_research
        state = _make_state(
            request="What are the indemnification standards in Delaware?",
            task_type="research",
        )
        result = legal_research(state)

    assert result["llm_response"] != ""
    assert "legal_research stub" not in result["llm_response"]


def test_legal_research_handles_error(monkeypatch):
    """legal_research handles agent errors gracefully."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    from config import get_settings
    get_settings.cache_clear()

    with patch("skills.legal_research.legal_research._build_agent") as mock_build:
        mock_agent = MagicMock()
        mock_agent.invoke.side_effect = Exception("LLM down")
        mock_build.return_value = mock_agent

        from skills.legal_research import legal_research
        state = _make_state(request="research question")
        result = legal_research(state)

    assert "Error" in result["llm_response"]


# --- chat_history injection into agent skills ---

def test_contract_generation_injects_chat_history_into_agent(monkeypatch):
    """Agent.invoke receives chat_history prepended to the new user message."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    get_settings.cache_clear()

    captured = {}
    fake_agent = MagicMock()
    fake_agent.invoke.side_effect = lambda payload: captured.setdefault("payload", payload) or {
        "messages": [MagicMock(content="DRAFT NDA ...")]
    }

    history = [
        {"role": "user", "content": "Generate NDA for ACME"},
        {"role": "assistant", "content": "DRAFT NDA [...]"},
    ]
    state = _make_state(
        request="Make the term 3 years",
        filters={"client_id": "internal"},
        chat_history=history,
    )

    with patch("skills.contract_generation.contract_generation._build_agent", return_value=fake_agent):
        contract_generation(state)

    sent = captured["payload"]["messages"]
    # Expect history first, then the current user request
    assert sent[0] == history[0]
    assert sent[1] == history[1]
    assert sent[-1]["role"] == "user"
    assert "Make the term 3 years" in sent[-1]["content"]


def test_legal_research_injects_chat_history_into_agent(monkeypatch):
    """Same contract, on the research agent."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    get_settings.cache_clear()

    captured = {}
    fake_agent = MagicMock()
    fake_agent.invoke.side_effect = lambda payload: captured.setdefault("payload", payload) or {
        "messages": [MagicMock(content="Per case A (doc_id: d1)...")]
    }

    history = [
        {"role": "user", "content": "What's the standard cap?"},
        {"role": "assistant", "content": "2x fees in most cases."},
    ]
    state = _make_state(
        request="And for ACME specifically?",
        filters={"client_id": "internal"},
        chat_history=history,
    )

    with patch("skills.legal_research.legal_research._build_agent", return_value=fake_agent):
        legal_research(state)

    sent = captured["payload"]["messages"]
    assert sent[0] == history[0]
    assert sent[1] == history[1]
    assert sent[-1]["role"] == "user"
    assert "ACME" in sent[-1]["content"]


# --- attorney_notes injection into agent skills ---

def test_contract_generation_injects_attorney_notes(monkeypatch):
    """When attorney_notes is set, the agent's user message includes the notes block."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    get_settings.cache_clear()

    captured = {}
    fake_agent = MagicMock()
    fake_agent.invoke.side_effect = lambda payload: (
        captured.setdefault("payload", payload) or
        {"messages": [MagicMock(content="DRAFT v2")]}
    )

    state = _make_state(
        request="Generate a service agreement for Vertex",
        filters={"client_id": "internal"},
        attorney_notes="Add a confidentiality clause; reduce cap to 1.5x.",
    )

    with patch("skills.contract_generation.contract_generation._build_agent", return_value=fake_agent):
        contract_generation(state)

    sent = captured["payload"]["messages"]
    # Final user message must contain both the request and the attorney notes block
    last_user = sent[-1]["content"]
    assert "Vertex" in last_user
    assert "ATTORNEY REVIEW NOTES" in last_user
    assert "confidentiality clause" in last_user


def test_legal_research_injects_attorney_notes(monkeypatch):
    """Same contract for the research agent."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    get_settings.cache_clear()

    captured = {}
    fake_agent = MagicMock()
    fake_agent.invoke.side_effect = lambda payload: (
        captured.setdefault("payload", payload) or
        {"messages": [MagicMock(content="Per case A (doc_id: d1)...")]}
    )

    state = _make_state(
        request="What's the standard cap for SaaS?",
        filters={"client_id": "internal"},
        attorney_notes="Focus on EU jurisdiction precedents only.",
    )

    with patch("skills.legal_research.legal_research._build_agent", return_value=fake_agent):
        legal_research(state)

    sent = captured["payload"]["messages"]
    last_user = sent[-1]["content"]
    assert "ATTORNEY REVIEW NOTES" in last_user
    assert "EU jurisdiction" in last_user


# --- attorney_notes injection into plain skills ---

def test_contract_review_injects_attorney_notes(monkeypatch):
    """contract_review's user message includes the attorney_notes block."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    state = _make_state(
        request="Review this NDA",
        attorney_notes="Pay special attention to clauses 3 and 7.",
    )
    result = contract_review(state)
    last_user = result["messages"][-1]["content"]
    assert "ATTORNEY REVIEW NOTES" in last_user
    assert "clauses 3 and 7" in last_user


def test_compliance_check_injects_attorney_notes(monkeypatch):
    """compliance_check user message includes the attorney_notes block."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    state = _make_state(
        request="Check GDPR compliance",
        attorney_notes="Focus on data-subject rights specifically.",
    )
    result = compliance_check(state)
    last_user = result["messages"][-1]["content"]
    assert "ATTORNEY REVIEW NOTES" in last_user
    assert "data-subject rights" in last_user


def test_drafting_injects_attorney_notes(monkeypatch):
    """drafting user message includes the attorney_notes block."""
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    state = _make_state(
        request="Draft an NDA template",
        attorney_notes="Use the mutual-NDA format.",
    )
    result = drafting(state)
    last_user = result["messages"][-1]["content"]
    assert "ATTORNEY REVIEW NOTES" in last_user
    assert "mutual-NDA" in last_user


def test_extract_proposed_edits_parses_well_formed_block():
    """A single well-formed JSON block is parsed into a structured proposal."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        "Here's a tighter version of the cap.\n"
        "```json\n"
        '{"action": "replace", "target_text": "the fees paid", '
        '"new_text": "2x the fees paid", "rationale": "Aligns with playbook"}\n'
        "```"
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 1
    assert edits[0]["action"] == "replace"
    assert edits[0]["new_text"] == "2x the fees paid"


def test_extract_proposed_edits_parses_multiple_blocks():
    """Multiple JSON blocks yield multiple proposals in order."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        "Two alternatives:\n"
        '```json\n{"action": "replace", "target_text": "X", "new_text": "Y"}\n```\n'
        "Or:\n"
        '```json\n{"action": "insert", "anchor_text": "Section 7", '
        '"position": "after", "new_text": "Force majeure..."}\n```'
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 2
    assert edits[0]["action"] == "replace"
    assert edits[1]["action"] == "insert"
    assert edits[1]["position"] == "after"


def test_extract_proposed_edits_skips_malformed_json():
    """Malformed JSON blocks are logged and skipped, not propagated."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        '```json\n{"action": "replace", "target_text": broken-no-quotes}\n```\n'
        '```json\n{"action": "delete", "target_text": "auto-renew"}\n```'
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 1
    assert edits[0]["action"] == "delete"


def test_extract_proposed_edits_skips_blocks_without_valid_action():
    """JSON blocks without a known action key are skipped."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = '```json\n{"action": "unknown", "target_text": "X"}\n```'
    assert _extract_proposed_edits(prose) == []


def test_extract_proposed_edits_accepts_replace_all_action():
    """replace_all is a valid action — used for 'fill every X' requests."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        '```json\n{"action": "replace_all", "target_text": "Signed by: [__]", '
        '"new_text": "Signed by: John Doe"}\n```'
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 1
    assert edits[0]["action"] == "replace_all"


def test_chat_prompt_never_demonstrates_bundled_targets():
    """Regression guard. The doc-chat prompt must NOT show a target_text that
    stitches table columns with a tab or otherwise bundles fields — the model
    copies whatever the worked example demonstrates, and a tab-joined target
    (e.g. "Signed by: [__]\\tSigned by: Boris…") can't be located by body.search,
    so the edit fails silently with "Couldn't locate this clause."

    Commit fec4085 introduced exactly such an example; 928d462 added replace_all
    but didn't retract it, so the two contradicted and the model picked the
    concrete (broken) example. Lock the prompt against re-introducing a tab.
    """
    from skills.legal_research.prompts import CHAT_SYSTEM_PROMPT

    # The prompt teaches via JSON examples, so the danger is the *escape sequence*
    # \t / \n appearing inside an example target_text (the model copies it, the
    # parsed value becomes a real tab/newline, and body.search can't match it).
    assert "\\t" not in CHAT_SYSTEM_PROMPT      # no tab-joined two-column targets
    assert "\\n" not in CHAT_SYSTEM_PROMPT      # no newline-joined multi-row targets
    assert "replace_all" in CHAT_SYSTEM_PROMPT  # the multi-occurrence path is still taught


def test_chat_prompts_constrain_edit_scope():
    """The doc-chat prompts must tell the model to change ONLY what was asked and
    never overwrite an already-filled field. Without this, the local LLM
    over-reaches — e.g. it overwrote a completed counterparty signature block
    ("Boris Bukengolts") with the requested party's details "to ensure
    consistency", an edit the user never asked for (trace 4b24ca1d). Model-neutral
    correctness guidance, not a scenario-specific worked example."""
    from skills.legal_research.prompts import CHAT_SYSTEM_PROMPT, _JSON_RETRY_SYSTEM

    for prompt in (CHAT_SYSTEM_PROMPT, _JSON_RETRY_SYSTEM):
        low = prompt.lower()
        # Names the constraint and the "already filled" exclusion.
        assert "scope" in low
        assert "already" in low and "fill" in low
        # Does not bury it in a tab/newline-bearing example (the existing guard).
        assert "\\t" not in prompt and "\\n" not in prompt


def test_preference_block_must_be_a_standalone_statement():
    """A stored preference is re-read on future documents by someone with no
    memory of the conversation, so it must be a statement, not an echo.

    Live: "remeber that our client is Sony" produced the preference line
    "remember that our client is Sony", which the attorney approved — and it now
    rides in EVERY prompt as an imperative addressed to nobody
    (`--- ATTORNEY PREFERENCES (USER.md) --- - remember that our client is Sony`).
    """
    from skills.legal_research.prompts import CHAT_SYSTEM_PROMPT

    low = CHAT_SYSTEM_PROMPT.lower()
    assert "standalone" in low
    assert "restatement of the request" in low
    assert "resolve pronouns" in low


def test_chat_prompts_forbid_unsourced_values_in_edits():
    """new_text values must be sourced, not recalled from pretraining.

    Asked only to fill a signature block, the model also invented a counterparty
    address ("Sony Corporation, mailing address at 1-7-1 Konan, Minato-ku, Tokyo
    108-0075, Japan") — Sony's real HQ, supplied by nobody, delivered as a
    one-click Apply into a legal instrument (trace 0f63a143).

    Note the general "Do not invent facts" rule already sat in the conversational
    RULES block and did NOT prevent this, so the constraint is restated where the
    edit path reads it and names the specific fact classes. Model-neutral behavior
    spec; the durable fix is a code-side provenance guard (see docs/roadmap.md).
    """
    from skills.legal_research.prompts import CHAT_SYSTEM_PROMPT, _JSON_RETRY_SYSTEM

    for prompt in (CHAT_SYSTEM_PROMPT, _JSON_RETRY_SYSTEM):
        low = prompt.lower()
        # Ties the constraint to the value written into the document.
        assert "new_text" in low
        # Names the fabricated fact classes seen in the trace.
        assert "address" in low
        assert "registration number" in low or "registered office" in low
        # States that naming a party conveys only the name.
        assert "naming a party" in low


def test_extract_proposed_edits_no_blocks_returns_empty():
    """Prose without any JSON blocks returns an empty list (Q&A turn)."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    assert _extract_proposed_edits("Why is the IP clause risky?") == []
    assert _extract_proposed_edits("") == []


def test_extract_proposed_edits_accepts_array_inside_one_block():
    """Regression: local LLM consolidates multi-location edits into a single
    fenced block whose body is a JSON array. The old parser expected only a
    single dict and silently dropped the array, leaving proposed_edits empty
    even though the model emitted the right structured data."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        'I will replace the placeholder in two locations.\n\n'
        '```json\n'
        '[{"action": "replace", "target_text": "Signed by: [__]", "new_text": "Signed by: John Doe"}, '
        '{"action": "replace", "target_text": "Signed by: [__]", "new_text": "Signed by: John Doe"}]\n'
        '```'
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 2
    assert all(e["action"] == "replace" for e in edits)
    assert all(e["new_text"] == "Signed by: John Doe" for e in edits)


def test_extract_proposed_edits_accepts_stacked_objects_in_one_block():
    """Regression (traces cea50c6b / f15f8a9b): the local LLM stacks several edit
    objects in ONE fenced block separated by newlines ({...}\\n{...}) instead of a
    JSON array. json.loads raises on multiple top-level objects, so the whole
    block was dropped -> empty edits -> the lossy JSON-retry fired and emitted a
    destructive replace_all "[__]". The parser must decode each stacked object."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        "I will update the blank fields.\n\n"
        "```json\n"
        '{"action": "replace", "target_text": "Signed by: [__]", "new_text": "Signed by: Suzy Quatro"}\n'
        '{"action": "replace", "target_text": "Title: [__]", "new_text": "Title: Chief"}\n'
        '{"action": "replace", "target_text": "for and on behalf of [__]", "new_text": "for and on behalf of Acme"}\n'
        "```"
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 3
    assert [e["new_text"] for e in edits] == [
        "Signed by: Suzy Quatro",
        "Title: Chief",
        "for and on behalf of Acme",
    ]


def test_extract_proposed_edits_recovers_from_unescaped_newline_in_string():
    """Local LLMs sometimes line-wrap long string values mid-content, producing
    JSON with a literal newline inside a quoted string (spec-invalid). The
    tolerant parser escapes those raw newlines and recovers the block."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    # Note the LITERAL newline between "Signed by:" and "[__]\\t..." inside
    # the target_text value — this is what the user saw on the second block.
    prose = (
        "I will replace the two instances.\n\n"
        "```json\n"
        '{"action": "replace", "target_text": "...long dots line...\nSigned by:\n[__]\\tSigned by: Boris", '
        '"new_text": "...long dots line...\nSigned by: John Doe\\tSigned by: Boris"}\n'
        "```"
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 1
    assert edits[0]["action"] == "replace"
    assert "John Doe" in edits[0]["new_text"]


def test_tolerant_json_loads_handles_internal_tabs_and_returns():
    """Tab and carriage-return characters inside string values are also escaped."""
    from skills.legal_research.edit_parsing import _tolerant_json_loads

    raw = '{"target": "col1\tcol2\rcol3"}'  # raw \t and \r inside the string
    parsed = _tolerant_json_loads(raw)
    assert parsed is not None
    assert parsed["target"] == "col1\tcol2\rcol3"


def test_extract_proposed_edits_array_with_invalid_entries_filtered():
    """An array containing some invalid entries keeps the valid ones and drops the rest."""
    from skills.legal_research.edit_parsing import _extract_proposed_edits

    prose = (
        '```json\n'
        '[{"action": "replace", "target_text": "X", "new_text": "Y"}, '
        '{"action": "moonwalk", "target_text": "Z"}, '
        '{"action": "insert", "anchor_text": "Sec 7", "position": "after", "new_text": "..."}]\n'
        '```'
    )
    edits = _extract_proposed_edits(prose)
    assert len(edits) == 2
    assert edits[0]["action"] == "replace"
    assert edits[1]["action"] == "insert"


# --- legal_research doc-chat fast path (no ReAct agent when uploaded_docs is present) ---


def test_legal_research_doc_chat_skips_react_agent(monkeypatch):
    """When uploaded_docs is set, the ReAct agent is NOT invoked — direct LLM only.

    The agent path on the local LLM is multi-minute (tool calls × prompt size);
    with the document already attached, the answer is single-step and tool-less.
    """
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    fake_response = MagicMock()
    fake_response.content = "Per Section 4, the cap is 12 months."
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = fake_response

    fake_agent = MagicMock()
    fake_agent.invoke.return_value = {"messages": [MagicMock(content="UNEXPECTED")]}

    with (
        patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm),
        patch("skills.legal_research.legal_research._build_agent", return_value=fake_agent),
    ):
        from skills.legal_research import legal_research
        state = _make_state(
            request="Why is the cap risky?",
            uploaded_docs=[{"text": "Service Agreement.\n\nSection 4. Liability cap is 12 months of fees."}],
            task_type="research",
        )
        result = legal_research(state)

    fake_llm.invoke.assert_called_once()
    fake_agent.invoke.assert_not_called()
    assert "Section 4" in result["llm_response"]
    assert result["retrieved_chunks"] == []


def test_legal_research_doc_chat_extracts_edit_blocks(monkeypatch):
    """A response containing a fenced JSON block populates proposed_edits."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    fake_response = MagicMock()
    fake_response.content = (
        "Tightening the cap to 2x:\n"
        '```json\n{"action": "replace", "target_text": "12 months", "new_text": "2x"}\n```'
    )
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = fake_response

    with patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm):
        from skills.legal_research import legal_research
        state = _make_state(
            request="Tighten the cap to 2x.",
            uploaded_docs=[{"text": "Liability cap is 12 months."}],
        )
        result = legal_research(state)

    assert len(result["proposed_edits"]) == 1
    assert result["proposed_edits"][0]["action"] == "replace"
    assert result["proposed_edits"][0]["new_text"] == "2x"


def test_parse_json_edits_accepts_three_shapes():
    """_parse_json_edits handles the three shapes Ollama's format=json emits:
    {edits: [...]} wrapping, bare array, bare single edit."""
    from skills.legal_research.edit_parsing import _parse_json_edits

    wrapped = '{"edits": [{"action": "replace", "target_text": "X", "new_text": "Y"}]}'
    bare_array = '[{"action": "replace", "target_text": "X", "new_text": "Y"}]'
    bare_single = '{"action": "replace", "target_text": "X", "new_text": "Y"}'

    for raw in (wrapped, bare_array, bare_single):
        edits = _parse_json_edits(raw)
        assert len(edits) == 1
        assert edits[0]["action"] == "replace"


def test_parse_json_edits_rejects_invalid_actions_and_malformed_json():
    """Malformed JSON and entries without a valid action are dropped silently."""
    from skills.legal_research.edit_parsing import _parse_json_edits

    assert _parse_json_edits("not json at all") == []
    assert _parse_json_edits('{"edits": "not a list"}') == []
    assert _parse_json_edits('{"edits": [{"action": "frobnicate"}]}') == []
    assert _parse_json_edits('{"action": "unknown", "target_text": "X"}') == []


def test_legal_research_retries_when_edit_promise_lacks_block(monkeypatch):
    """When the LLM promises an edit in prose but emits no JSON block, the
    skill re-prompts ONCE via a separate format=json LLM and merges the
    resulting edits into state. format=json is structurally forced JSON
    output — no more 'I will replace…' hand-waving without action."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    first = MagicMock()
    first.content = (
        'I will replace the placeholder "Signed by: [__]" with "Signed by: John Doe" '
        "in two locations within the document."
    )
    retry = MagicMock()
    retry.content = (
        '{"edits": [{"action": "replace", "target_text": "Signed by: [__]\\t",'
        ' "new_text": "Signed by: John Doe\\t"}]}'
    )
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = first
    fake_json_llm = MagicMock()
    fake_json_llm.invoke.return_value = retry

    with (
        patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm),
        patch("skills.legal_research.legal_research._build_json_llm", return_value=fake_json_llm),
    ):
        from skills.legal_research import legal_research
        state = _make_state(
            request="take every blank Signed by: [__] and fill with John Doe",
            uploaded_docs=[{"text": "Signed by: [__]\tSigned by: Boris"}],
        )
        result = legal_research(state)

    # Conversational LLM ran once; JSON-mode LLM ran once for the retry.
    fake_llm.invoke.assert_called_once()
    fake_json_llm.invoke.assert_called_once()
    # The retry's edit landed on state.
    assert len(result["proposed_edits"]) == 1
    assert result["proposed_edits"][0]["new_text"].startswith("Signed by: John Doe")


def test_legal_research_does_not_retry_when_block_already_present(monkeypatch):
    """If the first response already contains a JSON block, no retry happens."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    response = MagicMock()
    response.content = (
        "Filling the placeholder:\n"
        '```json\n{"action": "replace", "target_text": "X", "new_text": "Y"}\n```'
    )
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = response

    with patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm):
        from skills.legal_research import legal_research
        state = _make_state(
            request="Replace X with Y.",
            uploaded_docs=[{"text": "X here."}],
        )
        legal_research(state)

    assert fake_llm.invoke.call_count == 1


def test_edit_promise_detector_matches_past_tense():
    """The detector must match 'I have replaced...' too — without this, the
    retry path never fires when the local LLM uses past tense and the user
    sees a confident lie ('I have replaced…') with no actual edit."""
    from skills.legal_research.edit_parsing import _looks_like_edit_promise

    # Past-tense forms — the original \breplace\b regex missed these.
    assert _looks_like_edit_promise(
        'I have replaced the placeholder "Signed by: [__]" with "Signed by: John Doe"'
    )
    assert _looks_like_edit_promise("I've inserted a force majeure clause after Section 7.")
    assert _looks_like_edit_promise("I have deleted the auto-renewal language.")
    assert _looks_like_edit_promise("I have filled all the placeholders.")

    # Present / future forms — these always worked, keep them green.
    assert _looks_like_edit_promise(
        'I will replace "Signed by: [__]" with "Signed by: John Doe".'
    )
    assert _looks_like_edit_promise("I am going to insert a clause here.")
    assert _looks_like_edit_promise("I'll delete that section.")


def test_edit_promise_detector_skips_qa_and_unrelated():
    """The detector must NOT match pure Q&A or unrelated mentions of edit verbs."""
    from skills.legal_research.edit_parsing import _looks_like_edit_promise

    # Pure Q&A
    assert not _looks_like_edit_promise("Per Section 4, the cap is 12 months of fees.")
    assert not _looks_like_edit_promise("The IP clause is risky because it assigns ownership.")
    # Discussing concepts without claiming to do anything
    assert not _looks_like_edit_promise("Replacing the cap would require legal review.")
    assert not _looks_like_edit_promise("")
    # False-positive guards: noun forms shouldn't trigger
    assert not _looks_like_edit_promise("The replacement clause is in Section 9.")
    assert not _looks_like_edit_promise("The editor of this contract approved it.")


def test_legal_research_retries_on_past_tense_promise(monkeypatch):
    """Regression for the user-reported case: 'I have replaced...' must
    trigger the retry path. Before the regex fix this was a silent failure."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    first = MagicMock()
    first.content = (
        'I have replaced the placeholder "Signed by: [__]" with "Signed by: John Doe" '
        "in the signature block at the end of the document."
    )
    retry = MagicMock()
    retry.content = '{"edits": [{"action": "replace", "target_text": "Signed by: [__]", "new_text": "Signed by: John Doe"}]}'
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = first
    fake_json_llm = MagicMock()
    fake_json_llm.invoke.return_value = retry

    with (
        patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm),
        patch("skills.legal_research.legal_research._build_json_llm", return_value=fake_json_llm),
    ):
        from skills.legal_research import legal_research
        state = _make_state(
            request="Fill the Signed by placeholder with John Doe.",
            uploaded_docs=[{"text": "Signed by: [__]"}],
        )
        result = legal_research(state)

    fake_llm.invoke.assert_called_once()
    fake_json_llm.invoke.assert_called_once()
    assert len(result["proposed_edits"]) == 1


def test_legal_research_does_not_retry_on_pure_qa(monkeypatch):
    """A Q&A response with no edit promise must not trigger a retry."""
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    response = MagicMock()
    response.content = "Section 5 caps liability at 12 months of fees. That's the standard position."
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = response

    with patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm):
        from skills.legal_research import legal_research
        state = _make_state(
            request="Why is the cap risky?",
            uploaded_docs=[{"text": "Liability cap: 12 months."}],
        )
        result = legal_research(state)

    assert fake_llm.invoke.call_count == 1
    assert result["proposed_edits"] == []


def test_legal_research_resets_proposed_edits_each_turn(monkeypatch):
    """A turn that produces no edit block clears the prior turn's proposal.

    Without this reset, a stale edit from the previous turn would still appear
    on the frontend, which would re-apply it (or confuse the lawyer).
    """
    monkeypatch.setenv("LLM_MODEL", "qwen3.6:latest")
    monkeypatch.setenv("QDRANT_VECTOR_DIM", "768")
    get_settings.cache_clear()

    fake_response = MagicMock()
    fake_response.content = "Just answering — no edit needed."
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = fake_response

    stale_edit = [{"action": "replace", "target_text": "X", "new_text": "Y"}]
    with patch("skills.legal_research.legal_research._build_llm", return_value=fake_llm):
        from skills.legal_research import legal_research
        state = _make_state(
            request="Why is X risky?",
            uploaded_docs=[{"text": "Some doc."}],
            proposed_edits=stale_edit,
        )
        result = legal_research(state)

    assert result["proposed_edits"] == []


# --- contract_review: per-type playbook bundle + type detection ---


_NDA_SAMPLE = (
    "MUTUAL NON-DISCLOSURE AGREEMENT\n\n"
    "This Mutual Non-Disclosure Agreement is entered into between ACME and Trinetix.\n"
    "Each party may disclose confidential information.\n"
)
_MSA_SAMPLE = (
    "MASTER SERVICES AGREEMENT\n\n"
    "This Master Services Agreement governs the engagement between Client and Trinetix.\n"
    "All Services shall be governed by an SOW issued under this MSA.\n"
)
_SOW_SAMPLE = (
    "STATEMENT OF WORK\n\n"
    "This Statement of Work is issued under the Master Services Agreement dated...\n"
    "Project scope: design a new web portal.\n"
)
_BAA_SAMPLE = (
    "BUSINESS ASSOCIATE AGREEMENT\n\n"
    "This BAA is entered into pursuant to HIPAA between Covered Entity and Trinetix.\n"
    "The parties handle Protected Health Information (PHI).\n"
)
# An MSA that heavily references SOWs — reproduces the real-trace mis-detect
# (the 4000-char flat count picked SOW; the title says MSA). See audit Dimension 7.
_MSA_REFERENCES_SOW_SAMPLE = (
    "MASTER SERVICE AGREEMENT\n\n"
    "This Master Service Agreement (the \"MSA\") is made by and between Client and Trinetix.\n"
    + ("Each SOW issued under this MSA defines the Services. The SOW prevails over the MSA "
       "for scope. Refer to the applicable SOW. A separate SOW or Statement of Work governs "
       "deliverables. ") * 6
)


def test_detect_contract_type_nda():
    t, ambig = detect_contract_type(_NDA_SAMPLE)
    assert t == "nda" and not ambig


def test_detect_contract_type_msa():
    t, ambig = detect_contract_type(_MSA_SAMPLE)
    assert t == "msa" and not ambig


def test_detect_contract_type_sow():
    t, ambig = detect_contract_type(_SOW_SAMPLE)
    assert t == "sow" and not ambig


def test_detect_contract_type_baa():
    t, ambig = detect_contract_type(_BAA_SAMPLE)
    assert t == "baa" and not ambig


def test_detect_contract_type_msa_with_heavy_sow_references():
    """Regression: an MSA that cites SOWs more than itself must still detect msa."""
    t, ambig = detect_contract_type(_MSA_REFERENCES_SOW_SAMPLE)
    assert t == "msa", f"expected msa, got {t}"
    assert not ambig


def test_detect_contract_type_defaults_to_nda_on_unknown():
    """No-pattern-matches doc returns (nda, ambiguous=True)."""
    t, ambig = detect_contract_type("Random business text without any contract keywords.")
    assert t == "nda" and ambig


def test_contract_review_sets_contract_type_detected():
    """The skill stores the detected type on state for downstream surfacing."""
    state = _make_state(
        request="Review this contract.",
        uploaded_docs=[{"text": _MSA_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)
    assert result["contract_type_detected"] == "msa"


def test_contract_review_loads_per_type_bundle_in_system_prompt():
    """The system prompt is the assembled playbook bundle for the detected type.

    Verifies a representative slice of each bundle section is present and the
    per-type SKILL.md matches the detected type.
    """
    state = _make_state(
        request="Review this NDA.",
        uploaded_docs=[{"text": _NDA_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)
    sys_msg = result["messages"][0]["content"]

    # Ceiling wrap
    assert sys_msg.startswith("STRICT INSTRUCTION")
    assert "PLAYBOOK END" in sys_msg
    # Global sections
    assert "## 2. Core Contracting Principles" in sys_msg
    assert "## 3. Risk Rating and Escalation System" in sys_msg
    assert "## 9. Approval Matrix" in sys_msg
    assert "# Required Final Output Format" in sys_msg
    assert "## 10. AI Review Procedure" in sys_msg
    # Per-type pieces (NDA)
    assert "NDA-001" in sys_msg  # from the NDA clause matrix
    assert "## 7. NDA / Mutual NDA Playbook" in sys_msg
    # No-signature gate language is present
    assert "DO NOT SEND FOR SIGNATURE" in sys_msg


def test_contract_review_msa_loads_msa_matrix():
    """An MSA-shaped doc loads MSA-001, not NDA-001."""
    state = _make_state(
        request="Review this MSA.",
        uploaded_docs=[{"text": _MSA_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)
    sys_msg = result["messages"][0]["content"]
    assert "## 5. Master Service Agreement Playbook" in sys_msg
    assert "MSA-001" in sys_msg
    assert "## 7. NDA / Mutual NDA Playbook" not in sys_msg


# --- contract_review: governing-MSA attachment (SOW-vs-MSA) ---

def _patch_msa(monkeypatch, value):
    """Patch get_parent_msa on the grounding module (attach_parent_msa calls it)."""
    monkeypatch.setattr(_grounding_module, "get_parent_msa", value)


def test_contract_review_sow_attaches_governing_msa(monkeypatch):
    _patch_msa(monkeypatch, lambda client_id, **kw: ("Model MSA", "MSA LIABILITY CAP = 12 MONTHS FEES."))
    state = _make_state(
        request="Review this contract.",
        uploaded_docs=[{"text": _SOW_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)

    assert result["contract_type_detected"] == "sow"
    user_msg = result["messages"][-1]["content"]
    assert "--- GOVERNING MSA (Model MSA) ---" in user_msg
    assert "MSA LIABILITY CAP = 12 MONTHS FEES." in user_msg
    # The comparison directive is the LAST system message (most-recent instruction).
    assert result["messages"][-2]["role"] == "system"
    assert "GOVERNING MSA COMPARISON" in result["messages"][-2]["content"]


def test_msa_directive_disclaims_truncation_as_a_defect():
    """A truncated MSA excerpt must not be reported as a defective MSA.

    `msa_max_chars` cut a 73 152-char MSA to 33%, and the review flagged our own
    mid-sentence cut as a flaw in the MSA. The marker written by
    `grounding.attach_parent_msa` ("[MSA truncated to N chars for review]") was
    present but the directive never said what to do with it. Structural and
    model-neutral — it defers to rule 3 (treat the MSA as silent) rather than
    stating any legal position, so SKILL.md stays the ceiling.
    """
    from skills.contract_review.contract_review import _MSA_COMPARISON_DIRECTIVE

    low = _MSA_COMPARISON_DIRECTIVE.lower()
    assert "truncat" in low
    assert "excerpt" in low
    # Says a cut is our artifact, not an MSA defect.
    assert "never a defect" in low
    # Routes the out-of-excerpt case back to the existing "MSA is silent" rule.
    assert "silent" in low


def test_chat_msa_note_also_disclaims_truncation():
    """The CHAT path needs the same disclaimer as the review path — and it is
    the path the bug was actually observed on.

    Trace 85533de4 (`query:research`, a doc_chat turn) reported our own
    mid-sentence cut as a gap in the MSA. The review path's
    `_MSA_COMPARISON_DIRECTIVE` does not reach doc-chat, which builds its MSA
    grounding from `_CHAT_MSA_NOTE`; trace 6053bba2 confirmed the truncation
    marker was present with no accompanying instruction. Both paths share
    `grounding.attach_parent_msa`, so both need the rule.
    """
    from skills.legal_research.prompts import _CHAT_MSA_NOTE

    low = _CHAT_MSA_NOTE.lower()
    assert "excerpt" in low
    assert "truncat" in low
    assert "never a defect" in low
    assert "silent" in low          # routes out-of-excerpt back to the existing rule


def test_contract_review_sow_standalone_when_no_msa(monkeypatch):
    _patch_msa(monkeypatch, lambda client_id, **kw: None)
    state = _make_state(
        request="Review this contract.",
        uploaded_docs=[{"text": _SOW_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)

    user_msg = result["messages"][-1]["content"]
    assert "GOVERNING MSA" not in user_msg
    sys_contents = [m["content"] for m in result["messages"] if m["role"] == "system"]
    assert not any("GOVERNING MSA COMPARISON" in c for c in sys_contents)
    # Standalone review still built: playbook + output constraints + user.
    assert len(result["messages"]) == 3


def test_contract_review_nda_does_not_attach_msa(monkeypatch):
    called = {"n": 0}

    def _spy(client_id, **kw):
        called["n"] += 1
        return ("X", "Y")

    _patch_msa(monkeypatch, _spy)
    state = _make_state(
        request="Review this NDA.",
        uploaded_docs=[{"text": _NDA_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)

    assert called["n"] == 0  # never looked up for a non-SOW
    assert "GOVERNING MSA" not in result["messages"][-1]["content"]


def test_contract_review_truncates_oversized_msa(monkeypatch):
    big = "Z" * 30000
    _patch_msa(monkeypatch, lambda client_id, **kw: ("Big MSA", big))
    state = _make_state(
        request="Review this contract.",
        uploaded_docs=[{"text": _SOW_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)

    user_msg = result["messages"][-1]["content"]
    assert "[MSA truncated to 24000 chars for review]" in user_msg
    assert ("Z" * 30000) not in user_msg  # full text not injected


def test_contract_review_msa_lookup_error_reviews_standalone(monkeypatch):
    def _boom(client_id, **kw):
        raise RuntimeError("qdrant down")

    _patch_msa(monkeypatch, _boom)
    state = _make_state(
        request="Review this contract.",
        uploaded_docs=[{"text": _SOW_SAMPLE}],
        task_type="contract_review",
    )
    result = contract_review(state)  # must NOT raise

    assert result["contract_type_detected"] == "sow"
    assert "GOVERNING MSA" not in result["messages"][-1]["content"]


def test_load_bundle_raises_on_unknown_type(tmp_path):
    from skills.base import load_bundle
    import pytest

    with pytest.raises(ValueError, match="Unknown contract_type"):
        load_bundle(tmp_path, "lease")


def test_load_bundle_raises_on_missing_bundle_file(tmp_path):
    """If the playbook directory is empty, load_bundle reports which file is missing."""
    from skills.base import load_bundle
    import pytest

    with pytest.raises(FileNotFoundError, match="Bundle file missing"):
        load_bundle(tmp_path, "nda")


def test_load_bundle_is_deterministic():
    """Repeated calls with the same inputs return byte-identical output (caching/audit)."""
    from pathlib import Path
    from skills.base import load_bundle

    playbook_root = Path(__file__).resolve().parent.parent / "skills" / "contract_review" / "playbook"
    first = load_bundle(playbook_root, "nda")
    second = load_bundle(playbook_root, "nda")
    assert first == second


def test_load_bundle_strips_generated_notices():
    """The assembled prompt must not carry the build-time HTML-comment notices
    (`<!-- GENERATED by ... -->`). They stay in the files on disk for humans but
    are noise to the LLM. Real content must survive. See docs/output_format_conflict.md."""
    from pathlib import Path
    from skills.base import load_bundle

    playbook_root = Path(__file__).resolve().parent.parent / "skills" / "contract_review" / "playbook"
    for ctype in ("nda", "msa", "sow", "baa"):
        bundle = load_bundle(playbook_root, ctype)
        assert "<!--" not in bundle, f"{ctype}: HTML comment leaked into prompt"
        assert "GENERATED by" not in bundle, f"{ctype}: generated-notice leaked into prompt"
        assert "# Review Summary" in bundle  # real content still present
        assert "No Signature" in bundle


def test_doc_chat_injects_stored_review(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")

    captured = {}

    class FakeResp:
        content = "Per the prior review, the IP clause is the risk."

    def fake_traced_invoke(llm, messages, name="doc_chat"):
        captured["messages"] = messages
        return FakeResp()

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke", fake_traced_invoke)
    monkeypatch.setattr(ctx, "load_latest_review",
                        lambda document_id: {"markdown": "# Review\nIP clause is risky."})

    state = _make_state(
        request="expand on the IP risk you flagged", task_type="research",
        uploaded_docs=[{"text": "MUTUAL NDA\n\nbody"}], document_id="doc-1",
    )
    lr.legal_research(state)

    contents = "\n".join(m["content"] for m in captured["messages"] if m["role"] == "system")
    assert "PRIOR REVIEW" in contents
    assert "IP clause is risky" in contents

    # Verify message ordering: CHAT_SYSTEM_PROMPT first, PRIOR REVIEW somewhere
    # after it (Task 9 inserts playbook between them), then chat_history and user
    # message. This is load-bearing for prefix-caching.
    msgs = captured["messages"]
    system_indices = [i for i, m in enumerate(msgs) if m["role"] == "system"]
    assert len(system_indices) >= 2, f"Expected at least 2 system messages, got {len(system_indices)}"
    assert msgs[system_indices[0]]["content"] == lr.CHAT_SYSTEM_PROMPT
    # PRIOR REVIEW must appear in some system message after CHAT_SYSTEM_PROMPT.
    prior_review_indices = [i for i in system_indices if "PRIOR REVIEW" in msgs[i]["content"]]
    assert prior_review_indices, "PRIOR REVIEW not found in any system message"
    assert prior_review_indices[0] > system_indices[0], "PRIOR REVIEW must come after CHAT_SYSTEM_PROMPT"
    # All system messages precede the first non-system (chat_history / user) message.
    first_non_system = min(i for i, m in enumerate(msgs) if m["role"] != "system")
    assert system_indices[-1] < first_non_system


def test_doc_chat_degrades_when_review_load_fails(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")

    class FakeResp:
        content = "answer"

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke", lambda llm, messages, name="doc_chat": FakeResp())
    def _boom(document_id):
        raise RuntimeError("redis/postgres down")
    monkeypatch.setattr(ctx, "load_latest_review", _boom)

    state = _make_state(
        request="summarize", task_type="research",
        uploaded_docs=[{"text": "MUTUAL NDA\n\nbody"}], document_id="doc-1",
    )
    out = lr.legal_research(state)
    assert out["memory_degraded"] is True
    assert out["llm_response"] == "answer"   # still answers


def test_doc_chat_no_document_id_no_degradation(monkeypatch):
    """When document_id is empty string, no review load occurs, no degradation flag."""
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")

    class FakeResp:
        content = "answer"

    called = {"load": 0}
    def _load(document_id):
        called["load"] += 1
        return None
    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke", lambda llm, messages, name="doc_chat": FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", _load)

    state = _make_state(
        request="summarize", task_type="research",
        uploaded_docs=[{"text": "MUTUAL NDA\n\nbody"}], document_id="",
    )
    out = lr.legal_research(state)
    assert out["llm_response"] == "answer"
    assert out.get("memory_degraded", False) is False
    assert called["load"] == 0  # load_latest_review was not called


def test_doc_chat_attaches_playbook_and_msa_ordered(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")

    captured = {}

    class FakeResp:
        content = "answer"

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": captured.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda document_id: None)
    monkeypatch.setattr(ctx, "detect_contract_type", lambda text: ("sow", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ctype: "PLAYBOOK_BUNDLE_TEXT")
    monkeypatch.setattr(ctx, "attach_parent_msa",
                        lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY_TEXT"))

    state = _make_state(
        request="does this SOW conflict with the MSA?", task_type="research",
        uploaded_docs=[{"text": "STATEMENT OF WORK\n\nbody"}],
        filters={"client_id": "internal"}, document_id="doc-1",
    )
    lr.legal_research(state)

    msgs = captured["messages"]
    joined = "\n".join(m["content"] for m in msgs)
    assert "PLAYBOOK_BUNDLE_TEXT" in joined
    assert "MSA_BODY_TEXT" in joined
    # Question is LAST and the document precedes it inside that message.
    assert msgs[-1]["role"] == "user"
    assert msgs[-1]["content"].index("STATEMENT OF WORK") < msgs[-1]["content"].index("does this SOW conflict")
    # Grounding precedes the user turn (cache-friendly ordering).
    assert joined.index("PLAYBOOK_BUNDLE_TEXT") < joined.index("does this SOW conflict")


def test_doc_chat_no_msa_for_nda(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")

    class FakeResp:
        content = "answer"

    seen = {}
    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": seen.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda document_id: None)
    monkeypatch.setattr(ctx, "detect_contract_type", lambda text: ("nda", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ctype: "NDA_BUNDLE")
    def _no_msa_for_nda(text, client_id, max_chars):
        raise AssertionError("attach_parent_msa must not be called for an NDA")
    monkeypatch.setattr(ctx, "attach_parent_msa", _no_msa_for_nda)

    state = _make_state(
        request="why is this risky?", task_type="research",
        uploaded_docs=[{"text": "MUTUAL NDA\n\nbody"}],
        filters={"client_id": "internal"}, document_id="doc-2",
    )
    lr.legal_research(state)
    assert "NDA_BUNDLE" in "\n".join(m["content"] for m in seen["messages"])


# --- A SOW chat with no MSA available gets the firm's MSA positions -------------
# Pilot turn e9a92775 (2026-11-03): "this is a standalone SOW with no supporting
# MSA, advise on the provisions of MSA that should be included". The prompt held
# the SOW playbook and not one MSA row, so the model wrote MSA terms from its own
# knowledge, and the attorney applied all 8 of its edits. These tests run the REAL
# type detection and playbook files; only the model, the stored review and the
# MSA lookup are faked.

_STANDALONE_SOW = (
    "STATEMENT OF WORK\n\n"
    "This Statement of Work is entered into by Client and Trinetix Inc.\n"
    "Limitation of Liability: Aggregate Cap. Liability is capped at the fees paid.\n"
)
_MSA_QUESTION = (
    "this is a standalone SOW with no supporting MSA, advise on the provisions "
    "of MSA that should be included in this SOW"
)


def _no_msa(text, client_id, max_chars):
    return None


def _run_sow_chat(monkeypatch, *, msa_lookup, text=_STANDALONE_SOW, request=_MSA_QUESTION):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")
    captured = {}

    class FakeResp:
        content = "answer"

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": captured.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda document_id: None)
    monkeypatch.setattr(ctx, "attach_parent_msa", msa_lookup)
    state = _make_state(
        request=request, task_type="research", uploaded_docs=[{"text": text}],
        filters={"client_id": "internal"}, document_id="doc-sow",
    )
    out = lr.legal_research(state)
    return captured["messages"], out


def _system_text(messages):
    return "\n".join(m["content"] for m in messages if m["role"] == "system")


def test_sow_chat_with_no_msa_available_is_given_the_firms_msa_positions(monkeypatch):
    msgs, _ = _run_sow_chat(monkeypatch, msa_lookup=_no_msa)
    system = _system_text(msgs)
    assert "MSA-025 Liability cap" in system
    assert "### Limitation of liability" in system
    assert "MSA-025" not in msgs[-1]["content"]


def test_sow_chat_whose_msa_lookup_fails_is_still_given_the_msa_positions(monkeypatch):
    def lookup_fails(text, client_id, max_chars):
        raise RuntimeError("qdrant unreachable")

    msgs, _ = _run_sow_chat(monkeypatch, msa_lookup=lookup_fails)
    assert "MSA-025 Liability cap" in _system_text(msgs)


def test_sow_chat_with_an_msa_on_file_gets_that_msa_and_not_the_positions(monkeypatch):
    msgs, _ = _run_sow_chat(
        monkeypatch, msa_lookup=lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY_TEXT"),
    )
    system = _system_text(msgs)
    assert "MSA_BODY_TEXT" in system
    assert "MSA-025" not in system


def test_nda_chat_is_not_given_the_msa_positions(monkeypatch):
    def must_not_look_up(text, client_id, max_chars):
        raise AssertionError("no MSA lookup for an NDA")

    msgs, out = _run_sow_chat(
        monkeypatch, msa_lookup=must_not_look_up,
        text="MUTUAL NON-DISCLOSURE AGREEMENT\n\nThe parties agree to keep information confidential.\n",
        request="should we soften the confidentiality clause?",
    )
    assert "MSA-025" not in _system_text(msgs)
    assert out["llm_response"] == "answer"


def test_sow_answer_with_no_msa_available_opens_with_a_note_saying_so(monkeypatch):
    _, out = _run_sow_chat(monkeypatch, msa_lookup=_no_msa)
    assert out["llm_response"].startswith(_prompts.NO_MSA_ANSWER_NOTE)
    assert out["llm_response"].endswith("answer")


def test_sow_answer_with_an_msa_on_file_carries_no_note(monkeypatch):
    _, out = _run_sow_chat(
        monkeypatch, msa_lookup=lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY_TEXT"),
    )
    assert out["llm_response"] == "answer"


def test_sow_breakdown_counts_the_msa_positions_as_playbook(monkeypatch):
    _, with_positions = _run_sow_chat(monkeypatch, msa_lookup=_no_msa)
    _, with_msa = _run_sow_chat(
        monkeypatch, msa_lookup=lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY_TEXT"),
    )
    def playbook_chars(out):
        return next(p["chars"] for p in out["context_breakdown"]["parts"] if p["key"] == "playbook")

    grown = playbook_chars(with_positions) - playbook_chars(with_msa)
    assert grown >= 10_000  # the MSA matrix alone is ~13.7k characters


def test_msa_positions_hold_every_matrix_row_and_the_clause_rules():
    positions = _grounding_module.load_msa_positions()
    rows = re.findall(r"^\| (MSA-\d{3})", _MSA_MATRIX.read_text(encoding="utf-8"), re.M)
    assert len(rows) > 20
    assert [r for r in rows if r not in positions] == []
    # v1.1's MSA skill has no "Source position"; its clause rules state the model's positions.
    assert "## Clause review rules" in positions
    assert "### Limitation of liability" in positions


def test_msa_positions_leave_out_the_msa_review_procedure():
    # The MSA skill's own procedure (choose a workflow, ratings, approvals, inputs,
    # its gate and external comments) would compete with the SOW playbook the turn
    # is already following.
    positions = _grounding_module.load_msa_positions()
    for heading in ("## Choose the workflow", "## Shared review rules", "## Risk ratings",
                    "## Approval owners", "## Confirm the inputs", "## External comments",
                    "## Before signature"):
        assert heading not in positions, heading


def test_replayed_history_drops_the_no_msa_note():
    replayed = _sanitize_history([
        {"role": "assistant", "content": _prompts.NO_MSA_ANSWER_NOTE + "\n\nThe cap is 12 months."},
    ])
    assert replayed == [{"role": "assistant", "content": "The cap is 12 months."}]


# The Trinetix SOW template's preamble names its MSA (SOW rule 1: "pursuant to
# and subject to the MSA"). Wording follows the template; no client text.
_SOW_UNDER_AN_MSA = (
    "STATEMENT OF WORK No. [Number]\n\n"
    "This Statement of Work (the “SOW”), effective as of [Month] [Date], [Year], is made "
    "pursuant to and subject to the Master Service Agreement dated [Month] [Date], [Year] "
    "(the “MSA”) between the Client and the Vendor.\n"
    "Limitation of Liability: as set out in the MSA.\n"
)


def test_sow_chat_with_no_msa_quotes_the_sows_own_sentence_naming_one(monkeypatch):
    msgs, _ = _run_sow_chat(monkeypatch, msa_lookup=_no_msa, text=_SOW_UNDER_AN_MSA)
    assert (
        'This SOW names an MSA: "This Statement of Work (the “SOW”), effective as of '
        "[Month] [Date], [Year], is made pursuant to and subject to the Master Service Agreement "
        'dated [Month] [Date], [Year] (the “MSA”) between the Client and the Vendor." '
        "No copy of that MSA is available to you"
    ) in _system_text(msgs)


def test_no_msa_note_tells_the_model_to_draft_an_msa_term_when_asked(monkeypatch):
    # Without it qwen3.6 refused "Add a limitation of liability clause to this
    # SOW per the firm's position": the note's "a SOW normally relies on its MSA
    # for those terms" read as "do not put them in a SOW" (replay, 2026-11-25).
    msgs, _ = _run_sow_chat(monkeypatch, msa_lookup=_no_msa)
    assert ("When the user asks for an MSA-level term to be added to this SOW, "
            "draft it from these positions.") in _system_text(msgs)


def test_sow_chat_naming_no_msa_quotes_nothing(monkeypatch):
    msgs, _ = _run_sow_chat(monkeypatch, msa_lookup=_no_msa)   # _STANDALONE_SOW names no MSA
    system = _system_text(msgs)
    assert "This SOW names an MSA" not in system
    assert "MSA-025 Liability cap" in system


def test_sow_chat_with_an_msa_on_file_quotes_nothing(monkeypatch):
    msgs, _ = _run_sow_chat(
        monkeypatch, msa_lookup=lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY_TEXT"),
        text=_SOW_UNDER_AN_MSA,
    )
    assert "This SOW names an MSA" not in _system_text(msgs)


# Thinking for grounded chat (2026-11-25): a turn that gets the playbook reasons
# first; plain Q&A stays on the fast model. The two builders are faked apart.
_NDA_TEXT = "MUTUAL NON-DISCLOSURE AGREEMENT\n\nThe parties agree to keep information confidential.\n"


def _run_chat_seeing_the_model(monkeypatch, request, *, think_setting=None, reasoning="", playbook_fails=False,
                               thinking_answers_nothing=False, seen=None):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")
    used = {}
    seen = seen if seen is not None else {}

    class Resp:
        def __init__(self, llm):
            empty = thinking_answers_nothing and llm == "THINKING"
            self.content = "" if empty else f"answer from {llm}"
            self.additional_kwargs = {"reasoning_content": reasoning}

    def invoke(llm, messages, name="doc_chat"):
        used.setdefault("llm", llm)
        seen.setdefault("calls", []).append((llm, name))
        return Resp(llm)

    monkeypatch.setattr(lr, "_build_llm", lambda: "FAST")
    monkeypatch.setattr(lr, "_build_thinking_llm", lambda: "THINKING")
    monkeypatch.setattr(lr, "traced_invoke", invoke)
    monkeypatch.setattr(lr, "record_degradation",
                        lambda code, announced, detail=None: seen.setdefault("degradations", []).append((code, announced)))
    monkeypatch.setattr(ctx, "load_latest_review", lambda document_id: None)
    if playbook_fails:
        def broken(ctype):
            raise FileNotFoundError("bundle missing")
        monkeypatch.setattr(ctx, "load_chat_playbook", broken)
    if think_setting is not None:
        monkeypatch.setenv("CHAT_THINK_GROUNDED", think_setting)
    get_settings.cache_clear()
    try:
        state = _make_state(request=request, task_type="research", uploaded_docs=[{"text": _NDA_TEXT}],
                            filters={"client_id": "internal"}, document_id="doc-nda")
        out = lr.legal_research(state)
    finally:
        get_settings.cache_clear()
    return used["llm"], out


def test_grounded_chat_uses_the_thinking_model(monkeypatch):
    used, _ = _run_chat_seeing_the_model(monkeypatch, "should we soften the confidentiality clause?")
    assert used == "THINKING"


def test_plain_question_stays_on_the_fast_model(monkeypatch):
    used, _ = _run_chat_seeing_the_model(monkeypatch, "who signs?")
    assert used == "FAST"


def test_grounded_chat_with_thinking_switched_off_stays_fast(monkeypatch):
    used, _ = _run_chat_seeing_the_model(monkeypatch, "should we soften the confidentiality clause?",
                                         think_setting="false")
    assert used == "FAST"


def test_grounded_question_whose_playbook_failed_to_load_stays_fast(monkeypatch):
    used, _ = _run_chat_seeing_the_model(monkeypatch, "should we soften the confidentiality clause?",
                                         playbook_fails=True)
    assert used == "FAST"


def test_an_empty_thinking_answer_falls_back_to_the_fast_model_once(monkeypatch):
    seen = {}
    _, out = _run_chat_seeing_the_model(monkeypatch, "should we soften the confidentiality clause?",
                                        thinking_answers_nothing=True, seen=seen)
    assert seen["calls"] == [("THINKING", "doc_chat"), ("FAST", "doc_chat_fast_fallback")]
    assert out["llm_response"] == "answer from FAST"
    assert seen["degradations"] == [("thinking_empty_answer", False)]


def test_a_thinking_answer_is_not_asked_again(monkeypatch):
    seen = {}
    _run_chat_seeing_the_model(monkeypatch, "should we soften the confidentiality clause?", seen=seen)
    assert seen["calls"] == [("THINKING", "doc_chat")]
    assert "degradations" not in seen


def test_the_models_reasoning_never_reaches_the_answer(monkeypatch):
    _, out = _run_chat_seeing_the_model(monkeypatch, "should we soften the confidentiality clause?",
                                        reasoning="PRIVATE CHAIN OF THOUGHT")
    assert out["llm_response"] == "answer from THINKING"


def test_thinking_model_is_built_from_the_think_settings(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    monkeypatch.setenv("OLLAMA_NUM_PREDICT_CHAT_THINK", "7777")
    monkeypatch.setenv("CHAT_THINK_TEMPERATURE", "0.9")
    monkeypatch.setenv("CHAT_THINK_TOP_P", "0.85")
    monkeypatch.setenv("CHAT_THINK_TOP_K", "15")
    get_settings.cache_clear()
    lr._llm_cache.pop("chat_think", None)
    try:
        llm = lr._build_thinking_llm.__wrapped__()
        assert (llm.reasoning, llm.temperature, llm.top_p, llm.top_k, llm.num_predict) == (True, 0.9, 0.85, 15, 7777)
        assert llm.num_ctx == get_settings().ollama_num_ctx
        assert lr._build_llm().reasoning is False      # the fast path is untouched
    finally:
        lr._llm_cache.pop("chat_think", None)
        get_settings.cache_clear()


def test_thinking_defaults_are_the_measured_ones():
    s = get_settings()
    assert s.chat_think_grounded is True
    assert (s.chat_think_temperature, s.chat_think_top_p, s.chat_think_top_k) == (1.0, 0.95, 20)
    assert s.ollama_num_predict_chat_think > 6143        # the most thinking measured on the 2026-11-25 replay


# Prompt audit 2026-11-25: chat reused the REVIEW wrapper, whose "no output
# formats beyond the playbook … produce ONLY what the playbook instructs"
# forbade the chat's json edit blocks (gpt-oss answered with a full review;
# qwen3.6 refused to draft a clause).
def test_chat_bundle_is_the_review_bundle_under_the_chat_wrapper():
    for ctype in ("nda", "msa", "sow", "baa"):
        review = load_bundle(_PLAYBOOK_ROOT, ctype)
        chat = load_chat_bundle(_PLAYBOOK_ROOT, ctype)
        body = review[len(_CEILING_PREFIX):-len(_CEILING_SUFFIX)]
        assert review == _CEILING_PREFIX + body + _CEILING_SUFFIX
        assert chat == _CHAT_CEILING_PREFIX + body + _CHAT_CEILING_SUFFIX
        assert "produce ONLY what the playbook above instructs" not in chat
        assert "output formats beyond what the playbook specifies" not in chat


def test_sow_chat_wraps_the_playbook_for_chat(monkeypatch):
    msgs, _ = _run_sow_chat(monkeypatch, msa_lookup=_no_msa)
    system = _system_text(msgs)
    assert _CHAT_CEILING_PREFIX in system
    assert "# Trinetix SOW Skill" in system
    assert "produce ONLY what the playbook above instructs" not in system


def test_contract_review_keeps_the_review_wrapper(monkeypatch):
    _patch_msa(monkeypatch, lambda client_id, **kw: None)
    state = _make_state(request="Review this contract.", uploaded_docs=[{"text": _SOW_SAMPLE}],
                        task_type="contract_review")
    systems = [m["content"] for m in contract_review(state)["messages"] if m["role"] == "system"]
    playbook = next(c for c in systems if "# Trinetix SOW Skill" in c)
    assert playbook.startswith(_CEILING_PREFIX)
    assert playbook.endswith(_CEILING_SUFFIX)


def test_bundles_carry_no_skill_frontmatter():
    # Each SKILL.md's name/description block leaked into all four bundles:
    # the build notice above it hid it from the frontmatter strip.
    titles = {"nda": "# Trinetix NDA Skill", "msa": "# Trinetix MSA Skill",
              "sow": "# Trinetix SOW Skill", "baa": "# BAA Review Skill"}
    for ctype, title in titles.items():
        bundle = load_bundle(_PLAYBOOK_ROOT, ctype)
        assert "\nname: " not in bundle, ctype
        assert "\ndescription: " not in bundle, ctype
        assert title in bundle, ctype


def test_chat_rules_keep_edit_text_to_contract_language_and_legal_terms_to_the_playbook():
    # Prompt audit 2026-11-25: a memo inserted as contract text (trace 28f1e291),
    # governing law taken from a party's office address (139251ec), and
    # carve-outs the position does not list (13c44a72).
    for prompt in (_prompts.CHAT_SYSTEM_PROMPT, _prompts._JSON_RETRY_SYSTEM):
        low = prompt.lower()
        assert "contract language only" in low
        assert "governing law" in low and "approved fallback" in low
        assert "not a source for it" in low or "never a place or number taken from elsewhere" in low
    assert "DRAFTING TO THE FIRM'S POSITION" in _prompts.CHAT_SYSTEM_PROMPT
    assert "plain text" in _prompts.CHAT_SYSTEM_PROMPT


def test_doc_chat_caps_document_not_grounding(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")
    from config import get_settings
    monkeypatch.setenv("CHAT_CONTEXT_MAX_CHARS", "2000")
    monkeypatch.setenv("CHAT_CONDITIONAL_GROUNDING", "false")
    get_settings.cache_clear()

    captured = {}

    class FakeResp:
        content = "answer"
        # Lets message_usage() (observability/tracing.py) extract real numbers,
        # so this test can assert token_usage the same way it asserts
        # context_truncated — on values, not just truthiness.
        usage_metadata = {"input_tokens": 500, "output_tokens": 20, "total_tokens": 520}

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": captured.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda document_id: None)
    monkeypatch.setattr(ctx, "detect_contract_type", lambda text: ("sow", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ctype: "PLAYBOOK")
    monkeypatch.setattr(ctx, "attach_parent_msa",
                        lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY"))

    big_doc = "STATEMENT OF WORK\n\n" + ("clause text " * 1000)   # ~12k chars
    state = _make_state(
        request="summarize", task_type="research",
        uploaded_docs=[{"text": big_doc}], filters={"client_id": "internal"},
        document_id="doc-1",
    )
    lr.legal_research(state)
    get_settings.cache_clear()

    # The headline fix: legal_research.py:186 must actually ROUTE _cap_chat_context's
    # result onto state, not just call it. Assert on the real values (not mere
    # truthiness) so reverting that line's `state["context_truncated"] = ` back to a
    # bare call (dropping the assignment) is caught here — dropping it would leave
    # `context_truncated` at whatever legal_research seeded it to (None), which is
    # exactly what a passing-but-blind assertion would fail to notice.
    truncation = state["context_truncated"]
    assert truncation is not None
    assert truncation["kept_pct"] < 100
    assert truncation["doc_chars"] == len(big_doc)
    assert truncation["kept_chars"] < truncation["doc_chars"]

    assert state["token_usage"] == {
        "input": 500, "output": 20, "total": 520, "unit": "TOKENS",
    }

    # The breakdown must report what was SENT, not what was asked for. Its document
    # line has to match the POST-truncation size, or the counter in the pane
    # contradicts the truncation notice sitting directly beside it. Asserting the
    # VALUE (not mere presence) is what catches a wiring change that passes the wrong
    # number through — mutation-proved: forcing doc_chars=0 in _run_doc_chat left the
    # entire suite green before this assertion existed.
    breakdown = state["context_breakdown"]
    assert breakdown is not None
    parts = {p["key"]: p for p in breakdown["parts"]}
    assert parts["document"]["chars"] == truncation["kept_chars"]
    assert parts["document"]["chars"] < len(big_doc)
    assert parts["playbook"]["chars"] == len("PLAYBOOK")
    assert breakdown["total_chars"] == sum(p["chars"] for p in breakdown["parts"])
    assert breakdown["budget_chars"] == 2000        # the CHAT_CONTEXT_MAX_CHARS set above

    total = sum(len(m["content"]) for m in captured["messages"])
    # Fixed grounding (system prompt + playbook + MSA note) is never cut — the
    # budget only controls how much DOCUMENT survives. Measure the grounding
    # that was actually assembled rather than hardcoding an overhead: the old
    # constant was calibrated to a ~4370-char CHAT_SYSTEM_PROMPT and broke the
    # moment the truncation and preference rules legitimately grew it, failing a
    # test about the cap for a reason that had nothing to do with the cap.
    grounding = sum(len(m["content"]) for m in captured["messages"] if m["role"] == "system")
    assert total - grounding <= 2000 + 600   # 600 = user-message wrappers + request
    joined = "\n".join(m["content"] for m in captured["messages"])
    assert "PLAYBOOK" in joined and "MSA_BODY" in joined   # grounding preserved
    assert "[document truncated" in joined                 # doc was the one cut
    get_settings.cache_clear()


def test_doc_chat_breakdown_reports_the_untruncated_document(monkeypatch):
    """The counter's document line must carry the real size when nothing was cut.

    Deliberately a SEPARATE fixture from the truncation test above: there the budget
    is smaller than the grounding, so kept_chars is 0 and an assertion comparing the
    two passes whether the wiring is right or wrong. Here the whole context fits
    (~19,900 chars against a 40,000 budget), so the document part must equal the
    document's real length — which a wiring bug passing 0, or passing the pre-cap
    value when it should pass the post-cap one, cannot satisfy.
    """
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")
    from config import get_settings
    monkeypatch.setenv("CHAT_CONTEXT_MAX_CHARS", "40000")
    monkeypatch.setenv("CHAT_CONDITIONAL_GROUNDING", "false")
    get_settings.cache_clear()

    class FakeResp:
        content = "answer"
        usage_metadata = {"input_tokens": 500, "output_tokens": 20, "total_tokens": 520}

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke", lambda llm, messages, name="doc_chat": FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda document_id: None)
    monkeypatch.setattr(ctx, "detect_contract_type", lambda text: ("sow", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ctype: "PLAYBOOK")
    monkeypatch.setattr(ctx, "attach_parent_msa",
                        lambda text, client_id, max_chars: ("Model MSA", "MSA_BODY"))

    big_doc = "STATEMENT OF WORK\n\n" + ("clause text " * 1000)
    state = _make_state(
        request="summarize", task_type="research",
        uploaded_docs=[{"text": big_doc}], filters={"client_id": "internal"},
        document_id="doc-1",
    )
    lr.legal_research(state)
    get_settings.cache_clear()

    assert state["context_truncated"] is None, "fixture must NOT truncate, or the assertion below goes vacuous"
    breakdown = state["context_breakdown"]
    assert breakdown is not None
    parts = {p["key"]: p for p in breakdown["parts"]}
    assert parts["document"]["chars"] == len(big_doc)
    assert parts["playbook"]["chars"] == len("PLAYBOOK")
    assert breakdown["budget_chars"] == 40000
    assert breakdown["total_chars"] == sum(p["chars"] for p in breakdown["parts"])


def test_doc_chat_breakdown_reports_real_compressible_history(monkeypatch):
    """The Condense control's whole existence depends on this number reaching the report.

    can_compact requires compressible_messages > 0, so a wiring bug that always passes
    0 makes the control never appear — the feature's entry point silently dead, with a
    green suite. Mutation-proved: replacing the call with a literal 0 left all 583
    tests passing before this test existed. The count must therefore be asserted as a
    real, non-zero value, not merely present.
    """
    from memory.conversation_store import append_turn
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx_mod = importlib.import_module("skills.legal_research.context")
    from config import get_settings
    monkeypatch.setenv("CHAT_CONTEXT_MAX_CHARS", "40000")
    monkeypatch.setenv("CHAT_CONDITIONAL_GROUNDING", "false")
    get_settings.cache_clear()

    for i in range(10):
        append_turn("doc-comp", "attorney-1", f"q{i}", f"a{i}")   # 20 messages

    class FakeResp:
        content = "answer"
        usage_metadata = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke", lambda llm, messages, name="doc_chat": FakeResp())
    monkeypatch.setattr(ctx_mod, "load_latest_review", lambda document_id: None)
    monkeypatch.setattr(ctx_mod, "detect_contract_type", lambda text: ("nda", False))
    monkeypatch.setattr(ctx_mod, "load_chat_playbook", lambda ctype: "PLAYBOOK")

    state = _make_state(
        request="summarize", task_type="research",
        uploaded_docs=[{"text": "SHORT NDA BODY"}],
        document_id="doc-comp",
    )
    lr.legal_research(state)
    keep = get_settings().compaction_keep_recent_messages
    get_settings.cache_clear()

    assert state["context_breakdown"]["compressible_messages"] == 20 - keep


# --- num_ctx wiring (context-window pin) ---


def test_build_llm_sets_num_ctx(monkeypatch):
    """_build_llm must forward ollama_num_ctx to ChatOllama so Ollama uses the
    correct context window instead of its small default (~4096 tokens).
    qwen3.6 supports 262k; we pin a project-level default of 131072 to match the
    window the inference server actually loads — a mismatch in either direction
    forces a 4.7s model reload."""
    lr = importlib.import_module("skills.legal_research.legal_research")
    from config import get_settings
    monkeypatch.setenv("OLLAMA_NUM_CTX", "12345")
    get_settings.cache_clear()
    lr._llm_cache.clear()
    llm = lr._build_llm()
    assert getattr(llm, "num_ctx", None) == 12345
    lr._llm_cache.clear()
    get_settings.cache_clear()


def test_build_json_llm_sets_num_ctx(monkeypatch):
    """_build_json_llm must also forward ollama_num_ctx — it is the retry LLM
    used when the main LLM emits an edit promise without a JSON block."""
    lr = importlib.import_module("skills.legal_research.legal_research")
    from config import get_settings
    monkeypatch.setenv("OLLAMA_NUM_CTX", "8192")
    get_settings.cache_clear()
    lr._llm_cache.clear()
    llm = lr._build_json_llm()
    assert getattr(llm, "num_ctx", None) == 8192
    lr._llm_cache.clear()
    get_settings.cache_clear()


def test_all_num_ctx_sites_read_the_same_setting(monkeypatch):
    """All three consumers must read settings.ollama_num_ctx — one field, no drift.

    If any site acquired its own constant or its own config field, a request
    could go out with a num_ctx different from the resident model's, and Ollama
    reloads the model on ANY mismatch, in either direction (measured 4.7s for a
    24GB model on Spark). The three existing per-site tests would each still
    pass in that world; this one would not.
    """
    import httpx
    from config import get_settings
    from graph.nodes import llm_caller as caller

    lr = importlib.import_module("skills.legal_research.legal_research")
    sentinel = 54321
    monkeypatch.setenv("OLLAMA_NUM_CTX", str(sentinel))
    get_settings.cache_clear()
    lr._llm_cache.clear()
    try:
        assert getattr(lr._build_llm(), "num_ctx", None) == sentinel
        assert getattr(lr._build_json_llm(), "num_ctx", None) == sentinel

        captured: dict = {}

        class _Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"message": {"content": "ok"}}

        def _fake_post(url, json=None, timeout=None):
            captured.update(json or {})
            return _Resp()

        monkeypatch.setattr(httpx, "post", _fake_post)
        caller.llm_caller(
            {"request": "q", "task_type": "contract_review", "retrieved_chunks": []}
        )
        assert captured["options"]["num_ctx"] == sentinel
    finally:
        lr._llm_cache.clear()
        get_settings.cache_clear()


def test_prior_review_block_strips_suggested_redlines(monkeypatch):
    """The prior-review block injected into doc-chat must NOT include the
    'Suggested Redlines / Fallbacks' section — carrying it forward primes the
    model to re-propose those edits on a pure Q&A turn (smoke-test: user asked
    "who signs for Trinetix?" and received an unsolicited signature-fill edit).

    All other sections must be preserved so recall still works.
    """
    ctx = importlib.import_module("skills.legal_research.context")

    review_md = (
        "# Review Summary\nOverall risky.\n\n"
        "# Key Findings\n| IP clause | Red | ambiguous ownership |\n\n"
        "# Suggested Redlines / Fallbacks\n"
        '| Signature | Fill "Signed by: [__]" with the counterparty name |\n\n'
        "# Business Questions\nWho is the client entity?\n"
    )
    monkeypatch.setattr(ctx, "load_latest_review", lambda doc_id: {"markdown": review_md})
    state = _make_state(uploaded_docs=[{"text": "STATEMENT OF WORK\n\nbody"}], document_id="doc-1")
    block = ctx._load_prior_review_block(state, "STATEMENT OF WORK\n\nbody")
    # Analysis kept (recall still works):
    assert "Key Findings" in block
    assert "IP clause" in block
    assert "Business Questions" in block   # section AFTER redlines is preserved
    # The edit-priming section is gone:
    assert "Suggested Redlines" not in block
    assert 'Fill "Signed by' not in block


# --- Task 12: conditional grounding gate ---


def test_needs_grounding_positive_cases():
    ctx = importlib.import_module("skills.legal_research.context")
    for q in [
        "soften the indemnity clause",
        "does this SOW conflict with the MSA?",
        "why is the IP clause risky?",
        "what is the effective date in the MSA?",
        "rewrite the liability cap to 2x",
        "is this termination notice period acceptable?",
    ]:
        assert ctx._needs_grounding(q) is True, q


def test_needs_grounding_negative_cases():
    ctx = importlib.import_module("skills.legal_research.context")
    for q in [
        "who is the signatory for Trinetix?",
        "what is the effective date?",
        "when does the project start?",
        "what is the billing model?",
        "who is signy from trinetix side?",
        "is the billing transparent about fees?",
    ]:
        assert ctx._needs_grounding(q) is False, q


def test_doc_chat_lean_path_skips_playbook_and_msa(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")

    captured = {}

    class FakeResp:
        content = "Boris Bukengolts signs for Trinetix."

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": captured.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda doc_id: {"markdown": "# Key Findings\nIP clause Red."})
    # These return real, detectable content rather than raising: _build_chat_grounding
    # wraps its body in a blanket `except Exception`, so a raise here would be
    # swallowed silently and could never fail the test either way (that was the
    # bug in this test — proven by forcing `attach = True` in _run_doc_chat: the
    # old raising-lambda version of this test still passed). Returning content
    # that would show up in the assembled messages lets the assertion below
    # actually detect over-grounding.
    monkeypatch.setattr(ctx, "detect_contract_type", lambda t: ("sow", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ct: "PLAYBOOK_BUNDLE")
    monkeypatch.setattr(ctx, "attach_parent_msa", lambda *a, **k: ("Model MSA", "MSA_BODY"))

    state = _make_state(request="who is signy from trinetix side?", task_type="research",
                        uploaded_docs=[{"text": "STATEMENT OF WORK\n\nSigned by: Boris Bukengolts"}],
                        filters={"client_id": "internal"}, document_id="doc-1")
    lr.legal_research(state)
    joined = "\n".join(m["content"] for m in captured["messages"])
    assert "Key Findings" in joined          # prior review STILL injected (recall preserved)
    assert "STATEMENT OF WORK" in joined      # document still present
    assert captured["messages"][-1]["role"] == "user"   # question still last
    assert "PLAYBOOK" not in joined           # grounding NOT built on the lean path


def test_doc_chat_grounded_path_attaches_playbook(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")
    captured = {}

    class FakeResp:
        content = "answer"

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": captured.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda doc_id: None)
    monkeypatch.setattr(ctx, "detect_contract_type", lambda t: ("sow", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ct: "PLAYBOOK_BUNDLE")
    monkeypatch.setattr(ctx, "attach_parent_msa", lambda *a, **k: ("Model MSA", "MSA_BODY"))
    state = _make_state(request="does this SOW conflict with the MSA?", task_type="research",
                        uploaded_docs=[{"text": "STATEMENT OF WORK\n\nbody"}],
                        filters={"client_id": "internal"}, document_id="doc-1")
    lr.legal_research(state)
    joined = "\n".join(m["content"] for m in captured["messages"])
    assert "PLAYBOOK_BUNDLE" in joined and "MSA_BODY" in joined


def test_conditional_grounding_toggle_off_always_attaches(monkeypatch):
    lr = importlib.import_module("skills.legal_research.legal_research")
    ctx = importlib.import_module("skills.legal_research.context")
    from config import get_settings
    monkeypatch.setenv("CHAT_CONDITIONAL_GROUNDING", "false")
    get_settings.cache_clear()
    captured = {}

    class FakeResp:
        content = "answer"

    monkeypatch.setattr(lr, "_build_llm", lambda: object())
    monkeypatch.setattr(lr, "traced_invoke",
                        lambda llm, messages, name="doc_chat": captured.update(messages=messages) or FakeResp())
    monkeypatch.setattr(ctx, "load_latest_review", lambda doc_id: None)
    monkeypatch.setattr(ctx, "detect_contract_type", lambda t: ("sow", False))
    monkeypatch.setattr(ctx, "load_chat_playbook", lambda ct: "PLAYBOOK_BUNDLE")
    monkeypatch.setattr(ctx, "attach_parent_msa", lambda *a, **k: ("Model MSA", "MSA_BODY"))
    # A plain factual question that would NOT trigger the gate:
    state = _make_state(request="who signs?", task_type="research",
                        uploaded_docs=[{"text": "STATEMENT OF WORK\n\nbody"}],
                        filters={"client_id": "internal"}, document_id="doc-1")
    lr.legal_research(state)
    get_settings.cache_clear()
    joined = "\n".join(m["content"] for m in captured["messages"])
    assert "PLAYBOOK_BUNDLE" in joined   # toggle off → attached despite non-triggering question
# --- _cap_chat_context truncation reporting ---


def test_cap_chat_context_returns_none_when_within_budget(monkeypatch):
    """Nothing cut -> None, so callers can distinguish 'fine' from 'truncated'.

    Must be None rather than a zero-truncation dict: the pane renders on
    truthiness, and a dict would fire the notice on every healthy turn.
    """
    from skills.legal_research import context as ctx

    monkeypatch.setattr(ctx, "get_settings", lambda: SimpleNamespace(chat_context_max_chars=10_000))
    doc = "x" * 100
    messages = [{"role": "user", "content": doc}]
    assert ctx._cap_chat_context(messages, doc, "q") is None


def test_cap_chat_context_reports_what_it_cut(monkeypatch):
    """Overflow -> the real numbers, so the attorney can be told how much is missing."""
    from skills.legal_research import context as ctx

    monkeypatch.setattr(ctx, "get_settings", lambda: SimpleNamespace(chat_context_max_chars=1_000))
    doc = "x" * 5_000
    messages = [{"role": "system", "content": "y" * 500}, {"role": "user", "content": doc}]
    result = ctx._cap_chat_context(messages, doc, "q")

    assert result is not None
    assert result["doc_chars"] == 5_000
    assert 0 < result["kept_chars"] < 5_000
    assert result["kept_pct"] == result["kept_chars"] * 100 // 5_000
    # The document really was shortened in place, not merely reported on.
    assert len(messages[-1]["content"]) < 5_000 + 200


def test_cap_chat_context_reports_zero_pct_when_document_fully_dropped(monkeypatch):
    """max(0, ...) can reduce the document to nothing; that must report 0%, not crash.

    This is the worst case and the one most worth naming: the turn proceeds and
    answers legal questions having seen none of the contract.
    """
    from skills.legal_research import context as ctx

    monkeypatch.setattr(ctx, "get_settings", lambda: SimpleNamespace(chat_context_max_chars=10))
    doc = "x" * 5_000
    messages = [{"role": "system", "content": "y" * 9_000}, {"role": "user", "content": doc}]
    result = ctx._cap_chat_context(messages, doc, "q")

    assert result is not None
    assert result["kept_chars"] == 0
    assert result["kept_pct"] == 0


def test_legal_research_resets_context_truncated_each_turn(monkeypatch):
    """A prior turn's truncation flag must not leak into a clean turn.

    Same reasoning as the existing proposed_edits reset: the pane would show a
    stale 'I could only read 58%' notice on a turn where the whole document fit.
    """
    # MUST be importlib, NOT `from skills.legal_research import legal_research`.
    # __init__.py re-exports the FUNCTION over the submodule, so that form binds
    # a function object: monkeypatch.setattr would set attributes on the function
    # (silently doing nothing) and lr.legal_research(state) would AttributeError.
    # Verified: type=<class 'function'>, hasattr(lr,'legal_research')=False.
    lr = importlib.import_module("skills.legal_research.legal_research")

    monkeypatch.setattr(lr, "_extract_uploaded_text", lambda state: "")
    monkeypatch.setattr(lr, "_run_kb_research", lambda state: ("answer", [], set()))
    state = {
        "request": "q",
        "context_truncated": {"doc_chars": 1, "kept_chars": 0, "kept_pct": 0},
        "token_usage": {"input": 1, "output": 1, "total": 2, "unit": "TOKENS"},
    }
    result = lr.legal_research(state)
    assert result["context_truncated"] is None
    assert result["token_usage"] is None
