"""跟进记录写入：只有电话 / 拜访 / 企业微信会刷新“有效跟进时间”。

回收任务判断是否过期只看 lead.last_effective_followup_at，系统自动消息
（auto_system，例如短信提醒回执）写进明细但不刷新该字段，所以 7 天后仍会被回收。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.errors import ApiError
from app.models import (
    EFFECTIVE_FOLLOWUP_KINDS,
    LEAD_STATUS_OWNED,
    FollowUp,
    Lead,
    SalesUser,
)


def record_followup(
    session: Session,
    *,
    lead_id: uuid.UUID,
    actor: SalesUser,
    kind: str,
    note: str | None,
    occurred_at: datetime,
    now: datetime,
) -> dict[str, Any]:
    if occurred_at > now:
        raise ApiError(422, "FOLLOWUP_TIME_IN_FUTURE", "跟进时间不能晚于当前时间。")

    lead = session.execute(
        lead_id_query(lead_id, actor.org_id).with_for_update()
    ).scalar_one_or_none()
    if lead is None:
        raise ApiError(404, "LEAD_NOT_FOUND", "线索不存在或不在当前组织内。")
    if lead.status != LEAD_STATUS_OWNED:
        raise ApiError(409, "LEAD_NOT_OWNED", "只有名下线索可以写跟进记录。")
    if lead.owner_id != actor.id:
        raise ApiError(403, "LEAD_NOT_MINE", "只能给自己名下的线索写跟进记录。")

    effective = kind in EFFECTIVE_FOLLOWUP_KINDS
    followup = FollowUp(
        org_id=lead.org_id,
        site_id=lead.site_id,
        lead_id=lead.id,
        kind=kind,
        effective=effective,
        occurred_at=occurred_at,
        note=note,
        created_at=now,
        created_by=str(actor.id),
        updated_at=now,
    )
    session.add(followup)

    if effective:
        previous = lead.last_effective_followup_at
        lead.last_effective_followup_at = max(previous, occurred_at) if previous else occurred_at
        lead.updated_at = now
        lead.version = (lead.version or 1) + 1
    session.commit()

    return {
        "followup_id": str(followup.id),
        "lead_id": str(lead.id),
        "kind": kind,
        "effective": effective,
        "occurred_at": occurred_at.isoformat(),
        "last_effective_followup_at": (
            lead.last_effective_followup_at.isoformat() if lead.last_effective_followup_at else None
        ),
    }


def lead_id_query(lead_id: uuid.UUID, org_id: uuid.UUID):
    from sqlalchemy import select

    return select(Lead).where(Lead.id == lead_id, Lead.org_id == org_id, Lead.deleted_at.is_(None))
