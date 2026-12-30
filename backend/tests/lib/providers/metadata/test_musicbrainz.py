import asyncio

import httpx
import pytest
import respx

from lib.providers.metadata.musicbrainz import MusicBrainzMetadataProvider
from tests.lib.providers.conftest import load_fixture


def _make_provider() -> MusicBrainzMetadataProvider:
    return MusicBrainzMetadataProvider()


async def _no_sleep(_delay: float) -> None:
    """Stand-in for asyncio.sleep so retry tests do not wait on the backoff."""


class TestGetArtistInfo:
    @respx.mock
    async def test_returns_artist(self):
        respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Test Artist")

        assert result is not None
        assert result.name == "Olivia Rodrigo"
        assert result.area == "United States"
        assert result.begin_area == "Murrieta"


class TestGetArtistTrack:
    @respx.mock
    async def test_returns_track(self):
        respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        result = await provider.get_artist_track(artist_name="IU", track_name="Track")

        assert result is not None
        assert result.artist_name == "IU"
        assert result.track_name == "Celebrity"
        assert result.duration_ms == 195000
        assert result.album_name == "LILAC"
        assert result.id == "52269c36-7694-4d96-ae3a-1b6ebc7fa945"


class TestSearchTracks:
    @respx.mock
    async def test_returns_tracks_matching_artist_and_track(self):
        respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        result = await provider.search_tracks(artist_name="IU", track_name="Celebrity")

        assert len(result) == 1
        assert result[0].artist_name == "IU"
        assert result[0].track_name == "Celebrity"
        assert result[0].duration_ms == 195000
        assert result[0].album_name == "LILAC"

    @respx.mock
    async def test_returns_tracks_by_track_name_only(self):
        respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        result = await provider.search_tracks(artist_name="", track_name="Celebrity")

        assert len(result) == 1
        assert result[0].artist_name == "IU"

    async def test_returns_empty_when_no_query(self):
        provider = _make_provider()
        result = await provider.search_tracks(artist_name="", track_name="")

        assert result == []

    @respx.mock
    async def test_returns_empty_when_no_matches(self):
        respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json={"recordings": []})
        )

        provider = _make_provider()
        result = await provider.search_tracks(artist_name="", track_name="Nobody")

        assert result == []

    @respx.mock
    async def test_populates_recording_fields(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        result = await provider.search_tracks(artist_name="IU", track_name="Celebrity")

        assert result[0].id
        assert result[0].get_year() == result[0].release_date.split("-")[0]
        assert route.called

    @respx.mock
    async def test_builds_release_clause_from_album_name(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        await provider.search_tracks(
            artist_name="IU", track_name="Celebrity", album_name="LILAC"
        )

        sent = route.calls.last.request.url.params["query"]

        assert 'recording:"Celebrity"' in sent
        assert 'artist:"IU"' in sent
        assert 'release:"LILAC"' in sent

    @respx.mock
    async def test_free_text_query_replaces_field_clauses(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        await provider.search_tracks(
            artist_name="IU", track_name="Celebrity", query="lilac iu"
        )

        assert route.calls.last.request.url.params["query"] == "lilac iu"

    @respx.mock
    async def test_escapes_lucene_operators_in_field_clauses(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        await provider.search_tracks(
            artist_name="AC/DC", track_name='10" Vinyl (Remix)'
        )

        sent = route.calls.last.request.url.params["query"]

        assert 'recording:"10\\" Vinyl \\(Remix\\)"' in sent
        assert 'artist:"AC\\/DC"' in sent

    @respx.mock
    async def test_leaves_the_free_text_query_unescaped(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/recording").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/recording"))
        )

        provider = _make_provider()
        await provider.search_tracks(query='recording:"Celebrity" AND artist:"IU"')

        sent = route.calls.last.request.url.params["query"]

        assert sent == 'recording:"Celebrity" AND artist:"IU"'


class TestGetAlbumInfo:
    @respx.mock
    async def test_returns_album(self):
        respx.get("https://api.brainzmash.cc/ws/2/release-group").mock(
            return_value=httpx.Response(
                200, json=load_fixture("musicbrainz/release-group")
            )
        )
        respx.get(
            "https://api.brainzmash.cc/ws/2/release/d1560bef-8a26-46c0-8102-f5fd5edb0fd2"
        ).mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/release"))
        )

        provider = _make_provider()
        result = await provider.get_album_info(
            artist_name="KARIHAXAT", album_name="Create a new release group"
        )

        assert result is not None
        assert result.artist_name == "KARIHAXAT"
        assert result.album_name == "Create a new release group"
        assert result.release_date == "2025-05-24"
        assert len(result.tracks) > 0
        for track in result.tracks:
            assert track.artist_name is not None
            assert track.track_name is not None
            assert track.duration_ms is not None
            assert track.disambiguation is not None
            assert track.album_name is not None


class TestGetArtistAlbums:
    @respx.mock
    async def test_returns_albums_newest_first(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/release-group").mock(
            return_value=httpx.Response(
                200, json=load_fixture("musicbrainz/release-groups")
            )
        )

        provider = _make_provider()
        result = await provider.get_artist_albums(artist_mbid="artist-mbid")

        assert route.calls.last.request.url.params["artist"] == "artist-mbid"
        assert len(result) == 25
        assert result[0].title == "Create a new release group"
        assert result[1].title == "Group"
        assert result[2].secondary_types == ["Compilation", "Soundtrack"]
        dates = [album.release_date for album in result]
        assert dates == sorted(dates, reverse=True)
        assert result[-1].release_date == ""

    @respx.mock
    async def test_maps_album_fields(self):
        respx.get("https://api.brainzmash.cc/ws/2/release-group").mock(
            return_value=httpx.Response(
                200, json=load_fixture("musicbrainz/release-groups")
            )
        )

        provider = _make_provider()
        result = await provider.get_artist_albums(artist_mbid="artist-mbid")

        newest = result[0].to_dict()
        assert newest["title"] == "Create a new release group"
        assert newest["type"] == "EP"
        assert newest["secondary_types"] == []
        assert newest["release_date"] == "2025-05-24"
        assert newest["year"] == "2025"
        assert (
            newest["image_url"]
            == "https://coverartarchive.org/release-group/4ac99850-1e56-4882-b12f-c602834b006b/front-250"
        )
        assert result[-1].to_dict()["year"] == ""
        assert all(album.title and album.id and album.image_url for album in result)

    @respx.mock
    async def test_returns_empty_when_no_matches(self):
        respx.get("https://api.brainzmash.cc/ws/2/release-group").mock(
            return_value=httpx.Response(
                200, json={"release-group-count": 0, "release-groups": []}
            )
        )

        provider = _make_provider()
        result = await provider.get_artist_albums(artist_mbid="artist-mbid")

        assert result == []


class TestGetArtistRecordingsAndAlbums:
    @respx.mock
    async def test_returns_inline_tracks_and_albums_without_browse(self):
        fixture = load_fixture("musicbrainz/recordings-with-release-groups")
        valid_recordings = [r for r in fixture["recordings"] if r.get("length")][:5]
        artist_route = respx.get(
            "https://api.brainzmash.cc/ws/2/artist/artist-mbid"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    **fixture,
                    "recordings": valid_recordings,
                    "release-groups": fixture["release-groups"][:2],
                },
            )
        )
        recording_browse_route = respx.get(
            "https://api.brainzmash.cc/ws/2/recording"
        ).mock(return_value=httpx.Response(200, json={"recordings": []}))
        release_group_browse_route = respx.get(
            "https://api.brainzmash.cc/ws/2/release-group"
        ).mock(return_value=httpx.Response(200, json={"release-groups": []}))

        provider = _make_provider()
        tracks, albums = await provider.get_artist_recordings_and_albums(
            artist_mbid="artist-mbid"
        )

        assert len(tracks) == 2
        assert {track.track_name for track in tracks} == {
            "1 step forward, 3 steps back",
            "21st Century Girls",
        }
        assert len(albums) == 2
        assert [album.title for album in albums] == ["GUTS", "SOUR"]
        assert artist_route.called
        assert not recording_browse_route.called
        assert not release_group_browse_route.called

    @respx.mock
    async def test_falls_back_to_browse_when_inline_hits_cap(self):
        fixture = load_fixture("musicbrainz/recordings-with-release-groups")
        valid_recordings = [r for r in fixture["recordings"] if r.get("length")][:5]
        artist_route = respx.get(
            "https://api.brainzmash.cc/ws/2/artist/artist-mbid"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    **fixture,
                    "recordings": valid_recordings,
                },
            )
        )
        recording_browse_route = respx.get(
            "https://api.brainzmash.cc/ws/2/recording"
        ).mock(return_value=httpx.Response(200, json={"recordings": []}))
        browse_route = respx.get("https://api.brainzmash.cc/ws/2/release-group").mock(
            return_value=httpx.Response(
                200,
                json={
                    "release-groups": [
                        {
                            "id": "browse-1",
                            "title": "Browse Only One",
                            "primary-type": "Album",
                            "first-release-date": "2030-01-01",
                        },
                        {
                            "id": "browse-2",
                            "title": "Browse Only Two",
                            "primary-type": "Album",
                            "first-release-date": "2029-01-01",
                        },
                    ],
                    "release-group-count": 2,
                },
            )
        )

        provider = _make_provider()
        tracks, albums = await provider.get_artist_recordings_and_albums(
            artist_mbid="artist-mbid"
        )

        assert artist_route.calls
        assert browse_route.calls
        assert not recording_browse_route.called
        assert len(tracks) == 2
        assert len(albums) == 2
        assert [album.title for album in albums] == [
            "Browse Only One",
            "Browse Only Two",
        ]
        assert all(album.title not in {"SOUR", "GUTS"} for album in albums)

    @respx.mock
    async def test_browses_recordings_when_inline_recording_cap_hit(self):
        fixture = load_fixture("musicbrainz/recordings-with-release-groups")
        artist_route = respx.get(
            "https://api.brainzmash.cc/ws/2/artist/artist-mbid"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    **fixture,
                    "release-groups": fixture["release-groups"][:2],
                },
            )
        )
        recording_browse_route = respx.get(
            "https://api.brainzmash.cc/ws/2/recording"
        ).mock(
            return_value=httpx.Response(
                200,
                json={
                    "recordings": [
                        {
                            "title": "Browse Track A",
                            "length": 111000,
                            "genres": [],
                        },
                        {
                            "title": "Browse Track B",
                            "length": 222000,
                            "genres": [],
                        },
                        {
                            "title": "Browse Track C",
                            "length": 333000,
                            "genres": [],
                        },
                    ]
                },
            )
        )
        release_group_browse_route = respx.get(
            "https://api.brainzmash.cc/ws/2/release-group"
        ).mock(return_value=httpx.Response(200, json={"release-groups": []}))

        provider = _make_provider()
        tracks, albums = await provider.get_artist_recordings_and_albums(
            artist_mbid="artist-mbid"
        )

        assert artist_route.calls
        assert recording_browse_route.calls
        assert not release_group_browse_route.called
        assert (
            recording_browse_route.calls.last.request.url.params["artist"]
            == "artist-mbid"
        )
        assert {track.track_name for track in tracks} == {
            "Browse Track A",
            "Browse Track B",
            "Browse Track C",
        }
        assert all(track.artist_name == "Olivia Rodrigo" for track in tracks)
        assert len(albums) == 2
        assert [album.title for album in albums] == ["GUTS", "SOUR"]


