import logging
from dataclasses import dataclass

from db.music_server_user import get_music_server_user_by_username
from db.recommendation import get_recommendations
from db.session import get_isolated_session
from db.sync import get_syncs
from lib.crypto import decrypt
from lib.models.provider import ProviderError, ProviderPlaylistEntry
from lib.providers import get_provider_enum
from lib.providers.playlist.base import MusicPlaylistProvider
from lib.track import find_track

logger = logging.getLogger(__name__)


@dataclass
class PlaylistEntrySnapshot:
    username: str
    playlist_id: str
    playlist_name: str
    user_id: str
    index: int


def _get_password(username: str) -> str | None:
    provider_enum = get_provider_enum()

    with get_isolated_session() as session:
        music_server_user = get_music_server_user_by_username(
            session=session, username=username, provider=provider_enum
        )

    if not music_server_user:
        return None

    return decrypt(music_server_user.password)


def _get_managed_playlists() -> list[tuple[str, str]]:
    with get_isolated_session() as session:
        configs = [*get_syncs(session), *get_recommendations(session)]

    managed: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for config in configs:
        username = config.username
        playlist_name = config.playlist_name
        if not username or not playlist_name:
            continue

        key = (username, playlist_name)
        if key in seen:
            continue

        seen.add(key)
        managed.append(key)

    return managed


async def snapshot_managed_playlists(
    provider: MusicPlaylistProvider,
    *,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
) -> tuple[str | None, list[PlaylistEntrySnapshot]]:
    """Record where a track sits in every managed playlist before an upgrade replaces it."""

    old_track = await find_track(
        provider=provider,
        artist_name=artist_name,
        track_name=track_name,
        album_name=album_name,
        year="",
        duration=duration,
    )

    if old_track.is_not_found():
        return None, []

    old_track_id = old_track.id
    logger.info(
        f"Snapshotting managed playlists for old track '{', '.join(old_track.artists)}' / "
        f"'{old_track.album_name}' / '{old_track.track_name}' (id={old_track_id})"
    )
    snapshots: list[PlaylistEntrySnapshot] = []

    for username, playlist_name in _get_managed_playlists():
        try:
            password = _get_password(username)
            if password is None:
                logger.warning(
                    f"Unable to find music server user '{username}' when snapshotting playlist '{playlist_name}'"
                )
                continue

            provider_user = await provider.get_user_by_name(username)
            if not provider_user:
                logger.warning(
                    f"Unable to find provider user '{username}' when snapshotting playlist '{playlist_name}'"
                )
                continue

            playlists = await provider.get_playlists(
                user_id=provider_user.id, username=username, password=password
            )
            playlist = next((p for p in playlists if p.name == playlist_name), None)

            if not playlist:
                logger.warning(
                    f"Unable to find playlist '{playlist_name}' for user '{username}'"
                )
                continue

            entries = await provider.get_playlist_entries(
                playlist_id=playlist.id,
                user_id=provider_user.id,
                username=username,
                password=password,
            )

            for index, entry in enumerate(entries):
                if entry.track_id == old_track_id:
                    snapshots.append(
                        PlaylistEntrySnapshot(
                            username=username,
                            playlist_id=playlist.id,
                            playlist_name=playlist_name,
                            user_id=provider_user.id,
                            index=index,
                        )
                    )
        except Exception:
            logger.exception(
                f"Failed to snapshot playlist '{playlist_name}' for user '{username}'"
            )
            continue

    return old_track_id, snapshots


async def restore_managed_playlists(
    provider: MusicPlaylistProvider,
    snapshots: list[PlaylistEntrySnapshot],
    *,
    old_track_id: str,
    artist_name: str,
    track_name: str,
    album_name: str,
    duration: int,
) -> tuple[int, list[str]]:
    """Put the upgraded track back at its recorded positions in managed playlists."""

    if not snapshots:
        return 0, []

    new_track = await find_track(
        provider=provider,
        artist_name=artist_name,
        track_name=track_name,
        album_name=album_name,
        year="",
        duration=duration,
    )

    if new_track.is_not_found():
        return 0, list(dict.fromkeys(snapshot.playlist_name for snapshot in snapshots))

    new_track_id = new_track.id
    logger.info(
        f"Restoring managed playlists: old='{artist_name} / {album_name} / {track_name}' "
        f"(id={old_track_id}) -> new='{', '.join(new_track.artists)} / "
        f"'{new_track.album_name}' / '{new_track.track_name}' (id={new_track_id})"
    )
    groups: dict[tuple[str, str], list[PlaylistEntrySnapshot]] = {}

    for snapshot in snapshots:
        groups.setdefault((snapshot.username, snapshot.playlist_id), []).append(
            snapshot
        )

    restored = 0
    failed: list[str] = []

    for group in groups.values():
        first = group[0]

        try:
            password = _get_password(first.username)
            if password is None:
                raise ProviderError(
                    f"Unable to find music server user '{first.username}'"
                )

            await _restore_playlist(
                provider,
                playlist_id=first.playlist_id,
                playlist_name=first.playlist_name,
                user_id=first.user_id,
                username=first.username,
                password=password,
                indexes=sorted(snapshot.index for snapshot in group),
                new_track_id=new_track_id,
                old_track_id=old_track_id,
            )
            restored += 1
        except Exception:
            logger.exception(
                f"Failed to restore playlist '{first.playlist_name}' for user '{first.username}'"
            )
            failed.append(first.playlist_name)

    return restored, list(dict.fromkeys(failed))


