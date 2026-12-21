import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session
from starlette.background import BackgroundTasks

from db.models.library import LibraryTrack
from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.upgrade_session import create_upgrade_session, get_upgrade_session_by_id
from routes import library as library_routes
from routes.library import UpgradeTrackRequest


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
