from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from typing import Annotated

import jwt
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine
from starlette.requests import Request
from starlette.responses import Response

from db.models.user import User
from db.session import get_session
from lib.auth import (
    ACCESS_TOKEN_COOKIE_MAX_AGE,
    ACCESS_TOKEN_MAX_LIFETIME,
    ALGORITHM,
    AUTH_SECRET_KEY,
    _auth_table,
    _get_password_hash,
    _verify_password,
    create_access_token,
    get_current_user,
)
from routes.auth import login, logout


@pytest.fixture(autouse=True)
def _clear_auth_table():
    _auth_table.clear()
    yield
    _auth_table.clear()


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


class TestCreateAccessToken:
    def test_creates_valid_jwt(self):
        token = create_access_token({"sub": "alice"})
        payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])

        assert payload["sub"] == "alice"

    def test_token_contains_expiry(self):
        token = create_access_token({"sub": "alice"})
        payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])

        assert "exp" in payload

    def test_custom_expires_delta(self):
        before = datetime.now(UTC)
        token = create_access_token(
            {"sub": "alice"}, expires_delta=timedelta(minutes=60)
        )
        payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])

        exp = datetime.fromtimestamp(payload["exp"], tz=UTC)
        delta = exp - before.replace(tzinfo=UTC)

        assert abs(delta.total_seconds() - 3600) < 5

    def test_default_expires_delta(self):
        before = datetime.now(UTC)
        token = create_access_token({"sub": "alice"})
        payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])

        exp = datetime.fromtimestamp(payload["exp"], tz=UTC)
        delta = exp - before.replace(tzinfo=UTC)

        assert abs(delta.total_seconds() - 1800) < 5


class TestGetCurrentUserRenewal:
    def test_renews_token_near_expiry(self, session, user):
        token = create_access_token(
            {"sub": user.username}, expires_delta=timedelta(minutes=5)
        )
        response = Response()

        current_user = get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert current_user is not None
        old_payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])
        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        new_payload = jwt.decode(
            cookie["access_token"].value, AUTH_SECRET_KEY, algorithms=[ALGORITHM]
        )

        assert new_payload["exp"] > old_payload["exp"]
        assert cookie["access_token"]["max-age"] == str(ACCESS_TOKEN_COOKIE_MAX_AGE)

    def test_renewal_clamps_expiry_to_absolute_cap(self, session, user):
        issued_at = (
            datetime.now(UTC) - ACCESS_TOKEN_MAX_LIFETIME + timedelta(minutes=5)
        ).replace(microsecond=0)
        deadline = int((issued_at + ACCESS_TOKEN_MAX_LIFETIME).timestamp())
        token = create_access_token(
            {"sub": user.username},
            expires_delta=timedelta(minutes=2),
            issued_at=issued_at,
        )
        response = Response()
        before = int(datetime.now(UTC).timestamp())

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        new_payload = jwt.decode(
            _renewed_token(response), AUTH_SECRET_KEY, algorithms=[ALGORITHM]
        )
        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])
        max_age = int(cookie["access_token"]["max-age"])

        assert new_payload["exp"] == deadline
        assert abs(max_age - (deadline - before)) <= 2

    def test_renewal_before_cap_keeps_full_lifetime(self, session, user):
        token = create_access_token(
            {"sub": user.username},
            expires_delta=timedelta(minutes=5),
            issued_at=datetime.now(UTC) - timedelta(hours=1),
        )
        response = Response()
        before = int(datetime.now(UTC).timestamp())

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        new_payload = jwt.decode(
            _renewed_token(response), AUTH_SECRET_KEY, algorithms=[ALGORITHM]
        )
        cookie = SimpleCookie()
        cookie.load(response.headers["set-cookie"])

        assert abs(new_payload["exp"] - (before + ACCESS_TOKEN_COOKIE_MAX_AGE)) <= 1
        assert cookie["access_token"]["max-age"] == str(ACCESS_TOKEN_COOKIE_MAX_AGE)

    def test_does_not_renew_at_absolute_cap(self, session, user):
        token = create_access_token(
            {"sub": user.username},
            expires_delta=timedelta(minutes=5),
            issued_at=datetime.now(UTC).replace(microsecond=0)
            - ACCESS_TOKEN_MAX_LIFETIME,
        )
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert "set-cookie" not in response.headers

    def test_does_not_renew_token_far_from_expiry(self, session, user):
        token = create_access_token({"sub": user.username})
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert "set-cookie" not in response.headers

    def test_does_not_renew_token_past_absolute_cap(self, session, user):
        token = create_access_token(
            {"sub": user.username},
            expires_delta=timedelta(minutes=5),
            issued_at=datetime.now(UTC)
            - ACCESS_TOKEN_MAX_LIFETIME
            - timedelta(hours=1),
        )
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        assert "set-cookie" not in response.headers

    def test_renewal_preserves_iat_and_sub(self, session, user):
        token = create_access_token(
            {"sub": user.username},
            expires_delta=timedelta(minutes=5),
            issued_at=datetime.now(UTC) - timedelta(hours=1),
        )
        response = Response()

        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )

        old_payload = jwt.decode(token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])
        new_payload = jwt.decode(
            _renewed_token(response), AUTH_SECRET_KEY, algorithms=[ALGORITHM]
        )

        assert new_payload["iat"] == old_payload["iat"]
        assert new_payload["sub"] == user.username

    def test_expired_token_raises_401(self, session, user):
        token = create_access_token(
            {"sub": user.username}, expires_delta=timedelta(minutes=-1)
        )

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(
                session=session, request=_cookie_request(token), response=Response()
            )

        assert exc_info.value.status_code == 401


