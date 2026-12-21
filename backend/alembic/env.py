# pyright: reportUnusedImport=false
from logging.config import fileConfig

from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

from alembic import context

load_dotenv()

from db.models.download_session import DownloadSession  # noqa: F401
from db.models.library import LibraryFolder, LibraryTrack  # noqa: F401
from db.models.music_server_user import MusicServerUser  # noqa: F401
from db.models.notification import Notification  # noqa: F401
from db.models.recommendation import (  # noqa: F401
    Recommendation,
    RecommendationSession,
    RecommendationSessionTrack,
)
from db.models.sync import Sync, SyncSession, SyncSessionTrack  # noqa: F401
from db.models.upgrade_session import UpgradeSession  # noqa: F401
from db.models.user import User  # noqa: F401
from db.models.user_session import UserSession  # noqa: F401
from db.session import get_connection_string

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_connection_string())
target_metadata = SQLModel.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
