from abc import ABC, abstractmethod

from lib.models.library import CoverArtCandidate


class CoverArtProvider(ABC):
    """Abstract base class for cover art providers."""

    @abstractmethod
    async def search_cover_art(
        self,
        *,
        artist_name: str = "",
        album_name: str = "",
        musicbrainz_id: str = "",
        limit: int = 6,
    ) -> list[CoverArtCandidate]:
        """Search for cover art matching an album or recording.

        Args:
            artist_name: Name of the artist.
            album_name: Name of the album.
            musicbrainz_id: MusicBrainz recording ID, used when available.
            limit: Maximum number of candidates to return.

        Returns:
            The matching candidates, best match first. Empty if none were found.
        """
        ...