class TestLogoutRevocation:
    def test_token_issued_before_logout_is_rejected(self, session, user):
        token = create_access_token({"sub": user.username})

        logout(request=_cookie_request(token), response=Response())

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(
                session=session,
                request=_cookie_request(token),
                response=Response(),
            )

        assert exc_info.value.status_code == 401

    def test_renewal_minted_before_logout_is_rejected(self, session, user):
        token = create_access_token(
            {"sub": user.username},
            expires_delta=timedelta(minutes=5),
            issued_at=datetime.now(UTC) - timedelta(hours=1),
        )
        response = Response()
        get_current_user(
            session=session, request=_cookie_request(token), response=response
        )
        renewed_token = _renewed_token(response)

        assert renewed_token != token

        logout(request=_cookie_request(token), response=Response())

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(
                session=session,
                request=_cookie_request(renewed_token),
                response=Response(),
            )

        assert exc_info.value.status_code == 401

    def test_token_without_iat_rejected_after_logout(self, session, user):
        logout(
            request=_cookie_request(create_access_token({"sub": user.username})),
            response=Response(),
        )
        token = jwt.encode(
            {"sub": user.username, "exp": datetime.now(UTC) + timedelta(minutes=5)},
            AUTH_SECRET_KEY,
            algorithm=ALGORITHM,
        )

        with pytest.raises(HTTPException) as exc_info:
            get_current_user(
                session=session, request=_cookie_request(token), response=Response()
            )

        assert exc_info.value.status_code == 401

    async def test_login_after_logout_is_accepted(self, session, user):
        user.password = _get_password_hash("secret")
        session.add(user)
        session.commit()

        logout(
            request=_cookie_request(create_access_token({"sub": user.username})),
            response=Response(),
        )

        token = (
            await login(
                response=Response(),
                session=session,
                form_data=OAuth2PasswordRequestForm(
                    username=user.username, password="secret"
                ),
            )
        ).access_token

        current_user = get_current_user(
            session=session, request=_cookie_request(token), response=Response()
        )

        assert current_user.username == user.username

    def test_logout_with_malformed_or_expired_token_succeeds(self):
        expired = create_access_token(
            {"sub": "alice"}, expires_delta=timedelta(minutes=-1)
        )

        for token in ("not-a-jwt", expired):
            response = Response()

            result = logout(request=_cookie_request(token), response=response)

            assert result == "Logged out successfully"
            assert "access_token" in response.headers["set-cookie"]

    def test_revoked_token_is_not_renewed(self, session, user):
        token = create_access_token(
            {"sub": user.username}, expires_delta=timedelta(minutes=5)
        )
        logout(request=_cookie_request(token), response=Response())
        response = Response()

        with pytest.raises(HTTPException):
            get_current_user(
                session=session,
                request=_cookie_request(token),
                response=response,
            )

        assert "set-cookie" not in response.headers


class TestRenewalThroughFastAPI:
    def test_renewed_cookie_is_attached_to_response(self, session, user):
        app = FastAPI()

        @app.get("/api/me")
        def read_me(current_user: Annotated[User, Depends(get_current_user)]):
            return {"username": current_user.username}

        app.dependency_overrides[get_session] = lambda: session
        token = create_access_token(
            {"sub": user.username}, expires_delta=timedelta(minutes=5)
        )

        response = TestClient(app).get(
            "/api/me", headers={"cookie": f"access_token={token}"}
        )

        assert response.status_code == 200
        assert "set-cookie" in response.headers
