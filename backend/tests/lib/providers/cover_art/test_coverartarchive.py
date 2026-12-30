from unittest.mock import AsyncMock, MagicMock

from lib.models.library import CoverArtCandidate
from lib.providers.cover_art import coverartarchive
from lib.providers.cover_art.coverartarchive import CoverArtArchiveProvider


def _patch_musicbrainz(monkeypatch):
    provider = MagicMock()
    provider.get_recording_releases = AsyncMock(
        return_value=[{"id": "rel-1", "title": "Album", "artist_name": "Artist"}]
    )
    provider.search_release_groups = AsyncMock(
        return_value=[MagicMock(id="rg-1", title="Album")]
    )
    monkeypatch.setattr(
        coverartarchive, "MusicBrainzMetadataProvider", lambda: provider
    )
    return provider


class TestSearchCoverArt:
    async def test_maps_releases_from_musicbrainz_id(self, monkeypatch):
        provider = _patch_musicbrainz(monkeypatch)

        result = await CoverArtArchiveProvider().search_cover_art(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )

        provider.get_recording_releases.assert_awaited_once_with("rec-1")
        assert result == [
            CoverArtCandidate(
                source="coverartarchive",
                url="https://coverartarchive.org/release/rel-1/front-1200",
                thumbnail_url="https://coverartarchive.org/release/rel-1/front-250",
                title="Album",
                artist_name="Artist",
            )
        ]

    async def test_falls_back_to_artist_name_for_releases(self, monkeypatch):
        provider = _patch_musicbrainz(monkeypatch)
        provider.get_recording_releases = AsyncMock(
            return_value=[{"id": "rel-1", "title": "Album"}]
        )

        result = await CoverArtArchiveProvider().search_cover_art(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )

        assert result[0].artist_name == "Artist"

    async def test_skips_releases_without_id(self, monkeypatch):
        provider = _patch_musicbrainz(monkeypatch)
        provider.get_recording_releases = AsyncMock(
            return_value=[{"id": "", "title": "Album"}]
        )

        result = await CoverArtArchiveProvider().search_cover_art(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )

        assert result == []

    async def test_searches_release_groups_without_musicbrainz_id(self, monkeypatch):
        provider = _patch_musicbrainz(monkeypatch)

        result = await CoverArtArchiveProvider().search_cover_art(
            artist_name="Artist", album_name="Album", musicbrainz_id=""
        )

        provider.get_recording_releases.assert_not_awaited()
        provider.search_release_groups.assert_awaited_once_with(
            artist_name="Artist", album_name="Album", limit=6
        )
        assert result == [
            CoverArtCandidate(
                source="coverartarchive",
                url="https://coverartarchive.org/release-group/rg-1/front-1200",
                thumbnail_url="https://coverartarchive.org/release-group/rg-1/front-250",
                title="Album",
                artist_name="Artist",
            )
        ]

    async def test_returns_empty_without_criteria(self, monkeypatch):
        provider = _patch_musicbrainz(monkeypatch)

        result = await CoverArtArchiveProvider().search_cover_art(
            artist_name="", album_name="", musicbrainz_id=""
        )

        provider.get_recording_releases.assert_not_awaited()
        provider.search_release_groups.assert_not_awaited()
        assert result == []
