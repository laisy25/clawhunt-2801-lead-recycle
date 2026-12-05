"""验收 1：第 31 条领取返回 409 + LEAD_CLAIM_LIMIT，且不改动目标线索。"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.seed import seed


async def test_29_following_plus_one_claim_ok(ctx):
    """前置 29 条在跟：再领 1 条成功，计数到 30。"""
    response = await ctx.claim("pool-1")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["active_count"] == 30
    assert body["limit"] == 30
    assert body["idempotent_replay"] is False
    assert body["status"] == "owned"

    lead = ctx.lead("pool-1")
    assert lead.status == "owned"
    assert lead.owner_id == ctx.actor_id
    assert lead.claimed_at is not None


async def test_31st_claim_returns_409_lead_claim_limit(ctx):
    """第 31 条：409 + LEAD_CLAIM_LIMIT + 页面提示文案。"""
    first = await ctx.claim("pool-1")
    assert first.status_code == 200, first.text

    response = await ctx.claim("pool-2")
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "LEAD_CLAIM_LIMIT"
    assert body["limit"] == 30
    assert body["active_count"] == 30
    assert "已达上限" in body["message"]
    assert "30/30" in body["message"]


async def test_lead_untouched_after_rejected_claim(ctx):
    """被 409 拒掉的那条线索仍然是公海状态，没有半途写进去的 owner。"""
    assert (await ctx.claim("pool-1")).status_code == 200
    assert (await ctx.claim("pool-2")).status_code == 409

    lead = ctx.lead("pool-2")
    assert lead.status == "pool"
    assert lead.owner_id is None
    assert lead.claimed_at is None
    assert lead.claim_count == 0

    with ctx.db() as session:
        from sqlalchemy import func, select

        from app.models import LEAD_STATUS_OWNED, Lead

        owned = session.execute(
            select(func.count())
            .select_from(Lead)
            .where(
                Lead.owner_id == ctx.actor_id,
                Lead.org_id == ctx.seeded["org_id"],
                Lead.status == LEAD_STATUS_OWNED,
            )
        ).scalar_one()
    assert owned == 30


async def test_my_claims_endpoint_reports_limit(ctx):
    before = await ctx.client.get("/api/v1/me/claims", headers=ctx.headers())
    assert before.status_code == 200
    assert before.json() == {
        "actor_id": str(ctx.actor_id),
        "active_count": 29,
        "limit": 30,
        "reached_limit": False,
    }

    assert (await ctx.claim("pool-1")).status_code == 200
    after = await ctx.client.get("/api/v1/me/claims", headers=ctx.headers())
    assert after.json()["active_count"] == 30
    assert after.json()["reached_limit"] is True


async def test_other_rep_can_claim_under_limit(ctx):
    """上限是按人算的：顾问 C 手上 0 条，照常领。"""
    other = ctx.seeded["other_rep"]
    response = await ctx.claim("pool-2", actor_id=other.id)
    assert response.status_code == 200, response.text
    assert response.json()["active_count"] == 1
    assert ctx.lead("pool-2").owner_id == other.id


async def test_already_claimed_lead_returns_conflict(ctx):
    other = ctx.seeded["other_rep"]
    assert (await ctx.claim("pool-2", actor_id=other.id)).status_code == 200
    response = await ctx.claim("pool-2")
    assert response.status_code == 409
    assert response.json()["code"] == "LEAD_ALREADY_CLAIMED"


async def test_repeat_click_same_rep_is_idempotent(ctx):
    """同一个人重复点“领取”：幂等返回，不重复计数。"""
    first = await ctx.claim("pool-1")
    assert first.status_code == 200

    replay = await ctx.claim("pool-1")
    assert replay.status_code == 200, replay.text
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["active_count"] == 30
    assert ctx.lead("pool-1").claim_count == 1


async def test_claim_limit_is_configurable(engine):
    """上限走环境变量；换一份配置就是另一套上限，判定逻辑不分叉。"""
    settings = Settings(database_url=str(engine.url), claim_limit=30)
    app = create_app(settings, engine=engine)
    with app.state.session_factory() as session:
        seeded = seed(session, now=datetime(2026, 3, 2, 9, tzinfo=timezone.utc))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        headers = {"X-Actor-Id": str(seeded["actor"].id)}
        pool_lead = seeded["leads"]["pool-1"].id
        ok = await client.post(f"/api/v1/leads/{pool_lead}/claim", headers=headers)
        assert ok.status_code == 200
        rejected = await client.post(
            f"/api/v1/leads/{seeded['leads']['pool-2'].id}/claim", headers=headers
        )
        assert rejected.status_code == 409
        assert rejected.json()["code"] == "LEAD_CLAIM_LIMIT"


@pytest.mark.parametrize("bad_header", [None, "not-a-uuid"])
async def test_claim_requires_actor_header(ctx, bad_header):
    lead_id = ctx.seeded["leads"]["pool-1"].id
    headers = {} if bad_header is None else {"X-Actor-Id": bad_header}
    response = await ctx.client.post(f"/api/v1/leads/{lead_id}/claim", headers=headers)
    assert response.status_code == 401
    assert response.json()["code"] in {"ACTOR_REQUIRED", "ACTOR_INVALID"}
