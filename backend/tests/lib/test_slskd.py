from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from lib import slskd as slskd_module
from lib.models.slskd import (
    SlskdDownloadFile,
    SlskdSearchFile,
    SlskdSearchResult,
    SlskdTrackCandidate,
)
from lib.slskd import (
    HEALTH_CHECK_TIMEOUT,
    _cleanup_empty_dirs,
    _delete_downloaded_file,
    _get_ranked_candidates,
    _rename_slskd_download,
    download_track_slskd,
    is_slskd_reachable,
)


def _make_search_file(
    filename="/music/Artist/Album/Track.flac",
    size=10000000,
    is_locked=False,
    length=210,
    sample_rate=44100,
    bit_depth=16,
) -> SlskdSearchFile:
    return SlskdSearchFile(
        filename=filename,
        size=size,
        is_locked=is_locked,
        length=length,
        sample_rate=sample_rate,
        bit_depth=bit_depth,
    )


def _make_search_result(
    username="user1",
    files=None,
    has_free_upload_slot=True,
    locked_file_count=0,
    queue_length=0,
    token=1,
    upload_speed=1000000,
) -> SlskdSearchResult:
    return SlskdSearchResult(
        username=username,
        files=files or [],
        has_free_upload_slot=has_free_upload_slot,
        locked_file_count=locked_file_count,
        queue_length=queue_length,
        token=token,
        upload_speed=upload_speed,
    )


class TestGetRankedCandidates:
    def test_sorted_by_bit_depth_then_sample_rate(self):
        entries = [
            _make_search_result(
                files=[_make_search_file(bit_depth=16, sample_rate=44100)]
            ),
            _make_search_result(
                files=[_make_search_file(bit_depth=24, sample_rate=44100)]
            ),
            _make_search_result(
                files=[_make_search_file(bit_depth=24, sample_rate=96000)]
            ),
            _make_search_result(
                files=[_make_search_file(bit_depth=16, sample_rate=192000)]
            ),
        ]
        candidates = _get_ranked_candidates(
            entries=entries,
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert [
            (candidate.file.bit_depth, candidate.file.sample_rate)
            for candidate in candidates
        ] == [
            (24, 96000),
            (24, 44100),
            (16, 192000),
            (16, 44100),
        ]

    def test_returns_candidate_objects(self):
        entries = [_make_search_result()]
        candidates = _get_ranked_candidates(
            entries=entries,
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert all(
            isinstance(candidate, SlskdTrackCandidate) for candidate in candidates
        )

    def test_skips_entries_without_free_upload_slot(self):
        entries = [
            _make_search_result(has_free_upload_slot=False),
            _make_search_result(username="user2", files=[_make_search_file()]),
        ]
        candidates = _get_ranked_candidates(
            entries=entries,
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert len(candidates) == 1
        assert candidates[0].username == "user2"

    def test_skips_locked_files(self):
        entry = _make_search_result(
            files=[
                _make_search_file(is_locked=True),
                _make_search_file(),
            ]
        )

        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert len(candidates) == 1
        assert candidates[0].file.is_locked is False

    def test_skips_non_music_files(self):
        entry = _make_search_result(
            files=[
                _make_search_file(filename="/music/Artist/Album/Cover.jpg"),
                _make_search_file(),
            ]
        )
        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert len(candidates) == 1
        assert candidates[0].file.filename.endswith(".flac")

    def test_lossless_only_skips_non_lossless_files(self):
        entry = _make_search_result(
            files=[
                _make_search_file(filename="/music/Artist/Album/Track.mp3"),
                _make_search_file(),
            ]
        )

        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=0,
            lossless_only=True,
        )

        assert len(candidates) == 1
        assert candidates[0].file.filename.endswith(".flac")

    def test_without_lossless_only_keeps_non_lossless_files(self):
        entry = _make_search_result(
            files=[
                _make_search_file(filename="/music/Artist/Album/Track.mp3"),
                _make_search_file(),
            ]
        )
        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=0,
            lossless_only=False,
        )

        assert len(candidates) == 2

    def test_skips_files_that_do_not_match_artist_or_track(self):
        entry = _make_search_result(
            files=[
                _make_search_file(filename="/music/Other/Album/OtherName.flac"),
                _make_search_file(),
            ]
        )

        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert len(candidates) == 1
        assert candidates[0].file.filename.endswith("Track.flac")

    def test_lossless_only_accepts_artist_alias(self):
        entry = _make_search_result(
            files=[
                _make_search_file(
                    filename="Music\\The Weeknd\\After Hours\\03 - Blinding Lights.flac"
                )
            ]
        )

        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Abel Tesfaye",
            track_name="Blinding Lights",
            duration=0,
            lossless_only=True,
            artist_alias="The Weeknd",
        )

        assert len(candidates) == 1

    def test_lossless_only_passes_album_name_to_matching(self):
        entry = _make_search_result(
            files=[
                _make_search_file(
                    filename="Music\\Artist\\Album\\Artist - Album - 03 - Title.flac"
                )
            ]
        )

        matching = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Title",
            duration=0,
            lossless_only=True,
            album_name="Album",
        )
        mismatched = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Title",
            duration=0,
            lossless_only=True,
            album_name="Wrong Album",
        )

        assert len(matching) == 1
        assert mismatched == []

    def test_skips_files_with_duration_mismatch(self):
        entry = _make_search_result(
            files=[
                _make_search_file(length=210),
                _make_search_file(
                    filename="/music/Artist/Album/Other.flac", length=100
                ),
            ]
        )
        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=200,
        )

        assert len(candidates) == 1
        assert candidates[0].file.filename.endswith("Track.flac")

    def test_returns_empty_list_when_no_matches(self):
        candidates = _get_ranked_candidates(
            entries=[],
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )

        assert candidates == []

    def test_returns_empty_list_when_all_filtered_out(self):
        entry = _make_search_result(has_free_upload_slot=False)
        candidates = _get_ranked_candidates(
            entries=[entry],
            artist_name="Artist",
            track_name="Track",
            duration=0,
        )
        assert candidates == []


