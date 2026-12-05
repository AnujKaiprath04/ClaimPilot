"""The API end to end against Postgres: real graph (answer-key LLM), inline worker."""

from __future__ import annotations

import dataclasses
import json
import time
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, Future
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from claimgen.dataset import load_claims
from claimpilot.app.main import build_context, create_app
from claimpilot.app.ratelimit import RateLimiter
from claimpilot.app.security import create_token, hash_password, verify_password
from claimpilot.app.seed import DEMO_USERS, seed_policies, seed_users
from claimpilot.config import Settings
from claimpilot.db.models import Claim, ClaimJob, JobStatus, User, UserRole
from claimpilot.db.session import session_scope
from claimpilot.domain import SyntheticClaim
from claimpilot.evaluation.pipeline import Oracle
from claimpilot.fraud.history_db import DbClaimHistory
from claimpilot.fraud.similarity import BillRecord
from claimpilot.graph.factory import build_services
from claimpilot.graph.pipeline import ClaimGraph
from claimpilot.graph.recorder import DbRecorder
from claimpilot.llm import FakeProvider, LLMClient
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever
from claimpilot.rag.wording import load_wording

pytestmark = pytest.mark.db
PASSWORD = "test-password"


class InlineExecutor(Executor):
    """Runs submitted work immediately, so a request returns after processing."""

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Future[Any]:
        f: Future[Any] = Future()
        f.set_result(fn(*args, **kwargs))
        return f


@pytest.fixture(scope="module")
def env(
    migrated_engine: Engine,
    db_url: str,
    digital_dataset: Path,
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[TestClient, Oracle, list[SyntheticClaim]]]:
    settings = Settings.model_validate(
        {
            "app_env": "test",
            "database_url": db_url,
            "cheap_model": "oracle:text",
            "reasoning_model": "oracle:vision",
            "document_store_dir": str(tmp_path_factory.mktemp("uploads")),
        }
    )

    def open_session():  # type: ignore[no-untyped-def]
        return session_scope(migrated_engine)

    oracle = Oracle()
    llm = LLMClient()
    llm.register(FakeProvider(name="oracle", responder=oracle))
    services = build_services(
        settings,
        llm=llm,
        retriever=Retriever.in_memory(load_wording(), default_embedder()),
        recorder=DbRecorder(open_session),
        fraud_history=DbClaimHistory(open_session),
    )
    ctx = build_context(
        settings, engine=migrated_engine, graph=ClaimGraph(services), executor=InlineExecutor()
    )
    with open_session() as s:
        seed_users(s, PASSWORD)
        seed_policies(s, digital_dataset)
        s.add(
            User(
                email="other@claimpilot.local",
                full_name="Other Claimant",
                role=UserRole.CLAIMANT,
                password_hash=hash_password(PASSWORD),
            )
        )
    with TestClient(create_app(context=ctx)) as client:
        yield client, oracle, load_claims(digital_dataset / "claims.jsonl")


def _login(client: TestClient, email: str) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def tokens(env: tuple[TestClient, Oracle, list[SyntheticClaim]]) -> dict[str, dict[str, str]]:
    client = env[0]
    return {role.value: _login(client, email) for email, _, role in DEMO_USERS} | {
        "other": _login(client, "other@claimpilot.local")
    }


def _files(claim: SyntheticClaim, data_dir: Path) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [
        ("files", (Path(r.file_path).name, (data_dir / r.file_path).read_bytes(), r.mime_type))
        for r in claim.rendered
    ]


def _submit(
    env: tuple[TestClient, Oracle, list[SyntheticClaim]],
    tokens: dict[str, Any],
    scenario: str,
    data_dir: Path,
) -> str:
    client, oracle, claims = env
    claim = next(c for c in claims if c.label.scenario == scenario)
    oracle.set(claim)
    r = client.post(
        "/api/claims",
        headers=tokens["claimant"],
        files=_files(claim, data_dir),
        data={"policy_number": claim.policy.policy_number, "member_id": claim.member_id},
    )
    assert r.status_code == 202, r.text
    return str(r.json()["claim_number"])


# ------------------------------------------------------------------ auth
def test_login_and_roles(env: Any, tokens: dict[str, Any]) -> None:
    client = env[0]
    assert (
        client.post(
            "/api/auth/login", json={"email": "admin@claimpilot.local", "password": "nope"}
        ).status_code
        == 401
    )
    me = client.get("/api/auth/me", headers=tokens["reviewer"]).json()
    assert me["role"] == "reviewer"
    assert client.get("/api/claims").status_code == 401
    assert client.get("/api/claims", headers={"Authorization": "Bearer junk"}).status_code == 401
    assert client.get("/api/claims", headers=tokens["claimant"]).status_code == 403
    assert client.get("/api/review-queue", headers=tokens["claimant"]).status_code == 403
    forged, _ = create_token(str(uuid.uuid4()), "admin", "wrong-secret", 5)
    assert (
        client.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    )


