from unittest.mock import AsyncMock, MagicMock

from lib.models.library import CoverArtCandidate
from lib.providers.cover_art import deezer as deezer_cover_art
from lib.providers.cover_art.deezer import DeezerCoverArtProvider


def _patch_deezer(monkeypatch):
    provider = MagicMock()
    provider.search_albums = AsyncMock(
        return_value=[
            {
                "url": "https://cdn-images.dzcdn.net/cover.jpg",
                "thumbnail_url": "https://cdn-images.dzcdn.net/thumb.jpg",
                "title": "Album",
                "artist_name": "Artist",
            }
        ]
    )
    monkeypatch.setattr(deezer_cover_art, "DeezerMetadataProvider", lambda: provider)
    return provider


class TestSearchCoverArt:
    async def test_maps_albums_to_candidates(self, monkeypatch):
        provider = _patch_deezer(monkeypatch)

        result = await DeezerCoverArtProvider().search_cover_art(
            artist_name="Artist", album_name="Album", musicbrainz_id=""
        )

        provider.search_albums.assert_awaited_once_with(
            artist_name="Artist", album_name="Album", limit=6
        )
        assert result == [
            CoverArtCandidate(
                source="deezer",
                url="https://cdn-images.dzcdn.net/cover.jpg",
                thumbnail_url="https://cdn-images.dzcdn.net/thumb.jpg",
                title="Album",
                artist_name="Artist",
            )
        ]

    async def test_searches_with_album_only(self, monkeypatch):
        provider = _patch_deezer(monkeypatch)

        result = await DeezerCoverArtProvider().search_cover_art(
            artist_name="", album_name="Album", musicbrainz_id=""
        )

        provider.search_albums.assert_awaited_once_with(
            artist_name="", album_name="Album", limit=6
        )
        assert result == [
            CoverArtCandidate(
                source="deezer",
                url="https://cdn-images.dzcdn.net/cover.jpg",
                thumbnail_url="https://cdn-images.dzcdn.net/thumb.jpg",
                title="Album",
                artist_name="Artist",
            )
        ]
