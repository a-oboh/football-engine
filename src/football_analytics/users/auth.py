"""Email/password authentication, cookie sessions, and gated Google OAuth 2.0."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from football_analytics.core.config import is_production_env
from football_analytics.core.logging import get_logger
from football_analytics.core.time import as_utc as _as_utc
from football_analytics.db.models import User, UserSession

logger = get_logger(__name__)

CookieSameSite = Literal["lax", "strict", "none"]

AUTH_COOKIE_NAME = "fq_session"
GOOGLE_STATE_COOKIE_NAME = "fq_google_oauth_state"
USERNAME_REGEX = re.compile(r"^[a-z0-9](?:[a-z0-9_-]{1,28}[a-z0-9])$")
_USERNAME_CHARS_REGEX = re.compile(r"^[a-z0-9_-]+$")

_DEFAULT_DEV_SECRET = "dev-local-auth-secret-change-in-production-32b"
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SESSION_TTL_DAYS = 30
_OAUTH_STATE_TTL_SECONDS = 600


class AuthError(RuntimeError):
    """Base error for user authentication failures."""


class DuplicateEmailError(AuthError):
    """Raised when registering an email address that already exists."""


class DuplicateUsernameError(AuthError):
    """Raised when registering a username that is already taken."""


class InvalidUsernameError(AuthError):
    """Raised when a username does not match the required format."""


class InvalidCredentialsError(AuthError):
    """Raised when email/password login credentials do not match."""


class GoogleAuthDisabledError(AuthError):
    """Raised when Google OAuth is invoked without configured credentials."""


def normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if not cleaned or "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
        raise AuthError("Please enter a valid email address.")
    if len(cleaned) > 255:
        raise AuthError("Email address is too long.")
    return cleaned


def validate_username(username: str) -> str:
    """Validate and normalize a username against the canonical regex.

    Pattern: `^[a-z0-9](?:[a-z0-9_-]{1,28}[a-z0-9])$`
    - 3 to 30 characters
    - letters, numbers, underscores (_), or hyphens (-) only
    - starts and ends with a letter or number
    """
    cleaned = username.strip().lower()
    if len(cleaned) < 3 or len(cleaned) > 30:
        raise InvalidUsernameError("Username must be between 3 and 30 characters.")
    if not _USERNAME_CHARS_REGEX.fullmatch(cleaned):
        raise InvalidUsernameError(
            "Username can only contain letters, numbers, underscores (_), "
            "and hyphens (-)."
        )
    if not USERNAME_REGEX.fullmatch(cleaned):
        raise InvalidUsernameError(
            "Username must start and end with a letter or number."
        )
    return cleaned


def check_username_availability(
    session: Session,
    username: str,
) -> tuple[bool, bool, str, str | None]:
    """Validate username format and check availability in the database.

    Returns `(valid, available, normalized_username, reason)`.
    """
    raw_normalized = username.strip().lower()
    try:
        normalized = validate_username(raw_normalized)
    except InvalidUsernameError as err:
        return False, False, raw_normalized, str(err)

    existing = session.scalar(select(User.id).where(User.username == normalized))
    if existing is not None:
        return True, False, normalized, "This username is already taken."
    return True, True, normalized, None


def _generate_unique_username(session: Session, seed: str) -> str:
    base = re.sub(r"[^a-z0-9_-]", "", seed.lower()).strip("_-")
    if len(base) < 3:
        base = "player"
    base = base[:24].rstrip("_-") or "player"
    if not base[0].isalnum():
        base = f"u{base}"
    if not base[-1].isalnum():
        base = f"{base}1"

    candidate = base
    for _ in range(20):
        existing = session.scalar(select(User.id).where(User.username == candidate))
        if existing is None and USERNAME_REGEX.fullmatch(candidate):
            return candidate
        suffix = secrets.token_hex(3)
        candidate = f"{base[:22]}_{suffix}"
    return f"user_{secrets.token_hex(6)}"


def get_auth_secret_key(override: str | None = None) -> str:
    if override is not None and override.strip():
        return override.strip()
    return os.getenv("AUTH_SECRET_KEY", "").strip() or _DEFAULT_DEV_SECRET


def get_auth_cookie_secure(override: bool | None = None) -> bool:
    if override is not None:
        return override
    raw = os.getenv("AUTH_COOKIE_SECURE", "").strip().lower()
    if not raw:
        return is_production_env()
    return raw in {"1", "true", "yes", "on"}


def get_auth_cookie_samesite(override: CookieSameSite | None = None) -> CookieSameSite:
    raw = (
        override
        if override is not None
        else os.getenv("AUTH_COOKIE_SAMESITE", "lax")
    ).strip().lower()
    if raw in ("lax", "strict", "none"):
        return raw  # type: ignore[return-value]
    return "lax"


def get_auth_cookie_domain(override: str | None = None) -> str | None:
    raw = (
        override
        if override is not None
        else os.getenv("AUTH_COOKIE_DOMAIN", "")
    ).strip()
    return raw or None


def validate_production_auth_settings(
    secret_key: str,
    *,
    cookie_secure: bool,
    cookie_samesite: CookieSameSite,
) -> None:
    """Enforce safe session-signing and cookie settings in production."""
    if cookie_samesite == "none" and not cookie_secure:
        raise RuntimeError(
            "AUTH_COOKIE_SAMESITE='none' requires AUTH_COOKIE_SECURE=true."
        )
    if not is_production_env():
        return
    if secret_key == _DEFAULT_DEV_SECRET or len(secret_key) < 32:
        raise RuntimeError(
            "Production requires a strong AUTH_SECRET_KEY (at least 32 characters, "
            "not the default local dev secret)."
        )
    if not cookie_secure:
        logger.warning(
            "AUTH_COOKIE_SECURE is disabled while APP_ENV=production; "
            "set AUTH_COOKIE_SECURE=true behind HTTPS."
        )


def is_auth_enforced(override: bool | None = None) -> bool:
    if override is not None:
        return override
    return os.getenv("AUTH_ENFORCED", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def get_frontend_url() -> str:
    return os.getenv("FRONTEND_URL", "http://localhost:5173").strip().rstrip("/")


def is_google_auth_enabled() -> bool:
    """Google OAuth stays disabled until both client ID and secret are configured."""
    client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    return bool(client_id and client_secret)


def hash_password(password: str) -> str:
    """Hash a plaintext password using stdlib scrypt with a random 16-byte salt."""
    if len(password) < 8:
        raise AuthError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise AuthError("Password must be 128 characters or fewer.")

    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    derived_b64 = base64.urlsafe_b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${derived_b64}"


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Verify a plaintext password against a stored scrypt hash in constant time."""
    if not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
        salt = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[5].encode("ascii"))
    except (ValueError, TypeError):
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n_val,
        r=r_val,
        p=p_val,
        dklen=len(expected),
    )
    return hmac.compare_digest(derived, expected)


