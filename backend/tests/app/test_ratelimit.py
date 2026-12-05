from __future__ import annotations

import pytest
from fastapi import HTTPException

from claimpilot.app.ratelimit import RateLimiter


def test_sliding_window() -> None:
    now = [0.0]
    limiter = RateLimiter(2, 60, clock=lambda: now[0])
    limiter.hit("a")
    limiter.hit("a")
    limiter.hit("b")  # keys are counted separately
    with pytest.raises(HTTPException) as e:
        limiter.hit("a")
    assert e.value.status_code == 429 and e.value.headers == {"Retry-After": "60"}
    now[0] = 30.0
    with pytest.raises(HTTPException) as e:
        limiter.hit("a")
    assert e.value.headers == {"Retry-After": "30"}
    now[0] = 60.5  # the first two hits have left the window
    limiter.hit("a")
