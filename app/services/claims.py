"""领取公海线索：上限判定 + 并发安全 + 重复点击幂等。

判定规则：一个业务员当前“在跟”的线索数 = lead.org_id 相同、owner_id = 本人、
status = 'owned'、deleted_at 为空的行数。达到上限（默认 30）后再领取直接 409
LEAD_CLAIM_LIMIT，不改动目标线索。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.errors import ApiError, ClaimLimitExceeded
from app.models import LEAD_STATUS_OWNED, LEAD_STATUS_POOL, Lead, SalesUser


def _stable_lock_key(org_id: uuid.UUID, actor_id: uuid.UUID) -> int:
    digest = hashlib.blake2b(f"{org_id}:{actor_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


def _lock_actor(session: Session, org_id: uuid.UUID, actor_id: uuid.UUID) -> None:
    """同一业务员的并发领取串行化，避免两个请求同时读到 29 条而都放行。

    PostgreSQL 用事务级 advisory lock（随事务结束自动释放）；SQLite 没有行级/咨询锁，
    本地开发与单测不依赖它，并发用例在真 PG 上跑（tests/test_claim_concurrency_pg.py）。
    """
    if session.get_bind().dialect.name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(:key)"), {"key": _stable_lock_key(org_id, actor_id)}
        )


def count_active(session: Session, org_id: uuid.UUID, owner_id: uuid.UUID) -> int:
    stmt = (
        select(func.count())
        .select_from(Lead)
        .where(
            Lead.org_id == org_id,
            Lead.owner_id == owner_id,
            Lead.status == LEAD_STATUS_OWNED,
            Lead.deleted_at.is_(None),
        )
    )
    return int(session.execute(stmt).scalar_one())


def _load_lead_for_update(session: Session, lead_id: uuid.UUID, org_id: uuid.UUID) -> Lead | None:
    stmt = (
        select(Lead)
        .where(Lead.id == lead_id, Lead.org_id == org_id, Lead.deleted_at.is_(None))
        .with_for_update()
    )
    return session.execute(stmt).scalar_one_or_none()


def claim_lead(
    session: Session,
    *,
    lead_id: uuid.UUID,
    actor: SalesUser,
    now: datetime,
    limit: int,
) -> dict[str, Any]:
    lead = _load_lead_for_update(session, lead_id, actor.org_id)
    if lead is None:
        raise ApiError(404, "LEAD_NOT_FOUND", "线索不存在或不在当前组织内。")

    if lead.status == LEAD_STATUS_OWNED:
        # 同一个人重复点“领取”：按幂等成功返回，不重复计数。
        if lead.owner_id == actor.id:
            return {
                "lead_id": str(lead.id),
                "owner_id": str(actor.id),
                "status": lead.status,
                "claimed_at": lead.claimed_at.isoformat() if lead.claimed_at else None,
                "active_count": count_active(session, actor.org_id, actor.id),
                "limit": limit,
                "idempotent_replay": True,
            }
        raise ApiError(
            409,
            "LEAD_ALREADY_CLAIMED",
            "该线索已被其他业务员领取，请刷新列表后重试。",
            lead_id=str(lead.id),
        )

    # 先串行化“这个业务员”的领取，再做计数判定，顺序不能反。
    _lock_actor(session, actor.org_id, actor.id)
    active = count_active(session, actor.org_id, actor.id)
    if active >= limit:
        raise ClaimLimitExceeded(limit=limit, active_count=active)

    lead.owner_id = actor.id
    lead.status = LEAD_STATUS_OWNED
    lead.claimed_at = now
    lead.pool_entered_at = None
    lead.pool_reason = None
    lead.claim_count = (lead.claim_count or 0) + 1
    lead.version = (lead.version or 1) + 1
    lead.updated_at = now
    session.commit()

    return {
        "lead_id": str(lead.id),
        "owner_id": str(actor.id),
        "status": lead.status,
        "claimed_at": lead.claimed_at.isoformat(),
        "active_count": active + 1,
        "limit": limit,
        "idempotent_replay": False,
    }
