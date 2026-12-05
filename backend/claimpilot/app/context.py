"""Application context and request dependencies (settings, DB session, current user)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Executor
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from claimpilot.app.jobs import Worker
from claimpilot.app.ratelimit import RateLimiter
from claimpilot.app.security import decode_token
from claimpilot.app.storage import DocumentStore
from claimpilot.config import Settings
from claimpilot.db.models import User, UserRole
from claimpilot.db.session import session_scope
from claimpilot.graph.pipeline import ClaimGraph


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    graph: ClaimGraph
    store: DocumentStore
    executor: Executor | None
    """Runs a queue pass right after an upload (tests; lower latency). None in AWS,
    where separate worker processes poll the queue."""
    worker: Worker | None = None
    login_limiter: RateLimiter | None = None
    upload_limiter: RateLimiter | None = None

    def session(self) -> AbstractContextManager[Session]:
        return session_scope(self.engine)

    def kick(self) -> None:
        """Ask for queued jobs to be processed now (if this process runs workers)."""
        if self.executor is not None and self.worker is not None:
            self.executor.submit(self.worker.drain)


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def get_session(ctx: Ctx) -> Iterator[Session]:
    with ctx.session() as s:
        yield s


DbSession = Annotated[Session, Depends(get_session)]

_bearer = HTTPBearer(auto_error=False)


def current_user(
    ctx: Ctx,
    session: DbSession,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "not signed in", headers={"WWW-Authenticate": "Bearer"}
    )
    if creds is None:
        raise unauthorized
    try:
        claims = decode_token(creds.credentials, ctx.settings.jwt_secret.get_secret_value())
    except jwt.InvalidTokenError as e:
        raise unauthorized from e
    user = session.get(User, _uuid(claims["sub"]))
    if user is None or not user.is_active:
        raise unauthorized
    return user


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


CurrentUser = Annotated[User, Depends(current_user)]


def require(*roles: UserRole) -> Callable[[User], User]:
    def check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "your role cannot do this")
        return user

    return check


Staff = Annotated[User, Depends(require(UserRole.REVIEWER, UserRole.ADMIN))]
Claimant = Annotated[User, Depends(require(UserRole.CLAIMANT, UserRole.ADMIN))]
STAFF_ROLES = (UserRole.REVIEWER, UserRole.ADMIN)
