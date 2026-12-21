from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

from sqlmodel import Session, SQLModel, create_engine

from db.models.music_server_user import MusicServerProvider, MusicServerUser
from db.models.recommendation import (
    Recommendation,
    RecommendationProvider,
    RecommendationStrategy,
)
from db.models.sync import Sync, SyncProvider
from lib.models.provider import (
    ProviderPlaylist,
    ProviderPlaylistEntry,
    ProviderTrack,
    ProviderUser,
)
from lib.playlist_restore import (
    PlaylistEntrySnapshot,
    restore_managed_playlists,
    snapshot_managed_playlists,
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
    username: str = "alice",
    playlist_id: str = "pl-1",
    playlist_name: str = "Daily Mix",
    user_id: str = "user-1",
    index: int = 1,
) -> PlaylistEntrySnapshot:
    return PlaylistEntrySnapshot(
        username=username,
        playlist_id=playlist_id,
        playlist_name=playlist_name,
        user_id=user_id,
        index=index,
    )


@contextmanager
def _db_session():
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@contextmanager
def _patch_db(session: Session):
    @contextmanager
    def _isolated_session():
        yield session

    with (
        patch("lib.playlist_restore.get_isolated_session", _isolated_session),
        patch(
            "lib.playlist_restore.get_provider_enum",
            return_value=MusicServerProvider.jellyfin,
        ),
        patch("lib.playlist_restore.decrypt", side_effect=lambda value: value),
    ):
        yield


def _add_user(session: Session, username: str = "alice", password: str = "pw"):
    user = MusicServerUser(
        username=username,
        provider=MusicServerProvider.jellyfin,
        password=password,
    )
    session.add(user)
    session.commit()
    return user


def _add_sync(
    session: Session, username: str = "alice", playlist_name: str = "Daily Mix"
):
    config = Sync(
        provider=SyncProvider.spotify,
        playlist_id="external-1",
        playlist_name=playlist_name,
        username=username,
    )
    session.add(config)
    session.commit()
    return config


def _add_recommendation(
    session: Session, username: str = "alice", playlist_name: str = "Daily Mix"
):
    config = Recommendation(
        username=username,
        provider=RecommendationProvider.lastfm,
        strategy=RecommendationStrategy.top_tracks,
        playlist_name=playlist_name,
    )
    session.add(config)
    session.commit()
    return config


def _make_provider() -> MagicMock:
    provider = MagicMock()
    provider.get_user_by_name = AsyncMock(
        return_value=ProviderUser(id="user-1", name="alice")
    )
    provider.get_playlists = AsyncMock(
        return_value=[ProviderPlaylist(id="pl-1", name="Daily Mix")]
    )
    provider.get_playlist_entries = AsyncMock(return_value=[])
    provider.add_songs_to_playlist = AsyncMock()
    provider.remove_playlist_entries = AsyncMock()
    provider.move_playlist_entry = AsyncMock()
    return provider


class TestSnapshotManagedPlaylists:
    async def test_finds_indexes_across_sync_and_recommendation_and_dedupes(self):
        with _db_session() as session:
            _add_user(session)
            _add_sync(session, playlist_name="Daily Mix")
            _add_recommendation(session, playlist_name="Daily Mix")
            _add_sync(session, playlist_name="Discover Weekly")

            provider = _make_provider()
            provider.get_playlists = AsyncMock(
                return_value=[
                    ProviderPlaylist(id="pl-1", name="Daily Mix"),
                    ProviderPlaylist(id="pl-2", name="Discover Weekly"),
                ]
            )

            async def _get_playlist_entries(
                *, playlist_id, user_id, username, password
            ):
                if playlist_id == "pl-1":
                    return [
                        _entry("1", "other-missing", is_missing=True),
                        _entry("2", "old-track"),
                        _entry("3", "other-1"),
                    ]

                return [_entry("1", "old-track"), _entry("2", "other-1")]

            provider.get_playlist_entries = AsyncMock(side_effect=_get_playlist_entries)

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("old-track")),
                ) as find_track,
            ):
                old_id, snapshots = await snapshot_managed_playlists(
                    provider,
                    artist_name="Artist",
                    track_name="Song",
                    album_name="Album",
                    duration=300,
                )

        assert old_id == "old-track"
        assert find_track.await_args.kwargs == {
            "provider": provider,
            "artist_name": "Artist",
            "track_name": "Song",
            "album_name": "Album",
            "year": "",
            "duration": 300,
        }
        assert provider.get_playlists.await_count == 2
        assert snapshots == [
            PlaylistEntrySnapshot(
                username="alice",
                playlist_id="pl-1",
                playlist_name="Daily Mix",
                user_id="user-1",
                index=1,
            ),
            PlaylistEntrySnapshot(
                username="alice",
                playlist_id="pl-2",
                playlist_name="Discover Weekly",
                user_id="user-1",
                index=0,
            ),
        ]

    async def test_skips_missing_users_playlists_and_failures(self):
        with _db_session() as session:
            _add_user(session)
            _add_sync(session, username="alice", playlist_name="Daily Mix")
            _add_sync(session, username="bob", playlist_name="Bob Mix")
            _add_sync(session, username="carol", playlist_name="Carol Mix")
            _add_sync(session, username="alice", playlist_name="Missing Playlist")
            _add_sync(session, username="alice", playlist_name="Exploding Playlist")
            _add_user(session, username="carol")

            provider = _make_provider()

            async def _get_user_by_name(username):
                if username == "carol":
                    return None

                return ProviderUser(id="user-1", name=username)

            async def _get_playlists(*, user_id, username, password):
                if username == "carol":
                    return []

                return [
                    ProviderPlaylist(id="pl-1", name="Daily Mix"),
                    ProviderPlaylist(id="pl-2", name="Exploding Playlist"),
                ]

            async def _get_playlist_entries(
                *, playlist_id, user_id, username, password
            ):
                if playlist_id == "pl-2":
                    raise RuntimeError("playlist read failed")

                return [_entry("1", "old-track")]

            provider.get_user_by_name = AsyncMock(side_effect=_get_user_by_name)
            provider.get_playlists = AsyncMock(side_effect=_get_playlists)
            provider.get_playlist_entries = AsyncMock(side_effect=_get_playlist_entries)

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("old-track")),
                ),
            ):
                old_id, snapshots = await snapshot_managed_playlists(
                    provider,
                    artist_name="Artist",
                    track_name="Song",
                    album_name="Album",
                    duration=300,
                )

        assert old_id == "old-track"
        assert snapshots == [
            PlaylistEntrySnapshot(
                username="alice",
                playlist_id="pl-1",
                playlist_name="Daily Mix",
                user_id="user-1",
                index=0,
            )
        ]

    async def test_returns_empty_when_old_track_not_found(self):
        with _db_session() as session:
            _add_user(session)
            _add_sync(session)

            provider = _make_provider()

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("")),
                ),
            ):
                old_id, snapshots = await snapshot_managed_playlists(
                    provider,
                    artist_name="Artist",
                    track_name="Song",
                    album_name="Album",
                    duration=300,
                )

        assert old_id is None
        assert snapshots == []
        provider.get_playlists.assert_not_awaited()


