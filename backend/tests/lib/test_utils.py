import unicodedata

import pytest

from lib.models.provider import ProviderAuthError
from lib.utils import (
    as_list,
    convert_seconds_to_readable_time,
    find_downloaded_file,
    format_exception,
    get_clean_name,
    get_existing_track_path,
    is_track_lossless,
    normalize,
    parse_cron_expression,
    sanitize_filename,
    truncate,
)


class TestGetCleanName:
    def test_normalizes_unicode(self):
        assert get_clean_name("café") == "café"

    def test_lowercases(self):
        assert get_clean_name("Hello World") == "helloworld"

    def test_removes_special_characters(self):
        assert get_clean_name("hello! @world#") == "helloworld"

    def test_empty_string(self):
        assert get_clean_name("") == ""

    def test_unicode_normalization(self):
        assert get_clean_name("Ñoño") == "ñoño"

    def test_removes_underscores(self):
        assert get_clean_name("hello_world") == "helloworld"


class TestConvertSecondsToReadableTime:
    def test_zero_seconds(self):
        assert convert_seconds_to_readable_time(0) == "00:00:00"

    def test_seconds_only(self):
        assert convert_seconds_to_readable_time(45) == "00:00:45"

    def test_minutes_and_seconds(self):
        assert convert_seconds_to_readable_time(125) == "00:02:05"

    def test_hours_minutes_seconds(self):
        assert convert_seconds_to_readable_time(3661) == "01:01:01"

    def test_large_value_wraps_at_24h(self):
        assert convert_seconds_to_readable_time(86400) == "00:00:00"

    def test_fractional_seconds(self):
        assert convert_seconds_to_readable_time(90.5) == "00:01:30"


class TestParseCronExpression:
    def test_valid_expression(self):
        result = parse_cron_expression("0 0 * * *")

        assert result == {
            "minute": "0",
            "hour": "0",
            "day": "*",
            "month": "*",
            "day_of_week": "*",
        }

    def test_weekly_expression(self):
        result = parse_cron_expression("0 0 * * 0")

        assert result["day_of_week"] == "0"

    def test_invalid_too_few_parts(self):
        with pytest.raises(ValueError, match="Invalid cron expression"):
            parse_cron_expression("0 0 *")

    def test_invalid_too_many_parts(self):
        with pytest.raises(ValueError, match="Invalid cron expression"):
            parse_cron_expression("0 0 * * * *")


class TestSanitizeFilename:
    def test_removes_illegal_characters(self):
        result = sanitize_filename('file:name"with<symbols>')

        assert ":" not in result
        assert '"' not in result
        assert "<" not in result
        assert ">" not in result

    def test_preserves_normal_text(self):
        assert sanitize_filename("hello world") == "hello world"

    def test_strips_whitespace(self):
        assert sanitize_filename("  hello  ") == "hello"

    def test_handles_unicode(self):
        result = sanitize_filename("café résumé")

        assert "é" not in result


class TestNormalize:
    def test_case_insensitive(self):
        assert normalize("Hello") == normalize("hello")

    def test_strips_whitespace(self):
        assert normalize("  hello  ") == "hello"

    def test_unicode_normalization(self):
        assert normalize("café") == "café"
        assert normalize("CAFÉ") == "café"

    def test_empty_string(self):
        assert normalize("") == ""


class TestTruncate:
    def test_no_truncation_needed(self):
        assert truncate("hello", 10) == "hello"

    def test_exact_length(self):
        assert truncate("hello", 5) == "hello"

    def test_truncation(self):
        assert truncate("hello world", 5) == "hello"

    def test_empty_string(self):
        assert truncate("", 5) == ""

    def test_zero_max_length(self):
        assert truncate("hello", 0) == ""


class TestAsList:
    @pytest.mark.parametrize(
        "value, expected",
        [
            (None, []),
            ("a", ["a"]),
            (["a", "b"], ["a", "b"]),
            (("a", "b"), ["a", "b"]),
        ],
    )
    def test_as_list(self, value, expected):
        assert as_list(value) == expected


