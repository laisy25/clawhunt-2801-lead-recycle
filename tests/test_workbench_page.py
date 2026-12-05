"""工作台页面契约：领取按钮在 409 时按 LEAD_CLAIM_LIMIT 渲染“已达上限”提示。"""

from __future__ import annotations


async def test_workbench_page_served(ctx):
    response = await ctx.client.get("/workbench/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    text = response.text
    assert "公海线索" in text
    assert "我的在跟" in text
    assert 'data-testid="claim-button"' not in text  # 按钮由 JS 渲染
    assert 'data-testid="limit-badge"' in text
    assert 'data-testid="my-lead-row"' not in text  # 在跟列表同样由 JS 渲染
    assert 'data-testid="notification-row"' not in text


async def test_workbench_assets_render_limit_prompt(ctx):
    script = await ctx.client.get("/workbench/app.js")
    assert script.status_code == 200
    code = script.text
    assert "LEAD_CLAIM_LIMIT" in code
    assert "已达上限" in code
    assert "/claim" in code
    assert "/me/leads" in code
    assert "/notifications" in code

    style = await ctx.client.get("/workbench/styles.css")
    assert style.status_code == 200
    assert ".toast.error" in style.text
    assert ".notice-row" in style.text


async def test_root_redirects_to_workbench(ctx):
    response = await ctx.client.get("/", follow_redirects=False)
    assert response.status_code in {307, 302}
    assert response.headers["location"].endswith("/workbench/")


async def test_workbench_missing_actor_param_is_visible(ctx):
    """页面自身也校验 actor 参数，避免把 401 误报成“没有公海线索”。"""
    script = await ctx.client.get("/workbench/app.js")
    assert "缺少 actor 参数" in script.text
