"""站内通知：回收时给原负责人与主管各一条，dedup_key 保证重跑/并发不重复。"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Lead, Notification, RecycleRecord, SalesUser


def resolve_supervisor(session: Session, owner: SalesUser) -> SalesUser | None:
    """主管优先取负责人直属上级；没有上级时取本组织第一个主管账号。"""
    if owner.manager_id:
        manager = session.get(SalesUser, owner.manager_id)
        if manager is not None and manager.deleted_at is None:
            return manager
    stmt = (
        select(SalesUser)
        .where(
            SalesUser.org_id == owner.org_id,
            SalesUser.role == "supervisor",
            SalesUser.deleted_at.is_(None),
        )
        .order_by(SalesUser.created_at)
        .limit(1)
    )
    return session.execute(stmt).scalar_one_or_none()


def _dedup_key(record: RecycleRecord, recipient_id: uuid.UUID) -> str:
    return f"recycle:{record.id}:{recipient_id}"


def _add_notification(
    session: Session,
    *,
    record: RecycleRecord,
    lead: Lead,
    recipient: SalesUser,
    now: datetime,
) -> Notification | None:
    key = _dedup_key(record, recipient.id)
    existing = session.execute(
        select(Notification.id).where(Notification.dedup_key == key)
    ).scalar_one_or_none()
    if existing is not None:
        return None
    notification = Notification(
        org_id=lead.org_id,
        site_id=lead.site_id,
        recipient_id=recipient.id,
        kind="lead_recycled",
        title="线索已回收至公海",
        body=(
            f"线索「{lead.name}」超过 7 天无有效跟进，已自动回收至公海，"
            f"原负责人：{record.from_owner_name}。"
        ),
        lead_id=lead.id,
        dedup_key=key,
        created_at=now,
        created_by="system:recycle",
        updated_at=now,
    )
    session.add(notification)
    return notification


def notify_recycle(
    session: Session,
    *,
    record: RecycleRecord,
    lead: Lead,
    owner: SalesUser,
    now: datetime,
) -> list[dict[str, Any]]:
    """给原负责人 + 主管各发一条；同一收件人只发一次。"""
    recipients: list[SalesUser] = [owner]
    supervisor = resolve_supervisor(session, owner)
    if supervisor is not None and supervisor.id != owner.id:
        recipients.append(supervisor)

    created: list[dict[str, Any]] = []
    for recipient in recipients:
        notification = _add_notification(
            session, record=record, lead=lead, recipient=recipient, now=now
        )
        if notification is not None:
            created.append(
                {
                    "notification_id": str(notification.id),
                    "recipient_id": str(recipient.id),
                    "kind": notification.kind,
                }
            )
    return created
