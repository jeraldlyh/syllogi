import logging
import unicodedata
from collections.abc import Callable
from difflib import SequenceMatcher

import httpx

from lib.models.common import (
    ExternalTrack,
    ResolvedTrack,
)
from lib.models.provider import ProviderTrack
from lib.providers.playlist.base import MusicPlaylistProvider
from lib.utils import get_clean_name

logger = logging.getLogger(__name__)


CREDIT_SEPARATORS = (
    ",",
    ";",
    "/",
    "•",
    "&",
    " and ",
    " x ",
    "feat.",
    "ft.",
    "featuring",
    " with ",
)
FEAT_CREDIT_SEPARATORS = ("feat.", "ft.", "featuring", " with ")


def normalize(text: str) -> str:
    """Normalize a name for comparison."""

    # text = re.compile(
    #     r"\s*[\(\[](remaster(ed)?|deluxe|bonus|feat\.?[^\)\]]*|live|remix|edition|version|anniversary|explicit)[\)\]]",
    #     re.IGNORECASE,
    # ).sub("", text)
    text = get_clean_name(name=text)
    return text.casefold().strip()


def _split_credit_parts(text: str, separators: tuple[str, ...]) -> list[str]:
    value = text.casefold()

    for separator in separators:
        value = value.replace(separator, "\x00")

    parts = [normalize(part) for part in value.split("\x00")]
    return [part for part in parts if part]


def split_artist_credits(text: str) -> list[str]:
    """Split a joined artist credit into normalized artist names."""

    return _split_credit_parts(text, CREDIT_SEPARATORS)


def artist_matches_credit(
    artist_name: str,
    credit: str,
    *,
    first_part_separators: tuple[str, ...] = CREDIT_SEPARATORS,
) -> bool:
    """Check an artist name against one server credit or path component."""

    normalized_artist = normalize(artist_name)
    normalized_credit = normalize(credit)
    if not normalized_artist or not normalized_credit:
        return False

    if normalized_artist == normalized_credit:
        return True

    if normalized_artist in split_artist_credits(credit):
        return True

    first_part = _split_credit_parts(artist_name, first_part_separators)
    return bool(first_part and first_part[0] == normalized_credit)


def _artist_credit_matches(artist_name: str, server_artists: list[str]) -> bool:
    normalized_artist = normalize(artist_name)
    if not normalized_artist:
        return True

    if any(artist_matches_credit(artist_name, artist) for artist in server_artists):
        return True

    joined_credit = normalize(" ".join(server_artists))
    return bool(joined_credit and normalized_artist == joined_credit)


