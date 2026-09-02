"""Dari-curated benchmark observations from official model-company reports."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, HttpUrl, model_validator


class OfficialEvalSource(BaseModel):
    model_config = ConfigDict(frozen=True)

    publisher: str
    title: str
    url: HttpUrl


class OfficialEvalReport(OfficialEvalSource):
    pass


class OfficialEvalModelCoverage(BaseModel):
    model_config = ConfigDict(frozen=True)

    model_id: str
    display_name: str
    deprecated: bool = False
    status: Literal["reviewed", "no_official_report_found"]
    official_reports: tuple[OfficialEvalReport, ...]

    @model_validator(mode="after")
    def validate_report_status(self) -> "OfficialEvalModelCoverage":
        has_reports = bool(self.official_reports)
        if has_reports != (self.status == "reviewed"):
            raise ValueError("Official eval coverage status must match report presence.")
        return self


class OfficialEvalObservation(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    model_id: str
    benchmark: str
    benchmark_version: str | None
    category: str
    metric: str
    unit: Literal["percent", "elo", "score"]
    score: float
    higher_is_better: bool
    thinking_level: str | None
    published_inference_setting: str
    harness: str | None
    tools: bool | None
    notes: str | None
    source: OfficialEvalSource


class OfficialEvalCatalog(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: Literal[1]
    methodology: str
    coverage: tuple[OfficialEvalModelCoverage, ...]
    observations: tuple[OfficialEvalObservation, ...]

    @model_validator(mode="after")
    def validate_catalog(self) -> "OfficialEvalCatalog":
        model_ids = [item.model_id for item in self.coverage]
        if len(model_ids) != len(set(model_ids)):
            raise ValueError("Official eval coverage contains duplicate model IDs.")
        observation_ids = [item.id for item in self.observations]
        if len(observation_ids) != len(set(observation_ids)):
            raise ValueError("Official eval catalog contains duplicate observation IDs.")
        unknown_models = {item.model_id for item in self.observations} - set(model_ids)
        if unknown_models:
            raise ValueError(
                f"Official eval observations reference unknown models: {sorted(unknown_models)}"
            )
        return self


@lru_cache(maxsize=1)
def load_official_eval_catalog() -> OfficialEvalCatalog:
    path = Path(__file__).with_name("catalog.json")
    return OfficialEvalCatalog.model_validate(json.loads(path.read_text()))


__all__ = [
    "OfficialEvalCatalog",
    "OfficialEvalModelCoverage",
    "OfficialEvalObservation",
    "OfficialEvalReport",
    "OfficialEvalSource",
    "load_official_eval_catalog",
]
