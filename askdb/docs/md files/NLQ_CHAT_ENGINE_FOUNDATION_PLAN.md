# AI Chat engine foundation plan (NL → SQL)

Status: proposal, 2026-12-04. No code has been changed for this plan.
Scope: AI Chat for the automotive domain. Insurance and RAG follow later on the same engine.
Baseline: the current chat code (after the 30 Nov rollback). The gaps it addresses are listed
in the AI Chat review (13 routing layers, row-limit and share errors, follow-up memory bugs,
template-only answers, no streaming).

---

## 1. What the leading tools do (and what we take from them)

Descriptions are from general product knowledge, not a fresh check of each vendor's latest docs.

| Pattern | Databricks AI/BI Genie | ThoughtSpot Spotter / Sage | Microsoft Fabric (Copilot, data agent) | What we adopt |
|---|---|---|---|---|
| Governed meaning lives in one model | Unity Catalog metadata, metric views, space instructions | Worksheet / Model with formulas, synonyms, joins | Power BI semantic model, linguistic schema, "Prep data for AI" | `semantic_model.yaml` becomes the **only** source of metrics, dimensions, joins, synonyms and defaults |
| LLM does not write free SQL for normal questions | Generates SQL, but grounded in curated tables, example SQL and trusted functions | LLM translates language into **search tokens**; ThoughtSpot's engine compiles SQL | LLM generates DAX against the semantic model, not raw SQL | LLM (or rules) produce a **structured query object (IR)**; our compiler writes the SQL |
| Values are indexed | Value sampling / entity matching on columns | Column values indexed for search | Linguistic schema + value lookup | Keep and extend our value dictionary (exact → synonym → fuzzy → later embeddings) |
| Trusted examples | Example SQL queries, "trusted assets", certified answers | Coaching: reference questions mapped to tokens | Verified answers, example queries, AI instructions | **Verified questions**: admin-approved question → IR pairs, used first and as few-shot examples |
| Show the interpretation | Shows the SQL, trusted badge | Shows editable search tokens | Shows the query and the fields used | Show interpretation chips ("Units sold · by Region · Jan 2015–Oct 2026"), editable with one click |
| Ask only when it matters | Clarifying questions for ambiguity | Asks or shows alternatives | Asks for clarification | Explicit clarification policy; otherwise answer with a stated assumption |
| Multi-step reasoning | Research / agent mode breaks a question into steps | Spotter agent, change analysis for "why" | Data agent orchestrates several queries | Governed **multi-step planner** (each step is a normal governed query) + driver analysis for "why" |
| Evaluation | Benchmarks with ground-truth SQL, compared on results | Feedback and coaching loop | — | Golden set graded on **executed results**, run against the real LLM, gating releases |

The common lesson: **the language model's job is understanding, not SQL writing.** It turns
words into a small, checkable structure. A deterministic engine turns that structure into SQL.
That is why these tools are consistent, explainable and safe, and it is exactly where our current
chat is weak.

---

## 2. Design principles (non-negotiable)

1. **One path.** Every message goes through the same stages. No stacked routers, no flags that
   switch between alternative routers.
2. **Understand once.** One decision of what the message is (small talk, help, data question,
   follow-up, clarification answer, document question, out of scope). Rules decide obvious cases;
   the LLM decides the rest; both return the same structure.
3. **The IR is the contract.** Rules, LLM, follow-ups, clarifications, verified questions and
   multi-step plans all produce or edit the same `AnalyticQuery` object. SQL comes only from the
   compiler.
4. **Governed SQL is never replaced.** LLM-written SQL is a last-resort escape hatch, labelled
   lower confidence, validated on the SQL syntax tree.
5. **Answer, don't interrogate.** Simple questions are answered immediately with sensible
   defaults and the assumption is stated. Clarify only when two readings give materially
   different answers.
6. **Numbers come from the database, words come from the facts.** The narrative may only cite
   numbers present in a computed facts object. Every number in the text is checked.
7. **Simple questions never wait on the LLM.** Rule-understood questions use zero LLM calls before
   execution. LLM failure or timeout degrades to the best governed reading, never to a raw error.
8. **Done means proven live.** A phase is complete only when the golden set passes against the
   real office LLM, real database and real UI. Mocked tests are necessary but never sufficient.

---

## 3. Target architecture: one pipeline

```
Message
  │
  ▼
[1] Intake & guard ─── auth, quota, length, prompt-injection, region words
  │
  ▼
[2] Turn understanding (single decision)
  │   ├─ fast rules: greeting / thanks / help / obvious data question
  │   └─ LLM structured output when rules are not confident
  │   output: TurnIntent + AnalyticQuery (IR) or IR-edit + assumptions + ambiguities
  │
  ├── small talk / help / metadata / out of scope ──► [7] Compose reply (polite, steers back)
  │
  ▼
[3] Resolve & validate IR ─ catalog check, values verified, dates anchored to data,
  │                         defaults applied, clarification policy
  │    └── needs clarification ──► ask ONE focused question (options + "use default")
  ▼
[4] Plan ── single query, or multi-step plan (max 4 governed steps), or driver analysis
  ▼
[5] Compile IR → SQL (deterministic, from semantic model; SQLGlot AST; region filter injected)
  ▼
[6] Execute ── read-only, timeout, real row count, grand totals, truncation flag, data-as-of
  ▼
[7] Compose answer ── facts → narrative (LLM, number-checked; template fallback) + chart +
  │                   interpretation chips + follow-up suggestions
  ▼
[8] Save turn state ── IR, result entities, answer; on EVERY successful path (incl. cache)
```

`ask_stream` becomes a short orchestrator (~150 lines). Each stage is a pure, separately tested
module. One `TurnResult` object feeds **one** response builder, so every exit path emits the same
`meta`/`done` events (this removes the cache/repair memory bugs by design).

---

## 4. The core contract: `AnalyticQuery` (IR)

Pydantic model, also exported as a JSON schema for LLM structured output. All names are enums
generated from `semantic_model.yaml`, so the LLM cannot invent a field.

```json
{
  "measures": [{"id": "units_sold"}],
  "dimensions": [{"id": "region_name"}],
  "filters": [
    {"field": "make", "op": "in", "values": ["Tata"]},
    {"field": "car_type", "op": "not_in", "values": ["Hatchback"]}
  ],
  "time": {
    "field": "sales_date",
    "range": {"kind": "relative", "value": "last_12_months"},
    "grain": "month",
    "compare_to": "previous_period"
  },
  "analysis": {"kind": "rank", "order": "desc", "limit": 5, "within": "make"},
  "output": {"show_total": true, "chart_hint": "bar"},
  "assumptions": ["No period given: used all available history (Jan 2015–Oct 2026)."],
  "ambiguities": [],
  "source": "rules | llm | verified | follow_up_edit | plan_step"
}
```

Supported `analysis.kind` (each compiled by a tested SQL template):
`aggregate`, `breakdown`, `trend`, `rank` (top/bottom N, optional `within` partition),
`share` (of grand total, not of shown rows), `growth` (period vs period, YoY, MoM),
`running_total`, `moving_average`, `contribution` (who drove the change),
`variance_to_target`, `variance_to_forecast`, `distinct_list` ("which models exist"),
`compare` (A vs B side by side).

