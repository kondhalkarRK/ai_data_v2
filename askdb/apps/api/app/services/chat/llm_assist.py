"""LLM reasoning under governance.

The LLM never answers from the raw prompt alone:

* ``plan_spec`` turns the planner's structured plan into hard requirements
  (metric formula, mandatory filters, partition, window, period).
* ``generate_validated_sql`` runs Generate -> Validate -> Repair -> Validate.
  Only SQL the validator approves is returned.
* ``interpret_question`` asks the LLM to restate an unclear question in the
  governed vocabulary; the semantic pipeline then plans the restatement.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.core.config import Industry, Settings
from app.services.chat.chat_vocabulary import load_chat_vocabulary
from app.services.chat.question_understanding import QuestionPlan, filter_predicate
from app.services.llm import active_llm, complete_chat, complete_text

_FORMULA: dict[str, str] = {
    "revenue": "SUM(fact_sales.total_sales)",
    "units": "SUM(fact_sales.order_qty)",
    "orders": "COUNT(DISTINCT fact_sales.order_id)",
    "average_selling_price": "SUM(total_sales) / NULLIF(SUM(order_qty), 0)",
    "premium": "SUM(fact_policy_monthly.written_premium)",
    "earned_premium": "SUM(fact_policy_monthly.earned_premium)",
    "claims_incurred": "SUM(fact_claims.incurred_amount)",
    "claims_paid": "SUM(fact_claims.paid_amount)",
    "claim_count": "COUNT(DISTINCT fact_claims.claim_id)",
    "severity": "SUM(incurred_amount) / NULLIF(COUNT(DISTINCT claim_id), 0)",
    "loss_ratio": "SUM(claims incurred) / NULLIF(SUM(earned premium), 0), same grain",
    "frequency": "COUNT(DISTINCT claim_id) / NULLIF(SUM(exposure_units), 0)",
}


def plan_spec(plan: QuestionPlan) -> str:
    """Requirements the generated SQL must satisfy; the validator enforces the same rules."""
    lines = ["QUERY PLAN (mandatory — the validator rejects SQL that deviates):"]
    lines.append(f"- Metric: {plan.metric} = {_FORMULA.get(plan.metric, plan.metric)}")
    if plan.dimensions:
        lines.append(f"- Group by (in this order): {', '.join(plan.dimensions)}")
    for filt in plan.filters:
        lines.append(f"- Filter: {filter_predicate(filt.column, filt)}")
    if plan.period is not None:
        if plan.period.start and plan.period.end:
            lines.append(
                f"- Period {plan.period.label}: date >= '{plan.period.start.isoformat()}' "
                f"AND date < '{plan.period.end.isoformat()}'"
            )
        elif plan.period.years:
            lines.append(f"- Years: {', '.join(str(y) for y in plan.period.years)}")
        else:
            lines.append(
                f"- Period {plan.period.label}: relative to MAX(date) in the fact table"
            )
    elif plan.year_filter:
        lines.append(f"- Year: EXTRACT(YEAR FROM date) = {plan.year_filter}")
    analysis = plan.analysis
    if analysis == "top_n_per_group":
        lines.append(
            f"- ROW_NUMBER() OVER (PARTITION BY {', '.join(plan.partition_by)} ORDER BY metric "
            f"{plan.order_direction.upper()}); keep row_number <= {plan.limit}. "
            "Never partition by the ranked dimension."
        )
    elif analysis == "period_growth":
        partition = (
            f"PARTITION BY {', '.join(plan.partition_by)} " if plan.partition_by else ""
        )
        lines.append(f"- Growth % with LAG(metric) OVER ({partition}ORDER BY {plan.time_grain})")
    elif analysis == "running_total":
        lines.append(
            "- Running total: SUM(metric) OVER (ORDER BY period ROWS BETWEEN UNBOUNDED "
            "PRECEDING AND CURRENT ROW)"
        )
    elif analysis == "moving_average":
        preceding = max(1, (plan.window_months or 3) - 1)
        lines.append(
            f"- Moving average: AVG(metric) OVER (ORDER BY period ROWS BETWEEN {preceding} "
            "PRECEDING AND CURRENT ROW)"
        )
    elif analysis == "growth_ranking":
        lines.append(
            "- Compare the latest 12 months with the previous 12 months (anchored at "
            "MAX(date)); growth % = (current - previous) / previous; order by growth "
            f"{plan.order_direction.upper()}"
        )
    elif analysis == "divergence":
        moves = ", ".join(f"{metric} {direction}" for metric, direction in plan.divergence)
        lines.append(
            "- Latest 12 months vs previous 12 months per group; keep groups where "
            f"{moves}"
        )
    elif plan.intent == "ranking":
        lines.append(f"- ORDER BY metric {plan.order_direction.upper()} LIMIT {plan.limit}")
    return "\n".join(lines)


@dataclass(slots=True)
class LlmSqlOutcome:
    sql: str | None = None
    attempts: int = 0
    repaired: bool = False
    error: str | None = None
    rejected: list[str] = field(default_factory=list)
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    circuit_open: bool = False


async def generate_validated_sql(
    *,
    settings: Settings,
    industry: Industry,
    question: str,
    plan: QuestionPlan,
    schema_hints: str,
    validate: Callable[[str], tuple[bool, str | None]],
    prior_sql: str | None = None,
    model_override: str | None = None,
    temperature: float | None = None,
    top_p: float | None = None,
    top_k: int | None = None,
    max_repairs: int = 1,
    initial_feedback: str | None = None,
) -> LlmSqlOutcome:
    """Generate -> Validate -> Repair -> Validate. Returns SQL only when approved."""
    outcome = LlmSqlOutcome()
    hints = f"{schema_hints}\n\n{plan_spec(plan)}"
    feedback: str | None = initial_feedback
    for attempt in range(1 + max_repairs):
        result = await complete_chat(
            settings=settings,
            industry=industry,
            question=question,
            schema_hints=hints,
            prior_sql=prior_sql,
            model_override=model_override,
            temperature=0.0 if attempt else temperature,
            top_p=top_p,
            top_k=top_k,
            feedback=feedback,
        )
        outcome.attempts += 1
        outcome.model = result.model
        outcome.prompt_tokens += result.prompt_tokens
        outcome.completion_tokens += result.completion_tokens
        if result.circuit_open:
            outcome.circuit_open = True
            outcome.error = result.error
            return outcome
        if not result.sql:
            outcome.error = result.error or "empty response"
            return outcome
        ok, reason = validate(result.sql)
        if ok:
            outcome.sql = result.sql
            outcome.repaired = attempt > 0
            return outcome
        outcome.rejected.append(reason or "rejected")
        feedback = f"Validator: {reason}\nRejected SQL:\n{result.sql}"
    outcome.error = outcome.rejected[-1] if outcome.rejected else "rejected"
    return outcome


# Fallbacks for packs whose chat_vocabulary.yaml has no `llm` section (automotive's has).
_INDUSTRY_METRICS: dict[Industry, str] = {
    Industry.INSURANCE: (
        "written premium, earned premium, claims incurred, claims paid, claim count, "
        "loss ratio, claim severity, claim frequency, renewal rate, approval rate"
    ),
}
_INDUSTRY_DIMENSIONS: dict[Industry, str] = {
    Industry.INSURANCE: (
        "month, quarter, year, product, line of business, coverage type, coverage tier, "
        "agent, channel, branch, region, state, claim status, claim type, policy status"
    ),
}
_VALUE_KEYS: dict[Industry, tuple[str, ...]] = {
    Industry.INSURANCE: ("line_of_business", "coverage_type", "channel_name", "state_name"),
}
# Used when a pack gives no synonyms/examples of its own.
_DEFAULT_SYNONYMS = "turnover or money made = revenue"
_DEFAULT_EXAMPLES: tuple[tuple[str, str | None], ...] = (
    ("what is our profit margin", None),
)


def interpretation_vocabulary(industry: Industry, resolver: Any) -> str:
    hints = load_chat_vocabulary(industry).llm
    values: list[str] = []
    for key in hints.value_keys or _VALUE_KEYS.get(industry, ()):
        names = resolver.canonical_values(key)[:15] if resolver is not None else []
        if names:
            values.append(f"{key}: {', '.join(names)}")
    return (
        f"Metrics: {hints.metrics or _INDUSTRY_METRICS.get(industry, '')}\n"
        f"Dimensions: {hints.dimensions or _INDUSTRY_DIMENSIONS.get(industry, '')}\n"
        + "\n".join(values)
    )


_JSON = re.compile(r"\{[\s\S]*\}")


async def interpret_question(
    *,
    settings: Settings,
    industry: Industry,
    question: str,
    vocabulary: str,
    model_override: str | None = None,
) -> tuple[str | None, int, int]:
    """Restate a question in governed vocabulary. Returns (question or None, tokens in, out)."""
    # Verified live 2026-12-05 (gemini-3.5-flash-lite): a bare "use ONLY the listed words"
    # rule made the model refuse plain synonyms ("turnover per zone"). It now maps synonyms,
    # plurals and spelling onto the listed terms and refuses only questions about other data.
    hints = load_chat_vocabulary(industry).llm
    examples = "".join(
        f'"{ask}" -> {json.dumps({"question": answer})}\n'
        for ask, answer in (hints.examples or _DEFAULT_EXAMPLES)
    )
    system = (
        f"You rewrite {industry.value} analytics questions for a governed semantic layer.\n"
        "Rewrite the question using the metrics, dimensions and values listed below. Map "
        "synonyms, plurals, spelling mistakes and casual wording onto the closest listed term "
        f"({hints.synonyms or _DEFAULT_SYNONYMS}). Keep every name, place, period, filter and "
        "ranking word (top, best, least, worst) the user gave; never invent one and never "
        "drop one.\n"
        'Return {"question": null} only when the question asks for data that is not listed '
        "(profit, margin, inventory, customers' names) or is not about this data at all.\n"
        'Reply with JSON only: {"question": "<one short question>"}.\n'
        f"Examples:\n{examples}\n"
        f"{vocabulary}"
    )
    result = await complete_text(
        settings=settings,
        system=system,
        user=question,
        max_tokens=200,
        model_override=model_override,
    )
    found = _JSON.search(result.content or "")
    rewritten: str | None = None
    if found:
        try:
            value = json.loads(found.group(0)).get("question")
        except (ValueError, AttributeError):
            value = None
        if isinstance(value, str) and value.strip() and value.strip() != question.strip():
            rewritten = value.strip()[:240]
    return rewritten, result.prompt_tokens, result.completion_tokens


ClassifierIntent = Literal[
    "DATA_QUERY",
    "DATA_FOLLOW_UP",
    "CLARIFICATION",
    "GENERAL_CHAT",
    "GENERAL_KNOWLEDGE",
    "APP_HELP",
    "DOCUMENT_QUERY",
    "UNSUPPORTED",
    "OUT_OF_SCOPE_LIVE",
]


class ClassifierVerdict(BaseModel):
    model_config = ConfigDict(extra="ignore")

    intent: ClassifierIntent
    resolved_question: str | None = Field(default=None, max_length=300)
    needs_clarification: bool
    clarification_question: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _consistent(self) -> ClassifierVerdict:
        if self.needs_clarification and not (self.clarification_question or "").strip():
            raise ValueError("needs_clarification requires clarification_question")
        if (
            self.intent in {"DATA_QUERY", "DATA_FOLLOW_UP"}
            and not self.needs_clarification
            and not (self.resolved_question or "").strip()
        ):
            raise ValueError("data intents require resolved_question")
        return self


@dataclass(slots=True)
class ClassifierOutcome:
    verdict: ClassifierVerdict | None
    model: str
    prompt_tokens: int
    completion_tokens: int
    failure: str | None = None


async def classify_and_resolve(
    *,
    settings: Settings,
    industry: Industry,
    question: str,
    vocabulary: str,
    previous_question: str | None = None,
    model_override: str | None = None,
) -> ClassifierOutcome:
    """One structured call: intent + governed restatement. Replaces ``interpret_question``.

    Any timeout, provider error or JSON that fails validation returns ``verdict=None``;
    the caller must then ask the user to clarify rather than guess.
    """
    context = f"Previous data question: {previous_question}\n" if previous_question else ""
    system = (
        f"You route messages for a governed {industry.value} analytics assistant. Return ONLY "
        "a JSON object with keys intent, resolved_question, needs_clarification, "
        "clarification_question.\n"
        "intent is one of DATA_QUERY, DATA_FOLLOW_UP, CLARIFICATION, GENERAL_CHAT, "
        "GENERAL_KNOWLEDGE, APP_HELP, DOCUMENT_QUERY, UNSUPPORTED, OUT_OF_SCOPE_LIVE.\n"
        "For DATA_QUERY or DATA_FOLLOW_UP, resolved_question restates the request as one short "
        "question using ONLY the metrics, dimensions and values listed; keep every brand, "
        "place, period and filter the user gave and never invent one. If the request cannot "
        "be expressed with this vocabulary or is ambiguous, set needs_clarification true and "
        "write one short clarification_question. Never answer the question yourself.\n\n"
        f"{context}{vocabulary}"
    )
    model = (
        (model_override or "").strip()
        or (settings.chat_classifier_model or "").strip()
        or active_llm(settings).model
    )
    result = await complete_text(
        settings=settings,
        system=system,
        user=question,
        max_tokens=settings.chat_classifier_max_completion_tokens,
        model_override=model,
    )
    tokens = (result.prompt_tokens, result.completion_tokens)
    if result.timed_out:
        return ClassifierOutcome(None, model, *tokens, failure="timeout")
    # complete_text reuses the SQL client, which flags every non-SQL reply as an error;
    # only a missing body is a real failure here.
    if result.circuit_open or not (result.content or "").strip():
        return ClassifierOutcome(None, model, *tokens, failure="error")
    found = _JSON.search(result.content or "")
    if found is None:
        return ClassifierOutcome(None, model, *tokens, failure="invalid_json")
    try:
        verdict = ClassifierVerdict.model_validate(json.loads(found.group(0)))
    except (ValueError, ValidationError):
        return ClassifierOutcome(None, model, *tokens, failure="invalid_json")
    return ClassifierOutcome(verdict, model, *tokens)
