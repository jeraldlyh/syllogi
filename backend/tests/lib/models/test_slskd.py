import pytest

from lib.models.slskd import (
    SlskdDownloadDirectory,
    SlskdDownloadFile,
    SlskdDownloadResult,
    SlskdSearchFile,
    SlskdSearchStatus,
    SlskdTrackCandidate,
)


def _make_search_status(**overrides) -> SlskdSearchStatus:
    defaults = {
        "id": "s-1",
        "search_text": "query",
        "state": "Complete",
        "token": 0,
        "file_count": 10,
        "locked_file_count": 3,
        "response_count": 5,
        "is_complete": True,
        "started_at": "2024-01-01",
        "ended_at": None,
    }
    defaults.update(overrides)
    return SlskdSearchStatus(**defaults)


def _make_search_file(**overrides) -> SlskdSearchFile:
    defaults = {
        "filename": "song.flac",
        "size": 1000,
        "is_locked": False,
        "length": None,
        "sample_rate": None,
        "bit_depth": None,
    }
    defaults.update(overrides)
    return SlskdSearchFile(**defaults)


def _make_download_file(**overrides) -> SlskdDownloadFile:
    defaults = {
        "id": "d-1",
        "username": "user1",
        "direction": "download",
        "filename": "song.flac",
        "size": 1000,
        "start_offset": 0,
        "state": "Completed, Succeeded",
        "state_description": "",
        "requested_at": "",
        "enqueued_at": "",
        "started_at": "",
        "ended_at": "",
        "bytes_transferred": 1000,
        "average_speed": 0,
        "bytes_remaining": 0,
        "elapsed_time": "",
        "percent_complete": 100,
        "remaining_time": "",
        "local_path": "",
    }
    defaults.update(overrides)
    return SlskdDownloadFile(**defaults)


class TestSlskdSearchStatus:
    def test_has_available_files_true(self):
        status = _make_search_status()

        assert status.has_available_files() is True

    def test_has_available_files_false_all_locked(self):
        status = _make_search_status(locked_file_count=10)

        assert status.has_available_files() is False

    def test_has_available_files_false_no_files(self):
        status = _make_search_status(
            file_count=0, locked_file_count=0, response_count=0
        )

        assert status.has_available_files() is False

    def test_to_dict(self):
        status = _make_search_status(token=42, ended_at="2024-01-02")
        data = status.to_dict()

        assert data["id"] == "s-1"
        assert data["file_count"] == 10
        assert data["ended_at"] == "2024-01-02"


