from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from starlette.background import BackgroundTasks

from db.models.library import LibraryTrack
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
    upgrade_result: bool = True,
):
    file_path = file_path or Path("/downloads/Artist/Album/Track.mp3")
    track = track or _make_library_track()
    upgrade = AsyncMock(return_value=upgrade_result)
    provider = MagicMock()
    provider.rescan_library = AsyncMock()
    sweep = MagicMock()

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
    monkeypatch.setattr(library_routes, "upgrade_track", upgrade)
    monkeypatch.setattr(
        library_routes, "get_provider", MagicMock(return_value=provider)
    )
    monkeypatch.setattr(library_routes, "trigger_library_sweep", sweep)

    return upgrade, provider, sweep


class TestUpgradeLibraryTrack:
    @pytest.mark.parametrize(
        ("file_format", "suffix"),
        [("flac", ".flac"), ("mp3", ".flac")],
    )
    async def test_rejects_already_lossless_track(
        self, monkeypatch, file_format, suffix
    ):
        track = _make_library_track(format=file_format)
        _patch_upgrade_route(
            monkeypatch,
            track=track,
            file_path=Path(f"/downloads/Artist/Album/Track{suffix}"),
        )

        with pytest.raises(HTTPException) as exc_info:
            library_routes._upgrade_library_track(
                item=UpgradeTrackRequest(path="Artist/Album/Track.flac"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "Track is already lossless"

    @pytest.mark.parametrize("missing", ["artist", "title"])
    async def test_rejects_track_missing_tags(self, monkeypatch, missing):
        track = _make_library_track(**{missing: ""})
        _patch_upgrade_route(monkeypatch, track=track)

        with pytest.raises(HTTPException) as exc_info:
            library_routes._upgrade_library_track(
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 422
        assert (
            exc_info.value.detail
            == "Track needs artist and title tags to search for an upgrade"
        )

    async def test_rejects_when_slskd_not_configured(self, monkeypatch):
        _patch_upgrade_route(monkeypatch, slskd_configured=False)

        with pytest.raises(HTTPException) as exc_info:
            library_routes._upgrade_library_track(
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.detail == "slskd is not configured"

    async def test_rejects_unreadable_track(self, monkeypatch):
        _patch_upgrade_route(monkeypatch, readable=False)

        with pytest.raises(HTTPException) as exc_info:
            library_routes._upgrade_library_track(
                item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
                background_tasks=BackgroundTasks(),
            )

        assert exc_info.value.status_code == 422

    async def test_schedules_upgrade_job(self, monkeypatch):
        track = _make_library_track()
        upgrade, provider, sweep = _patch_upgrade_route(monkeypatch, track=track)
        background_tasks = BackgroundTasks()

        response = library_routes._upgrade_library_track(
            item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
            background_tasks=background_tasks,
        )

        assert response == {"started": True, "path": "Artist/Album/Track.mp3"}
        upgrade.assert_not_awaited()

        await background_tasks()

        upgrade.assert_awaited_once_with(
            artist_name="Artist",
            track_name="Track",
            album_name="Album",
            duration=200,
            existing_path="/downloads/Artist/Album/Track.mp3",
        )
        provider.rescan_library.assert_awaited_once()
        sweep.assert_called_once_with(force=True)

    async def test_failed_upgrade_does_not_rescan_or_sweep(self, monkeypatch):
        upgrade, provider, sweep = _patch_upgrade_route(
            monkeypatch, upgrade_result=False
        )
        background_tasks = BackgroundTasks()

        library_routes._upgrade_library_track(
            item=UpgradeTrackRequest(path="Artist/Album/Track.mp3"),
            background_tasks=background_tasks,
        )
        await background_tasks()

        upgrade.assert_awaited_once()
        provider.rescan_library.assert_not_awaited()
        sweep.assert_not_called()
