"""Vary terms and language; do not patch a single car name or question."""

import uuid

import pytest

from app.core.config import Industry, Settings
from app.semantic.service import SemanticService
from app.services.chat.conversation_memory import (
    empty_memory,
    resolve_incoming_message,
    set_pending_clarification,
)
from app.services.chat.non_data_handlers import approved_definition_terms


@pytest.fixture(scope="module")
def pack():
    return SemanticService(Settings(_env_file=None))._load_pack(Industry.AUTOMOTIVE)


@pytest.mark.parametrize(
    "question",
    [
        "How is revenue defined?",
        "How is ASP calculated?",
        "What does revenue mean?",
        "Define units sold",
        "What is ASP?",
        "Revenue definition",
        "Formula for ASP",
        "Please explain revenue",
        "What is the difference between revenue and units sold?",
    ],
)
def test_approved_definition_phrasing(pack, question):
    assert approved_definition_terms(question, pack)


@pytest.mark.parametrize(
    "question",
    [
        "What is revenue by region in 2026?",
        "Explain revenue and show units in 2026",
        "How is revenue changing by month?",
        "What is the capital of France?",
        "Define units sold and create a report",
        "What caused the revenue decline?",
    ],
)
def test_definition_fast_path_does_not_swallow_analytical_clauses(pack, question):
    assert not approved_definition_terms(question, pack)


@pytest.mark.parametrize(
    "question",
    [
        "Which month had lowest revenue and which region contributed most?",
        "Show units by model in 2026",
        "Compare revenue for Toyota and Tata in 2025",
        "How is revenue defined?",
        "Create a report for last month",
        "Find the top dealers",
        "Hello",
        "Thanks",
    ],
)
def test_fresh_question_replaces_old_pending_state(question):
    memory = empty_memory(user_id=uuid.uuid4(), conversation_id=uuid.uuid4())
    set_pending_clarification(
        memory, original_question="Show net profit margin for 2026", clarifies="unsupported"
    )
    effective, combined = resolve_incoming_message(memory, question)
    assert effective == question and not combined and memory.pending is None


@pytest.mark.parametrize("reply", ["Revenue", "Units sold", "2026", "Last quarter", "Only West"])
def test_short_slot_replies_keep_the_original_request(reply):
    memory = empty_memory(user_id=uuid.uuid4(), conversation_id=uuid.uuid4())
    set_pending_clarification(
        memory, original_question="Compare approved models", clarifies="Which scope?"
    )
    effective, combined = resolve_incoming_message(memory, reply)
    assert combined and effective == "Compare approved models " + reply
