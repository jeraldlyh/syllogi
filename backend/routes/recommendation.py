from typing import Self

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel, Field, model_validator

from db.models.recommendation import (
    Recommendation,
    RecommendationProvider,
    RecommendationSession,
    RecommendationStatus,
    RecommendationStrategy,
)
from db.music_server_user import get_music_server_user_by_username
from db.recommendation import (
    create_recommendation,
    delete_recommendation,
    get_recommendation_by_id,
    get_recommendations,
    update_recommendation,
)
from db.recommendation_session import create_recommendation_session
from db.session import SessionDep
from lib.cron import create_job, delete_job, update_job
from lib.crypto import decrypt
from lib.providers import (
    get_provider,
    get_provider_enum,
    validate_provider_username,
)
from lib.recommendation import (
    generate_recommendations,
    generate_recommendations_task,
)
from lib.utils import get_now

router = APIRouter()


class CreateOrUpdateRecommendationRequest(BaseModel):
    username: str = Field(min_length=1)
    strategy: RecommendationStrategy = Field(min_length=1)
    requested_count: int = Field(default=50, ge=1, le=50)
    cron_expression: str = Field(min_length=1)
    is_public: bool = Field(default=False)
    playlist_name: str = Field(min_length=1, max_length=256)
    blend_users: list[str] | None = Field(default=None)
    provider: RecommendationProvider = Field(min_length=1)

    @model_validator(mode="after")
    def validate_blend_users(self) -> Self:
        if self.strategy == RecommendationStrategy.blend:
            self.is_public = True

            if not self.blend_users or len(self.blend_users) < 2:
                raise ValueError(
                    "There must be at least 2 blend_users for the 'blend' strategy"
                )
            for username in self.blend_users:
                if not username:
                    raise ValueError("Each blend user must be a non-empty string")
        else:
            self.blend_users = None
        return self


async def _validate_owner_provider_username(
    *, session: SessionDep, username: str, provider: RecommendationProvider
) -> None:
    music_server_user = get_music_server_user_by_username(
        session=session, username=username, provider=get_provider_enum()
    )

    if not music_server_user:
        return

    provider_username = (
        music_server_user.lastfm_username
        if provider == RecommendationProvider.lastfm
        else music_server_user.listenbrainz_username
    )
    await validate_provider_username(provider=provider, username=provider_username)


@router.get(
    path="",
    summary="Get recommendation settings",
    description="Retrieve a list of all recommendation settings.",
    responses={
        200: {
            "description": "List of recommendation settings retrieved successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": [
                            {
                                "id": "2baf7b6b-87de-4289-bdd8-42f138f8c9e1",
                                "username": "johndoe",
                                "strategy": "mixed",
                                "requested_count": 50,
                                "cron_expression": "0 0 * * *",
                            }
                        ],
                    }
                }
            },
        },
    },
)
def _get_recommendation(session: SessionDep) -> list[dict]:
    recommendations = get_recommendations(session=session)

    return [recommendation.to_dict() for recommendation in recommendations]


@router.post(
    path="",
    summary="Create recommendation",
    description="Create recommendation for a Jellyfin user.",
    responses={
        200: {
            "description": "Recommendation created successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {"id": "2baf7b6b-87de-4289-bdd8-42f138f8c9e1"},
                    }
                }
            },
        },
    },
)
async def _create_recommendation(
    item: CreateOrUpdateRecommendationRequest,
    session: SessionDep,
) -> dict[str, str]:
    if item.blend_users:
        for blend_user in item.blend_users:
            await validate_provider_username(
                provider=item.provider, username=blend_user
            )

    if item.strategy != RecommendationStrategy.blend:
        await _validate_owner_provider_username(
            session=session, username=item.username, provider=item.provider
        )

    recommendation = Recommendation(
        username=item.username,
        strategy=item.strategy,
        requested_count=item.requested_count,
        cron_expression=item.cron_expression,
        is_public=item.is_public,
        playlist_name=item.playlist_name,
        blend_users=item.blend_users,
        provider=item.provider,
    )
    provider = get_provider()

    create_recommendation(session=session, recommendation_setting=recommendation)
    create_job(
        func=generate_recommendations,
        kwargs={"recommendation": recommendation, "provider": provider},
        cron_expression=item.cron_expression,
        job_id=str(recommendation.id),
    )

    return {"id": str(recommendation.id)}


