from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select

from claimpilot.app.context import Ctx, CurrentUser, DbSession
from claimpilot.app.schemas import ErrorOut, LoginRequest, TokenResponse, UserOut
from claimpilot.app.security import create_token, verify_password
from claimpilot.db.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", responses={429: {"model": ErrorOut}})
def login(body: LoginRequest, request: Request, ctx: Ctx, session: DbSession) -> TokenResponse:
    if ctx.login_limiter is not None:
        # Per account (password guessing) and per client address (spraying many accounts).
        ctx.login_limiter.hit(f"email:{body.email.strip().lower()}")
        ctx.login_limiter.hit(f"ip:{request.client.host if request.client else '?'}")
    user = session.scalars(
        select(User).where(func.lower(User.email) == body.email.strip().lower())
    ).one_or_none()
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong email or password")
    token, expires = create_token(
        str(user.id),
        user.role.value,
        ctx.settings.jwt_secret.get_secret_value(),
        ctx.settings.jwt_expiry_minutes,
    )
    return TokenResponse(access_token=token, expires_at=expires, user=UserOut.model_validate(user))


@router.get("/me")
def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
