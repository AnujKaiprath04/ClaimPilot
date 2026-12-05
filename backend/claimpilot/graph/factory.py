"""Build the claim graph from settings: agents, router, budgets, checkpointer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from psycopg.rows import dict_row

from claimpilot.agents.decision.agent import DecisionAgent
from claimpilot.agents.extract.agent import ExtractionAgent
from claimpilot.agents.policy.agent import PolicyAgent
from claimpilot.config import Settings
from claimpilot.fraud.agent import FraudAgent
from claimpilot.fraud.model import DEFAULT_MODEL_DIR, FraudModel
from claimpilot.fraud.similarity import ClaimHistory
from claimpilot.graph.pipeline import ClaimGraph, Limits, Services, StepRecorder
from claimpilot.graph.router import RouterConfig
from claimpilot.graph.serde import serializer
from claimpilot.llm import LLMClient, build_client
from claimpilot.rag.embed import default_embedder
from claimpilot.rag.retriever import Retriever
from claimpilot.rag.wording import load_wording

CHECKPOINT_SCHEMA = "langgraph"
"""Checkpoint tables live in their own schema, apart from the Alembic-managed ones."""


def postgres_checkpointer(database_url: str) -> BaseCheckpointSaver[Any]:
    from langgraph.checkpoint.postgres import PostgresSaver  # noqa: PLC0415

    url = database_url.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(f"CREATE SCHEMA IF NOT EXISTS {CHECKPOINT_SCHEMA}")
    conn = psycopg.Connection.connect(
        url,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={CHECKPOINT_SCHEMA}",
    )
    saver = PostgresSaver(conn, serde=serializer())
    saver.setup()
    return saver


def make_checkpointer(settings: Settings) -> BaseCheckpointSaver[Any]:
    if settings.checkpoint_backend == "postgres":
        return postgres_checkpointer(settings.database_url)
    return InMemorySaver(serde=serializer())


def build_services(
    settings: Settings,
    *,
    llm: LLMClient | None = None,
    retriever: Retriever | None = None,
    fraud_model_dir: Path = DEFAULT_MODEL_DIR,
    recorder: StepRecorder | None = None,
    fraud_history: ClaimHistory | None = None,
) -> Services:
    llm = llm or build_client(settings)
    retriever = retriever or Retriever.in_memory(load_wording(), default_embedder())
    fraud = None
    if (fraud_model_dir / "meta.json").is_file():
        fraud = FraudAgent(FraudModel.load(fraud_model_dir))
        if fraud_history is not None:
            fraud.history = fraud_history
    return Services(
        extractor=ExtractionAgent.from_settings(settings, llm),
        policy_agent=PolicyAgent.from_settings(settings, llm, retriever),
        fraud_agent=fraud,
        decision_agent=DecisionAgent(llm=llm, model=settings.cheap_model),
        router=RouterConfig.from_settings(settings),
        limits=Limits.from_settings(settings),
        recorder=recorder,
    )


def build_graph(settings: Settings, **kwargs: Any) -> ClaimGraph:
    return ClaimGraph(build_services(settings, **kwargs), make_checkpointer(settings))
