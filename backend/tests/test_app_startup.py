from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

import app as app_module
from app import create_app
from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.upgrade_session import (
    INTERRUPTED_BY_RESTART_MESSAGE,
    create_upgrade_session,
)


@pytest.mark.parametrize("value", [None, ""])
def test_startup_requires_auth_secret_key(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("AUTH_SECRET_KEY", raising=False)
    else:
        monkeypatch.setenv("AUTH_SECRET_KEY", value)

    with (
        pytest.raises(ValueError, match="AUTH_SECRET_KEY"),
        TestClient(create_app()),
    ):
        pass


def test_startup_fails_interrupted_upgrade_sessions(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    pending = create_upgrade_session(
        session,
        UpgradeSession(
            path="Artist/Album/Track.mp3",
            artist_name="Artist",
            track_name="Track",
            album_name="Album",
            status=UpgradeSessionStatus.pending,
        ),
    )
    completed = create_upgrade_session(
        session,
        UpgradeSession(
            path="Artist/Album/Other.mp3",
            artist_name="Artist",
            track_name="Other",
            album_name="Album",
            status=UpgradeSessionStatus.completed,
        ),
    )

    @contextmanager
    def _isolated_session():
        yield session

    provider = MagicMock()
    monkeypatch.setattr(app_module, "get_isolated_session", _isolated_session)
    monkeypatch.setattr(app_module, "scheduler", MagicMock())
    monkeypatch.setattr(app_module, "get_provider", MagicMock(return_value=provider))
    monkeypatch.setattr(app_module, "wait_for_provider_ready", AsyncMock())
    monkeypatch.setattr(app_module, "ensure_navidrome_user", AsyncMock())
    monkeypatch.setattr(app_module, "create_cron_jobs", MagicMock())
    monkeypatch.setattr(app_module, "trigger_library_sweep", MagicMock())

    with TestClient(create_app()):
        pass

    session.refresh(pending)
    session.refresh(completed)
    assert pending.status == UpgradeSessionStatus.failed
    assert pending.finished_at is not None
    assert pending.error_message == INTERRUPTED_BY_RESTART_MESSAGE
    assert completed.status == UpgradeSessionStatus.completed
    session.close()
    engine.dispose()