class TestSearchArtists:
    @respx.mock
    async def test_returns_multiple_artists(self):
        respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()
        result = await provider.search_artists(query="Olivia", limit=10)

        assert len(result) == 10
        assert result[0].name == "Olivia Rodrigo"
        assert all(artist.name for artist in result)

    @respx.mock
    async def test_returns_empty_when_no_matches(self):
        respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(200, json={"artists": []})
        )

        provider = _make_provider()
        result = await provider.search_artists(query="Nobody")

        assert result == []


class TestGetArtistAlias:
    @respx.mock
    async def test_returns_name(self):
        respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()
        result = await provider.get_artist_alias(artist_name="Olivia Rodrigo")

        assert result == "Olivia Rodrigo"


class TestBrainzmashFailover:
    @respx.mock
    async def test_uses_brainzmash_when_configured(self, monkeypatch):
        monkeypatch.setenv("BRAINZMASH_USER_AGENT", "syllogi/0.1.0 (brainzmash-test)")
        brainzmash_route = respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )
        musicbrainz_route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Test Artist")

        assert result is not None
        assert musicbrainz_route.called is False

        request = brainzmash_route.calls.last.request
        assert request.headers["User-Agent"] == "syllogi/0.1.0 (brainzmash-test)"
        assert request.url.params["fmt"] == "json"

    @respx.mock
    async def test_falls_back_when_brainzmash_rate_limited(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        brainzmash_route = respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(503)
        )
        musicbrainz_route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Olivia Rodrigo")

        assert result is not None
        assert brainzmash_route.call_count == 3
        assert musicbrainz_route.call_count == 1

    @respx.mock
    async def test_falls_back_on_connection_error(self, monkeypatch):
        brainzmash_route = respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            side_effect=httpx.ConnectError("unreachable")
        )
        musicbrainz_route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Olivia Rodrigo")

        assert result is not None
        assert brainzmash_route.call_count == 1
        assert musicbrainz_route.call_count == 1

    @respx.mock
    async def test_does_not_fail_over_on_client_error(self, monkeypatch):
        respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(400)
        )
        musicbrainz_route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            return_value=httpx.Response(200, json=load_fixture("musicbrainz/artist"))
        )

        provider = _make_provider()

        with pytest.raises(httpx.HTTPStatusError):
            await provider.get_artist_info(artist_name="Test Artist")

        assert musicbrainz_route.called is False

    @respx.mock
    async def test_returns_none_when_both_providers_fail(self, monkeypatch):
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        brainzmash_route = respx.get("https://api.brainzmash.cc/ws/2/artist").mock(
            return_value=httpx.Response(503)
        )
        musicbrainz_route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            return_value=httpx.Response(503)
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Olivia Rodrigo")

        assert result is None
        assert brainzmash_route.call_count == 3
        assert musicbrainz_route.call_count == 3


