from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from claimgen.dataset import load_claims
from claimpilot.agents.policy.agent import PolicyAgent, claim_facts
from claimpilot.agents.policy.models import (
    AssessmentStatus,
    PolicyAssessment,
    PolicyJudgement,
)
from claimpilot.agents.policy.rules import waiting_months
from claimpilot.domain import Decision, ReasonCode, SyntheticClaim
from claimpilot.evaluation.policy import Oracle, main, run
from claimpilot.guardrails.budget import ClaimBudget
from claimpilot.llm import FakeProvider, LLMClient, LLMRequest
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever
from claimpilot.rag.wording import load_wording


@pytest.fixture(scope="module")
def retriever() -> Retriever:
    return Retriever.in_memory(load_wording(), default_embedder())


@pytest.fixture(scope="module")
def claims(label_dataset: Path) -> list[SyntheticClaim]:
    return load_claims(label_dataset / "claims.jsonl")


def _agent(retriever: Retriever, responder: object) -> tuple[PolicyAgent, FakeProvider]:
    fake = FakeProvider(responder=responder)  # type: ignore[arg-type]
    llm = LLMClient()
    llm.register(fake)
    return PolicyAgent(llm=llm, retriever=retriever, model="fake:m"), fake


def _first(claims: list[SyntheticClaim], scenario: str) -> SyntheticClaim:
    return next(c for c in claims if c.label.scenario == scenario)


def test_matches_answer_key_on_every_scenario(
    retriever: Retriever, claims: list[SyntheticClaim]
) -> None:
    oracle = Oracle()
    agent, _ = _agent(retriever, oracle)
    report = run(agent, claims, "oracle", oracle)
    scenarios = {c.label.scenario for c in claims if not c.label.is_fraud}
    assert len(scenarios) >= 8
    assert report.failures == []
    assert report.citations_ok == report.citations_expected
    assert report.findings_valid == report.findings
    assert report.llm_context_hit == report.llm_needed > 0


def test_rule_rejections_need_no_llm(retriever: Retriever, claims: list[SyntheticClaim]) -> None:
    agent, fake = _agent(retriever, lambda r, m: "{}")
    clean = _first(claims, "clean")
    late = clean.policy.period_end + timedelta(days=10)
    form = clean.documents.claim_form.model_copy(
        update={"admission_date": late, "discharge_date": late, "submitted_on": late}
    )
    lapsed = clean.model_copy(
        update={"documents": clean.documents.model_copy(update={"claim_form": form})}
    )
    cases = (
        (_first(claims, "initial_waiting"), ReasonCode.INITIAL_WAITING_PERIOD, "Excl03"),
        (_first(claims, "ped_waiting"), ReasonCode.PRE_EXISTING_DISEASE_WAITING, "Excl01"),
        (lapsed, ReasonCode.POLICY_NOT_IN_FORCE, "SCH.1"),
    )
    for c, code, clause in cases:
        a = agent.assess(c.policy, c.member_id, c.documents, ClaimBudget(5, 50_000))
        assert a.decision is Decision.REJECT
        assert [(f.code, f.clause_id) for f in a.findings] == [(code, clause)]
        assert a.findings[0].clause_excerpt
    assert fake.calls == []


def test_llm_sees_no_personal_data(retriever: Retriever, claims: list[SyntheticClaim]) -> None:
    oracle = Oracle()
    agent, fake = _agent(retriever, oracle)
    c = _first(claims, "clean")
    oracle.claim = c
    agent.assess(c.policy, c.member_id, c.documents, ClaimBudget(5, 50_000))
    sent = " ".join(p.text for p in fake.calls[0][0].messages[0].parts)  # type: ignore[union-attr]
    d = c.documents
    for secret in (
        d.claim_form.patient.name,
        d.claim_form.policy_number,
        d.claim_form.patient.member_id,
        d.discharge_summary.treating_doctor,
    ):
        assert secret not in sent
    assert "[Excl02]" in sent and "[C3]" in sent


