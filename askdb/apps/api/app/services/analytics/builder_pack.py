"""Analytics Builder content from ``semantic/packs/<industry>/analytics_builder.yaml``.

Starter analyses for Custom Report and the leadership report templates for AskBI are
domain content, so they live in the pack: a new client domain changes this file, not code.
A missing file means no starters and no templates.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import Industry, get_settings

logger = logging.getLogger(__name__)

_ICONS = ("trend", "wallet", "map", "people", "chart", "target")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuilderStarter(_Strict):
    label: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=200)
    # A Custom Report spec in the API's camelCase form, validated by the catalog when served.
    spec: dict[str, Any]


class ReportPanelTemplate(_Strict):
    title: str = Field(min_length=1, max_length=160)
    metric: str
    breakdown: str | list[str] | None = None
    viz: Literal["kpi", "line", "area", "bar", "treemap", "heatmap", "table"] | None = None
    limit: int | None = Field(default=None, ge=1, le=500)
    id: str | None = Field(default=None, max_length=80)
    prior: bool = False

    @property
    def dimensions(self) -> list[str]:
        if self.breakdown is None:
            return []
        if self.breakdown == "time":
            return ["month"]
        return [self.breakdown] if isinstance(self.breakdown, str) else list(self.breakdown)


class ReportTemplate(_Strict):
    key: str
    label: str
    question: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=160)
    description: str = ""
    icon: str = "chart"
    period: Literal["last week", "last month"] = "last month"
    assumption: str | None = None
    panels: list[ReportPanelTemplate] = Field(min_length=1, max_length=6)

    @field_validator("icon")
    @classmethod
    def known_icon(cls, value: str) -> str:
        return value if value in _ICONS else "chart"


class BuilderPack(_Strict):
    version: str = "1.0"
    starters: list[BuilderStarter] = Field(default_factory=list)
    reports: list[ReportTemplate] = Field(default_factory=list)

    def report_for(self, question: str) -> ReportTemplate | None:
        """The template whose card question this is (case and end punctuation ignored)."""
        key = question.strip().casefold().rstrip(".?!")
        return next(
            (r for r in self.reports if r.question.strip().casefold().rstrip(".?!") == key), None
        )


@lru_cache(maxsize=4)
def load_builder_pack(industry: Industry, packs_dir: str | None = None) -> BuilderPack:
    root = Path(packs_dir or get_settings().semantic_packs_dir)
    path = root / industry.value / "analytics_builder.yaml"
    if not path.exists():
        return BuilderPack()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return BuilderPack.model_validate(data)
    except (OSError, yaml.YAMLError, ValidationError):
        # A broken content file must not take the builder down; it shows no starters.
        logger.exception("Invalid analytics_builder.yaml for %s", industry.value)
        return BuilderPack()
