import hashlib
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select
from starlette.requests import Request
from starlette.responses import Response

from db.models.user import User
from db.models.user_session import UserSession
from db.session import get_session
from db.user_session import (
    create_user_session,
    delete_user_session_by_token,
    get_user_session_by_token,
)
from lib.auth import (
    ACCESS_TOKEN_COOKIE_MAX_AGE,
    ACCESS_TOKEN_MAX_LIFETIME,
    _get_password_hash,
    _verify_password,
    get_current_user,
)
from routes.auth import login, logout


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture(name="user")
def user_fixture(session):
    user = User(username="alice", password="", oauth_id=None, is_admin=False)
    session.add(user)
    session.commit()
    return user


def _cookie_request(token: str) -> Request:
    return Request(
        {"type": "http", "headers": [(b"cookie", f"access_token={token}".encode())]}
    )


def _renewed_token(response: Response) -> str:
    cookie = SimpleCookie()
    cookie.load(response.headers["set-cookie"])
    return cookie["access_token"].value


def _session_row(session: Session, token: str) -> UserSession:
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    return session.exec(
        select(UserSession).where(UserSession.token_hash == token_hash)
    ).one()


def _set_session_times(
    session: Session,
    token: str,
    *,
    expires_at: datetime,
    created_at: datetime | None = None,
) -> None:
    user_session = _session_row(session, token)
    user_session.expires_at = expires_at

    if created_at is not None:
        user_session.created_at = created_at

    session.add(user_session)
    session.commit()


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class TestPasswordHashing:
    def test_hash_returns_nonempty_string(self):
        hashed = _get_password_hash("secret")

        assert isinstance(hashed, str)
        assert hashed != ""

    def test_verify_correct_password(self):
        hashed = _get_password_hash("secret")

        assert _verify_password("secret", hashed) is True

    def test_verify_wrong_password(self):
        hashed = _get_password_hash("secret")

        assert _verify_password("wrong", hashed) is False

    def test_different_hashes_for_same_input(self):
        a = _get_password_hash("secret")
        b = _get_password_hash("secret")

        assert a != b

    def test_verify_empty_password(self):
        hashed = _get_password_hash("")

        assert _verify_password("", hashed) is True


