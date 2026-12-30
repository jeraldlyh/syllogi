import asyncio
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine

from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.upgrade_session import (
    create_upgrade_session,
    get_upgrade_session_by_id,
)
from lib.download import (
    MAX_ERROR_MESSAGE_LENGTH,
    LosslessUpgradeError,
    _format_playlist_error,
    download_missing_tracks,
    upgrade_non_lossless_tracks,
    upgrade_track,
    upgrade_track_task,
)
from lib.models.common import ExternalTrack
from lib.models.provider import ProviderTrack
from lib.playlist_restore import PlaylistEntrySnapshot


def _make_external_track(
    artist_name="Test Artist",
    track_name="Test Track",
    album_name="Test Album",
    year="2024",
    duration=300,
) -> ExternalTrack:
    return ExternalTrack(
        artist_name=artist_name,
        track_name=track_name,
        album_name=album_name,
        year=year,
        duration=duration,
    )


def _make_provider_track(
    track_name="Test Track",
    album_name="Test Album",
    artists=None,
    duration_ticks=3000000000,  # NOTE: 300 seconds
) -> ProviderTrack:
    return ProviderTrack(
        id="track-1",
        track_name=track_name,
        album_name=album_name,
        album_id="",
        musicbrainz_id="",
        artists=artists or ["Test Artist"],
        duration_ticks=duration_ticks,
        year="2024",
    )


@contextmanager
def _patch_download_mocks(**overrides):
    defaults = {
        "is_track_exists_in_path": MagicMock(return_value=False),
        "is_slskd_configured": MagicMock(return_value=True),
        "download_track_slskd": AsyncMock(return_value=True),
        "download_track_youtube": AsyncMock(return_value=False),
        "get_existing_track_path": MagicMock(return_value=None),
        "tag_audio_file": AsyncMock(),
        "MusicBrainzMetadataProvider": MagicMock(),
    }
    defaults.update(overrides)

    mocks = {}

    for name, mock in defaults.items():
        patcher = patch(f"lib.download.{name}", mock)
        patcher.start()
        mocks[name] = mock

    try:
        yield mocks
    finally:
        patch.stopall()


@contextmanager
def _patch_upgrade_mocks(**overrides):
    defaults = {
        "is_slskd_configured": MagicMock(return_value=True),
        "is_track_exists_in_path": MagicMock(return_value=True),
        "is_track_lossless": MagicMock(return_value=False),
        "get_existing_track_path": MagicMock(return_value="/music/Test Track.mp3"),
        "os.remove": MagicMock(),
        "download_track_slskd": AsyncMock(return_value="/music/Test Track.flac"),
        "os.path.exists": MagicMock(return_value=True),
        "carry_over_metadata": AsyncMock(),
    }
    defaults.update(overrides)

    mocks = {}

    for name, mock in defaults.items():
        patcher = patch(f"lib.download.{name}", mock)
        patcher.start()
        mocks[name] = mock

    try:
        yield mocks
    finally:
        patch.stopall()


