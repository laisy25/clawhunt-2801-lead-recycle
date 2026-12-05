"""虚构种子数据：前台数据全部是编造的线索与企业名，不含任何真实个人信息。

默认场景（与本单前置数据一致）：
- 顾问 A 已在跟 29 条线索（status=owned，owner=A）
- 公海 3 条
- 主管 B 是 A 的直属上级；另有同组顾问 C 与另一个组织（用于越权/隔离用例）
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.models import LEAD_STATUS_OWNED, LEAD_STATUS_POOL, Lead, SalesUser

NS = uuid.UUID("2801f000-0000-4000-8000-000000002801")
ORG_ID = uuid.UUID("28010000-0000-4000-8000-000000000001")
SITE_ID = uuid.UUID("28010000-0000-4000-8000-000000000002")
USER_A_ID = uuid.UUID("28010000-0000-4000-8000-00000000000a")
USER_SUPERVISOR_ID = uuid.UUID("28010000-0000-4000-8000-00000000000b")
USER_C_ID = uuid.UUID("28010000-0000-4000-8000-00000000000c")
ORG_B_ID = uuid.UUID("28010000-0000-4000-8000-0000000000b1")
USER_B_ID = uuid.UUID("28010000-0000-4000-8000-0000000000b2")

COMPANIES = [
    "启明智造", "海岚供应链", "北辰精密", "云栖数据", "南岭新材",
    "远川物流", "衡山能源", "东篱农业", "青松医疗", "白鹭文创",
]


def _lead_name(index: int) -> str:
    return f"线索-{index:03d}"


def seed(
    session: Session,
    *,
    now: datetime,
    org_id: uuid.UUID = ORG_ID,
    site_id: uuid.UUID = SITE_ID,
    owned_count: int = 29,
    pool_count: int = 3,
    owned_claim_age_hours: float | None = None,
    owned_followup_offset_hours: float = 2.0,
) -> dict:
    supervisor = SalesUser(
        id=USER_SUPERVISOR_ID,
        org_id=org_id,
        site_id=site_id,
        name="主管 B",
        role="supervisor",
        created_at=now,
        created_by="seed",
        updated_at=now,
    )
    rep_a = SalesUser(
        id=USER_A_ID,
        org_id=org_id,
        site_id=site_id,
        name="顾问 A",
        role="rep",
        manager_id=supervisor.id,
        created_at=now,
        created_by="seed",
        updated_at=now,
    )
    rep_c = SalesUser(
        id=USER_C_ID,
        org_id=org_id,
        site_id=site_id,
        name="顾问 C",
        role="rep",
        manager_id=supervisor.id,
        created_at=now,
        created_by="seed",
        updated_at=now,
    )
    session.add_all([supervisor, rep_a, rep_c])

    other_user = SalesUser(
        id=USER_B_ID,
        org_id=ORG_B_ID,
        site_id=None,
        name="外部组织用户",
        role="rep",
        created_at=now,
        created_by="seed",
        updated_at=now,
    )
    session.add(other_user)

    leads: dict[str, Lead] = {}
    for i in range(1, owned_count + 1):
        if owned_claim_age_hours is None:
            claimed = now - timedelta(days=2, hours=i % 12)
            followed_up = claimed + timedelta(hours=2)
        else:
            claimed = now - timedelta(hours=owned_claim_age_hours)
            followed_up = min(
                claimed + timedelta(hours=owned_followup_offset_hours), now
            )
        lead = Lead(
            id=uuid.uuid5(NS, f"owned-{i}"),
            org_id=org_id,
            site_id=site_id,
            name=_lead_name(i),
            company_name=COMPANIES[i % len(COMPANIES)],
            source="event",
            status=LEAD_STATUS_OWNED,
            owner_id=USER_A_ID,
            claimed_at=claimed,
            last_effective_followup_at=followed_up,
            claim_count=1,
            created_at=claimed - timedelta(days=3),
            created_by="seed",
            updated_at=claimed,
        )
        leads[f"owned-{i}"] = lead
        session.add(lead)

    for j in range(1, pool_count + 1):
        lead = Lead(
            id=uuid.uuid5(NS, f"pool-{j}"),
            org_id=org_id,
            site_id=site_id,
            name=_lead_name(100 + j),
            company_name=COMPANIES[(j + 3) % len(COMPANIES)],
            source="event",
            status=LEAD_STATUS_POOL,
            owner_id=None,
            pool_entered_at=now - timedelta(days=10 + j),
            pool_reason="released",
            created_at=now - timedelta(days=20 + j),
            created_by="seed",
            updated_at=now - timedelta(days=10 + j),
        )
        leads[f"pool-{j}"] = lead
        session.add(lead)

    session.commit()
    return {
        "org_id": org_id,
        "site_id": site_id,
        "supervisor": supervisor,
        "actor": rep_a,
        "other_rep": rep_c,
        "other_org_actor": other_user,
        "leads": leads,
    }