def _make_download_file(
    local_path: str,
    *,
    filename: str = "/music/Artist/Track.flac",
    size: int = 4,
) -> SlskdDownloadFile:
    return SlskdDownloadFile(
        id="1",
        username="user1",
        direction="Download",
        filename=filename,
        size=size,
        start_offset=0,
        state="Completed, Succeeded",
        state_description="",
        requested_at="",
        enqueued_at="",
        started_at="",
        ended_at="",
        bytes_transferred=4,
        average_speed=0.0,
        bytes_remaining=0,
        elapsed_time="",
        percent_complete=100,
        remaining_time="",
        local_path=local_path,
    )


class TestRenameSlskdDownload:
    async def test_lossless_only_moves_flac_when_mp3_exists_at_target(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        incoming_dir = tmp_path / "incoming"
        incoming_dir.mkdir()
        source = incoming_dir / "Track.flac"
        source.write_bytes(b"flac")

        target_dir = tmp_path / "Artist"
        target_dir.mkdir()
        mp3 = target_dir / "Track.mp3"
        mp3.write_bytes(b"mp3")

        result = await _rename_slskd_download(
            downloaded_file=_make_download_file(str(source)),
            artist_name="Artist",
            track_name="Track",
            album_name="",
            lossless_only=True,
        )

        assert result == str(target_dir / "Track.flac")
        assert (target_dir / "Track.flac").exists()
        assert mp3.exists()
        assert not source.exists()

    async def test_without_lossless_only_short_circuits_on_existing_mp3(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        incoming_dir = tmp_path / "incoming"
        incoming_dir.mkdir()
        source = incoming_dir / "Track.flac"
        source.write_bytes(b"flac")

        target_dir = tmp_path / "Artist"
        target_dir.mkdir()
        mp3 = target_dir / "Track.mp3"
        mp3.write_bytes(b"mp3")

        result = await _rename_slskd_download(
            downloaded_file=_make_download_file(str(source)),
            artist_name="Artist",
            track_name="Track",
            album_name="",
        )

        assert result == str(mp3)
        assert not (target_dir / "Track.flac").exists()
        assert source.exists()
        assert mp3.exists()

    async def test_lossless_only_refuses_to_overwrite_existing_flac(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        incoming_dir = tmp_path / "incoming"
        incoming_dir.mkdir()
        source = incoming_dir / "Track.flac"
        source.write_bytes(b"new!")

        target_dir = tmp_path / "Artist"
        target_dir.mkdir()
        existing = target_dir / "Track.flac"
        existing.write_bytes(b"old")

        result = await _rename_slskd_download(
            downloaded_file=_make_download_file(str(source)),
            artist_name="Artist",
            track_name="Track",
            album_name="",
            lossless_only=True,
        )

        assert result is None
        assert existing.read_bytes() == b"old"
        assert source.exists()

    async def test_fallback_does_not_move_wrong_extension_or_size(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        library_dir = tmp_path / "Artist" / "Album"
        library_dir.mkdir(parents=True)
        original = library_dir / "Song.mp3"
        original.write_bytes(b"mp3!")

        result = await _rename_slskd_download(
            downloaded_file=_make_download_file(
                str(tmp_path / "missing" / "Song.flac"),
                filename="Music\\Artist\\Album\\Song.flac",
                size=4,
            ),
            artist_name="Artist",
            track_name="Song",
            album_name="Album",
            lossless_only=True,
        )

        assert result is None
        assert original.read_bytes() == b"mp3!"

    async def test_fallback_does_not_move_other_library_copy_with_different_size(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        library_dir = tmp_path / "Other" / "Album"
        library_dir.mkdir(parents=True)
        other_copy = library_dir / "Song.flac"
        other_copy.write_bytes(b"other-library-copy")

        result = await _rename_slskd_download(
            downloaded_file=_make_download_file(
                str(tmp_path / "missing" / "Song.flac"),
                filename="Music\\Artist\\Album\\Song.flac",
                size=4,
            ),
            artist_name="Artist",
            track_name="Song",
            album_name="Album",
            lossless_only=True,
        )

        assert result is None
        assert other_copy.exists()

    async def test_delete_downloaded_file_does_not_delete_wrong_extension(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        library_dir = tmp_path / "Artist" / "Album"
        library_dir.mkdir(parents=True)
        original = library_dir / "Song.mp3"
        original.write_bytes(b"mp3!")

        _delete_downloaded_file(
            _make_download_file(
                str(tmp_path / "missing" / "Song.flac"),
                filename="Music\\Artist\\Album\\Song.flac",
                size=4,
            )
        )

        assert original.exists()

    async def test_download_returns_target_when_written_directly_with_empty_album(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        target = tmp_path / "Artist" / "Track.flac"
        target.parent.mkdir(parents=True)
        content = b"flac"

        def _on_queue():
            target.write_bytes(content)

        _mock_slskd_download(
            monkeypatch,
            filename="share\\Artist\\Track.flac",
            size=len(content),
            local_path=str(target),
            on_queue=_on_queue,
        )

        result = await download_track_slskd(
            artist_name="Artist",
            track_name="Track",
            album_name="",
            duration=355,
            lossless_only=True,
        )

        assert result == str(target)
        assert target.read_bytes() == content

    async def test_download_skips_preexisting_guessed_local_path(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        library_dir = tmp_path / "Queen"
        library_dir.mkdir()
        library_file = library_dir / "Bohemian Rhapsody.flac"
        old_content = b"old-library-flac!"
        library_file.write_bytes(old_content)
        new_content = b"new-download-flac"
        suffixed = library_dir / "Bohemian Rhapsody (1).flac"

        def _on_queue():
            suffixed.write_bytes(new_content)

        _mock_slskd_download(
            monkeypatch,
            filename="share\\Queen\\Bohemian Rhapsody.flac",
            size=len(new_content),
            local_path=str(library_file),
            on_queue=_on_queue,
        )

        result = await download_track_slskd(
            artist_name="Queen",
            track_name="Bohemian Rhapsody",
            album_name="A Night at the Opera",
            duration=355,
            lossless_only=True,
        )

        target = library_dir / "A Night at the Opera" / "Bohemian Rhapsody.flac"
        assert result == str(target)
        assert library_file.read_bytes() == old_content
        assert target.read_bytes() == new_content

    async def test_download_refusal_keeps_other_library_file(
        self, tmp_path: Path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))

        library_dir = tmp_path / "Queen"
        library_dir.mkdir()
        library_file = library_dir / "Bohemian Rhapsody.flac"
        old_content = b"old-library-flac!"
        library_file.write_bytes(old_content)
        target = library_dir / "A Night at the Opera" / "Bohemian Rhapsody.flac"
        target.parent.mkdir()
        target_content = b"different-target!"
        target.write_bytes(target_content)
        new_content = b"new-download-flac"
        suffixed = library_dir / "Bohemian Rhapsody (1).flac"

        def _on_queue():
            suffixed.write_bytes(new_content)

        _mock_slskd_download(
            monkeypatch,
            filename="share\\Queen\\Bohemian Rhapsody.flac",
            size=len(new_content),
            local_path=str(library_file),
            on_queue=_on_queue,
        )

        result = await download_track_slskd(
            artist_name="Queen",
            track_name="Bohemian Rhapsody",
            album_name="A Night at the Opera",
            duration=355,
            lossless_only=True,
        )

        assert result is None
        assert library_file.read_bytes() == old_content
        assert target.read_bytes() == target_content
        assert not suffixed.exists()


def _mock_slskd_download(
    monkeypatch,
    *,
    filename: str,
    size: int,
    local_path: str,
    on_queue,
) -> None:
    monkeypatch.setattr(
        slskd_module, "_search_slskd_track", AsyncMock(return_value="search-1")
    )
    monkeypatch.setattr(
        slskd_module, "_is_slskd_search_completed", AsyncMock(return_value=True)
    )
    search_result = SlskdSearchResult(
        username="peer",
        files=[
            SlskdSearchFile(
                filename=filename,
                size=size,
                is_locked=False,
                length=355,
            )
        ],
        has_free_upload_slot=True,
        locked_file_count=0,
        queue_length=0,
        token=1,
        upload_speed=1,
    )
    monkeypatch.setattr(
        slskd_module,
        "_get_slskd_search_results",
        AsyncMock(return_value=[search_result]),
    )

    async def _queue(*args, **kwargs):
        on_queue()
        return True

    monkeypatch.setattr(slskd_module, "_queue_download", AsyncMock(side_effect=_queue))
    monkeypatch.setattr(
        slskd_module, "_is_download_completed", AsyncMock(return_value=True)
    )
    downloaded_file = _make_download_file(local_path, filename=filename, size=size)
    monkeypatch.setattr(
        slskd_module,
        "_get_downloaded_file",
        AsyncMock(return_value=downloaded_file),
    )
    monkeypatch.setattr(slskd_module, "_delete_slskd_search", AsyncMock())
    monkeypatch.setattr(slskd_module, "_delete_slskd_download", AsyncMock())
    monkeypatch.setattr(slskd_module, "set_media_permissions", lambda path: None)


class TestCleanupEmptyDirs:
    def test_removes_empty_directories_between_src_and_dest(self, tmp_path: Path):
        src = tmp_path / "a" / "b" / "c"
        src.mkdir(parents=True)

        _cleanup_empty_dirs(src=src, dest=tmp_path)

        assert not src.exists()
        assert not (tmp_path / "a").exists()
        assert tmp_path.exists()

    def test_stops_at_non_empty_directory(self, tmp_path: Path):
        src = tmp_path / "a" / "b"
        src.mkdir(parents=True)

        keep = tmp_path / "a" / "keep.txt"
        keep.write_text("x")

        _cleanup_empty_dirs(src=src, dest=tmp_path)

        assert not src.exists()
        assert (tmp_path / "a").exists()
        assert keep.read_text() == "x"

    def test_stops_at_dest_directory(self, tmp_path: Path):
        src = tmp_path / "a" / "b"
        src.mkdir(parents=True)

        _cleanup_empty_dirs(src=src, dest=tmp_path / "a")

        assert (tmp_path / "a").exists()
        assert not (tmp_path / "a" / "b").exists()

    def test_src_equals_dest_is_noop(self, tmp_path: Path):
        target = tmp_path / "dir"
        target.mkdir()

        _cleanup_empty_dirs(src=target, dest=target)

        assert target.exists()


class TestIsSlskdReachable:
    async def test_returns_true_when_health_succeeds(self, monkeypatch):
        mock_slskd = AsyncMock(return_value=None)
        monkeypatch.setattr(slskd_module, "_slskd", mock_slskd)

        assert await is_slskd_reachable() is True
        mock_slskd.assert_awaited_once_with("/health", timeout=HEALTH_CHECK_TIMEOUT)

    async def test_returns_false_on_connect_error(self, monkeypatch):
        monkeypatch.setattr(
            slskd_module,
            "_slskd",
            AsyncMock(side_effect=httpx.ConnectError("boom")),
        )

        assert await is_slskd_reachable() is False

    async def test_returns_false_on_timeout(self, monkeypatch):
        mock_slskd = AsyncMock(side_effect=httpx.ReadTimeout("boom"))
        monkeypatch.setattr(slskd_module, "_slskd", mock_slskd)

        assert await is_slskd_reachable() is False
        mock_slskd.assert_awaited_once_with("/health", timeout=HEALTH_CHECK_TIMEOUT)
