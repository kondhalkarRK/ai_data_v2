import json
from pathlib import Path
from typing import Dict, Set, Tuple
import pandas as pd
import yaml
from sqlalchemy import create_engine, inspect, text

from .schemas import SemanticLayer


def _resolve_source(source: str) -> Tuple[str, dict]:
    """
    Detects whether `source` is a CSV file/directory or a SQLAlchemy DB URL.
    Returns (source_type, metadata_handles).
    """
    path = Path(source)
    if path.exists():
        if path.is_file() and path.suffix.lower() == ".csv":
            return "csv", {path.stem: path}
        if path.is_dir():
            csv_files = sorted(path.glob("*.csv"))
            if not csv_files:
                raise ValueError(f"No .csv files found in directory: {source}")
            return "csv", {f.stem: f for f in csv_files}
        raise ValueError(f"Unsupported local path (must be .csv file or folder of .csvs): {source}")

    engine = create_engine(source)
    return "database", {"engine": engine}


def _get_real_schema_map(source: str) -> Dict[str, Set[str]]:
    """Returns exact {table_name: {col1, col2, ...}} directly from the source."""
    source_type, handles = _resolve_source(source)
    schema_map: Dict[str, Set[str]] = {}

    if source_type == "csv":
        for table_name, csv_path in handles.items():
            cols = pd.read_csv(csv_path, nrows=0).columns.tolist()
            schema_map[table_name] = set(cols)
    else:
        engine = handles["engine"]
        insp = inspect(engine)
        for table_name in insp.get_table_names():
            schema_map[table_name] = {c["name"] for c in insp.get_columns(table_name)}
    return schema_map


def inspect_data_source(source: str) -> dict:
    """
    Reads ONLY from the given CSV file/folder path or database connection URL.
    Profiles all tables, columns, data types, null counts, distinct counts,
    primary/foreign keys (if DB), and 5 sample values per column.
    """
    try:
        source_type, handles = _resolve_source(source)
    except Exception as exc:
        return {"status": "error", "message": str(exc)}

    profile = {"status": "success", "source_type": source_type, "tables": []}

    if source_type == "csv":
        for table_name, csv_path in handles.items():
            df = pd.read_csv(csv_path)
            cols_info = []
            for col in df.columns:
                series = df[col]
                samples = [str(v) for v in series.dropna().unique()[:5]]
                cols_info.append({
                    "name": str(col),
                    "data_type": str(series.dtype),
                    "nullable": bool(series.isna().any()),
                    "null_count": int(series.isna().sum()),
                    "distinct_count": int(series.nunique(dropna=True)),
                    "is_unique": bool(series.dropna().is_unique and len(series.dropna()) > 0),
                    "sample_values": samples,
                })
            profile["tables"].append({
                "table_name": table_name,
                "row_count": int(len(df)),
                "explicit_primary_keys": [],
                "explicit_foreign_keys": [],
                "columns": cols_info,
            })
        return profile

    engine = handles["engine"]
    insp = inspect(engine)
    preparer = engine.dialect.identifier_preparer

    with engine.connect() as conn:
        for table_name in insp.get_table_names():
            q_table = preparer.quote(table_name)
            row_count = int(conn.execute(text(f"SELECT COUNT(*) FROM {q_table}")).scalar() or 0)
            pk_cols = insp.get_pk_constraint(table_name).get("constrained_columns", []) or []
            fk_list = [
                {
                    "constrained_columns": fk["constrained_columns"],
                    "referred_table": fk["referred_table"],
                    "referred_columns": fk["referred_columns"],
                }
                for fk in insp.get_foreign_keys(table_name)
            ]

            cols_info = []
            for col_meta in insp.get_columns(table_name):
                col_name = col_meta["name"]
                q_col = preparer.quote(col_name)

                stats = conn.execute(
                    text(
                        f"SELECT COUNT(DISTINCT {q_col}) AS dist_cnt, "
                        f"SUM(CASE WHEN {q_col} IS NULL THEN 1 ELSE 0 END) AS null_cnt "
                        f"FROM {q_table}"
                    )
                ).mappings().first()

                sample_rows = conn.execute(
                    text(f"SELECT DISTINCT {q_col} FROM {q_table} WHERE {q_col} IS NOT NULL LIMIT 5")
                ).scalars().all()

                dist_cnt = int(stats["dist_cnt"] or 0)
                null_cnt = int(stats["null_cnt"] or 0)
                non_null = row_count - null_cnt

                cols_info.append({
                    "name": col_name,
                    "data_type": str(col_meta["type"]),
                    "nullable": bool(col_meta.get("nullable", True)),
                    "null_count": null_cnt,
                    "distinct_count": dist_cnt,
                    "is_unique": bool(non_null > 0 and dist_cnt == non_null),
                    "sample_values": [str(v) for v in sample_rows],
                })

            profile["tables"].append({
                "table_name": table_name,
                "row_count": row_count,
                "explicit_primary_keys": pk_cols,
                "explicit_foreign_keys": fk_list,
                "columns": cols_info,
            })

    return profile


