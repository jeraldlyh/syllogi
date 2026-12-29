import base64
import unicodedata
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from mutagen.flac import FLAC, Picture
from mutagen.id3 import TIT2, TPE1, TPE2, TPOS, TRCK
from mutagen.mp3 import MP3
from mutagen.oggopus import OggOpus

from lib.download import LosslessUpgradeError, upgrade_track
from lib.models.library import AudioTags, CoverArtCandidate, LyricsCandidate
from lib.tagger import (
    carry_over_metadata,
    ensure_cover_art,
    get_extension,
    get_tag_frames,
    is_synced_lyrics,
    is_valid_lyrics,
    read_audio_tags,
    read_cover_art,
    remove_cover_art,
    resolve_existing_path,
    tag_audio_file,
    write_audio_tags,
    write_cover_art,
)

_AUDIO_FIXTURES = {
    ".flac": "ZkxhQ4AAACIQABAAAAAAAAAACsRA8AAAAAAAAAAAAAAAAAAAAAAAAAAA",
    ".mp3": (
        "SUQzBAAAAAAAIlRTU0UAAAAOAAADTGF2ZjYxLjcuMTAwAAAAAAAAAAAAAAD/+0DAAAAAAAAAAAAA"
        "AAAAAAAAAABJbmZvAAAADwAAAAMAAAHvAJOTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OTk5OT"
        "k8rKysrKysrKysrKysrKysrKysrKysrKysrKysrKysrKyv//////////////////////////////"
        "/////////////wAAAABMYXZjNjEuMTkAAAAAAAAAAAAAAAAkAqMAAAAAAAAB7zBsVJ0AAAAAAP/7"
        "EMQAA8AAAaQAAAAgAAA0gAAABExBTUUzLjEwMFVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV"
        "VVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV//sSxCmDwAABpAAA"
        "ACAAADSAAAAEVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV"
        "VVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV//sQxFODwAABpAAAACAAADSAAAAE"
        "VVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVV"
        "VVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVU="
    ),
    ".opus": (
        "T2dnUwACAAAAAAAAAACYeIGfAAAAABu+E6sBE09wdXNIZWFkAQE4AYC7AAAAAABPZ2dTAAAAAAAA"
        "AAAAAJh4gZ8BAAAAugplzgE9T3B1c1RhZ3MMAAAATGF2ZjYxLjcuMTAwAQAAAB0AAABlbmNvZGVy"
        "PUxhdmM2MS4xOS4xMDEgbGlib3B1c09nZ1MABJgKAAAAAAAAmHiBnwIAAAAwxCV7AwcGBggL5jsj"
        "q2AICKyzDsYICKyzDsY="
    ),
}


def _picture_count(file_path, extension: str) -> int:
    if extension == ".flac":
        return len(FLAC(str(file_path)).pictures)
    if extension == ".mp3":
        audio = MP3(str(file_path))
        return len(audio.tags.getall("APIC")) if audio.tags else 0
    return len(OggOpus(str(file_path)).get("metadata_block_picture") or [])


def make_candidate(**overrides) -> LyricsCandidate:
    fields = {
        "id": 1,
        "track_name": "Blinding Lights",
        "artist_name": "The Weeknd",
        "album_name": "After Hours",
        "duration": 200,
        "instrumental": False,
        "plain_lyrics": "I've been tryna call",
        "synced_lyrics": "[00:03.45] I've been tryna call",
    }
    fields.update(overrides)

    return LyricsCandidate(**fields)


def make_cover_candidate(url: str = "https://coverartarchive.org/a.jpg"):
    return CoverArtCandidate(
        source="coverartarchive",
        url=url,
        thumbnail_url=url,
        title="After Hours",
        artist_name="The Weeknd",
    )


class TestIsValidLyrics:
    @pytest.mark.parametrize(
        "text",
        [
            None,
            "",
            "   ",
            "\n\t\n",
            "[00:00.00]\n[00:05.00]",
            "[00:00.00][00:05.00]",
            "[00:00.00]\n\n[00:05.00]\n  ",
        ],
    )
    def test_rejects_invalid_content(self, text):
        assert is_valid_lyrics(text) is False

    @pytest.mark.parametrize(
        "text",
        [
            "test lyrics",
            "hello world\nsecond line",
            "[00:12.00]hello world\n[00:15.00]goodbye",
            "[00:12.00][00:15.00]hello world",
            "  \nlyrics\n",
        ],
    )
    def test_accepts_meaningful_content(self, text):
        assert is_valid_lyrics(text) is True


