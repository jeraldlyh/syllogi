import pytest
from fastapi import HTTPException
from sqlmodel import Session
from starlette.requests import Request

from routes.oauth import oauth_authorize, oauth_callback


def _request_with_cookie(cookie: str | None) -> Request:
    headers = (
        [(b"cookie", f"oauth_state={cookie}".encode())] if cookie is not None else []
    )
    return Request({"type": "http", "headers": headers})


def _cookie_value(response, key: str) -> str:
    for header in response.headers.getlist("set-cookie"):
        if header.startswith(f"{key}="):
            return header.split(";", 1)[0].removeprefix(f"{key}=")
    raise AssertionError(f"{key} cookie not set")


async def test_callback_proceeds_with_matching_state(session: Session, monkeypatch):
    async def _no_token(*, oauth_url: str, oauth_code: str) -> None:
        return None

    monkeypatch.setattr("routes.oauth.get_authentik_token", _no_token)

    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie("state-token"),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 401


async def test_callback_missing_cookie_raises_400(session: Session):
    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie(None),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"


async def test_callback_mismatched_cookie_raises_400(session: Session):
    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie("other-token"),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"


@pytest.mark.parametrize("state", ["state-a", "state-b"])
async def test_callback_accepts_either_pending_state(
    session: Session, monkeypatch, state: str
):
    async def _no_token(*, oauth_url: str, oauth_code: str) -> None:
        return None

    monkeypatch.setattr("routes.oauth.get_authentik_token", _no_token)

    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie("state-a.state-b"),
            session=session,
            code="code",
            state=state,
        )

    assert exc_info.value.status_code == 401


async def test_callback_keeps_other_pending_state(session: Session, monkeypatch):
    async def _token(*, oauth_url: str, oauth_code: str) -> str:
        return "access-token"

    async def _userinfo(*, access_token: str) -> dict:
        return {"sub": "oauth-id", "preferred_username": "test-user"}

    monkeypatch.setattr("routes.oauth.get_authentik_token", _token)
    monkeypatch.setattr("routes.oauth.get_authentik_userinfo", _userinfo)

    response = await oauth_callback(
        request=_request_with_cookie("state-a.state-b"),
        session=session,
        code="code",
        state="state-b",
    )

    oauth_state_cookie = _cookie_value(response, "oauth_state")
    assert "state-a" in oauth_state_cookie
    assert "state-b" not in oauth_state_cookie


async def test_callback_non_ascii_state_raises_400(session: Session):
    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie("state-token"),
            session=session,
            code="code",
            state="é",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"


async def test_authorize_caps_pending_states(session: Session, monkeypatch):
    async def _no_token(*, oauth_url: str, oauth_code: str) -> None:
        return None

    monkeypatch.setattr("routes.oauth.get_authentik_token", _no_token)

    cookie = None
    states = []
    for _ in range(6):
        response = oauth_authorize(request=_request_with_cookie(cookie))
        cookie = _cookie_value(response, "oauth_state")
        states.append(cookie.split(".")[0])

    assert len(cookie.split(".")) == 5

    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie(cookie),
            session=session,
            code="code",
            state=states[0],
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"

    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie(cookie),
            session=session,
            code="code",
            state=states[-1],
        )

    assert exc_info.value.status_code == 401


@pytest.mark.parametrize("cookie", ["", "."])
async def test_callback_malformed_cookie_raises_400(session: Session, cookie: str):
    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_request_with_cookie(cookie),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"
