"""Token prices, used to report cost per claim in rupees.

USD per million tokens (input, output). Anthropic prices are first-party API
list prices; Groq Llama 3.3 70B uses its last published on-demand price.
Unknown models cost 0 and are flagged in reports rather than guessed.
"""

from __future__ import annotations

from decimal import Decimal

PRICES_USD_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    "anthropic:claude-opus-5-5": (Decimal("4.00"), Decimal("20.00")),
    "anthropic:claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00")),
    "anthropic:claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "groq:llama-3.3-70b-versatile": (Decimal("0.59"), Decimal("0.79")),
    "groq:openai/gpt-oss-120b": (Decimal("0.33"), Decimal("0.71")),
    "groq:openai/gpt-oss-20b": (Decimal("0.17"), Decimal("0.36")),
}
MILLION = Decimal(1_000_000)


def is_priced(model_spec: str) -> bool:
    return model_spec in PRICES_USD_PER_MTOK


def cost_inr(
    model_spec: str, input_tokens: int, output_tokens: int, usd_to_inr: Decimal
) -> Decimal:
    price_in, price_out = PRICES_USD_PER_MTOK.get(model_spec, (Decimal(0), Decimal(0)))
    usd = (price_in * input_tokens + price_out * output_tokens) / MILLION
    return (usd * usd_to_inr).quantize(Decimal("0.0001"))
