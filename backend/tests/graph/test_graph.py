from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from claimgen.dataset import load_claims
from claimpilot.agents.decision.agent import (
    DecisionAgent,
    combine,
    explanation_checker,
    template_explanation,
)
from claimpilot.agents.decision.models import (
    ClaimDecision,
    ExplanationOut,
    ReviewAction,
    ReviewInput,
)
from claimpilot.config import Settings
from claimpilot.domain import Decision, ReasonCode, Route, SyntheticClaim
from claimpilot.evaluation.pipeline import Oracle, claim_input, main
from claimpilot.fraud.agent import RiskBand
from claimpilot.graph.factory import build_services
from claimpilot.graph.pipeline import ClaimGraph, Limits, Services
from claimpilot.graph.router import RouterConfig, route
from claimpilot.graph.serde import serializer, state_types
from claimpilot.graph.state import Usage
from claimpilot.guardrails.budget import BudgetExceededError, ClaimBudget
from claimpilot.llm import FakeProvider, LLMClient
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever
from claimpilot.rag.wording import load_wording

REVIEWER = "00000000-0000-4000-8000-000000000001"


@pytest.fixture(scope="module")
def claims(digital_dataset: Path) -> dict[str, SyntheticClaim]:
    return {
        c.label.scenario + str(i): c
        for i, c in enumerate(load_claims(digital_dataset / "claims.jsonl"))
    }


@pytest.fixture(scope="module")
def retriever() -> Retriever:
    return Retriever.in_memory(load_wording(), default_embedder())


def _services(retriever: Retriever, **settings: Any) -> tuple[Services, Oracle]:
    oracle = Oracle()
    llm = LLMClient()
    llm.register(FakeProvider(name="oracle", responder=oracle))
    s = Settings.model_validate(
        {"cheap_model": "oracle:text", "reasoning_model": "oracle:vision", **settings}
    )
    return build_services(s, llm=llm, retriever=retriever), oracle


def _pick(claims: dict[str, SyntheticClaim], scenario: str) -> SyntheticClaim:
    return next(c for k, c in claims.items() if k.startswith(scenario))


@pytest.fixture(scope="module")
def runs(
    claims: dict[str, SyntheticClaim], retriever: Retriever, digital_dataset: Path
) -> tuple[ClaimGraph, dict[str, Any]]:
    """Every digital claim through one graph (so the fraud agent sees history)."""
    services, oracle = _services(retriever)
    graph = ClaimGraph(services)
    out = {}
    for c in sorted(claims.values(), key=lambda c: c.claim_id):
        oracle.set(c)
        out[c.claim_id] = graph.start(claim_input(c, digital_dataset))
    return graph, out


# ------------------------------------------------------------------ happy path
def test_every_claim_gets_a_route_and_a_cited_recommendation(
    runs: tuple[ClaimGraph, dict[str, Any]], claims: dict[str, SyntheticClaim]
) -> None:
    graph, out = runs
    for c in claims.values():
        state = out[c.claim_id]
        d: ClaimDecision = state["decision"]
        assert [s.node for s in state["steps"]][:1] == ["extract"]
        assert all(s.status != "failed" for s in state["steps"])
        assert d.route is not None and d.confidence is not None and d.explanation is not None
        assert d.decision == c.label.expected_decision, c.label.scenario
        assert abs(d.payable_amount - c.label.payable_amount) <= 1
        assert d.cited_clauses
        if d.route is Route.HUMAN_REVIEW:
            assert d.route_reasons and graph.awaiting_review(c.claim_id)
            assert "outcome" not in state
        else:
            assert state["outcome"].decided_by == "ai"
        assert state["usage"].calls == sum(s.usage.calls for s in state["steps"])


