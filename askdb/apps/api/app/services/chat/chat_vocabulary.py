"""Chat-only domain vocabulary, read from ``semantic/packs/<industry>/chat_vocabulary.yaml``.

The words a domain uses live in its pack, not in code: a new client domain edits YAML only.
This module imports nothing from the chat services, so every chat module can use it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.core.config import APP_ROOT, Industry


@dataclass(frozen=True, slots=True)
class DefaultReading:
    """A bare ask ("sales", "performance") answered as a concrete question, with a note."""

    reading: str
    note: str
    asks: frozenset[str] = frozenset()
    patterns: tuple[re.Pattern[str], ...] = ()

    def matches(self, normalized_ask: str) -> bool:
        return normalized_ask in self.asks or any(p.match(normalized_ask) for p in self.patterns)


@dataclass(frozen=True, slots=True)
class ValueRule:
    """A word that always means one filter value ("SUVs" -> car type SUV, "grade A")."""

    pattern: re.Pattern[str]
    column: str
    value: str  # "{1}" takes the first non-empty captured group, upper-cased
    label: str

    def value_for(self, match: re.Match[str]) -> str:
        if self.value != "{1}":
            return self.value
        return next((g for g in match.groups() if g), "").upper()


@dataclass(frozen=True, slots=True)
class Messages:
    """What the chat says in this domain's words."""

    unknown_name: str = "“{term}” isn't a name in the data."
    known_values: str = ""
    unknown_name_option: str = ""
    suggestions: tuple[str, ...] = ()
    # Next questions that keep the user's scope: "{scope}", "{value}" and "{values}" are
    # filled from what was asked (values of the pack's `lead_column`).
    scoped_suggestions: tuple[str, ...] = ()
    one_value_suggestions: tuple[str, ...] = ()
    several_values_suggestions: tuple[str, ...] = ()
    unsupported_title: str = "That isn't in the data yet"
    timeout_hint: str = "A narrower period will be faster:"


@dataclass(frozen=True, slots=True)
class LlmHints:
    """The vocabulary and examples the LLM fallback rewrites questions with."""

    metrics: str = ""
    dimensions: str = ""
    value_keys: tuple[str, ...] = ()
    synonyms: str = ""
    examples: tuple[tuple[str, str | None], ...] = ()


@dataclass(frozen=True, slots=True)
class ChatVocabulary:
    unavailable: tuple[tuple[tuple[str, ...], str, str, tuple[str, ...]], ...] = ()
    generic_value_words: frozenset[str] = frozenset()
    known_words: frozenset[str] = frozenset()
    # (dimension key, regex) in question order of precedence: how users name each split.
    dimension_words: tuple[tuple[str, re.Pattern[str]], ...] = ()
    default_readings: tuple[DefaultReading, ...] = ()
    # Offered when a question names no measure at all ("show me the numbers").
    vague_options: tuple[str, ...] = ()
    # Words naming what the question is about (dealer, salesperson, vehicle, ...).
    entity_words: dict[str, re.Pattern[str]] | None = None
    value_rules: tuple[ValueRule, ...] = ()
    # Entity kind -> filter columns (leaf names) that imply it.
    entity_columns: dict[str, frozenset[str]] | None = None
    # Filter column (leaf name) -> the dimension that splits by it.
    filter_dimensions: dict[str, str] | None = None
    # Dimensions answering the same question as an entity's default split.
    dimension_families: dict[str, frozenset[str]] | None = None
    # Words after "per / for each" naming the ranking partition.
    scope_words: dict[str, str] | None = None
    # Measure used when only plan words (target, forecast) are named.
    plan_metric: str = ""
    # Filter columns (leaf names) describing what was asked about, and where.
    subject_columns: tuple[str, ...] = ()
    place_columns: tuple[str, ...] = ()
    # The main named thing (brand): listed when a name isn't found, used in suggestions.
    lead_column: str = ""
    # Fact table -> its date column; the first is the main fact ("data as of").
    date_columns: dict[str, str] | None = None
    # Offered as "Top <subject> by <metric>" when a ranking names no subject.
    ranking_subjects: tuple[str, ...] = ()
    # Follow-up chips: (dimension, word shown), offered in this order after an answer.
    followup_splits: tuple[tuple[str, str], ...] = ()
    # "Why" questions: the split that shows what moved the measure, first unpinned one wins.
    driver_splits: tuple[str, ...] = ()
    messages: Messages = Messages()
    llm: LlmHints = LlmHints()

    def entity(self, name: str) -> re.Pattern[str] | None:
        return (self.entity_words or {}).get(name)

    def entity_of_column(self, column: str) -> str | None:
        """The entity a filter column implies ("...dim_carline.make" -> vehicle)."""
        leaf = column.rsplit(".", 1)[-1].casefold()
        return next(
            (name for name, cols in (self.entity_columns or {}).items() if leaf in cols), None
        )


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", (text or "").casefold())).strip()