class TestGetRecordingReleases:
    @respx.mock
    async def test_deduplicates_and_caps_releases(self):
        releases = [
            {
                "id": f"rel-{index}",
                "title": f"Release {index}",
                "artist-credit": [{"name": "IU"}],
            }
            for index in range(8)
        ]
        releases.append({"id": "rel-0", "title": "Duplicate"})
        respx.get("https://api.brainzmash.cc/ws/2/recording/rec-1").mock(
            return_value=httpx.Response(200, json={"releases": releases})
        )

        provider = _make_provider()
        result = await provider.get_recording_releases("rec-1")

        assert len(result) == 6
        assert result[0] == {
            "id": "rel-0",
            "title": "Release 0",
            "artist_name": "IU",
        }
        assert len({release["id"] for release in result}) == 6

    @respx.mock
    async def test_searches_release_groups(self):
        route = respx.get("https://api.brainzmash.cc/ws/2/release-group").mock(
            return_value=httpx.Response(
                200, json=load_fixture("musicbrainz/release-groups")
            )
        )

        provider = _make_provider()
        result = await provider.search_release_groups(
            artist_name="IU", album_name="LILAC", limit=2
        )

        assert len(result) <= 2
        assert route.calls.last.request.url.params["query"] == (
            'release-group:"LILAC" AND artist:"IU"'
        )


