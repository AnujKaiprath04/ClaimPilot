"""The claim graph.

    extract ─┬─> policy ─┬─> decide ─> explain ─┬─> human_review ─> finalize
             └─> fraud  ─┘                      └────────────────> finalize
    (unreadable claim: extract ──> decide)

- extract: documents -> typed fields with confidence (PII masked before any LLM).
- policy and fraud run in parallel on the extracted claim.
- decide: the decision agent combines them; the confidence router picks a route.
- explain: an LLM writes the reviewer summary and claimant message (checked).
- human_review pauses the graph (`interrupt`) until a reviewer answers; the
  state is checkpointed, so the answer can arrive hours later in another process.
- finalize records who decided what.

One budget covers the whole claim: every node gets what is left of it, and a
node that hits it escalates instead of calling the LLM. A node that raises is
recorded as failed and the claim goes to a person; the graph itself never dies
on an agent error.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt

from claimpilot.agents.decision.agent import DecisionAgent, combine
from claimpilot.agents.decision.models import (
    ClaimDecision,
    FinalOutcome,
    FinalStatus,
    ReviewAction,
    ReviewInput,
)
from claimpilot.agents.extract.agent import ExtractionAgent
from claimpilot.agents.extract.models import ClaimExtraction, ExtractionStatus
from claimpilot.agents.policy.agent import PolicyAgent
from claimpilot.agents.policy.models import AssessmentStatus, PolicyAssessment
from claimpilot.config import Settings
from claimpilot.domain import ClaimDocuments, Decision, HospitalBill, Policy, Route
from claimpilot.fraud.agent import FraudAgent, FraudAssessment
from claimpilot.graph.router import RouterConfig, route
from claimpilot.graph.serde import serializer
from claimpilot.graph.state import ClaimInput, ClaimState, StepLog, Usage
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.guardrails.pii import PIIKind
from claimpilot.observability.tracing import get_tracer

STATUS: dict[Decision, FinalStatus] = {
    Decision.APPROVE: "approved",
    Decision.PARTIAL: "partially_approved",
    Decision.REJECT: "rejected",
}


@dataclass(frozen=True, slots=True)
class Limits:
    max_calls: int = 12
    max_tokens: int = 60_000
    max_cost_inr: Decimal = Decimal("25")

    @classmethod
    def from_settings(cls, s: Settings) -> Limits:
        return cls(s.max_llm_calls_per_claim, s.max_tokens_per_claim, s.max_cost_inr_per_claim)

    def remaining(self, used: Usage) -> ClaimBudget:
        """A fresh budget holding only what the claim has left."""
        return ClaimBudget(
            max_calls=max(0, self.max_calls - used.calls),
            max_tokens=max(0, self.max_tokens - used.tokens),
            max_cost_inr=max(Decimal("0"), self.max_cost_inr - used.cost_inr),
        )

    def exhausted(self, used: Usage) -> str | None:
        if used.calls >= self.max_calls:
            return f"LLM call cap reached ({used.calls}/{self.max_calls})"
        if used.tokens >= self.max_tokens:
            return f"token cap reached ({used.tokens}/{self.max_tokens})"
        if used.cost_inr >= self.max_cost_inr:
            return f"cost cap reached (Rs {used.cost_inr:.2f}/{self.max_cost_inr})"
        return None


class StepRecorder(Protocol):
    """Where step logs, decisions and outcomes go (the database in the app)."""

    def step(self, claim_id: str, run_id: str, log: StepLog) -> None: ...

    def extracted(self, claim_id: str, extraction: ClaimExtraction) -> None: ...

    def decided(
        self,
        claim_id: str,
        decision: ClaimDecision,
        usage: Usage,
        policy: PolicyAssessment | None,
        fraud: FraudAssessment | None,
    ) -> None: ...

    def finished(
        self, claim_id: str, outcome: FinalOutcome, review: ReviewInput | None
    ) -> None: ...


def known_pii(policy: Policy) -> list[tuple[PIIKind, str]]:
    """What the insurer already holds for the policy: policy number, member names and ids."""
    out: list[tuple[PIIKind, str]] = [(PIIKind.POLICY, policy.policy_number)]
    for m in policy.members:
        out += [(PIIKind.PERSON, m.name), (PIIKind.MEMBER, m.member_id)]
    return out


@dataclass
class Services:
    extractor: ExtractionAgent
    policy_agent: PolicyAgent
    fraud_agent: FraudAgent | None
    decision_agent: DecisionAgent
    router: RouterConfig = field(default_factory=RouterConfig)
    limits: Limits = field(default_factory=Limits)
    recorder: StepRecorder | None = None
    read_file: Callable[[str], bytes] = field(default=lambda p: Path(p).read_bytes())


NodeFn = Callable[[ClaimState, ClaimBudget], tuple[dict[str, Any], str, dict[str, Any]]]
"""A node gets the state and its budget; returns (state update, status, summary)."""


class GraphNode(Protocol):
    def __call__(self, state: ClaimState) -> dict[str, Any]: ...


def _now() -> datetime:
    return datetime.now(UTC)


def _empty_extraction(reason: str) -> ClaimExtraction:
    return ClaimExtraction(
        status=ExtractionStatus.ESCALATED, documents=(), content=None, escalation_reasons=(reason,)
    )


def _content(state: ClaimState) -> ClaimDocuments:
    docs = state["extraction"].content
    if docs is None:
        raise RuntimeError("policy and fraud run only on an extracted claim")
    return docs


def check_review(d: ClaimDecision, review: ReviewInput) -> None:
    """Reject an answer that does not fit this claim, before it reaches the graph."""
    if review.action is ReviewAction.ACCEPT and d.decision is None:
        raise ValueError("there is no AI recommendation to accept; override instead")
    if (
        review.payable_amount is not None
        and d.claimed_amount > 0
        and review.payable_amount > d.claimed_amount
    ):
        raise ValueError("payable amount exceeds the claimed amount")


class ClaimGraph:
    """Builds the LangGraph graph over a set of services and runs claims through it."""

    def __init__(self, services: Services, checkpointer: BaseCheckpointSaver[Any] | None = None):
        self.services = services
        self.checkpointer = checkpointer or InMemorySaver(serde=serializer())
        self.graph: CompiledStateGraph[Any, Any, Any, Any] = self._build().compile(
            checkpointer=self.checkpointer
        )

    # ------------------------------------------------------------------ wiring
    def _node(self, name: str, fn: NodeFn) -> GraphNode:
        def run(state: ClaimState) -> dict[str, Any]:
            used = state.get("usage") or Usage()
            budget = self.services.limits.remaining(used)
            started, t0 = _now(), time.perf_counter()
            try:
                with get_tracer().node(name):
                    update, status, summary = fn(state, budget)
                error = None
            except GraphInterrupt:
                raise
            except Exception as e:
                update, status, summary = {}, "failed", {}
                error = f"{type(e).__name__}: {e}"
                update["failures"] = [f"{name} failed: {error}"]
            spent = Usage.of(budget)
            log = StepLog(
                node=name,
                status=status,  # type: ignore[arg-type]
                started_at=started,
                finished_at=_now(),
                latency_ms=int((time.perf_counter() - t0) * 1000),
                usage=spent,
                models=tuple(sorted({c.model for c in budget.calls})),
                prompts=tuple(sorted({c.purpose for c in budget.calls})),
                summary=summary,
                error=error,
            )
            rec = self.services.recorder
            if rec is not None:
                rec.step(state["claim"].claim_id, state["run_id"], log)
            return {**update, "usage": spent, "steps": [log]}

        return run

    def _build(self) -> StateGraph[ClaimState]:
        g: StateGraph[ClaimState] = StateGraph(ClaimState)
        g.add_node("extract", self._node("extract", self._extract))
        g.add_node("policy", self._node("policy", self._policy))
        g.add_node("fraud", self._node("fraud", self._fraud))
        g.add_node("decide", self._node("decide", self._decide))
        g.add_node("explain", self._node("explain", self._explain))
        g.add_node("human_review", self._human_review)
        g.add_node("finalize", self._node("finalize", self._finalize))
        g.add_edge(START, "extract")
        g.add_conditional_edges("extract", self._after_extract, ["policy", "fraud", "decide"])
        g.add_edge(["policy", "fraud"], "decide")
        g.add_edge("decide", "explain")
        g.add_conditional_edges("explain", self._after_explain, ["human_review", "finalize"])
        g.add_edge("human_review", "finalize")
        g.add_edge("finalize", END)
        return g

    @staticmethod
    def _after_extract(state: ClaimState) -> list[str]:
        ext = state.get("extraction")
        return ["policy", "fraud"] if ext is not None and ext.content is not None else ["decide"]

    @staticmethod
    def _after_explain(state: ClaimState) -> str:
        return "human_review" if state["decision"].route is Route.HUMAN_REVIEW else "finalize"

    # ------------------------------------------------------------------ nodes
    def _extract(
        self, state: ClaimState, budget: ClaimBudget
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        claim = state["claim"]
        files = [(d.file_name, self.services.read_file(d.path)) for d in claim.documents]
        result = self.services.extractor.extract_claim(
            files, budget=budget, known_pii=known_pii(claim.policy)
        )
        summary = {
            "documents": len(result.documents),
            "routes": [d.route.value for d in result.documents],
            "fields": sum(len(d.fields) for d in result.documents),
            "issues": [i.code for i in result.issues],
            "escalations": list(result.escalation_reasons),
        }
        fraud = self.services.fraud_agent
        bill = next(
            (d.content for d in result.documents if isinstance(d.content, HospitalBill)), None
        )
        if result.content is None and fraud is not None and bill is not None:
            fraud.remember(claim.claim_id, claim.member_id, bill)
            summary["bill_remembered_for_duplicate_search"] = True
        if self.services.recorder is not None:
            self.services.recorder.extracted(claim.claim_id, result)
        status = "succeeded" if result.content is not None else "escalated"
        return {"extraction": result}, status, summary

    def _policy(
        self, state: ClaimState, budget: ClaimBudget
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        claim, docs = state["claim"], _content(state)
        a = self.services.policy_agent.assess(claim.policy, claim.member_id, docs, budget)
        summary = {
            "decision": a.decision.value if a.decision else None,
            "payable": str(a.payable_amount),
            "findings": [f"{f.code.value}:{f.clause_id}" for f in a.findings],
            "context_clauses": list(a.context_clause_ids),
            "escalation": a.escalation_reason,
        }
        status = "succeeded" if a.status is AssessmentStatus.OK else "escalated"
        return {"policy_assessment": a}, status, summary

    def _fraud(
        self, state: ClaimState, budget: ClaimBudget
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        agent = self.services.fraud_agent
        if agent is None:
            return {}, "escalated", {"skipped": "no fraud model loaded"}
        claim, docs = state["claim"], _content(state)
        a = agent.assess(claim.claim_id, docs, claim.policy, claim.member_id)
        summary = {
            "score": a.score,
            "band": a.band.value,
            "flags": [f.pattern.value for f in a.flags],
            "similar": [s.claim_id for s in a.similar_claims],
        }
        return {"fraud": a}, "succeeded", summary

    def _decide(
        self, state: ClaimState, budget: ClaimBudget
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        claim = state["claim"]
        extraction = state.get("extraction") or _empty_extraction(
            "; ".join(state.get("failures", [])) or "extraction did not run"
        )
        failures = state.get("failures", [])
        policy, fraud = state.get("policy_assessment"), state.get("fraud")
        d = combine(claim.claim_id, extraction, policy, fraud)
        if failures:
            d = d.model_copy(update={"escalation_reasons": (*d.escalation_reasons, *failures)})
        note = self.services.limits.exhausted(state.get("usage") or Usage())
        d = route(
            d,
            extraction,
            policy,
            fraud,
            self.services.router,
            budget_note=f"Budget spent: {note}" if note else None,
        )
        summary = {
            "decision": d.decision.value if d.decision else None,
            "payable": str(d.payable_amount),
            "route": d.route.value if d.route else None,
            "confidence": d.confidence.overall if d.confidence else None,
            "route_reasons": list(d.route_reasons),
        }
        return {"decision": d}, "succeeded" if d.decision else "escalated", summary

    def _explain(
        self, state: ClaimState, budget: ClaimBudget
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        d = state["decision"]
        held = d.route is Route.HUMAN_REVIEW
        explanation = self.services.decision_agent.explain(d, budget, held_for_review=held)
        d = d.model_copy(update={"explanation": explanation})
        rec = self.services.recorder
        if rec is not None:
            rec.decided(
                state["claim"].claim_id,
                d,
                (state.get("usage") or Usage()) + Usage.of(budget),
                state.get("policy_assessment"),
                state.get("fraud"),
            )
        return {"decision": d}, "succeeded", {"source": explanation.source}

    def _human_review(self, state: ClaimState) -> dict[str, Any]:
        """Pause until a reviewer answers. LangGraph replays the first answer given
        to an interrupt, so answers are checked in `resume` before they get here."""
        d = state["decision"]
        answer = interrupt(
            {
                "claim_id": d.claim_id,
                "recommendation": d.decision.value if d.decision else None,
                "payable_amount": str(d.payable_amount),
                "route_reasons": list(d.route_reasons),
            }
        )
        return {"review": ReviewInput.model_validate(answer)}

    def _finalize(
        self, state: ClaimState, budget: ClaimBudget
    ) -> tuple[dict[str, Any], str, dict[str, Any]]:
        d, review = state["decision"], state.get("review")
        if review is None:
            if d.decision is None:
                raise RuntimeError("an automatic route needs a decision")
            outcome = FinalOutcome(
                claim_id=d.claim_id,
                status=STATUS[d.decision],
                decision=d.decision,
                payable_amount=d.payable_amount,
                decided_by="ai",
                ai_decision=d.decision,
                ai_payable_amount=d.payable_amount,
            )
        elif review.action is ReviewAction.REQUEST_INFO:
            outcome = FinalOutcome(
                claim_id=d.claim_id,
                status="info_requested",
                decision=None,
                payable_amount=Decimal("0"),
                decided_by=review.reviewer_id,
                ai_decision=d.decision,
                ai_payable_amount=d.payable_amount,
                note=review.note,
            )
        else:
            accept = review.action is ReviewAction.ACCEPT
            decision = d.decision if accept else review.decision
            payable = d.payable_amount if accept else review.payable_amount
            if decision is None or payable is None:
                raise RuntimeError("a reviewed claim needs a decision and an amount")
            outcome = FinalOutcome(
                claim_id=d.claim_id,
                status=STATUS[decision],
                decision=decision,
                payable_amount=payable,
                decided_by=review.reviewer_id,
                is_override=not accept and (decision, payable) != (d.decision, d.payable_amount),
                ai_decision=d.decision,
                ai_payable_amount=d.payable_amount,
                note=review.note,
            )
        rec = self.services.recorder
        if rec is not None:
            rec.finished(d.claim_id, outcome, review)
        summary = {
            "status": outcome.status,
            "decided_by": outcome.decided_by,
            "override": outcome.is_override,
        }
        return {"outcome": outcome}, "succeeded", summary

    # ------------------------------------------------------------------ running
    @staticmethod
    def config(claim_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": claim_id}}

    def start(self, claim: ClaimInput) -> ClaimState:
        """Run a claim until it is finished or paused for a reviewer."""
        state: ClaimState = {"claim": claim, "run_id": str(uuid.uuid4())}
        with get_tracer().claim_run(claim.claim_id, state["run_id"], action="start"):
            return cast(ClaimState, self.graph.invoke(state, self.config(claim.claim_id)))

    def resume(self, claim_id: str, review: ReviewInput) -> ClaimState:
        """Give a paused claim the reviewer's answer and run it to the end."""
        if not self.awaiting_review(claim_id):
            raise ValueError(f"claim {claim_id} is not waiting for a review")
        paused = self.state(claim_id)
        check_review(paused["decision"], review)
        with get_tracer().claim_run(
            claim_id, paused["run_id"], action="resume", tags=[review.action.value]
        ):
            return cast(
                ClaimState,
                self.graph.invoke(
                    Command(resume=review.model_dump(mode="json")), self.config(claim_id)
                ),
            )

    def reset(self, claim_id: str) -> None:
        """Forget a claim's graph state (before re-running a failed attempt from scratch)."""
        self.checkpointer.delete_thread(claim_id)

    def state(self, claim_id: str) -> ClaimState:
        return cast(ClaimState, self.graph.get_state(self.config(claim_id)).values)

    def awaiting_review(self, claim_id: str) -> bool:
        return "human_review" in self.graph.get_state(self.config(claim_id)).next

    def stream(self, claim: ClaimInput) -> Sequence[dict[str, Any]]:
        """Node-by-node updates (the API turns these into server-sent events)."""
        state: ClaimState = {"claim": claim, "run_id": str(uuid.uuid4())}
        return list(self.graph.stream(state, self.config(claim.claim_id), stream_mode="updates"))