def _ask(text: str) -> str:
    """Same normalisation as question_understanding._normalized_ask."""
    return re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" ?.!")


@lru_cache(maxsize=8)
def load_chat_vocabulary(industry: Industry, packs_dir: str | None = None) -> ChatVocabulary:
    """Chat-only rules from ``semantic/packs/<industry>/chat_vocabulary.yaml``."""
    root = Path(packs_dir) if packs_dir else APP_ROOT / "semantic" / "packs"
    path = root / industry.value / "chat_vocabulary.yaml"
    if not path.is_file():
        return ChatVocabulary()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    unavailable = tuple(
        (
            tuple(normalize(str(term)) for term in item.get("terms") or [] if str(term).strip()),
            str(item.get("kind") or "metric"),
            " ".join(str(item.get("message") or "").split()),
            tuple(str(alt) for alt in item.get("alternatives") or []),
        )
        for item in raw.get("unavailable") or []
    )
    dimension_words = tuple(
        (str(item["dimension"]), re.compile("|".join(item.get("patterns") or []), re.I))
        for item in raw.get("dimension_words") or []
        if item.get("dimension") and item.get("patterns")
    )
    default_readings = tuple(
        DefaultReading(
            reading=str(item["reading"]),
            note=" ".join(str(item.get("note") or "").split()),
            asks=frozenset(_ask(str(a)) for a in item.get("asks") or []),
            patterns=tuple(re.compile(str(p), re.I) for p in item.get("patterns") or []),
        )
        for item in raw.get("default_readings") or []
        if item.get("reading")
    )
    entity_words = {
        str(name): re.compile("|".join(str(p) for p in patterns), re.I)
        for name, patterns in (raw.get("entity_words") or {}).items()
        if patterns
    }
    value_rules = tuple(
        ValueRule(
            pattern=re.compile(str(item["pattern"]), 0 if item.get("case_sensitive") else re.I),
            column=str(item["column"]),
            value=str(item["value"]),
            label=str(item.get("label") or f"{item['column']} = {item['value']}"),
        )
        for item in raw.get("value_rules") or []
        if item.get("pattern") and item.get("column") and item.get("value")
    )
    families = {
        str(name): frozenset(str(d) for d in dims)
        for name, dims in (raw.get("dimension_families") or {}).items()
    }
    msg = raw.get("messages") or {}
    llm = raw.get("llm") or {}
    return ChatVocabulary(
        unavailable=unavailable,
        generic_value_words=frozenset(
            normalize(str(w)) for w in raw.get("generic_value_words") or []
        ),
        known_words=frozenset(normalize(str(w)) for w in raw.get("known_words") or []),
        dimension_words=dimension_words,
        default_readings=default_readings,
        vague_options=tuple(str(o) for o in raw.get("vague_options") or []),
        entity_words=entity_words or None,
        value_rules=value_rules,
        entity_columns={
            str(name): frozenset(str(c).casefold() for c in cols)
            for name, cols in (raw.get("entity_columns") or {}).items()
        }
        or None,
        filter_dimensions={str(k): str(v) for k, v in (raw.get("filter_dimensions") or {}).items()}
        or None,
        dimension_families=families or None,
        scope_words={str(k): str(v) for k, v in (raw.get("scope_words") or {}).items()} or None,
        plan_metric=str(raw.get("plan_metric") or ""),
        subject_columns=tuple(str(c) for c in raw.get("subject_columns") or []),
        place_columns=tuple(
            str(c) for c in raw.get("place_columns") or ("city", "region_name")
        ),
        lead_column=str(raw.get("lead_column") or ""),
        date_columns={str(k): str(v) for k, v in (raw.get("date_columns") or {}).items()}
        or None,
        ranking_subjects=tuple(str(s) for s in raw.get("ranking_subjects") or []),
        followup_splits=tuple(
            (str(dim), str(word)) for dim, word in (raw.get("followup_splits") or {}).items()
        ),
        driver_splits=tuple(str(d) for d in raw.get("driver_splits") or []),
        messages=Messages(
            **{
                key: (
                    tuple(str(s) for s in value)
                    if isinstance(value, list)
                    else " ".join(str(value).split())
                )
                for key, value in msg.items()
                if key in Messages.__dataclass_fields__ and value
            }
        ),
        llm=LlmHints(
            metrics=" ".join(str(llm.get("metrics") or "").split()),
            dimensions=" ".join(str(llm.get("dimensions") or "").split()),
            value_keys=tuple(str(k) for k in llm.get("value_keys") or []),
            synonyms=" ".join(str(llm.get("synonyms") or "").split()),
            examples=tuple(
                (str(item["ask"]), item.get("question"))
                for item in llm.get("examples") or []
                if item.get("ask")
            ),
        ),
    )