class TestIsSyncedLyrics:
    def test_returns_true_for_lrc_timestamps(self):
        assert is_synced_lyrics("[00:12.34] I've been tryna call") is True

    def test_returns_false_for_plain_lyrics(self):
        assert is_synced_lyrics("I've been tryna call\nFor a while now") is False

    def test_returns_false_for_empty_lyrics(self):
        assert is_synced_lyrics("") is False

    def test_returns_false_for_bracketed_section_labels(self):
        assert is_synced_lyrics("[Chorus]\nI've been tryna call") is False

    def test_returns_true_for_timestamps_without_fractions(self):
        assert is_synced_lyrics("[Verse 1]\n[00:12] I've been tryna call") is True


class TestResolveExistingPath:
    def test_returns_the_path_unchanged_when_it_opens(self, tmp_path):
        track = tmp_path / "Track.flac"
        track.write_bytes(b"")

        assert resolve_existing_path(str(track)) == str(track)

    def test_recovers_a_file_the_share_listed_in_the_other_normalisation(self):
        composed = f"/downloads/{unicodedata.normalize('NFC', '아이와 나의 바다.flac')}"
        decomposed = (
            f"/downloads/{unicodedata.normalize('NFD', '아이와 나의 바다.flac')}"
        )

        with patch("lib.tagger.os.path.exists", lambda path: path == composed):
            assert resolve_existing_path(decomposed) == composed

    def test_prefers_the_listed_spelling_when_both_resolve(self, tmp_path):
        decomposed = str(
            tmp_path / unicodedata.normalize("NFD", "아이와 나의 바다.flac")
        )
        (tmp_path / unicodedata.normalize("NFC", "아이와 나의 바다.flac")).write_bytes(
            b""
        )

        with patch("lib.tagger.os.path.exists", return_value=True):
            assert resolve_existing_path(decomposed) == decomposed

    def test_returns_the_original_when_no_spelling_exists(self, tmp_path):
        missing = str(tmp_path / "Absent.flac")

        assert resolve_existing_path(missing) == missing


class TestGetExtension:
    @pytest.mark.parametrize(
        "file_path",
        ["Artist/Track.mp3", "Artist/Track.MP3", "Artist/Track.Mp3"],
    )
    def test_lowercases_the_extension(self, file_path):
        assert get_extension(file_path) == ".mp3"

    def test_returns_empty_for_a_file_without_one(self):
        assert get_extension("Artist/Track") == ""


class TestGetTagFrames:
    @pytest.mark.parametrize("file_path", ["Artist/Track.mp3", "Artist/Track.MP3"])
    def test_reports_id3_frames_for_mp3(self, file_path):
        frames = get_tag_frames(file_path)

        assert frames["title"] == "TIT2"
        assert frames["musicbrainz_id"] == "UFID"

    @pytest.mark.parametrize("file_path", ["Artist/Track.flac", "Artist/Track.opus"])
    def test_reports_vorbis_frames_for_flac_and_opus(self, file_path):
        frames = get_tag_frames(file_path)

        assert frames["title"] == "TITLE"
        assert frames["musicbrainz_id"] == "MUSICBRAINZ_TRACKID"


class TestReadAudioTags:
    def test_reads_an_upper_case_extension(self, tmp_path):
        file_path = tmp_path / "Track.MP3"
        file_path.write_bytes(b"")

        with patch("lib.tagger.MP3") as mp3:
            mp3.return_value.tags = None
            mp3.return_value.info.length = 220.5

            result = read_audio_tags(str(file_path))

        assert result is not None
        assert result[1] == 220

    def test_returns_none_for_an_unsupported_format(self, tmp_path):
        file_path = tmp_path / "Track.wav"
        file_path.write_bytes(b"")

        assert read_audio_tags(str(file_path)) is None


