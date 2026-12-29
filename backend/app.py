import asyncio
import json
import logging
import logging.config
import os
from collections.abc import Callable
from http import HTTPStatus

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles

from db.models.music_server_user import MusicServerProvider, MusicServerUser
from db.music_server_user import (
    create_music_server_user,
    get_music_server_user_by_username,
)
from db.recommendation import get_recommendations
from db.session import get_isolated_session
from db.sync import get_syncs
from db.upgrade_session import fail_interrupted_upgrade_sessions
from lib.cron import create_job, scheduler
from lib.env import get_environment_variable
from lib.library import trigger_library_sweep
from lib.logs import LOG_BACKUP_COUNT, LOG_FILE, LOG_MAX_BYTES
from lib.providers import get_provider
from lib.providers.playlist.base import MusicPlaylistProvider
from lib.providers.playlist.navidrome import NavidromeProvider
from lib.recommendation import generate_recommendations
from lib.sync import sync_playlist
from routes import OPENAPI_TAGS, register_routes

load_dotenv()

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()


logging.config.dictConfig(
    {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {
                "format": "[%(asctime)s] %(levelname)s [%(module)s]: %(message)s",
            },
            "access": {
                "format": "[%(asctime)s] %(levelname)s [%(module)s]: %(message)s",
            },
            "json": {
                "()": "lib.logs.JsonFormatter",
            },
        },
        "handlers": {
            "file": {
                "formatter": "json",
                "class": "logging.handlers.RotatingFileHandler",
                "filename": LOG_FILE,
                "maxBytes": LOG_MAX_BYTES,
                "backupCount": LOG_BACKUP_COUNT,
            },
            "default": {
                "formatter": "default",
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stderr",
            },
            "access": {
                "formatter": "default",
                "class": "logging.StreamHandler",
                "stream": "ext://sys.stdout",
            },
        },
        "loggers": {
            "uvicorn.error": {
                "level": LOG_LEVEL,
                "handlers": ["default", "file"],
                "propagate": False,
            },
            "uvicorn.access": {
                "level": LOG_LEVEL,
                "handlers": ["default", "file"],
                "propagate": False,
            },
        },
        "root": {
            "level": LOG_LEVEL,
            "handlers": ["default", "file"],
        },
    }
)

logger = logging.getLogger(__name__)


class ApiResponseMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Callable):
        response: Response = await call_next(request)
        content_type = response.headers.get("content-type", "").split(";")[0].strip()

        if (
            not request.url.path.startswith("/api")
            or request.method == "OPTIONS"
            or response.status_code > 300
            or content_type != "application/json"
        ):
            return response

        body: bytes = b""
        async for chunk in response.body_iterator:  # type: ignore[attr-defined]
            body += chunk

        data = json.loads(body.decode("utf-8"))
        content = {"success": 200 <= response.status_code < 300, "data": data}
        formatted_response = JSONResponse(
            content=content, status_code=response.status_code
        )

        for k, v in response.headers.items():
            if k.lower() not in ("content-length", "content-type"):
                formatted_response.headers[k] = v
        return formatted_response


async def ensure_navidrome_user(provider: NavidromeProvider) -> None:
    """Validate Navidrome admin credentials and seed the MusicServerUser in the database.

    Raises:
        RuntimeError: If the admin credentials are invalid.
    """
    username = str(get_environment_variable("NAVIDROME_USERNAME", ignore_error=False))
    password = str(get_environment_variable("NAVIDROME_PASSWORD", ignore_error=False))

    if not await provider.verify_user_credentials(username, password):
        raise RuntimeError(
            "Navidrome admin credentials are invalid. "
            "Check NAVIDROME_USERNAME and NAVIDROME_PASSWORD environment variables."
        )

    with get_isolated_session() as session:
        existing_user = get_music_server_user_by_username(
            session=session,
            username=username,
            provider=MusicServerProvider.navidrome,
        )

        if not existing_user:
            new_user = MusicServerUser(
                username=username,
                provider=MusicServerProvider.navidrome,
                password=password,
            )
            create_music_server_user(session=session, user=new_user)
    logger.info("Navidrome credentials verified, admin user seeded in database")