class TestRestoreManagedPlaylists:
    async def test_navidrome_missing_old_entry_restores_new_between_a_and_b(self):
        with _db_session() as session:
            _add_user(session)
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
                        _entry("2", "track-b"),
                        _entry("3", "new-track"),
                    ],
                    [
                        _entry("1", "track-a"),
                        _entry("2", "new-track"),
                        _entry("3", "track-b"),
                    ],
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
            entry_ids=["2"],
            username="alice",
            password="pw",
        )
        provider.add_songs_to_playlist.assert_awaited_once_with(
            playlist_id="pl-1",
            user_id="user-1",
            track_ids=["new-track"],
            username="alice",
            password="pw",
        )
        provider.move_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            user_id="user-1",
            entry_id="3",
            new_index=1,
            username="alice",
            password="pw",
        )

    async def test_removes_old_missing_entries_earlier_in_list_and_restores_duplicates(
        self,
    ):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                side_effect=[
                    [
                        _entry("1", "old-track", is_missing=True),
                        _entry("2", "track-a"),
                        _entry("3", "old-track", is_missing=True),
                        _entry("4", "track-b"),
                    ],
                    [_entry("1", "track-a"), _entry("2", "track-b")],
                    [
                        _entry("1", "track-a"),
                        _entry("2", "track-b"),
                        _entry("3", "new-track"),
                    ],
                    [
                        _entry("1", "new-track"),
                        _entry("2", "track-a"),
                        _entry("3", "track-b"),
                    ],
                    [
                        _entry("1", "new-track"),
                        _entry("2", "track-a"),
                        _entry("3", "track-b"),
                    ],
                    [
                        _entry("1", "new-track"),
                        _entry("2", "track-a"),
                        _entry("3", "track-b"),
                        _entry("4", "new-track"),
                    ],
                    [
                        _entry("1", "new-track"),
                        _entry("2", "track-a"),
                        _entry("3", "new-track"),
                        _entry("4", "track-b"),
                    ],
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
            entry_ids=["1", "3"],
            username="alice",
            password="pw",
        )
        assert provider.add_songs_to_playlist.await_count == 2
        assert provider.move_playlist_entry.await_args_list[0].kwargs == {
            "playlist_id": "pl-1",
            "user_id": "user-1",
            "entry_id": "3",
            "new_index": 0,
            "username": "alice",
            "password": "pw",
        }
        assert provider.move_playlist_entry.await_args_list[1].kwargs == {
            "playlist_id": "pl-1",
            "user_id": "user-1",
            "entry_id": "4",
            "new_index": 2,
            "username": "alice",
            "password": "pw",
        }

    async def test_clamps_target_when_playlist_shrank(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                side_effect=[
                    [
                        _entry("1", "new-track"),
                        _entry("2", "track-a"),
                        _entry("3", "track-b"),
                    ],
                    [
                        _entry("1", "track-a"),
                        _entry("2", "track-b"),
                        _entry("3", "new-track"),
                    ],
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
                    provider,
                    [_make_snapshot(index=5)],
                    old_track_id="old-track",
                    artist_name="Artist",
                    track_name="Song",
                    album_name="Album",
                    duration=300,
                )

        assert restored == 1
        assert failed == []
        provider.add_songs_to_playlist.assert_not_awaited()
        provider.move_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            user_id="user-1",
            entry_id="1",
            new_index=2,
            username="alice",
            password="pw",
        )

    async def test_mismatch_when_old_track_still_present_leaves_playlist_untouched(
        self,
    ):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                return_value=[
                    _entry("1", "track-a"),
                    _entry("2", "old-track"),
                    _entry("3", "track-b"),
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        provider.add_songs_to_playlist.assert_not_awaited()
        provider.move_playlist_entry.assert_not_awaited()

    async def test_adds_track_and_moves_to_original_index(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                side_effect=[
                    [_entry("1", "track-a"), _entry("2", "track-b")],
                    [
                        _entry("1", "track-a"),
                        _entry("2", "track-b"),
                        _entry("3", "new-track"),
                    ],
                    [
                        _entry("1", "track-a"),
                        _entry("2", "new-track"),
                        _entry("3", "track-b"),
                    ],
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        provider.add_songs_to_playlist.assert_awaited_once_with(
            playlist_id="pl-1",
            user_id="user-1",
            track_ids=["new-track"],
            username="alice",
            password="pw",
        )
        provider.move_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            user_id="user-1",
            entry_id="3",
            new_index=1,
            username="alice",
            password="pw",
        )
        provider.remove_playlist_entries.assert_not_awaited()

    async def test_moves_already_present_new_track_to_snapshot_index(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                side_effect=[
                    [
                        _entry("1", "track-a"),
                        _entry("2", "track-b"),
                        _entry("3", "new-track"),
                    ],
                    [
                        _entry("1", "track-a"),
                        _entry("2", "new-track"),
                        _entry("3", "track-b"),
                    ],
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        provider.add_songs_to_playlist.assert_not_awaited()
        provider.move_playlist_entry.assert_awaited_once_with(
            playlist_id="pl-1",
            user_id="user-1",
            entry_id="3",
            new_index=1,
            username="alice",
            password="pw",
        )

    async def test_skips_move_when_already_at_snapshot_index(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                return_value=[
                    _entry("1", "track-a"),
                    _entry("2", "new-track"),
                    _entry("3", "track-b"),
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        provider.add_songs_to_playlist.assert_not_awaited()
        provider.move_playlist_entry.assert_not_awaited()

    async def test_retries_move_once_when_verification_fails(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                side_effect=[
                    [_entry("1", "new-track"), _entry("2", "track-a")],
                    [_entry("1", "new-track"), _entry("2", "track-a")],
                    [_entry("1", "track-a"), _entry("2", "new-track")],
                ]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        assert provider.move_playlist_entry.await_count == 2
        for call in provider.move_playlist_entry.await_args_list:
            assert call.kwargs["entry_id"] == "1"
            assert call.kwargs["new_index"] == 1

    async def test_marks_playlist_failed_when_verification_fails_twice(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()
            provider.get_playlist_entries = AsyncMock(
                return_value=[_entry("1", "new-track"), _entry("2", "track-a")]
            )

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        assert provider.move_playlist_entry.await_count == 2

    async def test_collects_per_playlist_failure_and_continues(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()

            async def _get_playlist_entries(
                *, playlist_id, user_id, username, password
            ):
                if playlist_id == "pl-1":
                    raise RuntimeError("playlist read failed")

                return [_entry("1", "new-track")]

            provider.get_playlist_entries = AsyncMock(side_effect=_get_playlist_entries)

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
                            index=0,
                        ),
                    ],
                    old_track_id="old-track",
                    artist_name="Artist",
                    track_name="Song",
                    album_name="Album",
                    duration=300,
                )

        assert restored == 1
        assert failed == ["Daily Mix"]

    async def test_marks_all_failed_when_new_track_not_found(self):
        with _db_session() as session:
            _add_user(session)
            provider = _make_provider()

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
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
        provider.get_playlist_entries.assert_not_awaited()

    async def test_marks_playlist_failed_when_music_server_user_missing(self):
        with _db_session() as session:
            provider = _make_provider()

            with (
                _patch_db(session),
                patch(
                    "lib.playlist_restore.find_track",
                    AsyncMock(return_value=_make_track("new-track")),
                ),
            ):
                restored, failed = await restore_managed_playlists(
                    provider,
                    [_make_snapshot(index=0)],
                    old_track_id="old-track",
                    artist_name="Artist",
                    track_name="Song",
                    album_name="Album",
                    duration=300,
                )

        assert restored == 0
        assert failed == ["Daily Mix"]
        provider.get_playlist_entries.assert_not_awaited()

    async def test_returns_immediately_when_no_snapshots(self):
        provider = _make_provider()

        with patch("lib.playlist_restore.find_track") as find_track:
            restored, failed = await restore_managed_playlists(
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
