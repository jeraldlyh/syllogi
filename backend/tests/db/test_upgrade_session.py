import uuid

from sqlmodel import Session

from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.upgrade_session import (
    create_upgrade_session,
    get_active_upgrade_session,
    get_upgrade_session_by_id,
    get_upgrade_sessions,
    update_upgrade_session,
)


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


class TestCreateUpgradeSession:
    def test_create(self, session: Session):
        upgrade = _make_upgrade_session()
        result = create_upgrade_session(session, upgrade)

        assert result.id is not None

    def test_create_returns_object(self, session: Session):
        upgrade = _make_upgrade_session()
        result = create_upgrade_session(session, upgrade)
        assert result.artist_name == "Test Artist"


class TestGetUpgradeSessionById:
    def test_found(self, session: Session):
        upgrade = _make_upgrade_session()
        create_upgrade_session(session, upgrade)
        assert get_upgrade_session_by_id(session, upgrade.id) is not None

    def test_not_found(self, session: Session):
        assert get_upgrade_session_by_id(session, uuid.uuid4()) is None


class TestGetUpgradeSessions:
    def test_empty(self, session: Session):
        assert get_upgrade_sessions(session) == []

    def test_respects_limit(self, session: Session):
        for i in range(5):
            create_upgrade_session(
                session, _make_upgrade_session(track_name=f"Track {i}")
            )
        assert len(get_upgrade_sessions(session, limit=3)) == 3

    def test_default_limit(self, session: Session):
        for i in range(25):
            create_upgrade_session(
                session, _make_upgrade_session(track_name=f"Track {i}")
            )
        assert len(get_upgrade_sessions(session)) == 20


class TestUpdateUpgradeSession:
    def test_update(self, session: Session):
        upgrade = _make_upgrade_session()
        create_upgrade_session(session, upgrade)
        upgrade.status = UpgradeSessionStatus.completed
        updated = update_upgrade_session(session, upgrade)
        assert updated.status == UpgradeSessionStatus.completed


class TestGetActiveUpgradeSession:
    def test_returns_active_session_for_path(self, session: Session):
        path = "Artist/Album/Track.mp3"
        create_upgrade_session(
            session,
            _make_upgrade_session(path=path, status=UpgradeSessionStatus.completed),
        )
        create_upgrade_session(
            session,
            _make_upgrade_session(path=path, status=UpgradeSessionStatus.failed),
        )
        create_upgrade_session(
            session,
            _make_upgrade_session(
                path="Artist/Album/Other.mp3", status=UpgradeSessionStatus.pending
            ),
        )
        active = create_upgrade_session(
            session,
            _make_upgrade_session(path=path, status=UpgradeSessionStatus.downloading),
        )

        result = get_active_upgrade_session(session, path)

        assert result is not None
        assert result.id == active.id
