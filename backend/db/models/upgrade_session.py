import enum
import uuid
from datetime import datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlmodel import Field, SQLModel

from lib.mixin.metadata import TimestampMixin
from lib.mixin.serializer import SerializerMixin
from lib.utils import format_time_with_locale, get_now


class UpgradeSessionStatus(str, enum.Enum):
    pending = "pending"
    downloading = "downloading"
    completed = "completed"
    failed = "failed"


class UpgradeSession(TimestampMixin, SerializerMixin, SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, nullable=False)

    path: str = Field(max_length=1024, nullable=False, index=True)
    artist_name: str = Field(max_length=512, nullable=False)
    track_name: str = Field(max_length=512, nullable=False)
    album_name: str = Field(default="", max_length=512, nullable=False)

    status: UpgradeSessionStatus = Field(nullable=False, index=True)

    started_at: datetime = Field(
        default_factory=get_now,
        sa_type=cast(type[Any], sa.DateTime(timezone=True)),
        sa_column_kwargs={"server_default": sa.func.now()},
        nullable=False,
    )
    finished_at: datetime | None = Field(
        default=None,
        sa_type=cast(type[Any], sa.DateTime(timezone=True)),
        nullable=True,
    )

    error_message: str | None = Field(default=None, max_length=1024, nullable=True)
    restored_playlists: int = Field(default=0, nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": str(self.id),
            "path": self.path,
            "artist_name": self.artist_name,
            "track_name": self.track_name,
            "album_name": self.album_name,
            "status": self.status.value,
            "started_at": format_time_with_locale(self.started_at),
            "finished_at": format_time_with_locale(self.finished_at),
            "error_message": self.error_message,
            "restored_playlists": self.restored_playlists,
            "created_at": format_time_with_locale(self.created_at),
            "updated_at": format_time_with_locale(self.updated_at),
        }