class TestSlskdSearchFile:
    def test_is_music_file_flac(self):
        file = _make_search_file(filename="song.flac")

        assert file.is_music_file() is True

    def test_is_music_file_mp3(self):
        file = _make_search_file(filename="song.mp3")

        assert file.is_music_file() is True

    def test_is_music_file_opus(self):
        file = _make_search_file(filename="song.opus")

        assert file.is_music_file() is True

    def test_is_music_file_txt(self):
        file = _make_search_file(filename="readme.txt")

        assert file.is_music_file() is False

    def test_is_lossless_true(self):
        file = _make_search_file(filename="song.FLAC")

        assert file.is_lossless() is True

    def test_is_lossless_false(self):
        file = _make_search_file(filename="song.mp3")

        assert file.is_lossless() is False

    def test_is_available_true(self):
        file = _make_search_file(filename="song.flac")

        assert file.is_available() is True

    def test_is_available_false_locked(self):
        file = _make_search_file(is_locked=True)

        assert file.is_available() is False

    def test_is_available_false_not_music(self):
        file = _make_search_file(filename="readme.txt")

        assert file.is_available() is False

    def test_is_matching_track_name_in_filename(self):
        file = _make_search_file(filename="artist - hello world.flac", length=200)
        assert (
            file.is_matching(
                artist_name="Some Artist", track_name="hello world", duration=200
            )
            is True
        )

    def test_is_matching_artist_name_in_filename(self):
        file = _make_search_file(filename="john doe - song.flac", length=200)

        assert (
            file.is_matching(artist_name="john doe", track_name="other", duration=200)
            is True
        )

    def test_is_matching_duration_mismatch(self):
        file = _make_search_file(filename="hello world.flac", length=300)

        assert (
            file.is_matching(
                artist_name="artist", track_name="hello world", duration=200
            )
            is False
        )

    def test_is_matching_no_duration_check_when_zero(self):
        file = _make_search_file(filename="hello world.flac", length=300)

        assert (
            file.is_matching(artist_name="artist", track_name="hello world", duration=0)
            is True
        )

    def test_lossless_only_rejects_wrong_track_in_same_album_path(self):
        file = _make_search_file(
            filename="Music\\The Weeknd\\After Hours\\03 - Hardest To Love.flac",
            length=200,
        )

        assert (
            file.is_matching(
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                duration=200,
                lossless_only=True,
            )
            is False
        )
        assert (
            file.is_matching(
                artist_name="The Weeknd",
                track_name="After Hours",
                duration=200,
                lossless_only=True,
            )
            is False
        )

    @pytest.mark.parametrize(
        ("filename", "artist_name", "track_name"),
        [
            ("Music\\Artist\\Album\\03 - Title.flac", "Artist", "Title"),
            ("Music\\Artist\\Album\\03. Title.flac", "Artist", "Title"),
            ("Music\\Artist\\Album\\1-03 Title.flac", "Artist", "Title"),
            ("Music\\Artist\\Artist - Title.flac", "Artist", "Title"),
            (
                "Music\\Artist\\Album\\Artist - Album - 03 - Title.flac",
                "Artist",
                "Title",
            ),
            ("Music\\Artist\\Title (feat. X).flac", "Artist", "Title"),
            (
                "Music\\Artist\\Album\\Artist - Part One - Part Two.flac",
                "Artist",
                "Part One - Part Two",
            ),
            ("Music\\Artist\\Album\\03 - 99 Problems.flac", "Artist", "99 Problems"),
            ("Music\\아이유\\Album\\03 - 밤편지.flac", "아이유", "밤편지"),
            (
                "Music\\The Weeknd\\Album\\03 Blinding Lights.flac",
                "The Weeknd",
                "Blinding Lights",
            ),
            (
                "Music\\The Weeknd\\Album\\The Weeknd - 03 Blinding Lights.flac",
                "The Weeknd",
                "Blinding Lights",
            ),
            (
                "Music\\The Weeknd\\Album\\03_Blinding_Lights.flac",
                "The Weeknd",
                "Blinding Lights",
            ),
            (
                "Music\\YOASOBI\\Album\\01 夜に駆ける.flac",
                "YOASOBI",
                "夜に駆ける",
            ),
            (
                "Music\\Artist\\Album\\03 - Song.flac",
                "Artist",
                "Song (feat. X)",
            ),
            (
                "Music\\Artist\\Album\\Song (ft. X).flac",
                "Artist",
                "Song (feat. X)",
            ),
            (
                "Music\\Artist\\Album\\Song feat. X.flac",
                "Artist",
                "Song",
            ),
            (
                "Music\\Artist\\Album\\03 - Six Ft Under.flac",
                "Artist",
                "Six Ft Under",
            ),
            (
                "Music\\Artist\\Artist - 10 Ft. Tall.flac",
                "Artist",
                "10 Ft. Tall",
            ),
            (
                "Music\\Artist\\Album\\01 - Artist - Title.flac",
                "Artist",
                "Title",
            ),
            (
                "Music\\Artist\\Album\\01. Artist - Title.flac",
                "Artist",
                "Title",
            ),
            (
                "Music\\Artist\\Album\\01 Artist - Title.flac",
                "Artist",
                "Title",
            ),
        ],
    )
    def test_lossless_only_accepts_common_basename_layouts(
        self, filename, artist_name, track_name
    ):
        file = _make_search_file(filename=filename, length=200)

        assert (
            file.is_matching(
                artist_name=artist_name,
                track_name=track_name,
                duration=200,
                lossless_only=True,
            )
            is True
        )

    @pytest.mark.parametrize(
        ("filename", "track_name"),
        [
            ("Music\\Artist\\Mr. Brightside.flac", "Mr"),
            ("Music\\Artist\\Hello Goodbye.flac", "Hello"),
            ("Music\\Artist\\Song (Live).flac", "Song"),
            ("Music\\Artist\\Six Ft Deep.flac", "Six Ft Under"),
            ("Music\\Artist\\10 Ft. Deep.flac", "10 Ft. Tall"),
            ("Music\\Artist\\A Feat of Will.flac", "A Feat of Strength"),
            ("Music\\Artist\\A Feat of Strength.flac", "A"),
        ],
    )
    def test_lossless_only_rejects_plain_substring_title_matches(
        self, filename, track_name
    ):
        file = _make_search_file(filename=filename, length=200)

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name=track_name,
                duration=200,
                lossless_only=True,
            )
            is False
        )

    @pytest.mark.parametrize(
        ("filename", "track_name", "duration", "length"),
        [
            ("Music\\Artist\\Artist - Song - Live.flac", "Live", 200, 200),
            ("Music\\Artist\\Artist - Time - Reprise.flac", "Reprise", 200, 200),
            ("Music\\Artist\\99 Problems.flac", "Problems", 0, 200),
            ("Music\\Artist\\99 Problems.flac", "Problems", 200, None),
        ],
    )
    def test_lossless_only_rejects_unrecognized_prefix_and_unknown_track_number(
        self, filename, track_name, duration, length
    ):
        file = _make_search_file(filename=filename, length=length)

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name=track_name,
                duration=duration,
                lossless_only=True,
            )
            is False
        )

    def test_lossless_only_accepts_two_digit_track_number_when_durations_known(self):
        file = _make_search_file(filename="Music\\Artist\\99 Problems.flac", length=200)

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name="Problems",
                duration=200,
                lossless_only=True,
            )
            is True
        )

    def test_lossless_only_uses_album_name_to_recognize_album_segment(self):
        file = _make_search_file(
            filename="Music\\Artist\\Album\\Artist - Album - 03 - Title.flac",
            length=200,
        )

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name="Title",
                duration=200,
                lossless_only=True,
                album_name="Album",
            )
            is True
        )
        assert (
            file.is_matching(
                artist_name="Artist",
                track_name="Title",
                duration=200,
                lossless_only=True,
                album_name="Wrong Album",
            )
            is False
        )

    def test_lossless_only_accepts_album_suffix_before_track_number(self):
        file = _make_search_file(
            filename=(
                "Music\\Artist\\Album\\Artist - Album (Deluxe) - 03 - Title.flac"
            ),
            length=200,
        )

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name="Title",
                duration=200,
                lossless_only=True,
                album_name="Album",
            )
            is True
        )

    @pytest.mark.parametrize(
        ("filename", "track_name", "album_name", "expected"),
        [
            (
                "Music\\Artist\\Album\\Artist - Album (Deluxe) - 03 - Title.flac",
                "Title",
                "Album",
                True,
            ),
            (
                "Music\\Artist\\Album\\Artist - Album [2011 Remaster] - 03 - Title.flac",
                "Title",
                "Album",
                True,
            ),
            (
                "Music\\Artist\\Album\\Artist - Album (Deluxe Edition) - Title.flac",
                "Title",
                "Album",
                True,
            ),
            (
                "Music\\Artist\\Album\\Artist - Album (Live) - 03 - Title.flac",
                "Title",
                "Album (Live)",
                True,
            ),
            (
                "Music\\Artist\\Artist - Time Flies - Reprise.flac",
                "Reprise",
                "Time",
                False,
            ),
            (
                "Music\\Artist\\Artist - 25 Years - Live.flac",
                "Live",
                "25",
                False,
            ),
            (
                "Music\\Artist\\Album\\Artist - Album (Live) - 03 - Title.flac",
                "Title",
                "Album",
                False,
            ),
        ],
    )
    def test_lossless_only_matches_album_exactly_or_with_edition_suffix(
        self, filename, track_name, album_name, expected
    ):
        file = _make_search_file(filename=filename, length=200)

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name=track_name,
                duration=200,
                lossless_only=True,
                album_name=album_name,
            )
            is expected
        )

    def test_lossless_only_still_rejects_unknown_segment_before_suffix_title(self):
        for filename, track_name in (
            ("Music\\Artist\\Artist - Song - Live.flac", "Live"),
            ("Music\\Artist\\Artist - Time - Reprise.flac", "Reprise"),
        ):
            file = _make_search_file(filename=filename, length=200)

            assert (
                file.is_matching(
                    artist_name="Artist",
                    track_name=track_name,
                    duration=200,
                    lossless_only=True,
                    album_name="Album",
                )
                is False
            )

    def test_lossless_only_accepts_artist_alias(self):
        file = _make_search_file(
            filename="Music\\The Weeknd\\After Hours\\03 - Blinding Lights.flac",
            length=200,
        )

        assert (
            file.is_matching(
                artist_name="Abel Tesfaye",
                track_name="Blinding Lights",
                duration=200,
                lossless_only=True,
            )
            is False
        )
        assert (
            file.is_matching(
                artist_name="Abel Tesfaye",
                track_name="Blinding Lights",
                duration=200,
                lossless_only=True,
                artist_alias="The Weeknd",
            )
            is True
        )

    def test_lossless_only_still_checks_duration(self):
        file = _make_search_file(
            filename="Music\\Artist\\Album\\03 - Title.flac", length=300
        )

        assert (
            file.is_matching(
                artist_name="Artist",
                track_name="Title",
                duration=200,
                lossless_only=True,
            )
            is False
        )
        assert (
            file.is_matching(
                artist_name="Artist",
                track_name="Title",
                duration=295,
                lossless_only=True,
            )
            is True
        )

    @pytest.mark.parametrize(
        ("filename", "artist_name", "track_name"),
        [
            ("Music\\Unrelated Performer\\America.flac", "America", "America"),
            ("Music\\Air Supply\\Best\\01 - Lost.flac", "Air", "Lost"),
        ],
    )
    def test_lossless_only_rejects_artist_substring_of_component(
        self, filename, artist_name, track_name
    ):
        file = _make_search_file(filename=filename, length=200)

        assert (
            file.is_matching(
                artist_name=artist_name,
                track_name=track_name,
                duration=200,
                lossless_only=True,
            )
            is False
        )

    @pytest.mark.parametrize(
        ("filename", "artist_name", "track_name"),
        [
            ("Music\\America\\Hits\\01 - America.flac", "America", "America"),
            ("America - America.flac", "America", "America"),
            (
                "The Weeknd - After Hours (2020) [FLAC]\\03 - Blinding Lights.flac",
                "The Weeknd",
                "Blinding Lights",
            ),
            (
                "Music\\Simon & Garfunkel\\Greatest Hits\\01 - The Sound of Silence.flac",
                "Simon & Garfunkel",
                "The Sound of Silence",
            ),
            (
                "Music\\Simon & Garfunkel\\Greatest Hits\\01 - The Sound of Silence.flac",
                "Simon",
                "The Sound of Silence",
            ),
            (
                "Music\\The Weeknd (2020)\\After Hours [FLAC]\\03 - Blinding Lights.flac",
                "The Weeknd",
                "Blinding Lights",
            ),
            (
                "Music\\01. The Weeknd\\After Hours\\03 - Blinding Lights.flac",
                "The Weeknd",
                "Blinding Lights",
            ),
            ("Music\\Artist (feat. X)\\Album\\03 - Title.flac", "Artist", "Title"),
            ("Music\\A\\Album\\01 - Song.flac", "A feat. B", "Song"),
            ("Music\\A & B\\Album\\01 - Song.flac", "A", "Song"),
            ("Music\\A & B\\Album\\01 - Song.flac", "B", "Song"),
        ],
    )
    def test_lossless_only_accepts_artist_components(
        self, filename, artist_name, track_name
    ):
        file = _make_search_file(filename=filename, length=200)

        assert (
            file.is_matching(
                artist_name=artist_name,
                track_name=track_name,
                duration=200,
                lossless_only=True,
            )
            is True
        )

    @pytest.mark.parametrize(
        ("filename", "artist_name", "track_name"),
        [
            (
                "Music\\Simon\\Greatest Hits\\01 - The Sound of Silence.flac",
                "Simon & Garfunkel",
                "The Sound of Silence",
            ),
            (
                "Music\\AC\\Back in Black\\01 - Back in Black.flac",
                "AC/DC",
                "Back in Black",
            ),
            (
                "Music\\DC\\Back in Black\\01 - Back in Black.flac",
                "AC/DC",
                "Back in Black",
            ),
            (
                "Music\\Fire\\Earth\\01 - September.flac",
                "Earth, Wind & Fire",
                "September",
            ),
            (
                "Music\\Garfunkel & Oates\\Album\\01 - Song.flac",
                "Simon & Garfunkel",
                "Song",
            ),
        ],
    )
    def test_lossless_only_rejects_artist_credit_parts(
        self, filename, artist_name, track_name
    ):
        file = _make_search_file(filename=filename, length=200)

        assert (
            file.is_matching(
                artist_name=artist_name,
                track_name=track_name,
                duration=200,
                lossless_only=True,
            )
            is False
        )

    def test_non_lossless_matching_remains_permissive(self):
        file = _make_search_file(
            filename="Music\\The Weeknd\\After Hours\\03 - Hardest To Love.flac",
            length=200,
        )

        assert (
            file.is_matching(
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                duration=200,
            )
            is True
        )

    def test_to_dict(self):
        file = _make_search_file(
            filename="song.flac", length=200, sample_rate=44100, bit_depth=16
        )
        data = file.to_dict()

        assert data["filename"] == "song.flac"
        assert data["sample_rate"] == 44100

    def test_lt_by_bit_depth(self):
        file_a = _make_search_file(filename="a.flac", bit_depth=16)
        file_b = _make_search_file(filename="b.flac", bit_depth=24)

        assert file_a < file_b


