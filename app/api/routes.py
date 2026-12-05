"""HTTP 接口：公海列表、领取、跟进、回收任务、通知、回收记录、测试时钟。"""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_actor, get_clock, get_now, get_session, get_settings
from app.clock import Clock, ensure_utc
from app.config import Settings
from app.errors import ApiError
from app.models import (
    LEAD_STATUS_OWNED,
    LEAD_STATUS_POOL,
    FollowUp,
    Lead,
    Notification,
    RecycleRecord,
    SalesUser,
)
from app.schemas import ClockAdvance, ClockSet, FollowUpCreate, RecycleRunRequest
from app.services.claims import claim_lead, count_active
from app.services.followups import record_followup
from app.services.recycle import run_recycle

router = APIRouter(prefix="/api/v1")


def _uuid(value: str, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise ApiError(422, "ID_INVALID", f"{field} 不是合法 UUID。") from exc


@router.get("/me/claims")
def my_claims(
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> dict:
    active = count_active(session, actor.org_id, actor.id)
    return {
        "actor_id": str(actor.id),
        "active_count": active,
        "limit": settings.claim_limit,
        "reached_limit": active >= settings.claim_limit,
    }


@router.get("/me/leads")
def my_leads(
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
) -> dict:
    """当前业务员名下在跟的线索，用于工作台“我的在跟”区与回收前后对比截图。"""
    stmt = (
        select(Lead)
        .where(
            Lead.org_id == actor.org_id,
            Lead.owner_id == actor.id,
            Lead.status == LEAD_STATUS_OWNED,
            Lead.deleted_at.is_(None),
        )
        .order_by(Lead.claimed_at)
    )
    rows = list(session.execute(stmt).scalars().all())
    return {
        "total": len(rows),
        "items": [
            {
                "lead_id": str(lead.id),
                "name": lead.name,
                "company_name": lead.company_name,
                "claimed_at": lead.claimed_at.isoformat() if lead.claimed_at else None,
                "last_effective_followup_at": (
                    lead.last_effective_followup_at.isoformat()
                    if lead.last_effective_followup_at
                    else None
                ),
                "last_activity_at": (
                    lead.last_effective_followup_at or lead.claimed_at
                ).isoformat()
                if (lead.last_effective_followup_at or lead.claimed_at)
                else None,
                "idle_hours": int(
                    (
                        now - (lead.last_effective_followup_at or lead.claimed_at)
                    ).total_seconds()
                    // 3600
                )
                if (lead.last_effective_followup_at or lead.claimed_at)
                else None,
            }
            for lead in rows
        ],
    }


@router.get("/pool")
def pool_leads(
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
) -> dict:
    stmt = (
        select(Lead)
        .where(
            Lead.org_id == actor.org_id,
            Lead.status == LEAD_STATUS_POOL,
            Lead.deleted_at.is_(None),
        )
        .order_by(Lead.created_at)
    )
    leads = list(session.execute(stmt).scalars().all())
    return {
        "total": len(leads),
        "items": [
            {
                "lead_id": str(lead.id),
                "name": lead.name,
                "company_name": lead.company_name,
                "source": lead.source,
                "pool_entered_at": lead.pool_entered_at.isoformat() if lead.pool_entered_at else None,
            }
            for lead in leads
        ],
    }


@router.post("/leads/{lead_id}/claim")
def claim(
    lead_id: str,
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
    settings: Settings = Depends(get_settings),
) -> dict:
    return claim_lead(
        session, lead_id=_uuid(lead_id, "lead_id"), actor=actor, now=now, limit=settings.claim_limit
    )


@router.get("/leads/{lead_id}")
def lead_detail(
    lead_id: str,
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
) -> dict:
    lead = session.execute(
        select(Lead).where(
            Lead.id == _uuid(lead_id, "lead_id"),
            Lead.org_id == actor.org_id,
            Lead.deleted_at.is_(None),
        )
    ).scalar_one_or_none()
    if lead is None:
        raise ApiError(404, "LEAD_NOT_FOUND", "线索不存在或不在当前组织内。")
    return {
        "lead_id": str(lead.id),
        "name": lead.name,
        "status": lead.status,
        "owner_id": str(lead.owner_id) if lead.owner_id else None,
        "claimed_at": lead.claimed_at.isoformat() if lead.claimed_at else None,
        "last_effective_followup_at": (
            lead.last_effective_followup_at.isoformat() if lead.last_effective_followup_at else None
        ),
        "pool_entered_at": lead.pool_entered_at.isoformat() if lead.pool_entered_at else None,
        "pool_reason": lead.pool_reason,
        "claim_count": lead.claim_count,
        "version": lead.version,
    }


@router.post("/leads/{lead_id}/followups")
def create_followup(
    lead_id: str,
    payload: FollowUpCreate,
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
) -> dict:
    return record_followup(
        session,
        lead_id=_uuid(lead_id, "lead_id"),
        actor=actor,
        kind=payload.kind,
        note=payload.note,
        occurred_at=ensure_utc(payload.occurred_at) if payload.occurred_at else now,
        now=now,
    )


@router.post("/recycle/run")
def recycle_run(
    payload: RecycleRunRequest | None = None,
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
    now: datetime = Depends(get_now),
    settings: Settings = Depends(get_settings),
) -> dict:
    run_id = (payload.run_id if payload else None) or uuid.uuid4().hex
    batch_size = (payload.batch_size if payload else None) or settings.recycle_batch_size
    return run_recycle(
        session,
        now=now,
        idle_hours=settings.recycle_idle_hours,
        run_id=run_id,
        batch_size=batch_size,
        org_id=actor.org_id,
    )


@router.get("/notifications")
def notifications(
    recipient_id: str | None = None,
    unread_only: bool = False,
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
) -> dict:
    target = _uuid(recipient_id, "recipient_id") if recipient_id else actor.id
    stmt = (
        select(Notification)
        .where(
            Notification.org_id == actor.org_id,
            Notification.recipient_id == target,
            Notification.deleted_at.is_(None),
        )
        .order_by(Notification.created_at)
    )
    if unread_only:
        stmt = stmt.where(Notification.read_at.is_(None))
    rows = list(session.execute(stmt).scalars().all())
    return {
        "total": len(rows),
        "items": [
            {
                "notification_id": str(n.id),
                "recipient_id": str(n.recipient_id),
                "kind": n.kind,
                "title": n.title,
                "body": n.body,
                "lead_id": str(n.lead_id) if n.lead_id else None,
                "read_at": n.read_at.isoformat() if n.read_at else None,
                "created_at": n.created_at.isoformat(),
            }
            for n in rows
        ],
    }


@router.get("/recycle-records")
def recycle_records(
    lead_id: str | None = None,
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
) -> dict:
    stmt = (
        select(RecycleRecord)
        .where(RecycleRecord.org_id == actor.org_id, RecycleRecord.deleted_at.is_(None))
        .order_by(RecycleRecord.recycled_at)
    )
    if lead_id:
        stmt = stmt.where(RecycleRecord.lead_id == _uuid(lead_id, "lead_id"))
    rows = list(session.execute(stmt).scalars().all())
    return {
        "total": len(rows),
        "items": [
            {
                "recycle_record_id": str(r.id),
                "lead_id": str(r.lead_id),
                "from_owner_id": str(r.from_owner_id) if r.from_owner_id else None,
                "from_owner_name": r.from_owner_name,
                "recycled_at": r.recycled_at.isoformat(),
                "idle_hours": r.idle_hours,
                "reason": r.reason,
                "run_id": r.run_id,
            }
            for r in rows
        ],
    }


@router.get("/stats/summary")
def stats_summary(
    actor: SalesUser = Depends(get_actor),
    session: Session = Depends(get_session),
) -> dict:
    pool = int(
        session.execute(
            select(func.count())
            .select_from(Lead)
            .where(
                Lead.org_id == actor.org_id,
                Lead.status == LEAD_STATUS_POOL,
                Lead.deleted_at.is_(None),
            )
        ).scalar_one()
    )
    followups = int(
        session.execute(select(func.count()).select_from(FollowUp)).scalar_one()
    )
    recycled = int(
        session.execute(
            select(func.count())
            .select_from(RecycleRecord)
            .where(RecycleRecord.org_id == actor.org_id)
        ).scalar_one()
    )
    return {"pool_total": pool, "followup_total": followups, "recycle_total": recycled}


# --- 联调专用：可控时钟（ENABLE_TEST_CLOCK=0 时整体 404） ---------------------------------


@router.get("/_test/clock")
def clock_status(
    request: Request,
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    if not settings.enable_test_clock:
        raise ApiError(404, "TEST_CLOCK_DISABLED", "当前环境未开启可控时钟。")
    return {"enabled": True, "now": clock.now().isoformat(), "fixed": clock.fixed is not None}


@router.post("/_test/clock")
def clock_set(
    payload: ClockSet,
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    if not settings.enable_test_clock:
        raise ApiError(404, "TEST_CLOCK_DISABLED", "当前环境未开启可控时钟。")
    return {"now": clock.set(payload.now).isoformat(), "fixed": True}


@router.post("/_test/clock/advance")
def clock_advance(
    payload: ClockAdvance,
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    if not settings.enable_test_clock:
        raise ApiError(404, "TEST_CLOCK_DISABLED", "当前环境未开启可控时钟。")
    return {
        "now": clock.advance(
            hours=payload.hours, minutes=payload.minutes, seconds=payload.seconds
        ).isoformat(),
        "fixed": True,
    }


@router.delete("/_test/clock")
def clock_reset(
    settings: Settings = Depends(get_settings),
    clock: Clock = Depends(get_clock),
) -> dict:
    if not settings.enable_test_clock:
        raise ApiError(404, "TEST_CLOCK_DISABLED", "当前环境未开启可控时钟。")
    clock.reset()
    return {"fixed": False, "now": clock.now().isoformat()}
