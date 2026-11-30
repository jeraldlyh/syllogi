from unittest.mock import AsyncMock, MagicMock

from lib.models.chart import ChartTrendingTrack
from lib.models.provider import ProviderAuthError
from routes import charts


def _make_track(track_name: str) -> ChartTrendingTrack:
    return ChartTrendingTrack(
        artist_name="Artist",
        track_name=track_name,
        album_name="",
        duration=200,
        listeners=1000,
        playcount=5000,
        musicbrainz_id="mbid-123",
        image_url="",
    )


def _patch_providers(
    monkeypatch,
    *,
    lastfm_configured: bool,
    lastfm_tracks: list[ChartTrendingTrack],
    lastfm_error: Exception | None = None,
):
    deezer_tracks = [_make_track("Deezer Track")]

    deezer = MagicMock()
    deezer.get_chart_top_tracks = AsyncMock(return_value=deezer_tracks)

    lastfm = MagicMock()
    if lastfm_error is None:
        lastfm.get_chart_top_tracks = AsyncMock(return_value=lastfm_tracks)
    else:
        lastfm.get_chart_top_tracks = AsyncMock(side_effect=lastfm_error)

    monkeypatch.setattr(charts, "is_lastfm_configured", lambda: lastfm_configured)
    monkeypatch.setattr(charts, "get_provider", lambda: object())
    monkeypatch.setattr(charts, "is_track_in_provider", AsyncMock(return_value=False))
    monkeypatch.setattr(charts, "DeezerMetadataProvider", lambda: deezer)
    monkeypatch.setattr(charts, "LastFMMetadataProvider", lambda: lastfm)
    return lastfm, deezer


class TestTrendingChartProviderSelection:
    async def test_uses_lastfm_and_backfills_metadata_when_configured(
        self, monkeypatch
    ):
        tracks = [_make_track("Last.fm One"), _make_track("Last.fm Two")]
        for track in tracks:
            monkeypatch.setattr(track, "ensure_metadata", AsyncMock())

        _lastfm, deezer = _patch_providers(
            monkeypatch, lastfm_configured=True, lastfm_tracks=tracks
        )

        result = await charts._get_trending_tracks(limit=2)

        assert [item["track_name"] for item in result] == [
            "Last.fm One",
            "Last.fm Two",
        ]
        for track in tracks:
            track.ensure_metadata.assert_awaited_once()
        deezer.get_chart_top_tracks.assert_not_awaited()

    async def test_falls_back_to_deezer_when_lastfm_rejects_key(self, monkeypatch):
        tracks = [_make_track("Last.fm Track")]
        for track in tracks:
            monkeypatch.setattr(track, "ensure_metadata", AsyncMock())

        _lastfm, deezer = _patch_providers(
            monkeypatch,
            lastfm_configured=True,
            lastfm_tracks=tracks,
            lastfm_error=ProviderAuthError("rejected"),
        )

        result = await charts._get_trending_tracks(limit=1)

        assert [item["track_name"] for item in result] == ["Deezer Track"]
        deezer.get_chart_top_tracks.assert_awaited_once_with(limit=1)
        for track in tracks:
            track.ensure_metadata.assert_not_awaited()

    async def test_uses_deezer_without_backfill_when_lastfm_not_configured(
        self, monkeypatch
    ):
        lastfm, deezer = _patch_providers(
            monkeypatch, lastfm_configured=False, lastfm_tracks=[]
        )

        result = await charts._get_trending_tracks(limit=1)

        assert [item["track_name"] for item in result] == ["Deezer Track"]
        lastfm.get_chart_top_tracks.assert_not_awaited()
        deezer.get_chart_top_tracks.assert_awaited_once_with(limit=1)
