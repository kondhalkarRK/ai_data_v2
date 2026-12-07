from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class ColumnSemantic(BaseModel):
    name: str
    data_type: str
    semantic_role: Literal["identifier", "dimension", "time_dimension", "measure"]
    description: str
    synonyms: List[str] = Field(default_factory=list)
    default_aggregation: Optional[Literal["sum", "avg", "count", "count_distinct", "min", "max"]] = None
    is_primary_key: bool = False
    is_nullable: bool = True
    sample_values: List[str] = Field(default_factory=list)


class EntitySemantic(BaseModel):
    table_name: str
    business_name: str
    entity_type: Literal["fact", "dimension", "bridge", "lookup"]
    grain: str = Field(description="What one row in this table represents.")
    description: str
    primary_key: List[str] = Field(default_factory=list)
    row_count: int
    columns: List[ColumnSemantic]


class JoinRelationship(BaseModel):
    name: str
    left_table: str
    left_column: str
    right_table: str
    right_column: str
    cardinality: Literal["1:1", "1:N", "N:1", "M:N"]
    recommended_join_type: Literal["INNER", "LEFT"]
    match_rate_pct: float = Field(description="Verified % of left keys matching right keys.")
    description: str


class MetricDefinition(BaseModel):
    name: str
    business_name: str
    description: str
    base_table: str
    sql_expression: str = Field(description="Valid SQL aggregation expression using grounded columns.")
    filters: Optional[str] = None
    synonyms: List[str] = Field(default_factory=list)


class GlossaryTerm(BaseModel):
    term: str
    definition: str
    mapped_tables: List[str] = Field(default_factory=list)
    mapped_columns: List[str] = Field(default_factory=list)


class SemanticLayer(BaseModel):
    domain_summary: str
    source_type: Literal["csv", "database"]
    entities: List[EntitySemantic]
    joins: List[JoinRelationship] = Field(default_factory=list)
    metrics: List[MetricDefinition] = Field(default_factory=list)
    business_glossary: List[GlossaryTerm] = Field(default_factory=list)
    context_notes: List[str] = Field(
        default_factory=list,
        description="Data quality caveats, null warnings, or recommended query patterns.",
    )