class TestExistingTrackLookup:
    def test_does_not_match_longer_stem(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        other = directory / "Mr. Brightside.flac"
        other.write_bytes(b"flac")

        assert get_existing_track_path("Artist", "Mr", "Album") is None
        assert is_track_lossless("Artist", "Mr", "Album") is False

    def test_matches_exact_stem(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        target = directory / "Mr.flac"
        target.write_bytes(b"flac")

        assert get_existing_track_path("Artist", "Mr", "Album") == str(target)
        assert is_track_lossless("Artist", "Mr", "Album") is True

    def test_matches_unicode_across_nfc_and_nfd(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        disk_name = unicodedata.normalize("NFC", "café") + ".flac"
        target = directory / disk_name
        target.write_bytes(b"flac")

        assert get_existing_track_path("Artist", "café", "Album") == str(target)

    def test_ignores_non_audio_sidecar_files(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        (directory / "Track.lrc").write_text("[00:00.00] lyrics")
        (directory / "Track.jpg").write_bytes(b"image")
        (directory / "Track.txt").write_text("notes")
        mp3 = directory / "Track.mp3"
        mp3.write_bytes(b"mp3")

        assert get_existing_track_path("Artist", "Track", "Album") == str(mp3)

    @pytest.mark.parametrize("extension", [".m4a", ".ogg", ".wav"])
    def test_keeps_other_audio_formats(self, tmp_path, monkeypatch, extension):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        target = directory / f"Track{extension}"
        target.write_bytes(b"audio")

        assert get_existing_track_path("Artist", "Track", "Album") == str(target)


class TestFindDownloadedFile:
    def test_accepts_duplicate_suffixed_stem_with_matching_extension_and_size(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        incoming = tmp_path / "incoming"
        incoming.mkdir()
        target = incoming / "Song (1).flac"
        target.write_bytes(b"flac")

        result = find_downloaded_file("Music\\Artist\\Album\\Song.flac", size=4)

        assert result == str(target)

    def test_rejects_different_extension(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        (directory / "Song.mp3").write_bytes(b"mp3!")

        assert find_downloaded_file("Music\\Artist\\Album\\Song.flac", size=4) is None

    def test_rejects_different_size(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Other" / "Album"
        directory.mkdir(parents=True)
        (directory / "Song.flac").write_bytes(b"other-size")

        assert find_downloaded_file("Music\\Artist\\Album\\Song.flac", size=4) is None

    def test_rejects_stem_that_only_starts_with_target(self, tmp_path, monkeypatch):
        monkeypatch.setenv("DOWNLOAD_DIR", str(tmp_path))
        directory = tmp_path / "Artist" / "Album"
        directory.mkdir(parents=True)
        (directory / "Songwriter.flac").write_bytes(b"flac")

        assert find_downloaded_file("Music\\Artist\\Album\\Song.flac", size=4) is None


class TestFormatException:
    def test_includes_type_message_and_traceback(self):
        try:
            raise ValueError("boom")
        except ValueError as e:
            formatted = format_exception(e)

        assert "ValueError: boom" in formatted
        assert "Traceback (most recent call last)" in formatted
        assert "test_includes_type_message_and_traceback" in formatted

    def test_exception_without_message(self):
        try:
            raise OSError()
        except OSError as e:
            formatted = format_exception(e)

        assert "OSError" in formatted

    def test_includes_chained_cause(self):
        try:
            try:
                raise ValueError("inner")
            except ValueError as inner:
                raise RuntimeError("outer") from inner
        except RuntimeError as e:
            formatted = format_exception(e)

        assert "ValueError: inner" in formatted
        assert "RuntimeError: outer" in formatted

    def test_truncates_to_max_length(self):
        try:
            raise ValueError("x" * 3000)
        except ValueError as e:
            formatted = format_exception(e, max_length=1024)

        assert len(formatted) == 1024

    def test_truncation_keeps_the_tail(self):
        try:
            raise ValueError("x" * 3000 + "END")
        except ValueError as e:
            formatted = format_exception(e, max_length=1024)

        assert formatted.startswith("...\n")
        assert formatted.endswith("END")

    def test_no_truncation_marker_when_within_limit(self):
        try:
            raise ValueError("boom")
        except ValueError as e:
            formatted = format_exception(e)

        assert not formatted.startswith("...")

    def test_auth_error_returns_clean_message(self):
        message = (
            "Invalid credentials for Navidrome user 'syllogi'. Update the password "
            "for this user in the Users tab."
        )
        try:
            raise ProviderAuthError(message)
        except ProviderAuthError as e:
            formatted = format_exception(e)

        assert formatted == message
        assert "Traceback" not in formatted
        assert "ProviderAuthError" not in formatted

    def test_auth_error_respects_max_length(self):
        try:
            raise ProviderAuthError("x" * 100)
        except ProviderAuthError as e:
            formatted = format_exception(e, max_length=20)

        assert len(formatted) == 20
        assert formatted.startswith("...\n")
        assert formatted.endswith("x")