class TestTagAudioFile:
    @staticmethod
    def _patch(
        existing: AudioTags,
        candidates: list[LyricsCandidate] | None = None,
        ensure_result: bool = True,
    ):
        return (
            patch("lib.tagger.read_audio_tags", return_value=(existing, 200)),
            patch("lib.tagger.write_audio_tags"),
            patch(
                "lib.tagger.LRCLIBLyricsProvider.search_lyrics",
                new=AsyncMock(return_value=candidates or []),
            ),
            patch(
                "lib.tagger.ensure_cover_art",
                new=AsyncMock(return_value=ensure_result),
            ),
        )

    async def test_writes_the_supplied_metadata(self):
        existing = AudioTags()
        read, write, search, ensure = self._patch(existing)

        with read, write as mock_write, search, ensure:
            result = await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=["synth-pop"],
                duration=200,
                musicbrainz_id="",
            )

        assert result is True
        written = mock_write.call_args.kwargs["tags"]
        assert written.title == "Blinding Lights"
        assert written.artist == "The Weeknd"
        assert written.album == "After Hours"
        assert written.date == "2020"
        assert written.genres == ["synth-pop"]

    async def test_falls_back_to_the_track_name_when_the_album_is_unknown(self):
        read, write, search, ensure = self._patch(AudioTags())

        with read, write as mock_write, search, ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="",
                year="2020",
                genres=[],
                duration=200,
                musicbrainz_id="",
            )

        assert mock_write.call_args.kwargs["tags"].album == "Blinding Lights"

    async def test_keeps_lyrics_already_on_the_file(self):
        existing = AudioTags(lyrics="[00:03.45] I've been tryna call")
        read, write, search, ensure = self._patch(existing)

        with read, write as mock_write, search as mock_search, ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                duration=200,
                musicbrainz_id="",
            )

        assert mock_write.call_args.kwargs["tags"].lyrics == existing.lyrics
        mock_search.assert_not_awaited()

    async def test_keeps_the_musicbrainz_id_already_on_the_file(self):
        existing = AudioTags(musicbrainz_id="9b1a2b3c")
        read, write, search, ensure = self._patch(existing)

        with read, write as mock_write, search, ensure as mock_ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="",
                year="",
                genres=[],
                duration=200,
                musicbrainz_id="recording-new",
            )

        assert mock_write.call_args.kwargs["tags"].musicbrainz_id == "9b1a2b3c"
        assert mock_ensure.call_args.kwargs["musicbrainz_id"] == "9b1a2b3c"

    async def test_fills_the_musicbrainz_id_when_the_file_has_none(self):
        existing = AudioTags()
        read, write, search, ensure = self._patch(existing)

        with read, write as mock_write, search, ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="",
                year="",
                genres=[],
                duration=200,
                musicbrainz_id="recording-new",
            )

        assert mock_write.call_args.kwargs["tags"].musicbrainz_id == "recording-new"

    async def test_keeps_existing_values_when_no_replacement_is_supplied(self):
        existing = AudioTags(album="After Hours", date="2020", genres=["synth-pop"])
        read, write, search, ensure = self._patch(existing)

        with read, write as mock_write, search, ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="",
                year="",
                genres=[],
                duration=200,
                musicbrainz_id="",
            )

        written = mock_write.call_args.kwargs["tags"]
        assert written.album == "After Hours"
        assert written.date == "2020"
        assert written.genres == ["synth-pop"]

    async def test_fetches_lyrics_when_the_file_has_none(self):
        existing = AudioTags()
        read, write, search, ensure = self._patch(existing, [make_candidate()])

        with read, write as mock_write, search as mock_search, ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                duration=200,
                musicbrainz_id="",
            )

        mock_search.assert_awaited_once()
        assert (
            mock_write.call_args.kwargs["tags"].lyrics
            == "[00:03.45] I've been tryna call"
        )

    async def test_leaves_lyrics_empty_when_no_candidate_matches(self):
        existing = AudioTags()
        read, write, search, ensure = self._patch(
            existing, [make_candidate(duration=400)]
        )

        with read, write as mock_write, search, ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                duration=200,
                musicbrainz_id="",
            )

        assert mock_write.call_args.kwargs["tags"].lyrics == ""

    async def test_ensures_cover_art_with_the_written_album_and_mbid(self):
        existing = AudioTags()
        read, write, search, ensure = self._patch(existing)

        with read, write, search, ensure as mock_ensure:
            await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                duration=200,
                musicbrainz_id="recording-123",
            )

        mock_ensure.assert_awaited_once_with(
            "Track.flac",
            artist_name="The Weeknd",
            album_name="After Hours",
            musicbrainz_id="recording-123",
        )

    async def test_cover_art_failure_does_not_change_the_result(self):
        existing = AudioTags()
        read, write, search, ensure = self._patch(existing, ensure_result=False)

        with read, write, search, ensure:
            result = await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                duration=200,
                musicbrainz_id="",
            )

        assert result is True

    async def test_returns_false_for_an_unreadable_file(self):
        with patch("lib.tagger.read_audio_tags", return_value=None):
            result = await tag_audio_file(
                file_path="Track.wav",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                musicbrainz_id="",
            )

        assert result is False

    async def test_returns_false_when_the_write_fails(self):
        existing = AudioTags()
        read, _, search, ensure = self._patch(existing)

        with (
            read,
            patch("lib.tagger.write_audio_tags", side_effect=OSError("disk full")),
            search,
            ensure,
        ):
            result = await tag_audio_file(
                file_path="Track.flac",
                artist_name="The Weeknd",
                track_name="Blinding Lights",
                album_name="After Hours",
                year="2020",
                genres=[],
                musicbrainz_id="",
            )

        assert result is False


