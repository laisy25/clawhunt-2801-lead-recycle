"""验收 2：7 天边界前后两次回收结果（6 天 23 小时仍归属，7 天 1 小时回收公海）。"""

from __future__ import annotations

from datetime import timedelta

from app.models import LEAD_STATUS_POOL


async def test_6d23h_still_owned(empty_ctx):
    """领取后 6 天 23 小时跑回收：线索仍在 A 名下，不产生记录与通知。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=6 * 24 + 23)

    response = await empty_ctx.recycle()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recycled"] == 0
    assert body["records"] == []
    assert body["notifications_created"] == 0

    lead = empty_ctx.lead("pool-1")
    assert lead.status == "owned"
    assert lead.owner_id == empty_ctx.actor_id
    assert empty_ctx.records() == []
    assert empty_ctx.notifications() == []


async def test_7d1h_recycled_to_pool(empty_ctx):
    """领取后 7 天 1 小时：owner 清空、status=pool，留 1 条回收记录 + 2 条通知。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=6 * 24 + 23)
    assert (await empty_ctx.recycle()).json()["recycled"] == 0

    await empty_ctx.advance(hours=2)  # 累计 7 天 1 小时
    response = await empty_ctx.recycle()
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recycled"] == 1
    assert body["notifications_created"] == 2
    assert body["idle_hours_threshold"] == 168

    lead = empty_ctx.lead("pool-1")
    assert lead.status == LEAD_STATUS_POOL
    assert lead.owner_id is None
    assert lead.claimed_at is not None  # 历史留痕不抹掉
    assert lead.pool_entered_at is not None
    assert lead.pool_reason == "idle_no_effective_followup"

    assert len(empty_ctx.records()) == 1
    record = empty_ctx.records()[0]
    assert record.lead_id == lead.id
    assert record.from_owner_id == empty_ctx.actor_id
    assert record.reason == "idle_no_effective_followup"
    assert record.idle_hours >= 168


async def test_boundary_exact_168h_recycles(empty_ctx):
    """契约边界：满 168 小时（含）即回收；167:59 还不回收。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=167, minutes=59)
    assert (await empty_ctx.recycle()).json()["recycled"] == 0
    assert empty_ctx.lead("pool-1").status == "owned"

    await empty_ctx.advance(minutes=1)
    assert (await empty_ctx.recycle()).json()["recycled"] == 1
    assert empty_ctx.lead("pool-1").status == LEAD_STATUS_POOL


async def test_recycle_only_touches_owned_leads(empty_ctx):
    """公海线索本来就没有负责人，回收任务不会给它们写记录。"""
    await empty_ctx.advance(hours=24 * 400)
    response = await empty_ctx.recycle()
    assert response.json()["recycled"] == 0
    assert empty_ctx.records() == []
    assert empty_ctx.notifications() == []


async def test_second_run_same_idempotency_key_does_not_duplicate(empty_ctx):
    """同一批次重跑（同一个 run_id）：不重复写记录/通知。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=7 * 24 + 5)

    first = await empty_ctx.recycle(run_id="batch-2026-03-09")
    assert first.json()["recycled"] == 1
    second = await empty_ctx.recycle(run_id="batch-2026-03-09")
    assert second.json()["recycled"] == 0
    assert second.json()["skipped_duplicate"] == 0

    assert len(empty_ctx.records()) == 1
    assert len(empty_ctx.notifications()) == 2


async def test_two_recycle_records_for_two_leads(empty_ctx):
    """两条过期线索同批回收：2 条记录 + 4 条通知，一一对应。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    assert (await empty_ctx.claim("pool-2")).status_code == 200
    await empty_ctx.advance(hours=7 * 24 + 1)

    body = (await empty_ctx.recycle()).json()
    assert body["recycled"] == 2
    assert body["notifications_created"] == 4
    assert len(empty_ctx.records()) == 2
    assert len(empty_ctx.notifications()) == 4

    per_recipient = {}
    for note in empty_ctx.notifications():
        per_recipient[note.recipient_id] = per_recipient.get(note.recipient_id, 0) + 1
    assert per_recipient == {empty_ctx.actor_id: 2, empty_ctx.supervisor_id: 2}


async def test_recycled_lead_can_be_claimed_again(empty_ctx):
    """回收回公海后可以再被领取（不是软删）。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=7 * 24 + 1)
    assert (await empty_ctx.recycle()).json()["recycled"] == 1

    again = await empty_ctx.claim("pool-1")
    assert again.status_code == 200, again.text
    lead = empty_ctx.lead("pool-1")
    assert lead.status == "owned"
    assert lead.owner_id == empty_ctx.actor_id
    assert lead.claim_count == 2


async def test_recycle_scan_cutoff_reported(empty_ctx):
    """运行摘要里给出 cutoff，便于排查“为什么这条没回收”。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=7 * 24 + 1)
    body = (await empty_ctx.recycle()).json()
    from datetime import datetime

    cutoff = datetime.fromisoformat(body["cutoff"])
    now = datetime.fromisoformat(body["now"])
    assert now - cutoff == timedelta(hours=168)
