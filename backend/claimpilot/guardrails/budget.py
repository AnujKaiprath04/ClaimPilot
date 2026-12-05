"""Hard per-claim caps on LLM calls and tokens, with cost accounting in rupees."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from claimpilot.llm.base import LLMResponse


class BudgetExceededError(RuntimeError):
    """Raised *before* a call that would break the claim's budget."""


@dataclass(frozen=True, slots=True)
class CallRecord:
    purpose: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_inr: Decimal
    latency_ms: int
    ok: bool
    error: str = ""


@dataclass
class ClaimBudget:
    max_calls: int
    max_tokens: int
    max_cost_inr: Decimal | None = None
    calls: list[CallRecord] = field(default_factory=list)

    @property
    def tokens_used(self) -> int:
        return sum(c.input_tokens + c.output_tokens for c in self.calls)

    @property
    def cost_inr(self) -> Decimal:
        return sum((c.cost_inr for c in self.calls), Decimal("0"))

    @property
    def latency_ms(self) -> int:
        return sum(c.latency_ms for c in self.calls)

    def check(self) -> None:
        if len(self.calls) >= self.max_calls:
            raise BudgetExceededError(f"LLM call cap reached ({self.max_calls} per claim)")
        if self.tokens_used >= self.max_tokens:
            raise BudgetExceededError(f"token cap reached ({self.max_tokens} per claim)")
        if self.max_cost_inr is not None and self.cost_inr >= self.max_cost_inr:
            raise BudgetExceededError(f"cost cap reached (Rs {self.max_cost_inr} per claim)")

    def record(self, purpose: str, response: LLMResponse, *, ok: bool, error: str = "") -> None:
        self.calls.append(
            CallRecord(
                purpose=purpose,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                cost_inr=response.cost_inr,
                latency_ms=response.latency_ms,
                ok=ok,
                error=error,
            )
        )
