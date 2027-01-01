"""Authentication and session management routes (/api/v1/auth)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Query, Response
from fastapi.responses import RedirectResponse

from football_analytics.api.dependencies import (
    DbSessionDep,
    RuntimeDep,
    SessionCookieDep,
)
from football_analytics.api.schemas import (
    AuthSessionResponse,
    ErrorResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    UsernameAvailabilityResponse,
)
from football_analytics.api.serializers import build_auth_session_response
from football_analytics.users import (
    GOOGLE_STATE_COOKIE_NAME,
    AuthError,
    DuplicateEmailError,
    DuplicateUsernameError,
    GoogleAuthDisabledError,
    InvalidCredentialsError,
    InvalidUsernameError,
    authenticate_email_user,
    build_google_authorize_url,
    check_username_availability,
    create_oauth_state_token,
    create_user_session,
    exchange_google_code_and_upsert_user,
    get_frontend_url,
    is_google_auth_enabled,
    register_email_user,
    revoke_user_session,
    verify_oauth_state_token,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])


@router.get(
    "/username-available",
    response_model=UsernameAvailabilityResponse,
    summary="Validate username format and check database availability",
    response_description=(
        "Whether the candidate username matches the regex and is available."
    ),
)
def check_username_available(
    username: Annotated[
        str,
        Query(
            min_length=1,
            max_length=64,
            description="Candidate username to validate and check in the database.",
        ),
    ],
    session: DbSessionDep,
) -> UsernameAvailabilityResponse:
    """Check whether a username matches the required regex and is available."""
    valid, available, normalized, reason = check_username_availability(
        session,
        username,
    )
    return UsernameAvailabilityResponse(
        username=normalized,
        valid=valid,
        available=available,
        reason=reason,
    )


@router.post(
    "/register",
    response_model=AuthSessionResponse,
    summary="Register a new user account with username, email, and password",
    response_description=(
        "Authenticated user profile, usage limits, and session cookie."
    ),
    responses={
        400: {
            "model": ErrorResponse,
            "description": "Invalid username, email, name, or password.",
        },
        409: {
            "model": ErrorResponse,
            "description": "Username or email address already registered.",
        },
        429: {"model": ErrorResponse, "description": "Auth rate limit exceeded."},
    },
)
def register_user(
    request: RegisterRequest,
    response: Response,
    session: DbSessionDep,
    runtime: RuntimeDep,
) -> AuthSessionResponse:
    """Create a new email/password account and start an HttpOnly cookie session."""
    runtime.enforce_rate_limit(runtime.auth_limiter, "authentication")
    try:
        user = register_email_user(
            session,
            username=request.username,
            email=request.email,
            name=request.name,
            password=request.password,
        )
        raw_token, _ = create_user_session(
            session,
            user,
            secret_key=runtime.auth_secret_key,
        )
        session.commit()
    except (DuplicateEmailError, DuplicateUsernameError) as err:
        session.rollback()
        raise HTTPException(status_code=409, detail=str(err)) from err
    except (InvalidUsernameError, AuthError) as err:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(err)) from err

    runtime.set_session_cookie(response, raw_token)
    return build_auth_session_response(session, runtime, user)


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    summary="Log in with email and password",
    response_description=(
        "Authenticated user profile, subscription state, and session cookie."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Invalid email or password."},
        429: {"model": ErrorResponse, "description": "Auth rate limit exceeded."},
    },
)
def login_user(
    request: LoginRequest,
    response: Response,
    session: DbSessionDep,
    runtime: RuntimeDep,
) -> AuthSessionResponse:
    """Authenticate an email/password account and issue an HttpOnly session cookie."""
    runtime.enforce_rate_limit(runtime.auth_limiter, "authentication")
    try:
        user = authenticate_email_user(
            session,
            email=request.email,
            password=request.password,
        )
        raw_token, _ = create_user_session(
            session,
            user,
            secret_key=runtime.auth_secret_key,
        )
        session.commit()
    except InvalidCredentialsError as err:
        session.rollback()
        raise HTTPException(status_code=401, detail=str(err)) from err

    runtime.set_session_cookie(response, raw_token)
    return build_auth_session_response(session, runtime, user)


@router.post(
    "/logout",
    response_model=LogoutResponse,
    summary="Log out and revoke the active session",
    response_description=(
        "Confirmation that the session cookie was revoked and cleared."
    ),
)
def logout_user(
    response: Response,
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> LogoutResponse:
    """Revoke the current server-side session token and clear the cookie."""
    if revoke_user_session(session, fq_session, secret_key=runtime.auth_secret_key):
        session.commit()
    runtime.clear_session_cookie(response)
    return LogoutResponse()


@router.get(
    "/me",
    response_model=AuthSessionResponse,
    summary="Get the current authenticated user, quota usage, and auth config",
    response_description=(
        "Current session state, subscription status, daily usage, and feature flags."
    ),
)
def get_auth_me(
    session: DbSessionDep,
    runtime: RuntimeDep,
    fq_session: SessionCookieDep = None,
) -> AuthSessionResponse:
    """Inspect the active session, Pro access state, usage, and OAuth flag."""
    user = runtime.resolve_user(session, fq_session)
    return build_auth_session_response(session, runtime, user)


@router.get(
    "/google/start",
    summary="Start Google OAuth 2.0 sign-in flow (disabled until configured)",
    response_description="302 redirect to Google OAuth consent screen when enabled.",
    responses={
        503: {
            "model": ErrorResponse,
            "description": (
                "Google OAuth is disabled until credentials are configured."
            ),
        }
    },
)
def start_google_auth(runtime: RuntimeDep) -> RedirectResponse:
    """Redirect to Google OAuth 2.0 when client ID and secret are configured."""
    state = create_oauth_state_token(secret_key=runtime.auth_secret_key)
    try:
        authorize_url = build_google_authorize_url(state=state)
    except GoogleAuthDisabledError as err:
        raise HTTPException(status_code=503, detail=str(err)) from err

    redirect = RedirectResponse(url=authorize_url, status_code=302)
    runtime.set_google_state_cookie(redirect, state)
    return redirect


@router.get(
    "/google/callback",
    summary="Complete Google OAuth 2.0 callback (disabled until configured)",
    response_description=(
        "302 redirect back to the frontend account page with session cookie."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid OAuth state or code."},
        503: {
            "model": ErrorResponse,
            "description": (
                "Google OAuth is disabled until credentials are configured."
            ),
        },
    },
)
def google_auth_callback(
    session: DbSessionDep,
    runtime: RuntimeDep,
    code: Annotated[str | None, Query()] = None,
    state: Annotated[str | None, Query()] = None,
    fq_google_oauth_state: Annotated[
        str | None, Cookie(alias=GOOGLE_STATE_COOKIE_NAME)
    ] = None,
) -> RedirectResponse:
    """Verify CSRF state, exchange the Google code, and sign the user in."""
    if not is_google_auth_enabled():
        raise HTTPException(
            status_code=503,
            detail=(
                "Google sign-in is disabled until GOOGLE_CLIENT_ID and "
                "GOOGLE_CLIENT_SECRET are configured."
            ),
        )
    if not code or not verify_oauth_state_token(
        state,
        fq_google_oauth_state,
        secret_key=runtime.auth_secret_key,
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid or expired Google OAuth state.",
        )
    try:
        user = exchange_google_code_and_upsert_user(session, code=code)
        raw_token, _ = create_user_session(
            session,
            user,
            secret_key=runtime.auth_secret_key,
        )
        session.commit()
    except GoogleAuthDisabledError as err:
        session.rollback()
        raise HTTPException(status_code=503, detail=str(err)) from err
    except AuthError as err:
        session.rollback()
        raise HTTPException(status_code=400, detail=str(err)) from err

    redirect = RedirectResponse(url=f"{get_frontend_url()}/account", status_code=302)
    runtime.set_session_cookie(redirect, raw_token)
    runtime.clear_google_state_cookie(redirect)
    return redirect