class TestGetCurrentUserRenewal:
    def test_renews_session_near_expiry(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        response = Response()

        current_user = get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert current_user.id == user.id
        assert _renewed_token(response) == token
        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        assert cookie["access_token"]["max-age"] == str(ACCESS_TOKEN_COOKIE_MAX_AGE)

        expires_at = _utc(_session_row(session, token).expires_at)
        assert expires_at > datetime.now(UTC) + timedelta(minutes=25)

    def test_renewal_clamps_expiry_to_absolute_cap(self, session, user):
        created_at = (
            datetime.now(UTC) - ACCESS_TOKEN_MAX_LIFETIME + timedelta(minutes=5)
        ).replace(microsecond=0)
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            created_at=created_at,
            expires_at=datetime.now(UTC) + timedelta(minutes=2),
        )
        deadline = int((created_at + ACCESS_TOKEN_MAX_LIFETIME).timestamp())
        before = int(datetime.now(UTC).timestamp())
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        max_age = int(cookie["access_token"]["max-age"])
        expires_at = _utc(_session_row(session, token).expires_at)

        assert int(expires_at.timestamp()) == deadline
        assert abs(max_age - (deadline - before)) <= 2

    def test_renewal_before_cap_keeps_full_lifetime(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            created_at=datetime.now(UTC) - timedelta(hours=1),
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        before = int(datetime.now(UTC).timestamp())
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        expires_at = _utc(_session_row(session, token).expires_at)

        assert abs(expires_at.timestamp() - (before + ACCESS_TOKEN_COOKIE_MAX_AGE)) <= 1
        assert cookie["access_token"]["max-age"] == str(ACCESS_TOKEN_COOKIE_MAX_AGE)

    def test_does_not_renew_at_absolute_cap(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            created_at=(datetime.now(UTC) - ACCESS_TOKEN_MAX_LIFETIME).replace(
                microsecond=0
            ),
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert "set-cookie" not in response.headers

    def test_does_not_renew_session_far_from_expiry(self, session, user):
        token = create_user_session(session, user.id)
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert "set-cookie" not in response.headers

    def test_does_not_renew_session_past_absolute_cap(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            created_at=datetime.now(UTC)
            - ACCESS_TOKEN_MAX_LIFETIME
            - timedelta(hours=1),
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert "set-cookie" not in response.headers

    def test_expired_session_raises_401(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(
                session=session, request=_cookie_request(token), response=Response()
            )

        assert exc_info.value.status_code == 401


class TestGetCurrentUserAuthSources:
    def test_bearer_header_authenticates_without_cookie(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        request = Request(
            {
                "type": "http",
                "headers": [(b"authorization", f"Bearer {token}".encode())],
            }
        )
        response = Response()

        current_user = get_current_user(
            session=session, request=request, response=response
        )

        assert current_user.id == user.id
        assert "set-cookie" not in response.headers

    def test_cookie_takes_precedence_over_bearer_header(self, session, user):
        other_user = User(username="bob", password="", oauth_id=None, is_admin=False)
        session.add(other_user)
        session.commit()
        cookie_token = create_user_session(session, user.id)
        bearer_token = create_user_session(session, other_user.id)
        request = Request(
            {
                "type": "http",
                "headers": [
                    (b"cookie", f"access_token={cookie_token}".encode()),
                    (b"authorization", f"Bearer {bearer_token}".encode()),
                ],
            }
        )

        current_user = get_current_user(
            session=session, request=request, response=Response()
        )

        assert current_user.id == user.id

    def test_non_bearer_scheme_raises_401(self, session, user):
        token = create_user_session(session, user.id)
        request = Request(
            {"type": "http", "headers": [(b"authorization", f"Basic {token}".encode())]}
        )

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(session=session, request=request, response=Response())

        assert exc_info.value.status_code == 401


class TestSessionRevocation:
    def test_deleted_session_is_rejected(self, session, user):
        token = create_user_session(session, user.id)

        delete_user_session_by_token(session=session, token=token)

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(
                session=session,
                request=_cookie_request(token),
                response=Response(),
            )

        assert exc_info.value.status_code == 401

    def test_revoked_session_is_not_renewed(self, session, user):
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
        delete_user_session_by_token(session=session, token=token)
        response = Response()

        with pytest.raises(HTTPException):
            get_current_user(
                session=session,
                request=_cookie_request(token),
                response=response,
            )

        assert "set-cookie" not in response.headers

    def test_logout_does_not_kill_other_sessions(self, session, user):
        token = create_user_session(session, user.id)
        other_token = create_user_session(session, user.id)

        logout(
            request=_cookie_request(token),
            response=Response(),
            session=session,
        )

        current_user = get_current_user(
            session=session,
            request=_cookie_request(other_token),
            response=Response(),
        )

        assert current_user.id == user.id
        assert get_user_session_by_token(session=session, token=token) is None

    async def test_login_after_logout_is_accepted(self, session, user):
        user.password = _get_password_hash("secret")
        session.add(user)
        session.commit()
        token = create_user_session(session, user.id)

        logout(
            request=_cookie_request(token),
            response=Response(),
            session=session,
        )

        new_token = (
            await login(
                response=Response(),
                session=session,
                form_data=OAuth2PasswordRequestForm(
                    username=user.username, password="secret"
                ),
            )
        ).access_token

        current_user = get_current_user(
            session=session, request=_cookie_request(new_token), response=Response()
        )

        assert current_user.username == user.username

    def test_logout_with_malformed_token_succeeds(self, session):
        response = Response()

        result = logout(
            request=_cookie_request("not-a-token"),
            response=response,
            session=session,
        )

        assert result == "Logged out successfully"
        assert "access_token" in response.headers["set-cookie"]

    def test_logout_without_token_raises_401(self, session):
        request = Request({"type": "http", "headers": []})

        with pytest.raises(HTTPException) as exc_info:
            logout(request=request, response=Response(), session=session)

        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "Not authenticated"


class TestRenewalThroughFastAPI:
    def test_renewed_cookie_is_attached_to_response(self, session, user):
        app = FastAPI()

        @app.get("/api/me")
        def read_me(current_user: Annotated[User, Depends(get_current_user)]):
            return {"username": current_user.username}

        app.dependency_overrides[get_session] = lambda: session
        token = create_user_session(session, user.id)
        _set_session_times(
            session,
            token,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )

        response = TestClient(app).get(
            "/api/me", headers={"cookie": f"access_token={token}"}
        )

        assert response.status_code == 200
        assert "set-cookie" in response.headers
