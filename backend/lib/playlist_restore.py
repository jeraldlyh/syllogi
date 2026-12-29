import asyncio
import logging
from dataclasses import dataclass

from lib.models.provider import ProviderError, ProviderPlaylistEntry, ProviderTrack
from lib.providers.playlist.base import MusicPlaylistProvider
from lib.track import find_track

logger = logging.getLogger(__name__)

TRACK_INDEX_MAX_ATTEMPTS = 6
TRACK_INDEX_RETRY_DELAY_SECONDS = 10


_playlist_lock = asyncio.Lock()


class _RestoredAtDifferentPositionError(ProviderError):
    """Raised when the upgraded track was restored, but not at the recorded index."""


@dataclass
class PlaylistEntrySnapshot:
    playlist_id: str
    playlist_name: str
    owner_id: str
    index: int


async def snapshot_playlists(
    provider: MusicPlaylistProvider,
    *,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
    path: str = "",
) -> tuple[str | None, list[PlaylistEntrySnapshot], list[str]]:
    """Record where a track sits in every music server playlist before an upgrade replaces it."""

    old_track = await find_track(
        provider=provider,
        artist_name=artist_name,
        track_name=track_name,
        album_name=album_name,
        year="",
        duration=duration,
        strict=True,
        path=path,
    )

    if old_track.is_not_found():
        return None, [], []

    old_track_id = old_track.id
    logger.info(
        f"Snapshotting playlists for old track '{', '.join(old_track.artists)}' / "
        f"'{old_track.album_name}' / '{old_track.track_name}' (id={old_track_id})"
    )
    snapshots: list[PlaylistEntrySnapshot] = []
    playlists = await provider.get_all_playlists()
    failed_playlists: list[str] = list(getattr(playlists, "failures", []))

    for playlist in playlists:
        try:
            async with _playlist_lock:
                entries = await provider.get_playlist_entries(
                    playlist_id=playlist.id,
                    owner_id=playlist.owner_id,
                )

            for index, entry in enumerate(entries):
                if entry.track_id == old_track_id:
                    snapshots.append(
                        PlaylistEntrySnapshot(
                            playlist_id=playlist.id,
                            playlist_name=playlist.name,
                            owner_id=playlist.owner_id,
                            index=index,
                        )
                    )
        except Exception:
            logger.exception(f"Failed to snapshot playlist '{playlist.name}'")
            failed_playlists.append(playlist.name)
            continue

    return old_track_id, snapshots, list(dict.fromkeys(failed_playlists))


async def _find_upgraded_track(
    provider: MusicPlaylistProvider,
    *,
    old_track_id: str,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
    path: str = "",
) -> ProviderTrack | None:
    for attempt in range(1, TRACK_INDEX_MAX_ATTEMPTS + 1):
        try:
            new_track = await find_track(
                provider=provider,
                artist_name=artist_name,
                track_name=track_name,
                album_name=album_name,
                year="",
                duration=duration,
                strict=True,
                path=path,
            )
        except Exception:
            if attempt == TRACK_INDEX_MAX_ATTEMPTS:
                raise

            await asyncio.sleep(TRACK_INDEX_RETRY_DELAY_SECONDS)
            continue

        if not new_track.is_not_found():
            same_old_id = bool(old_track_id) and new_track.id == old_track_id
            if not (provider.track_ids_change_on_path_change and same_old_id):
                return new_track

        if attempt < TRACK_INDEX_MAX_ATTEMPTS:
            await asyncio.sleep(TRACK_INDEX_RETRY_DELAY_SECONDS)

    return None


async def restore_playlists(
    provider: MusicPlaylistProvider,
    snapshots: list[PlaylistEntrySnapshot],
    *,
    old_track_id: str,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
    path: str = "",
) -> tuple[int, list[str]]:
    """Put the upgraded track back at its recorded positions in playlists."""

    if not snapshots:
        return 0, []

    new_track = await _find_upgraded_track(
        provider,
        old_track_id=old_track_id,
        artist_name=artist_name,
        track_name=track_name,
        album_name=album_name,
        duration=duration,
        path=path,
    )

    if not new_track:
        return 0, list(dict.fromkeys(snapshot.playlist_name for snapshot in snapshots))

    new_track_id = new_track.id
    logger.info(
        f"Restoring playlists: old='{artist_name} / {album_name} / {track_name}' "
        f"(id={old_track_id}) -> new='{', '.join(new_track.artists)} / "
        f"'{new_track.album_name}' / '{new_track.track_name}' (id={new_track_id})"
    )
    groups: dict[tuple[str, str], list[PlaylistEntrySnapshot]] = {}

    for snapshot in snapshots:
        groups.setdefault((snapshot.owner_id, snapshot.playlist_id), []).append(
            snapshot
        )

    restored = 0
    failed: list[str] = []

    for group in groups.values():
        first = group[0]

        try:
            await _restore_playlist(
                provider,
                playlist_id=first.playlist_id,
                playlist_name=first.playlist_name,
                owner_id=first.owner_id,
                indexes=sorted(snapshot.index for snapshot in group),
                new_track_id=new_track_id,
                old_track_id=old_track_id,
            )
            restored += 1
        except _RestoredAtDifferentPositionError:
            logger.warning(
                f"Restored playlist '{first.playlist_name}' at a different position"
            )
            failed.append(f"{first.playlist_name} (restored at a different position)")
        except Exception:
            logger.exception(f"Failed to restore playlist '{first.playlist_name}'")
            failed.append(first.playlist_name)

    return restored, list(dict.fromkeys(failed))


