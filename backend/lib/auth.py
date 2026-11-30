import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from cachetools import TTLCache
from fastapi import Depends, HTTPException, Request, Response, status
from pwdlib import PasswordHash

from db.models.user import User
from db.session import SessionDep
from db.user import (
    count_users,
    create_user,
    get_user_by_oauth_id,
    get_user_by_username,
    update_user,
)
from lib.env import get_environment_variable

logger = logging.getLogger(__name__)

AUTH_SECRET_KEY = str(get_environment_variable("AUTH_SECRET_KEY", ignore_error=False))
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30
ACCESS_TOKEN_COOKIE_MAX_AGE = ACCESS_TOKEN_EXPIRE_MINUTES * 60
ACCESS_TOKEN_RENEW_THRESHOLD = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES // 2)
ACCESS_TOKEN_MAX_LIFETIME = timedelta(days=7)
HASH = PasswordHash.recommended()

# TODO: store sessions in db
_auth_table: TTLCache[str, datetime] = TTLCache(
    maxsize=1024, ttl=ACCESS_TOKEN_COOKIE_MAX_AGE
)


def _get_password_hash(password: str) -> str:
    """Hash a password using the recommended hasher."""
    return HASH.hash(password)


def _verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a hashed password."""
    return HASH.verify(plain_password, hashed_password)


def record_logout(username: str) -> None:
    """Record a logout cutoff for the user."""
    _auth_table[username] = datetime.now(UTC)


def clear_logout(username: str) -> None:
    """Drop the logout cutoff after a successful login."""
    _auth_table.pop(username, None)


def _is_revoked(username: str, payload: dict) -> bool:
    """Check whether the token was issued at or before the user's last logout."""
    cutoff = _auth_table.get(username)

    if cutoff is None:
        return False

    issued_at = payload.get("iat")
    return issued_at is None or issued_at <= cutoff.timestamp()


def authenticate_user(session: SessionDep, username: str, password: str) -> User | None:
    """Authenticate a user by username and password."""
    user = get_user_by_username(session=session, username=username)

    if not user:
        return None

    if not user.password or not _verify_password(password, user.password):
        return None
    return user


def create_access_token(
    data: dict,
    expires_delta: timedelta = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
    issued_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> str:
    """Create a JWT access token."""
    to_encode = data.copy()
    now = datetime.now(UTC)

    if expires_at is not None:
        expire = expires_at
    elif expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=15)

    to_encode.update({"exp": expire, "iat": issued_at or now})
    encoded_jwt = jwt.encode(to_encode, AUTH_SECRET_KEY, algorithm=ALGORITHM)

    return encoded_jwt


def _renew_access_token(response: Response, payload: dict, username: str) -> None:
    """Set a fresh cookie when the token is near expiry and within the session cap."""
    issued_at = payload.get("iat")
    expires_at = payload.get("exp")

    if issued_at is None or expires_at is None:
        return

    now = datetime.now(UTC)
    issued_at_dt = datetime.fromtimestamp(issued_at, tz=UTC)
    deadline = issued_at_dt + ACCESS_TOKEN_MAX_LIFETIME

    if now >= deadline:
        return

    if expires_at - now.timestamp() >= ACCESS_TOKEN_RENEW_THRESHOLD.total_seconds():
        return

    renewed_expiry = min(now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES), deadline)
    max_age = math.ceil((renewed_expiry - now).total_seconds())

    if max_age <= 0:
        return

    token = create_access_token(
        data={"sub": username},
        issued_at=issued_at_dt,
        expires_at=renewed_expiry,
    )
    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=max_age,
    )


def get_current_user(
    session: SessionDep,
    request: Request,
    response: Response,
) -> User | None:
    """Get the current user from a JWT token."""
    unauthorized_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        access_token = request.cookies.get("access_token")
        authorization = request.headers.get("authorization")

        if access_token is None and authorization is None:
            logger.warning("No access token provided")
            raise unauthorized_exception

        token = access_token

        if token is None and authorization is not None:
            scheme, _, credentials = authorization.partition(" ")
            if scheme.lower() == "bearer":
                token = credentials

        if token is None:
            logger.warning("No access token found in cookies or headers")
            raise unauthorized_exception

        payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")

        if username is None:
            logger.warning("Access token missing 'sub' claim")
            raise unauthorized_exception

        if _is_revoked(username, payload):
            logger.warning(f"Access token revoked for username: {username}")
            raise unauthorized_exception

        user = get_user_by_username(session=session, username=username)

        if user is None:
            logger.warning(f"User not found for username: {username}")
            raise unauthorized_exception

        if access_token is not None:
            _renew_access_token(response=response, payload=payload, username=username)
        return user
    except jwt.InvalidTokenError:
        raise unauthorized_exception


def get_or_create_oauth_user(session: SessionDep, oauth_id: str, username: str) -> User:
    """Get an existing OAuth user or create a new one."""

    user = get_user_by_username(session=session, username=username)

    if user:
        user.oauth_id = oauth_id
        update_user(session=session, user=user)
        return user

    user = get_user_by_oauth_id(session=session, oauth_id=oauth_id)

    if user:
        return user

    is_first_user = count_users(session=session) == 0
    new_user = User(
        username=username,
        password="",
        oauth_id=oauth_id,
        is_admin=is_first_user,
    )
    create_user(session=session, user=new_user)
    return new_user


def require_admin(
    current_user: Annotated[User | None, Depends(get_current_user)],
) -> User:
    """Dependency that requires the current user to be an admin."""

    if current_user is None or not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return current_user
