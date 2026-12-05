"""本单操作步骤的连续链路：一条用例按顺序跑完，逐步断言跨步骤状态。

前置：顾问 A 已在跟 29 条（线索-001…线索-029，今天刚跟过），公海 3 条
（线索-101…线索-103），主管 B 为 A 直属上级，时钟可控。

步骤与断言（与工单描述逐条对齐）：
1. A 领取公海线索-103 → 200，在跟 30 条；
2. 再领取线索-102 → 409 / LEAD_CLAIM_LIMIT，线索-102 仍在公海、计数仍 30；
3. 时钟拨到领取后 6 天 23 小时，运行回收任务 → 0 条被回收，线索-103 仍在 A 名下；
   期间给 29 条老线索补一条电话沟通（模拟业务员日常跟进）；
4. 时钟拨到 7 天 1 小时，再次运行回收任务 → 只有线索-103 回公海（owner 空、status=pool），
   回收记录 1 条，通知 2 条（A 与主管 B 各 1 条）；29 条有有效跟进的线索不被回收；
5. 同一批次重跑回收任务 → 不重复写记录、不重复发通知。
"""

from __future__ import annotations

from sqlalchemy import func, select

from app.models import LEAD_STATUS_OWNED, LEAD_STATUS_POOL, FollowUp, Lead, Notification, RecycleRecord

LEAD_30 = "pool-3"  # 线索-103（公海按进入时间排序，页面第一个就是它）
LEAD_31 = "pool-2"  # 线索-102
SEEDED_OWNED = 29


async def _owned_count(client, ctx) -> int:
    response = await client.get("/api/v1/me/claims", headers=ctx.headers())
    assert response.status_code == 200
    return response.json()["active_count"]


async def test_e2e_30th_31st_then_7day_recycle(e2e_ctx):
    ctx = e2e_ctx
    client = ctx.client
    lead_30 = ctx.seeded["leads"][LEAD_30].id
    lead_31 = ctx.seeded["leads"][LEAD_31].id

    # 0) 前置数据
    assert await _owned_count(client, ctx) == 29
    pool = (await client.get("/api/v1/pool", headers=ctx.headers())).json()
    assert pool["total"] == 3
    assert [item["name"] for item in pool["items"]] == ["线索-103", "线索-102", "线索-101"]

    # 1) 第 30 条：领取成功
    claimed = await ctx.claim(LEAD_30)
    assert claimed.status_code == 200, claimed.text
    assert claimed.json()["active_count"] == 30
    lead = ctx.lead(LEAD_30)
    assert lead.owner_id == ctx.actor_id
    assert lead.claimed_at == ctx.now

    # 2) 第 31 条：409 + LEAD_CLAIM_LIMIT，且线索-102 状态不变
    rejected = await ctx.claim(LEAD_31)
    assert rejected.status_code == 409, rejected.text
    body = rejected.json()
    assert body["code"] == "LEAD_CLAIM_LIMIT"
    assert body["limit"] == 30 and body["active_count"] == 30
    assert await _owned_count(client, ctx) == 30
    untouched = ctx.lead(LEAD_31)
    assert untouched.status == LEAD_STATUS_POOL
    assert untouched.owner_id is None
    assert untouched.claim_count == 0

    # 3) 领取后 6 天 23 小时：回收任务不回收
    await ctx.advance(hours=6 * 24 + 23)
    first_run = (await ctx.recycle(run_id="e2e-6d23h")).json()
    assert first_run["recycled"] == 0
    assert ctx.lead(LEAD_30).status == LEAD_STATUS_OWNED
    assert ctx.lead(LEAD_30).owner_id == ctx.actor_id
    assert await _owned_count(client, ctx) == 30
    assert ctx.records() == []
    assert ctx.notifications() == []

    # 模拟 A 在 6 天 23 小时这天把 29 条老线索都电话跟了一遍（有效跟进）
    for key in list(ctx.seeded["leads"]):
        if not key.startswith("owned-"):
            continue
        response = await ctx.followup(key, "phone", note="日常电话跟进（虚构）")
        assert response.status_code == 200, response.text
        assert response.json()["effective"] is True

    # 4) 领取后 7 天 1 小时：只有线索-103 被回收
    await ctx.advance(hours=2)
    second_run = (await ctx.recycle(run_id="e2e-7d1h")).json()
    assert second_run["recycled"] == 1
    assert second_run["records"][0]["lead_id"] == str(lead_30)
    assert second_run["notifications_created"] == 2

    recycled = ctx.lead(LEAD_30)
    assert recycled.status == LEAD_STATUS_POOL
    assert recycled.owner_id is None
    assert recycled.pool_entered_at == ctx.now
    assert recycled.pool_reason == "idle_no_effective_followup"

    # 29 条补过电话的线索还在名下（有效跟进不被回收）
    with ctx.db() as session:
        still_owned = session.execute(
            select(func.count())
            .select_from(Lead)
            .where(
                Lead.org_id == ctx.seeded["org_id"],
                Lead.owner_id == ctx.actor_id,
                Lead.status == LEAD_STATUS_OWNED,
            )
        ).scalar_one()
        phone_followups = session.execute(
            select(func.count())
            .select_from(FollowUp)
            .where(FollowUp.kind == "phone", FollowUp.effective.is_(True))
        ).scalar_one()
        records = session.execute(select(func.count()).select_from(RecycleRecord)).scalar_one()
        notes = session.execute(select(func.count()).select_from(Notification)).scalar_one()
    assert still_owned == SEEDED_OWNED
    assert phone_followups == SEEDED_OWNED
    assert records == 1
    assert notes == 2

    # 通知收件人：A 与主管 B 各 1 条
    with ctx.db() as session:
        recipients = list(
            session.execute(select(Notification.recipient_id)).scalars().all()
        )
    assert sorted(map(str, recipients)) == sorted([str(ctx.actor_id), str(ctx.supervisor_id)])

    # 公海恢复 3 条，线索-103 可再次被领取
    pool_after = (await client.get("/api/v1/pool", headers=ctx.headers())).json()
    assert pool_after["total"] == 3
    assert "线索-103" in {item["name"] for item in pool_after["items"]}

    # 5) 同批次重跑：不重复
    rerun = (await ctx.recycle(run_id="e2e-7d1h")).json()
    assert rerun["recycled"] == 0
    assert len(ctx.records()) == 1
    assert len(ctx.notifications()) == 2

    # 二次领取走通，claim_count 递增
    re_claim = await ctx.claim(LEAD_30)
    assert re_claim.status_code == 200, re_claim.text
    assert ctx.lead(LEAD_30).claim_count == 2