def test_routing_rules(
    runs: tuple[ClaimGraph, dict[str, Any]], claims: dict[str, SyntheticClaim]
) -> None:
    _, out = runs
    fraud = out[_pick(claims, "fraud_inflated_bill").claim_id]["decision"]
    assert fraud.route is Route.HUMAN_REVIEW
    assert fraud.decision is Decision.REJECT and "G2" in fraud.cited_clauses
    assert any(r.startswith("Fraud risk") for r in fraud.route_reasons)
    ped = out[_pick(claims, "ped_waiting").claim_id]["decision"]
    assert ped.route is Route.HUMAN_REVIEW
    assert "Rejections are signed off by a person" in ped.route_reasons
    clean = [out[c.claim_id]["decision"] for k, c in claims.items() if k.startswith("clean")]
    assert any(d.route is Route.AUTO_APPROVE for d in clean)


def test_parallel_policy_and_fraud_steps(runs: tuple[ClaimGraph, dict[str, Any]]) -> None:
    _, out = runs
    nodes = [s.node for s in next(iter(out.values()))["steps"]]
    assert set(nodes[1:3]) == {"policy", "fraud"}
    assert nodes[3:5] == ["decide", "explain"]


# ------------------------------------------------------------------ human review
def test_review_accept_override_and_request_info(
    claims: dict[str, SyntheticClaim], retriever: Retriever, digital_dataset: Path
) -> None:
    services, oracle = _services(retriever)
    graph = ClaimGraph(services)
    held = [c for c in claims.values() if c.label.expected_decision is Decision.REJECT][:3]
    states = {}
    for c in held:
        oracle.set(c)
        states[c.claim_id] = graph.start(claim_input(c, digital_dataset))
        assert graph.awaiting_review(c.claim_id)

    a, b, c = held
    done = graph.resume(a.claim_id, ReviewInput(reviewer_id=REVIEWER, action=ReviewAction.ACCEPT))
    assert done["outcome"].decision is Decision.REJECT and not done["outcome"].is_override
    assert done["outcome"].decided_by == REVIEWER
    assert not graph.awaiting_review(a.claim_id)

    claimed = states[b.claim_id]["decision"].claimed_amount
    with pytest.raises(ValueError, match="exceeds"):
        graph.resume(
            b.claim_id,
            ReviewInput(
                reviewer_id=REVIEWER,
                action=ReviewAction.OVERRIDE,
                decision=Decision.PARTIAL,
                payable_amount=claimed + 1,
                reason_code=ReasonCode.COPAY,
                note="too much",
            ),
        )
    assert graph.awaiting_review(b.claim_id)  # a bad answer leaves the claim paused
    done = graph.resume(
        b.claim_id,
        ReviewInput(
            reviewer_id=REVIEWER,
            action=ReviewAction.OVERRIDE,
            decision=Decision.PARTIAL,
            payable_amount=Decimal("1000"),
            reason_code=ReasonCode.COPAY,
            note="Goodwill.",
        ),
    )
    assert done["outcome"].is_override and done["outcome"].status == "partially_approved"
    assert done["outcome"].ai_decision is Decision.REJECT

    done = graph.resume(
        c.claim_id,
        ReviewInput(
            reviewer_id=REVIEWER, action=ReviewAction.REQUEST_INFO, note="Send the ECG report."
        ),
    )
    assert done["outcome"].status == "info_requested"
    with pytest.raises(ValueError, match="not waiting"):
        graph.resume(c.claim_id, ReviewInput(reviewer_id=REVIEWER, action=ReviewAction.ACCEPT))


def test_review_input_validation() -> None:
    with pytest.raises(ValidationError, match="reason code"):
        ReviewInput(
            reviewer_id="r",
            action=ReviewAction.OVERRIDE,
            decision=Decision.APPROVE,
            payable_amount=Decimal("1"),
            note="x",
        )
    with pytest.raises(ValidationError, match="pays nothing"):
        ReviewInput(
            reviewer_id="r",
            action=ReviewAction.OVERRIDE,
            decision=Decision.REJECT,
            payable_amount=Decimal("1"),
            reason_code=ReasonCode.COPAY,
            note="x",
        )
    with pytest.raises(ValidationError, match="which information"):
        ReviewInput(reviewer_id="r", action=ReviewAction.REQUEST_INFO)


