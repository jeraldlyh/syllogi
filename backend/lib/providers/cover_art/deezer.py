from lib.models.library import CoverArtCandidate
from lib.providers.cover_art.base import CoverArtProvider
from lib.providers.metadata.deezer import DeezerMetadataProvider


class DeezerCoverArtProvider(CoverArtProvider):
    """Fetches cover art from Deezer."""

    async def search_cover_art(
        self,
        *,
        artist_name: str = "",
        album_name: str = "",
        musicbrainz_id: str = "",
        limit: int = 6,
    ) -> list[CoverArtCandidate]:
        albums = await DeezerMetadataProvider().search_albums(
            artist_name=artist_name,
            album_name=album_name,
            limit=limit,
        )
        return [CoverArtCandidate(source="deezer", **album) for album in albums]
