from __future__ import annotations

from claimpilot.app.openapi import main, spec


def test_committed_openapi_matches_the_app() -> None:
    """frontend/openapi.json (and the TypeScript types made from it) must be regenerated
    with `make client` whenever the API changes."""
    assert main(["--check"]) == 0


def test_operation_ids_are_readable() -> None:
    ids = {op["operationId"] for path in spec()["paths"].values() for op in path.values()}
    assert {"login", "submit_claim", "claim_events", "review_claim", "review_queue"} <= ids
