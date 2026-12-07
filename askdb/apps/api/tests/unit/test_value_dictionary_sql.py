"""The value-dictionary query must be valid SQL: each UNION branch reads only its own subquery.

It was silently broken (``v.value`` against subqueries aliased ``v0``, ``v1``...), so chat ran
for months without the database's real values and only the pack's words were matched.
"""

from __future__ import annotations

import pytest
import sqlglot
from sqlglot import exp

from app.core.config import Industry, get_settings
from app.semantic.service import SemanticService
from app.services.chat.value_dictionary import (
    BusinessValue,
    ValueDictionarySnapshot,
    dictionary_sql,
    domains_for,
)


@pytest.mark.parametrize("industry", [Industry.AUTOMOTIVE, Industry.INSURANCE])
def test_every_branch_reads_its_own_subquery(industry: Industry) -> None:
    pack = SemanticService(get_settings())._load_pack(industry)
    domains = domains_for(industry, pack)
    tree = sqlglot.parse_one(dictionary_sql(domains), read="postgres")
    def source(select: exp.Select) -> exp.Expression | None:
        found = select.find(exp.From)
        return found.this if found is not None and found.parent is select else None

    branches = [s for s in tree.find_all(exp.Select) if isinstance(source(s), exp.Subquery)]
    assert len(branches) == len(domains)
    for branch in branches:
        alias = source(branch).alias
        outer = [c.table for c in branch.expressions if isinstance(c, exp.Column)]
        assert outer and set(outer) == {alias}


# --- car names that are also English words ("safari", "punch") ----------------------------

MODEL = "automotive.dim_carline.model"


def _snapshot() -> ValueDictionarySnapshot:
    values = tuple(
        BusinessValue(domain="Model", column=MODEL, value=name, frequency=10, aliases=())
        for name in ("XUV700", "Safari", "Punch", "Nexon")
    )
    return ValueDictionarySnapshot(industry=Industry.AUTOMOTIVE, values=values)


def _resolve(question: str):
    pack = SemanticService(get_settings())._load_pack(Industry.AUTOMOTIVE)
    return _snapshot().resolve(question, pack=pack)


@pytest.mark.parametrize(
    "question",
    [
        "revenue of xuv700 vs safari for q1 2026",
        "give me revenue of xuv700 and show the comparison with safari for q1 2026",
    ],
)
def test_english_word_car_name_is_kept_next_to_another_model(question: str) -> None:
    names = {match.entry.canonical for match in _resolve(question).matches}
    assert names == {"XUV700", "Safari"}


def test_unknown_comparison_partner_is_flagged_not_dropped() -> None:
    res = _resolve("give me revenue of xuv700 and show the comparison with zyxwq for q1 2026")
    assert [term.text for term in res.unresolved] == ["zyxwq"]
