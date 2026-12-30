from typing import cast

import pytest

from lib.models.common import ExternalTrack, ResolvedTrack
from lib.models.provider import ProviderTrack
from lib.providers.playlist.base import MusicPlaylistProvider
from lib.track import (
    _score_track,
    _similarity_score,
    find_track,
    is_track_in_provider,
    normalize,
    reconcile_after_download,
)


class FakeProvider:
    def __init__(self, tracks: list[ProviderTrack]):
        self._tracks = tracks

    async def search_track(
        self, *, artist_name: str, title: str, album: str, year: str
    ) -> list[ProviderTrack]:
        return self._tracks


def _make_track(
    track_name="Test Track",
    album_name="Test Album",
    artists=None,
    year="2024",
    duration_ticks=3000000000,  # NOTE: 300 seconds
    id="track-1",
    path="",
) -> ProviderTrack:
    return ProviderTrack(
        id=id,
        track_name=track_name,
        album_name=album_name,
        album_id="album-1",
        musicbrainz_id="",
        artists=artists or ["Test Artist"],
        duration_ticks=duration_ticks,
        year=year,
        path=path,
    )


class TestNormalize:
    def test_casefold(self):
        assert normalize("Hello World") == normalize("hello world")

    def test_strips_whitespace(self):
        assert normalize("  Hello  ") == normalize("Hello")

    def test_empty_string(self):
        assert normalize("") == ""

    def test_unicode_casefold(self):
        assert normalize("CAFÉ") == normalize("café")

    def test_removes_special_characters(self):
        assert normalize("hello! @world#") == "helloworld"

    def test_removes_internal_spaces(self):
        assert normalize("hello world") == "helloworld"


class TestSimilarityScore:
    def test_identical_strings(self):
        assert _similarity_score("Test Track", "Test Track") == 1.0

    def test_identical_after_normalization(self):
        assert _similarity_score("Test Track!", "testtrack") == 1.0

    def test_similar_strings_high_score(self):
        assert _similarity_score("Test Track", "Test Track (Remastered)") > 0.5

    def test_different_strings_low_score(self):
        assert _similarity_score("Apple", "Zebra") < 0.5

    def test_empty_strings(self):
        assert _similarity_score("", "") == 1.0


