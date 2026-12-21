import uuid
from collections.abc import Sequence

from sqlmodel import desc, select

from db.models.upgrade_session import UpgradeSession, UpgradeSessionStatus
from db.session import SessionDep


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