def test_passwords() -> None:
    h = hash_password("s3cret")
    assert verify_password("s3cret", h) and not verify_password("s3cret!", h)
    assert not verify_password("x", "plain-text")


def test_production_refuses_dev_secret() -> None:
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings.model_validate({"app_env": "production"})


# ------------------------------------------------------------------ claims
def test_submit_process_and_read(env: Any, tokens: dict[str, Any], digital_dataset: Path) -> None:
    client = env[0]
    number = _submit(env, tokens, "room_rent_excess", digital_dataset)
    d = client.get(f"/api/claims/{number}", headers=tokens["reviewer"]).json()
    assert d["status"] in ("partially_approved", "in_review")
    assert d["decision"]["decision"] == "partial" and d["decision"]["cited_clauses"]
    assert float(d["claimed_amount"]) > 0
    assert len(d["documents"]) == 3 and all(doc["document_type"] for doc in d["documents"])
    assert any(f["bbox"] for f in d["fields"])
    assert d["steps"][0]["node"] == "extract"
    assert d["fraud"]["score"] is not None and d["policy"]["findings"]

    mine = client.get(f"/api/my/claims/{number}", headers=tokens["claimant"]).json()
    assert set(mine) == {
        "claim_number",
        "status",
        "submitted_at",
        "claimed_amount",
        "payable_amount",
        "message",
        "documents",
    }
    assert "fraud" not in mine["message"].lower()
    assert client.get(f"/api/my/claims/{number}", headers=tokens["other"]).status_code == 404
    assert client.get(f"/api/claims/{number}", headers=tokens["claimant"]).status_code == 403

    doc_id = d["documents"][0]["id"]
    url = f"/api/claims/{number}/documents/{doc_id}"
    r = client.get(url, headers=tokens["claimant"])
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert client.get(url, headers=tokens["other"]).status_code == 404

    listed = client.get(
        "/api/claims", headers=tokens["admin"], params={"status": d["status"]}
    ).json()
    assert number in {c["claim_number"] for c in listed}


def test_upload_validation(env: Any, tokens: dict[str, Any], digital_dataset: Path) -> None:
    client, _, claims = env
    c = claims[0]
    form = {"policy_number": c.policy.policy_number, "member_id": c.member_id}
    pdf = (digital_dataset / c.rendered[0].file_path).read_bytes()
    cases = [
        ([("files", ("a.exe", b"MZ...", "application/octet-stream"))], 400, "only PDF"),
        ([("files", ("a.pdf", b"not a pdf", "application/pdf"))], 400, "not a valid PDF"),
        (
            [
                ("files", ("a.pdf", pdf, "application/pdf")),
                ("files", ("b.pdf", pdf, "application/pdf")),
            ],
            400,
            "twice",
        ),
    ]
    for files, code, text in cases:
        r = client.post("/api/claims", headers=tokens["claimant"], files=files, data=form)
        assert r.status_code == code and text in r.json()["detail"], r.text
    r = client.post(
        "/api/claims",
        headers=tokens["claimant"],
        files=[("files", ("a.pdf", pdf, "application/pdf"))],
        data={**form, "member_id": "NOPE-01"},
    )
    assert r.status_code == 404
    r = client.post(
        "/api/claims",
        headers=tokens["reviewer"],
        files=[("files", ("a.pdf", pdf, "application/pdf"))],
        data=form,
    )
    assert r.status_code == 403