def _hash_session_token(raw_token: str, *, secret_key: str) -> str:
    return hmac.new(
        secret_key.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def register_email_user(
    session: Session,
    *,
    username: str,
    email: str,
    name: str,
    password: str,
) -> User:
    """Register a new user with unique username, email, and password."""
    normalized_username = validate_username(username)
    normalized_email = normalize_email(email)
    cleaned_name = name.strip()
    if len(cleaned_name) < 2:
        raise AuthError("Name must be at least 2 characters long.")
    if len(cleaned_name) > 120:
        raise AuthError("Name must be 120 characters or fewer.")

    existing_username = session.scalar(
        select(User.id).where(User.username == normalized_username)
    )
    if existing_username is not None:
        raise DuplicateUsernameError("This username is already taken.")

    existing = session.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise DuplicateEmailError("An account with this email already exists.")

    now = datetime.now(UTC)
    user = User(
        username=normalized_username,
        email=normalized_email,
        name=cleaned_name,
        password_hash=hash_password(password),
        role="user",
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    session.add(user)
    session.flush()
    return user


def authenticate_email_user(
    session: Session,
    *,
    email: str,
    password: str,
) -> User:
    """Authenticate an existing user via email and password."""
    try:
        normalized_email = normalize_email(email)
    except AuthError as err:
        raise InvalidCredentialsError("Invalid email or password.") from err

    user = session.scalar(select(User).where(User.email == normalized_email))
    if user is None or not user.is_active:
        raise InvalidCredentialsError("Invalid email or password.")
    if not verify_password(password, user.password_hash):
        raise InvalidCredentialsError("Invalid email or password.")
    return user


def create_user_session(
    session: Session,
    user: User,
    *,
    secret_key: str | None = None,
    ttl_days: int = _SESSION_TTL_DAYS,
) -> tuple[str, UserSession]:
    """Create a persisted session row and return `(raw_cookie_token, row)`."""
    resolved_secret = get_auth_secret_key(secret_key)
    raw_token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    expires_at = now + timedelta(days=max(1, ttl_days))
    row = UserSession(
        user_id=user.id,
        token_hash=_hash_session_token(raw_token, secret_key=resolved_secret),
        created_at=now,
        expires_at=expires_at,
        revoked_at=None,
    )
    session.add(row)
    session.flush()
    return raw_token, row


def resolve_session_user(
    session: Session,
    raw_token: str | None,
    *,
    secret_key: str | None = None,
) -> User | None:
    """Look up the active user for a session cookie token, or return None."""
    if not raw_token or not raw_token.strip():
        return None
    resolved_secret = get_auth_secret_key(secret_key)
    token_hash = _hash_session_token(raw_token.strip(), secret_key=resolved_secret)
    row = session.scalar(
        select(UserSession).where(UserSession.token_hash == token_hash)
    )
    if row is None or row.revoked_at is not None:
        return None
    if _as_utc(row.expires_at) <= datetime.now(UTC):
        return None
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        return None
    return user


def revoke_user_session(
    session: Session,
    raw_token: str | None,
    *,
    secret_key: str | None = None,
) -> bool:
    """Mark a session row revoked so its cookie can never be reused."""
    if not raw_token or not raw_token.strip():
        return False
    resolved_secret = get_auth_secret_key(secret_key)
    token_hash = _hash_session_token(raw_token.strip(), secret_key=resolved_secret)
    row = session.scalar(
        select(UserSession).where(UserSession.token_hash == token_hash)
    )
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.now(UTC)
    session.flush()
    return True


def create_oauth_state_token(*, secret_key: str | None = None) -> str:
    """Create an HMAC-signed OAuth CSRF state token valid for 10 minutes."""
    resolved_secret = get_auth_secret_key(secret_key)
    nonce = secrets.token_urlsafe(24)
    ts = str(int(time.time()))
    payload = f"{ts}.{nonce}"
    sig = hmac.new(
        resolved_secret.encode("utf-8"),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload}.{sig}"


def verify_oauth_state_token(
    state: str | None,
    expected_cookie_state: str | None,
    *,
    secret_key: str | None = None,
) -> bool:
    """Verify the OAuth CSRF state matches the cookie and has a valid HMAC + TTL."""
    if not state or not expected_cookie_state:
        return False
    if not hmac.compare_digest(state, expected_cookie_state):
        return False
    parts = state.split(".")
    if len(parts) != 3:
        return False
    ts_str, nonce, provided_sig = parts
    try:
        ts = int(ts_str)
    except ValueError:
        return False
    if abs(time.time() - ts) > _OAUTH_STATE_TTL_SECONDS:
        return False
    resolved_secret = get_auth_secret_key(secret_key)
    expected_sig = hmac.new(
        resolved_secret.encode("utf-8"),
        f"{ts_str}.{nonce}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(provided_sig, expected_sig)


def build_google_authorize_url(*, state: str) -> str:
    """Build the Google OAuth 2.0 authorization URL when enabled."""
    if not is_google_auth_enabled():
        raise GoogleAuthDisabledError(
            "Google sign-in is disabled until GOOGLE_CLIENT_ID and "
            "GOOGLE_CLIENT_SECRET are configured."
        )
    client_id = os.environ["GOOGLE_CLIENT_ID"].strip()
    redirect_uri = os.getenv(
        "GOOGLE_REDIRECT_URI",
        f"{get_frontend_url()}/api/v1/auth/google/callback",
    ).strip()
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    return f"https://accounts.google.com/o/oauth2/v2/auth?{query}"


def exchange_google_code_and_upsert_user(
    session: Session,
    *,
    code: str,
    http_client: httpx.Client | None = None,
) -> User:
    """Exchange a Google authorization code for userinfo and find/create the user."""
    if not is_google_auth_enabled():
        raise GoogleAuthDisabledError(
            "Google sign-in is disabled until GOOGLE_CLIENT_ID and "
            "GOOGLE_CLIENT_SECRET are configured."
        )

    client_id = os.environ["GOOGLE_CLIENT_ID"].strip()
    client_secret = os.environ["GOOGLE_CLIENT_SECRET"].strip()
    redirect_uri = os.getenv(
        "GOOGLE_REDIRECT_URI",
        f"{get_frontend_url()}/api/v1/auth/google/callback",
    ).strip()

    owned_client = http_client is None
    client = http_client or httpx.Client(timeout=15.0)
    try:
        token_resp = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if token_resp.status_code >= 400:
            raise AuthError("Google token exchange failed.")
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        if not access_token:
            raise AuthError("Google token response did not include an access token.")

        userinfo_resp = client.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if userinfo_resp.status_code >= 400:
            raise AuthError("Could not retrieve profile from Google.")
        info = userinfo_resp.json()
    except httpx.HTTPError as err:
        raise AuthError("Network error while communicating with Google OAuth.") from err
    finally:
        if owned_client:
            client.close()

    google_sub = str(info.get("sub") or "").strip()
    raw_email = str(info.get("email") or "").strip()
    email_verified = bool(info.get("email_verified", False))
    if not google_sub or not raw_email or not email_verified:
        raise AuthError("Google account must provide a verified email address.")

    normalized_email = normalize_email(raw_email)
    display_name = (
        str(info.get("name") or "").strip() or normalized_email.split("@", 1)[0]
    )[:120]

    now = datetime.now(UTC)
    user = session.scalar(select(User).where(User.google_sub == google_sub))
    if user is None:
        user = session.scalar(select(User).where(User.email == normalized_email))
        if user is not None:
            user.google_sub = google_sub
            user.updated_at = now
        else:
            generated_username = _generate_unique_username(
                session,
                normalized_email.split("@", 1)[0],
            )
            user = User(
                username=generated_username,
                email=normalized_email,
                name=display_name,
                password_hash=None,
                google_sub=google_sub,
                role="user",
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            session.add(user)
        session.flush()

    if not user.is_active:
        raise AuthError("This account is disabled.")
    return user