class TestDownloadMissingTracks:
    async def test_returns_found_when_track_already_exists(self):
        song = _make_external_track()

        with _patch_download_mocks(
            is_track_exists_in_path=MagicMock(return_value=True)
        ) as mocks:
            found, missing = await download_missing_tracks(missing_tracks=[song])

        assert found == [song]
        assert missing == []
        mocks["download_track_slskd"].assert_not_awaited()
        mocks["download_track_youtube"].assert_not_awaited()

    async def test_downloads_via_slskd_when_enabled(self):
        song = _make_external_track()
        existing_path = "/music/Test Artist/Test Album/Test Track.mp3"

        mb_track = MagicMock()
        mb_track.id = "recording-mbid"
        mb_track.track_name = "MB Track"
        mb_track.album_name = "MB Album"
        mb_track.genres = ["Rock"]

        mb_provider_instance = MagicMock()
        mb_provider_instance.get_artist_track = AsyncMock(return_value=mb_track)
        mb_provider_class = MagicMock(return_value=mb_provider_instance)

        with _patch_download_mocks(
            get_existing_track_path=MagicMock(return_value=existing_path),
            MusicBrainzMetadataProvider=mb_provider_class,
        ) as mocks:
            found, missing = await download_missing_tracks(missing_tracks=[song])

        assert found == [song]
        assert missing == []
        mocks["download_track_slskd"].assert_awaited_once_with(
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
        )
        mocks["download_track_youtube"].assert_not_awaited()
        mocks["tag_audio_file"].assert_awaited_once_with(
            file_path=existing_path,
            artist_name="Test Artist",
            track_name="MB Track",
            album_name="MB Album",
            year="2024",
            genres=["Rock"],
            duration=300,
            musicbrainz_id="recording-mbid",
        )

    async def test_falls_back_to_youtube_when_slskd_fails(self):
        song = _make_external_track()

        with _patch_download_mocks(
            download_track_slskd=AsyncMock(return_value=False),
            download_track_youtube=AsyncMock(return_value=True),
        ) as mocks:
            found, missing = await download_missing_tracks(missing_tracks=[song])

        assert found == [song]
        assert missing == []
        mocks["download_track_slskd"].assert_awaited_once()
        mocks["download_track_youtube"].assert_awaited_once_with(
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
        )
        mocks["tag_audio_file"].assert_not_awaited()

    async def test_returns_missing_when_all_downloads_fail(self):
        song = _make_external_track()

        with _patch_download_mocks(
            download_track_slskd=AsyncMock(return_value=False),
            download_track_youtube=AsyncMock(return_value=False),
        ) as mocks:
            found, missing = await download_missing_tracks(missing_tracks=[song])

        assert found == []
        assert missing == [song]
        mocks["download_track_slskd"].assert_awaited_once()
        mocks["download_track_youtube"].assert_awaited_once()

    async def test_handles_multiple_tracks(self):
        existing_song = _make_external_track(track_name="Existing Track")
        downloaded_song = _make_external_track(track_name="Downloaded Track")
        still_missing_song = _make_external_track(track_name="Still Missing Track")

        def exists_side_effect(artist_name, track_name, album_name):
            return track_name == "Existing Track"

        def slskd_side_effect(artist_name, track_name, album_name, duration):
            return track_name == "Downloaded Track"

        with _patch_download_mocks(
            is_track_exists_in_path=MagicMock(side_effect=exists_side_effect),
            download_track_slskd=AsyncMock(side_effect=slskd_side_effect),
            download_track_youtube=AsyncMock(return_value=False),
        ) as mocks:
            found, missing = await download_missing_tracks(
                missing_tracks=[existing_song, downloaded_song, still_missing_song]
            )

        assert found == [existing_song, downloaded_song]
        assert missing == [still_missing_song]
        mocks["download_track_slskd"].assert_awaited()
        mocks["download_track_youtube"].assert_awaited_once()