def verify_join_relationship(
    source: str,
    left_table: str,
    left_column: str,
    right_table: str,
    right_column: str,
) -> dict:
    """
    Empirically verifies a candidate join between two tables using the actual data.
    Computes distinct counts, key uniqueness, overlap %, and true cardinality.
    """
    try:
        source_type, handles = _resolve_source(source)
        real_schema = _get_real_schema_map(source)
    except Exception as exc:
        return {"status": "error", "message": str(exc)}

    if left_table not in real_schema or left_column not in real_schema[left_table]:
        return {"status": "error", "message": f"Invalid left column: {left_table}.{left_column}"}
    if right_table not in real_schema or right_column not in real_schema[right_table]:
        return {"status": "error", "message": f"Invalid right column: {right_table}.{right_column}"}

    if source_type == "csv":
        l_series = pd.read_csv(handles[left_table], usecols=[left_column])[left_column].dropna()
        r_series = pd.read_csv(handles[right_table], usecols=[right_column])[right_column].dropna()
        l_unique = l_series.is_unique
        r_unique = r_series.is_unique
        l_set = set(l_series.astype(str))
        r_set = set(r_series.astype(str))
    else:
        engine = handles["engine"]
        prep = engine.dialect.identifier_preparer
        ql_t, ql_c = prep.quote(left_table), prep.quote(left_column)
        qr_t, qr_c = prep.quote(right_table), prep.quote(right_column)
        with engine.connect() as conn:
            l_vals = [str(v) for v in conn.execute(text(f"SELECT {ql_c} FROM {ql_t} WHERE {ql_c} IS NOT NULL")).scalars()]
            r_vals = [str(v) for v in conn.execute(text(f"SELECT {qr_c} FROM {qr_t} WHERE {qr_c} IS NOT NULL")).scalars()]
        l_set, r_set = set(l_vals), set(r_vals)
        l_unique = len(l_vals) == len(l_set) and len(l_vals) > 0
        r_unique = len(r_vals) == len(r_set) and len(r_vals) > 0

    overlap = len(l_set & r_set)
    left_match_pct = round((overlap / len(l_set) * 100), 2) if l_set else 0.0
    right_match_pct = round((overlap / len(r_set) * 100), 2) if r_set else 0.0

    if l_unique and r_unique:
        cardinality = "1:1"
    elif not l_unique and r_unique:
        cardinality = "N:1"
    elif l_unique and not r_unique:
        cardinality = "1:N"
    else:
        cardinality = "M:N"

    return {
        "status": "success",
        "left": f"{left_table}.{left_column}",
        "right": f"{right_table}.{right_column}",
        "left_distinct": len(l_set),
        "right_distinct": len(r_set),
        "overlap_distinct_keys": overlap,
        "left_match_pct": left_match_pct,
        "right_match_pct": right_match_pct,
        "cardinality": cardinality,
        "recommended_join_type": "INNER" if left_match_pct == 100.0 else "LEFT",
    }


def validate_and_save_semantic_layer(
    source: str,
    semantic_json: str,
    output_dir: str = "./output",
) -> dict:
    """
    Validates the generated semantic layer JSON against the SemanticLayer Pydantic schema
    AND strictly cross-checks that every table, column, and join key exists in `source`.
    Saves semantic_layer.json and semantic_layer.yaml on success.
    """
    try:
        model = SemanticLayer.model_validate_json(semantic_json)
        real_schema = _get_real_schema_map(source)
    except Exception as exc:
        return {"status": "error", "message": f"Schema validation failed: {exc}"}

    errors = []

    for entity in model.entities:
        if entity.table_name not in real_schema:
            errors.append(f"Hallucinated table '{entity.table_name}' does not exist in source.")
            continue
        real_cols = real_schema[entity.table_name]
        for col in entity.columns:
            if col.name not in real_cols:
                errors.append(f"Hallucinated column '{entity.table_name}.{col.name}' does not exist in source.")

    for j in model.joins:
        if j.left_table not in real_schema or j.left_column not in real_schema.get(j.left_table, set()):
            errors.append(f"Invalid join left key: {j.left_table}.{j.left_column}")
        if j.right_table not in real_schema or j.right_column not in real_schema.get(j.right_table, set()):
            errors.append(f"Invalid join right key: {j.right_table}.{j.right_column}")

    for m in model.metrics:
        if m.base_table not in real_schema:
            errors.append(f"Metric '{m.name}' references non-existent base_table '{m.base_table}'.")

    if errors:
        return {"status": "error", "grounding_errors": errors}

    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    data_dict = model.model_dump()
    json_file = out_path / "semantic_layer.json"
    yaml_file = out_path / "semantic_layer.yaml"

    json_file.write_text(json.dumps(data_dict, indent=2), encoding="utf-8")
    yaml_file.write_text(yaml.safe_dump(data_dict, sort_keys=False), encoding="utf-8")

    return {
        "status": "success",
        "saved_json": str(json_file.resolve()),
        "saved_yaml": str(yaml_file.resolve()),
        "entities_count": len(model.entities),
        "joins_count": len(model.joins),
        "metrics_count": len(model.metrics),
    }


def get_semantic_schema_specification() -> dict:
    """Returns the exact JSON Schema required by validate_and_save_semantic_layer."""
    return SemanticLayer.model_json_schema()
