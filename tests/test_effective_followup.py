"""验收 3：有有效跟进（电话/拜访/企业微信）的线索不被回收；系统自动消息不算。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.models import LEAD_STATUS_POOL


@pytest.mark.parametrize("kind", ["phone", "visit", "wechat"])
async def test_effective_followup_prevents_recycle(empty_ctx, kind):
    """领取后第 3 天有有效跟进 → 7 天 1 小时时仍在 A 名下。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=3 * 24)

    followup = await empty_ctx.followup("pool-1", kind, note=f"虚构沟通记录（{kind}）")
    assert followup.status_code == 200, followup.text
    assert followup.json()["effective"] is True

    await empty_ctx.advance(hours=4 * 24 + 1)  # 距领取 7 天 1 小时，距最近有效跟进 4 天 1 小时
    body = (await empty_ctx.recycle()).json()
    assert body["recycled"] == 0
    lead = empty_ctx.lead("pool-1")
    assert lead.status == "owned"
    assert lead.owner_id == empty_ctx.actor_id
    assert lead.last_effective_followup_at is not None


async def test_effective_followup_shifts_window(empty_ctx):
    """有效跟进把 7 天窗口往后推：第 3 天的跟进让线索活到第 10 天。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=3 * 24)
    assert (await empty_ctx.followup("pool-1", "phone")).status_code == 200

    await empty_ctx.advance(hours=6 * 24 + 23)  # 距跟进 6 天 23 小时
    assert (await empty_ctx.recycle()).json()["recycled"] == 0
    assert empty_ctx.lead("pool-1").status == "owned"

    await empty_ctx.advance(hours=2)  # 距跟进 7 天 1 小时
    assert (await empty_ctx.recycle()).json()["recycled"] == 1
    assert empty_ctx.lead("pool-1").status == LEAD_STATUS_POOL


async def test_auto_system_message_does_not_count(empty_ctx):
    """系统自动消息（auto_system）不刷新有效跟进时间：7 天后照样回收。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=1)
    auto = await empty_ctx.followup("pool-1", "auto_system", note="短信回执：已送达")
    assert auto.status_code == 200
    assert auto.json()["effective"] is False
    assert empty_ctx.lead("pool-1").last_effective_followup_at is None

    await empty_ctx.advance(hours=7 * 24)
    body = (await empty_ctx.recycle()).json()
    assert body["recycled"] == 1
    assert empty_ctx.lead("pool-1").status == LEAD_STATUS_POOL


async def test_effective_followup_backdated_occurred_at(empty_ctx):
    """补录过去时间的有效跟进：以 occurred_at 为准，不是以写入时间为准。"""
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    claimed_at = empty_ctx.lead("pool-1").claimed_at
    await empty_ctx.advance(hours=5 * 24)

    backdated = claimed_at.replace(microsecond=0) + timedelta(days=1)
    response = await empty_ctx.followup("pool-1", "visit", occurred_at=backdated)
    assert response.status_code == 200, response.text

    await empty_ctx.advance(hours=2 * 24 + 1)  # 距领取 7 天 1 小时，距补录跟进 6 天 1 小时
    assert (await empty_ctx.recycle()).json()["recycled"] == 0

    await empty_ctx.advance(hours=24)  # 距补录跟进 7 天 1 小时
    assert (await empty_ctx.recycle()).json()["recycled"] == 1


async def test_future_followup_time_rejected(empty_ctx):
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    response = await empty_ctx.followup(
        "pool-1", "phone", occurred_at=empty_ctx.now + timedelta(hours=2)
    )
    assert response.status_code == 422
    assert response.json()["code"] == "FOLLOWUP_TIME_IN_FUTURE"


async def test_followup_on_pool_lead_rejected(empty_ctx):
    """公海线索还没有负责人，写不了跟进。"""
    response = await empty_ctx.followup("pool-2", "phone")
    assert response.status_code == 409
    assert response.json()["code"] == "LEAD_NOT_OWNED"


async def test_followup_by_other_rep_forbidden(empty_ctx):
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    other = empty_ctx.seeded["other_rep"]
    response = await empty_ctx.followup("pool-1", "phone", actor_id=other.id)
    assert response.status_code == 403
    assert response.json()["code"] == "LEAD_NOT_MINE"


async def test_unknown_followup_kind_rejected(empty_ctx):
    assert (await empty_ctx.claim("pool-1")).status_code == 200
    response = await empty_ctx.followup("pool-1", "email")
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"
