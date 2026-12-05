"""Checkpoint serialisation with an explicit allowlist.

LangGraph stores graph state with msgpack and, by default, will rebuild any
Python class named in a checkpoint. Paused claims live in the database, so we
only allow the classes the claim state is made of: they are found by walking
the state's type annotations, and anything else is refused.
"""

from __future__ import annotations

import enum
import types
import typing
from collections.abc import Iterable
from typing import Any, get_args, get_origin, get_type_hints

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from pydantic import BaseModel

from claimpilot.graph.state import ClaimState


def _walk(tp: Any, seen: set[type]) -> None:
    origin = get_origin(tp)
    if origin is typing.Annotated:
        _walk(get_args(tp)[0], seen)
        return
    if origin is not None or isinstance(tp, types.UnionType):
        for arg in get_args(tp):
            _walk(arg, seen)
        return
    if not isinstance(tp, type) or tp in seen:
        return
    if issubclass(tp, BaseModel):
        seen.add(tp)
        for f in tp.model_fields.values():
            _walk(f.annotation, seen)
    elif issubclass(tp, enum.Enum):
        seen.add(tp)


def state_types(roots: Iterable[Any] = (ClaimState,)) -> set[type]:
    seen: set[type] = set()
    for root in roots:
        hints = get_type_hints(root, include_extras=True)
        for tp in hints.values():
            _walk(tp, seen)
    return seen


def serializer() -> JsonPlusSerializer:
    allowed = [(t.__module__, t.__name__) for t in state_types()]
    return JsonPlusSerializer(allowed_msgpack_modules=allowed)
