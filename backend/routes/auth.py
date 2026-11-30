from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel

from db.models.user import User
from db.session import SessionDep
from db.user import count_users, create_user, get_user_by_username
from lib.auth import (
    ACCESS_TOKEN_COOKIE_MAX_AGE,
    ALGORITHM,
    AUTH_SECRET_KEY,
    _get_password_hash,
    authenticate_user,
    clear_logout,
    create_access_token,
    get_current_user,
    record_logout,
)

router = APIRouter()


class Token(BaseModel):
    access_token: str
    token_type: str


class RegisterUserRequest(BaseModel):
    username: str
    password: str


@router.get(
    path="/me",
    summary="Get current user",
    description="Retrieve information about the currently authenticated user.",
    responses={
        200: {
            "description": "Current user retrieved successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {"id": "1", "username": "jerald", "is_admin": True},
                    }
                }
            },
        }
    },
)
async def read_me(user: Annotated[User, Depends(get_current_user)]) -> User:
    del user.password
    return user


@router.post(
    path="/login",
    summary="Login",
    description="Authenticate a user and return an access token.",
    responses={
        200: {
            "description": "Login successful",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {
                            "access_token": "<jwt_token>",
                            "token_type": "bearer",
                        },
                    }
                }
            },
        },
        401: {
            "description": "Invalid credentials",
            "content": {
                "application/json": {
                    "example": {
                        "success": False,
                        "error": {
                            "code": 401,
                            "name": "Unauthorized",
                            "message": "Incorrect username or password",
                        },
                    }
                }
            },
        },
    },
)
async def login(
    response: Response,
    session: SessionDep,
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
):
    user = authenticate_user(
        session=session, username=form_data.username, password=form_data.password
    )

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token = create_access_token(data={"sub": user.username})
    clear_logout(user.username)
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_COOKIE_MAX_AGE,
    )

    return Token(access_token=access_token, token_type="bearer")


@router.post(
    path="/register",
    summary="Register",
    description="Create a new user account.",
    responses={
        200: {
            "description": "User registered successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {
                            "access_token": "<jwt_token>",
                            "token_type": "bearer",
                        },
                    }
                }
            },
        },
        400: {
            "description": "Username already exists",
            "content": {
                "application/json": {
                    "example": {
                        "success": False,
                        "error": {
                            "code": 400,
                            "name": "Bad Request",
                            "message": "Username already exists",
                        },
                    }
                }
            },
        },
    },
)
async def register(response: Response, session: SessionDep, item: RegisterUserRequest):
    existing_user = get_user_by_username(session=session, username=item.username)

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Username already exists",
        )

    is_first_user = count_users(session=session) == 0

    new_user = User(
        username=item.username,
        password=_get_password_hash(item.password),
        oauth_id=None,
        is_admin=is_first_user,
    )

    create_user(session=session, user=new_user)
    access_token = create_access_token(data={"sub": new_user.username})
    clear_logout(new_user.username)
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        max_age=ACCESS_TOKEN_COOKIE_MAX_AGE,
    )

    return Token(access_token=access_token, token_type="bearer")


@router.post(
    path="/logout",
    summary="Logout",
    description="Logout the current user by clearing the access token cookie.",
    responses={
        200: {
            "description": "Logout successful",
            "content": {
                "application/json": {
                    "example": {"success": True, "data": "Logged out successfully"}
                }
            },
        }
    },
)
def logout(request: Request, response: Response):
    access_token = request.cookies.get("access_token")

    if access_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    try:
        payload = jwt.decode(access_token, AUTH_SECRET_KEY, algorithms=[ALGORITHM])
        username = payload.get("sub")

        if username is not None:
            record_logout(username)
    except jwt.InvalidTokenError:
        pass  # Nothing to revoke, but the cookie must still be cleared.

    response.delete_cookie(key="access_token")
    return "Logged out successfully"
