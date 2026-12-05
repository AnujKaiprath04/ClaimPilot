"""Call an LLM and parse its output into a Pydantic model, with bounded retries.

On a validation failure the model is shown its own output and the exact
errors, and asked to fix them. After `max_retries` re-asks the call gives up
and the caller escalates to human review. No unvalidated output escapes.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

from claimpilot.guardrails.budget import BudgetExceededError, ClaimBudget
from claimpilot.llm.base import LLMClient, LLMError, LLMRequest, Message

T = TypeVar("T", bound=BaseModel)
MAX_ERRORS_SHOWN = 8


@dataclass
class StructuredResult(Generic[T]):
    value: T | None
    attempts: int
    errors: list[str] = field(default_factory=list)
    escalation_reason: str = ""

    @property
    def ok(self) -> bool:
        return self.value is not None


def format_errors(exc: ValidationError | json.JSONDecodeError) -> list[str]:
    if isinstance(exc, json.JSONDecodeError):
        return [f"invalid JSON: {exc.msg} at position {exc.pos}"]
    out = []
    for err in exc.errors()[:MAX_ERRORS_SHOWN]:
        loc = ".".join(str(p) for p in err["loc"]) or "<root>"
        out.append(f"{loc}: {err['msg']}")
    return out


def _parse(text: str, model: type[T], post: Callable[[T], object] | None) -> T:
    value = model.model_validate_json(text)
    if post is not None:
        post(value)
    return value


def complete_structured(
    llm: LLMClient,
    request: LLMRequest,
    model_spec: str,
    output_model: type[T],
    budget: ClaimBudget,
    *,
    max_retries: int = 2,
    post_validate: Callable[[T], object] | None = None,
    redact: Callable[[str], str] | None = None,
) -> StructuredResult[T]:
    """`post_validate` runs extra checks on the parsed value (raise ValueError or
    ValidationError to trigger a retry). `redact` is applied to every error text
    before it is shown to the model, so validation messages cannot leak PII."""
    messages = list(request.messages)
    errors: list[str] = []
    for attempt in range(1, max_retries + 2):
        try:
            budget.check()
        except BudgetExceededError as e:
            return StructuredResult(None, attempt - 1, errors, escalation_reason=str(e))
        req = LLMRequest(
            system=request.system,
            messages=tuple(messages),
            json_schema=request.json_schema,
            schema_name=request.schema_name,
            max_tokens=request.max_tokens,
            purpose=request.purpose,
        )
        try:
            response = llm.complete(req, model_spec)
        except LLMError as e:
            errors.append(f"attempt {attempt}: {e}")
            return StructuredResult(None, attempt, errors, escalation_reason=f"LLM error: {e}")
        try:
            value = _parse(response.text, output_model, post_validate)
        except (ValidationError, json.JSONDecodeError, ValueError) as e:
            problems = (
                format_errors(e)
                if isinstance(e, ValidationError | json.JSONDecodeError)
                else [str(e)]
            )
            if redact is not None:
                problems = [redact(p) for p in problems]
            budget.record(request.purpose, response, ok=False, error="; ".join(problems))
            errors.append(f"attempt {attempt}: " + "; ".join(problems))
            messages += [
                Message.assistant(response.text),
                Message.user(
                    "That output failed validation:\n- "
                    + "\n- ".join(problems)
                    + "\nReturn the complete corrected JSON object. Re-read the document; "
                    "do not invent values to make the numbers add up."
                ),
            ]
            continue
        budget.record(request.purpose, response, ok=True)
        return StructuredResult(value, attempt, errors)
    return StructuredResult(
        None,
        max_retries + 1,
        errors,
        escalation_reason=f"output still invalid after {max_retries} retries",
    )
