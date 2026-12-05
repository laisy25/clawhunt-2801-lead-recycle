"""多组织隔离、软删除、错误体契约、健康检查。"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import update

from app.models import Lead


async def test_healthz(ctx):
    response = await ctx.client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_other_org_cannot_claim(ctx):
    """另一个组织的账号看不到、也领不到本组织的线索。"""
    other = ctx.seeded["other_org_actor"]
    response = await ctx.claim("pool-1", actor_id=other.id)
    assert response.status_code == 404
    assert response.json()["code"] == "LEAD_NOT_FOUND"
    assert ctx.lead("pool-1").status == "pool"


async def test_pool_listing_is_org_scoped(ctx):
    pool = await ctx.client.get("/api/v1/pool", headers=ctx.headers())
    assert pool.status_code == 200
    assert pool.json()["total"] == 3

    other = ctx.seeded["other_org_actor"]
    other_pool = await ctx.client.get("/api/v1/pool", headers=ctx.headers(other.id))
    assert other_pool.status_code == 200
    assert other_pool.json()["total"] == 0


async def test_soft_deleted_lead_is_not_claimable(ctx):
    with ctx.db() as session:
        session.execute(
            update(Lead)
            .where(Lead.id == ctx.seeded["leads"]["pool-1"].id)
            .values(deleted_at=datetime(2026, 3, 2, 8, 0, tzinfo=timezone.utc))
        )
        session.commit()

    response = await ctx.claim("pool-1")
    assert response.status_code == 404
    assert response.json()["code"] == "LEAD_NOT_FOUND"

    pool = await ctx.client.get("/api/v1/pool", headers=ctx.headers())
    assert pool.json()["total"] == 2


async def test_claim_limit_error_body_contract(ctx):
    """错误体固定含 code / message / limit / active_count，工作台据此渲染提示。"""
    assert (await ctx.claim("pool-1")).status_code == 200
    response = await ctx.claim("pool-2")
    assert response.status_code == 409
    body = response.json()
    assert set(body) >= {"code", "message", "limit", "active_count"}
    assert body["code"] == "LEAD_CLAIM_LIMIT"
    assert isinstance(body["limit"], int) and isinstance(body["active_count"], int)


async def test_claim_success_body_contract(ctx):
    response = await ctx.claim("pool-1")
    body = response.json()
    assert set(body) >= {
        "lead_id",
        "owner_id",
        "status",
        "claimed_at",
        "active_count",
        "limit",
        "idempotent_replay",
    }
    assert body["lead_id"] == str(ctx.seeded["leads"]["pool-1"].id)
    assert body["owner_id"] == str(ctx.actor_id)


async def test_recycle_run_body_contract(ctx):
    response = await ctx.recycle(run_id="contract-check")
    assert response.status_code == 200
    body = response.json()
    assert set(body) >= {
        "run_id",
        "now",
        "idle_hours_threshold",
        "cutoff",
        "scanned",
        "recycled",
        "records",
        "notifications_created",
    }
    assert body["run_id"] == "contract-check"
    assert body["idle_hours_threshold"] == 168


async def test_unknown_lead_returns_404(ctx):
    import uuid

    response = await ctx.client.post(
        f"/api/v1/leads/{uuid.uuid4()}/claim", headers=ctx.headers()
    )
    assert response.status_code == 404
    assert response.json()["code"] == "LEAD_NOT_FOUND"


async def test_my_leads_listing(ctx):
    """工作台“我的在跟”区：只列本人名下、未软删的线索，并给出闲置小时数。"""
    listing = await ctx.client.get("/api/v1/me/leads", headers=ctx.headers())
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 29
    item = body["items"][0]
    assert set(item) >= {
        "lead_id",
        "name",
        "claimed_at",
        "last_effective_followup_at",
        "last_activity_at",
        "idle_hours",
    }
    assert item["idle_hours"] >= 0

    # 领一条之后变成 30 条，且新线索出现在列表里
    claimed = await ctx.claim("pool-1")
    assert claimed.status_code == 200
    after = (await ctx.client.get("/api/v1/me/leads", headers=ctx.headers())).json()
    assert after["total"] == 30
    assert str(ctx.seeded["leads"]["pool-1"].id) in {i["lead_id"] for i in after["items"]}


async def test_lead_detail_shape(ctx):
    detail = await ctx.client.get(
        f"/api/v1/leads/{ctx.seeded['leads']['owned-1'].id}", headers=ctx.headers()
    )
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "owned"
    assert body["owner_id"] == str(ctx.actor_id)
    assert body["claim_count"] == 1