# ------------------------------------------------------------------ budgets and failures
def test_budget_cap_escalates_instead_of_calling(
    claims: dict[str, SyntheticClaim], retriever: Retriever, digital_dataset: Path
) -> None:
    services, oracle = _services(retriever)
    services.limits = Limits(max_calls=2, max_tokens=60_000, max_cost_inr=Decimal("25"))
    c = _pick(claims, "clean")
    oracle.set(c)
    state = ClaimGraph(services).start(claim_input(c, digital_dataset))
    d = state["decision"]
    assert state["usage"].calls <= 2
    assert d.decision is None and d.route is Route.HUMAN_REVIEW
    assert any("cap" in r for r in d.route_reasons)
    assert d.explanation is not None and d.explanation.source == "template"


def test_cost_cap() -> None:
    budget = ClaimBudget(max_calls=10, max_tokens=10_000, max_cost_inr=Decimal("0"))
    with pytest.raises(BudgetExceededError, match="cost cap"):
        budget.check()


def test_agent_crash_goes_to_a_person(
    claims: dict[str, SyntheticClaim], retriever: Retriever, digital_dataset: Path
) -> None:
    services, oracle = _services(retriever)

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("index offline")

    services.policy_agent.assess = boom  # type: ignore[method-assign,assignment]
    c = _pick(claims, "clean")
    oracle.set(c)
    state = ClaimGraph(services).start(claim_input(c, digital_dataset))
    failed = [s for s in state["steps"] if s.status == "failed"]
    assert [s.node for s in failed] == ["policy"] and "index offline" in (failed[0].error or "")
    d = state["decision"]
    assert d.decision is None and d.route is Route.HUMAN_REVIEW
    assert any("policy failed" in r for r in d.escalation_reasons)


# ------------------------------------------------------------------ decision agent
def test_high_fraud_turns_into_a_cited_rejection(
    runs: tuple[ClaimGraph, dict[str, Any]], claims: dict[str, SyntheticClaim]
) -> None:
    _, out = runs
    state = out[_pick(claims, "clean").claim_id]
    high = state["fraud"].model_copy(update={"band": RiskBand.HIGH, "score": 0.97})
    d = combine("X", state["extraction"], state["policy_assessment"], high)
    assert d.decision is Decision.REJECT and d.payable_amount == 0
    assert [r.code for r in d.reasons] == [ReasonCode.FRAUD_SUSPECTED]
    assert any("Without the fraud concern" in a for a in d.alerts)


def test_router_options(
    runs: tuple[ClaimGraph, dict[str, Any]], claims: dict[str, SyntheticClaim]
) -> None:
    _, out = runs
    s = out[_pick(claims, "ped_waiting").claim_id]
    d = combine("X", s["extraction"], s["policy_assessment"], s["fraud"])
    auto = route(
        d,
        s["extraction"],
        s["policy_assessment"],
        s["fraud"],
        RouterConfig(min_confidence=0.0, auto_reject_enabled=True),
    )
    assert auto.route is Route.AUTO_REJECT
    s = out[_pick(claims, "clean").claim_id]
    d = combine("X", s["extraction"], s["policy_assessment"], s["fraud"])
    capped = route(
        d,
        s["extraction"],
        s["policy_assessment"],
        s["fraud"],
        RouterConfig(min_confidence=0.0, auto_approve_max_inr=Decimal("10")),
    )
    assert capped.route is Route.HUMAN_REVIEW
    assert any(r.startswith("Payout") for r in capped.route_reasons)
    strict = route(
        d, s["extraction"], s["policy_assessment"], s["fraud"], RouterConfig(min_confidence=1.0)
    )
    assert any(r.startswith("Confidence") for r in strict.route_reasons)