class TestUpgradeNonLosslessTracks:
    async def test_returns_empty_when_slskd_not_configured(self):
        track = _make_provider_track()

        with _patch_upgrade_mocks(
            is_slskd_configured=MagicMock(return_value=False)
        ) as mocks:
            upgraded = await upgrade_non_lossless_tracks(tracks=[track])

        assert upgraded == []
        mocks["download_track_slskd"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_skips_track_not_on_disk(self):
        track = _make_provider_track()

        with _patch_upgrade_mocks(
            is_track_exists_in_path=MagicMock(return_value=False)
        ) as mocks:
            upgraded = await upgrade_non_lossless_tracks(tracks=[track])

        assert upgraded == []
        mocks["download_track_slskd"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_skips_already_lossless_track(self):
        track = _make_provider_track()

        with _patch_upgrade_mocks(
            is_track_lossless=MagicMock(return_value=True)
        ) as mocks:
            upgraded = await upgrade_non_lossless_tracks(tracks=[track])

        assert upgraded == []
        mocks["download_track_slskd"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_skips_track_without_existing_path(self):
        track = _make_provider_track()

        with _patch_upgrade_mocks(
            get_existing_track_path=MagicMock(return_value=None)
        ) as mocks:
            upgraded = await upgrade_non_lossless_tracks(tracks=[track])

        assert upgraded == []
        mocks["download_track_slskd"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_upgrades_non_lossless_track(self):
        track = _make_provider_track()

        with _patch_upgrade_mocks() as mocks:
            upgraded = await upgrade_non_lossless_tracks(tracks=[track])

        assert upgraded == [track]
        mocks["os.remove"].assert_called_once_with("/music/Test Track.mp3")
        mocks["download_track_slskd"].assert_awaited_once_with(
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            lossless_only=True,
        )

    async def test_returns_empty_when_slskd_download_fails(self):
        track = _make_provider_track()

        with _patch_upgrade_mocks(
            download_track_slskd=AsyncMock(return_value=False)
        ) as mocks:
            upgraded = await upgrade_non_lossless_tracks(tracks=[track])

        assert upgraded == []
        mocks["os.remove"].assert_not_called()
        mocks["download_track_slskd"].assert_awaited_once_with(
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            lossless_only=True,
        )

    async def test_continues_past_track_with_lossless_upgrade_error(self):
        failing = _make_provider_track(track_name="Failing Track")
        succeeding = _make_provider_track(track_name="Succeeding Track")
        upgrade = AsyncMock(side_effect=[LosslessUpgradeError("bad FLAC"), True])

        with _patch_upgrade_mocks(upgrade_track=upgrade):
            upgraded = await upgrade_non_lossless_tracks(tracks=[failing, succeeding])

        assert upgraded == [succeeding]
        assert upgrade.await_count == 2


class TestUpgradeTrack:
    async def test_returns_none_when_slskd_not_configured(self):
        with _patch_upgrade_mocks(
            is_slskd_configured=MagicMock(return_value=False)
        ) as mocks:
            result = await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path="/music/Test Track.mp3",
            )

        assert result is None
        mocks["download_track_slskd"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_removes_existing_file_after_success(self):
        with _patch_upgrade_mocks() as mocks:
            result = await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path="/music/Test Track.mp3",
            )

        assert result == "/music/Test Track.flac"
        mocks["download_track_slskd"].assert_awaited_once_with(
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            lossless_only=True,
        )
        mocks["carry_over_metadata"].assert_awaited_once_with(
            "/music/Test Track.mp3",
            "/music/Test Track.flac",
            artist_name="Test Artist",
            album_name="Test Album",
        )
        mocks["os.remove"].assert_called_once_with("/music/Test Track.mp3")

    async def test_removes_flac_and_keeps_original_when_carry_over_fails(self):
        existing_path = "/music/Test Track.mp3"
        flac_path = "/music/Test Track.flac"

        with (
            _patch_upgrade_mocks(
                carry_over_metadata=AsyncMock(side_effect=OSError("corrupt"))
            ) as mocks,
            pytest.raises(
                LosslessUpgradeError,
                match="Downloaded FLAC could not be tagged and was removed; original file kept",
            ),
        ):
            await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path=existing_path,
            )

        mocks["carry_over_metadata"].assert_awaited_once()
        mocks["os.remove"].assert_called_once_with(flac_path)

    async def test_raises_even_when_untagged_flac_removal_fails(self):
        existing_path = "/music/Test Track.mp3"
        flac_path = "/music/Test Track.flac"

        with (
            _patch_upgrade_mocks(
                carry_over_metadata=AsyncMock(side_effect=OSError("corrupt")),
                **{"os.remove": MagicMock(side_effect=OSError("busy"))},
            ) as mocks,
            pytest.raises(
                LosslessUpgradeError,
                match="Downloaded FLAC could not be tagged and could not be removed; original file kept",
            ),
        ):
            await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path=existing_path,
            )

        mocks["os.remove"].assert_called_once_with(flac_path)

    async def test_raises_when_flac_is_missing(self):
        existing_path = "/music/Test Track.mp3"

        with (
            _patch_upgrade_mocks(
                download_track_slskd=AsyncMock(return_value="/music/Missing.flac"),
                **{"os.path.exists": MagicMock(return_value=False)},
            ) as mocks,
            pytest.raises(
                LosslessUpgradeError,
                match="Lossless download finished but the FLAC file could not be located; original file kept",
            ),
        ):
            await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path=existing_path,
            )

        mocks["carry_over_metadata"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_tags_and_removes_only_exact_downloaded_path(self):
        existing_path = "/music/Track.mp3"

        with _patch_upgrade_mocks(
            download_track_slskd=AsyncMock(return_value="/music/Track.FLAC"),
        ) as mocks:
            result = await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path=existing_path,
            )

        assert result == "/music/Track.FLAC"
        mocks["carry_over_metadata"].assert_awaited_once_with(
            existing_path,
            "/music/Track.FLAC",
            artist_name="Test Artist",
            album_name="Test Album",
        )
        mocks["os.remove"].assert_called_once_with(existing_path)

    async def test_refuses_up_front_when_flac_already_exists(self):
        with (
            _patch_upgrade_mocks(
                is_track_lossless=MagicMock(return_value=True)
            ) as mocks,
            pytest.raises(LosslessUpgradeError, match="FLAC file already exists"),
        ):
            await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path="/music/Test Track.mp3",
            )

        mocks["download_track_slskd"].assert_not_awaited()
        mocks["carry_over_metadata"].assert_not_awaited()
        mocks["os.remove"].assert_not_called()

    async def test_keeps_existing_file_when_download_fails(self):
        with _patch_upgrade_mocks(
            download_track_slskd=AsyncMock(return_value=False)
        ) as mocks:
            result = await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path="/music/Test Track.mp3",
            )

        assert result is None
        mocks["os.remove"].assert_not_called()

    async def test_does_not_remove_lossless_existing_file(self):
        with _patch_upgrade_mocks() as mocks:
            result = await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path="/music/Test Track.flac",
            )

        assert result == "/music/Test Track.flac"
        mocks["os.remove"].assert_not_called()

    async def test_returns_path_when_removing_existing_file_fails(self):
        with _patch_upgrade_mocks(
            **{"os.remove": MagicMock(side_effect=OSError("busy"))}
        ) as mocks:
            result = await upgrade_track(
                artist_name="Test Artist",
                track_name="Test Track",
                album_name="Test Album",
                duration=300,
                existing_path="/music/Test Track.mp3",
            )

        assert result == "/music/Test Track.flac"
        mocks["os.remove"].assert_called_once_with("/music/Test Track.mp3")


