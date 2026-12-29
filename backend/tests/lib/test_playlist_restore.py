import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from lib.models.provider import (
    ProviderPlaylist,
    ProviderPlaylistEntry,
    ProviderPlaylistListing,
    ProviderTrack,
)
from lib.playlist_restore import (
    TRACK_INDEX_MAX_ATTEMPTS,
    TRACK_INDEX_RETRY_DELAY_SECONDS,
    PlaylistEntrySnapshot,
    _restore_playlist,
    restore_playlists,
    snapshot_playlists,
)


def _make_track(id: str = "track-1") -> ProviderTrack:
    return ProviderTrack(
        id=id,
        track_name="Song",
        album_name="Album",
        album_id="album-1",
        musicbrainz_id="",
        artists=["Artist"],
        duration_ticks=300 * 10_000_000,
        year="2024",
    )


def _entry(
    entry_id: str, track_id: str, *, is_missing: bool = False
) -> ProviderPlaylistEntry:
    return ProviderPlaylistEntry(
        entry_id=entry_id, track_id=track_id, is_missing=is_missing
    )


def _make_snapshot(
    *,
    playlist_id: str = "pl-1",
    playlist_name: str = "Daily Mix",
    owner_id: str = "user-1",
    index: int = 1,
) -> PlaylistEntrySnapshot:
    return PlaylistEntrySnapshot(
        playlist_id=playlist_id,
        playlist_name=playlist_name,
        owner_id=owner_id,
        index=index,
    )


def _make_provider() -> MagicMock:
    provider = MagicMock()
    provider.supports_safe_entry_removal = True
    provider.track_ids_change_on_path_change = False
    provider.get_all_playlists = AsyncMock(return_value=[])
    provider.get_playlist_entries = AsyncMock(return_value=[])
    provider.remove_playlist_entries = AsyncMock()
    provider.insert_playlist_entry = AsyncMock()
    provider.add_songs_to_playlist = AsyncMock()
    return provider


