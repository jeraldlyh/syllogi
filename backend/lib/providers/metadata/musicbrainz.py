import asyncio
import logging
import re
from typing import Any

import httpx

from lib.cache import cached_method
from lib.env import get_environment_variable
from lib.models.metadata import AlbumInfo, ArtistAlbum, ArtistTrack
from lib.models.musicbrainz import (
    MusicbrainzArtist,
    MusicbrainzArtistAlias,
    MusicbrainzArtistArea,
    MusicbrainzArtistTag,
)
from lib.providers.metadata.base import (
    ArtistInfo,
    MetadataProvider,
)
from lib.rate_limit import TokenBucketRateLimiter

logger = logging.getLogger(__name__)

_musicbrainz_limiter = TokenBucketRateLimiter(rate=1, per=1.0)
_brainzmash_limiter = TokenBucketRateLimiter(rate=2, per=1.0, burst=20)
_retry_attempts = 3


def _convert_recordings_to_tracks(
    result: dict,
) -> list[ArtistTrack]:
    """Parse the recordings in a lookup/browse response into tracks."""

    unique = set()
    for track in result.get("recordings", []):
        if not track.get("length") or track.get("length") == 0:
            continue

        unique.add(
            ArtistTrack(
                artist_name=result.get("name", ""),
                track_name=track.get("title", ""),
                duration_ms=track.get("length"),
                disambiguation=track.get("disambiguation", ""),
                album_name="",
                genres=[genre.get("name") for genre in track.get("genres", [])],
                image_url="",
            )
        )
    return list(unique)


def _convert_release_groups_to_albums(result: dict) -> list[ArtistAlbum]:
    """Parse the release-groups in an artist/browse response into albums."""

    return [
        ArtistAlbum(
            id=release_group.get("id", ""),
            title=release_group.get("title", ""),
            primary_type=release_group.get("primary-type") or "",
            secondary_types=release_group.get("secondary-types") or [],
            release_date=release_group.get("first-release-date") or "",
            image_url=f"https://coverartarchive.org/release-group/{release_group.get('id', '')}/front-250",
        )
        for release_group in result.get("release-groups", [])
    ]