def _make_upgrade_session(**overrides) -> UpgradeSession:
    defaults = {
        "path": "Test Artist/Test Album/Test Track.mp3",
        "artist_name": "Test Artist",
        "track_name": "Test Track",
        "album_name": "Test Album",
        "status": UpgradeSessionStatus.pending,
    }
    defaults.update(overrides)
    return UpgradeSession(**defaults)


@contextmanager
def _patch_upgrade_task_mocks(
    *,
    upgrade_session: UpgradeSession | None = None,
    upgrade_result: str | None = "/downloads/Test Artist/Test Album/Test Track.flac",
    upgrade_error: Exception | None = None,
    snapshot_result: tuple[str | None, list[PlaylistEntrySnapshot], list[str]] = (
        "old-track-id",
        [],
        [],
    ),
    snapshot_error: Exception | None = None,
    restore_result: tuple[int, list[str]] = (0, []),
    restore_error: Exception | None = None,
):
    engine = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)

    if upgrade_session is not None:
        create_upgrade_session(session, upgrade_session)

    @contextmanager
    def _isolated_session():
        yield session

    provider = MagicMock()
    provider.rescan_library = AsyncMock()
    provider.wait_for_rescan = AsyncMock()
    upgrade = AsyncMock(return_value=upgrade_result, side_effect=upgrade_error)
    snapshot = AsyncMock(return_value=snapshot_result, side_effect=snapshot_error)
    restore = AsyncMock(return_value=restore_result, side_effect=restore_error)
    sweep = MagicMock()

    patches = [
        patch("lib.download.get_isolated_session", _isolated_session),
        patch("lib.download.upgrade_track", upgrade),
        patch("lib.download.snapshot_playlists", snapshot),
        patch("lib.download.restore_playlists", restore),
        patch("lib.download.trigger_library_sweep", sweep),
    ]

    for patcher in patches:
        patcher.start()

    try:
        yield session, upgrade, provider, sweep, snapshot, restore
    finally:
        patch.stopall()
        session.close()
        engine.dispose()