class TestSlskdTrackCandidate:
    def test_to_dict(self):
        file = _make_search_file(filename="song.flac")
        candidate = SlskdTrackCandidate(username="user1", file=file)
        data = candidate.to_dict()
        file_data = data["file"]

        assert data["username"] == "user1"
        assert isinstance(file_data, dict)
        assert file_data["filename"] == "song.flac"


class TestSlskdDownloadFile:
    def test_is_downloaded_by_state(self):
        file = _make_download_file()

        assert file.is_downloaded() is True

    def test_is_downloaded_by_percent(self):
        file = _make_download_file(state="Downloading")

        assert file.is_downloaded() is True

    def test_is_not_downloaded(self):
        file = _make_download_file(
            state="Downloading",
            percent_complete=50,
            bytes_transferred=500,
            bytes_remaining=500,
        )
        assert file.is_downloaded() is False

    def test_to_dict(self):
        file = _make_download_file(
            state="Done",
            state_description="ok",
            requested_at="r",
            enqueued_at="e",
            started_at="s",
            ended_at="end",
            average_speed=1.5,
            elapsed_time="10s",
            remaining_time="0s",
            local_path="/path",
        )
        data = file.to_dict()

        assert data["id"] == "d-1"
        assert data["average_speed"] == 1.5


class TestSlskdDownloadDirectory:
    def test_to_dict(self):
        file = _make_download_file(direction="d", filename="f", size=1, state="s")
        directory = SlskdDownloadDirectory(directory="/dl", file_count=1, files=[file])
        result = directory.to_dict()
        files = result["files"]

        assert result["directory"] == "/dl"
        assert isinstance(files, list)
        assert len(files) == 1


class TestSlskdDownloadResult:
    def test_to_dict(self):
        file = _make_download_file(direction="d", filename="f", size=1, state="s")
        directory = SlskdDownloadDirectory(directory="/dl", file_count=1, files=[file])
        result = SlskdDownloadResult(username="user1", directories=[directory])
        data = result.to_dict()
        directories = data["directories"]

        assert data["username"] == "user1"
        assert isinstance(directories, list)
        assert len(directories) == 1