def test_explanation_checks(
    runs: tuple[ClaimGraph, dict[str, Any]], claims: dict[str, SyntheticClaim]
) -> None:
    _, out = runs
    d: ClaimDecision = out[_pick(claims, "room_rent_excess").claim_id]["decision"]
    check = explanation_checker(d)
    clause = d.cited_clauses[0]
    good = ExplanationOut(
        reviewer_summary=f"Pay Rs {d.payable_amount:,.2f} [{clause}].",
        claimant_message=f"We will pay Rs {d.payable_amount:,.2f} under [{clause}].",
    )
    check(good)
    for bad, match in (
        ("We pay Rs 1,23,45,678.00 [C1.i].", "amount"),
        ("Excluded under [Excl15].", "Excl15"),
        ("Under fraud review.", "fraud"),
        ("Dear [PERSON_1], paid.", "placeholder"),
    ):
        with pytest.raises(ValueError, match=match):
            check(good.model_copy(update={"claimant_message": bad}))

    llm = LLMClient()
    bad_reply = json.dumps({"reviewer_summary": "ok", "claimant_message": "Paid Rs 99,99,999."})
    llm.register(FakeProvider(name="fake", script=[bad_reply, bad_reply]))
    agent = DecisionAgent(llm=llm, model="fake:x", max_retries=1)
    e = agent.explain(d, ClaimBudget(max_calls=5, max_tokens=10_000), held_for_review=False)
    assert e.source == "template"
    assert e == template_explanation(d, held_for_review=False)


def test_template_never_tells_claimant_about_fraud(
    runs: tuple[ClaimGraph, dict[str, Any]], claims: dict[str, SyntheticClaim]
) -> None:
    _, out = runs
    d = out[_pick(claims, "fraud_inflated_bill").claim_id]["decision"]
    e = template_explanation(d, held_for_review=True)
    assert "fraud" not in e.claimant_message.lower()
    assert "reviewed" in e.claimant_message


def test_decision_must_be_grounded() -> None:
    with pytest.raises(ValidationError, match="cite"):
        ClaimDecision(claim_id="X", decision=Decision.APPROVE)
    with pytest.raises(ValidationError, match="only go to a human"):
        ClaimDecision(claim_id="X", decision=None, route=Route.AUTO_APPROVE)


# ------------------------------------------------------------------ checkpoints
def test_serializer_allowlist_round_trips_state(runs: tuple[ClaimGraph, dict[str, Any]]) -> None:
    _, out = runs
    names = {t.__name__ for t in state_types()}
    assert {"ClaimDecision", "FraudAssessment", "PolicyAssessment", "StepLog"} <= names
    serde = serializer()
    state = next(iter(out.values()))
    for key in ("decision", "extraction", "fraud", "steps", "usage"):
        assert serde.loads_typed(serde.dumps_typed(state[key])) == state[key]


# ------------------------------------------------------------------ eval CLI
def test_pipeline_eval_cli(digital_dataset: Path, tmp_path: Path) -> None:
    code = main(
        [
            "--n",
            "6",
            "--oracle",
            "--quiet",
            "--data-dir",
            str(digital_dataset),
            "--out-dir",
            str(tmp_path),
        ]
    )
    assert code == 0
    summary = json.loads((tmp_path / "pipeline-oracle-n6.json").read_text())
    assert summary["claims"] == 6
    assert summary["final_accuracy"] == 1.0
    assert summary["fraud_paid_automatically"] == 0
    assert summary["failed_steps"] == {}
    assert main(["--data-dir", str(tmp_path / "missing")]) == 2


def test_limits_remaining() -> None:
    lim = Limits(max_calls=5, max_tokens=1000, max_cost_inr=Decimal("1"))
    b = lim.remaining(Usage(calls=4, input_tokens=300, output_tokens=100, cost_inr=Decimal("0.5")))
    assert (b.max_calls, b.max_tokens, b.max_cost_inr) == (1, 600, Decimal("0.5"))
    assert lim.exhausted(Usage(calls=5)) is not None
    assert replace(lim, max_calls=6).exhausted(Usage(calls=5)) is None