class TestFormatPlaylistError:
    def test_returns_message_unchanged_when_short(self):
        result = _format_playlist_error(["Daily Mix", "Discover Weekly"])

        assert result == "Could not restore to: Daily Mix, Discover Weekly"

    def test_truncates_with_ellipsis_when_over_limit(self):
        failed_playlists = [f"Playlist {index} " + "x" * 200 for index in range(10)]

        result = _format_playlist_error(failed_playlists)

        assert len(result) == 1024
        assert result.endswith("…")
        assert result.startswith("Could not restore to: Playlist 0 ")


class TestUpgradeTrackTask:
    async def test_waits_for_previous_upgrade_to_restore_playlists(self, monkeypatch):
        monkeypatch.setattr("lib.download._upgrade_lock", asyncio.Lock())
        first = _make_upgrade_session(track_name="First", path="First.mp3")
        second = _make_upgrade_session(track_name="Second", path="Second.mp3")
        events = []
        waiting_statuses = []

        with _patch_upgrade_task_mocks(upgrade_session=first) as (
            session,
            _upgrade,
            provider,
            _sweep,
            snapshot,
            restore,
        ):
            create_upgrade_session(session, second)

            async def record_snapshot(_provider, *, track_name, **_kwargs):
                events.append(("snapshot", track_name))

                return snapshot.return_value

            async def record_restore(_provider, _snapshots, *, track_name, **_kwargs):
                await asyncio.sleep(0)
                if track_name == "First":
                    session.refresh(second)
                    waiting_statuses.append(second.status)

                events.append(("restored", track_name))

                return restore.return_value

            snapshot.side_effect = record_snapshot
            restore.side_effect = record_restore

            await asyncio.gather(
                upgrade_track_task(
                    provider=provider,
                    upgrade_session_id=first.id,
                    existing_path=first.path,
                    duration=300,
                ),
                upgrade_track_task(
                    provider=provider,
                    upgrade_session_id=second.id,
                    existing_path=second.path,
                    duration=300,
                ),
            )

        assert events == [
            ("snapshot", "First"),
            ("restored", "First"),
            ("snapshot", "Second"),
            ("restored", "Second"),
        ]
        assert waiting_statuses == [UpgradeSessionStatus.pending]

    async def test_marks_completed_on_success(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(upgrade_session=upgrade_session) as (
            session,
            upgrade,
            provider,
            sweep,
            snapshot,
            restore,
        ):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.finished_at is not None
        assert result.error_message is None
        assert result.restored_playlists == 0
        upgrade.assert_awaited_once_with(
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
        )
        provider.rescan_library.assert_not_awaited()
        provider.wait_for_rescan.assert_awaited_once()
        snapshot.assert_awaited_once_with(
            provider,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            path="Test Artist/Test Album/Test Track.mp3",
        )
        restore.assert_awaited_once_with(
            provider,
            [],
            old_track_id="old-track-id",
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            path="Test Artist/Test Album/Test Track.flac",
        )
        sweep.assert_called_once_with(force=True)

    async def test_completes_when_new_path_cannot_be_made_relative(self):
        upgrade_session = _make_upgrade_session()

        with (
            _patch_upgrade_task_mocks(upgrade_session=upgrade_session) as (
                session,
                _upgrade,
                provider,
                _sweep,
                _snapshot,
                restore,
            ),
            patch("lib.download.get_library_directory", side_effect=OSError("gone")),
        ):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.error_message is None
        restore.assert_awaited_once_with(
            provider,
            [],
            old_track_id="old-track-id",
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            path="",
        )

    async def test_marks_failed_when_no_lossless_match(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session, upgrade_result=None
        ) as (session, upgrade, provider, sweep, snapshot, restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.failed
        assert result.finished_at is not None
        assert result.error_message == (
            "No lossless match found on Soulseek; original file kept"
        )
        upgrade.assert_awaited_once()
        snapshot.assert_awaited_once()
        provider.rescan_library.assert_not_awaited()
        provider.wait_for_rescan.assert_not_awaited()
        restore.assert_not_awaited()
        sweep.assert_not_called()

    async def test_marks_failed_on_exception(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            upgrade_error=RuntimeError("boom"),
        ) as (session, upgrade, provider, sweep, snapshot, restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.failed
        assert result.finished_at is not None
        assert result.error_message is not None
        assert "boom" in result.error_message
        upgrade.assert_awaited_once()
        snapshot.assert_awaited_once()
        provider.rescan_library.assert_not_awaited()
        provider.wait_for_rescan.assert_not_awaited()
        restore.assert_not_awaited()
        sweep.assert_not_called()

    @pytest.mark.parametrize(
        "message",
        [
            "Lossless download finished but the FLAC file could not be located; original file kept",
            "Downloaded FLAC could not be tagged and was removed; original file kept",
        ],
    )
    async def test_marks_failed_with_clean_message_on_lossless_upgrade_error(
        self, message
    ):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            upgrade_error=LosslessUpgradeError(message),
        ) as (session, upgrade, provider, sweep, snapshot, restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.failed
        assert result.finished_at is not None
        assert result.error_message == message
        upgrade.assert_awaited_once()
        snapshot.assert_awaited_once()
        provider.rescan_library.assert_not_awaited()
        provider.wait_for_rescan.assert_not_awaited()
        restore.assert_not_awaited()
        sweep.assert_not_called()

    async def test_snapshots_before_upgrade_and_restores_after_rescan(self):
        upgrade_session = _make_upgrade_session()
        snapshot_entry = PlaylistEntrySnapshot(
            playlist_id="pl-1",
            playlist_name="Daily Mix",
            owner_id="user-1",
            index=1,
        )
        order: list[str] = []

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            snapshot_result=("old-track-id", [snapshot_entry], []),
            restore_result=(1, []),
        ) as (session, upgrade, provider, sweep, snapshot, restore):
            snapshot.side_effect = lambda *args, **kwargs: (
                order.append("snapshot") or ("old-track-id", [snapshot_entry], [])
            )
            upgrade.side_effect = lambda *args, **kwargs: (
                order.append("upgrade")
                or "/downloads/Test Artist/Test Album/Test Track.flac"
            )
            provider.wait_for_rescan.side_effect = lambda *args, **kwargs: order.append(
                "wait_for_rescan"
            )
            restore.side_effect = lambda *args, **kwargs: (
                order.append("restore") or (1, [])
            )
            sweep.side_effect = lambda *args, **kwargs: order.append("sweep")

            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.restored_playlists == 1
        assert result.error_message is None
        assert order == [
            "snapshot",
            "upgrade",
            "wait_for_rescan",
            "restore",
            "sweep",
        ]
        restore.assert_awaited_once_with(
            provider,
            [snapshot_entry],
            old_track_id="old-track-id",
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            path="Test Artist/Test Album/Test Track.flac",
        )

    async def test_records_playlist_failure_in_error_message_without_failing_session(
        self,
    ):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            restore_result=(1, ["Daily Mix", "Discover Weekly"]),
        ) as (session, _upgrade, provider, sweep, _snapshot, _restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.restored_playlists == 1
        assert result.error_message == (
            "Could not restore to: Daily Mix, Discover Weekly"
        )
        sweep.assert_called_once_with(force=True)

    async def test_restore_exception_does_not_fail_session(self):
        upgrade_session = _make_upgrade_session()
        snapshots = [
            PlaylistEntrySnapshot(
                playlist_id="pl-1",
                playlist_name="Daily Mix",
                owner_id="user-1",
                index=0,
            ),
            PlaylistEntrySnapshot(
                playlist_id="pl-2",
                playlist_name="Discover Weekly",
                owner_id="user-1",
                index=1,
            ),
        ]

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            snapshot_result=("old-track-id", snapshots, []),
            restore_error=RuntimeError("restore boom"),
        ) as (session, _upgrade, provider, sweep, _snapshot, _restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.restored_playlists == 0
        assert result.error_message == (
            "Could not restore to: Daily Mix, Discover Weekly"
        )
        sweep.assert_called_once_with(force=True)

    async def test_snapshot_exception_does_not_block_upgrade(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            snapshot_error=RuntimeError("snapshot boom"),
        ) as (session, upgrade, provider, sweep, _snapshot, restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.error_message == (
            "Playlist snapshot failed; playlists were not updated"
        )
        assert result.restored_playlists == 0
        upgrade.assert_awaited_once()
        restore.assert_awaited_once_with(
            provider,
            [],
            old_track_id="",
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            duration=300,
            path="Test Artist/Test Album/Test Track.flac",
        )
        sweep.assert_called_once_with(force=True)

    async def test_snapshot_exception_does_not_override_failed_upgrade_message(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            upgrade_result=None,
            snapshot_error=RuntimeError("snapshot boom"),
        ) as (session, _upgrade, provider, _sweep, _snapshot, restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.failed
        assert result.error_message == (
            "No lossless match found on Soulseek; original file kept"
        )
        restore.assert_not_awaited()

    async def test_rescan_error_still_restores_sweeps_and_completes(self):
        upgrade_session = _make_upgrade_session()
        snapshot_entry = PlaylistEntrySnapshot(
            playlist_id="pl-1",
            playlist_name="Daily Mix",
            owner_id="user-1",
            index=1,
        )

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            snapshot_result=("old-track-id", [snapshot_entry], []),
            restore_result=(0, ["Daily Mix"]),
        ) as (session, _upgrade, provider, sweep, _snapshot, restore):
            provider.wait_for_rescan.side_effect = RuntimeError("rescan boom")
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.finished_at is not None
        assert result.restored_playlists == 0
        assert result.error_message is not None
        assert "rescan boom" in result.error_message
        assert "Daily Mix" in result.error_message
        restore.assert_awaited_once()
        sweep.assert_called_once_with(force=True)

    async def test_rescan_error_message_respects_max_length(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            restore_result=(0, ["Daily Mix"]),
        ) as (session, _upgrade, provider, sweep, _snapshot, _restore):
            provider.wait_for_rescan.side_effect = RuntimeError("x" * 3000)
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.error_message is not None
        assert len(result.error_message) == MAX_ERROR_MESSAGE_LENGTH
        assert "Daily Mix" in result.error_message
        sweep.assert_called_once_with(force=True)

    async def test_snapshot_failed_playlists_reported_in_error_message(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            snapshot_result=("old-track-id", [], ["Broken"]),
        ) as (session, _upgrade, provider, _sweep, _snapshot, _restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.error_message == "Could not restore to: Broken"

    async def test_old_track_missing_reported_in_error_message(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(
            upgrade_session=upgrade_session,
            snapshot_result=(None, [], []),
        ) as (session, _upgrade, provider, _sweep, _snapshot, _restore):
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.completed
        assert result.error_message == (
            "Could not identify the track on the music server; playlists were not updated"
        )

    async def test_rolls_back_session_before_final_update_after_db_error(self):
        upgrade_session = _make_upgrade_session()

        with _patch_upgrade_task_mocks(upgrade_session=upgrade_session) as (
            session,
            upgrade,
            provider,
            _sweep,
            _snapshot,
            _restore,
        ):

            async def poison_db(*args, **kwargs):
                session.add(
                    UpgradeSession(
                        id=upgrade_session.id,
                        path="Other/Path.mp3",
                        artist_name="Other",
                        track_name="Other",
                        album_name="",
                        status=UpgradeSessionStatus.pending,
                    )
                )
                with pytest.raises(IntegrityError):
                    session.commit()
                raise RuntimeError("db error inside task")

            upgrade.side_effect = poison_db
            await upgrade_track_task(
                provider=provider,
                upgrade_session_id=upgrade_session.id,
                existing_path="/downloads/Test Artist/Test Album/Test Track.mp3",
                duration=300,
            )
            session.expire_all()
            result = get_upgrade_session_by_id(session, upgrade_session.id)

        assert result is not None
        assert result.status == UpgradeSessionStatus.failed
        assert result.finished_at is not None
        assert result.error_message is not None
        assert "db error inside task" in result.error_message
