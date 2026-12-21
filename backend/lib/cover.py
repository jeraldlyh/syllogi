import logging
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

MAX_COVER_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
DOWNLOAD_TIMEOUT = 15.0
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def is_allowed_cover_url(url: str) -> bool:
    """Check that a cover URL is HTTPS and hosted on an allowed cover CDN."""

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


async def download_cover(url: str) -> tuple[bytes, str]:
    """Download and validate a JPEG or PNG cover from an allowed host.

    Raises:
        HTTPException: If the URL or a redirect host is disallowed, the image
            is missing, too large, not a JPEG/PNG, or the upstream fails.
    """

    if not is_allowed_cover_url(url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cover URL host is not allowed",
        )

    content = b""

    try:
        async with httpx.AsyncClient(
            timeout=DOWNLOAD_TIMEOUT,
            follow_redirects=False,
        ) as client:
            current_url = url

            for hop in range(MAX_REDIRECTS + 1):
                if not is_allowed_cover_url(current_url):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Cover URL host is not allowed",
                    )

                async with client.stream("GET", current_url) as response:
                    if response.status_code in REDIRECT_STATUSES:
                        location = response.headers.get("location")

                        if not location:
                            raise HTTPException(
                                status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Cover download failed",
                            )
                        if hop >= MAX_REDIRECTS:
                            raise HTTPException(
                                status_code=status.HTTP_502_BAD_GATEWAY,
                                detail="Too many cover redirects",
                            )
                        current_url = urljoin(current_url, location)
                        continue

                    if response.status_code == status.HTTP_404_NOT_FOUND:
                        raise HTTPException(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Cover not found",
                        )
                    if response.status_code >= 400:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="Cover download failed",
                        )

                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_COVER_BYTES:
                            raise HTTPException(
                                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                                detail="Cover image is too large",
                            )
                    content = bytes(data)
                    break
    except HTTPException:
        raise
    except httpx.HTTPError as e:
        logger.warning(f"Failed to download cover from {url}: {e}")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Cover download failed",
        )

    mime = get_image_mime(content)

    if mime is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cover must be a JPEG or PNG image",
        )

    return content, mime
