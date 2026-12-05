"""可控时钟用法：接口拨表、X-Test-Now 头、生产关闭后整体 404。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx


async def test_clock_status_and_set(ctx):
    status = await ctx.client.get("/api/v1/_test/clock")
    assert status.status_code == 200
    assert status.json()["fixed"] is True
    assert datetime.fromisoformat(status.json()["now"]) == ctx.now

    target = datetime(2026, 4, 1, 0, 0, tzinfo=timezone.utc)
    set_response = await ctx.client.post("/api/v1/_test/clock", json={"now": target.isoformat()})
    assert set_response.status_code == 200
    assert datetime.fromisoformat(set_response.json()["now"]) == target


async def test_clock_advance_endpoint(ctx):
    before = datetime.fromisoformat((await ctx.client.get("/api/v1/_test/clock")).json()["now"])
    response = await ctx.client.post(
        "/api/v1/_test/clock/advance", json={"hours": 6 * 24 + 23, "minutes": 30}
    )
    assert response.status_code == 200
    assert datetime.fromisoformat(response.json()["now"]) == before + timedelta(
        hours=6 * 24 + 23, minutes=30
    )


async def test_clock_reset(ctx):
    response = await ctx.client.delete("/api/v1/_test/clock")
    assert response.status_code == 200
    assert response.json()["fixed"] is False
    status = await ctx.client.get("/api/v1/_test/clock")
    assert status.json()["fixed"] is False


async def test_x_test_now_header_drives_claim_time(ctx):
    """不拨进程时钟，只给单个请求带 X-Test-Now：claimed_at 就是头里的时间。"""
    fixed = datetime(2026, 5, 20, 10, 30, tzinfo=timezone.utc)
    response = await ctx.claim("pool-1", headers={"X-Test-Now": fixed.isoformat()})
    assert response.status_code == 200, response.text
    assert datetime.fromisoformat(response.json()["claimed_at"]) == fixed
    assert ctx.lead("pool-1").claimed_at == fixed


async def test_invalid_clock_header_rejected(ctx):
    response = await ctx.claim("pool-1", headers={"X-Test-Now": "yesterday-ish"})
    assert response.status_code == 422
    assert response.json()["code"] == "CLOCK_HEADER_INVALID"


async def test_test_clock_disabled_in_production(app_factory):
    app = app_factory(enable_test_clock=False, app_env="prod")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://prod.test") as client:
        status = await client.get("/api/v1/_test/clock")
        assert status.status_code == 404
        assert status.json()["code"] == "TEST_CLOCK_DISABLED"

        set_response = await client.post(
            "/api/v1/_test/clock", json={"now": datetime.now(timezone.utc).isoformat()}
        )
        assert set_response.status_code == 404

        # 生产环境即便带 X-Test-Now 也不会改变业务时间，按系统时间走。
        headers = {"X-Test-Now": "2000-01-01T00:00:00+00:00"}
        assert (await client.post("/api/v1/leads/none/claim", headers=headers)).status_code in {
            401,
            404,
            422,
        }