def _path_components(path: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFC", path).replace("\\", "/")
    return tuple(component for component in normalized.split("/") if component)


def _path_ends_with(track_path: str, relative_path: str) -> bool:
    if not track_path or not relative_path:
        return False

    track_components = _path_components(track_path)
    relative_components = _path_components(relative_path)
    if not relative_components or len(track_components) < len(relative_components):
        return False

    return track_components[-len(relative_components) :] == relative_components


def _similarity_score(a: str, b: str) -> float:
    """Compare two strings using both raw and normalized forms."""

    norm_a, norm_b = normalize(a), normalize(b)

    if norm_a == norm_b:
        return 1.0

    return max(
        SequenceMatcher(None, norm_a, norm_b).ratio(),
        SequenceMatcher(None, a.casefold(), b.casefold()).ratio(),
    )


def _score_track(
    track: ProviderTrack,
    artist_name: str,
    track_name: str,
    album_name: str,
    year: str,
    duration: int,
) -> float:
    """Score a track based on heuristic comparisons of its metadata against the provided metadata."""

    title_score = _similarity_score(track.track_name, track_name)

    artist_score = 0.0
    for artist in track.artists:
        artist_score = max(artist_score, _similarity_score(artist, artist_name))

    album_score = 0.0
    if album_name and track.album_name:
        album_score = _similarity_score(track.album_name, album_name)

    year_score = 0.0
    if year and str(track.year) == str(year):
        year_score = 1.0

    duration_score = 0.0
    if duration and track.duration_ticks:
        track_duration = track.duration_ticks / 10_000_000
        duration_difference = max(
            0.0, 1.0 - abs(track_duration - duration) / max(duration, track_duration)
        )
        duration_score = duration_difference if duration_difference > 0.85 else 0.0

    return (
        (title_score * 0.4)
        + (artist_score * 0.3)
        + (album_score * 0.1)
        + (year_score * 0.05)
        + (duration_score * 0.15)
    )


MIN_MATCH_SCORE = 0.5


def _is_strict_match(
    track: ProviderTrack,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
) -> bool:
    if normalize(track.track_name) != normalize(track_name):
        return False

    if not _artist_credit_matches(artist_name, track.artists):
        return False

    if (
        album_name
        and track.album_name
        and normalize(track.album_name) != normalize(album_name)
    ):
        return False

    if duration and track.duration_ticks:
        track_duration = track.duration_ticks / 10_000_000
        difference = abs(track_duration - duration)
        if difference / max(duration, track_duration) > 0.15:
            return False

    return True


async def find_track(
    provider: MusicPlaylistProvider,
    artist_name: str,
    track_name: str,
    album_name: str,
    year: str,
    duration: int,
    strict: bool = False,
    path: str = "",
) -> ProviderTrack:
    """Find the best matching track in the music provider based on the provided metadata."""

    provider_tracks = await provider.search_track(
        artist_name=artist_name,
        title=track_name,
        album=album_name,
        year=year,
    )
    matched_ids: set[str] = set()
    best_match, best_score = None, 0.0

    for provider_track in provider_tracks:
        jellyfin_track_name = provider_track.track_name

        if not jellyfin_track_name:
            logger.warning(
                f"Skipping track with missing name: {artist_name} {album_name})"
            )
            continue

        if strict and not _is_strict_match(
            track=provider_track,
            artist_name=artist_name,
            track_name=track_name,
            album_name=album_name,
            duration=duration,
        ):
            continue

        if (
            strict
            and path
            and provider_track.path
            and not _path_ends_with(provider_track.path, path)
        ):
            continue

        score = _score_track(
            track=provider_track,
            artist_name=artist_name,
            track_name=track_name,
            album_name=album_name,
            year=year,
            duration=duration,
        )
        if strict:
            matched_ids.add(provider_track.id)

        if score > best_score:
            best_score = score
            best_match = provider_track

    if strict and len(matched_ids) > 1:
        logger.warning(
            f"Ambiguous strict match for '{artist_name}' - '{track_name}': "
            f"{len(matched_ids)} distinct track IDs matched"
        )
        best_match = None

    if best_match and (strict or best_score >= MIN_MATCH_SCORE):
        return best_match
    return ProviderTrack(
        id="",
        track_name=track_name,
        album_id="",
        album_name=album_name,
        musicbrainz_id="",
        artists=[],
        year=year,
        duration_ticks=0,
    )


async def resolve_tracks(
    provider: MusicPlaylistProvider,
    tracks: list[ExternalTrack],
) -> tuple[list[ResolvedTrack], list[ResolvedTrack]]:
    """Verifies which tracks from the source playlist can be found in the provider library.

    Returns (found_tracks, missing_tracks).
    """
    found: list[ResolvedTrack] = []
    missing: list[ResolvedTrack] = []

    for song in tracks:
        display_name = f"{song.artist_name} {song.album_name}: {song.track_name}"
        track = await find_track(
            provider=provider,
            artist_name=song.artist_name,
            track_name=song.track_name,
            album_name=song.album_name,
            year=song.year,
            duration=song.duration,
        )

        resolved = ResolvedTrack(
            track=song,
            provider_track_id=track.id,
            display_name=display_name,
        )

        if track.is_not_found():
            logger.warning(f"{display_name}: MISSING")
            missing.append(resolved)
        else:
            logger.info(f"{display_name}: OK")
            found.append(resolved)

    return found, missing


def reconcile_after_download[T](
    found_tracks: list[T],
    found_tracks_after_download: list[ResolvedTrack],
    missing_tracks: list[T],
    missing_tracks_after_download: list[ExternalTrack],
    missing_tracks_after_scan: list[ResolvedTrack],
    get_key: Callable[[T], tuple[str, str]],
) -> tuple[list[T], list[T]]:
    """Update found/missing track lists after a download and rescan attempt.

    Builds a reverse lookup from the original missing tracks keyed by
    (artist_name, track_name), then:
    - Moves newly resolved tracks into found_tracks.
    - Rebuilds missing_tracks from tracks that still could not be found.

    Works generically over any track type T (e.g. ResolvedTrack)
    via the get_key callable, which extracts the (artist_name, track_name) pair from T.
    """

    initial_missing_map: dict[tuple[str, str], T] = {
        get_key(track): track for track in missing_tracks
    }

    updated_found: list[T] = list(found_tracks)

    for missing_track in found_tracks_after_download:
        key = (missing_track.track.artist_name, missing_track.track.track_name)
        original = initial_missing_map.get(key)

        if original:
            updated_found.append(original)

    updated_missing: list[T] = []

    for missing_track in missing_tracks_after_download:
        key = (missing_track.artist_name, missing_track.track_name)
        original = initial_missing_map.get(key)

        if original:
            updated_missing.append(original)

    for missing_track in missing_tracks_after_scan:
        key = (missing_track.track.artist_name, missing_track.track.track_name)
        original = initial_missing_map.get(key)

        if original:
            updated_missing.append(original)

    return updated_found, updated_missing


async def is_track_in_provider(
    *,
    provider: MusicPlaylistProvider,
    artist_name: str,
    track_name: str,
    album_name: str = "",
    duration: int = 0,
) -> bool:
    """Return True if the track exists in the provider library, False otherwise."""

    try:
        provider_track = await find_track(
            provider=provider,
            artist_name=artist_name,
            track_name=track_name,
            album_name=album_name,
            year="",
            duration=duration,
        )
        return not provider_track.is_not_found()
    except httpx.HTTPError:
        logger.warning(f"Failed to check provider for '{artist_name} - {track_name}'")
        return False