async def wait_for_provider_ready(
    provider: MusicPlaylistProvider,
    *,
    max_attempts: int = 8,
    initial_delay: float = 2.0,
    max_delay: float = 30.0,
) -> None:
    """Retry ensure_download_library_exists() with exponential backoff."""

    delay = initial_delay
    for attempt in range(1, max_attempts + 1):
        try:
            await provider.ensure_download_library_exists()
            return

        except (httpx.HTTPStatusError, httpx.RequestError) as e:
            if attempt == max_attempts:
                raise RuntimeError(
                    f"Jellyfin did not become ready after {max_attempts} attempts"
                ) from e
            logger.warning(
                f"Jellyfin not ready yet ({e}), retrying in {delay}s "
                f"(attempt {attempt}/{max_attempts})"
            )

            await asyncio.sleep(delay)
            delay = min(delay * 2, max_delay)


def create_cron_jobs():
    logger.info("Starting up application and initializing cron jobs")

    provider = get_provider()

    with get_isolated_session() as session:
        syncs = get_syncs(session=session)
        recommendations = get_recommendations(session=session)

    for sync_config in syncs:
        if sync_config.enable_sync and sync_config.cron_expression:
            logger.info(
                f"Registering cron job for sync config {sync_config.id} with cron expression: {sync_config.cron_expression}"
            )
            create_job(
                func=sync_playlist,
                kwargs={"sync_config": sync_config, "provider": provider},
                cron_expression=sync_config.cron_expression,
                job_id=str(sync_config.id),
            )

    for recommendation in recommendations:
        if recommendation.cron_expression:
            logger.info(
                f"Registering cron job for recommendation {recommendation.id} with cron expression: {recommendation.cron_expression}"
            )
            create_job(
                func=generate_recommendations,
                kwargs={"recommendation": recommendation, "provider": provider},
                cron_expression=recommendation.cron_expression,
                job_id=str(recommendation.id),
            )


def create_app() -> FastAPI:
    app = FastAPI(
        openapi_tags=OPENAPI_TAGS,
        responses={
            401: {
                "description": "Invalid authentication credentials",
                "content": {
                    "application/json": {
                        "example": {
                            "success": False,
                            "error": {
                                "code": 401,
                                "name": "Unauthorized",
                                "message": "Invalid authentication credentials",
                            },
                        }
                    }
                },
            },
        },
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(ApiResponseMiddleware)
    register_routes(app)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, e: HTTPException):
        try:
            name = HTTPStatus(e.status_code).phrase
        except ValueError:
            name = "HTTP Error"
        payload = {
            "success": False,
            "error": {
                "code": e.status_code,
                "name": name,
                "message": e.detail,
            },
        }
        return JSONResponse(status_code=e.status_code, content=payload)

    @app.exception_handler(Exception)
    async def exception_handler(_, e: Exception):
        logger.exception("Unhandled exception")
        payload = {
            "success": False,
            "error": {
                "code": 500,
                "name": "Internal Server Error",
                "message": "Something went wrong",
            },
        }
        return JSONResponse(status_code=500, content=payload)

    @app.on_event("startup")
    async def startup_event():
        get_environment_variable("AUTH_SECRET_KEY", ignore_error=False)

        with get_isolated_session() as session:
            interrupted = fail_interrupted_upgrade_sessions(session)

        if interrupted:
            logger.info(
                f"Marked {interrupted} interrupted upgrade session(s) as failed"
            )

        scheduler.start()

        provider = get_provider()
        await wait_for_provider_ready(provider)

        if isinstance(provider, NavidromeProvider):
            await ensure_navidrome_user(provider)

        create_cron_jobs()
        trigger_library_sweep(force=True)

    @app.on_event("shutdown")
    def shutdown_event():
        scheduler.shutdown()

    _static_dir = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "..", "web", "dist"
    )

    if os.path.isdir(_static_dir):
        _assets_dir = os.path.join(_static_dir, "assets")

        if os.path.isdir(_assets_dir):
            app.mount(
                "/assets", StaticFiles(directory=_assets_dir), name="static-assets"
            )

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            resolved_static = os.path.realpath(_static_dir)
            file_path = os.path.realpath(os.path.join(_static_dir, full_path))
            is_within_static_folder = (
                file_path.startswith(resolved_static + os.sep)
                or file_path == resolved_static
            )

            if full_path and os.path.isfile(file_path) and is_within_static_folder:
                return FileResponse(file_path)

            return FileResponse(os.path.join(_static_dir, "index.html"))

    return app


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )

    openapi_schema["components"]["securitySchemes"] = {
        "BearerAuth": {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": "Bearer token in Authorization header, or access_token cookie",
        }
    }

    openapi_schema["security"] = [{"Bearer Auth": []}]
    app.openapi_schema = openapi_schema
    return app.openapi_schema


app = create_app()
app.openapi = custom_openapi
