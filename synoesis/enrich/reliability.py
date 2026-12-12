"""Explainable source reliability: base score from the registry grade (A-F), adjusted by the
observed corroboration rate with Bayesian shrinkage (few claims -> close to the base)."""

from __future__ import annotations

from dataclasses import dataclass

GRADE_BASE = {"A": 0.9, "B": 0.75, "C": 0.6, "D": 0.45, "E": 0.3, "F": 0.5}
PRIOR_WEIGHT = 10  # pseudo-claims given to the registry grade


@dataclass(frozen=True)
class ReliabilityScore:
    grade: str
    base: float
    claims: int
    corroborated: int
    score: float
    formula: str


def reliability(grade: str, claims: int, corroborated: int) -> ReliabilityScore:
    base = GRADE_BASE.get(grade.upper(), 0.5)
    rate = corroborated / claims if claims else 0.0
    score = (PRIOR_WEIGHT * base + claims * rate) / (PRIOR_WEIGHT + claims)
    formula = (
        f"({PRIOR_WEIGHT} × {base:.2f} [grade {grade}] + {claims} × {rate:.2f} "
        f"[corroborated {corroborated}/{claims}]) / ({PRIOR_WEIGHT} + {claims}) = {score:.2f}"
    )
    return ReliabilityScore(grade, base, claims, corroborated, round(score, 3), formula)
