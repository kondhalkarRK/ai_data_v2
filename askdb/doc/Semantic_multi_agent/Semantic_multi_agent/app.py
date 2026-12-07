"""Streamlit UI for the Semantic & Ontology Multi-Agent Studio (Google ADK)."""

import json
import os
import pandas as pd
import streamlit as st
import yaml

from domain_templates import DOMAIN_TEMPLATES
from parsers import parse_uploaded_files, serialize_catalog
from agents import run_multi_agent_pipeline, upgrade_semantic_layer

st.set_page_config(page_title="Scio Studio (ADK)", layout="wide")
st.title("Scio Studio")
st.caption("Powered by Google ADK (Coordinator + Reviewer + Semantic Architect + Ontology Mapper + QA Auditor)")

if not os.environ.get("GEMINI_API_KEY"):
    st.warning("Set GEMINI_API_KEY in your environment before running agents.")

with st.sidebar:
    st.header("Domain Template")
    domain_name = st.selectbox("Industry Domain", list(DOMAIN_TEMPLATES.keys()))
    tpl = DOMAIN_TEMPLATES[domain_name]
    ctx = st.text_area("Business Context", value=tpl["business_context"], height=120)
    kw_str = st.text_input("Domain Keywords (comma-separated)", value=", ".join(tpl["keywords"]))
    vals_str = st.text_input("Business Values (comma-separated)", value=", ".join(tpl["business_values"]))

    active_domain_cfg = {
        "subtitle": tpl["subtitle"],
        "business_context": ctx,
        "keywords": [k.strip() for k in kw_str.split(",") if k.strip()],
        "business_values": [v.strip() for v in vals_str.split(",") if v.strip()],
        "canonical_kpis": tpl["canonical_kpis"],
    }

uploaded = st.file_uploader(
    "Upload Data Tables (10-100+ CSV/TSV/JSON), SQL DDLs (.sql/.ddl), and Metadata Docs (.txt/.md/.docx)",
    accept_multiple_files=True,
)

if uploaded:
    tables, docs = parse_uploaded_files(uploaded)
    st.session_state["tables"] = tables
    st.session_state["docs"] = docs
    st.success(f"Parsed {len(tables)} tables and {len(docs)} metadata/DDL documents.")
    with st.expander("Preview Parsed Table Catalog"):
        st.dataframe(
            pd.DataFrame(
                [
                    {"Table": t["table_name"], "Source": t["source_file"], "Rows": t["row_count"], "Columns": len(t["columns"])}
                    for t in tables
                ]
            ),
            use_container_width=True,
        )

if st.button("Run 5-Agent ADK Pipeline", type="primary", disabled="tables" not in st.session_state):
    with st.spinner("Coordinator delegating to Agent 1 -> Agent 2 -> Agent 3 -> Agent 4..."):
        catalog_text = serialize_catalog(st.session_state["tables"], st.session_state.get("docs", []))
        result = run_multi_agent_pipeline(catalog_text, domain_name, active_domain_cfg)
        st.session_state["results"] = result
        st.success("Multi-agent pipeline completed!")

if "results" in st.session_state:
    res = st.session_state["results"]
    tab_rev, tab_sem, tab_ont, tab_qa = st.tabs(
        ["1. Schema & Joins", "2. Semantic Layer & Upgrade", "3. Ontology Map", "4. QA Audit & Export"]
    )

    with tab_rev:
        st.subheader("Agent 1: Schema & Join Review")
        st.write(res["schema_review"].get("summary", ""))
        st.dataframe(pd.DataFrame(res["schema_review"].get("tables", [])), use_container_width=True)
        st.markdown("#### Discovered & Explicit Joins")
        st.dataframe(pd.DataFrame(res["schema_review"].get("joins", [])), use_container_width=True)

    with tab_sem:
        sem = res["semantic_layer"]
        st.subheader(f"Agent 2: {sem.get('model_name', 'Semantic Model')} (v{sem.get('version', 1)})")
        st.info(sem.get("change_summary", ""))

        upgrade_prompt = st.text_input(
            "Enhance Semantic Layer with a Prompt",
            placeholder="e.g., Add a 90-day rolling claim severity measure and expose customer tier as a conformed dimension",
        )
        if st.button("Upgrade Semantic Layer") and upgrade_prompt.strip():
            with st.spinner("Agent 2 upgrading semantic layer & re-syncing Ontology + QA..."):
                upgraded = upgrade_semantic_layer(
                    res["schema_review"], sem, upgrade_prompt, domain_name, active_domain_cfg
                )
                st.session_state["results"]["semantic_layer"] = upgraded["semantic_layer"]
                st.session_state["results"]["ontology_map"] = upgraded["ontology_map"]
                st.session_state["results"]["qa_report"] = upgraded["qa_report"]
                st.rerun()

        st.markdown("#### Entities")
        st.dataframe(pd.DataFrame(sem.get("entities", [])), use_container_width=True)
        st.markdown("#### Measures & KPIs")
        st.dataframe(pd.DataFrame(sem.get("measures", [])), use_container_width=True)

    with tab_ont:
        ont = res["ontology_map"]
        st.subheader("Agent 3: Ontology Knowledge Graph")
        st.write(ont.get("summary", ""))
        dot_lines = ["digraph Ontology {", '  rankdir=LR; node [shape=box, style=filled, fillcolor="#1E293B", fontcolor="#F8FAFC"];']
        for cls in ont.get("classes", []):
            dot_lines.append(f'  "{cls["id"]}" [label="{cls["label"]}\n({cls["mapped_table"]})"];')
        for edge in ont.get("object_properties", []):
            dot_lines.append(f'  "{edge["source"]}" -> "{edge["target"]}" [label="{edge["predicate"]} ({edge["cardinality"]})"];')
        dot_lines.append("}")
        st.graphviz_chart("\n".join(dot_lines))

    with tab_qa:
        qa = res["qa_report"]
        st.subheader(f"Agent 4: QA Audit ({qa.get('overall_status', 'unknown').upper()})")
        st.write(qa.get("executive_summary", ""))
        st.dataframe(pd.DataFrame(qa.get("checks", [])), use_container_width=True)

        c1, c2 = st.columns(2)
        c1.download_button(
            "Download Semantic Layer (YAML)",
            data=yaml.dump(res["semantic_layer"], sort_keys=False),
            file_name="semantic_layer.yaml",
            mime="text/yaml",
        )
        c2.download_button(
            "Download Full Bundle (JSON)",
            data=json.dumps(res, indent=2),
            file_name="semantic_ontology_bundle.json",
            mime="application/json",
        )
