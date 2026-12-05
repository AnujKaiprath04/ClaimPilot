from __future__ import annotations

from datetime import date

import pytest

from claimgen.builder import ClaimBuilder

AS_OF = date(2026, 11, 30)


@pytest.fixture
def builder() -> ClaimBuilder:
    return ClaimBuilder(seed=123, as_of=AS_OF)
