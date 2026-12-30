"""Structures the LLM must return. They are converted to JSON schemas and sent
to Ollama (structured outputs), then used to validate the answers."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

FactType = Literal["asset", "control", "weakness", "incident", "threat", "context"]
Confidence = Literal["confirmed", "potential", "unknown"]


# ---------------- Pass 1: fact extraction (one call per chunk) ---------------
class ExtractedFact(BaseModel):
    type: FactType = Field(description="asset | control (existing security measure) | weakness | incident | threat | context")
    description: str = Field(description="Short factual description in your own words")
    related_asset: Optional[str] = Field(None, description="Name of the asset concerned, if any")
    asset_category: Optional[str] = Field(None, description="Only for type=asset: one of the configured asset categories")
    confidence: Confidence
    quote: str = Field(description="EXACT text copied from the case study that supports the fact")
    page: int = Field(description="Page number where the quote appears")


class FactExtraction(BaseModel):
    facts: list[ExtractedFact]


class LabelledFact(BaseModel):
    """Extraction mode 'sentences': a fact attached to a numbered sentence (no quote to copy)."""
    sentence_id: int = Field(description="Number N of the sentence [SN] that states the fact")
    type: FactType = Field(description="asset | control (existing security measure) | weakness | incident | threat | context")
    description: str = Field("", description="Only for type=asset: its short name. Empty for other types")
    related_asset: Optional[str] = Field(None, description="Name of the asset concerned, if any")
    asset_category: Optional[str] = Field(None, description="Only for type=asset: one of the configured asset categories")
    confidence: Confidence


class SentenceExtraction(BaseModel):
    facts: list[LabelledFact]


# ---------------- Pass 2a: context and asset classification ------------------
class OrganisationContext(BaseModel):
    organisation_name: str
    industry: str
    size: str = Field(description="Number of employees or 'unknown'")
    main_activities: str
    critical_services: list[str]
    summary: str = Field(description="At most 4 short sentences describing the organisation and its IT environment. Never repeat a sentence.")


class AssetClassification(BaseModel):
    asset_id: str
    category: str = Field("", description="One of the configured asset categories")
    criticality: str
    confidentiality: Literal["Low", "Medium", "High"]
    integrity: Literal["Low", "Medium", "High"]
    availability: Literal["Low", "Medium", "High"]
    justification: str


class ContextAnalysis(BaseModel):
    context: OrganisationContext
    assets: list[AssetClassification]
    information_gaps: list[str] = Field(description="Important information NOT provided by the case study")


# ---------------- Pass 2b: risk scenarios ------------------------------------
class RiskScenarioOut(BaseModel):
    weakness_fact_id: int = Field(0, description="ID of the weakness fact (W list) this scenario exploits")
    asset_id: str
    threat_actor: str
    threat_event: str
    vulnerability: str
    scenario: str = Field(description="Logical sequence: actor -> event -> exploited weakness -> consequence")
    consequences: list[str]
    cia_affected: list[Literal["C", "I", "A"]]
    likelihood: int
    likelihood_justification: str
    impact: int
    impact_justification: str
    evidence_fact_ids: list[int] = Field(description="IDs of the facts that support this scenario")


class ScenarioAnalysis(BaseModel):
    scenarios: list[RiskScenarioOut]


# ---------------- Pass 3: treatment ------------------------------------------
class ProposedControl(BaseModel):
    ref: str = Field(description="Exact ISO/IEC 27001:2022 Annex A reference, e.g. 8.5")
    rationale: str = Field(description="Which vulnerability it addresses and how it modifies the risk")


class TreatmentOut(BaseModel):
    risk_id: str
    option: Literal["Avoid", "Reduce", "Share", "Accept"]
    controls: list[ProposedControl]
    action_summary: str = Field(description="Concrete action to implement, one or two sentences")
    residual_likelihood: int
    residual_impact: int
    residual_justification: str
    secondary_risks: list[str]
    suggested_risk_owner: str
    suggested_action_owner: str


class TreatmentAnalysis(BaseModel):
    treatments: list[TreatmentOut]


def inline_schema(model: type[BaseModel]) -> dict:
    """Return the JSON schema with all $ref resolved (simpler for local LLM runtimes)."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items()}
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node

    return resolve(schema)
