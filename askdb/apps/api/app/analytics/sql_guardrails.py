"""Read-only SQL guardrails for analytics queries."""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

_BLOCKED_START = re.compile(
    r"^\s*(drop|delete|truncate|update|insert|alter|create|replace|merge|call|exec|"
    r"copy|attach|detach|export|import|pragma|vacuum|analyze|grant|revoke|set|reset)\b",
    re.IGNORECASE,
)
_DML_ANYWHERE = re.compile(
    r"\b(drop|delete|truncate|insert|alter|create|replace|merge|call|exec|"
    r"copy|attach|detach|grant|revoke)\b",
    re.IGNORECASE,
)
_SELECT_INTO = re.compile(r"\bselect\b[\s\S]+?\binto\b", re.IGNORECASE)
_FOR_UPDATE = re.compile(r"\bfor\s+update\b", re.IGNORECASE)
_CHAINED = re.compile(r";\s*\S", re.IGNORECASE)
_DANGEROUS_FUNCTIONS = re.compile(
    # Any pg_* function (sleep, file access, backend control, config reload, stats), large
    # objects, remote links, XML dumps of other queries, and set_config, which could change
    # the session's region setting that row-level security reads.
    r"\b(pg_[a-z0-9_]+|lo_[a-z_]+|dblink\w*|set_config|query_to_xml\w*|table_to_xml\w*|"
    r"cursor_to_xml\w*|schema_to_xml\w*|database_to_xml\w*)\s*\(",
    re.IGNORECASE,
)
# System catalogs describe the database (roles, settings, other tables), never business data.
_SYSTEM_CATALOG = re.compile(
    r"\b(pg_catalog|information_schema)\s*\.|\bpg_(?:roles|user|shadow|authid|settings|"
    r"stat\w*|class|namespace|tables|views|matviews|proc|database|policies|policy|"
    r"available_extensions|file_settings|hba_file_rules)\b",
    re.IGNORECASE,
)
_SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def sql_is_safe(sql: str) -> tuple[bool, str]:
    """Return ``(ok, reason)``. Reason is empty when the statement is allowed."""
    statement = (sql or "").strip()
    if not statement:
        return False, "SQL is empty."
    if not re.match(r"^(select|with)\b", statement, re.IGNORECASE):
        return False, "Only SELECT queries and read-only CTEs are permitted."
    if _BLOCKED_START.search(statement):
        keyword = _BLOCKED_START.search(statement)
        assert keyword is not None
        return False, f"Statement contains blocked keyword: {keyword.group(1).upper()}."
    dml = _DML_ANYWHERE.search(statement)
    if dml:
        return False, f"Statement contains blocked keyword: {dml.group(1).upper()}."
    if _SELECT_INTO.search(statement):
        return False, "SELECT INTO is blocked."
    if _FOR_UPDATE.search(statement):
        return False, "FOR UPDATE is blocked."
    if _CHAINED.search(statement.rstrip(";")):
        return False, "Chained statements are blocked."
    dangerous = _DANGEROUS_FUNCTIONS.search(statement)
    if dangerous:
        return False, f"Dangerous function blocked: {dangerous.group(1)}."
    system = _SYSTEM_CATALOG.search(statement)
    if system:
        return False, "System catalogs are not available; ask about the business data."
    if not re.search(r"\bSELECT\b", statement, re.IGNORECASE):
        return False, "Only SELECT queries are permitted."
    return _ast_check(statement)


_WRITE_NODES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.Command,
    exp.Into,
    exp.Lock,
)


def _ast_check(statement: str) -> tuple[bool, str]:
    """Second opinion from the parsed statement; the regex checks above already passed.

    SQL that SQLGlot can't parse keeps the regex verdict so valid Postgres isn't rejected
    just because the parser lacks a feature.
    """
    try:
        trees = [t for t in sqlglot.parse(statement, read="postgres") if t is not None]
    except sqlglot.errors.SqlglotError:
        return True, ""
    if len(trees) != 1:
        return False, "Chained statements are blocked."
    root = trees[0]
    if not isinstance(root, exp.Query):
        return False, "Only SELECT queries and read-only CTEs are permitted."
    for node in root.walk():
        if isinstance(node, _WRITE_NODES):
            return False, f"Statement contains a write operation: {type(node).__name__.upper()}."
        # The parsed tree also sees quoted / spaced names the regexes above can miss.
        if isinstance(node, exp.Table) and (
            (node.db or "").lower() in _SYSTEM_SCHEMAS or node.name.lower().startswith("pg_")
        ):
            return False, "System catalogs are not available; ask about the business data."
        if isinstance(node, exp.Anonymous) and _DANGEROUS_FUNCTIONS.match(f"{node.name}("):
            return False, f"Dangerous function blocked: {node.name}."
    return True, ""


def qualify_ident(name: str) -> str:
    if not _IDENT.match(name):
        raise ValueError(f"Invalid SQL identifier: {name!r}")
    return f'"{name}"'


def qualify_table(schema: str, table: str) -> str:
    return f"{qualify_ident(schema)}.{qualify_ident(table)}"
