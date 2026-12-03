import hashlib
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, select

from db.models.user import User
from db.models.user_session import UserSession
from db.user_session import (
    create_user_session,
    delete_expired_user_sessions,
    delete_user_session_by_token,
    get_user_session_by_token,
)


def _make_user(session: Session) -> User:
    user = User(username="testuser", password="hashed", oauth_id=None, is_admin=False)
    session.add(user)
    session.commit()
    return user


def _expire(session: Session, token: str) -> None:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    user_session = session.exec(
        select(UserSession).where(UserSession.token_hash == token_hash)
    ).one()
    user_session.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    session.add(user_session)
    session.commit()


class TestCreateUserSession:
    def test_stores_only_the_token_hash(self, session: Session):
        user = _make_user(session)

        token = create_user_session(session, user.id)

        stored = session.exec(select(UserSession)).one()
        assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest()
        assert stored.token_hash != token


class TestGetUserSessionByToken:
    def test_lookup_by_raw_token_succeeds(self, session: Session):
        user = _make_user(session)
        token = create_user_session(session, user.id)

        result = get_user_session_by_token(session, token)

        assert result is not None
        assert result.user_id == user.id

    def test_unknown_token_returns_none(self, session: Session):
        _make_user(session)

        assert get_user_session_by_token(session, "unknown") is None

    def test_expired_session_returns_none(self, session: Session):
        user = _make_user(session)
        token = create_user_session(session, user.id)
        _expire(session, token)

        assert get_user_session_by_token(session, token) is None


class TestDeleteUserSessionByToken:
    def test_delete_is_idempotent(self, session: Session):
        user = _make_user(session)
        token = create_user_session(session, user.id)

        delete_user_session_by_token(session, token)
        delete_user_session_by_token(session, token)

        assert get_user_session_by_token(session, token) is None
        assert session.exec(select(UserSession)).all() == []


class TestDeleteExpiredUserSessions:
    def test_sweep_removes_only_expired_rows(self, session: Session):
        user = _make_user(session)
        expired_token = create_user_session(session, user.id)
        valid_token = create_user_session(session, user.id)
        _expire(session, expired_token)

        delete_expired_user_sessions(session)

        assert get_user_session_by_token(session, expired_token) is None
        assert get_user_session_by_token(session, valid_token) is not None
