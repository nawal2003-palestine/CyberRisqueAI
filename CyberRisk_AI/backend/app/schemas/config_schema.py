"""Pydantic model of the Detailed Prompt configuration (assessment_config.yaml).

Loading the YAML through this model guarantees that the scales, thresholds
and acceptance criteria are complete and coherent BEFORE any analysis starts.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


class ScaleLevel(BaseModel):
    label: str
    meaning: str


class LevelThreshold(BaseModel):
    level: str
    min: int = Field(ge=1)


class RiskCalculation(BaseModel):
    formula: str = "likelihood * impact"
    max_score: int = 25
    levels: list[LevelThreshold]

    @field_validator("formula")
    @classmethod
    def only_supported_formula(cls, v: str) -> str:
        if v.replace(" ", "") != "likelihood*impact":
            raise ValueError("Only the formula 'likelihood * impact' is supported")
        return v

    @model_validator(mode="after")
    def levels_ordered(self):
        mins = [lvl.min for lvl in self.levels]
        if mins != sorted(mins, reverse=True):
            raise ValueError("risk_calculation.levels must be ordered from the highest to the lowest 'min'")
        if len(set(mins)) != len(mins):
            raise ValueError("Two risk levels have the same 'min' value")
        if mins[-1] != 1:
            raise ValueError("The lowest risk level must start at 1")
        return self


class AcceptanceRule(BaseModel):
    acceptable: bool
    decision: str
    deadline_days: Optional[int] = None
    approval: str


class Scope(BaseModel):
    description: str = ""
    included: list[str]
    excluded: list[str] = []


class Treatment(BaseModel):
    options: list[str]
    control_catalogue: str
    max_controls_per_risk: int = 4
    require_justification: bool = True
    control_hints: dict[str, list[str]] = {}
    impact_reducing_controls: list[str] = []

    def hints_for(self, text: str) -> list[str]:
        """Control references suggested for a risk, from keywords found in its text."""
        low = text.lower()
        refs: list[str] = []
        for word, controls in self.control_hints.items():
            if str(word).lower() in low:
                refs += [c for c in controls if c not in refs]
        return refs


class Evidence(BaseModel):
    require_quote: bool = True
    quote_match_threshold: int = Field(85, ge=50, le=100)
    allowed_confidence: list[str] = ["confirmed", "potential", "unknown"]


class LLMSettings(BaseModel):
    temperature: float = 0.1
    max_retries: int = 2
    # "sentences" (default): Python numbers the sentences, the LLM labels them (exact evidence,
    # faster and more reliable with small models). "chunks": free extraction from text blocks.
    extraction_mode: str = Field("sentences", pattern="^(sentences|chunks)$")
    sentences_per_call: int = Field(24, ge=3, le=60)
    chunk_tokens: int = 2000
    chunk_overlap_tokens: int = 150


class AssessmentInfo(BaseModel):
    name: str
    methodology: str
    language: str = "English"


class AssessmentConfig(BaseModel):
    assessment: AssessmentInfo
    scope: Scope
    asset_categories: list[str]
    criticality_levels: list[str]
    scales: dict[str, dict[int, ScaleLevel]]
    risk_calculation: RiskCalculation
    acceptance_criteria: dict[str, AcceptanceRule]
    treatment: Treatment
    evidence: Evidence = Evidence()
    llm: LLMSettings = LLMSettings()
    deliverables: list[str]

    @model_validator(mode="after")
    def check_consistency(self):
        for name in ("likelihood", "impact"):
            if name not in self.scales:
                raise ValueError(f"scales.{name} is missing")
            keys = sorted(self.scales[name])
            if keys != list(range(1, len(keys) + 1)):
                raise ValueError(f"scales.{name} must be numbered 1..N without gaps")
        lmax, imax = max(self.scales["likelihood"]), max(self.scales["impact"])
        if lmax * imax != self.risk_calculation.max_score:
            raise ValueError(f"max_score must equal {lmax} x {imax} = {lmax * imax}")
        levels = {lvl.level for lvl in self.risk_calculation.levels}
        missing = levels - set(self.acceptance_criteria)
        if missing:
            raise ValueError(f"No acceptance criteria for risk level(s): {sorted(missing)}")
        return self

    # ---- helpers -------------------------------------------------------
    @property
    def likelihood_max(self) -> int:
        return max(self.scales["likelihood"])

    @property
    def impact_max(self) -> int:
        return max(self.scales["impact"])

    def scales_as_text(self) -> str:
        lines = []
        for name in ("likelihood", "impact"):
            lines.append(f"{name.upper()} SCALE:")
            for k, v in sorted(self.scales[name].items()):
                lines.append(f"  {k} = {v.label}: {v.meaning}")
        return "\n".join(lines)

    def scope_as_text(self) -> str:
        inc = "; ".join(self.scope.included)
        exc = "; ".join(self.scope.excluded) or "none"
        return f"SCOPE: {self.scope.description.strip()}\nIncluded: {inc}\nExcluded: {exc}"


def load_config_from_text(text: str) -> AssessmentConfig:
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("The configuration file is empty or is not valid YAML")
    return AssessmentConfig.model_validate(data)


def load_config(path: Path) -> AssessmentConfig:
    return load_config_from_text(Path(path).read_text(encoding="utf-8"))


def load_catalogue(config_dir: Path, name: str) -> list[dict]:
    path = Path(config_dir) / "catalogues" / name
    return json.loads(path.read_text(encoding="utf-8"))["controls"]
