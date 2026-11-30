from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from db.models.music_server_user import MusicServerProvider, MusicServerUser
from db.models.recommendation import (
    Recommendation,
    RecommendationProvider,
    RecommendationStrategy,
)
from lib import providers
from lib.models.provider import ProviderAuthError
from routes import recommendation as recommendation_routes
from routes.recommendation import CreateOrUpdateRecommendationRequest


def _make_request(**overrides) -> CreateOrUpdateRecommendationRequest:
    values = {
        "username": "alice",
        "strategy": RecommendationStrategy.top_tracks,
        "cron_expression": "0 0 * * *",
        "playlist_name": "Recs",
        "provider": RecommendationProvider.lastfm,
    }
    values.update(overrides)
    return CreateOrUpdateRecommendationRequest(**values)


def _make_music_server_user(**overrides) -> MusicServerUser:
    values = {
        "username": "alice",
        "provider": MusicServerProvider.jellyfin,
        "lastfm_username": "alice_lfm",
        "listenbrainz_username": "alice_lb",
    }
    values.update(overrides)
    return MusicServerUser(**values)


def _patch_create_collaborators(monkeypatch, music_server_user) -> None:
    monkeypatch.setattr(
        recommendation_routes,
        "get_music_server_user_by_username",
        lambda **_: music_server_user,
    )
    monkeypatch.setattr(
        recommendation_routes, "get_provider_enum", lambda: MusicServerProvider.jellyfin
    )
    monkeypatch.setattr(recommendation_routes, "get_provider", lambda: object())
    monkeypatch.setattr(recommendation_routes, "create_recommendation", MagicMock())
    monkeypatch.setattr(recommendation_routes, "create_job", MagicMock())


def _patch_update_collaborators(monkeypatch, recommendation, music_server_user) -> None:
    provider = MagicMock()
    provider.update_playlist_visibility = AsyncMock()

    monkeypatch.setattr(
        recommendation_routes,
        "get_recommendation_by_id",
        lambda **_: recommendation,
    )
    monkeypatch.setattr(
        recommendation_routes,
        "get_music_server_user_by_username",
        lambda **_: music_server_user,
    )
    monkeypatch.setattr(
        recommendation_routes, "get_provider_enum", lambda: MusicServerProvider.jellyfin
    )
    monkeypatch.setattr(recommendation_routes, "get_provider", lambda: provider)
    monkeypatch.setattr(recommendation_routes, "decrypt", lambda value: "password")
    monkeypatch.setattr(recommendation_routes, "update_recommendation", MagicMock())
    monkeypatch.setattr(recommendation_routes, "update_job", MagicMock())
    return provider


def _patch_lastfm(monkeypatch, verify_username: AsyncMock):
    provider = MagicMock()
    provider.verify_username = verify_username
    monkeypatch.setattr(providers, "LastFMRecommendationProvider", lambda: provider)
    return provider


def _patch_listenbrainz(monkeypatch, verify_username: AsyncMock):
    provider = MagicMock()
    provider.verify_username = verify_username
    monkeypatch.setattr(
        providers, "ListenBrainzRecommendationProvider", lambda: provider
    )
    return provider


