import pytest
from fastapi import HTTPException
from sqlmodel import Session
from starlette.requests import Request

from routes.oauth import oauth_callback


def _callback_request(cookie: str | None) -> Request:
    headers = (
        [(b"cookie", f"oauth_state={cookie}".encode())] if cookie is not None else []
    )
    return Request({"type": "http", "headers": headers})


async def test_callback_proceeds_with_matching_state(session: Session, monkeypatch):
    async def _no_token(*, oauth_url: str, oauth_code: str) -> None:
        return None

    monkeypatch.setattr("routes.oauth.get_authentik_token", _no_token)

    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_callback_request("state-token"),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 401


async def test_callback_missing_cookie_raises_400(session: Session):
    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_callback_request(None),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"


async def test_callback_mismatched_cookie_raises_400(session: Session):
    with pytest.raises(HTTPException) as exc_info:
        await oauth_callback(
            request=_callback_request("other-token"),
            session=session,
            code="code",
            state="state-token",
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid or expired OAuth state parameter"