def verified_reading(
    industry: Industry, question: str, packs_dir: str | None = None
) -> str | None:
    """The reviewed reading of a question, from ``<pack>/verified_questions.yaml``.

    An admin promotes a misread question by adding {question, reads_as}; the chat then plans
    ``reads_as`` through the normal pipeline. The file is re-read when it changes, so a
    promotion applies without a restart.
    """
    root = Path(packs_dir) if packs_dir else APP_ROOT / "semantic" / "packs"
    path = root / industry.value / "verified_questions.yaml"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    return _verified(str(path), stamp).get(normalize(question))


@lru_cache(maxsize=8)
def _verified(path: str, stamp: int) -> dict[str, str]:
    del stamp  # part of the cache key only: a changed file is a new entry
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {
        normalize(str(item["question"])): " ".join(str(item["reads_as"]).split())
        for item in raw.get("verified") or []
        # An entry with a locked plan is answered from the plan, not re-read from text.
        if item.get("question") and item.get("reads_as") and not isinstance(item.get("plan"), dict)
    }


def verified_plan(
    industry: Industry, question: str, packs_dir: str | None = None
) -> dict[str, Any] | None:
    """A locked plan for a question, from ``verified_questions.yaml`` (``plan:``).

    Stronger than ``reads_as``: the exact plan an answer was confirmed with (the Chat quality
    page offers it for thumbs-up answers), so the question gets the same answer every time,
    with no AI call and no re-reading.
    """
    root = Path(packs_dir) if packs_dir else APP_ROOT / "semantic" / "packs"
    path = root / industry.value / "verified_questions.yaml"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return None
    return _verified_plans(str(path), stamp).get(normalize(question))


@lru_cache(maxsize=8)
def _verified_plans(path: str, stamp: int) -> dict[str, dict[str, Any]]:
    del stamp
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return {
        normalize(str(item["question"])): dict(item["plan"])
        for item in raw.get("verified") or []
        if item.get("question") and isinstance(item.get("plan"), dict) and item["plan"].get("metric")
    }


def all_vocabularies() -> tuple[ChatVocabulary, ...]:
    """Every pack's vocabulary; for lookups that are keyed by column, not by industry."""
    return tuple(load_chat_vocabulary(industry) for industry in Industry)
