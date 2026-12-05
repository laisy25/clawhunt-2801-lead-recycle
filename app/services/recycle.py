"""7 天未跟进回收任务。

判定：status='owned'、有负责人、且“最近有效活动时间”<= now - 168h 的线索回公海。
“最近有效活动时间”= max(claimed_at, last_effective_followup_at)；
电话/拜访/企业微信会刷新它，系统自动消息不会。

一次运行里，每条线索写 1 条回收记录（recycle_record），并给原负责人与主管各 1 条通知；
(lead_id, run_id) 唯一 —— 同一批次重跑不会再写第二遍。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    LEAD_STATUS_OWNED,
    LEAD_STATUS_POOL,
    RECYCLE_REASON_IDLE,
    FollowUp,
    Lead,
    RecycleRecord,
    SalesUser,
)
from app.services.notifications import notify_recycle


def _last_activity():
    return func.coalesce(Lead.last_effective_followup_at, Lead.claimed_at)


def run_recycle(
    session: Session,
    *,
    now: datetime,
    idle_hours: int,
    run_id: str,
    batch_size: int = 500,
    org_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    cutoff = now - timedelta(hours=idle_hours)

    stmt = (
        select(Lead)
        .where(
            Lead.status == LEAD_STATUS_OWNED,
            Lead.deleted_at.is_(None),
            Lead.owner_id.is_not(None),
            Lead.claimed_at.is_not(None),
            _last_activity() <= cutoff,
        )
        .order_by(_last_activity())
        .limit(batch_size)
    )
    if org_id is not None:
        stmt = stmt.where(Lead.org_id == org_id)
    # 多实例同时跑回收任务时，同一行只会被一个事务拿到；另一个跳过。
    stmt = stmt.with_for_update(skip_locked=True)

    leads = list(session.execute(stmt).scalars().all())

    records: list[dict[str, Any]] = []
    notifications_created: list[dict[str, Any]] = []
    skipped_duplicate = 0

    for lead in leads:
        existing = session.execute(
            select(RecycleRecord).where(
                RecycleRecord.lead_id == lead.id, RecycleRecord.run_id == run_id
            )
        ).scalar_one_or_none()
        if existing is not None:
            skipped_duplicate += 1
            continue

        owner = session.get(SalesUser, lead.owner_id) if lead.owner_id else None
        if owner is None:
            # 负责人账号已删或不存在，按系统回收处理，不留悬挂 owner。
            owner_name = "未知负责人"
        else:
            owner_name = owner.name

        last_activity = lead.last_effective_followup_at or lead.claimed_at or now
        idle = int((now - last_activity).total_seconds() // 3600)
        followup_count = int(
            session.execute(
                select(func.count())
                .select_from(FollowUp)
                .where(FollowUp.lead_id == lead.id)
            ).scalar_one()
        )

        record = RecycleRecord(
            org_id=lead.org_id,
            site_id=lead.site_id,
            lead_id=lead.id,
            from_owner_id=lead.owner_id,
            from_owner_name=owner_name,
            recycled_at=now,
            idle_hours=max(idle, idle_hours),
            last_effective_followup_at=lead.last_effective_followup_at,
            claimed_at=lead.claimed_at,
            followup_count=followup_count,
            reason=RECYCLE_REASON_IDLE,
            run_id=run_id,
            created_at=now,
            created_by="system:recycle",
            updated_at=now,
        )
        session.add(record)
        session.flush()

        lead.owner_id = None
        lead.status = LEAD_STATUS_POOL
        lead.pool_entered_at = now
        lead.pool_reason = RECYCLE_REASON_IDLE
        lead.updated_at = now
        lead.version = (lead.version or 1) + 1

        if owner is not None:
            created = notify_recycle(session, record=record, lead=lead, owner=owner, now=now)
            notifications_created.extend(created)

        records.append(
            {
                "recycle_record_id": str(record.id),
                "lead_id": str(lead.id),
                "from_owner_id": str(record.from_owner_id) if record.from_owner_id else None,
                "from_owner_name": record.from_owner_name,
                "idle_hours": record.idle_hours,
                "reason": record.reason,
            }
        )

    session.commit()

    return {
        "run_id": run_id,
        "now": now.isoformat(),
        "idle_hours_threshold": idle_hours,
        "cutoff": cutoff.isoformat(),
        "scanned": len(leads),
        "recycled": len(records),
        "skipped_duplicate": skipped_duplicate,
        "records": records,
        "notifications_created": len(notifications_created),
    }
