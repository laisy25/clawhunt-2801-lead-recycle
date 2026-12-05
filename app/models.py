"""业务表定义：线索、跟进、回收记录、站内通知、销售账号。

统一约定：id(UUID)、org_id、site_id、created_at、created_by、updated_at、deleted_at（软删除）。
领取上限、7 天回收都只依赖这里的状态字段，便于回归用例直接断言库里的最终状态。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

LEAD_STATUS_POOL = "pool"
LEAD_STATUS_OWNED = "owned"
LEAD_STATUSES = (LEAD_STATUS_POOL, LEAD_STATUS_OWNED)

EFFECTIVE_FOLLOWUP_KINDS = ("phone", "visit", "wechat")
NON_EFFECTIVE_FOLLOWUP_KINDS = ("auto_system",)
FOLLOWUP_KINDS = EFFECTIVE_FOLLOWUP_KINDS + NON_EFFECTIVE_FOLLOWUP_KINDS

USER_ROLES = ("rep", "supervisor")

RECYCLE_REASON_IDLE = "idle_no_effective_followup"


class TimestampMixin:
    """业务表公共列。时间一律存 UTC（timestamptz）。"""

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(80), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SalesUser(TimestampMixin, Base):
    __tablename__ = "sales_user"

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False, default="rep")
    manager_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    email: Mapped[str | None] = mapped_column(String(160), nullable=True)

    __table_args__ = (
        CheckConstraint("role IN ('rep','supervisor')", name="ck_sales_user_role"),
        Index("ix_sales_user_org_role", "org_id", "role"),
    )


class Lead(TimestampMixin, Base):
    """线索主表。owner_id 为空 + status=pool 即“在公海”。"""

    __tablename__ = "lead"

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    company_name: Mapped[str] = mapped_column(String(160), nullable=False)
    source: Mapped[str] = mapped_column(String(40), nullable=False, default="event")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default=LEAD_STATUS_POOL)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 最近一次“有效跟进”的发生时间；电话/拜访/企业微信才刷新，系统自动消息不刷新。
    last_effective_followup_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    pool_entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pool_reason: Mapped[str | None] = mapped_column(String(48), nullable=True)
    claim_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __table_args__ = (
        CheckConstraint("status IN ('pool','owned')", name="ck_lead_status"),
        Index("ix_lead_org_status_owner", "org_id", "status", "owner_id"),
        Index("ix_lead_org_owner_claimed", "org_id", "owner_id", "claimed_at"),
        UniqueConstraint("org_id", "name", name="uq_lead_org_name"),
    )


class FollowUp(TimestampMixin, Base):
    """跟进记录。effective 由 kind 推导并在写入时固化，回收任务只认这个字段。"""

    __tablename__ = "follow_up"

    lead_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("lead.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    effective: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('phone','visit','wechat','auto_system')", name="ck_follow_up_kind"
        ),
        Index("ix_follow_up_lead_occurred", "lead_id", "occurred_at"),
        Index("ix_follow_up_lead_effective", "lead_id", "effective"),
    )


class RecycleRecord(TimestampMixin, Base):
    """回收留痕：一条线索一次回收恰好一条记录，(lead_id, run_id) 唯一保证任务重跑去重。"""

    __tablename__ = "recycle_record"

    lead_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("lead.id", ondelete="CASCADE"), nullable=False
    )
    from_owner_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    from_owner_name: Mapped[str] = mapped_column(String(80), nullable=False)
    recycled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_hours: Mapped[int] = mapped_column(Integer, nullable=False)
    last_effective_followup_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    followup_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reason: Mapped[str] = mapped_column(String(48), nullable=False, default=RECYCLE_REASON_IDLE)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("lead_id", "run_id", name="uq_recycle_lead_run"),
        Index("ix_recycle_org_recycled", "org_id", "recycled_at"),
        Index("ix_recycle_lead", "lead_id"),
    )


class Notification(TimestampMixin, Base):
    """站内通知：回收时给原负责人与主管各一条，dedup_key 兜住并发/重跑去重。"""

    __tablename__ = "notification"

    recipient_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    lead_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    dedup_key: Mapped[str] = mapped_column(String(160), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("dedup_key", name="uq_notification_dedup"),
        Index("ix_notification_recipient_created", "recipient_id", "created_at"),
        Index("ix_notification_lead", "lead_id"),
    )
