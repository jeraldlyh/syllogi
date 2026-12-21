import httpx
import pytest
import respx
from fastapi import HTTPException

from lib.cover import MAX_REDIRECTS, download_cover, is_allowed_cover_url


class TestIsAllowedCoverUrl:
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
        assert is_allowed_cover_url(url) is True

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
        assert is_allowed_cover_url(url) is False


class TestDownloadCoverRedirects:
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
            await download_cover(urls[0])

        assert exc_info.value.status_code == 502
        assert exc_info.value.detail == "Too many cover redirects"
