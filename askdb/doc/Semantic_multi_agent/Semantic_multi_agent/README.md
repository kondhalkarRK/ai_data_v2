# Scio Studio (Google ADK + Streamlit)

Extract this archive directly into `E:\Semantic_multi_agent`.

## Quick Start (Windows / PowerShell)

```powershell
cd E:\Semantic_multi_agent
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:GEMINI_API_KEY="YOUR_GEMINI_API_KEY"
streamlit run app.py
```

## Architecture
- **CoordinatorOrchestrator** (`SequentialAgent`): Delegates tasks across 4 specialized `LlmAgent` workers using `InMemorySessionService` and `Runner`.
- **Agent 1 (Schema & Data Reviewer)**: Reviews 10-100+ tables, DDLs, and metadata docs; infers missing joins.
- **Agent 2 (Semantic Layer Architect)**: Builds and iteratively upgrades semantic entities, measures, and glossary using domain templates (Automobile, Insurance, Healthcare).
- **Agent 3 (Ontology Graph Mapper)**: Generates OWL-aligned classes, object properties, and Graphviz visual maps.
- **Agent 4 (Validator & QA Auditor)**: Audits join integrity, SQL expressions, and domain alignment.
