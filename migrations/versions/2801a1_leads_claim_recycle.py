"""工单 2801 初始迁移：线索（公海/在跟）、跟进、回收记录、通知、销售账号。

Revision ID: 2801a1
Revises:
Create Date: 2026-12-06

要点：
- 统一业务列 id/org_id/site_id/created_at/created_by/updated_at/deleted_at（软删除）。
- checkpoint 约束（CHECK）落在库上，脏状态写不进来。
- 回收任务的候选查询有表达式索引 `(COALESCE(last_effective_followup_at, claimed_at))`，
  百万级线索下按“最近有效活动时间”扫过期记录不会全表扫。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "2801a1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sales_user",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("manager_id", sa.Uuid(), nullable=True),
        sa.Column("email", sa.String(length=160), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('rep','supervisor')", name="ck_sales_user_role"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_sales_user_org_id"), "sales_user", ["org_id"], unique=False)
    op.create_index("ix_sales_user_org_role", "sales_user", ["org_id", "role"], unique=False)

    op.create_table(
        "lead",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("company_name", sa.String(length=160), nullable=False),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_effective_followup_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pool_entered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("pool_reason", sa.String(length=48), nullable=True),
        sa.Column("claim_count", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pool','owned')", name="ck_lead_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "name", name="uq_lead_org_name"),
    )
    op.create_index(op.f("ix_lead_org_id"), "lead", ["org_id"], unique=False)
    op.create_index("ix_lead_org_status_owner", "lead", ["org_id", "status", "owner_id"], unique=False)
    op.create_index("ix_lead_org_owner_claimed", "lead", ["org_id", "owner_id", "claimed_at"], unique=False)
    # 回收任务扫描：只关心还在跟的线索，按“最近有效活动时间”排序取过期行。
    op.execute(
        "CREATE INDEX ix_lead_recycle_due ON lead "
        "((COALESCE(last_effective_followup_at, claimed_at))) "
        "WHERE status = 'owned' AND deleted_at IS NULL"
    )

    op.create_table(
        "follow_up",
        sa.Column("lead_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("effective", sa.Boolean(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('phone','visit','wechat','auto_system')", name="ck_follow_up_kind"),
        sa.ForeignKeyConstraint(["lead_id"], ["lead.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_follow_up_lead_occurred", "follow_up", ["lead_id", "occurred_at"], unique=False)
    op.create_index("ix_follow_up_lead_effective", "follow_up", ["lead_id", "effective"], unique=False)
    op.create_index(op.f("ix_follow_up_org_id"), "follow_up", ["org_id"], unique=False)

    op.create_table(
        "recycle_record",
        sa.Column("lead_id", sa.Uuid(), nullable=False),
        sa.Column("from_owner_id", sa.Uuid(), nullable=True),
        sa.Column("from_owner_name", sa.String(length=80), nullable=False),
        sa.Column("recycled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idle_hours", sa.Integer(), nullable=False),
        sa.Column("last_effective_followup_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("followup_count", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=48), nullable=False),
        sa.Column("run_id", sa.String(length=64), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["lead_id"], ["lead.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("lead_id", "run_id", name="uq_recycle_lead_run"),
    )
    op.create_index("ix_recycle_org_recycled", "recycle_record", ["org_id", "recycled_at"], unique=False)
    op.create_index("ix_recycle_lead", "recycle_record", ["lead_id"], unique=False)
    op.create_index(op.f("ix_recycle_record_org_id"), "recycle_record", ["org_id"], unique=False)

    op.create_table(
        "notification",
        sa.Column("recipient_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("lead_id", sa.Uuid(), nullable=True),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=80), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key", name="uq_notification_dedup"),
    )
    op.create_index("ix_notification_recipient_created", "notification", ["recipient_id", "created_at"], unique=False)
    op.create_index("ix_notification_lead", "notification", ["lead_id"], unique=False)
    op.create_index(op.f("ix_notification_org_id"), "notification", ["org_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_notification_org_id"), table_name="notification")
    op.drop_index("ix_notification_lead", table_name="notification")
    op.drop_index("ix_notification_recipient_created", table_name="notification")
    op.drop_table("notification")

    op.drop_index(op.f("ix_recycle_record_org_id"), table_name="recycle_record")
    op.drop_index("ix_recycle_lead", table_name="recycle_record")
    op.drop_index("ix_recycle_org_recycled", table_name="recycle_record")
    op.drop_table("recycle_record")

    op.drop_index(op.f("ix_follow_up_org_id"), table_name="follow_up")
    op.drop_index("ix_follow_up_lead_effective", table_name="follow_up")
    op.drop_index("ix_follow_up_lead_occurred", table_name="follow_up")
    op.drop_table("follow_up")

    op.execute("DROP INDEX ix_lead_recycle_due")
    op.drop_index("ix_lead_org_owner_claimed", table_name="lead")
    op.drop_index("ix_lead_org_status_owner", table_name="lead")
    op.drop_index(op.f("ix_lead_org_id"), table_name="lead")
    op.drop_table("lead")

    op.drop_index("ix_sales_user_org_role", table_name="sales_user")
    op.drop_index(op.f("ix_sales_user_org_id"), table_name="sales_user")
    op.drop_table("sales_user")