class TestScoreTrack:
    def test_perfect_match(self):
        track = _make_track()
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

        assert score == 1.0

    def test_missing_album_lowers_score(self):
        track = _make_track()
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="",
            year="2024",
            duration=300,
        )

        assert 0 < score < 1.0
        assert score < _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

    def test_missing_album_on_track_lowers_score(self):
        track = _make_track(album_name="")
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

        assert 0 < score < 1.0

    def test_wrong_artist_lowers_score(self):
        track = _make_track(artists=["Different Artist"])
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

        assert 0 < score < 1.0

    def test_wrong_year_scores_zero(self):
        track = _make_track(year="1990")
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

        assert score < _score_track(
            _make_track(),
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

    def test_duration_mismatch_gives_zero_duration_score(self):
        track = _make_track(duration_ticks=6000000000)
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

        assert score == 0.85
        assert score < _score_track(
            _make_track(),
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

    def test_close_duration_still_scores(self):
        track = _make_track(duration_ticks=2900000000)
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=300,
        )

        assert score > 0.85
        assert score < 1.0

    def test_zero_duration_skips_duration_score(self):
        track = _make_track()
        score = _score_track(
            track,
            artist_name="Test Artist",
            track_name="Test Track",
            album_name="Test Album",
            year="2024",
            duration=0,
        )

        assert score == 0.85


def _make_external_track(artist_name: str, track_name: str) -> ExternalTrack:
    return ExternalTrack(
        artist_name=artist_name,
        track_name=track_name,
        album_name="",
        year="2024",
        duration=300,
    )


def _make_resolved_track(artist_name: str, track_name: str) -> ResolvedTrack:
    track = _make_external_track(artist_name, track_name)
    return ResolvedTrack(
        track=track,
        provider_track_id=f"provider-{track_name}",
        display_name=f"{artist_name} - {track_name}",
    )


def _get_key(track: ResolvedTrack) -> tuple[str, str]:
    return (track.track.artist_name, track.track.track_name)


class TestReconcileAfterDownload:
    def test_tracks_found_after_download_move_from_missing_to_found(self):
        found = [_make_resolved_track("Artist A", "Already Found")]
        missing = [
            _make_resolved_track("Artist A", "Now Found"),
            _make_resolved_track("Artist A", "Still Missing"),
        ]
        found_after_download = [_make_resolved_track("Artist A", "Now Found")]
        missing_after_download = [_make_external_track("Artist A", "Still Missing")]
        missing_after_scan = []

        updated_found, updated_missing = reconcile_after_download(
            found,
            found_after_download,
            missing,
            missing_after_download,
            missing_after_scan,
            _get_key,
        )

        assert [t.track.track_name for t in updated_found] == [
            "Already Found",
            "Now Found",
        ]
        assert [t.track.track_name for t in updated_missing] == ["Still Missing"]

    def test_tracks_still_missing_stay_in_missing(self):
        missing = [
            _make_resolved_track("Artist A", "Song 1"),
            _make_resolved_track("Artist A", "Song 2"),
        ]
        missing_after_download = [
            _make_external_track("Artist A", "Song 1"),
            _make_external_track("Artist A", "Song 2"),
        ]

        updated_found, updated_missing = reconcile_after_download(
            [],
            [],
            missing,
            missing_after_download,
            [],
            _get_key,
        )

        assert updated_found == []
        assert {t.track.track_name for t in updated_missing} == {"Song 1", "Song 2"}

    def test_tracks_not_in_original_missing_list_are_ignored(self):
        missing = [_make_resolved_track("Artist A", "Original Missing")]
        found_after_download = [_make_resolved_track("Artist A", "Unknown Found")]
        missing_after_download = [_make_external_track("Artist A", "Unknown Missing")]
        missing_after_scan = [_make_resolved_track("Artist A", "Unknown Scanned")]

        updated_found, updated_missing = reconcile_after_download(
            [],
            found_after_download,
            missing,
            missing_after_download,
            missing_after_scan,
            _get_key,
        )

        assert updated_found == []
        assert updated_missing == []

    def test_missing_tracks_after_scan_are_included(self):
        missing = [_make_resolved_track("Artist A", "Song 1")]
        missing_after_scan = [_make_resolved_track("Artist A", "Song 1")]

        updated_found, updated_missing = reconcile_after_download(
            [],
            [],
            missing,
            [],
            missing_after_scan,
            _get_key,
        )

        assert updated_found == []
        assert [t.track.track_name for t in updated_missing] == ["Song 1"]

    def test_preserves_existing_found_tracks(self):
        found = [_make_resolved_track("Artist A", "Existing")]

        updated_found, updated_missing = reconcile_after_download(
            found,
            [],
            [],
            [],
            [],
            _get_key,
        )

        assert updated_found == found
        assert updated_missing == []

    def test_empty_inputs_return_empty_outputs(self):
        updated_found, updated_missing = reconcile_after_download(
            [], [], [], [], [], _get_key
        )

        assert updated_found == []
        assert updated_missing == []

    def test_matches_from_after_download_and_after_scan_are_appended(self):
        missing = [_make_resolved_track("Artist A", "Song 1")]
        missing_after_download = [_make_external_track("Artist A", "Song 1")]
        missing_after_scan = [_make_resolved_track("Artist A", "Song 1")]

        updated_found, updated_missing = reconcile_after_download(
            [],
            [],
            missing,
            missing_after_download,
            missing_after_scan,
            _get_key,
        )

        assert updated_found == []
        assert [t.track.track_name for t in updated_missing] == ["Song 1", "Song 1"]


class TestFindTrackStrict:
    async def test_rejects_wrong_artist_same_title(self):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="Can't Slow Down",
                    artists=["Lionel Richie"],
                    duration_ticks=247 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.is_not_found()

    async def test_accepts_artist_contained_in_joined_server_string(self):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele, Someone Else"],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.id == "track-1"

    @pytest.mark.parametrize(
        "server_artist",
        ["Chairlift", "Air Supply"],
    )
    async def test_rejects_artist_substring(self, server_artist):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=[server_artist],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Air",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.is_not_found()

    @pytest.mark.parametrize(
        "artist",
        ["Earth, Wind & Fire", "AC/DC", "Simon & Garfunkel"],
    )
    async def test_accepts_full_artist_credit_equality(self, artist):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=[artist],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name=artist,
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.id == "track-1"

    @pytest.mark.parametrize(
        ("artist_name", "server_artists"),
        [
            ("Simon & Garfunkel", ["Garfunkel & Oates"]),
            ("Earth, Wind & Fire", ["Fire"]),
            ("AC/DC", ["DC"]),
        ],
    )
    async def test_rejects_artist_credit_parts_matching_server_parts(
        self, artist_name, server_artists
    ):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=server_artists,
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name=artist_name,
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.is_not_found()

    @pytest.mark.parametrize(
        ("artist_name", "server_artists"),
        [
            ("A feat. B", ["A"]),
            ("A", ["A & B"]),
            ("B", ["A & B"]),
            ("A & B", ["A", "B"]),
            ("A", ["A", "B"]),
        ],
    )
    async def test_accepts_shared_artist_credit_rule(self, artist_name, server_artists):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=server_artists,
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name=artist_name,
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.id == "track-1"

    async def test_accepts_complete_joined_credit_part_on_either_side(self):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele & Someone Else"],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.id == "track-1"

        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )
        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele feat. Someone Else",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.id == "track-1"

    async def test_prefers_strict_match_by_library_relative_path(self):
        provider = FakeProvider(
            [
                _make_track(
                    id="old",
                    path="/media/downloads/Artist/Album/Track.mp3",
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                ),
                _make_track(
                    id="new",
                    path="/media/downloads/Artist/Album/Track.flac",
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                ),
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
            path="Artist/Album/Track.flac",
        )

        assert result.id == "new"

    async def test_single_strict_match_respects_provider_path(self):
        def provider_for(path: str) -> FakeProvider:
            return FakeProvider(
                [
                    _make_track(
                        id="only",
                        path=path,
                        track_name="Hello",
                        album_name="25",
                        artists=["Adele"],
                        duration_ticks=295 * 10_000_000,
                    )
                ]
            )

        found = await find_track(
            provider=cast(
                MusicPlaylistProvider,
                provider_for("/media/downloads/Artist/Album/Track.flac"),
            ),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
            path="Artist/Album/Track.flac",
        )
        assert found.id == "only"

        missing = await find_track(
            provider=cast(
                MusicPlaylistProvider,
                provider_for("/media/downloads/Artist/Album/Other.flac"),
            ),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
            path="Artist/Album/Track.flac",
        )
        assert missing.is_not_found()

        no_provider_path = await find_track(
            provider=cast(MusicPlaylistProvider, provider_for("")),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
            path="Artist/Album/Track.flac",
        )
        assert no_provider_path.id == "only"

    async def test_path_match_normalizes_slashes_and_unicode(self):
        provider = FakeProvider(
            [
                _make_track(
                    id="other",
                    path="C:\\Music\\Other\\Album\\Café.flac",
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                ),
                _make_track(
                    id="new",
                    path="C:\\Music\\Artist\\Album\\Cafe\u0301.flac",
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                ),
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
            path="Artist/Album/Café.flac",
        )

        assert result.id == "new"

    async def test_ambiguous_strict_matches_return_not_found(self):
        provider = FakeProvider(
            [
                _make_track(
                    id="old",
                    path="/media/downloads/Artist/Album/Track.mp3",
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                ),
                _make_track(
                    id="new",
                    path="/media/downloads/Artist/Album/Track.flac",
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                ),
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )
        assert result.is_not_found()

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
            path="Other/Track.flac",
        )
        assert result.is_not_found()

    async def test_rejects_album_mismatch_when_both_known(self):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="Other Album",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.is_not_found()

    async def test_rejects_duration_mismatch_when_both_known(self):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=247 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
            strict=True,
        )

        assert result.is_not_found()

    async def test_non_strict_find_track_is_unchanged(self):
        provider = FakeProvider(
            [
                _make_track(
                    track_name="Hello",
                    album_name="25",
                    artists=["Adele"],
                    duration_ticks=295 * 10_000_000,
                )
            ]
        )

        result = await find_track(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Adele",
            track_name="Hello",
            album_name="25",
            year="",
            duration=295,
        )

        assert result.id == "track-1"


class TestIsTrackInProvider:
    async def test_returns_true_when_match_found(self):
        provider = FakeProvider(
            [
                ProviderTrack(
                    id="1",
                    track_name="Creep",
                    album_name="Pablo Honey",
                    artists=["Radiohead"],
                )
            ]
        )

        result = await is_track_in_provider(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Radiohead",
            track_name="Creep",
        )

        assert result is True

    async def test_returns_false_when_no_match(self):
        provider = FakeProvider([])

        result = await is_track_in_provider(
            provider=cast(MusicPlaylistProvider, provider),
            artist_name="Unknown",
            track_name="Unknown",
        )

        assert result is False