class TestRateLimitRetry:
    @respx.mock
    async def test_retries_on_503(self, monkeypatch):
        monkeypatch.setenv("BRAINZMASH_URL", "")
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            side_effect=[
                httpx.Response(503, headers={"Retry-After": "1"}),
                httpx.Response(200, json=load_fixture("musicbrainz/artist")),
            ]
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Olivia Rodrigo")

        assert route.call_count == 2
        assert result is not None
        assert result.name == "Olivia Rodrigo"

    @respx.mock
    async def test_returns_none_after_exhausting_attempts(self, monkeypatch):
        monkeypatch.setenv("BRAINZMASH_URL", "")
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            return_value=httpx.Response(503)
        )

        provider = _make_provider()

        assert await provider.get_artist_info(artist_name="Olivia Rodrigo") is None
        assert route.call_count == 3

    @respx.mock
    async def test_retries_on_read_timeout(self, monkeypatch):
        monkeypatch.setenv("BRAINZMASH_URL", "")
        route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            side_effect=[
                httpx.ReadTimeout("timed out"),
                httpx.Response(200, json=load_fixture("musicbrainz/artist")),
            ]
        )

        provider = _make_provider()
        result = await provider.get_artist_info(artist_name="Olivia Rodrigo")

        assert route.call_count == 2
        assert result is not None

    @respx.mock
    async def test_returns_none_after_exhausting_timeout_attempts(self, monkeypatch):
        monkeypatch.setenv("BRAINZMASH_URL", "")
        route = respx.get("https://musicbrainz.org/ws/2/artist").mock(
            side_effect=httpx.ReadTimeout("timed out")
        )

        provider = _make_provider()

        assert await provider.get_artist_info(artist_name="Olivia Rodrigo") is None
        assert route.call_count == 3
