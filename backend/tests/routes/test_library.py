import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session
from starlette.background import BackgroundTasks

from app import ApiResponseMiddleware
from db.models.library import LibraryTrack
from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.upgrade_session import create_upgrade_session, get_upgrade_session_by_id
from lib import cover_art as cover_lib
from lib.models.library import CoverArtCandidate
from routes import library as library_routes
from routes.library import UpdateCoverArtRequest, UpgradeTrackRequest


def _make_library_track(**overrides) -> LibraryTrack:
    values = {
        "path": "Artist/Album/Track.mp3",
        "filename": "Track.mp3",
        "directory": "Artist/Album",
        "format": "mp3",
        "title": "Track",
        "artist": "Artist",
        "album": "Album",
        "duration": 200,
    }
    values.update(overrides)
    return LibraryTrack(**values)


def _patch_upgrade_route(
    monkeypatch,
    *,
    track: LibraryTrack | None = None,
    readable: bool = True,
    file_path: Path | None = None,
    slskd_configured: bool = True,
    slskd_reachable: bool = True,
):
    file_path = file_path or Path("/downloads/Artist/Album/Track.mp3")
    track = track or _make_library_track()
    task = AsyncMock()
    provider = MagicMock()

    monkeypatch.setattr(
        library_routes, "resolve_library_path", MagicMock(return_value=file_path)
    )
    monkeypatch.setattr(
        library_routes,
        "read_library_track",
        MagicMock(return_value=(track, "") if readable else None),
    )
    monkeypatch.setattr(
        library_routes, "is_slskd_configured", MagicMock(return_value=slskd_configured)
    )
    monkeypatch.setattr(
        library_routes, "is_slskd_reachable", AsyncMock(return_value=slskd_reachable)
    )
    monkeypatch.setattr(library_routes, "upgrade_track_task", task)
    monkeypatch.setattr(
        library_routes, "get_provider", MagicMock(return_value=provider)
    )

    return task, provider


