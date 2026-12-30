"""Deterministic risk engine.

The LLM only PROPOSES likelihood and impact. Everything below is computed by
Python from the configuration: same inputs + same configuration = same result.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.schemas.config_schema import AssessmentConfig

PRIORITY_BY_LEVEL = {0: "P1", 1: "P2", 2: "P3"}   # index in the ordered level list


@dataclass
class RiskResult:
    score: int
    level: str
    acceptable: bool
    decision: str
    deadline_days: Optional[int]
    approval: str

    @property
    def evaluation(self) -> str:
        status = "Acceptable" if self.acceptable else "Not acceptable"
        deadline = f" within {self.deadline_days} days" if self.deadline_days else ""
        return f"{status} - {self.decision}{deadline} (approval: {self.approval})"


class RiskEngine:
    def __init__(self, config: AssessmentConfig):
        self.config = config
        self.levels = config.risk_calculation.levels          # ordered high -> low

    # ---- validation of AI proposals --------------------------------------
    def clamp_likelihood(self, value: int) -> int:
        return max(1, min(int(value), self.config.likelihood_max))

    def clamp_impact(self, value: int) -> int:
        return max(1, min(int(value), self.config.impact_max))

    def is_valid(self, likelihood: int, impact: int) -> bool:
        return 1 <= likelihood <= self.config.likelihood_max and 1 <= impact <= self.config.impact_max

    # ---- calculation -----------------------------------------------------
    def score(self, likelihood: int, impact: int) -> int:
        if not self.is_valid(likelihood, impact):
            raise ValueError(f"Values out of scale: likelihood={likelihood}, impact={impact}")
        return likelihood * impact

    def level(self, score: int) -> str:
        for lvl in self.levels:
            if score >= lvl.min:
                return lvl.level
        return self.levels[-1].level

    def evaluate(self, likelihood: int, impact: int) -> RiskResult:
        s = self.score(likelihood, impact)
        lvl = self.level(s)
        rule = self.config.acceptance_criteria[lvl]
        return RiskResult(s, lvl, rule.acceptable, rule.decision, rule.deadline_days, rule.approval)

    def priority(self, level: str) -> str:
        names = [lvl.level for lvl in self.levels]
        return PRIORITY_BY_LEVEL.get(names.index(level), "P4") if level in names else "P4"

    def level_rank(self, level: str) -> int:
        names = [lvl.level for lvl in self.levels]
        return names.index(level) if level in names else len(names)

    # ---- residual risk ---------------------------------------------------
    def residual(self, init_l: int, init_i: int, res_l: int, res_i: int) -> tuple[int, int, list[str]]:
        """Return corrected residual values and warnings. Residual values can
        never be higher than the initial values."""
        warnings = []
        res_l, res_i = self.clamp_likelihood(res_l), self.clamp_impact(res_i)
        if res_l > init_l:
            warnings.append(f"Residual likelihood {res_l} > initial {init_l}: set to {init_l}")
            res_l = init_l
        if res_i > init_i:
            warnings.append(f"Residual impact {res_i} > initial {init_i}: set to {init_i}")
            res_i = init_i
        return res_l, res_i, warnings

    # ---- matrix ----------------------------------------------------------
    def matrix(self, risks: list[tuple[int, int, str]]) -> dict:
        """risks: list of (likelihood, impact, code). Returns cells for display."""
        cells = {}
        for l in range(1, self.config.likelihood_max + 1):
            for i in range(1, self.config.impact_max + 1):
                s = l * i
                cells[(l, i)] = {"score": s, "level": self.level(s), "risks": []}
        for l, i, code in risks:
            if (l, i) in cells:
                cells[(l, i)]["risks"].append(code)
        return cells