def _choose_position(candidates: list[int], target: int) -> int:
    after = [position for position in candidates if position >= target]
    return after[0] if after else candidates[-1]


def _is_track_at(
    entries: list[ProviderPlaylistEntry], target: int, track_id: str
) -> bool:
    return 0 <= target < len(entries) and entries[target].track_id == track_id


async def _move_entry(
    provider: MusicPlaylistProvider,
    *,
    playlist_id: str,
    user_id: str,
    username: str,
    password: str,
    entry_id: str,
    target: int,
) -> None:
    await provider.move_playlist_entry(
        playlist_id=playlist_id,
        user_id=user_id,
        entry_id=entry_id,
        new_index=target,
        username=username,
        password=password,
    )


async def _restore_playlist(
    provider: MusicPlaylistProvider,
    *,
    playlist_id: str,
    playlist_name: str,
    user_id: str,
    username: str,
    password: str,
    indexes: list[int],
    new_track_id: str,
    old_track_id: str,
) -> None:
    entries = await provider.get_playlist_entries(
        playlist_id=playlist_id,
        user_id=user_id,
        username=username,
        password=password,
    )

    if old_track_id and old_track_id != new_track_id:
        old_entries = [entry for entry in entries if entry.track_id == old_track_id]
        still_present = [entry for entry in old_entries if not entry.is_missing]

        if still_present:
            raise ProviderError(
                f"Old track '{old_track_id}' is still present in playlist "
                f"'{playlist_name}' and not marked missing; refusing to modify playlist"
            )

        missing_old_ids = [entry.entry_id for entry in old_entries if entry.is_missing]

        if missing_old_ids:
            await provider.remove_playlist_entries(
                playlist_id=playlist_id,
                entry_ids=missing_old_ids,
                username=username,
                password=password,
            )
            entries = await provider.get_playlist_entries(
                playlist_id=playlist_id,
                user_id=user_id,
                username=username,
                password=password,
            )

    finalized: set[int] = set()

    for i, raw_target in enumerate(indexes):
        if i > 0:
            entries = await provider.get_playlist_entries(
                playlist_id=playlist_id,
                user_id=user_id,
                username=username,
                password=password,
            )

        candidates = [
            position
            for position, entry in enumerate(entries)
            if entry.track_id == new_track_id and position not in finalized
        ]

        if not candidates:
            await provider.add_songs_to_playlist(
                playlist_id=playlist_id,
                user_id=user_id,
                track_ids=[new_track_id],
                username=username,
                password=password,
            )
            entries = await provider.get_playlist_entries(
                playlist_id=playlist_id,
                user_id=user_id,
                username=username,
                password=password,
            )
            candidates = [
                position
                for position, entry in enumerate(entries)
                if entry.track_id == new_track_id and position not in finalized
            ]

            if not candidates:
                raise ProviderError(
                    "Added track not found in playlist entries after reload"
                )

        target = min(raw_target, len(entries) - 1)
        position = _choose_position(candidates, target)

        if position != target:
            await _move_entry(
                provider,
                playlist_id=playlist_id,
                user_id=user_id,
                username=username,
                password=password,
                entry_id=entries[position].entry_id,
                target=target,
            )
            entries = await provider.get_playlist_entries(
                playlist_id=playlist_id,
                user_id=user_id,
                username=username,
                password=password,
            )

            if not _is_track_at(entries, target, new_track_id):
                retry_candidates = [
                    pos
                    for pos, entry in enumerate(entries)
                    if entry.track_id == new_track_id and pos not in finalized
                ]

                if retry_candidates:
                    retry_position = _choose_position(retry_candidates, target)

                    if retry_position != target:
                        await _move_entry(
                            provider,
                            playlist_id=playlist_id,
                            user_id=user_id,
                            username=username,
                            password=password,
                            entry_id=entries[retry_position].entry_id,
                            target=target,
                        )
                        entries = await provider.get_playlist_entries(
                            playlist_id=playlist_id,
                            user_id=user_id,
                            username=username,
                            password=password,
                        )

                if not _is_track_at(entries, target, new_track_id):
                    raise ProviderError(
                        f"New track is not at index {target} in playlist "
                        f"'{playlist_name}' after move"
                    )

        finalized.add(target)

    for target in finalized:
        if not _is_track_at(entries, target, new_track_id):
            raise ProviderError(
                f"New track is not at index {target} in playlist "
                f"'{playlist_name}' after restore"
            )
