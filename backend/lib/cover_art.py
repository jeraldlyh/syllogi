import asyncio
import logging
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import HTTPException, status

from lib.models.library import CoverArtCandidate
from lib.providers.cover_art.coverartarchive import CoverArtArchiveProvider
from lib.providers.cover_art.deezer import DeezerCoverArtProvider

logger = logging.getLogger(__name__)

MAX_COVER_ART_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
DOWNLOAD_TIMEOUT = 15.0
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def is_allowed_cover_art_url(url: str) -> bool:
    """Check that a cover art URL is HTTPS and hosted on an allowed cover art CDN."""

    try:
        parsed = urlparse(url)
    except ValueError:
        return False

    if parsed.scheme.lower() != "https":
        return False

    host = (parsed.hostname or "").lower().rstrip(".")

    if not host:
        return False
    if host == "coverartarchive.org":
        return True
    if host == "archive.org" or host.endswith(".archive.org"):
        return True
    return host.endswith(".dzcdn.net")


def get_image_mime(data: bytes) -> str | None:
    """Detect JPEG or PNG from magic bytes."""

    if data.startswith(JPEG_MAGIC):
        return "image/jpeg"
    if data.startswith(PNG_MAGIC):
        return "image/png"
    return None


async def download_cover_art(url: str) -> tuple[bytes, str]:
    """Download and validate a JPEG or PNG cover art image from an allowed host.

    Raises:
        HTTPException: If the URL or a redirect host is disallowed, the image
            is missing, too large, not a JPEG/PNG, or the upstream fails.
    """

    if not is_allowed_cover_art_url(url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cover art URL host is not allowed",
        )

    content = b""

    try:
        async with asyncio.timeout(DOWNLOAD_TIMEOUT):
            async with httpx.AsyncClient(
                timeout=DOWNLOAD_TIMEOUT,
                follow_redirects=False,
            ) as client:
                current_url = url

                for hop in range(MAX_REDIRECTS + 1):
                    if not is_allowed_cover_art_url(current_url):
                        raise HTTPException(
                            status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Cover art URL host is not allowed",
                        )

                    async with client.stream("GET", current_url) as response:
                        if response.status_code in REDIRECT_STATUSES:
                            location = response.headers.get("location")

                            if not location:
                                raise HTTPException(
                                    status_code=status.HTTP_502_BAD_GATEWAY,
                                    detail="Cover art download failed",
                                )
                            if hop >= MAX_REDIRECTS:
                                raise HTTPException(
                                    status_code=status.HTTP_502_BAD_GATEWAY,
                                    detail="Too many cover art redirects",
                                )
                            current_url = urljoin(current_url, location)
                            continue

                        if response.status_code == status.HTTP_404_NOT_FOUND:
                            raise HTTPException(
                                status_code=status.HTTP_404_NOT_FOUND,
                                detail="Cover art not found",
                            )
                        if response.status_code >= 400:
                            raise HTTPException(
                                status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Cover art download failed",
                            )

                        data = bytearray()
                        async for chunk in response.aiter_bytes():
                            data.extend(chunk)
                            if len(data) > MAX_COVER_ART_BYTES:
                                raise HTTPException(
                                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                                    detail="Cover art image is too large",
                                )
                        content = bytes(data)
                        break
    except HTTPException:
        raise
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Cover art download timed out",
        )
    except httpx.InvalidURL:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cover art URL is not valid",
        )
    except httpx.HTTPError as e:
        logger.warning(f"Failed to download cover art from {url}: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Cover art download failed",
        )

    mime = get_image_mime(content)

    if mime is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cover art must be a JPEG or PNG image",
        )

    return content, mime


async def _collect_cover_art_candidates(
    source: str, candidates
) -> list[CoverArtCandidate]:
    try:
        return await candidates
    except Exception:
        logger.exception(f"Failed to fetch {source} cover art candidates")
        return []


async def search_cover_art_candidates(
    *, artist_name: str, album_name: str, musicbrainz_id: str
) -> list[CoverArtCandidate]:
    """Search every cover art provider concurrently, tolerating failures."""

    coverart, deezer = await asyncio.gather(
        _collect_cover_art_candidates(
            "Cover Art Archive",
            CoverArtArchiveProvider().search_cover_art(
                artist_name=artist_name,
                album_name=album_name,
                musicbrainz_id=musicbrainz_id,
            ),
        ),
        _collect_cover_art_candidates(
            "Deezer",
            DeezerCoverArtProvider().search_cover_art(
                artist_name=artist_name,
                album_name=album_name,
                musicbrainz_id=musicbrainz_id,
            ),
        ),
    )

    return [*coverart, *deezer]
