from lib.models.library import CoverArtCandidate
from lib.providers.cover_art.base import CoverArtProvider
from lib.providers.metadata.musicbrainz import MusicBrainzMetadataProvider

COVER_ART_ARCHIVE_URL = "https://coverartarchive.org"
COVER_SIZE = "front-1200"
THUMBNAIL_SIZE = "front-250"


class CoverArtArchiveProvider(CoverArtProvider):
    """Fetches cover art from the Cover Art Archive."""

    async def search_cover_art(
        self,
        *,
        artist_name: str = "",
        album_name: str = "",
        musicbrainz_id: str = "",
        limit: int = 6,
    ) -> list[CoverArtCandidate]:
        provider = MusicBrainzMetadataProvider()

        if musicbrainz_id:
            releases = await provider.get_recording_releases(musicbrainz_id)
            return [
                CoverArtCandidate(
                    source="coverartarchive",
                    url=f"{COVER_ART_ARCHIVE_URL}/release/{release['id']}/{COVER_SIZE}",
                    thumbnail_url=(
                        f"{COVER_ART_ARCHIVE_URL}/release/{release['id']}"
                        f"/{THUMBNAIL_SIZE}"
                    ),
                    title=release.get("title", ""),
                    artist_name=release.get("artist_name") or artist_name,
                )
                for release in releases
                if release.get("id")
            ]

        if artist_name and album_name:
            albums = await provider.search_release_groups(
                artist_name=artist_name,
                album_name=album_name,
                limit=limit,
            )
            return [
                CoverArtCandidate(
                    source="coverartarchive",
                    url=(
                        f"{COVER_ART_ARCHIVE_URL}/release-group/{album.id}/{COVER_SIZE}"
                    ),
                    thumbnail_url=(
                        f"{COVER_ART_ARCHIVE_URL}/release-group/{album.id}"
                        f"/{THUMBNAIL_SIZE}"
                    ),
                    title=album.title,
                    artist_name=artist_name,
                )
                for album in albums
                if album.id
            ]

        return []
