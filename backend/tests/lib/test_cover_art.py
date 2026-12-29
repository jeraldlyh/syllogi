import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from fastapi import HTTPException

from lib import cover_art as cover_lib
from lib.cover_art import (
    MAX_REDIRECTS,
    download_cover_art,
    is_allowed_cover_art_url,
    search_cover_art_candidates,
)
from lib.models.library import CoverArtCandidate


class TestIsAllowedCoverArtUrl:
    @pytest.mark.parametrize(
        "url",
        [
            "https://coverartarchive.org/release/x/front-1200",
            "https://ia800.us.archive.org/x.jpg",
            "https://archive.org/x",
            "https://e-cdns-images.dzcdn.net/x.jpg",
            "https://COVERARTARCHIVE.ORG/x",
            "https://coverartarchive.org./x",
        ],
    )
    def test_allows_trusted_hosts(self, url):
        assert is_allowed_cover_art_url(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            "http://coverartarchive.org/x",
            "https://evilarchive.org/x",
            "https://archive.org.evil.com/x",
            "https://archive.org@evil.com/x",
            "https://127.0.0.1/x",
            "https://[::1]/x",
            "https://dzcdn.net/x",
            "https://evil-dzcdn.net/x",
            "ftp://archive.org/x",
            "data:image/png;base64,xx",
        ],
    )
    def test_rejects_other_hosts_and_schemes(self, url):
        assert is_allowed_cover_art_url(url) is False


class TestDownloadCoverArtRedirects:
    @respx.mock
    async def test_rejects_redirect_chain_past_the_limit(self):
        urls = [
            f"https://coverartarchive.org/redirect/{index}"
            for index in range(MAX_REDIRECTS + 2)
        ]

        for index in range(MAX_REDIRECTS + 1):
            respx.get(urls[index]).mock(
                return_value=httpx.Response(302, headers={"location": urls[index + 1]})
            )

        with pytest.raises(HTTPException) as exc_info:
            await download_cover_art(urls[0])

        assert exc_info.value.status_code == 502
        assert exc_info.value.detail == "Too many cover art redirects"


class TestDownloadCoverArtInvalidURL:
    async def test_returns_400_for_invalid_url(self):
        with pytest.raises(HTTPException) as exc_info:
            await download_cover_art("https://coverartarchive.org:bad/front")

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Cover art URL is not valid"


class TestDownloadCoverArtTimeout:
    @respx.mock
    async def test_returns_504_when_download_exceeds_absolute_timeout(
        self, monkeypatch
    ):
        monkeypatch.setattr(cover_lib, "DOWNLOAD_TIMEOUT", 0.05)

        async def slow_response(request):
            await asyncio.sleep(0.2)
            return httpx.Response(200, content=b"\xff\xd8\xffdata")

        respx.get("https://coverartarchive.org/slow.jpg").mock(
            side_effect=slow_response
        )

        with pytest.raises(HTTPException) as exc_info:
            await download_cover_art("https://coverartarchive.org/slow.jpg")

        assert exc_info.value.status_code == 504
        assert exc_info.value.detail == "Cover art download timed out"


class TestSearchCoverArtCandidates:
    @staticmethod
    def _patch_providers(monkeypatch):
        coverart = MagicMock()
        coverart.search_cover_art = AsyncMock(
            return_value=[
                CoverArtCandidate(
                    source="coverartarchive",
                    url="https://coverartarchive.org/release/rel-1/front-1200",
                    thumbnail_url="https://coverartarchive.org/release/rel-1/front-250",
                    title="Album",
                    artist_name="Artist",
                )
            ]
        )
        deezer = MagicMock()
        deezer.search_cover_art = AsyncMock(
            return_value=[
                CoverArtCandidate(
                    source="deezer",
                    url="https://cdn-images.dzcdn.net/cover.jpg",
                    thumbnail_url="https://cdn-images.dzcdn.net/thumb.jpg",
                    title="Album",
                    artist_name="Artist",
                )
            ]
        )
        monkeypatch.setattr(cover_lib, "CoverArtArchiveProvider", lambda: coverart)
        monkeypatch.setattr(cover_lib, "DeezerCoverArtProvider", lambda: deezer)
        return coverart, deezer

    async def test_returns_cover_art_archive_before_deezer(self, monkeypatch):
        coverart, deezer = self._patch_providers(monkeypatch)

        result = await search_cover_art_candidates(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )

        coverart.search_cover_art.assert_awaited_once_with(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )
        deezer.search_cover_art.assert_awaited_once_with(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )
        assert [candidate.source for candidate in result] == [
            "coverartarchive",
            "deezer",
        ]

    @pytest.mark.parametrize(
        ("failing", "expected_sources"),
        [
            ("coverart", ["deezer"]),
            ("deezer", ["coverartarchive"]),
        ],
    )
    async def test_tolerates_one_source_failing(
        self, monkeypatch, failing, expected_sources
    ):
        coverart, deezer = self._patch_providers(monkeypatch)

        if failing == "coverart":
            coverart.search_cover_art = AsyncMock(side_effect=RuntimeError("down"))
        else:
            deezer.search_cover_art = AsyncMock(side_effect=RuntimeError("down"))

        result = await search_cover_art_candidates(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )

        assert [candidate.source for candidate in result] == expected_sources