@router.put(
    path="/{recommendation_id}",
    summary="Update recommendation",
    description="Update recommendation by ID.",
    responses={
        200: {
            "description": "Recommendation updated successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {"message": "Recommendation updated successfully"},
                    }
                }
            },
        },
        400: {
            "description": "Recommendation not found",
            "content": {
                "application/json": {
                    "example": {
                        "success": False,
                        "error": {
                            "code": 400,
                            "name": "Bad Request",
                            "message": "Unable to find recommendation: <recommendation_id>",
                        },
                    }
                }
            },
        },
    },
)
async def _update_recommendation(
    recommendation_id: str,
    item: CreateOrUpdateRecommendationRequest,
    session: SessionDep,
) -> dict[str, str]:
    recommendation = get_recommendation_by_id(
        session=session, recommendation_id=recommendation_id
    )

    if not recommendation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unable to find recommendation: {recommendation_id}",
        )

    music_server_user = get_music_server_user_by_username(
        session=session, provider=get_provider_enum(), username=recommendation.username
    )

    if not music_server_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unable to find music server user: {id}",
        )

    if item.strategy != RecommendationStrategy.blend:
        await _validate_owner_provider_username(
            session=session, username=item.username, provider=item.provider
        )

    recommendation.username = item.username
    recommendation.strategy = item.strategy
    recommendation.requested_count = item.requested_count
    recommendation.cron_expression = item.cron_expression
    recommendation.is_public = item.is_public
    recommendation.playlist_name = item.playlist_name
    recommendation.blend_users = item.blend_users
    recommendation.provider = item.provider

    update_recommendation(
        session=session,
        recommendation_setting=recommendation,
    )

    provider = get_provider()
    await provider.update_playlist_visibility(
        playlist_name=recommendation.playlist_name,
        is_public=recommendation.is_public,
        username=music_server_user.username,
        password=decrypt(music_server_user.password),
    )
    update_job(
        func=generate_recommendations,
        kwargs={"recommendation": recommendation, "provider": provider},
        cron_expression=item.cron_expression,
        job_id=str(recommendation_id),
    )

    return {"message": "Recommendation updated successfully"}


@router.delete(
    path="/{id}",
    summary="Delete recommendation",
    description="Delete recommendation by ID.",
    responses={
        200: {
            "description": "Recommendation deleted successfully",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {"message": "Recommendation deleted successfully"},
                    }
                }
            },
        },
        400: {
            "description": "Recommendation not found",
            "content": {
                "application/json": {
                    "example": {
                        "success": False,
                        "error": {
                            "code": 400,
                            "name": "Bad Request",
                            "message": "Unable to find recommendation setting: <recommendation_id>",
                        },
                    }
                }
            },
        },
    },
)
def _delete_recommendation(
    id: str,
    session: SessionDep,
) -> dict[str, str]:
    recommendation = get_recommendation_by_id(session=session, recommendation_id=id)

    if not recommendation:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unable to find recommendation setting: {id}",
        )

    delete_recommendation(session=session, recommendation_setting=recommendation)
    delete_job(job_id=str(id))

    return {"message": "Recommendation deleted successfully"}


@router.post(
    path="/generate",
    summary="Generate track recommendations",
    description="Generate track recommendations for a user based on their listening history.",
    responses={
        200: {
            "description": "Recommendation session created",
            "content": {
                "application/json": {
                    "example": {
                        "success": True,
                        "data": {"id": "2baf7b6b-87de-4289-bdd8-42f138f8c9e1"},
                    }
                }
            },
        },
    },
)
def _generate_recommendations(
    recommendation: Recommendation,
    background_tasks: BackgroundTasks,
    session: SessionDep,
) -> dict[str, str]:
    username = recommendation.username
    started_at = get_now()
    provider = get_provider()

    recommendation_session = RecommendationSession(
        username=username,
        provider=recommendation.provider,
        strategy=recommendation.strategy,
        requested_count=recommendation.requested_count,
        generated_count=0,
        playlist_name=recommendation.playlist_name,
        blend_users=recommendation.blend_users,
        started_at=started_at,
        finished_at=started_at,
        duration_seconds=0,
        status=RecommendationStatus.pending,
    )
    create_recommendation_session(
        session=session,
        recommendation_session=recommendation_session,
    )

    background_tasks.add_task(
        generate_recommendations_task,
        provider=provider,
        recommendation_session_id=recommendation_session.id,
        recommendation_id=recommendation.id,
        blend_users=recommendation.blend_users,
    )

    return {"id": str(recommendation_session.id)}
