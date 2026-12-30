import time
import uuid

from sqlmodel import Session

from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.upgrade_session import (
    INTERRUPTED_BY_RESTART_MESSAGE,
    create_upgrade_session,
    fail_interrupted_upgrade_sessions,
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

    def test_returns_newest_sessions_first(self, session: Session):
        first = create_upgrade_session(
            session, _make_upgrade_session(track_name="First")
        )
        time.sleep(0.01)
        second = create_upgrade_session(
            session, _make_upgrade_session(track_name="Second")
        )
        time.sleep(0.01)
        third = create_upgrade_session(
            session, _make_upgrade_session(track_name="Third")
        )

        result = get_upgrade_sessions(session, limit=2)

        assert [upgrade_session.id for upgrade_session in result] == [
            third.id,
            second.id,
        ]
        assert first.id not in [upgrade_session.id for upgrade_session in result]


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


class TestFailInterruptedUpgradeSessions:
    def test_marks_pending_and_downloading_failed(self, session: Session):
        pending = create_upgrade_session(
            session,
            _make_upgrade_session(status=UpgradeSessionStatus.pending),
        )
        downloading = create_upgrade_session(
            session,
            _make_upgrade_session(status=UpgradeSessionStatus.downloading),
        )
        completed = create_upgrade_session(
            session,
            _make_upgrade_session(status=UpgradeSessionStatus.completed),
        )
        failed = create_upgrade_session(
            session,
            _make_upgrade_session(
                status=UpgradeSessionStatus.failed,
                error_message="existing error",
            ),
        )

        count = fail_interrupted_upgrade_sessions(session)

        assert count == 2
        for upgrade_session in (pending, downloading):
            session.refresh(upgrade_session)
            assert upgrade_session.status == UpgradeSessionStatus.failed
            assert upgrade_session.finished_at is not None
            assert upgrade_session.error_message == INTERRUPTED_BY_RESTART_MESSAGE
        session.refresh(completed)
        assert completed.status == UpgradeSessionStatus.completed
        session.refresh(failed)
        assert failed.error_message == "existing error"
        assert fail_interrupted_upgrade_sessions(session) == 0