class MusicBrainzMetadataProvider(MetadataProvider):
    """Metadata provider backed by the MusicBrainz API."""

    async def _request(
        self,
        *,
        base_url: str,
        path: str,
        params: dict[str, Any] | None,
        user_agent: str,
        limiter: TokenBucketRateLimiter,
        provider_name: str,
    ) -> Any:
        """Request a MusicBrainz-compatible API, retrying on timeouts and 503s."""

        url = base_url.rstrip("/") + path
        headers = {"User-Agent": user_agent}

        query_params = {"fmt": "json", **(params or {})}

        async with httpx.AsyncClient(timeout=30) as client:
            for attempt in range(_retry_attempts):
                await limiter.acquire()

                try:
                    response = await client.get(
                        url, params=query_params, headers=headers
                    )
                except httpx.TimeoutException:
                    if attempt == _retry_attempts - 1:
                        logger.warning(f"{provider_name} timed out, giving up: {path}")
                        return None
                    logger.warning(
                        f"[{attempt + 1}/{_retry_attempts}] {provider_name} timed out, retrying: {path}"
                    )
                    continue

                if response.status_code == 503:
                    if attempt == _retry_attempts - 1:
                        logger.warning(
                            f"{provider_name} rate limited, giving up: {path}"
                        )
                        return None

                    delay = float(response.headers.get("Retry-After", 1)) * 2**attempt
                    logger.warning(
                        f"[{attempt + 1}/{_retry_attempts}] {provider_name} rate limited, retrying in {delay}s: {path}"
                    )
                    await asyncio.sleep(delay)
                    continue

                response.raise_for_status()

                if response.content:
                    return response.json()
                return None

    async def _http(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """HTTP helper for MusicBrainz-compatible APIs.

        BrainzMash is the primary source; MusicBrainz is the fallback.
        """

        candidates: list[tuple[str, str, TokenBucketRateLimiter, str]] = []

        brainzmash_url = str(get_environment_variable("BRAINZMASH_URL")).strip()
        if brainzmash_url:
            candidates.append(
                (
                    "BrainzMash",
                    brainzmash_url,
                    _brainzmash_limiter,
                    "BRAINZMASH_USER_AGENT",
                )
            )

        musicbrainz_url = str(get_environment_variable("MUSICBRAINZ_URL")).strip()
        if musicbrainz_url:
            candidates.append(
                (
                    "MusicBrainz",
                    musicbrainz_url,
                    _musicbrainz_limiter,
                    "MUSICBRAINZ_USER_AGENT",
                )
            )

        if not candidates:
            return None

        for provider_name, base_url, limiter, user_agent_env in candidates:
            try:
                result = await self._request(
                    base_url=base_url,
                    path=path,
                    params=params,
                    user_agent=str(get_environment_variable(user_agent_env)),
                    limiter=limiter,
                    provider_name=provider_name,
                )
            except httpx.HTTPStatusError as error:
                if error.response.status_code < 500:
                    raise
                logger.warning(
                    f"{provider_name} error {error.response.status_code}, falling back: {path}"
                )
                continue
            except httpx.RequestError as error:
                logger.warning(
                    f"{provider_name} unreachable, falling back: {path} ({error})"
                )
                continue

            if result is None:
                logger.warning(
                    f"{provider_name} returned no data, falling back: {path}"
                )
                continue
            return result

    def _escape_lucene(self, value: str) -> str:
        """Escape the characters Lucene reads as operators, so a value stays literal."""

        pattern = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
        return re.compile(pattern=pattern).sub(r"\\\1", value)

    async def _get_artists(
        self,
        *,
        artist_name: str,
        limit: int = 10,
    ) -> list[MusicbrainzArtist]:
        """Search MusicBrainz for artists by name. Returns a list of artist matches."""

        result = await self._http(
            "/artist", params={"query": artist_name, "limit": limit, "inc": "aliases"}
        )

        return [
            MusicbrainzArtist(
                id=artist.get("id"),
                type=artist.get("type"),
                type_id=artist.get("type-id"),
                score=artist.get("score"),
                gender_id=artist.get("gender-id"),
                name=artist.get("name"),
                sort_name=artist.get("sort-name"),
                gender=artist.get("gender"),
                country=artist.get("country"),
                area=MusicbrainzArtistArea(
                    id=artist.get("area", {}).get("id"),
                    type=artist.get("area", {}).get("type"),
                    type_id=artist.get("area", {}).get("type-id"),
                    name=artist.get("area", {}).get("name"),
                    sort_name=artist.get("area", {}).get("sort-name"),
                    life_span=artist.get("area", {}).get("life-span"),
                ),
                begin_area=MusicbrainzArtistArea(
                    id=artist.get("begin-area", {}).get("id"),
                    type=artist.get("begin-area", {}).get("type"),
                    type_id=artist.get("begin-area", {}).get("type-id"),
                    name=artist.get("begin-area", {}).get("name"),
                    sort_name=artist.get("begin-area", {}).get("sort-name"),
                    life_span=artist.get("begin-area", {}).get("life-span"),
                ),
                ipis=artist.get("ipis"),
                isnis=artist.get("isnis"),
                life_span=artist.get("life-span"),
                aliases=[
                    MusicbrainzArtistAlias(
                        sort_name=alias.get("sort-name"),
                        name=alias.get("name"),
                        locale=alias.get("locale"),
                        type=alias.get("type"),
                        primary=alias.get("primary"),
                        begin_date=alias.get("begin-date"),
                        end_date=alias.get("end-date"),
                    )
                    for alias in artist.get("aliases", [])
                ],
                tags=[
                    MusicbrainzArtistTag(
                        count=tag.get("count"),
                        name=tag.get("name"),
                    )
                    for tag in artist.get("tags", [])
                ],
            )
            for artist in (result or {}).get("artists", [])
        ]

    @cached_method(ttl=604800)
    async def get_artist_tracks(
        self,
        *,
        artist_mbid: str,
        limit: int,
    ) -> list[ArtistTrack]:
        """Fetch tracks by artist MusicBrainz ID."""

        result = await self._http(
            f"/artist/{artist_mbid}",
            params={"inc": "recordings+genres", "limit": limit},
        )

        if not result:
            return []

        return _convert_recordings_to_tracks(result)

    @cached_method(ttl=604800)
    async def get_artist_albums(
        self,
        *,
        artist_mbid: str,
        limit: int = 100,
    ) -> list[ArtistAlbum]:
        """Browse MusicBrainz release groups for an artist, newest first."""

        result = await self._http(
            "/release-group",
            params={"artist": artist_mbid, "limit": limit},
        )

        if not result:
            return []

        return sorted(
            _convert_release_groups_to_albums(result),
            key=lambda album: album.release_date,
            reverse=True,
        )

    @cached_method(ttl=604800)
    async def get_artist_recordings_and_albums(
        self,
        *,
        artist_mbid: str,
        limit: int = 100,
    ) -> tuple[list[ArtistTrack], list[ArtistAlbum]]:
        """Fetch an artist's recordings and release groups in one lookup.

        The lookup inlines at most 25 entities, so fall back to the
        browse endpoint when the inline page is full.
        """

        result = await self._http(
            f"/artist/{artist_mbid}",
            params={"inc": "recordings+release-groups+genres"},
        )

        if not result:
            return [], []

        inline_page_size = 25
        recordings = result.get("recordings") or []
        tracks = _convert_recordings_to_tracks(result)
        albums = _convert_release_groups_to_albums(result)

        if limit > inline_page_size:
            if len(recordings) >= inline_page_size:
                browse = await self._http(
                    "/recording",
                    params={"artist": artist_mbid, "limit": limit, "inc": "genres"},
                )
                if browse:
                    tracks = _convert_recordings_to_tracks(
                        {**browse, "name": result.get("name", "")},
                    )

            if len(albums) >= inline_page_size:
                browse = await self._http(
                    "/release-group",
                    params={"artist": artist_mbid, "limit": limit},
                )
                if browse:
                    albums = _convert_release_groups_to_albums(browse)

        albums = sorted(albums, key=lambda album: album.release_date, reverse=True)[
            :limit
        ]
        return tracks, albums

    @cached_method(ttl=604800)
    async def get_artist_track(
        self,
        *,
        artist_name: str,
        track_name: str,
    ) -> ArtistTrack | None:
        """Search MusicBrainz for a track by artist and track name."""

        query = f'recording:"{track_name}" AND artist:"{artist_name}"'
        result = await self._http(
            "/recording",
            params={"query": query, "inc": "genres", "limit": 1},
        )

        if not result or not result.get("recordings"):
            return

        track = result.get("recordings")[0]
        releases = track.get("releases", [])
        release_group = releases[0].get("release-group", {}) if releases else {}

        return ArtistTrack(
            artist_name=artist_name,
            track_name=track.get("title", ""),
            duration_ms=track.get("length"),
            disambiguation=track.get("disambiguation", ""),
            album_name=release_group.get("title", ""),
            genres=[genre.get("name") for genre in track.get("genres", [])],
            image_url="",
            id=track.get("id", ""),
        )

    @cached_method(ttl=604800)
    async def search_tracks(
        self,
        *,
        artist_name: str = "",
        track_name: str = "",
        album_name: str = "",
        query: str = "",
        limit: int = 10,
    ) -> list[ArtistTrack]:
        """Search MusicBrainz recordings, keeping the MBID and release of each match.

        Populates the fields needed to retag a file — the recording MBID, the
        release it appeared on, and that release's date — which the other
        providers leave empty.
        """

        if query:
            search = query
        else:
            clauses = []

            if track_name:
                clauses.append(f'recording:"{self._escape_lucene(track_name)}"')
            if artist_name:
                clauses.append(f'artist:"{self._escape_lucene(artist_name)}"')
            if album_name:
                clauses.append(f'release:"{self._escape_lucene(album_name)}"')

            if not clauses:
                return []

            search = " AND ".join(clauses)

        result = await self._http(
            "/recording",
            params={"query": search, "inc": "genres", "limit": limit},
        )

        if not result or not result.get("recordings"):
            return []

        matches: list[ArtistTrack] = []

        for recording in result["recordings"]:
            releases = recording.get("releases") or []
            release = releases[0] if releases else {}
            release_group = release.get("release-group") or {}
            artist_credits = recording.get("artist-credit") or []
            credited_artist = " & ".join(
                credit.get("name", "")
                for credit in artist_credits
                if credit.get("name")
            )

            matches.append(
                ArtistTrack(
                    artist_name=credited_artist or artist_name,
                    track_name=recording.get("title", ""),
                    duration_ms=recording.get("length"),
                    disambiguation=recording.get("disambiguation", ""),
                    album_name=release.get("title") or release_group.get("title") or "",
                    genres=[
                        genre.get("name", "") for genre in recording.get("genres") or []
                    ],
                    image_url="",
                    id=recording.get("id", ""),
                    release_date=release.get("date")
                    or release_group.get("first-release-date")
                    or recording.get("first-release-date")
                    or "",
                    score=recording.get("score", 0),
                )
            )
        return matches

    @cached_method(ttl=604800)
    async def get_recording_releases(
        self,
        recording_id: str,
        limit: int = 6,
    ) -> list[dict[str, str]]:
        """Fetch the releases a recording appears on, deduplicated and capped."""

        result = await self._http(
            f"/recording/{recording_id}",
            params={"inc": "releases"},
        )

        if not result:
            return []

        releases: list[dict[str, str]] = []
        seen: set[str] = set()

        for release in result.get("releases") or []:
            release_id = release.get("id") or ""

            if not release_id or release_id in seen:
                continue

            seen.add(release_id)
            artist_credits = release.get("artist-credit") or []
            artist_name = " & ".join(
                credit.get("name", "")
                for credit in artist_credits
                if credit.get("name")
            )
            releases.append(
                {
                    "id": release_id,
                    "title": release.get("title", ""),
                    "artist_name": artist_name,
                }
            )

            if len(releases) >= limit:
                break

        return releases

    @cached_method(ttl=604800)
    async def search_release_groups(
        self,
        *,
        artist_name: str,
        album_name: str = "",
        limit: int = 6,
    ) -> list[ArtistAlbum]:
        """Search MusicBrainz release groups by artist and album name."""

        clauses = []

        if album_name:
            clauses.append(f'release-group:"{self._escape_lucene(album_name)}"')
        if artist_name:
            clauses.append(f'artist:"{self._escape_lucene(artist_name)}"')

        if not clauses:
            return []

        result = await self._http(
            "/release-group",
            params={"query": " AND ".join(clauses), "limit": limit},
        )

        if not result:
            return []

        albums: list[ArtistAlbum] = []
        seen: set[str] = set()

        for album in _convert_release_groups_to_albums(result):
            if not album.id or album.id in seen:
                continue
            seen.add(album.id)
            albums.append(album)

            if len(albums) >= limit:
                break

        return albums

    @cached_method(ttl=604800)
    async def get_artist_info(
        self,
        *,
        artist_name: str,
        locale: str | None = None,
    ) -> ArtistInfo | None:
        """Search MusicBrainz for artist by name."""

        results = await self._get_artists(artist_name=artist_name, limit=1)

        if not results:
            return None
        return results[0].to_artist_info(locale=locale)

    @cached_method(ttl=604800)
    async def search_artists(
        self,
        *,
        query: str,
        limit: int = 5,
        locale: str | None = None,
    ) -> list[ArtistInfo]:
        """Search MusicBrainz for artists matching a free-text query."""

        results = await self._get_artists(artist_name=query, limit=limit)
        return [artist.to_artist_info(locale=locale) for artist in results]

    @cached_method(ttl=604800)
    async def get_album_info(
        self,
        *,
        artist_name: str,
        album_name: str,
    ) -> AlbumInfo | None:
        """Search MusicBrainz for a release group and return its metadata with tracks."""

        query = f'release-group:"{album_name}" AND artist:"{artist_name}"'
        result = await self._http(
            "/release-group",
            params={"query": query, "limit": 1},
        )

        if not result or not result.get("release-groups"):
            return None

        release_group = result["release-groups"][0]
        releases = release_group.get("releases", [])

        if not releases:
            return None

        release = releases[0]
        release_id = release.get("id")

        release_detail = await self._http(
            f"/release/{release_id}",
            params={"inc": "recordings"},
        )

        if not release_detail:
            return None

        tracks: list[ArtistTrack] = []
        release_media = release_detail.get("media", [])

        if not release_media:
            return None

        for track in release_media[0].get("tracks", []):
            recording = track.get("recording", {})

            tracks.append(
                ArtistTrack(
                    artist_name=artist_name,
                    track_name=recording.get("title", track.get("title", "")),
                    duration_ms=recording.get("length", 0),
                    disambiguation=recording.get("disambiguation", ""),
                    album_name=album_name,
                    genres=[],
                    image_url="",
                )
            )

        return AlbumInfo(
            album_name=release_group.get("title", album_name),
            artist_name=artist_name,
            image_url="",
            release_date=release_group.get("first-release-date", ""),
            tracks=tracks,
        )

    @cached_method(ttl=604800)
    async def get_artist_alias(self, *, artist_name: str) -> str | None:
        """Get artist actual name using MusicBrainz.

        This is useful for artists with non-Latin names, but has an English name as an alias.

        For example, Spotify returns "Joker Xue" as an alias for "薛之谦".
        """

        artists = await self._get_artists(artist_name=artist_name)

        if artists:
            return artists[0].name
        return None
