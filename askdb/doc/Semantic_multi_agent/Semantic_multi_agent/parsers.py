"""Schema, data table, DDL, and metadata document parsers (supports 10-100+ tables)."""

from __future__ import annotations
import io
import json
import re
from typing import Any, Dict, List, Tuple
import pandas as pd

try:
    from docx import Document as DocxDocument
except ImportError:
    DocxDocument = None


def _profile_dataframe(df: pd.DataFrame, table_name: str, source_file: str) -> Dict[str, Any]:
    cols = []
    for col_name in df.columns:
        series = df[col_name]
        samples = [str(v) for v in series.dropna().head(3).tolist()]
        cols.append({
            "name": str(col_name),
            "dtype": str(series.dtype),
            "nullable": bool(series.isna().any()),
            "samples": samples,
        })
    return {
        "table_name": table_name,
        "source_file": source_file,
        "row_count": int(len(df)),
        "columns": cols,
    }


def _parse_sql_ddl(sql_text: str, source_file: str) -> List[Dict[str, Any]]:
    tables: List[Dict[str, Any]] = []
    pattern = re.compile(
        r"CREATE\s+(?:OR\s+REPLACE\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`"\[]?([\w.]+)[`"\]]?\s*\((.*?)\)\s*;",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(sql_text):
        tname = match.group(1).split(".")[-1]
        body = match.group(2)
        cols = []
        for raw_line in re.split(r",(?![^()]*\))", body):
            line = raw_line.strip()
            if not line or re.match(r"^(CONSTRAINT|PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE|CHECK|INDEX)", line, re.I):
                continue
            parts = line.split()
            if len(parts) >= 2:
                cols.append({
                    "name": parts[0].strip('`"[]'),
                    "dtype": parts[1],
                    "nullable": "NOT NULL" not in line.upper(),
                    "samples": [],
                })
        if cols:
            tables.append({
                "table_name": tname,
                "source_file": source_file,
                "row_count": 0,
                "columns": cols,
            })
    return tables


def parse_uploaded_files(uploaded_files: List[Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Extract compact structural profiles from 10-100+ files without blowing LLM token budgets."""
    tables: List[Dict[str, Any]] = []
    docs: List[Dict[str, str]] = []

    for f in uploaded_files:
        name = f.name
        lower = name.lower()
        raw_bytes = f.read()
        f.seek(0)

        if lower.endswith((".csv", ".tsv")):
            sep = "\t" if lower.endswith(".tsv") else ","
            df = pd.read_csv(io.BytesIO(raw_bytes), sep=sep, nrows=500)
            tname = re.sub(r"[^a-zA-Z0-9_]", "_", name.rsplit(".", 1)[0])
            tables.append(_profile_dataframe(df, tname, name))

        elif lower.endswith(".json"):
            data = json.loads(raw_bytes.decode("utf-8", errors="ignore"))
            if isinstance(data, list) and data and isinstance(data[0], dict):
                df = pd.DataFrame(data[:500])
                tname = re.sub(r"[^a-zA-Z0-9_]", "_", name.rsplit(".", 1)[0])
                tables.append(_profile_dataframe(df, tname, name))
            else:
                docs.append({"file": name, "type": "json_metadata", "content": json.dumps(data, indent=2)[:16000]})

        elif lower.endswith((".sql", ".ddl")):
            sql_text = raw_bytes.decode("utf-8", errors="ignore")
            tables.extend(_parse_sql_ddl(sql_text, name))
            docs.append({"file": name, "type": "ddl", "content": sql_text[:20000]})

        elif lower.endswith(".docx") and DocxDocument is not None:
            doc = DocxDocument(io.BytesIO(raw_bytes))
            text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
            docs.append({"file": name, "type": "docx_metadata", "content": text[:20000]})

        elif lower.endswith((".txt", ".md", ".doc", ".yaml", ".yml")):
            text = raw_bytes.decode("utf-8", errors="ignore")
            docs.append({"file": name, "type": "text_metadata", "content": text[:20000]})

    return tables, docs


def serialize_catalog(tables: List[Dict[str, Any]], docs: List[Dict[str, str]]) -> str:
    lines = [f"TABLE CATALOG ({len(tables)} tables):"]
    for idx, t in enumerate(tables[:120], start=1):
        col_str = ", ".join(
            f"{c['name']}:{c['dtype']}{'?' if c['nullable'] else '!'}"
            + (f"[{','.join(c['samples'][:2])}]" if c["samples"] else "")
            for c in t["columns"]
        )
        lines.append(f"{idx}. {t['table_name']} (rows={t['row_count']}, src={t['source_file']}) -> {col_str}")

    if docs:
        lines.append("\nDDL & METADATA DOCUMENTS:")
        for d in docs[:12]:
            lines.append(f"--- {d['file']} ({d['type']}) ---\n{d['content'][:6000]}")
    return "\n".join(lines)