def _choose_position(candidates: list[int], target: int) -> int:
    after = [position for position in candidates if position >= target]
    return after[0] if after else candidates[-1]


def _is_track_at(
    entries: list[ProviderPlaylistEntry], target: int, track_id: str
) -> bool:
    return 0 <= target < len(entries) and entries[target].track_id == track_id


def _clamp_index(index: int, entries: list[ProviderPlaylistEntry]) -> int:
    return max(0, min(index, len(entries)))


async def _restore_playlist(
    provider: MusicPlaylistProvider,
    *,
    playlist_id: str,
    playlist_name: str,
    owner_id: str,
    indexes: list[int],
    new_track_id: str,
    old_track_id: str,
) -> None:
    async with _playlist_lock:
        entries = await provider.get_playlist_entries(
            playlist_id=playlist_id,
            owner_id=owner_id,
        )

        if old_track_id and old_track_id != new_track_id:
            old_entries = [entry for entry in entries if entry.track_id == old_track_id]
            still_present = [entry for entry in old_entries if not entry.is_missing]

            if still_present:
                raise ProviderError(
                    f"Old track '{old_track_id}' is still present in playlist "
                    f"'{playlist_name}' and not marked missing; refusing to modify playlist"
                )

            missing_old_ids = [
                entry.entry_id for entry in old_entries if entry.is_missing
            ]

            if missing_old_ids and provider.supports_safe_entry_removal:
                await provider.remove_playlist_entries(
                    playlist_id=playlist_id,
                    owner_id=owner_id,
                    entry_ids=missing_old_ids,
                )
                entries = await provider.get_playlist_entries(
                    playlist_id=playlist_id,
                    owner_id=owner_id,
                )

        finalized: set[int] = set()

        for i, raw_target in enumerate(indexes):
            if i > 0:
                entries = await provider.get_playlist_entries(
                    playlist_id=playlist_id,
                    owner_id=owner_id,
                )

            target = _clamp_index(raw_target, entries)
            candidates = [
                position
                for position, entry in enumerate(entries)
                if entry.track_id == new_track_id and position not in finalized
            ]

            if candidates:
                if target in candidates:
                    finalized.add(target)
                    continue

                if not provider.supports_safe_entry_removal:
                    raise _RestoredAtDifferentPositionError(
                        f"New track is at a different position in playlist "
                        f"'{playlist_name}'"
                    )

                chosen = _choose_position(candidates, target)
                await provider.remove_playlist_entries(
                    playlist_id=playlist_id,
                    owner_id=owner_id,
                    entry_ids=[entries[chosen].entry_id],
                )
                entries = await provider.get_playlist_entries(
                    playlist_id=playlist_id,
                    owner_id=owner_id,
                )
                target = _clamp_index(raw_target, entries)

                if _is_track_at(entries, target, new_track_id):
                    finalized.add(target)
                    continue

            await provider.insert_playlist_entry(
                playlist_id=playlist_id,
                owner_id=owner_id,
                track_id=new_track_id,
                index=target,
            )
            entries = await provider.get_playlist_entries(
                playlist_id=playlist_id,
                owner_id=owner_id,
            )

            if not _is_track_at(entries, target, new_track_id):
                retry_candidates = [
                    position
                    for position, entry in enumerate(entries)
                    if entry.track_id == new_track_id and position not in finalized
                ]

                if retry_candidates and not provider.supports_safe_entry_removal:
                    raise _RestoredAtDifferentPositionError(
                        f"New track is at a different position in playlist "
                        f"'{playlist_name}'"
                    )

                if retry_candidates:
                    retry_position = _choose_position(retry_candidates, target)
                    await provider.remove_playlist_entries(
                        playlist_id=playlist_id,
                        owner_id=owner_id,
                        entry_ids=[entries[retry_position].entry_id],
                    )
                    entries = await provider.get_playlist_entries(
                        playlist_id=playlist_id,
                        owner_id=owner_id,
                    )
                    target = _clamp_index(raw_target, entries)

                if not _is_track_at(entries, target, new_track_id):
                    await provider.insert_playlist_entry(
                        playlist_id=playlist_id,
                        owner_id=owner_id,
                        track_id=new_track_id,
                        index=target,
                    )
                    entries = await provider.get_playlist_entries(
                        playlist_id=playlist_id,
                        owner_id=owner_id,
                    )

                if not _is_track_at(entries, target, new_track_id):
                    if any(entry.track_id == new_track_id for entry in entries):
                        raise _RestoredAtDifferentPositionError(
                            f"New track is at a different position in playlist "
                            f"'{playlist_name}'"
                        )

                    raise ProviderError(
                        f"New track is not at index {target} in playlist "
                        f"'{playlist_name}' after insert"
                    )

            finalized.add(target)

        for target in finalized:
            if not _is_track_at(entries, target, new_track_id):
                raise ProviderError(
                    f"New track is not at index {target} in playlist "
                    f"'{playlist_name}' after restore"
                )
