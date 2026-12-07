import os
from dotenv import load_dotenv
from google.adk.agents import LlmAgent, SequentialAgent

from .tools import (
    get_semantic_schema_specification,
    inspect_data_source,
    validate_and_save_semantic_layer,
    verify_join_relationship,
)

load_dotenv()
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")

schema_profiler_agent = LlmAgent(
    name="SchemaProfilerAgent",
    model=MODEL,
    description="Profiles only the given CSV folder/file or database connection URL.",
    instruction="""
You are a strict Data Profiler.
Extract the exact `source` path or database URL from the user request.
Call `inspect_data_source(source=...)` immediately.
Do NOT guess or invent any tables, columns, or statistics outside the tool output.
Output a clean, structured summary of every table, row count, column types,
null counts, distinct counts, uniqueness, explicit keys, and sample values.
""",
    tools=[inspect_data_source],
    output_key="raw_profile",
)

relationship_architect_agent = LlmAgent(
    name="RelationshipArchitectAgent",
    model=MODEL,
    description="Discovers and empirically verifies joins and cardinalities across tables.",
    instruction="""
You are a Data Modeling & Join Architect.
Review the profiled schema below:
{raw_profile}

Tasks:
1. Identify the primary key(s) for each table using `explicit_primary_keys` or `is_unique`.
2. Identify every plausible join between tables (based on explicit foreign keys, matching key names like `customer_id` -> `id`, or overlapping sample values).
3. For EVERY candidate join, you MUST call `verify_join_relationship` using the exact `source` from the user request to measure real overlap %, match rate, and cardinality.
4. Keep only joins with meaningful overlap (> 0%) and document any orphan keys or M:N risks.
""",
    tools=[verify_join_relationship],
    output_key="join_graph",
)

semantic_builder_agent = LlmAgent(
    name="SemanticLayerBuilderAgent",
    model=MODEL,
    description="Builds and saves a grounded, complete semantic layer in JSON and YAML.",
    instruction="""
You are a Semantic Layer Architect.
Using ONLY the profiled metadata and verified joins below, build a comprehensive Semantic Layer.

PROFILED SCHEMA:
{raw_profile}

VERIFIED JOINS:
{join_graph}

Workflow:
1. Call `get_semantic_schema_specification()` to see the exact required JSON structure.
2. Build a complete JSON payload containing:
   - `domain_summary` & `source_type` ("csv" or "database")
   - `entities`: classify each table (`fact`, `dimension`, `bridge`, `lookup`), define exact `grain`, `business_name`, `description`, `primary_key`, and classify every column as `identifier`, `dimension`, `time_dimension`, or `measure` with `synonyms` and `default_aggregation` for measures.
   - `joins`: include all verified joins with exact `cardinality`, `recommended_join_type`, and `match_rate_pct`.
   - `metrics`: create meaningful business KPIs using valid SQL expressions grounded ONLY in existing columns.
   - `business_glossary` and `context_notes` (e.g., high-null warnings, orphan keys, join caveats).
3. Call `validate_and_save_semantic_layer(source=..., semantic_json=..., output_dir=...)`.
   If it returns any validation or grounding errors, fix the JSON and call it again until `status == "success"`.
4. Finally, summarize the generated semantic layer and file paths for the user.
""",
    tools=[get_semantic_schema_specification, validate_and_save_semantic_layer],
    output_key="final_summary",
)

root_agent = SequentialAgent(
    name="SemanticLayerPipeline",
    description="Reads a CSV path or database URL and builds a verified semantic layer.",
    sub_agents=[
        schema_profiler_agent,
        relationship_architect_agent,
        semantic_builder_agent,
    ],
)
