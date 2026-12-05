import enum
import uuid
from datetime import datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlmodel import Field, Relationship, SQLModel

from lib.mixin.metadata import TimestampMixin
from lib.mixin.serializer import SerializerMixin
from lib.utils import format_time_with_locale, get_now


class SyncProvider(str, enum.Enum):
    spotify = "spotify"
    youtube = "youtube"


class SyncStatus(str, enum.Enum):
    pending = "pending"
    in_progress = "in_progress"
    completed = "completed"
    failed = "failed"


class SyncSessionTrackType(str, enum.Enum):
    total = "total"
    new = "new"
    outdated = "outdated"
    missing = "missing"
    downloaded = "downloaded"


class Sync(TimestampMixin, SerializerMixin, SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)

    provider: SyncProvider = Field(nullable=False, index=True)

    playlist_id: str = Field(max_length=128, nullable=False, index=True)
    playlist_name: str = Field(default="", max_length=512, nullable=False)

    username: str = Field(default="", max_length=128, nullable=False, index=True)
    enable_sync: bool = Field(default=True, nullable=False)
    enable_download: bool = Field(default=True, nullable=False)
    is_public: bool = Field(default=False, nullable=False)
    cron_expression: str = Field(default="", max_length=128, nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "provider": self.provider.value,
            "playlist_id": self.playlist_id,
            "playlist_name": self.playlist_name,
            "username": self.username,
            "enable_sync": self.enable_sync,
            "enable_download": self.enable_download,
            "is_public": self.is_public,
            "cron_expression": self.cron_expression,
            "created_at": format_time_with_locale(self.created_at),
            "updated_at": format_time_with_locale(self.updated_at),
        }


class SyncSession(TimestampMixin, SerializerMixin, SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)

    provider: SyncProvider = Field(nullable=False, index=True)
    provider_playlist_id: str = Field(max_length=128, nullable=False, index=True)
    provider_playlist_name: str = Field(default="", max_length=512, nullable=False)

    target_user_id: str = Field(max_length=128, nullable=False, index=True)
    target_username: str = Field(default="", max_length=128, nullable=False)
    target_playlist_id: str = Field(max_length=128, nullable=False, index=True)
    target_playlist_name: str = Field(default="", max_length=512, nullable=False)

    started_at: datetime = Field(
        default=get_now(),
        sa_type=cast(type[Any], sa.DateTime(timezone=True)),
        sa_column_kwargs={"server_default": sa.func.now()},
        nullable=False,
    )
    finished_at: datetime = Field(
        default=get_now(),
        sa_type=cast(type[Any], sa.DateTime(timezone=True)),
        sa_column_kwargs={"server_default": sa.func.now()},
        nullable=False,
    )
    duration_seconds: int = Field(default=0, nullable=False)

    status: SyncStatus = Field(nullable=False)
    tracks: list["SyncSessionTrack"] = Relationship(back_populates="session")  # noqa: UP037

    error_message: str | None = Field(default=None, max_length=1024, nullable=True)

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "provider": self.provider.value,
            "provider_playlist_id": self.provider_playlist_id,
            "provider_playlist_name": self.provider_playlist_name,
            "target_user_id": self.target_user_id,
            "target_username": self.target_username,
            "target_playlist_id": self.target_playlist_id,
            "target_playlist_name": self.target_playlist_name,
            "started_at": format_time_with_locale(self.started_at),
            "finished_at": format_time_with_locale(self.finished_at),
            "duration_seconds": self.duration_seconds,
            "status": self.status,
            "error_message": self.error_message,
            "created_at": format_time_with_locale(self.created_at),
            "updated_at": format_time_with_locale(self.updated_at),
        }


class SyncSessionTrack(TimestampMixin, SerializerMixin, SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)

    sync_session_id: uuid.UUID = Field(
        foreign_key="syncsession.id", index=True, nullable=False
    )
    session: SyncSession = Relationship(back_populates="tracks")

    name: str = Field(max_length=512, nullable=False)
    type: SyncSessionTrackType = Field(nullable=False, index=True)
