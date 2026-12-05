from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import BaseModel, ConfigDict

from claimpilot.guardrails.budget import BudgetExceededError, ClaimBudget
from claimpilot.guardrails.structured import complete_structured
from claimpilot.llm import FakeProvider, LLMClient, LLMError, LLMRequest, Message


class Out(BaseModel):
    model_config = ConfigDict(extra="forbid")
    total: int
    parts: list[int]


def _setup(script: list[str]) -> tuple[LLMClient, FakeProvider]:
    client, fake = LLMClient(), FakeProvider(script=list(script))
    client.register(fake)
    return client, fake


REQ = LLMRequest(
    system="s",
    messages=(Message.user("doc"),),
    json_schema=Out.model_json_schema(),
    schema_name="out",
    purpose="t",
)


def _sum_check(o: Out) -> None:
    if sum(o.parts) != o.total:
        raise ValueError(f"total {o.total} != sum of parts {sum(o.parts)}")


def test_budget_caps_calls_and_tokens() -> None:
    client, _fake = _setup(['{"total": 1, "parts": [1]}'] * 3)
    budget = ClaimBudget(max_calls=2, max_tokens=10_000)
    for _ in range(2):
        budget.check()
        budget.record("t", client.complete(REQ, "fake:m"), ok=True)
    assert budget.tokens_used == 2400
    assert budget.cost_inr == Decimal("0.0200")
    with pytest.raises(BudgetExceededError, match="call cap"):
        budget.check()
    token_budget = ClaimBudget(max_calls=10, max_tokens=1000)
    token_budget.record("t", client.complete(REQ, "fake:m"), ok=True)
    with pytest.raises(BudgetExceededError, match="token cap"):
        token_budget.check()


def test_valid_first_time() -> None:
    client, _ = _setup(['{"total": 3, "parts": [1, 2]}'])
    budget = ClaimBudget(10, 100_000)
    result = complete_structured(client, REQ, "fake:m", Out, budget, post_validate=_sum_check)
    assert result.ok and result.attempts == 1
    assert result.value == Out(total=3, parts=[1, 2])
    assert [c.ok for c in budget.calls] == [True]


def test_retry_shows_errors_then_succeeds() -> None:
    client, fake = _setup(
        ['{"total": 4, "parts": [1, 2]}', "not json", '{"total": 3, "parts": [1, 2]}']
    )
    budget = ClaimBudget(10, 100_000)
    result = complete_structured(client, REQ, "fake:m", Out, budget, post_validate=_sum_check)
    assert result.ok and result.attempts == 3
    assert len(result.errors) == 2
    retry_request = fake.calls[1][0]
    feedback = retry_request.messages[-1].parts[0].text  # type: ignore[union-attr]
    assert "total 4 != sum of parts 3" in feedback
    assert retry_request.messages[-2].role == "assistant"
    assert [c.ok for c in budget.calls] == [False, False, True]


def test_escalates_after_max_retries() -> None:
    client, _ = _setup(['{"total": "x", "parts": []}'] * 3)
    result = complete_structured(
        client, REQ, "fake:m", Out, ClaimBudget(10, 100_000), max_retries=2
    )
    assert not result.ok and result.attempts == 3
    assert "after 2 retries" in result.escalation_reason
    assert "total" in result.errors[0]


def test_escalates_on_provider_error_and_budget() -> None:
    client = LLMClient()
    result = complete_structured(client, REQ, "anthropic:x", Out, ClaimBudget(10, 100_000))
    assert not result.ok and "LLM error" in result.escalation_reason

    client, fake = _setup([])
    full = ClaimBudget(max_calls=0, max_tokens=1)
    result = complete_structured(client, REQ, "fake:m", Out, full)
    assert not result.ok and "cap reached" in result.escalation_reason
    assert fake.calls == []


def test_error_feedback_is_redacted() -> None:
    client, fake = _setup(['{"total": 9, "parts": [1]}', '{"total": 1, "parts": [1]}'])

    def check(o: Out) -> None:
        if o.total != 1:
            raise ValueError("patient Asha Rao total wrong")

    result = complete_structured(
        client,
        REQ,
        "fake:m",
        Out,
        ClaimBudget(10, 100_000),
        post_validate=check,
        redact=lambda s: s.replace("Asha Rao", "[PERSON_1]"),
    )
    assert result.ok
    sent = json.dumps([p.text for m in fake.calls[1][0].messages for p in m.parts])  # type: ignore[union-attr]
    assert "Asha Rao" not in sent and "[PERSON_1]" in sent


def test_llm_error_type_is_runtime_error() -> None:
    assert issubclass(LLMError, RuntimeError)
