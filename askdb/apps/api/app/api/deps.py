"""Route dependencies: sessions, the current user, CSRF and role checks."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.auth.cookies import ACCESS_COOKIE, read_access_token, read_csrf_cookie
from app.auth.rate_limit import FixedWindowRateLimiter, client_ip
from app.auth.service import AuthService, RequestFingerprint
from app.auth.tokens import constant_time_equals, decode_access_token
from app.core.config import Industry, Settings, get_settings
from app.core.context import RequestContext
from app.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    CsrfError,
    DependencyUnavailableError,
    RateLimitedError,
    ValidationError,
)
from app.db.session import DatabaseRegistry
from app.models.enums import Role
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.rag.feature import require_rag_mutations
from app.semantic.service import SemanticService
from app.services.security.region_scope import (
    RegionScope,
    RegionScopedConnection,
    load_region_scope,
)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def _bypass_user(session: AsyncSession) -> User:
    """TEMPORARY: pick the first active admin (else any active user) when AUTH_BYPASS=true."""
    admin = await session.scalar(
        select(User)
        .where(User.is_active.is_(True), User.role == Role.ADMIN)
        .order_by(User.created_at.asc())
        .limit(1)
    )
    if admin is not None:
        return admin
    any_user = await session.scalar(
        select(User).where(User.is_active.is_(True)).order_by(User.created_at.asc()).limit(1)
    )
    if any_user is None:
        raise AuthenticationError(
            "AUTH_BYPASS is on but no active user exists. Run scripts/create_admin.py first."
        )
    return any_user


def get_app_settings(request: Request) -> Settings:
    """Per-app Settings (supports create_app(custom) in tests and ASGI transports)."""
    state_settings: Settings | None = getattr(request.app.state, "settings", None)
    return state_settings or get_settings()


def get_registry(request: Request) -> DatabaseRegistry:
    registry: DatabaseRegistry | None = getattr(request.app.state, "databases", None)
    if registry is None:
        raise DependencyUnavailableError("The database registry is not initialised.")
    return registry


def get_semantic_service(request: Request) -> SemanticService:
    service: SemanticService | None = getattr(request.app.state, "semantic_service", None)
    if service is None:
        raise DependencyUnavailableError("The semantic service is not initialised.")
    return service


def get_login_limiter(request: Request) -> FixedWindowRateLimiter:
    limiter: FixedWindowRateLimiter | None = getattr(request.app.state, "login_limiter", None)
    if limiter is None:
        raise DependencyUnavailableError("The rate limiter is not initialised.")
    return limiter


async def get_app_session(
    registry: Annotated[DatabaseRegistry, Depends(get_registry)],
) -> AsyncIterator[AsyncSession]:
    async with registry.app_session() as session:
        yield session


def get_request_context(request: Request) -> RequestContext:
    context: RequestContext | None = getattr(request.state, "context", None)
    if context is None:
        raise DependencyUnavailableError("The request context middleware did not run.")
    return context


def get_fingerprint(request: Request) -> RequestFingerprint:
    return RequestFingerprint(
        request_id=get_request_context(request).request_id,
        ip_address=client_ip(
            None,
            request.client.host if request.client else None,
        ),
        user_agent=request.headers.get("user-agent"),
    )


def get_auth_service(
    session: Annotated[AsyncSession, Depends(get_app_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    limiter: Annotated[FixedWindowRateLimiter, Depends(get_login_limiter)],
) -> AuthService:
    return AuthService(session=session, settings=settings, login_limiter=limiter)


async def verify_csrf(
    request: Request, settings: Annotated[Settings, Depends(get_app_settings)]
) -> None:
    """Double-submit CSRF check for cookie-authenticated mutations.

    Skipped for safe methods and for bearer-token callers, which are not subject to
    ambient cookie authority and therefore cannot be CSRF'd.
    """
    if settings.auth_bypass and not settings.is_production:
        return

    if request.method in SAFE_METHODS:
        return

    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer ") and not request.cookies.get(ACCESS_COOKIE):
        return

    cookie_token = read_csrf_cookie(request)
    header_token = request.headers.get(settings.csrf_header_name)
    if not cookie_token or not header_token:
        raise CsrfError("Missing CSRF token.")
    if not constant_time_equals(cookie_token, header_token):
        raise CsrfError("CSRF token mismatch.")


async def get_current_user(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
    session: Annotated[AsyncSession, Depends(get_app_session)],
    context: Annotated[RequestContext, Depends(get_request_context)],
) -> User:
    # TEMPORARY local testing: skip JWT and impersonate the first admin.
    if settings.auth_bypass and not settings.is_production:
        user = await _bypass_user(session)
        context.user_id = user.id
        context.role = user.role
        context.email = user.email
        return user

    token = read_access_token(request)
    if not token:
        raise AuthenticationError

    claims = decode_access_token(settings, token)

    user = await session.get(User, claims.user_id)
    if user is None or not user.is_active:
        # The token is valid but the account no longer is. Treated as unauthenticated so
        # the client clears its session rather than retrying.
        raise AuthenticationError("This account is no longer active.")

    # sid is the refresh family, not the JWT id. A live successor keeps rotated
    # sessions usable, while logout/password reset/reuse revocation ends access now.
    live_session = await session.scalar(
        select(RefreshToken.id).where(
            RefreshToken.family_id == claims.session_id,
            RefreshToken.user_id == user.id,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.rotated_at.is_(None),
            RefreshToken.expires_at > datetime.now(UTC),
        ).limit(1)
    )
    if live_session is None:
        raise AuthenticationError("This session has ended. Sign in again.")

    decision = await request.app.state.api_limiter.check(f"user:{user.id}")
    if not decision.allowed:
        raise RateLimitedError(decision.retry_after_seconds)
    request.state.session_id = claims.session_id

    context.user_id = user.id
    context.role = user.role
    context.email = user.email
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_role(
    minimum: Role,
) -> Callable[[User], Coroutine[Any, Any, User]]:
    """Dependency factory enforcing a role: ``admin`` can do everything a ``user`` can."""

    async def _check(user: CurrentUser) -> User:
        if not user.role.at_least(minimum):
            raise AuthorizationError(
                "Administrator access is required."
                if minimum is Role.ADMIN
                else "You do not have access to this action."
            )
        return user

    return _check


RequireUser = Annotated[User, Depends(require_role(Role.USER))]
RequireAdmin = Annotated[User, Depends(require_role(Role.ADMIN))]
AppSession = Annotated[AsyncSession, Depends(get_app_session)]


async def require_rag_mutations_enabled(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> None:
    """Block document upload/reindex/delete when ASK_ME_RAG_ENABLED is false."""
    require_rag_mutations(settings)


RequireRagMutations = Annotated[None, Depends(require_rag_mutations_enabled)]


def resolve_industry(
    request: Request,
    user: CurrentUser,
    context: Annotated[RequestContext, Depends(get_request_context)],
) -> Industry:
    """Determine which analytics industry this request targets.

    Precedence: explicit ``industry`` query parameter, then the ``X-Industry`` header,
    then the user's saved default.
    """
    raw = request.query_params.get("industry") or request.headers.get("x-industry")
    if raw:
        try:
            industry = Industry(raw.strip().lower())
        except ValueError as exc:
            valid = ", ".join(member.value for member in Industry)
            raise ValidationError(f"Unknown industry '{raw}'. Expected one of: {valid}.") from exc
    else:
        industry = user.default_industry

    context.industry = industry
    return industry


ActiveIndustry = Annotated[Industry, Depends(resolve_industry)]


async def get_region_scope(
    user: CurrentUser,
    session: Annotated[AsyncSession, Depends(get_app_session)],
) -> RegionScope:
    return await load_region_scope(session, user)


RegionScopeDep = Annotated[RegionScope, Depends(get_region_scope)]


async def get_scoped_analytics(
    industry: ActiveIndustry,
    registry: Annotated[DatabaseRegistry, Depends(get_registry)],
    scope: RegionScopeDep,
) -> AsyncIterator[AsyncConnection]:
    async with registry.analytics_connection(industry) as connection:
        yield RegionScopedConnection(connection, industry, scope)  # type: ignore[misc]


async def get_optional_scoped_analytics(
    industry: ActiveIndustry,
    registry: Annotated[DatabaseRegistry, Depends(get_registry)],
    scope: RegionScopeDep,
) -> AsyncIterator[AsyncConnection | None]:
    # Only a failure to open the connection falls back to None. Errors raised by the
    # endpoint (quota, validation, ...) are thrown back in at the yield and must pass
    # through untouched: catching them and yielding again turns them into a 500.
    try:
        manager = registry.analytics_connection(industry)
        connection = await manager.__aenter__()
    except Exception:
        logging.getLogger(__name__).warning(
            "Analytics SQL connection unavailable; "
            "continuing without SQL for document-only routes.",
            exc_info=True,
        )
        yield None
        return
    try:
        yield RegionScopedConnection(connection, industry, scope)  # type: ignore[misc]
    except BaseException as exc:
        if not await manager.__aexit__(type(exc), exc, exc.__traceback__):
            raise
    else:
        await manager.__aexit__(None, None, None)