class TestCreateRecommendationUsernameValidation:
    async def test_key_rejection_does_not_persist(self, monkeypatch):
        _patch_create_collaborators(monkeypatch, _make_music_server_user())
        _patch_lastfm(
            monkeypatch,
            AsyncMock(side_effect=ProviderAuthError("Last.fm Pro required")),
        )

        with pytest.raises(HTTPException) as exc_info:
            await recommendation_routes._create_recommendation(
                item=_make_request(), session=MagicMock()
            )

        assert exc_info.value.status_code == 502
        assert "Pro" in exc_info.value.detail
        recommendation_routes.create_recommendation.assert_not_called()
        recommendation_routes.create_job.assert_not_called()

    async def test_valid_username_and_key_persists(self, monkeypatch):
        _patch_create_collaborators(monkeypatch, _make_music_server_user())
        verify_username = AsyncMock(return_value=True)
        _patch_lastfm(monkeypatch, verify_username)

        result = await recommendation_routes._create_recommendation(
            item=_make_request(), session=MagicMock()
        )

        verify_username.assert_awaited_once_with(username="alice_lfm")
        recommendation_routes.create_recommendation.assert_called_once()
        recommendation_routes.create_job.assert_called_once()
        assert result["id"]

    async def test_missing_provider_username_skips_validation(self, monkeypatch):
        _patch_create_collaborators(
            monkeypatch, _make_music_server_user(lastfm_username="")
        )
        verify_username = AsyncMock(return_value=True)
        _patch_lastfm(monkeypatch, verify_username)

        await recommendation_routes._create_recommendation(
            item=_make_request(), session=MagicMock()
        )

        verify_username.assert_not_awaited()
        recommendation_routes.create_recommendation.assert_called_once()
        recommendation_routes.create_job.assert_called_once()

    async def test_listenbrainz_uses_listenbrainz_username(self, monkeypatch):
        _patch_create_collaborators(monkeypatch, _make_music_server_user())
        verify_username = AsyncMock(return_value=True)
        _patch_listenbrainz(monkeypatch, verify_username)

        await recommendation_routes._create_recommendation(
            item=_make_request(provider=RecommendationProvider.listenbrainz),
            session=MagicMock(),
        )

        verify_username.assert_awaited_once_with(username="alice_lb")
        recommendation_routes.create_recommendation.assert_called_once()

    async def test_blend_skips_owner_username_validation(self, monkeypatch):
        _patch_create_collaborators(monkeypatch, _make_music_server_user())
        verify_username = AsyncMock(return_value=True)
        _patch_lastfm(monkeypatch, verify_username)
        validate_owner = AsyncMock()
        monkeypatch.setattr(
            recommendation_routes, "_validate_owner_provider_username", validate_owner
        )

        await recommendation_routes._create_recommendation(
            item=_make_request(
                strategy=RecommendationStrategy.blend,
                blend_users=["alice", "bob"],
            ),
            session=MagicMock(),
        )

        validate_owner.assert_not_awaited()
        assert verify_username.await_count == 2
        recommendation_routes.create_recommendation.assert_called_once()
        recommendation_routes.create_job.assert_called_once()


class TestUpdateRecommendationUsernameValidation:
    async def test_key_rejection_does_not_persist(self, monkeypatch):
        recommendation = Recommendation(
            username="alice",
            provider=RecommendationProvider.lastfm,
            strategy=RecommendationStrategy.top_tracks,
            cron_expression="0 0 * * *",
            playlist_name="Recs",
        )
        _patch_update_collaborators(
            monkeypatch, recommendation, _make_music_server_user()
        )
        _patch_lastfm(
            monkeypatch,
            AsyncMock(side_effect=ProviderAuthError("Last.fm Pro required")),
        )

        with pytest.raises(HTTPException) as exc_info:
            await recommendation_routes._update_recommendation(
                recommendation_id=str(recommendation.id),
                item=_make_request(),
                session=MagicMock(),
            )

        assert exc_info.value.status_code == 502
        recommendation_routes.update_recommendation.assert_not_called()
        recommendation_routes.update_job.assert_not_called()

    async def test_blend_skips_owner_username_validation(self, monkeypatch):
        recommendation = Recommendation(
            username="alice",
            provider=RecommendationProvider.lastfm,
            strategy=RecommendationStrategy.top_tracks,
            cron_expression="0 0 * * *",
            playlist_name="Recs",
        )
        _patch_update_collaborators(
            monkeypatch, recommendation, _make_music_server_user()
        )
        validate_owner = AsyncMock()
        monkeypatch.setattr(
            recommendation_routes, "_validate_owner_provider_username", validate_owner
        )

        await recommendation_routes._update_recommendation(
            recommendation_id=str(recommendation.id),
            item=_make_request(
                strategy=RecommendationStrategy.blend,
                blend_users=["alice", "bob"],
            ),
            session=MagicMock(),
        )

        validate_owner.assert_not_awaited()
        recommendation_routes.update_recommendation.assert_called_once()
        recommendation_routes.update_job.assert_called_once()
