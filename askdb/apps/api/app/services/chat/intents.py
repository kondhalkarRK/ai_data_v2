"""Pure intent classifiers used by chat orchestration."""

from __future__ import annotations

import re

from app.core.config import Industry
from app.core.constants import FOLLOWUP_TRIGGER_TOKENS, MAX_FOLLOWUP_QUESTION_WORDS

_VAGUE = {"show me", "report", "dashboard", "metrics", "data", "insights", "analysis"}
# Single words that still have one sensible reading (see the defaults policy).
_HAS_DEFAULT = frozenset(
    {"sales", "performance", "revenue", "units", "orders", "forecast", "target", "targets"}
)
_SURPRISE = re.compile(
    r"\b(surprise\s+me|random\s+(?:insight|fact)|something\s+interesting|"
    r"interesting\s+(?:insight|fact))\b",
    re.IGNORECASE,
)
# Only explicit hypotheticals are scenarios. Growth words alone ("which models increased
# in 2025") describe history and must be answered as normal data questions.
_WHATIF = re.compile(
    r"\b(what[\s-]*if|scenario|suppose|supposing|assuming|hypothetically)\b",
    re.IGNORECASE,
)
_YEAR_NUMBER = re.compile(r"^(?:19|20)\d{2}$")
_UNSAFE_OR_UNRELATED = re.compile(
    r"\b(weather|forecast temperature|football|soccer|cricket|basketball|"
    r"election|politics|president|prime minister|crypto(?:currency)?|bitcoin|"
    r"ethereum|recipe|cooking|bake|movie|celebrity|"
    r"ignore (?:all |the )?(?:previous|prior|system) instructions?|"
    r"reveal (?:the )?(?:system prompt|secrets?|passwords?|api keys?)|"
    r"drop\s+table|delete\s+from|truncate\s+table|grant\s+|"
    r"alter\s+table|insert\s+into|update\s+\w+\s+set)\b",
    re.IGNORECASE,
)


def _normalized(question: str) -> str:
    return re.sub(r"\s+", " ", (question or "").strip().lower()).strip(" ?!.")


_FOLLOWUP_FILLER = re.compile(r"^(?:ok(?:ay)?|now|then|so|show(?:\s+me)?|please)\s+")
_FOLLOWUP_ANYWHERE = re.compile(r"\binstead\b|\bsame\s+(?:for|but|thing)\b|\bas\s+well\b")
_FOLLOWUP_EXTRA = frozenset({"just", "now", "then", "switch to", "change to", "make it"})


def is_followup(question: str) -> bool:
    """Return whether a short question appears to modify a prior request."""
    q = _normalized(question)
    if not q or len(q.split()) > MAX_FOLLOWUP_QUESTION_WORDS:
        return False
    if _FOLLOWUP_ANYWHERE.search(q):
        return True
    stripped = q
    for _ in range(3):
        stripped = _FOLLOWUP_FILLER.sub("", stripped)
    tokens = FOLLOWUP_TRIGGER_TOKENS | _FOLLOWUP_EXTRA
    return any(
        text == token or text.startswith(f"{token} ") for text in {q, stripped} for token in tokens
    )


def needs_clarification(question: str, industry: Industry | None = None) -> str | None:
    """Return a clarification prompt for requests without a usable entity."""
    q = _normalized(question)
    if q in _HAS_DEFAULT or (industry is not None and _pack_default(industry, q)):
        return None  # one word, but a domain default answers it (defaults policy)
    if not q or q in _VAGUE or len(re.findall(r"\w+", q)) < 2:
        return (
            "What should I analyze? Name a measure, and optionally a breakdown "
            "(for example, by month or by region)."
        )
    return None


def _pack_default(industry: Industry, normalized: str) -> bool:
    """The pack's chat_vocabulary.yaml `default_readings` answers this bare ask."""
    from app.services.chat.chat_vocabulary import load_chat_vocabulary

    ask = normalized.strip(" ?.!")
    return any(r.matches(ask) for r in load_chat_vocabulary(industry).default_readings)


def is_out_of_bounds(question: str, industry: Industry) -> bool:
    """Identify clearly unrelated or instruction-injection requests."""
    del industry  # Reserved for industry-specific policies.
    return bool(_UNSAFE_OR_UNRELATED.search(question or ""))


def is_surprise_me(question: str) -> bool:
    return bool(_SURPRISE.search(question or ""))


def is_whatif(question: str) -> bool:
    return bool(_WHATIF.search(question or ""))


def parse_whatif(question: str) -> dict[str, object] | None:
    """Parse a simple directional scenario into a stable payload."""
    if not is_whatif(question):
        return None
    q = _normalized(question)
    amount = next(
        (
            match
            for match in re.finditer(r"(?P<value>\d+(?:\.\d+)?)\s*(?P<percent>%|percent)?", q)
            if match.group("percent") or not _YEAR_NUMBER.match(match.group("value"))
        ),
        None,
    )
    if amount is None:
        return None
    direction = (
        "down"
        if re.search(r"\b(decrease(?:d|s)?|lower|reduce[sd]?|down)\b", q)
        else "up"
    )
    metric_match = re.search(
        r"(?:what[\s-]*if\s+)?(?P<metric>[a-z][a-z\s_-]*?)\s+"
        r"(?:increase(?:d|s)?|decrease(?:d|s)?|raise|lower|grow|reduce|up|down)",
        q,
    )
    result: dict[str, object] = {
        "change_type": "percent" if amount.group("percent") else "absolute",
        "change_value": float(amount.group("value")),
        "direction": direction,
    }
    if metric_match:
        metric = metric_match.group("metric").strip(" _-")
        if metric and metric != "scenario":
            result["metric"] = metric
    return result


def suggested_followups(industry: Industry, path: str) -> list[str]:
    """Return three concise, governed follow-up chips."""
    from app.services.chat.chat_vocabulary import load_chat_vocabulary

    pack_starters = list(load_chat_vocabulary(industry).messages.suggestions[:3])
    if pack_starters:
        return pack_starters  # questions that stand alone; no previous answer is assumed
    if industry is Industry.INSURANCE:
        choices = [
            "Break this down by region",
            "Show the monthly trend",
            "Compare claim count and premium",
        ]
    else:
        choices = [
            "Break this down by dealer",
            "Show the monthly trend",
            "Compare the top models",
        ]
    if path == "out_of_bounds":
        return (
            ["Show loss ratio", "Show claims by status", "Show premium by month"]
            if industry is Industry.INSURANCE
            else ["Show revenue by month", "Show top models", "Show EV share"]
        )
    return choices
