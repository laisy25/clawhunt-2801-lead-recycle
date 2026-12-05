"""验收 4：回收通知（A 与主管各 1 条）与回收记录各 1 条，且带留痕。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from app.models import Notification, SalesUser


async def _claim_and_recycle(ctx, key: str = "pool-1"):
    assert (await ctx.claim(key)).status_code == 200
    await ctx.advance(hours=7 * 24 + 1)
    body = (await ctx.recycle()).json()
    assert body["recycled"] == 1
    return body


async def test_owner_and_supervisor_each_get_one(empty_ctx):
    body = await _claim_and_recycle(empty_ctx)
    lead_id = str(empty_ctx.seeded["leads"]["pool-1"].id)
    assert body["records"][0]["lead_id"] == lead_id

    notes = empty_ctx.notifications()
    assert len(notes) == 2

    by_recipient = {note.recipient_id: note for note in notes}
    assert set(by_recipient) == {empty_ctx.actor_id, empty_ctx.supervisor_id}

    owner_note = by_recipient[empty_ctx.actor_id]
    supervisor_note = by_recipient[empty_ctx.supervisor_id]
    for note in (owner_note, supervisor_note):
        assert note.kind == "lead_recycled"
        assert note.lead_id == empty_ctx.seeded["leads"]["pool-1"].id
        assert note.read_at is None
        assert note.created_at == empty_ctx.now
        assert "线索-101" in note.body
        assert "顾问 A" in note.body


async def test_notification_api_lists_each_side(empty_ctx):
    await _claim_and_recycle(empty_ctx)

    owner_view = await empty_ctx.client.get("/api/v1/notifications", headers=empty_ctx.headers())
    assert owner_view.status_code == 200
    assert owner_view.json()["total"] == 1
    assert owner_view.json()["items"][0]["recipient_id"] == str(empty_ctx.actor_id)

    supervisor_view = await empty_ctx.client.get(
        "/api/v1/notifications", headers=empty_ctx.headers(empty_ctx.supervisor_id)
    )
    assert supervisor_view.json()["total"] == 1
    assert supervisor_view.json()["items"][0]["recipient_id"] == str(empty_ctx.supervisor_id)


async def test_recycle_record_has_trace(empty_ctx):
    await _claim_and_recycle(empty_ctx)
    records = empty_ctx.records()
    assert len(records) == 1
    record = records[0]

    assert record.from_owner_id == empty_ctx.actor_id
    assert record.from_owner_name == "顾问 A"
    assert record.reason == "idle_no_effective_followup"
    assert record.claimed_at is not None
    assert record.followup_count == 0
    assert record.run_id
    assert record.recycled_at == empty_ctx.now
    assert record.idle_hours >= 168

    api = await empty_ctx.client.get("/api/v1/recycle-records", headers=empty_ctx.headers())
    assert api.status_code == 200
    assert api.json()["total"] == 1
    item = api.json()["items"][0]
    assert item["from_owner_name"] == "顾问 A"
    assert item["reason"] == "idle_no_effective_followup"


async def test_supervisor_falls_back_to_org_role(empty_ctx):
    """负责人没有直属上级时，按角色取本组织主管，仍然保证“A + 主管”各一条。"""
    with empty_ctx.db() as session:
        owner = session.get(SalesUser, empty_ctx.actor_id)
        owner.manager_id = None
        session.commit()

    await _claim_and_recycle(empty_ctx)
    notes = empty_ctx.notifications()
    recipients = {note.recipient_id for note in notes}
    assert recipients == {empty_ctx.actor_id, empty_ctx.supervisor_id}


async def test_no_duplicate_notification_per_recipient(empty_ctx):
    """同一条线索同一次回收，每个收件人恰好一条（dedup_key 唯一约束兜底）。"""
    await _claim_and_recycle(empty_ctx)
    again = (await empty_ctx.recycle()).json()
    assert again["recycled"] == 0

    with empty_ctx.db() as session:
        keys = list(session.execute(select(Notification.dedup_key)).scalars().all())
    assert len(keys) == len(set(keys)) == 2


async def test_notifications_have_created_at_now(empty_ctx):
    await _claim_and_recycle(empty_ctx)
    assert all(note.created_at == empty_ctx.now for note in empty_ctx.notifications())
    assert isinstance(empty_ctx.notifications()[0].created_at, datetime)