def test_uncited_or_unretrieved_clause_is_rejected(
    retriever: Retriever, claims: list[SyntheticClaim]
) -> None:
    c = _first(claims, "non_payables")
    good = Oracle()
    good.claim = c
    replies: list[str] = []

    def responder(request: LLMRequest, model: str) -> str:
        body = json.loads(good(request, model))
        if not replies:
            body["non_payable_lines"][0]["clause_id"] = "Excl09"
            body["non_payable_lines"].append(
                {"line_index": 999, "clause_id": "Annexure-I.1", "rationale": "x"}
            )
        replies.append("x")
        return json.dumps(body)

    agent, fake = _agent(retriever, responder)
    a = agent.assess(c.policy, c.member_id, c.documents, ClaimBudget(5, 50_000))
    assert a.status is AssessmentStatus.OK and len(fake.calls) == 2
    assert "Excl09 is not one of the given Annexure-I clauses" in a.errors[0]
    assert "999 is not a bill line" in a.errors[0]
    assert a.decision == c.label.expected_decision


def test_escalates_when_llm_never_validates(
    retriever: Retriever, claims: list[SyntheticClaim]
) -> None:
    c = _first(claims, "clean")
    agent, fake = _agent(retriever, lambda r, m: '{"nope": 1}')
    a = agent.assess(c.policy, c.member_id, c.documents, ClaimBudget(5, 50_000))
    assert a.status is AssessmentStatus.ESCALATED and a.decision is None
    assert len(fake.calls) == 3 and a.llm_calls == 3


def test_unknown_member_escalates(retriever: Retriever, claims: list[SyntheticClaim]) -> None:
    c = claims[0]
    agent, _ = _agent(retriever, lambda r, m: "{}")
    a = agent.assess(c.policy, "M999999-09", c.documents, ClaimBudget(5, 50_000))
    assert a.status is AssessmentStatus.ESCALATED and "not on policy" in a.escalation_reason


def test_accident_skips_specified_disease_wait(
    retriever: Retriever, claims: list[SyntheticClaim]
) -> None:
    c = _first(claims, "specific_waiting")
    oracle = Oracle()
    oracle.claim = c
    agent, _ = _agent(retriever, oracle)
    a = agent.assess(c.policy, c.member_id, c.documents, ClaimBudget(5, 50_000))
    assert a.decision is Decision.REJECT and a.findings[0].clause_id.startswith("Excl02.")
    accident_docs = c.documents.model_copy(
        update={"claim_form": c.documents.claim_form.model_copy(update={"is_accident": True})}
    )
    b = agent.assess(c.policy, c.member_id, accident_docs, ClaimBudget(5, 50_000))
    assert b.decision is not Decision.REJECT


def test_waiting_months_from_clause_title() -> None:
    w = load_wording()
    assert waiting_months(w.get("Excl02.i")) == 24
    assert waiting_months(w.get("Excl02.ii")) == 36
    with pytest.raises(ValueError):
        waiting_months(w.get("C3"))


def test_decision_requires_citation() -> None:
    with pytest.raises(ValidationError, match="cite"):
        PolicyAssessment(status=AssessmentStatus.OK, decision=Decision.APPROVE)


def test_claim_facts_lists_bill_lines(claims: list[SyntheticClaim]) -> None:
    c = claims[0]
    facts = claim_facts(c.documents)
    assert f"0 | {c.documents.hospital_bill.line_items[0].description}" in facts
    assert c.documents.discharge_summary.icd10_code in facts


def test_judgement_schema_is_strict() -> None:
    schema = PolicyJudgement.model_json_schema()
    assert schema["additionalProperties"] is False


def test_eval_cli(label_dataset: Path, tmp_path: Path) -> None:
    assert (
        main(
            ["--n", "20", "--oracle", "--data-dir", str(label_dataset), "--out-dir", str(tmp_path)]
        )
        == 0
    )
    s = json.loads((tmp_path / "policy-oracle-n20.json").read_text())
    assert s["decision_accuracy"] == 1.0 and s["citation_validity"] == 1.0