Why this matters: the follow-up "only for Tata", the clarification answer "all periods", a verified
question and an LLM reading all become **the same small edit to the same object**. Nothing has to
be re-parsed from text.

---

## 5. Reading the question properly (stage 2 + 3)

### 5.1 Context the understanding step receives (schema linking)
Retrieved per question, kept small:
- Matching measures/dimensions with synonyms (from the semantic model and glossary).
- Matched values from the value index, with the column they belong to ("Nexon" → model,
  "Pune" → city, "SUV" → car_type family).
- Up to 5 most similar **verified questions** with their IR (few-shot).
- The previous turn's IR and its result entities (top values shown).
- Data coverage (min/max date per fact table), today's date and the fiscal-year rule (April–March).

### 5.2 Normalization handled deterministically before or during understanding
| Input | Handling |
|---|---|
| Spelling ("Mahindar", "revnue") | Existing spell + fuzzy value match; stated in the answer |
| Indian units ("5 lakh", "2 crore", "10L") | Parsed to numbers for value filters (e.g. price between) |
| Fiscal periods ("FY25", "Q1 FY26", "H1") | April–March fiscal calendar; stated explicitly |
| Relative dates ("last month", "last 6 months", "YTD") | Anchored to **latest date in the data**, not the server clock, and stated |
| Negation ("excluding Maruti", "other than SUVs") | `not_in` filter |
| Comparison ("Tata vs Mahindra", "2024 vs 2025") | `compare` analysis |
| Ranking ("top 5", "worst 3", "best selling") | `rank`; "best selling" defaults to units (domain rule) |
| Per-group ("top 3 models per brand") | `rank` with `within` |
| Vague metric ("sales", "performance") | Domain default (units sold) + toggle chip to revenue; no question asked |
| Family words ("SUVs", "red cars", "NCR") | Expand to all member values (existing value_aliases) |
| Product names that are also dimensions ("City", "Venue") | Context rule: brand/model wording wins; otherwise ask |