class TestCarryOverMetadata:
    async def test_merges_tags_with_original_winning(self):
        source_path = "/music/Test Track.mp3"
        target_path = "/music/Test Track.flac"

        def read_tags(path):
            if path == source_path:
                return (
                    AudioTags(
                        title="Original Title",
                        artist="Original Artist",
                        album="",
                        date="2020",
                        genres=["Rock"],
                        lyrics="Original lyrics",
                        musicbrainz_id="original-mbid",
                    ),
                    200,
                )
            return (
                AudioTags(
                    title="FLAC Title",
                    artist="FLAC Artist",
                    album="FLAC Album",
                    date="2024",
                    genres=["Pop"],
                    lyrics="FLAC lyrics",
                    musicbrainz_id="flac-mbid",
                ),
                200,
            )

        write = MagicMock()
        ensure = AsyncMock(return_value=True)

        with (
            patch("lib.tagger.read_audio_tags", side_effect=read_tags),
            patch("lib.tagger.read_cover_art", return_value=None),
            patch("lib.tagger._read_carry_over_tags", return_value={}),
            patch("lib.tagger.write_audio_tags", new=write),
            patch("lib.tagger.write_cover_art"),
            patch("lib.tagger.ensure_cover_art", new=ensure),
        ):
            await carry_over_metadata(
                source_path,
                target_path,
                artist_name="Test Artist",
                album_name="Test Album",
            )

        written_path, written_tags = write.call_args.args
        assert written_path == target_path
        assert written_tags == AudioTags(
            title="Original Title",
            artist="Original Artist",
            album="FLAC Album",
            date="2020",
            genres=["Rock"],
            lyrics="Original lyrics",
            musicbrainz_id="original-mbid",
        )
        ensure.assert_awaited_once_with(
            target_path,
            artist_name="Original Artist",
            album_name="FLAC Album",
            musicbrainz_id="original-mbid",
        )

    async def test_copies_original_art_when_flac_has_none(self):
        source_path = "/music/Test Track.mp3"
        target_path = "/music/Test Track.flac"
        cover = (b"\xff\xd8\xfforiginal", "image/jpeg")

        def read_cover(path):
            return cover if path == source_path else None

        write_cover = MagicMock()

        with (
            patch("lib.tagger.read_audio_tags", return_value=(AudioTags(), 0)),
            patch("lib.tagger.read_cover_art", side_effect=read_cover),
            patch("lib.tagger._read_carry_over_tags", return_value={}),
            patch("lib.tagger.write_audio_tags"),
            patch("lib.tagger.write_cover_art", new=write_cover),
            patch("lib.tagger.ensure_cover_art", new=AsyncMock(return_value=True)),
        ):
            await carry_over_metadata(
                source_path,
                target_path,
                artist_name="Test Artist",
                album_name="Test Album",
            )

        write_cover.assert_called_once_with(target_path, *cover)

    async def test_keeps_flac_art_when_present(self):
        source_path = "/music/Test Track.mp3"
        target_path = "/music/Test Track.flac"
        original_cover = (b"\xff\xd8\xfforiginal", "image/jpeg")
        flac_cover = (b"\x89PNG\r\n\x1a\nflac", "image/png")

        def read_cover(path):
            return original_cover if path == source_path else flac_cover

        write_cover = MagicMock()
        ensure = AsyncMock(return_value=True)

        with (
            patch("lib.tagger.read_audio_tags", return_value=(AudioTags(), 0)),
            patch("lib.tagger.read_cover_art", side_effect=read_cover),
            patch("lib.tagger._read_carry_over_tags", return_value={}),
            patch("lib.tagger.write_audio_tags"),
            patch("lib.tagger.write_cover_art", new=write_cover),
            patch("lib.tagger.ensure_cover_art", new=ensure),
        ):
            await carry_over_metadata(
                source_path,
                target_path,
                artist_name="Test Artist",
                album_name="Test Album",
            )

        write_cover.assert_not_called()
        ensure.assert_awaited_once_with(
            target_path,
            artist_name="Test Artist",
            album_name="Test Album",
            musicbrainz_id="",
        )

    async def test_raises_when_tags_cannot_be_read(self):
        write = MagicMock()

        with (
            patch("lib.tagger.read_audio_tags", return_value=None),
            patch("lib.tagger.read_cover_art", return_value=None),
            patch("lib.tagger.write_audio_tags", new=write),
            pytest.raises(ValueError),
        ):
            await carry_over_metadata(
                "/music/Test Track.mp3",
                "/music/Test Track.flac",
                artist_name="Test Artist",
                album_name="Test Album",
            )

        write.assert_not_called()


