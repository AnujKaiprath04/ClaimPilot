import pytest

from claimpilot.config import Settings


@pytest.mark.parametrize("value", ["", "unset"])
def test_blank_or_placeholder_llm_key_means_not_set(value: str) -> None:
    s = Settings.model_validate({"anthropic_api_key": value, "groq_api_key": value})
    assert s.anthropic_api_key is None
    assert s.groq_api_key is None


def test_real_llm_key_is_kept_secret() -> None:
    s = Settings.model_validate({"anthropic_api_key": "sk-test-not-real"})
    assert s.anthropic_api_key is not None
    assert s.anthropic_api_key.get_secret_value() == "sk-test-not-real"
    assert "sk-test" not in repr(s)
