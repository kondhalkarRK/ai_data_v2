"""Google ADK 5-Agent Multi-Agent Orchestrator for Semantic Layer & Ontology Creation."""

from __future__ import annotations
import asyncio
import json
import re
from typing import Any, Dict
from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

APP_NAME = "scio_studio"
GEMINI_MODEL = "gemini-2.5-flash"


def _extract_json(raw_text: str) -> Dict[str, Any]:
    cleaned = raw_text.strip()
    ticks = chr(96) * 3
    fence = re.search(ticks + r"(?:json)?\s*([\s\S]*?)\s*" + ticks, cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    return json.loads(cleaned)


def build_adk_pipeline() -> SequentialAgent:
    """Create the 4 specialist LlmAgents orchestrated by a SequentialAgent Coordinator."""

    agent1_reviewer = LlmAgent(
        name="Agent1_SchemaReviewer",
        model=GEMINI_MODEL,
        instruction=(
            "You are Agent 1 (Schema & Data Reviewer). Review all uploaded tables (10-100+), columns, "
            "DDLs, and metadata docs. Classify each table (fact/dimension/bridge/reference), identify primary keys, "
            "and discover BOTH explicit foreign-key joins AND undocumented/missing joins by semantic matching. "
            "Return STRICT JSON with keys: summary, total_tables_analyzed, tables (list of {table_name, "
            "classification, grain, primary_key, summary}), joins (list of {left_table, left_column, "
            "right_table, right_column, cardinality, join_type, source, confidence, rationale}), unlinked_tables."
        ),
        output_key="schema_review_json",
    )

    agent2_semantic = LlmAgent(
        name="Agent2_SemanticArchitect",
        model=GEMINI_MODEL,
        instruction=(
            "You are Agent 2 (Semantic Layer Architect). Using Agent1_SchemaReviewer output in state "
            "{schema_review_json} and the provided domain template (context, business values, keywords, KPIs), "
            "build a governed Semantic Layer. Return STRICT JSON with keys: model_name, domain, version (1), "
            "change_summary, entities (list of {name, source_table, entity_type, primary_key, description, "
            "synonyms, dimensions}), measures (list of {name, entity, aggregation, sql_expression, format, "
            "business_value_tag, description}), join_paths, glossary."
        ),
        output_key="semantic_layer_json",
    )

    agent3_ontology = LlmAgent(
        name="Agent3_OntologyMapper",
        model=GEMINI_MODEL,
        instruction=(
            "You are Agent 3 (Ontology Graph Mapper). Using {schema_review_json} and {semantic_layer_json}, "
            "construct an OWL-style domain ontology map. Return STRICT JSON with keys: namespace, summary, "
            "classes (list of {id, label, category, parent_class, mapped_table, description, data_properties}), "
            "object_properties (list of {id, source, target, predicate, cardinality, description}), axioms."
        ),
        output_key="ontology_map_json",
    )

    agent4_qa = LlmAgent(
        name="Agent4_ValidatorQA",
        model=GEMINI_MODEL,
        instruction=(
            "You are Agent 4 (Validator & QA Auditor). Audit {schema_review_json}, {semantic_layer_json}, and "
            "{ontology_map_json} for join integrity, metric SQL validity, domain alignment, and coverage. "
            "Return STRICT JSON with keys: overall_status (approved|needs_attention|blocked), executive_summary, "
            "passed_count, warning_count, failed_count, checks (list of {id, category, severity, title, "
            "detail, affected_asset, remediation})."
        ),
        output_key="qa_report_json",
    )

    coordinator = SequentialAgent(
        name="CoordinatorOrchestrator",
        sub_agents=[agent1_reviewer, agent2_semantic, agent3_ontology, agent4_qa],
    )
    return coordinator


async def _run_pipeline_async(catalog_text: str, domain_name: str, domain_cfg: Dict[str, Any]) -> Dict[str, Any]:
    pipeline = build_adk_pipeline()
    session_service = InMemorySessionService()
    runner = Runner(app_name=APP_NAME, agent=pipeline, session_service=session_service)

    session = await session_service.create_session(
        app_name=APP_NAME,
        user_id="streamlit_user",
        session_id="session_initial",
    )

    prompt = (
        f"DOMAIN TEMPLATE: {domain_name}\n"
        f"Context: {domain_cfg['business_context']}\n"
        f"Business Values: {', '.join(domain_cfg['business_values'])}\n"
        f"Keywords: {', '.join(domain_cfg['keywords'])}\n"
        f"Canonical KPIs: {', '.join(domain_cfg['canonical_kpis'])}\n\n"
        f"{catalog_text}"
    )

    content = types.Content(role="user", parts=[types.Part(text=prompt)])
    async for _event in runner.run_async(
        user_id="streamlit_user",
        session_id=session.id,
        new_message=content,
    ):
        pass

    final_session = await session_service.get_session(
        app_name=APP_NAME, user_id="streamlit_user", session_id=session.id
    )
    state = final_session.state
    return {
        "schema_review": _extract_json(state["schema_review_json"]),
        "semantic_layer": _extract_json(state["semantic_layer_json"]),
        "ontology_map": _extract_json(state["ontology_map_json"]),
        "qa_report": _extract_json(state["qa_report_json"]),
    }


def run_multi_agent_pipeline(catalog_text: str, domain_name: str, domain_cfg: Dict[str, Any]) -> Dict[str, Any]:
    return asyncio.run(_run_pipeline_async(catalog_text, domain_name, domain_cfg))


async def _upgrade_semantic_async(
    schema_review: Dict[str, Any],
    existing_semantic: Dict[str, Any],
    upgrade_prompt: str,
    domain_name: str,
    domain_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    next_version = int(existing_semantic.get("version", 1)) + 1

    upgrader = LlmAgent(
        name="Agent2_SemanticUpgrader",
        model=GEMINI_MODEL,
        instruction=(
            f"You are Agent 2 (Semantic Layer Architect) upgrading an existing semantic layer to v{next_version}. "
            "Preserve valid existing entities, measures, joins, and glossary terms unless modified by the user prompt. "
            "Return STRICT JSON matching the Semantic Layer schema with updated version and change_summary."
        ),
        output_key="semantic_layer_json",
    )

    ontology_sync = LlmAgent(
        name="Agent3_OntologySync",
        model=GEMINI_MODEL,
        instruction=(
            "You are Agent 3 (Ontology Graph Mapper). Sync the ontology JSON from the upgraded {semantic_layer_json}. "
            "Return STRICT JSON matching the Ontology schema."
        ),
        output_key="ontology_map_json",
    )

    qa_sync = LlmAgent(
        name="Agent4_QaRevalidator",
        model=GEMINI_MODEL,
        instruction=(
            "You are Agent 4 (Validator & QA Auditor). Re-audit {semantic_layer_json} and {ontology_map_json}. "
            "Return STRICT JSON matching the QA report schema."
        ),
        output_key="qa_report_json",
    )

    coordinator = SequentialAgent(
        name="UpgradeOrchestrator",
        sub_agents=[upgrader, ontology_sync, qa_sync],
    )

    session_service = InMemorySessionService()
    runner = Runner(app_name=APP_NAME, agent=coordinator, session_service=session_service)
    session = await session_service.create_session(
        app_name=APP_NAME, user_id="streamlit_user", session_id=f"upgrade_v{next_version}"
    )

    prompt = (
        f"DOMAIN: {domain_name} ({', '.join(domain_cfg['keywords'])})\n"
        f"USER UPGRADE PROMPT: {upgrade_prompt}\n\n"
        f"EXISTING SEMANTIC LAYER:\n{json.dumps(existing_semantic, indent=2)}\n\n"
        f"SCHEMA REVIEW:\n{json.dumps(schema_review, indent=2)}"
    )
    content = types.Content(role="user", parts=[types.Part(text=prompt)])
    async for _event in runner.run_async(
        user_id="streamlit_user", session_id=session.id, new_message=content
    ):
        pass

    final_session = await session_service.get_session(
        app_name=APP_NAME, user_id="streamlit_user", session_id=session.id
    )
    state = final_session.state
    return {
        "semantic_layer": _extract_json(state["semantic_layer_json"]),
        "ontology_map": _extract_json(state["ontology_map_json"]),
        "qa_report": _extract_json(state["qa_report_json"]),
    }


def upgrade_semantic_layer(
    schema_review: Dict[str, Any],
    existing_semantic: Dict[str, Any],
    upgrade_prompt: str,
    domain_name: str,
    domain_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    return asyncio.run(
        _upgrade_semantic_async(schema_review, existing_semantic, upgrade_prompt, domain_name, domain_cfg)
    )