class TestCarryOverMinimal:
    @staticmethod
    def _file(tmp_path, name: str, extension: str):
        path = tmp_path / name
        path.write_bytes(base64.b64decode(_AUDIO_FIXTURES[extension]))
        return path

    def _flac(self, tmp_path, tags=None, name="target.flac"):
        path = self._file(tmp_path, name, ".flac")
        audio = FLAC(str(path))
        audio.delete()
        audio = FLAC(str(path))
        if tags:
            audio.update(tags)
            audio.save()
        return path

    def _mp3(self, tmp_path, frames=None, name="source.mp3"):
        path = self._file(tmp_path, name, ".mp3")
        audio = MP3(str(path))
        if frames is None:
            if audio.tags is not None:
                audio.delete()
            return path
        if audio.tags is None:
            audio.add_tags()
        audio.tags.clear()
        for frame in frames:
            audio.tags.add(frame)
        audio.save()
        return path

    def _opus(self, tmp_path, tags, name="source.opus"):
        path = self._file(tmp_path, name, ".opus")
        audio = OggOpus(str(path))
        audio.delete()
        audio = OggOpus(str(path))
        audio.update(tags)
        audio.save()
        return path

    @staticmethod
    async def _carry(source, target):
        with patch("lib.tagger.ensure_cover_art", new=AsyncMock(return_value=True)):
            await carry_over_metadata(
                str(source),
                str(target),
                artist_name="Main",
                album_name="Album",
            )

    @pytest.mark.parametrize("source_kind", ["mp3", "opus"])
    async def test_conflicting_source_values_win_and_target_aliases_removed(
        self, tmp_path, source_kind
    ):
        if source_kind == "mp3":
            source = self._mp3(
                tmp_path,
                [
                    TIT2(3, ["Song"]),
                    TPE1(3, ["Main", "Guest"]),
                    TPE2(3, ["Album Artist"]),
                    TRCK(3, ["3/12"]),
                    TPOS(3, ["1/2"]),
                ],
            )
        else:
            source = self._opus(
                tmp_path,
                {
                    "title": ["Song"],
                    "artist": ["Main", "Guest"],
                    "albumartist": ["Album Artist"],
                    "tracknumber": ["3/12"],
                    "discnumber": ["1/2"],
                },
            )
        target = self._flac(
            tmp_path,
            {
                "artist": ["Old", "Old2"],
                "albumartist": ["Old AA"],
                "album artist": ["Old Alias"],
                "tracknumber": ["9"],
                "totaltracks": ["99"],
                "discnumber": ["7"],
                "totaldiscs": ["77"],
                "mood": ["Chill"],
            },
        )

        await self._carry(source, target)

        tags = FLAC(str(target)).tags.as_dict()
        assert tags["artist"] == ["Main", "Guest"]
        assert tags["albumartist"] == ["Album Artist"]
        assert "album artist" not in tags
        assert tags["tracknumber"] == ["3"]
        assert tags["tracktotal"] == ["12"]
        assert "totaltracks" not in tags
        assert tags["discnumber"] == ["1"]
        assert tags["disctotal"] == ["2"]
        assert "totaldiscs" not in tags
        assert tags["mood"] == ["Chill"]

    async def test_target_fills_gaps_and_keeps_full_artist_list(self, tmp_path):
        source = self._opus(
            tmp_path,
            {"title": ["Song"], "tracknumber": ["3"]},
        )
        target = self._flac(
            tmp_path,
            {
                "artist": ["Target One", "Target Two"],
                "albumartist": ["Target AA"],
                "tracknumber": ["5"],
                "tracktotal": ["12"],
                "discnumber": ["4"],
            },
        )

        await self._carry(source, target)

        tags = FLAC(str(target)).tags.as_dict()
        assert tags["artist"] == ["Target One", "Target Two"]
        assert tags["albumartist"] == ["Target AA"]
        assert tags["tracknumber"] == ["3"]
        assert tags["tracktotal"] == ["12"]
        assert tags["discnumber"] == ["4"]

    async def test_empty_source_values_do_not_wipe_target_values(self, tmp_path):
        source = self._opus(
            tmp_path,
            {
                "title": ["Song"],
                "artist": [""],
                "albumartist": [""],
                "tracknumber": [""],
                "discnumber": [""],
            },
        )
        target = self._flac(
            tmp_path,
            {
                "artist": ["Target One", "Target Two"],
                "albumartist": ["Target AA"],
                "tracknumber": ["5"],
                "discnumber": ["2"],
            },
        )

        await self._carry(source, target)

        tags = FLAC(str(target)).tags.as_dict()
        assert tags["artist"] == ["Target One", "Target Two"]
        assert tags["albumartist"] == ["Target AA"]
        assert tags["tracknumber"] == ["5"]
        assert tags["discnumber"] == ["2"]

    async def test_number_splitting_aliases_and_explicit_total(self, tmp_path):
        source = self._opus(
            tmp_path,
            {
                "title": ["Song"],
                "artist": ["Main"],
                "tracknumber": ["03/12"],
                "totaltracks": ["99"],
                "discnumber": ["/2"],
                "album artist": ["Alias AA"],
            },
        )
        target = self._flac(
            tmp_path,
            {
                "tracknumber": ["9"],
                "tracktotal": ["88"],
                "totaltracks": ["77"],
                "discnumber": ["5"],
                "totaldiscs": ["66"],
                "albumartist": ["Old"],
                "album artist": ["Old Alias"],
            },
        )

        await self._carry(source, target)

        tags = FLAC(str(target)).tags.as_dict()
        assert tags["tracknumber"] == ["03"]
        assert tags["tracktotal"] == ["99"]
        assert "totaltracks" not in tags
        assert tags["discnumber"] == ["5"]
        assert tags["disctotal"] == ["2"]
        assert "totaldiscs" not in tags
        assert tags["albumartist"] == ["Alias AA"]
        assert "album artist" not in tags

    async def test_untagged_mp3_copies_without_error(self, tmp_path):
        source = self._mp3(tmp_path, frames=None)
        target = self._flac(
            tmp_path,
            {
                "title": ["Target Title"],
                "artist": ["Target One", "Target Two"],
                "tracknumber": ["9"],
            },
        )

        await self._carry(source, target)

        tags = FLAC(str(target)).tags.as_dict()
        assert tags["title"] == ["Target Title"]
        assert tags["artist"] == ["Target One", "Target Two"]
        assert tags["tracknumber"] == ["9"]

    @pytest.mark.parametrize(
        ("number_key", "total_key", "target_number"),
        [
            ("tracknumber", "tracktotal", "3/12"),
            ("discnumber", "disctotal", "2/4"),
        ],
    )
    async def test_target_slash_total_kept_when_source_has_number_without_total(
        self, tmp_path, number_key, total_key, target_number
    ):
        source = self._opus(
            tmp_path,
            {"title": ["Song"], number_key: ["7"]},
            name=f"source-{number_key}.opus",
        )
        target = self._flac(
            tmp_path,
            {number_key: [target_number]},
            name=f"target-{number_key}.flac",
        )

        await self._carry(source, target)

        tags = FLAC(str(target)).tags.as_dict()
        assert tags[number_key] == ["7"]
        assert tags[total_key] == [target_number.split("/")[1]]

    async def test_second_flac_save_failure_raises(self, tmp_path):
        source = self._mp3(tmp_path, [TIT2(3, ["Song"]), TPE1(3, ["Main"])])
        target = self._flac(tmp_path)
        original_save = FLAC.save
        calls = {"count": 0}

        def fail_second_save(self, *args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                raise OSError("second save failed")
            return original_save(self, *args, **kwargs)

        with (
            patch("lib.tagger.ensure_cover_art", new=AsyncMock(return_value=True)),
            patch.object(FLAC, "save", fail_second_save),
            pytest.raises(OSError, match="second save failed"),
        ):
            await carry_over_metadata(
                str(source),
                str(target),
                artist_name="Main",
                album_name="Album",
            )

        assert calls["count"] == 2

    @pytest.mark.parametrize(
        "error", [OSError("disk full"), RuntimeError("unexpected error")]
    )
    async def test_upgrade_track_keeps_original_when_carry_over_fails(
        self, tmp_path, error
    ):
        original = self._mp3(tmp_path, [TIT2(3, ["Song"]), TPE1(3, ["Main"])])
        target = self._flac(tmp_path, name="download.flac")
        original_bytes = original.read_bytes()

        with (
            patch("lib.download.is_slskd_configured", return_value=True),
            patch("lib.download.is_track_lossless", return_value=False),
            patch(
                "lib.download.download_track_slskd",
                new=AsyncMock(return_value=str(target)),
            ),
            patch("lib.tagger.write_audio_tags", side_effect=error),
            patch("lib.tagger.ensure_cover_art", new=AsyncMock(return_value=True)),
            pytest.raises(
                LosslessUpgradeError,
                match="Downloaded FLAC could not be tagged and was removed; original file kept",
            ),
        ):
            await upgrade_track(
                artist_name="Main",
                track_name="Song",
                album_name="Album",
                duration=200,
                existing_path=str(original),
            )

        assert original.exists()
        assert original.read_bytes() == original_bytes
        assert not target.exists()


class TestEnsureCoverArt:
    async def test_keeps_existing_art_without_searching(self):
        search = AsyncMock(return_value=[make_cover_candidate()])

        with (
            patch(
                "lib.tagger.read_cover_art",
                return_value=(b"\xff\xd8\xffexisting", "image/jpeg"),
            ),
            patch("lib.tagger.search_cover_art_candidates", new=search),
        ):
            result = await ensure_cover_art(
                "Track.flac",
                artist_name="The Weeknd",
                album_name="After Hours",
                musicbrainz_id="",
            )

        assert result is True
        search.assert_not_awaited()

    async def test_writes_the_first_working_candidate(self):
        candidates = [
            make_cover_candidate("https://coverartarchive.org/one.jpg"),
            make_cover_candidate("https://coverartarchive.org/two.jpg"),
        ]
        search = AsyncMock(return_value=candidates)
        download = AsyncMock(return_value=(b"\xff\xd8\xffdata", "image/jpeg"))

        with (
            patch("lib.tagger.read_cover_art", return_value=None),
            patch("lib.tagger.search_cover_art_candidates", new=search),
            patch("lib.tagger.download_cover_art", new=download),
            patch("lib.tagger.write_cover_art") as mock_write,
        ):
            result = await ensure_cover_art(
                "Track.flac",
                artist_name="The Weeknd",
                album_name="After Hours",
                musicbrainz_id="",
            )

        assert result is True
        search.assert_awaited_once_with(
            artist_name="The Weeknd",
            album_name="After Hours",
            musicbrainz_id="",
        )
        download.assert_awaited_once_with(candidates[0].url)
        mock_write.assert_called_once_with(
            "Track.flac", b"\xff\xd8\xffdata", "image/jpeg"
        )

    async def test_skips_a_failing_candidate_and_uses_the_next(self):
        candidates = [
            make_cover_candidate("https://coverartarchive.org/bad.jpg"),
            make_cover_candidate("https://coverartarchive.org/good.jpg"),
        ]
        download = AsyncMock(
            side_effect=[
                HTTPException(status_code=502, detail="Cover art download failed"),
                (b"\x89PNG\r\n\x1a\ndata", "image/png"),
            ]
        )

        with (
            patch("lib.tagger.read_cover_art", return_value=None),
            patch(
                "lib.tagger.search_cover_art_candidates",
                new=AsyncMock(return_value=candidates),
            ),
            patch("lib.tagger.download_cover_art", new=download),
            patch("lib.tagger.write_cover_art") as mock_write,
        ):
            result = await ensure_cover_art(
                "Track.flac",
                artist_name="The Weeknd",
                album_name="After Hours",
                musicbrainz_id="",
            )

        assert result is True
        assert download.await_count == 2
        mock_write.assert_called_once_with(
            "Track.flac", b"\x89PNG\r\n\x1a\ndata", "image/png"
        )

    async def test_stops_after_three_attempts(self):
        candidates = [
            make_cover_candidate(f"https://coverartarchive.org/{index}.jpg")
            for index in range(4)
        ]
        download = AsyncMock(
            side_effect=HTTPException(
                status_code=502, detail="Cover art download failed"
            )
        )

        with (
            patch("lib.tagger.read_cover_art", return_value=None),
            patch(
                "lib.tagger.search_cover_art_candidates",
                new=AsyncMock(return_value=candidates),
            ),
            patch("lib.tagger.download_cover_art", new=download),
            patch("lib.tagger.write_cover_art") as mock_write,
        ):
            result = await ensure_cover_art(
                "Track.flac",
                artist_name="The Weeknd",
                album_name="After Hours",
                musicbrainz_id="",
            )

        assert result is False
        assert download.await_count == 3
        mock_write.assert_not_called()

    async def test_returns_false_when_there_are_no_candidates(self):
        download = AsyncMock()

        with (
            patch("lib.tagger.read_cover_art", return_value=None),
            patch(
                "lib.tagger.search_cover_art_candidates",
                new=AsyncMock(return_value=[]),
            ),
            patch("lib.tagger.download_cover_art", new=download),
        ):
            result = await ensure_cover_art(
                "Track.flac",
                artist_name="The Weeknd",
                album_name="After Hours",
                musicbrainz_id="",
            )

        assert result is False
        download.assert_not_awaited()

    async def test_returns_false_without_artist_or_mbid(self):
        search = AsyncMock(return_value=[make_cover_candidate()])

        with (
            patch("lib.tagger.read_cover_art", return_value=None),
            patch("lib.tagger.search_cover_art_candidates", new=search),
        ):
            result = await ensure_cover_art(
                "Track.flac", artist_name="", album_name="", musicbrainz_id=""
            )

        assert result is False
        search.assert_not_awaited()

    async def test_returns_false_when_search_raises(self):
        with (
            patch("lib.tagger.read_cover_art", return_value=None),
            patch(
                "lib.tagger.search_cover_art_candidates",
                new=AsyncMock(side_effect=RuntimeError("boom")),
            ),
        ):
            result = await ensure_cover_art(
                "Track.flac",
                artist_name="The Weeknd",
                album_name="After Hours",
                musicbrainz_id="",
            )

        assert result is False


class TestCoverArt:
    @staticmethod
    def _make_audio_file(tmp_path, extension: str):
        file_path = tmp_path / f"Track{extension}"
        file_path.write_bytes(base64.b64decode(_AUDIO_FIXTURES[extension]))
        return file_path

    @pytest.mark.parametrize("extension", [".flac", ".mp3", ".opus"])
    def test_round_trips_cover_art(self, tmp_path, extension):
        file_path = self._make_audio_file(tmp_path, extension)
        data = b"\x89PNG\r\n\x1a\nfake-cover-art"

        assert read_cover_art(str(file_path)) is None

        write_cover_art(str(file_path), data, "image/png")

        assert read_cover_art(str(file_path)) == (data, "image/png")

        remove_cover_art(str(file_path))

        assert read_cover_art(str(file_path)) is None

    @pytest.mark.parametrize("extension", [".flac", ".mp3", ".opus"])
    def test_replaces_all_existing_pictures(self, tmp_path, extension):
        file_path = self._make_audio_file(tmp_path, extension)

        write_cover_art(str(file_path), b"\xff\xd8\xfffirst", "image/jpeg")
        write_cover_art(str(file_path), b"\x89PNG\r\n\x1a\nsecond", "image/png")

        assert read_cover_art(str(file_path)) == (
            b"\x89PNG\r\n\x1a\nsecond",
            "image/png",
        )
        assert _picture_count(file_path, extension) == 1

    @pytest.mark.parametrize("extension", [".flac", ".mp3", ".opus"])
    def test_writing_tags_preserves_cover_art(self, tmp_path, extension):
        file_path = self._make_audio_file(tmp_path, extension)
        data = b"\x89PNG\r\n\x1a\nfake-cover-art"

        write_cover_art(str(file_path), data, "image/png")
        write_audio_tags(
            str(file_path),
            AudioTags(
                title="Track",
                artist="Artist",
                album="Album",
                date="2026",
                genres=["Rock"],
                lyrics="Some lyrics",
                musicbrainz_id="mbid-123",
            ),
        )

        assert read_cover_art(str(file_path)) == (data, "image/png")

    def test_prefers_front_cover_art_over_first_picture(self, tmp_path):
        file_path = self._make_audio_file(tmp_path, ".flac")
        audio = FLAC(str(file_path))

        back = Picture()
        back.type = 4
        back.mime = "image/jpeg"
        back.data = b"\xff\xd8\xffback"
        front = Picture()
        front.type = 3
        front.mime = "image/png"
        front.data = b"\x89PNG\r\n\x1a\nfront"

        audio.add_picture(back)
        audio.add_picture(front)
        audio.save()

        assert read_cover_art(str(file_path)) == (
            b"\x89PNG\r\n\x1a\nfront",
            "image/png",
        )

    def test_opus_write_drops_legacy_coverart(self, tmp_path):
        file_path = self._make_audio_file(tmp_path, ".opus")
        audio = OggOpus(str(file_path))
        audio["coverart"] = [base64.b64encode(b"\xff\xd8\xffold").decode()]
        audio["coverartmime"] = ["image/jpeg"]
        audio.save()

        write_cover_art(str(file_path), b"\xff\xd8\xffnew", "image/jpeg")
        audio = OggOpus(str(file_path))

        assert "coverart" not in audio
        assert "coverartmime" not in audio
        assert read_cover_art(str(file_path)) == (b"\xff\xd8\xffnew", "image/jpeg")
