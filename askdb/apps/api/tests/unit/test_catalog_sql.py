"""Execute the REAL catalog queries, not a mocked prebuilt snapshot."""
# ruff: noqa: F811

from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import sqlglot

from app.core.config import Industry
from app.services.chat.request_runtime import scoped_catalog
from app.services.chat.value_dictionary import load_value_dictionary
from app.services.security.region_scope import RegionScope
from tests.unit.test_request_compiler import fixture  # noqa: F401


class Rows(list):
    def scalar(self):
        value = next(iter(vars(self[0]).values())) if self else None
        return date.fromisoformat(value) if isinstance(value, str) else value


class CatalogConnection:
    def __init__(self, db):
        self.db = db

    async def execute(self, statement, *args, **kwargs):
        sql = str(statement)
        if sql.startswith("SET LOCAL"):
            return None
        sql = sqlglot.parse_one(sql, read="postgres").sql(dialect="sqlite")
        return Rows(SimpleNamespace(**dict(r)) for r in self.db.execute(sql))


async def test_actual_union_query_resolves_all_subquery_aliases(fixture):
    pack, _, _, db = fixture
    snapshot = await load_value_dictionary(CatalogConnection(db), Industry.AUTOMOTIVE, pack=pack)
    makes = {v.value for v in snapshot.values if v.column.endswith("dim_carline.make")}
    assert makes == {"Toyota", "Tata"}


async def test_actual_typed_catalog_queries_complete_without_model(fixture):
    pack, principal, _, db = fixture
    catalog, latest = await scoped_catalog(CatalogConnection(db), pack, principal)
    assert catalog.binding == principal.binding
    assert ("A", "Toyota") in catalog.model_makes
    assert latest == date(2026, 11, 5)


async def test_actual_catalog_keeps_regional_scope(fixture):
    pack, principal, _, db = fixture
    principal = replace(principal, scope=RegionScope(False, ("West",), principal.user_id))
    catalog, latest = await scoped_catalog(CatalogConnection(db), pack, principal)
    makes = {v.value for v in catalog.snapshot.values if v.column.endswith("dim_carline.make")}
    assert makes == {"Toyota"}
    assert catalog.model_makes == (("A", "Toyota"),)
    assert latest == date(2026, 10, 5)
