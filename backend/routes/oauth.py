import secrets
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from db.session import SessionDep
from db.user_session import create_user_session
from lib.auth import (
    ACCESS_TOKEN_COOKIE_MAX_AGE,
    get_or_create_oauth_user,
)
from lib.authentik import (
    _get_authentik_config,
    get_authentik_token,
    get_authentik_userinfo,
)
from lib.env import get_environment_variable

router = APIRouter()

OAUTH_STATE_COOKIE_MAX_AGE = 600
OAUTH_STATE_COOKIE_MAX_STATES = 5
OAUTH_STATE_COOKIE_DELIMITER = "."


def _get_redirect_uri() -> str:
    return (
        f"{str(get_environment_variable('NEXT_PUBLIC_URL')).rstrip('/')}/oauth/callback"
    )


def _parse_oauth_states(cookie: str | None) -> list[str]:
    if not cookie:
        return []
    return [
        state
        for state in cookie.split(OAUTH_STATE_COOKIE_DELIMITER)
        if state
        and state.isascii()
        and all(character.isalnum() or character in "-_" for character in state)
    ]


def _serialize_oauth_states(states: list[str]) -> str:
    return OAUTH_STATE_COOKIE_DELIMITER.join(states)


def _match_oauth_state(states: list[str], state: str) -> str | None:
    if not state.isascii():
        return None

    for pending in states:
        if pending.isascii() and secrets.compare_digest(pending, state):
            return pending
    return None


def _set_oauth_state_cookie(
    response: RedirectResponse,
    states: list[str],
) -> None:
    response.set_cookie(
        key="oauth_state",
        value=_serialize_oauth_states(states),
        httponly=True,
        samesite="lax",
        max_age=OAUTH_STATE_COOKIE_MAX_AGE,
    )


@router.get(
    path="/authorize",
    summary="Initiate Authentik OAuth login",
    description="Redirect the browser to the Authentik authorization endpoint.",
    responses={
        302: {
            "description": "Redirect to Authentik authorization endpoint",
        }
    },
)
def oauth_authorize(request: Request):
    config = _get_authentik_config()

    redirect_uri = _get_redirect_uri()

    state = secrets.token_urlsafe(32)

    pending_states = _parse_oauth_states(request.cookies.get("oauth_state"))
    pending_states = [state, *pending_states][:OAUTH_STATE_COOKIE_MAX_STATES]

    params = {
        "response_type": "code",
        "client_id": config["client_id"],
        "redirect_uri": redirect_uri,
        "scope": "openid profile email",
        "state": state,
    }

    url = f"{config['authorize_url']}?{urlencode(params)}"
    response = RedirectResponse(url=url, status_code=302)

    _set_oauth_state_cookie(response, pending_states)
    return response


@router.get(
    path="/callback",
    summary="Handle Authentik OAuth callback",
    description=(
        "Exchange the authorization code for tokens, fetch user info from Authentik, "
        "create or retrieve the local user, issue a session cookie, and redirect to the app."
    ),
    responses={
        302: {
            "description": "Redirect to application after successful authentication",
        },
        400: {
            "description": "Invalid OAuth state or missing provider data",
            "content": {
                "application/json": {
                    "example": {
                        "success": False,
                        "error": {
                            "code": 400,
                            "name": "Bad Request",
                            "message": "Invalid or expired OAuth state parameter",
                        },
                    }
                }
            },
        },
        401: {
            "description": "Failed to obtain access token",
            "content": {
                "application/json": {
                    "example": {
                        "success": False,
                        "error": {
                            "code": 401,
                            "name": "Unauthorized",
                            "message": "Failed to obtain access token from Authentik",
                        },
                    }
                }
            },
        },
    },
)
async def oauth_callback(
    request: Request,
    session: SessionDep,
    code: str,
    state: str,
):
    pending_states = _parse_oauth_states(request.cookies.get("oauth_state"))
    matched_state = _match_oauth_state(pending_states, state)

    if matched_state is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OAuth state parameter",
        )

    redirect_uri = _get_redirect_uri()
    access_token = await get_authentik_token(oauth_url=redirect_uri, oauth_code=code)

    if not access_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Failed to obtain access token from Authentik",
        )

    userinfo = await get_authentik_userinfo(access_token=access_token)
    oauth_id = userinfo.get("sub")
    username = userinfo.get("preferred_username") or userinfo.get("name") or oauth_id

    if not oauth_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth provider did not return a subject identifier",
        )

    if not username:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth provider did not return a username",
        )

    user = get_or_create_oauth_user(
        session=session, oauth_id=oauth_id, username=username
    )
    access_token = create_user_session(session=session, user_id=user.id)

    pending_states.remove(matched_state)

    redirect_response = RedirectResponse(
        url=str(get_environment_variable("NEXT_PUBLIC_URL")), status_code=302
    )
    redirect_response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_COOKIE_MAX_AGE,
    )
    if pending_states:
        _set_oauth_state_cookie(redirect_response, pending_states)
    else:
        redirect_response.delete_cookie(key="oauth_state")
    return redirect_response