class TestSnapshotPlaylists:
    async def test_records_indexes_across_multiple_owners_and_skips_failures(self):
        provider = _make_provider()
        provider.get_all_playlists = AsyncMock(
            return_value=[
                ProviderPlaylist(id="pl-1", name="Daily Mix", owner_id="user-1"),
                ProviderPlaylist(id="pl-2", name="Bob Mix", owner_id="user-2"),
                ProviderPlaylist(id="pl-3", name="Broken", owner_id="user-3"),
            ]
        )

        async def _get_playlist_entries(*, playlist_id, owner_id):
            if playlist_id == "pl-3":
                raise RuntimeError("playlist read failed")

            if playlist_id == "pl-1":
                return [
                    _entry("1", "other-missing", is_missing=True),
                    _entry("2", "old-track"),
                    _entry("3", "other-1"),
                ]

            return [_entry("1", "old-track"), _entry("2", "other-1")]

        provider.get_playlist_entries = AsyncMock(side_effect=_get_playlist_entries)

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("old-track")),
        ) as find_track:
            old_id, snapshots, failed = await snapshot_playlists(
                provider,
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
                path="Artist/Album/Track.mp3",
            )

        assert old_id == "old-track"
        assert failed == ["Broken"]
        assert find_track.await_args.kwargs == {
            "provider": provider,
            "artist_name": "Artist",
            "track_name": "Song",
            "album_name": "Album",
            "year": "",
            "duration": 300,
            "strict": True,
            "path": "Artist/Album/Track.mp3",
        }
        assert [
            call.kwargs for call in provider.get_playlist_entries.await_args_list
        ] == [
            {"playlist_id": "pl-1", "owner_id": "user-1"},
            {"playlist_id": "pl-2", "owner_id": "user-2"},
            {"playlist_id": "pl-3", "owner_id": "user-3"},
        ]
        assert snapshots == [
            PlaylistEntrySnapshot(
                playlist_id="pl-1",
                playlist_name="Daily Mix",
                owner_id="user-1",
                index=1,
            ),
            PlaylistEntrySnapshot(
                playlist_id="pl-2",
                playlist_name="Bob Mix",
                owner_id="user-2",
                index=0,
            ),
        ]

    async def test_returns_empty_when_old_track_not_found(self):
        provider = _make_provider()

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("")),
        ):
            old_id, snapshots, failed = await snapshot_playlists(
                provider,
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert old_id is None
        assert snapshots == []
        assert failed == []
        provider.get_all_playlists.assert_not_awaited()
        provider.get_playlist_entries.assert_not_awaited()

    async def test_returns_playlist_listing_failures(self):
        provider = _make_provider()
        provider.get_all_playlists = AsyncMock(
            return_value=ProviderPlaylistListing(
                [ProviderPlaylist(id="pl-1", name="Daily Mix", owner_id="user-1")],
                ["Jellyfin playlists for user 'apple'"],
            )
        )
        provider.get_playlist_entries = AsyncMock(
            return_value=[_entry("1", "old-track")]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("old-track")),
        ):
            old_id, snapshots, failed = await snapshot_playlists(
                provider,
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert old_id == "old-track"
        assert len(snapshots) == 1
        assert failed == ["Jellyfin playlists for user 'apple'"]


class _PositionPlaylistProvider:
    supports_safe_entry_removal = True
    track_ids_change_on_path_change = False

    def __init__(self):
        self.entries = [["old-A", True], ["old-B", True], ["C", False]]

    async def get_playlist_entries(self, *, playlist_id, owner_id):
        await asyncio.sleep(0)
        return [
            ProviderPlaylistEntry(
                entry_id=str(index + 1),
                track_id=track_id,
                is_missing=is_missing,
            )
            for index, (track_id, is_missing) in enumerate(self.entries)
        ]

    async def remove_playlist_entries(self, *, playlist_id, owner_id, entry_ids):
        await asyncio.sleep(0)
        indexes = sorted((int(entry_id) - 1 for entry_id in entry_ids), reverse=True)
        for index in indexes:
            self.entries.pop(index)

    async def insert_playlist_entry(self, *, playlist_id, owner_id, track_id, index):
        await asyncio.sleep(0)
        self.entries.insert(index, [track_id, False])


class TestRestorePlaylists:
    async def test_concurrent_restores_do_not_remove_wrong_position_entries(
        self, monkeypatch
    ):
        monkeypatch.setattr(
            "lib.playlist_restore._playlist_lock",
            asyncio.Lock(),
        )
        provider = _PositionPlaylistProvider()

        results = await asyncio.gather(
            _restore_playlist(
                provider,
                playlist_id="pl-1",
                playlist_name="Daily Mix",
                owner_id="user-1",
                indexes=[0],
                new_track_id="new-A",
                old_track_id="old-A",
            ),
            _restore_playlist(
                provider,
                playlist_id="pl-1",
                playlist_name="Daily Mix",
                owner_id="user-1",
                indexes=[1],
                new_track_id="new-B",
                old_track_id="old-B",
            ),
            return_exceptions=True,
        )

        assert results == [None, None]
        assert [track_id for track_id, _ in provider.entries] == [
            "new-A",
            "new-B",
            "C",
        ]

    async def test_navidrome_missing_old_entry_restores_new_between_a_and_b(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [
                    _entry("1", "track-a"),
                    _entry("2", "old-track", is_missing=True),
                    _entry("3", "track-b"),
                ],
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            entry_ids=["2"],
        )
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-track",
            index=1,
        )
        provider.add_songs_to_playlist.assert_not_awaited()

    async def test_inserts_without_removing_hidden_old_entry_when_removal_unsupported(
        self,
    ):
        provider = _make_provider()
        provider.supports_safe_entry_removal = False
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_not_awaited()
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-track",
            index=1,
        )

    async def test_does_not_remove_when_old_entry_is_absent_and_removal_supported(
        self,
    ):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_not_awaited()
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-track",
            index=1,
        )

    async def test_removes_old_missing_entries_and_restores_duplicates(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [
                    _entry("1", "old-track", is_missing=True),
                    _entry("2", "track-a"),
                    _entry("3", "old-track", is_missing=True),
                    _entry("4", "track-b"),
                ],
                [_entry("2", "track-a"), _entry("4", "track-b")],
                [
                    _entry("5", "new-track"),
                    _entry("2", "track-a"),
                    _entry("4", "track-b"),
                ],
                [
                    _entry("5", "new-track"),
                    _entry("2", "track-a"),
                    _entry("4", "track-b"),
                ],
                [
                    _entry("5", "new-track"),
                    _entry("2", "track-a"),
                    _entry("6", "new-track"),
                    _entry("4", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=0), _make_snapshot(index=2)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            entry_ids=["1", "3"],
        )
        assert [
            call.kwargs for call in provider.insert_playlist_entry.await_args_list
        ] == [
            {
                "playlist_id": "pl-1",
                "owner_id": "user-1",
                "track_id": "new-track",
                "index": 0,
            },
            {
                "playlist_id": "pl-1",
                "owner_id": "user-1",
                "track_id": "new-track",
                "index": 2,
            },
        ]

    async def test_clamps_target_when_playlist_shrank(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "track-b"),
                    _entry("3", "new-track"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=5)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_not_awaited()
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-track",
            index=2,
        )

    async def test_mismatch_when_old_track_still_present_leaves_playlist_untouched(
        self,
    ):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            return_value=[
                _entry("1", "track-a"),
                _entry("2", "old-track"),
                _entry("3", "track-b"),
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == ["Daily Mix"]
        provider.remove_playlist_entries.assert_not_awaited()
        provider.insert_playlist_entry.assert_not_awaited()

    async def test_adds_track_at_original_index(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-track",
            index=1,
        )
        provider.remove_playlist_entries.assert_not_awaited()

    async def test_repositions_already_present_new_track(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [
                    _entry("1", "track-a"),
                    _entry("2", "track-b"),
                    _entry("3", "new-track"),
                ],
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            entry_ids=["3"],
        )
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-track",
            index=1,
        )

    async def test_skips_insert_when_already_at_snapshot_index(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            return_value=[
                _entry("1", "track-a"),
                _entry("2", "new-track"),
                _entry("3", "track-b"),
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        provider.remove_playlist_entries.assert_not_awaited()
        provider.insert_playlist_entry.assert_not_awaited()

    async def test_retries_once_when_verification_fails(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("3", "new-track"),
                    _entry("1", "track-a"),
                    _entry("2", "track-b"),
                ],
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("4", "new-track"),
                    _entry("2", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        assert provider.insert_playlist_entry.await_count == 2
        for call in provider.insert_playlist_entry.await_args_list:
            assert call.kwargs == {
                "playlist_id": "pl-1",
                "owner_id": "user-1",
                "track_id": "new-track",
                "index": 1,
            }
        provider.remove_playlist_entries.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            entry_ids=["3"],
        )

    async def test_reports_off_position_without_removal_when_removal_unsupported(self):
        provider = _make_provider()
        provider.supports_safe_entry_removal = False
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("3", "new-track"),
                    _entry("1", "track-a"),
                    _entry("2", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == ["Daily Mix (restored at a different position)"]
        assert provider.insert_playlist_entry.await_count == 1
        provider.remove_playlist_entries.assert_not_awaited()

    async def test_retries_insert_once_when_track_absent_and_removal_unsupported(
        self,
    ):
        provider = _make_provider()
        provider.supports_safe_entry_removal = False
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        assert provider.insert_playlist_entry.await_count == 2
        provider.remove_playlist_entries.assert_not_awaited()

    async def test_reports_restored_at_different_position_when_still_off(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("3", "new-track"),
                    _entry("1", "track-a"),
                    _entry("2", "track-b"),
                ],
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("5", "new-track"),
                    _entry("1", "track-a"),
                    _entry("2", "track-b"),
                ],
            ]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == ["Daily Mix (restored at a different position)"]
        assert provider.insert_playlist_entry.await_count == 2

    async def test_fails_when_track_missing_after_retry(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            return_value=[_entry("1", "track-a"), _entry("2", "track-b")]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == ["Daily Mix"]
        assert provider.insert_playlist_entry.await_count == 2

    async def test_collects_per_playlist_failure_and_continues(self):
        provider = _make_provider()

        async def _get_playlist_entries(*, playlist_id, owner_id):
            if playlist_id == "pl-1":
                raise RuntimeError("playlist read failed")

            return [_entry("1", "new-track")]

        provider.get_playlist_entries = AsyncMock(side_effect=_get_playlist_entries)

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ):
            restored, failed = await restore_playlists(
                provider,
                [
                    _make_snapshot(
                        playlist_id="pl-1",
                        playlist_name="Daily Mix",
                        index=0,
                    ),
                    _make_snapshot(
                        playlist_id="pl-2",
                        playlist_name="Discover Weekly",
                        owner_id="user-2",
                        index=0,
                    ),
                ],
                old_track_id="",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == ["Daily Mix"]

    async def test_marks_all_failed_when_new_track_not_found(self):
        provider = _make_provider()

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(return_value=_make_track("")),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
        ):
            restored, failed = await restore_playlists(
                provider,
                [
                    _make_snapshot(index=0),
                    _make_snapshot(index=2),
                    _make_snapshot(
                        playlist_id="pl-2",
                        playlist_name="Discover Weekly",
                        index=0,
                    ),
                ],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == ["Daily Mix", "Discover Weekly"]
        assert find_track.await_count == TRACK_INDEX_MAX_ATTEMPTS
        assert sleep.await_count == TRACK_INDEX_MAX_ATTEMPTS - 1
        provider.get_playlist_entries.assert_not_awaited()

    async def test_retries_until_new_track_is_indexed(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "new-track")],
            ]
        )

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(side_effect=[_make_track(""), _make_track("new-track")]),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        assert find_track.await_count == 2
        assert TRACK_INDEX_MAX_ATTEMPTS == 6
        assert TRACK_INDEX_RETRY_DELAY_SECONDS == 10
        sleep.assert_awaited_once_with(10)

    async def test_retries_after_transient_lookup_exception(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            return_value=[_entry("1", "track-a"), _entry("2", "new-track")]
        )

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(
                    side_effect=[
                        RuntimeError("transient lookup failure"),
                        _make_track("new-track"),
                    ]
                ),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        assert find_track.await_count == 2
        sleep.assert_awaited_once_with(TRACK_INDEX_RETRY_DELAY_SECONDS)

    async def test_raises_lookup_exception_after_last_attempt(self):
        provider = _make_provider()

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(side_effect=RuntimeError("persistent failure")),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
            pytest.raises(RuntimeError, match="persistent failure"),
        ):
            await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert find_track.await_count == 6
        assert sleep.await_count == 5

    async def test_jellyfin_retries_when_search_returns_old_track_id(self):
        provider = _make_provider()
        provider.track_ids_change_on_path_change = True
        provider.get_playlist_entries = AsyncMock(
            return_value=[_entry("1", "track-a"), _entry("2", "new-track")]
        )

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(
                    side_effect=[
                        _make_track("old-track"),
                        _make_track("new-track"),
                    ]
                ),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        assert find_track.await_count == 2
        sleep.assert_awaited_once()

    async def test_jellyfin_reports_failure_when_old_track_id_persists(self):
        provider = _make_provider()
        provider.track_ids_change_on_path_change = True

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(return_value=_make_track("old-track")),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == ["Daily Mix"]
        assert find_track.await_count == TRACK_INDEX_MAX_ATTEMPTS
        assert sleep.await_count == TRACK_INDEX_MAX_ATTEMPTS - 1
        provider.get_playlist_entries.assert_not_awaited()

    async def test_jellyfin_scan_both_matches_prefers_new_path(self):
        provider = _make_provider()
        provider.supports_safe_entry_removal = False
        provider.track_ids_change_on_path_change = True
        provider.search_track = AsyncMock(
            return_value=[
                ProviderTrack(
                    id="old-id",
                    track_name="Song",
                    album_name="Album",
                    artists=["Artist"],
                    duration_ticks=300 * 10_000_000,
                    year="2024",
                    path="/media/downloads/Artist/Album/Song.mp3",
                ),
                ProviderTrack(
                    id="new-id",
                    track_name="Song",
                    album_name="Album",
                    artists=["Artist"],
                    duration_ticks=300 * 10_000_000,
                    year="2024",
                    path="/media/downloads/Artist/Album/Song.flac",
                ),
            ]
        )
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-id"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch("lib.playlist_restore.asyncio.sleep", AsyncMock()):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-id",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
                path="Artist/Album/Song.flac",
            )

        assert restored == 1
        assert failed == []
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-id",
            index=1,
        )

    async def test_retries_until_new_path_is_indexed_instead_of_using_duplicate(self):
        provider = _make_provider()
        provider.supports_safe_entry_removal = False
        provider.track_ids_change_on_path_change = True
        duplicate = ProviderTrack(
            id="duplicate-id",
            track_name="Song",
            album_name="Album",
            artists=["Artist"],
            duration_ticks=300 * 10_000_000,
            year="2024",
            path="/media/downloads/Artist/Album Copy/Song.flac",
        )
        new_track = ProviderTrack(
            id="new-id",
            track_name="Song",
            album_name="Album",
            artists=["Artist"],
            duration_ticks=300 * 10_000_000,
            year="2024",
            path="/media/downloads/Artist/Album/Song.flac",
        )
        provider.search_track = AsyncMock(side_effect=[[duplicate], [new_track]])
        provider.get_playlist_entries = AsyncMock(
            side_effect=[
                [_entry("1", "track-a"), _entry("2", "track-b")],
                [
                    _entry("1", "track-a"),
                    _entry("2", "new-id"),
                    _entry("3", "track-b"),
                ],
            ]
        )

        with patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep:
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-id",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
                path="Artist/Album/Song.flac",
            )

        assert restored == 1
        assert failed == []
        assert provider.search_track.await_count == 2
        sleep.assert_awaited_once_with(TRACK_INDEX_RETRY_DELAY_SECONDS)
        provider.insert_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            owner_id="user-1",
            track_id="new-id",
            index=1,
        )

    async def test_passes_library_path_to_find_track(self):
        provider = _make_provider()
        provider.get_playlist_entries = AsyncMock(
            return_value=[_entry("1", "track-a"), _entry("2", "new-track")]
        )

        with patch(
            "lib.playlist_restore.find_track",
            AsyncMock(return_value=_make_track("new-track")),
        ) as find_track:
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
                path="Artist/Album/Track.flac",
            )

        assert restored == 1
        assert failed == []
        assert find_track.await_args.kwargs["path"] == "Artist/Album/Track.flac"

    async def test_navidrome_accepts_unchanged_track_id_without_retry(self):
        provider = _make_provider()
        provider.track_ids_change_on_path_change = False
        provider.get_playlist_entries = AsyncMock(
            return_value=[_entry("1", "track-a"), _entry("2", "old-track")]
        )

        with (
            patch(
                "lib.playlist_restore.find_track",
                AsyncMock(return_value=_make_track("old-track")),
            ) as find_track,
            patch("lib.playlist_restore.asyncio.sleep", AsyncMock()) as sleep,
        ):
            restored, failed = await restore_playlists(
                provider,
                [_make_snapshot(index=1)],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 1
        assert failed == []
        assert find_track.await_count == 1
        sleep.assert_not_awaited()

    async def test_returns_immediately_when_no_snapshots(self):
        provider = _make_provider()

        with patch("lib.playlist_restore.find_track") as find_track:
            restored, failed = await restore_playlists(
                provider,
                [],
                old_track_id="old-track",
                artist_name="Artist",
                track_name="Song",
                album_name="Album",
                duration=300,
            )

        assert restored == 0
        assert failed == []
        find_track.assert_not_called()
        provider.get_playlist_entries.assert_not_awaited()
