import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from pwdlib import PasswordHash

from db.models.user import User
from db.models.user_session import UserSession
from db.session import SessionDep
from db.user import (
    count_users,
    create_user,
    get_user_by_id,
    get_user_by_oauth_id,
    get_user_by_username,
    update_user,
)
from db.user_session import SESSION_TTL, get_user_session_by_token

logger = logging.getLogger(__name__)

ACCESS_TOKEN_COOKIE_MAX_AGE = int(SESSION_TTL.total_seconds())
ACCESS_TOKEN_RENEW_THRESHOLD = SESSION_TTL / 2
ACCESS_TOKEN_MAX_LIFETIME = timedelta(days=7)
HASH = PasswordHash.recommended()


def _get_password_hash(password: str) -> str:
    """Hash a password using the recommended hasher."""
    return HASH.hash(password)


def _verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain password against a hashed password."""
    return HASH.verify(plain_password, hashed_password)


def authenticate_user(session: SessionDep, username: str, password: str) -> User | None:
    """Authenticate a user by username and password."""
    user = get_user_by_username(session=session, username=username)

    if not user:
        return None

    if not user.password or not _verify_password(password, user.password):
        return None
    return user


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _renew_user_session(
    session: SessionDep,
    response: Response,
    user_session: UserSession,
    token: str,
) -> None:
    """Extend a session near expiry and refresh the cookie within the lifetime cap."""
    now = datetime.now(UTC)
    expires_at = _as_utc(user_session.expires_at)

    if expires_at - now >= ACCESS_TOKEN_RENEW_THRESHOLD:
        return

    deadline = _as_utc(user_session.created_at) + ACCESS_TOKEN_MAX_LIFETIME
    renewed_expiry = min(now + SESSION_TTL, deadline)
    max_age = math.ceil((renewed_expiry - now).total_seconds())

    if max_age <= 0:
        return

    user_session.expires_at = renewed_expiry
    session.add(user_session)
    session.commit()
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
    """Get the current user from an opaque session token."""
    unauthorized_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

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

    user_session = get_user_session_by_token(session=session, token=token)

    if user_session is None:
        logger.warning("Invalid or expired session token")
        raise unauthorized_exception

    user = get_user_by_id(session=session, user_id=user_session.user_id)

    if user is None:
        logger.warning(f"User not found for session: {user_session.user_id}")
        raise unauthorized_exception

    if access_token is not None:
        _renew_user_session(
            session=session,
            response=response,
            user_session=user_session,
            token=access_token,
        )
    return user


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