class TestUpgradeLibraryTrack:
    @pytest.mark.parametrize(
        ("file_format", "suffix"),
        [("flac", ".flac"), ("mp3", ".flac")],
    )
    async def test_rejects_already_lossless_track(
        self, monkeypatch, session: Session, file_format, suffix
    ):
        track = _make_library_track(format=file_format)
        _patch_upgrade_route(
            monkeypatch,
            track=track,
            file_path=Path(f"/downloads/Artist/Album/Track{suffix}"),
        )

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._upgrade_library_track(
                session=session,
                item=UpgradeTrackRequest(path="Artist/Album/Track.flac"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Track is already lossless"

    @pytest.mark.parametrize("missing", ["artist", "title"])
    async def test_rejects_track_missing_tags(
        self, monkeypatch, session: Session, missing
    ):
        track = _make_library_track(**{missing: ""})
        _patch_upgrade_route(monkeypatch, track=track)

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._upgrade_library_track(
                session=session,
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 422
        assert (
            exc_info.value.detail
            == "Track needs artist and title tags to search for an upgrade"
        )

    async def test_rejects_when_slskd_not_configured(
        self, monkeypatch, session: Session
    ):
        _patch_upgrade_route(monkeypatch, slskd_configured=False)

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._upgrade_library_track(
                session=session,
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "slskd is not configured"

    async def test_rejects_when_slskd_unreachable(self, monkeypatch, session: Session):
        task, _provider = _patch_upgrade_route(monkeypatch, slskd_reachable=False)
        background_tasks = BackgroundTasks()

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._upgrade_library_track(
                session=session,
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=background_tasks,
            )

        assert exc_info.value.status_code == 503
        assert exc_info.value.detail == "slskd is not reachable"
        assert library_routes._get_upgrade_sessions(session=session) == []
        assert len(background_tasks.tasks) == 0
        task.assert_not_awaited()

    async def test_rejects_unreadable_track(self, monkeypatch, session: Session):
        _patch_upgrade_route(monkeypatch, readable=False)

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._upgrade_library_track(
                session=session,
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 422

    async def test_schedules_upgrade_job(self, monkeypatch, session: Session):
        track = _make_library_track()
        task, provider = _patch_upgrade_route(monkeypatch, track=track)
        background_tasks = BackgroundTasks()

        response = await library_routes._upgrade_library_track(
            session=session,
            item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
            background_tasks=background_tasks,
        )

        assert response["status"] == "pending"
        assert response["path"] == "Artist/Album/Track.mp3"
        assert response["artist_name"] == "Artist"
        assert response["track_name"] == "Track"
        assert response["album_name"] == "Album"
        assert session.in_transaction() is False
        session_id = uuid.UUID(response["id"])
        stored = get_upgrade_session_by_id(session, session_id)
        assert stored is not None
        assert stored.status == UpgradeSessionStatus.pending
        task.assert_not_awaited()

        await background_tasks()

        task.assert_awaited_once_with(
            provider=provider,
            upgrade_session_id=session_id,
            existing_path="/downloads/Artist/Album/Track.mp3",
            duration=200,
        )

    async def test_second_request_returns_existing_active_session(
        self, monkeypatch, session: Session
    ):
        task, _provider = _patch_upgrade_route(monkeypatch)
        item = UpgradeTrackRequest(path="Artist/Album/Track.mp3")

        first = await library_routes._upgrade_library_track(
            session=session,
            item=item,
            background_tasks=BackgroundTasks(),
        )
        second_tasks = BackgroundTasks()
        second = await library_routes._upgrade_library_track(
            session=session,
            item=item,
            background_tasks=second_tasks,
        )

        assert second["id"] == first["id"]
        assert len(second_tasks.tasks) == 0
        assert len(library_routes._get_upgrade_sessions(session=session)) == 1
        task.assert_not_awaited()

    async def test_uses_canonical_track_path(self, monkeypatch, session: Session):
        track = _make_library_track(path="Artist/Album/Track.mp3")
        _patch_upgrade_route(monkeypatch, track=track)

        response = await library_routes._upgrade_library_track(
            session=session,
            item=UpgradeTrackRequest(path="Artist/Album/../Album/Track.mp3"),
            background_tasks=BackgroundTasks(),
        )
        stored = get_upgrade_session_by_id(session, uuid.UUID(response["id"]))

        assert response["path"] == "Artist/Album/Track.mp3"
        assert stored is not None
        assert stored.path == "Artist/Album/Track.mp3"

        second = await library_routes._upgrade_library_track(
            session=session,
            item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
            background_tasks=BackgroundTasks(),
        )
        assert second["id"] == response["id"]


def _create_session(session: Session, **overrides) -> UpgradeSession:
    defaults = {
        "path": "Artist/Album/Track.mp3",
        "artist_name": "Artist",
        "track_name": "Track",
        "album_name": "Album",
        "status": UpgradeSessionStatus.pending,
    }
    defaults.update(overrides)
    return create_upgrade_session(session, UpgradeSession(**defaults))


class TestGetUpgradeSessions:
    def test_lists_recent_sessions(self, session: Session):
        first = _create_session(session, path="Artist/Album/First.mp3")
        second = _create_session(session, path="Artist/Album/Second.mp3")

        result = library_routes._get_upgrade_sessions(session=session)

        assert {item["id"] for item in result} == {str(first.id), str(second.id)}
        assert all(item["status"] == "pending" for item in result)

    def test_respects_limit(self, session: Session):
        for i in range(3):
            _create_session(session, path=f"Artist/Album/Track{i}.mp3")

        result = library_routes._get_upgrade_sessions(session=session, limit=2)

        assert len(result) == 2

    def test_returns_empty_list(self, session: Session):
        assert library_routes._get_upgrade_sessions(session=session) == []


class TestGetUpgradeSession:
    def test_found(self, session: Session):
        upgrade_session = _create_session(session)

        result = library_routes._get_upgrade_session(
            session=session, upgrade_session_id=upgrade_session.id
        )

        assert result["id"] == str(upgrade_session.id)
        assert result["path"] == "Artist/Album/Track.mp3"

    def test_not_found(self, session: Session):
        with pytest.raises(HTTPException) as exc_info:
            library_routes._get_upgrade_session(
                session=session, upgrade_session_id=uuid.uuid4()
            )

        assert exc_info.value.status_code == 404


def _patch_cover_art_route(monkeypatch, *, file_path: Path | None = None):
    file_path = file_path or Path("/downloads/Artist/Album/Track.flac")
    write_cover_art = MagicMock()
    remove_cover_art = MagicMock()
    provider = MagicMock()
    provider.rescan_library = AsyncMock()

    monkeypatch.setattr(
        library_routes, "resolve_library_path", MagicMock(return_value=file_path)
    )
    monkeypatch.setattr(library_routes, "write_cover_art", write_cover_art)
    monkeypatch.setattr(library_routes, "remove_cover_art", remove_cover_art)
    monkeypatch.setattr(
        library_routes, "get_provider", MagicMock(return_value=provider)
    )

    return write_cover_art, remove_cover_art, provider


class TestGetLibraryCoverArt:
    def test_returns_raw_image(self, monkeypatch):
        monkeypatch.setattr(
            library_routes,
            "resolve_library_path",
            MagicMock(return_value=Path("/downloads/Artist/Track.flac")),
        )
        monkeypatch.setattr(
            library_routes,
            "read_cover_art",
            MagicMock(return_value=(b"\xff\xd8\xffdata", "image/jpeg")),
        )

        response = library_routes._get_library_cover_art(path="Artist/Track.flac")

        assert response.status_code == 200
        assert response.body == b"\xff\xd8\xffdata"
        assert response.media_type == "image/jpeg"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-content-type-options"] == "nosniff"

    def test_sniffs_mime_and_rejects_unsupported_image(self, monkeypatch):
        monkeypatch.setattr(
            library_routes,
            "resolve_library_path",
            MagicMock(return_value=Path("/downloads/Artist/Track.flac")),
        )
        monkeypatch.setattr(
            library_routes,
            "read_cover_art",
            MagicMock(return_value=(b"\x89PNG\r\n\x1a\ndata", "text/html")),
        )

        response = library_routes._get_library_cover_art(path="Artist/Track.flac")
        assert response.media_type == "image/png"
        assert response.headers["x-content-type-options"] == "nosniff"

        monkeypatch.setattr(
            library_routes,
            "read_cover_art",
            MagicMock(return_value=(b"<script>alert(1)</script>", "image/jpeg")),
        )

        with pytest.raises(HTTPException) as exc_info:
            library_routes._get_library_cover_art(path="Artist/Track.flac")

        assert exc_info.value.status_code == 404

    def test_returns_404_when_track_has_no_cover_art(self, monkeypatch):
        monkeypatch.setattr(
            library_routes,
            "resolve_library_path",
            MagicMock(return_value=Path("/downloads/Artist/Track.flac")),
        )
        monkeypatch.setattr(
            library_routes, "read_cover_art", MagicMock(return_value=None)
        )

        with pytest.raises(HTTPException) as exc_info:
            library_routes._get_library_cover_art(path="Artist/Track.flac")

        assert exc_info.value.status_code == 404

    def test_raw_image_passes_through_response_middleware(self, monkeypatch):
        app = FastAPI()
        app.add_middleware(ApiResponseMiddleware)
        app.include_router(library_routes.router, prefix="/api/library")
        monkeypatch.setattr(
            library_routes,
            "resolve_library_path",
            MagicMock(return_value=Path("/downloads/Artist/Track.flac")),
        )
        monkeypatch.setattr(
            library_routes,
            "read_cover_art",
            MagicMock(return_value=(b"\xff\xd8\xffdata", "image/jpeg")),
        )

        response = TestClient(app).get(
            "/api/library/cover-art", params={"path": "Artist/Track.flac"}
        )

        assert response.status_code == 200
        assert response.content == b"\xff\xd8\xffdata"
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "no-store"


class TestUpdateLibraryCoverArt:
    async def test_rejects_disallowed_host(self, monkeypatch):
        write_cover_art, _, _ = _patch_cover_art_route(monkeypatch)

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._update_library_cover_art(
                item=UpdateCoverArtRequest(
                    path="Artist/Album/Track.flac",
                    url="https://evil.example/cover.jpg",
                ),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Cover art URL host is not allowed"
        write_cover_art.assert_not_called()

    @respx.mock
    async def test_rejects_redirect_to_disallowed_host(self, monkeypatch):
        _patch_cover_art_route(monkeypatch)
        respx.get("https://coverartarchive.org/release/abc/front-1200").mock(
            return_value=httpx.Response(
                302, headers={"location": "https://evil.example/cover.jpg"}
            )
        )

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._update_library_cover_art(
                item=UpdateCoverArtRequest(
                    path="Artist/Album/Track.flac",
                    url="https://coverartarchive.org/release/abc/front-1200",
                ),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Cover art URL host is not allowed"

    @respx.mock
    async def test_rejects_non_image(self, monkeypatch):
        _patch_cover_art_route(monkeypatch)
        respx.get("https://coverartarchive.org/release/abc/front-1200").mock(
            return_value=httpx.Response(200, content=b"not an image")
        )

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._update_library_cover_art(
                item=UpdateCoverArtRequest(
                    path="Artist/Album/Track.flac",
                    url="https://coverartarchive.org/release/abc/front-1200",
                ),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Cover art must be a JPEG or PNG image"

    @respx.mock
    async def test_rejects_oversize_image(self, monkeypatch):
        write_cover_art, _, _ = _patch_cover_art_route(monkeypatch)
        monkeypatch.setattr(cover_lib, "MAX_COVER_ART_BYTES", 16)
        respx.get("https://coverartarchive.org/release/abc/front-1200").mock(
            return_value=httpx.Response(200, content=b"\xff\xd8\xff" + b"x" * 32)
        )

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._update_library_cover_art(
                item=UpdateCoverArtRequest(
                    path="Artist/Album/Track.flac",
                    url="https://coverartarchive.org/release/abc/front-1200",
                ),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 413
        write_cover_art.assert_not_called()

    @pytest.mark.parametrize(
        ("upstream_status", "expected_status", "detail"),
        [
            (404, 404, "Cover art not found"),
            (500, 502, "Cover art download failed"),
        ],
    )
    @respx.mock
    async def test_maps_upstream_errors(
        self, monkeypatch, upstream_status, expected_status, detail
    ):
        _patch_cover_art_route(monkeypatch)
        respx.get("https://coverartarchive.org/release/abc/front-1200").mock(
            return_value=httpx.Response(upstream_status)
        )

        with pytest.raises(HTTPException) as exc_info:
            await library_routes._update_library_cover_art(
                item=UpdateCoverArtRequest(
                    path="Artist/Album/Track.flac",
                    url="https://coverartarchive.org/release/abc/front-1200",
                ),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == expected_status
        assert exc_info.value.detail == detail

    @respx.mock
    async def test_writes_cover_art_and_schedules_rescan(self, monkeypatch):
        write_cover_art, _, provider = _patch_cover_art_route(monkeypatch)
        image = b"\x89PNG\r\n\x1a\ndata"
        respx.get("https://cdn-images.dzcdn.net/images/cover/abc/1000x1000.jpg").mock(
            return_value=httpx.Response(
                200, content=image, headers={"content-type": "text/plain"}
            )
        )
        background_tasks = BackgroundTasks()

        result = await library_routes._update_library_cover_art(
            item=UpdateCoverArtRequest(
                path="Artist/Album/Track.flac",
                url="https://cdn-images.dzcdn.net/images/cover/abc/1000x1000.jpg",
            ),
            background_tasks=background_tasks,
        )

        assert result == {"path": "Artist/Album/Track.flac", "has_cover_art": True}
        write_cover_art.assert_called_once_with(
            "/downloads/Artist/Album/Track.flac", image, "image/png"
        )
        provider.rescan_library.assert_not_awaited()

        await background_tasks()

        provider.rescan_library.assert_awaited_once()


class TestDeleteLibraryCoverArt:
    async def test_removes_cover_art_and_schedules_rescan(self, monkeypatch):
        _, remove_cover_art, provider = _patch_cover_art_route(monkeypatch)
        background_tasks = BackgroundTasks()

        result = library_routes._delete_library_cover_art(
            path="Artist/Album/Track.flac", background_tasks=background_tasks
        )

        assert result == {"path": "Artist/Album/Track.flac", "has_cover_art": False}
        remove_cover_art.assert_called_once_with("/downloads/Artist/Album/Track.flac")
        provider.rescan_library.assert_not_awaited()

        await background_tasks()

        provider.rescan_library.assert_awaited_once()


class TestGetCoverArtCandidates:
    @staticmethod
    def _patch_candidates(monkeypatch):
        search = AsyncMock(
            return_value=[
                CoverArtCandidate(
                    source="coverartarchive",
                    url="https://coverartarchive.org/release/rel-1/front-1200",
                    thumbnail_url="https://coverartarchive.org/release/rel-1/front-250",
                    title="Album",
                    artist_name="Artist",
                ),
                CoverArtCandidate(
                    source="deezer",
                    url="https://cdn-images.dzcdn.net/cover.jpg",
                    thumbnail_url="https://cdn-images.dzcdn.net/thumb.jpg",
                    title="Album",
                    artist_name="Artist",
                ),
            ]
        )
        monkeypatch.setattr(library_routes, "search_cover_art_candidates", search)
        return search

    async def test_returns_serialized_candidates(self, monkeypatch):
        search = self._patch_candidates(monkeypatch)

        result = await library_routes._get_cover_art_candidates(
            artist_name=" Artist ", album_name=" Album ", musicbrainz_id=" rec-1 "
        )

        search.assert_awaited_once_with(
            artist_name="Artist", album_name="Album", musicbrainz_id="rec-1"
        )
        assert result == [
            {
                "source": "coverartarchive",
                "url": "https://coverartarchive.org/release/rel-1/front-1200",
                "thumbnail_url": "https://coverartarchive.org/release/rel-1/front-250",
                "title": "Album",
                "artist_name": "Artist",
            },
            {
                "source": "deezer",
                "url": "https://cdn-images.dzcdn.net/cover.jpg",
                "thumbnail_url": "https://cdn-images.dzcdn.net/thumb.jpg",
                "title": "Album",
                "artist_name": "Artist",
            },
        ]

    async def test_rejects_missing_criteria(self):
        with pytest.raises(HTTPException) as exc_info:
            await library_routes._get_cover_art_candidates()

        assert exc_info.value.status_code == 400

    def test_candidates_route_is_not_shadowed(self, monkeypatch):
        search = self._patch_candidates(monkeypatch)
        app = FastAPI()
        app.include_router(library_routes.router, prefix="/api/library")

        response = TestClient(app).get(
            "/api/library/cover-art/candidates", params={"artist_name": "Artist"}
        )

        assert response.status_code == 200
        assert response.json()[0]["source"] == "coverartarchive"
        search.assert_awaited_once()


class TestGetLibraryTrackCoverArt:
    @pytest.mark.parametrize(
        ("cover_art", "expected"),
        [
            ((b"\xff\xd8\xffdata", "image/jpeg"), True),
            (None, False),
        ],
    )
    def test_reports_has_cover_art(
        self, monkeypatch, session: Session, cover_art, expected
    ):
        track = _make_library_track()
        monkeypatch.setattr(
            library_routes,
            "resolve_library_path",
            MagicMock(return_value=Path("/downloads/Artist/Album/Track.mp3")),
        )
        monkeypatch.setattr(
            library_routes, "read_library_track", MagicMock(return_value=(track, ""))
        )
        monkeypatch.setattr(library_routes, "upsert_tracks", MagicMock())
        monkeypatch.setattr(
            library_routes, "read_cover_art", MagicMock(return_value=cover_art)
        )

        result = library_routes._get_library_track(
            session=session, path="Artist/Album/Track.mp3"
        )

        assert result["has_cover_art"] is expected
