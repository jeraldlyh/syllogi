import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlmodel import select

from db.models.user_session import UserSession
from db.session import SessionDep

SESSION_TTL = timedelta(minutes=30)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_user_session(session: SessionDep, user_id: uuid.UUID) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.add(
        UserSession(
            user_id=user_id,
            token_hash=_hash_token(token),
            expires_at=now + SESSION_TTL,
            created_at=now,
        )
    )
    session.commit()
    return token


def get_user_session_by_token(session: SessionDep, token: str) -> UserSession | None:
    return session.exec(
        select(UserSession).where(
            UserSession.token_hash == _hash_token(token),
            UserSession.expires_at > datetime.now(UTC),
        )
    ).first()


def delete_user_session_by_token(session: SessionDep, token: str) -> None:
    session.exec(
        delete(UserSession).where(UserSession.token_hash == _hash_token(token))
    )
    session.commit()


def delete_expired_user_sessions(session: SessionDep) -> None:
    session.exec(delete(UserSession).where(UserSession.expires_at <= datetime.now(UTC)))
    session.commit()
