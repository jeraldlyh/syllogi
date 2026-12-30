from dataclasses import dataclass, field


class ProviderError(Exception):
    """Raised when a music provider operation fails."""


class ProviderAuthError(ProviderError):
    """Raised when a provider rejects the given credentials."""


@dataclass
class ProviderUser:
    """A user in a music server."""

    id: str = ""
    name: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"id": self.id, "name": self.name}


@dataclass
class ProviderPlaylistEntry:
    """An ordered playlist entry, including missing entries when exposed."""

    entry_id: str
    track_id: str
    is_missing: bool = False


@dataclass
class ProviderTrack:
    """A track in a music server."""

    id: str = ""
    track_name: str = ""
    album_name: str = ""
    album_id: str = ""
    musicbrainz_id: str = ""
    artists: list[str] = field(default_factory=list)
    duration_ticks: int = 0
    year: str = ""
    path: str = ""

    def is_not_found(self) -> bool:
        return not self.id

    def to_dict(self) -> dict[str, str | int | list[str]]:
        return {
            "id": self.id,
            "track_name": self.track_name,
            "album_name": self.album_name,
            "album_id": self.album_id,
            "musicbrainz_id": self.musicbrainz_id,
            "artists": self.artists,
            "duration_ticks": self.duration_ticks,
            "year": self.year,
            "path": self.path,
        }


@dataclass
class ProviderPlaylist:
    """A playlist in a music server."""

    id: str = ""
    name: str = ""
    owner_id: str = ""

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            "id": self.id,
            "name": self.name,
            "owner_id": self.owner_id,
        }


class ProviderPlaylistListing(list[ProviderPlaylist]):
    """Playlists returned by a provider, plus any failures encountered listing them."""

    def __init__(
        self,
        playlists: list[ProviderPlaylist] | None = None,
        failures: list[str] | None = None,
    ):
        super().__init__(playlists or [])
        self.failures: list[str] = list(failures or [])
