import uuid
from collections.abc import Sequence

from sqlmodel import desc, select

from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.session import SessionDep
from lib.utils import get_now

INTERRUPTED_BY_RESTART_MESSAGE = "Interrupted by a server restart"


def create_upgrade_session(
    session: SessionDep, upgrade_session: UpgradeSession
) -> UpgradeSession:
    session.add(upgrade_session)
    session.commit()
    session.refresh(upgrade_session)
    return upgrade_session


def update_upgrade_session(
    session: SessionDep, upgrade_session: UpgradeSession
) -> UpgradeSession:
    upgrade_session = session.merge(upgrade_session)
    session.commit()
    session.refresh(upgrade_session)
    return upgrade_session


def get_upgrade_session_by_id(
    session: SessionDep, upgrade_session_id: uuid.UUID
) -> UpgradeSession | None:
    return session.get(UpgradeSession, upgrade_session_id)


def get_upgrade_sessions(
    session: SessionDep, limit: int = 20
) -> Sequence[UpgradeSession]:
    return session.exec(
        select(UpgradeSession).order_by(desc(UpgradeSession.created_at)).limit(limit)
    ).all()


def get_active_upgrade_session(session: SessionDep, path: str) -> UpgradeSession | None:
    return session.exec(
        select(UpgradeSession)
        .where(
            UpgradeSession.path == path,
            UpgradeSession.status.in_(
                [UpgradeSessionStatus.pending, UpgradeSessionStatus.downloading]
            ),
        )
        .order_by(desc(UpgradeSession.created_at))
        .limit(1)
    ).first()


def fail_interrupted_upgrade_sessions(session: SessionDep) -> int:
    """Mark pending/downloading upgrade sessions left behind by a restart as failed."""

    interrupted = session.exec(
        select(UpgradeSession).where(
            UpgradeSession.status.in_(
                [UpgradeSessionStatus.pending, UpgradeSessionStatus.downloading]
            )
        )
    ).all()

    if not interrupted:
        return 0

    for upgrade_session in interrupted:
        upgrade_session.status = UpgradeSessionStatus.failed
        upgrade_session.finished_at = get_now()
        upgrade_session.error_message = INTERRUPTED_BY_RESTART_MESSAGE

    session.commit()

    return len(interrupted)