def test_live_events(
    env: Any, tokens: dict[str, Any], digital_dataset: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("claimpilot.app.routers.claims.STREAM_LIMIT_SECONDS", 15)
    client = env[0]
    number = _submit(env, tokens, "clean", digital_dataset)
    detail = client.get(f"/api/claims/{number}", headers=tokens["admin"]).json()
    audit = client.get(f"/api/claims/{number}/audit", headers=tokens["admin"]).json()
    assert detail["status"] not in ("submitted", "processing"), (
        [(s["node"], s["status"], s["error"]) for s in detail["steps"]],
        audit["entries"],
    )
    events = []
    with client.stream("GET", f"/api/claims/{number}/events", headers=tokens["claimant"]) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    assert events[0]["kind"] == "step" and events[0]["step"]["node"] == "extract"
    assert events[-1]["kind"] == "status" and events[-1]["final"]
    assert {e["step"]["node"] for e in events if e["kind"] == "step"} >= {
        "extract",
        "policy",
        "fraud",
        "decide",
        "explain",
    }
    assert client.get(f"/api/claims/{number}/events", headers=tokens["other"]).status_code == 404


# ------------------------------------------------------------------ review
def test_review_flow(env: Any, tokens: dict[str, Any], digital_dataset: Path) -> None:
    client = env[0]
    number = _submit(env, tokens, "ped_waiting", digital_dataset)
    queue = client.get("/api/review-queue", headers=tokens["reviewer"]).json()
    item = next(q for q in queue if q["claim_number"] == number)
    assert item["route_reasons"] and item["sla_due_at"] and not item["sla_breached"]
    d = client.get(f"/api/claims/{number}", headers=tokens["reviewer"]).json()
    assert d["awaiting_review"] and d["status"] == "in_review"

    bad = client.post(
        f"/api/claims/{number}/review",
        headers=tokens["reviewer"],
        json={"action": "override", "decision": "approve", "payable_amount": "10"},
    )
    assert bad.status_code == 422
    too_much = client.post(
        f"/api/claims/{number}/review",
        headers=tokens["reviewer"],
        json={
            "action": "override",
            "decision": "partial",
            "payable_amount": "99999999",
            "reason_code": "copay",
            "note": "x",
        },
    )
    assert too_much.status_code == 409
    ok = client.post(
        f"/api/claims/{number}/review", headers=tokens["reviewer"], json={"action": "accept"}
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["status"] == "rejected" and not body["awaiting_review"]
    assert body["reviews"][0]["action"] == "reject" and not body["reviews"][0]["is_override"]
    again = client.post(
        f"/api/claims/{number}/review", headers=tokens["reviewer"], json={"action": "accept"}
    )
    assert again.status_code == 409

    mine = client.get(f"/api/my/claims/{number}", headers=tokens["claimant"]).json()
    assert mine["status"] == "rejected" and mine["payable_amount"] == "0.00"

    audit = client.get(f"/api/claims/{number}/audit", headers=tokens["admin"]).json()
    assert [e["event_type"] for e in audit["entries"]] == [
        "claim.submitted",
        "claim.decided",
        "claim.finalized",
    ]
    assert audit["chain_intact"]


def test_ops_summary(env: Any, tokens: dict[str, Any]) -> None:
    s = env[0].get("/api/ops/summary", headers=tokens["admin"]).json()
    assert s["claims"] >= 3 and s["by_route"] and s["avg_llm_calls"] > 0
    assert env[0].get("/api/health").json() == {"status": "ok"}


def test_db_duplicate_history(migrated_engine: Engine, env: Any) -> None:
    claims: list[SyntheticClaim] = env[2]
    history = DbClaimHistory(lambda: session_scope(migrated_engine))
    c = claims[0]
    rec = BillRecord.of(f"T-{uuid.uuid4().hex[:8]}", "M-X", c.documents.hospital_bill)
    history.add(rec)
    history.add(rec)  # idempotent
    twin = BillRecord.of(f"T-{uuid.uuid4().hex[:8]}", "M-Y", c.documents.hospital_bill)
    hits = history.similar(twin, 3)
    assert any(
        h.claim_id == rec.claim_id and h.line_overlap == 1.0 and h.different_member for h in hits
    )


def test_only_the_policy_holder_can_claim(
    env: Any, tokens: dict[str, Any], digital_dataset: Path
) -> None:
    client, _, claims = env
    claim = claims[0]
    other = _login(client, "other@claimpilot.local")
    r = client.post(
        "/api/claims",
        headers=other,
        files=_files(claim, digital_dataset),
        data={"policy_number": claim.policy.policy_number, "member_id": claim.member_id},
    )
    assert r.status_code == 404  # same answer as a policy that does not exist


def test_login_is_rate_limited(env: Any) -> None:
    client = env[0]
    ctx = client.app.state.ctx
    saved, ctx.login_limiter = ctx.login_limiter, RateLimiter(3, 60)
    try:
        body = {"email": "reviewer@claimpilot.local", "password": "wrong-password"}
        codes = [client.post("/api/auth/login", json=body).status_code for _ in range(4)]
        assert codes == [401, 401, 401, 429]
    finally:
        ctx.login_limiter = saved


def _retry_now(engine: Engine, number: str) -> None:
    """Skip the backoff wait: make the claim's queued job ready now."""
    with session_scope(engine) as s:
        claim = s.scalars(select(Claim).where(Claim.claim_number == number)).one()
        job = s.scalars(select(ClaimJob).where(ClaimJob.claim_id == claim.id)).one()
        job.run_after = datetime.now(UTC) - timedelta(seconds=1)


def _job(engine: Engine, number: str) -> ClaimJob:
    with session_scope(engine) as s:
        claim = s.scalars(select(Claim).where(Claim.claim_number == number)).one()
        job = s.scalars(select(ClaimJob).where(ClaimJob.claim_id == claim.id)).one()
        s.expunge(job)
        return job


def test_processing_failure_is_retried_then_ends_the_stream(
    env: Any,
    tokens: dict[str, Any],
    digital_dataset: Path,
    migrated_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = env[0]
    ctx = client.app.state.ctx

    def broken(*args: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(ctx.graph, "start", broken)
    number = _submit(env, tokens, "clean", digital_dataset)
    job = _job(migrated_engine, number)
    assert (job.status, job.attempts) == (JobStatus.QUEUED, 1), "first failure waits to retry"
    assert job.run_after > datetime.now(UTC) and "disk full" in (job.last_error or "")
    for _ in range(2):
        _retry_now(migrated_engine, number)
        ctx.worker.drain()
    job = _job(migrated_engine, number)
    assert (job.status, job.attempts) == (JobStatus.FAILED, 3)

    with client.stream("GET", f"/api/claims/{number}/events", headers=tokens["claimant"]) as r:
        events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    assert events[-1]["final"] and events[-1]["error"] == "processing failed"
    audit = client.get(f"/api/claims/{number}/audit", headers=tokens["admin"]).json()
    assert audit["entries"][-1]["event_type"] == "claim.processing_failed"
    assert audit["entries"][-1]["payload"]["attempts"] == 3


def test_a_retry_starts_clean(
    env: Any,
    tokens: dict[str, Any],
    digital_dataset: Path,
    migrated_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A claim that fails half-way is re-run from scratch: same result, no duplicate rows."""
    client = env[0]
    ctx = client.app.state.ctx
    real_start = ctx.graph.start
    calls = {"n": 0}

    def flaky(data: Any) -> Any:
        calls["n"] += 1
        state = real_start(data)  # runs fully (fields written), then "crashes"
        if calls["n"] == 1:
            raise ConnectionError("worker lost the database")
        return state

    monkeypatch.setattr(ctx.graph, "start", flaky)
    number = _submit(env, tokens, "clean", digital_dataset)
    assert _job(migrated_engine, number).status == JobStatus.QUEUED
    _retry_now(migrated_engine, number)
    ctx.worker.drain()
    assert _job(migrated_engine, number).status == JobStatus.DONE
    detail = client.get(f"/api/claims/{number}", headers=tokens["reviewer"]).json()
    paths = [(f["document_id"], f["path"]) for f in detail["fields"]]
    assert paths and len(paths) == len(set(paths)), "fields from the failed attempt were removed"
    assert detail["status"] in {"approved", "partially_approved", "in_review", "rejected"}


def test_preview_and_evals(env: Any, tokens: dict[str, Any], digital_dataset: Path) -> None:
    client = env[0]
    number = _submit(env, tokens, "clean", digital_dataset)
    d = client.get(f"/api/claims/{number}", headers=tokens["reviewer"]).json()
    doc = d["documents"][0]["id"]
    r = client.get(f"/api/claims/{number}/documents/{doc}/preview", headers=tokens["reviewer"])
    assert r.status_code == 200 and r.content[:8] == b"\x89PNG\r\n\x1a\n"
    pages = d["documents"][0]["page_count"]
    url = f"/api/claims/{number}/documents/{doc}/preview?page={pages}"
    assert client.get(url, headers=tokens["reviewer"]).status_code == 404
    reports = client.get("/api/evals", headers=tokens["admin"]).json()
    kinds = {rep["kind"] for rep in reports}
    assert {"pipeline", "fraud"} <= kinds
    assert all(rep["markdown"] for rep in reports if rep["kind"] == "pipeline")
    assert client.get("/api/evals", headers=tokens["claimant"]).status_code == 403
    assert not any(rep["name"].startswith("gate-") for rep in reports)
    gates = client.get("/api/evals/gates", headers=tokens["admin"]).json()
    assert [g["profile"] for g in gates] == ["offline"] and gates[0]["passed"] is True
    assert client.get("/api/evals/gates", headers=tokens["claimant"]).status_code == 403


def test_in_process_workers_pick_up_claims_without_a_kick(
    env: Any, tokens: dict[str, Any], digital_dataset: Path, migrated_engine: Engine
) -> None:
    """`make demo` injects its own context and asks for in-process workers. With no
    executor to drain the queue on upload, only those workers can process the claim."""
    ctx = dataclasses.replace(env[0].app.state.ctx, executor=None)
    with TestClient(create_app(context=ctx, workers=1)) as client:
        number = _submit((client, env[1], env[2]), tokens, "clean", digital_dataset)
        deadline = time.monotonic() + 60
        while _job(migrated_engine, number).status != JobStatus.DONE:
            assert time.monotonic() < deadline, "no worker took the queued claim"
            time.sleep(0.2)
