import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from fastapi import HTTPException

from db.models.recommendation import RecommendationProvider
from lib import providers
from lib.models.provider import ProviderAuthError
from lib.providers.recommendation.listenbrainz import (
    ListenBrainzRecommendationProvider,
)
from tests.lib.providers.conftest import load_fixture


def _make_provider() -> ListenBrainzRecommendationProvider:
    return ListenBrainzRecommendationProvider()


async def _no_sleep(_delay: float) -> None:
    """Stand-in for asyncio.sleep so retry tests do not wait on the backoff."""


class TestVerifyUsername:
    @respx.mock
    async def test_valid_user(self):
        username = "test_user"
        respx.get(f"https://api.listenbrainz.org/1/user/{username}/listen-count").mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/listen-count")
            )
        )
        provider = _make_provider()

        assert await provider.verify_username(username) is True

    @respx.mock
    async def test_invalid_user_404(self):
        username = "nobody"
        respx.get(f"https://api.listenbrainz.org/1/user/{username}/listen-count").mock(
            return_value=httpx.Response(404)
        )
        provider = _make_provider()

        assert await provider.verify_username(username) is False


class TestValidateProviderUsername:
    async def test_auth_error_becomes_bad_gateway(self, monkeypatch):
        recommendation_provider = MagicMock()
        recommendation_provider.verify_username = AsyncMock(
            side_effect=ProviderAuthError("ListenBrainz API key rejected")
        )
        monkeypatch.setattr(
            providers,
            "ListenBrainzRecommendationProvider",
            lambda: recommendation_provider,
        )

        with pytest.raises(HTTPException) as exc_info:
            await providers.validate_provider_username(
                provider=RecommendationProvider.listenbrainz, username="alice"
            )

        assert exc_info.value.status_code == 502
        assert "rejected" in exc_info.value.detail


class TestGetRecentTracks:
    @respx.mock
    async def test_returns_tracks(self):
        username = "test_user"
        respx.get(f"https://api.listenbrainz.org/1/user/{username}/listens").mock(
            return_value=httpx.Response(200, json=load_fixture("listenbrainz/listens"))
        )
        provider = _make_provider()
        result = await provider.get_recent_tracks(username=username, limit=10)

        assert len(result) > 0
        assert all(track.track_name for track in result)
        assert all(track.artist_name for track in result)
        assert all(track.album_name for track in result)
        assert all(track.duration for track in result)


class TestGetTopTracks:
    @respx.mock
    async def test_returns_tracks(self):
        route = respx.get(
            "https://api.listenbrainz.org/1/stats/user/test_user/recordings"
        ).mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/recordings")
            )
        )
        provider = _make_provider()
        result = await provider.get_top_tracks(
            username="test_user", period="7day", limit=10
        )

        assert route.calls.last.request.url.params["range"] == "week"
        assert len(result) > 0
        assert all(track.track_name for track in result)
        assert all(track.artist_name for track in result)
        assert all(track.musicbrainz_id for track in result)
        assert all(track.album_name for track in result)
        assert all(track.playcount for track in result)

    async def test_invalid_period(self):
        provider = _make_provider()

        with pytest.raises(HTTPException) as exc_info:
            await provider.get_top_tracks(username="alice", period="invalid")
        assert exc_info.value.status_code == 400


class TestGetSimilarTracks:
    @respx.mock
    async def test_returns_tracks(self):
        respx.get("https://api.listenbrainz.org/1/metadata/lookup/").mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/metadata-lookup")
            )
        )
        respx.get(
            "https://api.listenbrainz.org/1/lb-radio/artist/"
            "b9545342-1e6d-4dae-84ac-013374ad8d7c"
        ).mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/lb-radio-artist")
            )
        )
        respx.get("https://api.listenbrainz.org/1/metadata/recording/").mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/metadata-recording")
            )
        )

        provider = _make_provider()
        result = await provider.get_similar_tracks(
            artist_name="IU", track_name="Shopper", count=5
        )

        assert len(result) > 0
        assert all(track.track_name for track in result)
        assert all(track.artist_name for track in result)
        assert all(track.musicbrainz_id for track in result)
        assert all(track.year for track in result)
        assert all(track.duration for track in result)

    @respx.mock
    async def test_raises_after_timeout(self):
        route = respx.get("https://api.listenbrainz.org/1/metadata/lookup/").mock(
            side_effect=httpx.ReadTimeout("timed out")
        )

        provider = _make_provider()

        with pytest.raises(httpx.ReadTimeout):
            await provider.get_similar_tracks(
                artist_name="IU", track_name="Shopper", count=5
            )

        assert route.call_count == ListenBrainzRecommendationProvider.RETRY_ATTEMPTS

    @respx.mock
    async def test_enrichment_timeout_raises_and_is_not_cached(self):
        respx.get("https://api.listenbrainz.org/1/metadata/lookup/").mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/metadata-lookup")
            )
        )
        respx.get(
            "https://api.listenbrainz.org/1/lb-radio/artist/"
            "b9545342-1e6d-4dae-84ac-013374ad8d7c"
        ).mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/lb-radio-artist")
            )
        )
        route = respx.get("https://api.listenbrainz.org/1/metadata/recording/").mock(
            side_effect=httpx.ReadTimeout("timed out")
        )

        cache = ListenBrainzRecommendationProvider.get_similar_tracks.cache
        cache.clear()

        provider = _make_provider()

        with pytest.raises(httpx.ReadTimeout):
            await provider.get_similar_tracks(
                artist_name="IU", track_name="Shopper", count=5
            )

        assert route.call_count == ListenBrainzRecommendationProvider.RETRY_ATTEMPTS
        assert len(cache) == 0

    @respx.mock
    async def test_retries_after_timeout(self):
        route = respx.get("https://api.listenbrainz.org/1/metadata/lookup/").mock(
            side_effect=[
                httpx.ReadTimeout("timed out"),
                httpx.Response(
                    200, json=load_fixture("listenbrainz/metadata-lookup")
                ),
            ]
        )
        respx.get(
            "https://api.listenbrainz.org/1/lb-radio/artist/"
            "b9545342-1e6d-4dae-84ac-013374ad8d7c"
        ).mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/lb-radio-artist")
            )
        )
        respx.get("https://api.listenbrainz.org/1/metadata/recording/").mock(
            return_value=httpx.Response(
                200, json=load_fixture("listenbrainz/metadata-recording")
            )
        )

        provider = _make_provider()
        result = await provider.get_similar_tracks(
            artist_name="IU", track_name="Shopper", count=5
        )

        assert route.call_count == 2
        assert len(result) > 0


class TestServerErrorRetry:
    @respx.mock
    async def test_retries_on_500(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        route = respx.get(
            "https://api.listenbrainz.org/1/user/test_user/listens"
        ).mock(
            side_effect=[
                httpx.Response(500),
                httpx.Response(200, json=load_fixture("listenbrainz/listens")),
            ]
        )

        provider = _make_provider()
        result = await provider.get_recent_tracks(username="test_user", limit=10)

        assert route.call_count == 2
        assert len(result) > 0

    @respx.mock
    async def test_raises_after_500s(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        route = respx.get(
            "https://api.listenbrainz.org/1/user/test_user/listens"
        ).mock(return_value=httpx.Response(500))

        provider = _make_provider()

        with pytest.raises(httpx.HTTPStatusError):
            await provider.get_recent_tracks(username="test_user", limit=10)

        assert route.call_count == ListenBrainzRecommendationProvider.RETRY_ATTEMPTS