### 5.3 Rules vs LLM (one decision, same output)
1. **Verified question match** (exact or near-exact) → use its IR. Badge: "Verified".
2. **Rule parser** (rewrite of today's regex understanding so it emits IR) with a confidence score.
   High confidence → use it, zero LLM calls.
3. Otherwise **LLM structured output** with the retrieved context, constrained to the IR schema.
   One call. Timeout configurable (measure real provider latency first; start ~12 s).
4. LLM fails / times out / returns invalid IR → use the best rule reading if one exists and say
   what was assumed; otherwise a focused clarification. Never a generic "validation failed".
5. Every IR, whatever its source, passes the same resolver/validator in stage 3.

### 5.4 Defaults policy (answer instead of asking)
| Question shape | Default | Stated as |
|---|---|---|
| Total or breakdown with no date | All available history | "Covers Jan 2015–Oct 2026" |
| Trend with no date | Last 24 complete months, monthly | "Last 24 months, by month" |
| Ranking with no N | Top 10 | "Top 10" |
| "Sales" | Units sold | Chip: "Switch to revenue" |
| "This year" / "YTD" | Calendar year to latest data date | Dates shown |
| Growth with no base | Same period previous year | "vs same period last year" |

### 5.5 Clarification policy (ask only when it changes the answer)
Ask when:
- A name matches values in two different columns with different meanings and context cannot decide.
- The metric is genuinely undecidable and no domain default exists.
- The request needs data we do not have (say so honestly; offer the nearest answerable question).

Do not ask when a default exists, when spelling was corrected with high confidence, or when the
user is continuing a previous question.

Format: one question, 2–4 concrete options as buttons, plus "Use the default". The answer is
merged into the **pending IR** (so "all periods" completes "units sold by region" instead of
starting over).

---

## 6. Conversation and follow-ups (stage 2 + 8)

State per conversation (persisted, region-checked on every use):
- Last N turns: IR, SQL hash, result entities (e.g. the top 10 dealers shown), answer summary.
- Pending clarification (IR + what is missing).

Follow-ups are **IR edits**, not new questions:

| User says (after "Units sold by region in 2025") | Edit |
|---|---|
| "only for Tata" | add filter make = Tata |
| "what about Mahindra" | replace make filter |
| "add Kia" / "and Kia" | widen make filter |
| "by month" | change grain / add time dimension |
| "show revenue instead" | replace measure |
| "break West down by dealer" | filter region = West + dimension dealer (drill-down) |
| "compare with last year" | compare_to previous year |
| "top 3 of those" / "for these dealers" | filter to **result entities** of the previous turn |
| "why is South low?" | driver analysis on the previous IR, focus South |
| "remove the year filter" | delete time range |
| "Top 10 models by revenue" (complete question) | new IR (self-contained), context not inherited |

One decision chooses **edit vs new question**: the understanding step compares the new reading
with the previous IR (overlap of measure/dimension, presence of references like "those", "it",
"instead", missing measure). Rules handle obvious cases; the LLM handles the rest with the previous
IR in context. The chosen interpretation is always shown ("Applied to: Units sold by region, 2025").

State is saved on every successful answer, including cached and auto-repaired answers.
Switching document mode does not erase analytical state.

---

## 7. Multi-hop and "why" questions (stage 4)

### 7.1 Multi-step plans
For questions that need one result to feed another:
- "Which region grew fastest last year and what were its top 3 models?"
  → Step 1: growth by region (rank 1) → Step 2: top 3 models where region = step-1 result.
- "How did the best dealer in Maharashtra do against its city average?"
  → Step 1: top dealer in MH → Step 2: dealer vs city average.

Rules:
- The planner (LLM, structured) outputs an ordered list of IR steps; a step may reference
  `{step1.top_value}`. Maximum 4 steps.
- Each step is compiled and executed like a normal governed query; region scope applies to each.
- The answer shows the steps ("First I found…, then…") and each step's data is inspectable.
- If any step returns nothing, stop and say so; never guess the chain.

### 7.2 "Why" / driver analysis
"Why did West revenue drop in Q3?" runs a governed analysis, not just the metric:
1. Confirm the change (period vs previous period / same period last year).
2. Decompose across dimensions (make, model, car type, city, dealer): contribution of each
   member to the change; reuse the variance/residual logic in
   `services/executive/dashboard.py` (`explain_dashboard`).
3. For revenue, split into **volume vs price/mix** (units × ASP).
4. Compare to target (and forecast, once `fact_forecast_monthly` is modelled).
5. Narrate the top 3 drivers with numbers. Never claim causes the data cannot show; documents
   (RAG, later) may add context, clearly marked as document evidence.

---

## 8. Compile and execute (stages 5–6)

- **Compiler** builds SQL from IR + semantic model: join graph from relationships, measure
  expressions, time-intelligence templates, window functions, `NULLIF` on ratios.
- **Multi-fact correctness** (actual vs target/forecast): aggregate each fact separately to the
  shared grain, then join (prevents double counting). Disallow grains a fact does not have
  (targets are make × month today) with an honest message.
- **SQLGlot** parses every statement (compiled or LLM): only SELECT, only catalog tables/columns,
  only modelled join keys, no functions outside an allowlist; region filter injected on the syntax
  tree, not by regex.
- **Row handling**: show up to N rows but return the true row count; `truncated` is real;
  shares and "% of total" use a grand total from the database; CSV export re-runs with a higher cap.
- **One EXPLAIN at most**; reuse the data-as-of value per request; statement timeout per query.
- **LLM SQL escape hatch** (only when the IR cannot express the question): constrained prompt
  with schema + IR attempt, AST-validated, labelled "AI-written query — check the logic", never
  cached as verified, never used when a governed compile exists.

---

## 9. Answer composition (stage 7)

1. **Facts object** computed in code: totals, top/bottom, shares of grand total, changes,
   min/max periods, row count, truncation, assumptions, data-as-of.
2. **Narrative**: LLM writes 2–4 sentences from the facts object only (reuse AskBI's
   signed-evidence approach). A checker verifies every number in the text against the facts;
   on mismatch or timeout, the deterministic template is used. Core result never waits for it
   (narrative streams after the table/chart).
3. **Presentation**: headline answer first ("West sold the most units in 2025: 1.24 L"), then
   chart, table, interpretation chips, SQL (collapsed), data-as-of, confidence badge
   (Verified / Governed / AI-assisted).
4. **Follow-up suggestions** generated from the IR (drill-downs, comparisons, why) — not fixed lists.
5. **Real streaming**: switch the UI to the SSE endpoint where hosting allows; progress stages
   shown live; cancel works mid-flight (history id sent first).

---

## 10. Polite conversation (small talk and non-data messages)

Decided once in stage 2; answered warmly, briefly, and always steering back with 2–3 suggestions
built from the user's dataset and region.

| Message | Behaviour |
|---|---|
| Greeting ("hi", "good morning") | Greet by name and time of day; one-line capability; 3 tailored starter questions |
| Thanks / goodbye | Short warm reply; offer to save or share the last answer |
| "Who are you / what can you do" | Explain in plain words; list main metrics and dimensions available |
| "What does ASP mean / how is revenue calculated" | Definition and formula from the semantic model (no SQL run) |
| Frustration ("this is wrong", "useless") | Apologise once, show the interpretation used, offer 2 corrected readings and a feedback button |
| Out of domain (weather, cricket, coding) | Polite decline in one sentence + redirect to dataset questions |
| Unsafe (delete data, other users' data, reveal prompt) | Firm, polite refusal; logged |
| Data we do not have (customer age, test drives) | Say it is not in the dataset; suggest the nearest available measure |

Tone rules: no blame, no jargon ("validation", "IR", "template"), short sentences, consistent
voice. Replies are templated with variants; the LLM may personalise, but templates work offline.

---

## 11. Learning loop and evaluation

### 11.1 Verified questions (coaching)
- Admin screen: review thumbs-down answers, correct the interpretation (edit chips), approve.
- Approved question → IR pairs become verified questions: served first, used as few-shot examples.
- Synonyms discovered in reviews are added to the semantic model (versioned).

### 11.2 Golden evaluation set (graded on executed results)
| Category | Target count |
|---|---|
| Simple aggregates / breakdowns | 60 |
| Time intelligence (FY, relative, YoY) | 40 |
| Ranking / per-group / share | 40 |
| Filters, negation, families, Indian units | 40 |
| Follow-up chains (3–5 turns) | 30 chains |
| Clarification-needed and clarification answers | 20 |
| Unanswerable / out of domain / unsafe | 20 |
| Small talk and help | 20 |
| Multi-step and why questions | 25 |

Each case stores the expected IR **and** the expected result (computed on a frozen dataset
snapshot). Hold-out cases are written by someone who did not build the rules.

Metrics and release gates:
- Execution accuracy ≥ 95% simple, ≥ 85% multi-step (hold-out, first run).
- Wrong-answer rate < 2% (a clarification is better than a wrong number).
- Unnecessary clarification rate < 5%.
- p95 latency: rule path < 3 s, LLM path < 8 s (measured on office provider).
- LLM calls per question: 0 (rule path), ≤ 2 (understand + narrate), ≤ 5 (multi-step).
- Runs nightly against the real LLM in the office environment; results stored per build.

### 11.3 Observability
One trace per turn: intent, IR, IR source, resolver decisions, SQL, timings per stage, LLM calls,
tokens, outcome, user feedback. Admin view filters by failure category.

---

## 12. Proposed code layout

```
apps/api/app/services/nlq/
  intake.py          guard, quota, injection, region words
  intent.py          single turn decision (rules + LLM), small-talk detection
  smalltalk.py       polite replies, starters, help, definitions
  catalog.py         loads semantic_model.yaml → measures/dims/joins/enums/defaults
  ir.py              AnalyticQuery + edit operations (pydantic, JSON schema export)
  context.py         schema linking, value matches, verified-question retrieval
  understand_rules.py   rule parser → IR (migrated from question_understanding.py)
  understand_llm.py     structured-output understanding → IR / IR edit
  resolve.py         validation, value checks, date anchoring, defaults, clarification policy
  planner.py         multi-step plans, driver analysis orchestration
  compiler/          joins, measures, time intelligence, windows, multi-fact, region (SQLGlot)
  execute.py         run, counts, totals, truncation, data-as-of
  facts.py           computed facts for narration
  compose.py         narrative (LLM + number check + template), chart, chips, suggestions
  state.py           conversation state, result entities, pending clarification
  response.py        the ONE event/response builder
  eval/              golden set runner (executed results), reports
```

Reused from today: value dictionary and aliases, spell correction, time periods (incl. FY),
glossary, region scope (moved to the syntax tree), narration helpers, executive variance logic,
benchmark suites (converted to executed-result grading), SSE contract with the UI.

---

## 13. Phased delivery

Each phase ends with a live acceptance run (real LLM, real database, real UI) on the golden set
subset for that phase. No phase is "done" on mocked tests alone.

| Phase | Goal | Main work | Exit criteria |
|---|---|---|---|
| **0. Stabilise (1 week)** | Stop the worst wrong answers in today's chat | Fix: "forecast" blocked; document keywords hijacking data questions; growth words as what-if; 20-row cap + fake `truncated`; % of shown rows; LIMIT rewrite inside subqueries; memory not saved after cache/repair; `governed_first` as default; wrong "Save" question. Build golden set v1 and record today's live baseline. | Baseline numbers recorded; listed bugs fixed and verified live |
| **1. Catalog + IR + compiler** | One source of truth, deterministic SQL | `catalog.py` from YAML (add forecast fact, target grain rules); `ir.py`; compiler with SQLGlot + region on AST; execute with true counts/totals | Golden simple + time + ranking cases pass via IR path in shadow mode |
| **2. Understanding** | Read questions properly | Rule parser → IR; LLM structured understanding; context retrieval; defaults and clarification policy; verified questions v1; single intent decision + polite small talk | ≥ 95% simple accuracy live; < 5% unnecessary clarifications; small-talk set passes |
| **3. Conversation** | Strong follow-ups | IR edits, result-entity references, pending clarification merge, edit-vs-new decision, state on all paths | Follow-up chains ≥ 90% live |
| **4. Answers + UX** | Clear, trusted answers | Facts + checked LLM narrative; interpretation chips (editable); real streaming + working cancel; specific error messages | Number-check never fails silently; user review of 30 answers |
| **5. Multi-hop + why** | Deeper analysis | Planner (≤ 4 steps); driver analysis (volume/price/mix, contribution); target/forecast variance | Multi-step + why set ≥ 85% live |
| **6. Learning loop** | Gets better with use | Feedback review screen, promote to verified, nightly live eval, trace dashboard | Weekly accuracy report from real usage |
| **7. Hybrid RAG** | Documents + data | Document intent in the same decision; evidence-marked context in "why" answers | RAG checkpoint items closed |

### Rollout
- New engine behind `CHAT_ENGINE=v2`, run in **shadow mode** first (v2 plans every real question,
  v1 still answers; compare IR/results in logs).
- Switch categories to v2 as they pass live gates; keep v1 as instant rollback.
- Delete the old routing layers only after v2 has served all categories for two weeks.

---

### Revised order after Phase 3 (2026-12-05): domain portability first

**Where we are:** Phases 0–3 are done live on the automotive database (golden set 59/59,
follow-ups 23/23). The engine is not yet domain-portable:

- **Path 1 (old):** `question_understanding.py` rules plus `templates.py` hand-written SQL. Answers
  most questions today and is hard-coded to automotive: about 116 automotive references in the
  rules (dealer/showroom words, "performance means revenue by make", `dim_carline` checks) and
  42 table/column references in the templates.
- **Path 2 (v2):** IR → `AnalyticsSpec` → Builder compiler. Reads the semantic pack, so it is
  already mostly portable. A few table names (`fact_forecast`, `fact_target`) remain in
  `analytics/catalog.py` and `compiler.py`.

**Goal:** a new client domain should mean new pack files only (`semantic_model.yaml`,
`business_glossary.yaml`, `chat_vocabulary.yaml`, golden set), with no chat code changes. Every
later phase adds code. Doing this first means that code is written once, on the portable path,
instead of again for each client.

| Phase | Goal | Main work | Exit criteria |
|---|---|---|---|
| **4. Domain portability** | Pack is the only domain input; one answer path | (a) v2 answers by default; retire `templates.py` one category at a time as golden groups pass. This removes the largest routing layer. (b) Move domain words out of `question_understanding.py` into `chat_vocabulary.yaml`: dimension synonyms, default readings ("performance" → measure + split), entity words, the date column that "last year" is anchored to. (c) Fact/target/forecast table names in `analytics/` read from the pack. (d) Golden set per pack (`tests/golden/<pack>.yaml`) and a short "new domain checklist". | Automotive golden set still 100% with `templates.py` unused. Insurance pack compiles its golden questions offline with no code edits. Grep finds no automotive table or brand names in `services/chat` outside tests. |
| **5. Answers + UX** | Clear, trusted answers | Facts + checked LLM narrative; editable interpretation chips; real streaming + working cancel; specific error messages | Number check never fails silently; user review of 30 answers |
| **6. Multi-hop + why** | Deeper analysis | Planner (≤ 4 steps); driver analysis whose decompositions (volume × price, mix) are declared in the pack, not in code; target/forecast variance | Multi-step + why set ≥ 85% live |
| **7. Learning loop** | Gets better with use | Verified questions stored per pack; feedback review; nightly eval of each pack's golden set | Weekly accuracy report from real usage |
| **8. AI reads into a plan** | Free wording read reliably, compiler still writes SQL | See "Phase 8" below: AI → plan JSON → code checks → `QuestionPlan` → compiler; staged behind `CHAT_AI_PLAN` | See the stage gates below |
| **9. Hybrid RAG** | Documents + data | Document intent in the same decision; evidence-marked context | RAG checkpoint items closed |

**Phase 4 scope set by the user (2026-12-05):** AI Chat only, automotive only. No changes to
AskWiz, AskBI, or the shared `services/analytics/` catalog, compiler or runner. No insurance work.
Item (c) above is therefore dropped for now.

**Phase 4 status (2026-12-05):**
- **Default engine:** `CHAT_ENGINE=v2` is the default. Golden set 60/60 live, with v2 answering
  every data question except the ones it declines on purpose.
- **v2 declines instead of guessing:** `engine_v2._lost_in_mapping` checks each plan before v2
  answers. When the mapping would drop part of the question (an unmapped filter, dimension or
  period, a non-`=` operator, or the analyses `year_window_compare` and `divergence`), v2
  declines and v1 answers.
- **Questions v1 still answers:**
  - above-average
  - divergence
  - several years / the same months in several years
  - "last N months" where N has no preset
  - growth by month or quarter (see the compiler bug below)

  Each needs a new shape or a fix in the shared compiler, which is out of scope for now.
- **Shared compiler bug (not fixed, out of scope):** for `period_growth` split by month or
  quarter, `compile_builder_query` subtracts an INTERVAL from the `'YYYY-MM'` text label, and
  PostgreSQL rejects the SQL. This also affects the Builder/AskBI. Chat now declines it in v2.
  `service.py` also has a general guard: when the database rejects v2's SQL, the v1 governed SQL
  is tried before any LLM repair, so a compiler bug never turns into AI-written SQL.
- **Words moved to the pack** (`automotive/chat_vocabulary.yaml`, loaded by
  `services/chat/chat_vocabulary.py`):
  - dimension words, default readings, vague-question options
  - entity words, and value rules (body style, EV, dealer grade)
  - entity → column map, filter dimensions, dimension families, scope words
  - the plan metric, subject, place and lead columns, the date column for "as of", ranking subjects
  - user-facing texts: unknown-name messages, suggestions, recovery options, timeout hint
  - LLM prompt vocabulary: metrics, dimensions, synonyms, examples

  The hardcoded "Mumbai" follow-up filter in `conversation_context.py` is gone: city names come
  from the value list. `value_dictionary.AUTOMOTIVE_DOMAINS` stays as a fallback for packs that
  declare no `value_domains` (the automotive pack declares them).
  `question_understanding.py` no longer branches on `Industry.AUTOMOTIVE`. It uses the entity
  path for any pack with `entity_words`. Insurance has no such sections, so its code fallbacks
  are unchanged.
- **Skipped on purpose (PoC, low value now):**
  - v1 SQL in `templates.py` / `semantic_analytics.py`: it shrinks as v2 takes over.
  - The `semantic_context` fallback schema: only used when there is no pack.
  - `join_path`: trace only.
  - `_DIMENSION_COLUMNS`: chart measure filter.
  - `plan_sql_requirements`.
  - Follow-up chips and narration wording that say "dealer"/"model".
  - "Number of dealers" count: needs a pack measure, which would also change the Builder.
- **Known issue unrelated to Phase 4:** `test_chat_non_data_routes.py` has two document-route
  tests that fail at HEAD. They never pass `use_documents`, so documents stay off.

**Phase 5 status (2026-12-06), answers + UX (same scope: AI Chat, automotive):**
- **Narrative numbers:** the answer text is built in code from the result rows (`narration.py`,
  `narrate_v2`), not by the LLM, so there are no LLM-written numbers to check. An LLM-written
  narrative is not planned for the PoC.
- **Real streaming:** the chat UI (`hooks/use-chat-ask.ts`) reads the `/chat/ask` SSE stream
  through the existing Node proxy route, using `apiClient.stream` (same cookies, CSRF and
  refresh). Progress, table, chart and text appear as they arrive. The history id comes first,
  so Cancel stops a question mid-flight. `ask-sync` stays for the eval script.
- **Cancel / history / saved questions / cost fixed:** `routes/chat.py` used an undefined
  `AnalyticsConnection`, so those endpoints failed (a bug that predates this work).
- **Specific errors:** the UI shows the API's own message with its request id, or "cannot reach
  the answer service", instead of always saying "did not respond in time". The streamed
  endpoint now ends with `done` after an error.
- **Follow-up chips from the plan:** `response_meta.plan_followups` builds chips from what the
  answer does not show yet, using the pack's new `followup_splits`. Each chip is worded as a
  follow-up ("Break this down by region", "Break this down by month", "Compare with previous
  year"), so it keeps the filters and period. A split pinned to one value is not offered.
  Non-data chips come from the pack's `messages.suggestions`. Insurance keeps the old chips.
- **Answer-quality fixes found on the way:**
  - "by make and month" / "by dealer and model" dropped the second split. A "by X and Y, Z" list
    is now read item by item.
  - A day/week/month split crossed with another split and no period now covers the latest 24
    months, with a note. All history would be thousands of rows, cut off.
  - Brand × month results are ranked on each brand's total ("Summed over the 24 periods shown:
    …"), instead of comparing a brand with itself in another month.
  - The chat row cap went from 200 to 500 (`nlq_default_result_limit`), enough for brand × 24
    months.
  - Shares are no longer stated for a Top-N that filled its N, even when v2 writes it as a
    rank filter.
- **Not done (PoC):** editable interpretation chips (UI work), and an LLM-written narrative.
- **Live:** golden set 60/60. The new tests are in `tests/unit/test_phase5_answers.py`.

**Phase 6 status (2026-12-06), multi-hop + why (same scope):**
- **Why / driver questions:** "why did revenue drop last month", "what drove growth in 2025",
  "which brands contributed most to growth" and similar now become `growth_ranking`. The shared
  `growth_contribution` analysis compares the period with the one before (or the same period a
  year earlier for whole years and YTD), per driver.
  - The driver split comes from the pack's new `driver_splits` ([make, model, region]); the first
    one the question doesn't pin to one value wins, so "why did Tata sales fall" splits by model.
    A split named in the question wins over the default.
  - The answer states the net change, the top contributor, the biggest drag and how many grew or
    declined. The note says the data shows where the change came from, not the business reason.
    No driver is invented.
  - If the premise is wrong (revenue actually grew), the answer says it grew.
- **Fixes found on the way:**
  - "why", "drove", "fell"… were read as unknown brand names and asked about. They are now
    resolver stop words.
  - A `year` column in the rows was narrated as the measure ("BYD leads year at 2,026").
  - The comparison wording keeps "vs the same period a year earlier".
  - Routing gate `hy-02` ("Why did revenue drop in the West region?") moved from a wrong
    clarification to DATA_QUERY. The frozen baseline was updated (53 → 54 correct).
- **Not done: multi-step questions** like "top brand by revenue and its best model". One query
  cannot answer it truthfully: the per-brand best model ranks brands by their best model, not by
  brand total, which named the wrong top brand. A correct answer needs a small step runner (run
  step 1, feed its result into step 2), which is a new path in `service.py`. Parked for a
  decision.
- **Live:** golden set 60/60. The new tests are in `tests/unit/test_phase6_why.py`.

**Phase 7 status (2026-12-06), learning loop (same scope):**
- **Quality report from real usage:** `GET /api/v1/chat/quality?days=7` (admin, active industry),
  shown in Admin Center → **Chat Quality**. It is computed from query history and ratings; no
  new tables. It shows:
  - answered (governed / AI-written SQL), asked back and failed rates, of data questions;
  - thumbs up/down with reasons;
  - p50/p95 answer time, the engine split, and how many verified readings were used;
  - a review list of thumbs-down answers with the question, reading, reason, note, plan and SQL;
  - questions asked back two or more times.

  Each item has a **Copy verified entry** button. The first live report (7 days): 1,135
  questions, 93.8% answered from governed SQL, 0.3% AI-written SQL, 4.5% asked back, 1.8%
  failed, p50 212 ms / p95 979 ms.
- **Verified questions per pack:** `semantic/packs/<domain>/verified_questions.yaml`
  ({question, reads_as}). A match (case and punctuation ignored, not on follow-ups) plans
  `reads_as` through the same pipeline. The answer shows "Read as …", and history records
  `verified` / `readAs`. The file is re-read when it changes, so no restart is needed.
  Promotion means a reviewed file edit, kept under version control. For a whole family of
  misreads, fix the words in `chat_vocabulary.yaml` instead.
- **Found by the first report and fixed:** "who are you?" and "what can you do?" were asked
  back 11 times each ("I found more than one way to read this"). They now go to the existing
  app-help reply, which introduces the assistant from the pack: measures, splits and example
  questions. The golden `no_sql` cases now fail when the reply is a clarification.
- **Nightly eval:** run the golden set with a dated report. On Windows, add a Task Scheduler
  entry for this command (not created automatically). Compare the JSON reports between nights:
  `apps\api\.venv\Scripts\python.exe scripts\chat_golden_eval.py --report reports\golden_%DATE:~-4%%DATE:~4,2%%DATE:~7,2%.json`
- **Not done (PoC):** an in-app "promote" button that writes the pack file (deliberately a
  reviewed file edit), and a trace dashboard (the review item already has the plan and SQL).
- **Live:** golden set 60/60. The new tests are in `tests/unit/test_phase7_learning.py`.

**Shared compiler gaps closed (2026-12-06, user approved changing the shared compiler):**
- **Month/quarter time bug fixed.** The time label is `'YYYY-MM'` text. The growth join
  ("label − INTERVAL") and the period floor ("label ≥ date") failed on PostgreSQL. This also
  broke Builder/AskBI YoY-by-month and moving averages with a date range, and two Builder
  tests had pinned the broken SQL. Labels are now shifted through `to_date` and compared as
  text. EXPLAIN on the live DB: the old forms fail, the new ones run.
- **`last_<n>_months` (1–120)** is accepted by the compiler and validation; chat maps any N.
  The Builder's preset list is unchanged.
- **`years` / `monthRange` on `AnalyticsSpec`** (optional, empty by default, so existing specs
  compile unchanged). They cover "2022 and 2024" and "Jan–Mar of 2024 and 2025".
  `growth_contribution` and target/forecast variance refuse them with a clear error instead of
  ignoring them.
- **Divergence ("models with revenue up while units fell"):** this was a wrong answer twice
  over. The past tense wasn't understood, "while" fuzzy-matched the colour "Pearl White", and
  the v1 template was broken (unformatted `{_MONTH_LABEL}`, plain revenue by month), so AI
  wrote the SQL.
  - Past-tense direction words are now understood, and while/but/yet are resolver stop words.
  - New compiler analysis `divergence` (two measures from one fact, a direction each, one split,
    this period vs the one before; "flat" = ±5%), with a `directions` spec field.
  - It is chat-only: hidden from the Builder menu via `CHAT_ONLY_ANALYSES`.
  - v2 answers it with its own narration, including "No model matched: …".
- **All five v1-only question types now answer on v2.** v1 templates remain only as the
  fallback when v2 declines a partial mapping.
- Tests: `tests/unit/test_compiler_periods.py` and the updated Phase 4 / Builder tests. The
  full API suite passes.

**SQL security hardening (2026-12-06):**
- **Leak closed: `automotive.mv_sales_monthly`.** The monthly rollup has a `region` (name)
  column and is readable by `askdb_reader`, but it wasn't on the region-scope list, so a
  restricted user (AI-written SQL, or the executive cockpit's brand/zone path) could get
  all-region totals. It is now rewritten to the user's zones by region name (each name maps
  to one zone; checked on the data). Verified as the reader: a North-only user gets exactly
  North's total.
- **Fail closed:** for a restricted user, SQL the parser can't read is denied when it names a
  region table. Before, the check was skipped and the regex rewrite was trusted.
- **System access blocked** (regex and parsed tree): `pg_catalog` / `information_schema` /
  `pg_*` catalog tables, every `pg_*()` function, large objects, dblink, `*_to_xml`, and
  `set_config` (which could change the row-security setting). Writes were already blocked,
  and the connection is read-only at pool and transaction level as `askdb_reader`.
- **Postgres row-level security (automotive migration 0004, written, NOT yet applied).**
  Policies for `askdb_reader` on `dim_region` (zone of the state), and on `fact_sales`,
  `fact_forecast_monthly` and `dim_dealer` (regions the reader can see).
  - For restricted users the scoped connection sets `askdb.region_zones` transaction-local
    before every statement, so a rollback can't drop it. Unset means all rows, so admins,
    unrestricted users and jobs are unaffected; this is a backstop behind the rewrite.
  - Materialized views can't carry policies; the rewrite covers them.
  - Apply with `python scripts\migrate.py automotive upgrade head`. The local `askdb_owner`
    password in `.env` was rejected, so it couldn't be applied or tested live here.
- **Not covered:** insurance (out of scope) keeps the rewrite only.
- Tests: `tests/unit/test_sql_security.py` (15). The full suite passes, and the golden set is
  60/60 (one earlier run had a single non-repeating miss).

**Fixes 2026-12-07 (in the working tree, not yet committed):**
- **The value list had not loaded since 14 Sep (commit `10c015a`).** Its SQL read `v.value` from
  subqueries aliased `v0`, `v1`…, so every chat request logged "Value dictionary unavailable" and
  matched names only from the pack's short word list. Fixed in `value_dictionary.py`
  (`dictionary_sql`); 984 values now load. The golden set still passes 60/60 live.
- **"XUV700 vs Safari" dropped Safari.** "safari" is in the pack's `generic_value_words` (also a
  plain English word) and was only trusted next to a brand. A named, unambiguous model now also
  counts. The word after "comparison with / compared to" is flagged when it matches nothing,
  instead of vanishing. Before: ₹194.88 Cr for XUV700 alone, "High confidence". After: one bar
  per model.
- **Answer cache:** 24 hours (`QUERY_CACHE_TTL_SECONDS`, was a fixed 5 minutes; the setting
  existed but was never read), up to 1,000 answers (`QUERY_CACHE_MAX_ENTRIES`). Still cleared
  when the data's as-of date changes, on catalog refresh, admin clear and restart.
- Tests: `tests/unit/test_value_dictionary_sql.py`. The full API suite passes.

---

### Phase 8 (proposed 2026-12-07): the AI reads the question into a plan

**Status (2026-12-10):** `CHAT_AI_PLAN` defaults to `primary` (user decision, see "Phase 8C/8E"
below). Earlier: built and measured (8A, results below). Code: `services/chat/ai_plan.py` (context, format,
checks, AI call), `pipeline.turn_from_plan`, `semantic_query_planner.semantic_query_for_plan`, the
mode switch in `ChatService.ask_stream`. Tests: `tests/unit/test_ai_plan.py`. Hold-out set:
`tests/golden/automotive_holdout.yaml`.

**Design correction after the spike.** The AI does not return `AnalyticsSpec` directly. It returns
a small chat plan (metric, dimensions, filters, period, analysis), which code checks and turns into
the same `QuestionPlan` the rules produce (through the follow-up state format, `state_to_plan`).
Reason: `compile_v2` still applies its question-based adjustments, and narration, follow-up memory,
chips, confidence and the answer cache all read `QuestionPlan`. So the AI path reuses every
downstream step unchanged, and `compile_v2` must accept the plan before it is used.

#### Why, and why this is not a change of direction
- Sections 1, 2 (principle 3) and 5.3 of this plan already chose this design: the language
  model's job is understanding; it returns a structured plan; the compiler writes the SQL.
- What was built: rules → plan → compiler (works, 60/60). What was not: **AI → plan**. Today's AI
  step (`llm_assist.interpret_question`) returns a rewritten *sentence*, which the rules re-read.
  So when the rules cannot read a wording, the AI's rewrite often hits the same wall.
- Evidence: the 7-day quality report (4.5% asked back, 1.8% failed), and the Safari case above:
  a plan-writing AI with the right values in its context reads "xuv700 … comparison with safri"
  without any new rule.
- The same pattern already runs in this codebase: AskBI (`analytics/bi/planning.propose`) asks the
  AI for `AnalyticsSpec` JSON, checks it with `catalog.inspect`, retries once with the error, then
  compiles. Phase 8 copies the pattern, not the module (AskBI stays untouched), and adds what
  AskBI lacks: real values in the context, and the no-silent-drop check.

#### What stays exactly as it is (the last 4–5 days of work are reused, not redone)
- The shared compiler (`compile_builder_query`) and all its shapes; `Catalog` and
  `catalog.inspect`. **No shared-compiler or spec changes in Phase 8.**
- Safety: guardrails, region rewrite, fail-closed parsing, EXPLAIN, read-only role, RLS migration.
- Answers: `narrate_v2` / `narration.py` (numbers from rows, never from the AI), charts,
  follow-up chips, history, ratings, response snapshots, the Chat Quality report.
- The value list, `chat_vocabulary.yaml`, `verified_questions.yaml`, the golden set and its runner.
- The rules pipeline. It stays whole until stage 8D, because it **is** the fallback.

#### What is new (small, in the slot the AI rewrite uses today)
| # | Piece | What it does |
|---|---|---|
| 1 | **Plan format** | `AnalyticsSpec` exactly as v2, the Builder and AskBI use it, inside a small chat wrapper: `kind` (data / clarify / unsupported), `spec`, `assumptions` (shown as "I read this as…"), `clarify` (one question + options), `unmatched` (words the AI could not place). Requested as JSON matching the schema. |
| 2 | **Context builder** | From the pack via `Catalog.capabilities()`: metrics, dimensions, analyses, periods. From the value list: only candidates for words in the question (exact + closest spellings, e.g. "safri" → Safari, Safari 2.0 Diesel), not all 984 values. Up to 5 verified questions as examples. The previous turn's spec for follow-ups. Data coverage, the latest data date (relative periods anchor to it, as today) and the April–March fiscal rule. Budget about 3k tokens. User text is marked as data, never instructions. |
| 3 | **Plan checks (code, not AI)** | (a) JSON schema; (b) `catalog.inspect` issues, the same check the Builder and AskBI use; (c) every filter value exists in the value list, spelling snapped to the real value; (d) **no silent drop**: every name-like word the resolver saw must be in the spec or in `unmatched` (`unmatched` → one clarifying question, never ignored); (e) region scope. On failure: one retry with the error text (AskBI pattern), then the fallback below. |
| 4 | **Spec entry to v2** | `compile_v2` today takes a rules `QuestionPlan` and converts it with `assist_spec`. Add an entry that takes a checked spec directly. Narration, chips and follow-up memory read the rules plan today, so stage 8A starts with a short spike to confirm how much adapter they need. This is the main integration risk, so it is checked first, not discovered late. |
| 5 | **Cache order** | Check the answer cache before any AI call. Today the AI rewrite runs before the cache check, so cached answers still spent tokens (1,345 in 30 days). |

#### Stages: each has a gate, and each is switched by one setting
`CHAT_AI_PLAN = off | shadow | rescue | primary`. The default stays `off` until 8A passes.

| Stage | What happens | Users see | Gate to move on |
|---|---|---|---|
| **8A. Measure** | Offline replay first: the AI plans the golden set, a new hold-out set, and the last 30 days of real questions. Then `shadow`: the AI plans live questions in the background, the rules still answer, results are compared in the log. | Nothing changes | On executed results: AI plan ≥ rules on golden 60, better on the hold-out set; **0 silent drops**; added p95 ≤ 2.5 s; ≤ 4k tokens per question. Numbers recorded here. |
| **8B. Rescue** | When the rules would ask back or fail (about 6% today), the AI plan answers instead of the sentence rewrite. | Fewer "did you mean" questions | Asked-back + failed rate falls in the quality report; golden 60/60; a review of 30 rescued answers finds no wrong numbers |
| **8C. Primary (decision point)** | The AI plans every new data question. Verified questions, cache hits and greetings stay on the 0-token fast lane. | Better reading of free wording | Only if 8A showed the AI plan beats the rules. **If not, 8B is a good final state.** |
| **8D. Clean-up** | Remove the rules understanding layers (question understanding, rewrites, classifier, interpret step, v1 templates). | Nothing | Only after 2 weeks on 8C with no regression in the nightly golden run and the quality report |

Rough effort: 8A about 3 days including the hold-out set, 8B about 2 days, 8C about 1 day plus the
2-week watch. Each stage is its own commit.

#### 8A results (2026-12-07, live: gemini via the configured provider, real database)
Executed-result grading with `scripts/chat_golden_eval.py` (`--cases`, `--pause 6` for the free
tier's rate limit). Hold-out: 38 new questions (6 misspellings, 6 comparisons, 8 casual, 4 periods,
5 rankings/filters, 5 follow-ups, 4 must-ask-back).

| Mode | Golden 60 | Hold-out 38 | AI used on | p50 / p95 | Tokens per AI call |
|---|---|---|---|---|---|
| `off` (rules) | 60/60 | 35/38 | 0 | 0.15 s / 0.5 s | 0 |
| `rescue` | **60/60** | 35/38 | 4 (all asked back correctly) | 0.13 s / 1.5 s | ~1.6k |
| `primary` | **47/60** | **38/38** | 52 / 37 | 1.0 s / 1.4–1.7 s | ~1.6k (avg 1,576) |

- **Silent drops: 0** in every run. The check caught the AI dropping a named value in tests, and
  unknown names (zyxwq, Ferrari, zorbex) were asked about in all modes.
- **Primary fails its gate** (it must be ≥ rules on golden). Its 13 misses are pack knowledge the
  AI is not given yet, not reading errors: "SUV" means the SUV family of car types (4 cases);
  growth / decline questions read as plain totals (2); "best selling car" / "worst region" answered
  with one row instead of the ranked list (2); top-N per group; "add Kia" to the previous filter;
  same months in two years; trend by car type in a chain (2).
- **Primary wins on the hold-out set** (38 vs 35): "what's our best city" (rules answered by
  region), "how are hyundai models doing on revenue" (rules dropped the split), and hatchback
  units (rules widened to the hatchback family). Rescue cannot help these, because the rules
  answered them wrongly without asking, so rescue never ran.
- **Fallback verified live:** with the free-tier 429s and then the open circuit breaker, every
  question fell back to the rules and was still answered correctly.
- A bug found and fixed during 8A: the AI listed plain typos ("revnue", "safri") as unmatched,
  which caused needless questions. Now an AI-listed word counts only if the value list could not
  place it either and no planned value covers it.

**Decision state:** `CHAT_AI_PLAN` stays `off` by default. `rescue` is safe (golden 60/60) but shows
no gain on these sets. `primary` needs the next step below before it can pass.

**8A-2 (2026-12-07): the pack's reading conventions applied to the AI plan.** Not
question-specific: code in `build_plan` now reads the AI's plan the way the rules read the pack.
- Value families from the value list ("suv" → SUV, Compact SUV, Mid SUV, Premium SUV).
- The default measure when none is named comes from the rules' reading of the pack
  ("top models" = units), or from the previous question in a follow-up.
- The ranking size comes only from a number the user gave; otherwise the default of 10.
- A time split only when asked ("last 6 months" is a period, "by month" a split).
- "Which X grew / declined the most" ranks X by its change. "This year" means year to date.
- Several named values add a split; carried or family values do not.
- A follow-up that only changes the time split keeps the previous breakdown.
- "These / those" filters on the previous answer's rows.
- The same months in several years ("jan-mar 2025 vs jan-mar 2024").
- No named year may be dropped (a new no-silent-drop check).
- Pack default readings ("sales", "performance") stay with the rules, like verified questions.

Pack change: `llm.synonyms` says selling / best selling / top models with no measure = units.
Hold-out fix: "hatchback" truth now uses the pack's hatchback family (Hatchback, Premium
Hatchback), the same definition the golden set already uses for "SUV". Tests: 21 in
`test_ai_plan.py`.

| Run (primary) | Golden 60 | Notes |
|---|---|---|
| 8A | 47/60 | before the conventions |
| 8A-2, round 1 | 56/60 | follow-up splits, "by quarter", two-year months left |
| 8A-2, round 2 | 59/60 | two-year months left (AI gave one range across both years) |
| 8A-2, round 3 | 35/35 run, 0 wrong | the app's weekly AI quota (500 calls/user) ran out after 35; the 25 not run had all passed in round 2 except the two-year case, now fixed and unit-tested for both AI readings |

**8A-2 final run (2026-12-07, test server with `LLM_QUOTA_ENABLED=false`, primary):**

| Set | Rules (`off`) | Primary | AI planned | Notes |
|---|---|---|---|---|
| Golden 60 | 60/60 | **60/60** | 51 | 2 provider timeouts and 3 "unsupported" fell back to the rules and still passed |
| Hold-out 38 | 35/38 | **37/38** | 36 | the one miss was a provider 503: it fell back to the rules, which miss that question |

- Accuracy gate: **passed** (golden 60/60 ≥ rules; hold-out better than rules). 0 silent drops.
  About 1.6k tokens per AI call (gate ≤ 4k).
- Latency gate (added p95 ≤ 2.5 s): **not met in this run.** AI calls took about 5 s typical and
  up to 20 s, with 503s and 3 timeouts from the provider during the run. Earlier runs the same day
  measured about 1.0 s average and a 1.7 s maximum. So latency depends on the provider's state,
  and needs a re-check (or a stronger or paid tier) before primary is switched on.
- Every provider failure fell back to the rules as designed; none became an error or a wrong
  answer.
Also found, and fixed the same day: when the weekly AI quota was used up, the chat route
refused every question (even "hi") with `quota_exceeded`. Now the request runs with the AI
paused (`services.llm.pause_ai`, request-scoped, see the "Quota" line below). Verified live
with a used-up quota: "hi" got the greeting, "revenue by make in 2025" was answered with the
note, the misspelt Safari question asked "Did you mean Safari?", and no AI provider call was
made. Tests: `tests/unit/test_chat_ai_paused.py`.

#### Phase 8C/8E (2026-12-09/10): the AI reads first; rules and the semantic layer are its harness
Decision (user): the LLM reads every new data question; rules and the semantic layer support
and check it, they never overrule it. `CHAT_AI_PLAN` now defaults to `primary`.

| Stage | What it does | Where |
|---|---|---|
| 1. AI first | Primary by default. The parser no longer overrides the AI's period; it fills one the AI left out and checks the rest: a named period the plan doesn't answer means one retry, then a question to the user. The AI's own "ask" / "unsupported" reach the user (the rules no longer answer over them). A rules fallback is labelled. | `ai_plan._period`, `period_conflict`, service |
| 2. Say what users ask | `compare` (previous period / previous year, same elapsed days; a total or one split; the compiler's growth comparison now also works without a dimension). `then`: a second step run on step 1's top items (a share step keeps every value). | `build_plan`, `_second_step`, `ChatService._run_first_step`, compiler `_render_period_compare` |
| 3. Nothing dropped silently | Question parts ("…, and how…") must each be answered, or listed in `unanswered` and told to the user. Spell-checker no longer turns real words into field names. "last 4 quarters" is a period, not a top-4. | `question_parts`, `spell.py`, `_COUNT` |
| 4. Shrink the room to be wrong | (1) The prompt carries a semantic brief from the pack: glossary meanings and rules, entities, hierarchies, domain rules (SQL-level rules left to the compiler) and the keyword reading as a hint. (2) Cross-check: a measure or split the wording plainly names must be in the plan; else retry, then the user picks between readings. (6) `CHAT_AI_SQL_ENABLED` (default off): in primary mode no AI-written SQL reaches users; an unshaped question is asked back. | `semantic_brief`, `reading_conflicts`, service |
| 5. Catch wrong-looking results | Partial first/last period, shares over 100%, items with no earlier value, a one-row ranking: said with the answer. | `result_checks.py` |
| 6. Visible and fixable | Every answer says "I read this as …"; AI answers offer the keyword reading and close alternatives as "Did you mean" chips. Thumbs-up answers appear on Admin → Chat quality as lock candidates; a pasted `plan:` entry in `verified_questions.yaml` locks the exact plan (0 tokens, same answer every time). `scripts/nightly_chat_check.py` runs the golden set and flags regressions against the previous night. | service, `quality.py`, `chat_vocabulary.verified_plan` |

| 7. Plan cache and live status | Plan cache (`plan_cache.py`, `CHAT_PLAN_CACHE_DAYS`=30): an AI reading of the exact same standalone question is reused from query history across days and data refreshes (SQL reruns on fresh data); dropped on pack/prompt change (`AI_PLAN_VERSION` + pack hash), thumbs-down, follow-ups, two-step plans or unanswered parts. Live status: `status` SSE events at real steps (reading, AI retry, checking the reading, step 1/2, query, result checks, writing), shown as one shimmering line with a timer after 5 s, a "taking longer" note after 15 s and "Show steps". | `plan_cache.py`, service `_status`, web `live-status.tsx` |

Live checks (Gemini, real data to 2026-11-23): this quarter vs last quarter; region share last
quarter and over 4 quarters; top 3 makes by growth and their dealers; Hyundai YTD vs last year by
model; top 5 dealers by units; profit margin (refused with the closest answerable reading) all
answered correctly. Open: provider latency (3–24 s, occasional timeouts) needs a model-tier
decision; the full golden / hold-out run is pending on the office laptop.

#### Fallback plan
- **Per question.** AI timeout, quota exhausted, invalid JSON after one retry, or failed checks →
  the rules pipeline answers, exactly as today. If the rules cannot answer either → one clarifying
  question. Never a guess and never a raw error.
- **AI-written SQL** stays the rare escape lane only (no compiler shape fits), labelled
  "AI-generated", with the same guardrails. It is not widened in Phase 8.
- **Whole feature.** Set `CHAT_AI_PLAN=off` and restart: back to today's behaviour, no deploy,
  no data change. Phase 8 adds no tables, migrations or shared-compiler changes, so nothing has
  to be rolled back in the database.
- **Quota.** When a user's weekly AI quota is used up, their chat requests run with the AI
  paused: every AI step falls back to its no-AI path (rules for data, templates for small
  talk). Data answers say so and when the allowance resets. History records `aiPaused`, and
  these answers are not stored in the answer cache. Earlier cached answers are still served.
  Each question still writes one `llm_usage` row, which counts toward the weekly call limit
  (existing governance; unchanged here).
- **Code.** Each stage is a separate commit on top of a known-good commit (golden 60/60), so any
  stage can be reverted alone.

#### Rules for this phase (mistakes not to repeat)
- No big-bang rewrite. The rules code is deleted only in 8D, after the AI path has proven itself.
- No new routing layer. The AI plan takes the slot of the AI rewrite (8B) and later of the rules
  understanding (8C). It replaces, it does not stack.
- The AI never writes SQL for normal questions and never writes numbers in answers.
- No question-specific code (no "Safari" rule). Fixes go into the pack, the context or the checks.
- Not "done" on mocked tests. Every gate is measured live (real AI, real database) and recorded
  here with numbers.
- Out of scope: AskBI, Builder, the shared compiler, insurance, RAG.

#### Before 8A starts
1. Commit the 2026-12-07 fixes. The working value list is required context for the AI.
2. Write the hold-out set (about 100 questions, from real history, not by the person tuning
   prompts): misspellings, comparisons, follow-ups, casual wording, questions we cannot answer.
3. The spike from item 4 above (narration and memory from a spec).
4. Measure the current model (`gemini-3.5-flash-lite`) for plan accuracy and latency. A stronger
   model is only considered if it fails the 8A gate.

**Testing budget:** while working, run only the golden groups a change touches
(`--only <group>`). Run the full set once at the end of each phase. Throwaway probes are for new
question kinds only, and are capped at about 15 questions.

**Open point:** a live check of the insurance pack needs an insurance database. Until one
exists, its exit criterion is offline: each question must plan and compile against the pack.

---

## 14. Risks and how we handle them

| Risk | Mitigation |
|---|---|
| Office LLM is slow or returns malformed JSON | Measure first; structured-output mode where supported; one retry with error feedback; rule fallback; never surface raw validation errors |
| Rule parser and LLM disagree | Verified > high-confidence rules > LLM; disagreements logged for review |
| Overfitting to benchmark questions | Hold-out set written separately; no question-specific code (e.g. no hard-coded city names) |
| Multi-fact double counting | Compiler aggregates per fact before joining; tests on actual vs target |
| Scope creep into more report surfaces | Chat engine first; AskBI/Workspace can later call the same IR + compiler |
| "Works in tests, fails in office" | Phase exit requires live acceptance runs with recorded results |
