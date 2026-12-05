"""Policy agent: retrieve the clauses a claim touches, ask the LLM the reading
questions, then apply the rules. Every finding cites a clause of the wording.

1. Rule-only eligibility (policy period, 30-day wait, declared pre-existing
   disease). A rejection here needs no LLM call.
2. Retrieval: the diagnosis and procedures are searched against the exclusion
   and benefit clauses; each bill line against Annexure-I (non-payable items).
   A fixed set of clauses the rules always need is added by id.
3. One LLM call (cheap text model; the input holds no personal data) answers:
   is the condition on a specified-disease list, is it cataract treatment, which
   bill lines are non-payable. The reply is validated: every cited clause must
   be one we retrieved and must be in the right section, line numbers must
   exist. Up to 2 retries, then the claim is escalated.
4. Rules compute deductions, co-pay and the payable amount, citing clauses.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from claimpilot.agents.policy import rules
from claimpilot.agents.policy.models import (
    AssessmentStatus,
    PolicyAssessment,
    PolicyJudgement,
)
from claimpilot.config import Settings
from claimpilot.domain import ClaimDocuments, Policy
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.guardrails.structured import complete_structured
from claimpilot.llm import LLMClient, LLMRequest, Message
from claimpilot.prompts import load_prompt
from claimpilot.rag.retriever import Retriever
from claimpilot.rag.wording import Clause, cites

ALWAYS_CLAUSES = ("Excl02", "C3")
"""Shown to the LLM on every claim: the general rule for specified diseases and
the cataract benefit, so the questions it is asked are always grounded."""
CONDITION_SECTIONS = ("Excl", "C")
CONDITION_K = 4
LINE_SECTIONS = ("Annexure-I",)
LINE_K = 2


@dataclass(frozen=True, slots=True)
class RetrievalTrace:
    query: str
    clause_ids: tuple[str, ...]


@dataclass
class Context:
    clauses: dict[str, Clause] = field(default_factory=dict)
    trace: list[RetrievalTrace] = field(default_factory=list)

    def add(self, clause: Clause) -> None:
        self.clauses.setdefault(clause.clause_id, clause)


def claim_facts(docs: ClaimDocuments) -> str:
    """The claim as the LLM sees it: medical facts and bill lines, no personal data."""
    ds, form = docs.discharge_summary, docs.claim_form
    lines = [
        f"Diagnosis: {ds.primary_diagnosis} (ICD-10 {ds.icd10_code})",
        f"Claim form diagnosis: {form.diagnosis}",
        f"Procedures: {'; '.join(ds.procedures) or 'none (medical management)'}",
        f"Injury due to accident: {'yes' if form.is_accident else 'no'}",
        f"Length of stay: {ds.length_of_stay} night(s)",
        "",
        "Bill lines (index | description | category | qty x rate = amount):",
    ]
    lines += [
        f"{i} | {li.description} | {li.category.value} | {li.quantity} x {li.unit_price} = "
        f"{li.amount}"
        for i, li in enumerate(docs.hospital_bill.line_items)
    ]
    return "\n".join(lines)


def _clause_block(clauses: list[Clause]) -> str:
    return "\n\n".join(f"[{c.clause_id}] {c.title}\n{c.text}" for c in clauses)


@dataclass
class PolicyAgent:
    llm: LLMClient
    retriever: Retriever
    model: str
    max_retries: int = 2
    prompt_version: str = "v1"

    @classmethod
    def from_settings(cls, settings: Settings, llm: LLMClient, retriever: Retriever) -> PolicyAgent:
        return cls(
            llm=llm,
            retriever=retriever,
            model=settings.cheap_model,
            max_retries=settings.extraction_max_retries,
        )

    # ---------------------------------------------------------------- retrieval
    def build_context(self, docs: ClaimDocuments) -> Context:
        ctx = Context()
        for cid in ALWAYS_CLAUSES:
            ctx.add(self.retriever.get(cid))
        ds = docs.discharge_summary
        queries = [f"{ds.primary_diagnosis} {ds.icd10_code}", *ds.procedures]
        for q in queries:
            hits = self.retriever.search(q, CONDITION_K, sections=CONDITION_SECTIONS)
            ctx.trace.append(RetrievalTrace(q, tuple(h.clause.clause_id for h in hits)))
            for h in hits:
                ctx.add(h.clause)
        for li in docs.hospital_bill.line_items:
            hits = self.retriever.search(li.description, LINE_K, sections=LINE_SECTIONS)
            ctx.trace.append(
                RetrievalTrace(li.description, tuple(h.clause.clause_id for h in hits))
            )
            for h in hits:
                ctx.add(h.clause)
        return ctx

    # --------------------------------------------------------------- validation
    @staticmethod
    def validator(ctx: Context, docs: ClaimDocuments) -> Callable[[PolicyJudgement], None]:
        n_lines = len(docs.hospital_bill.line_items)

        def check(j: PolicyJudgement) -> None:
            problems = []
            sd = j.specified_disease
            if sd.listed:
                if not sd.clause_id or sd.clause_id not in ctx.clauses:
                    problems.append(
                        "specified_disease.clause_id must be one of the given Excl02 list clauses"
                    )
                elif not cites(sd.clause_id, "Excl02") or sd.clause_id == "Excl02":
                    problems.append(
                        f"specified_disease.clause_id {sd.clause_id} is not a "
                        "specified-disease list clause (Excl02.<n>)"
                    )
            seen = set()
            for k, line in enumerate(j.non_payable_lines):
                if not 0 <= line.line_index < n_lines:
                    problems.append(
                        f"non_payable_lines[{k}].line_index {line.line_index} "
                        f"is not a bill line (0-{n_lines - 1})"
                    )
                if line.line_index in seen:
                    problems.append(f"bill line {line.line_index} listed twice")
                seen.add(line.line_index)
                if line.clause_id not in ctx.clauses or not cites(line.clause_id, "Annexure-I"):
                    problems.append(
                        f"non_payable_lines[{k}].clause_id {line.clause_id} is not "
                        "one of the given Annexure-I clauses"
                    )
            if problems:
                raise ValueError("; ".join(problems))

        return check

    # ------------------------------------------------------------------- assess
    def assess(
        self, policy: Policy, member_id: str, docs: ClaimDocuments, budget: ClaimBudget
    ) -> PolicyAssessment:
        calls_before, cost_before = len(budget.calls), budget.cost_inr
        try:
            early = rules.eligibility(policy, member_id, docs, self.retriever.get)
        except rules.MemberNotCoveredError as e:
            return PolicyAssessment(
                status=AssessmentStatus.ESCALATED,
                claimed_amount=docs.claim_form.claimed_amount,
                escalation_reason=str(e),
            )
        if early is not None:
            return early

        ctx = self.build_context(docs)
        prompt = load_prompt("policy/judge", self.prompt_version)
        context_ids = tuple(ctx.clauses)
        request = LLMRequest(
            system=prompt.text,
            messages=(
                Message.user(
                    "<claim>\n"
                    + claim_facts(docs)
                    + "\n</claim>\n\n<clauses>\n"
                    + _clause_block(list(ctx.clauses.values()))
                    + "\n</clauses>"
                ),
            ),
            json_schema=PolicyJudgement.model_json_schema(),
            schema_name="policy_judgement",
            max_tokens=2000,
            purpose=f"{prompt.id}",
        )
        result = complete_structured(
            self.llm,
            request,
            self.model,
            PolicyJudgement,
            budget,
            max_retries=self.max_retries,
            post_validate=self.validator(ctx, docs),
        )
        meta: dict[str, object] = {
            "context_clause_ids": context_ids,
            "prompt_id": prompt.id,
            "llm_calls": len(budget.calls) - calls_before,
            "cost_inr": budget.cost_inr - cost_before,
            "errors": tuple(result.errors),
        }
        if result.value is None:
            return PolicyAssessment.model_validate(
                {
                    "status": AssessmentStatus.ESCALATED,
                    "claimed_amount": docs.claim_form.claimed_amount,
                    "escalation_reason": result.escalation_reason,
                    **meta,
                }
            )
        assessment = rules.apply(policy, docs, result.value, self.retriever.get)
        return assessment.model_copy(update={"judgement": result.value, **meta})
