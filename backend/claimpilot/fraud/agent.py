"""Fraud agent: score a claim, explain the score, and list similar earlier claims.

A fraud score never rejects a claim by itself. Anything at or above the review
threshold is routed to a human investigator with the reasons (SHAP factors in
plain words, rule flags, look-alike bills) and the policy clause that would
apply (G2 fraud, G8 reasonable charges). The decision is the investigator's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from claimpilot.domain import ClaimDocuments, FraudPattern, HospitalBill, Policy
from claimpilot.fraud import rules
from claimpilot.fraud.features import FeatureRow, compute, explain
from claimpilot.fraud.model import FraudModel
from claimpilot.fraud.similarity import (
    BillRecord,
    ClaimHistory,
    InMemoryClaimHistory,
    SimilarClaim,
)

TOP_FACTORS = 4
SIMILAR_K = 3
SIMILAR_SHOWN = 0.5


class RiskBand(StrEnum):
    LOW = "low"
    REVIEW = "review"
    HIGH = "high"


class Factor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    feature: str
    value: float
    shap: float
    """Contribution to the log-odds of fraud; positive raises the risk."""
    text: str


class Flag(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    pattern: FraudPattern
    clause_id: str
    detail: str


class Similar(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    claim_id: str
    similarity: float
    summary: str


class FraudAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    claim_id: str
    score: float = Field(ge=0, le=1)
    band: RiskBand
    model_version: str
    threshold: float
    factors: tuple[Factor, ...]
    """Strongest SHAP contributions towards fraud, largest first."""
    mitigating: tuple[Factor, ...]
    """Strongest contributions against fraud."""
    flags: tuple[Flag, ...]
    similar_claims: tuple[Similar, ...]
    cited_clauses: tuple[str, ...]

    @property
    def needs_investigation(self) -> bool:
        return self.band is not RiskBand.LOW


@dataclass
class FraudAgent:
    model: FraudModel
    history: ClaimHistory = field(default_factory=InMemoryClaimHistory)

    def assess(
        self,
        claim_id: str,
        docs: ClaimDocuments,
        policy: Policy,
        member_id: str,
        *,
        remember: bool = True,
    ) -> FraudAssessment:
        record = BillRecord.of(claim_id, member_id, docs.hospital_bill)
        similar = self.history.similar(record, SIMILAR_K)
        row = compute(docs, policy, member_id, self.model.reference, similar)
        score = float(self.model.predict([row])[0])
        assessment = self._build(claim_id, row, score, similar)
        if remember:
            self.history.add(record)
        return assessment

    def remember(self, claim_id: str, member_id: str, bill: HospitalBill) -> None:
        """Keep a bill for duplicate search even when its claim could not be scored
        (for example, the claim form was unreadable but the bill was fine)."""
        self.history.add(BillRecord.of(claim_id, member_id, bill))

    def _build(
        self, claim_id: str, row: FeatureRow, score: float, similar: list[SimilarClaim]
    ) -> FraudAssessment:
        contrib = self.model.contributions(row)
        ranked = sorted(contrib.items(), key=lambda kv: -kv[1])

        def factor(name: str, value: float) -> Factor:
            return Factor(
                feature=name,
                value=round(row.values[name], 4),
                shap=round(value, 4),
                text=explain(name, row),
            )

        factors = tuple(factor(n, v) for n, v in ranked[:TOP_FACTORS] if v > 0)
        mitigating = tuple(factor(n, v) for n, v in reversed(ranked[-TOP_FACTORS:]) if v < 0)
        top = similar[0] if similar else None
        dup_of = top.claim_id if top and top.different_member else None
        flags = tuple(
            Flag(pattern=f.pattern, clause_id=f.clause_id, detail=f.detail)
            for f in rules.flags(row, dup_of)
        )
        band = (
            RiskBand.HIGH
            if score >= self.model.high_threshold
            else RiskBand.REVIEW
            if score >= self.model.threshold
            else RiskBand.LOW
        )
        clauses = sorted(
            {f.clause_id for f in flags} | ({"G2"} if band is not RiskBand.LOW else set())
        )
        return FraudAssessment(
            claim_id=claim_id,
            score=round(score, 4),
            band=band,
            model_version=self.model.version,
            threshold=self.model.threshold,
            factors=factors,
            mitigating=mitigating,
            flags=flags,
            similar_claims=tuple(
                Similar(claim_id=s.claim_id, similarity=s.similarity, summary=s.describe())
                for s in similar
                if s.similarity >= SIMILAR_SHOWN
            ),
            cited_clauses=tuple(clauses),
        )
