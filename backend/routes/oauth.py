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


def _get_redirect_uri() -> str:
    return (
        f"{str(get_environment_variable('NEXT_PUBLIC_URL')).rstrip('/')}/oauth/callback"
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
def oauth_authorize():
    config = _get_authentik_config()

    redirect_uri = _get_redirect_uri()

    state = secrets.token_urlsafe(32)

    params = {
        "response_type": "code",
        "client_id": config["client_id"],
        "redirect_uri": redirect_uri,
        "scope": "openid profile email",
        "state": state,
    }

    url = f"{config['authorize_url']}?{urlencode(params)}"
    response = RedirectResponse(url=url, status_code=302)
    response.set_cookie(
        key="oauth_state",
        value=state,
        httponly=True,
        samesite="lax",
        max_age=OAUTH_STATE_COOKIE_MAX_AGE,
    )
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
    oauth_state = request.cookies.get("oauth_state")

    if oauth_state is None or not secrets.compare_digest(oauth_state, state):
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
    redirect_response.delete_cookie(key="oauth_state")
    return redirect_response
