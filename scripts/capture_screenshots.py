"""Playwright 截图：领取上限三张 + 7 天回收前后两张。

    python scripts/capture_screenshots.py

页面打的是真实后端（临时 PostgreSQL 16 + uvicorn），不是静态 mock 图；时钟通过
/api/v1/_test/clock 拨动，回收任务通过真实接口触发。
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.demo_env import demo_environment  # noqa: E402

SHOTS = ROOT / "evidence" / "screenshots"
MANIFEST: list[str] = []


def _goto(browser, env, name: str = "顾问 A"):
    page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
    url = f"{env.base_url}/workbench/?actor={env.actor_id}"
    if name:
        url += "&name=" + quote(name)
    page.goto(url, wait_until="networkidle")
    return page


def capture_claim_limit(browser) -> None:
    with demo_environment(port=8401, seed_owned=29, seed_pool=3) as env:
        page = _goto(browser, env)
        page.wait_for_selector('[data-testid="claim-button"]')

        assert page.locator('[data-testid="active-count"]').inner_text() == "29"
        assert page.locator('[data-testid="claim-limit"]').inner_text() == "30"
        assert "还可领取 1 条" in page.locator('[data-testid="limit-badge"]').inner_text()
        assert page.locator('[data-testid="my-leads-total"]').inner_text() == "29 条"

        page.screenshot(path=str(SHOTS / "01-pool-29-of-30.png"), full_page=True)
        MANIFEST.append(
            "01-pool-29-of-30.png\t公海列表页：A 名下 29/30，公海 3 条，领取按钮可点"
        )

        page.locator('[data-testid="claim-button"]').first.click()
        page.wait_for_selector('[data-testid="toast"].success', timeout=10000)
        page.wait_for_timeout(400)
        assert page.locator('[data-testid="active-count"]').inner_text() == "30"
        page.screenshot(path=str(SHOTS / "02-claim-30th-success.png"), full_page=True)
        MANIFEST.append(
            "02-claim-30th-success.png\t领取第 30 条成功：计数 30/30，提示“领取成功”，我的在跟变 30 条"
        )

        page.evaluate("document.getElementById('toast-layer').innerHTML = ''")
        page.wait_for_timeout(200)
        page.locator('[data-testid="claim-button"]').first.click()
        page.wait_for_selector('[data-testid="toast"].error', timeout=10000)
        page.wait_for_timeout(400)
        toast_text = page.locator('[data-testid="toast"].error').inner_text()
        assert "已达上限" in toast_text, toast_text
        page.screenshot(path=str(SHOTS / "03-claim-31st-limit-409.png"), full_page=True)
        MANIFEST.append(
            "03-claim-31st-limit-409.png\t第 31 条领取被拒（HTTP 409 / LEAD_CLAIM_LIMIT），"
            f"页面提示：{toast_text}"
        )

        client = httpx.Client(base_url=env.base_url, timeout=10.0, trust_env=False)
        probe = client.post(
            f"/api/v1/leads/{env.lead_ids['pool-1']}/claim",
            headers={"X-Actor-Id": env.actor_id},
        )
        pool = client.get("/api/v1/pool", headers={"X-Actor-Id": env.actor_id}).json()
        client.close()
        assert probe.status_code == 409, probe.text
        assert probe.json()["code"] == "LEAD_CLAIM_LIMIT"
        assert pool["total"] == 2, pool
        MANIFEST.append(
            f"接口复核：第 31 条 -> HTTP {probe.status_code} / {probe.json()['code']}；公海剩余 {pool['total']} 条"
        )
        page.close()


def capture_recycle(browser) -> None:
    with demo_environment(port=8401, seed_owned=0, seed_pool=3) as env:
        client = httpx.Client(base_url=env.base_url, timeout=10.0, trust_env=False)
        headers = {"X-Actor-Id": env.actor_id}
        lead = env.lead_ids["pool-1"]
        assert client.post(f"/api/v1/leads/{lead}/claim", headers=headers).status_code == 200

        # 领取后 6 天 23 小时：仍在名下
        assert (
            client.post("/api/v1/_test/clock/advance", json={"hours": 6 * 24 + 23}).status_code
            == 200
        )
        page = _goto(browser, env)
        page.wait_for_selector('[data-testid="my-lead-row"]')
        assert page.locator('[data-testid="my-leads-total"]').inner_text() == "1 条"
        my_lead = page.locator('[data-testid="my-lead-row"]').inner_text()
        assert "线索-101" in my_lead
        assert "167 小时" in my_lead, my_lead
        page.screenshot(path=str(SHOTS / "04-recycle-167h-still-owned.png"), full_page=True)
        MANIFEST.append(
            "04-recycle-167h-still-owned.png\t领取后 6 天 23 小时：线索-101 仍在 A 名下（已闲置 167 小时），公海 2 条"
        )

        # 7 天 1 小时：跑回收，回到公海 + 通知
        assert client.post("/api/v1/_test/clock/advance", json={"hours": 2}).status_code == 200
        run = client.post("/api/v1/recycle/run", json={}, headers=headers).json()
        assert run["recycled"] == 1, run
        assert run["notifications_created"] == 2, run
        client.close()

        page.reload(wait_until="networkidle")
        page.wait_for_selector('[data-testid="notification-row"]')
        assert page.locator('[data-testid="my-leads-total"]').inner_text() == "0 条"
        assert page.locator('[data-testid="pool-list"] [data-testid="pool-row"]').count() == 3
        notice = page.locator('[data-testid="notification-row"]').first.inner_text()
        assert "线索已回收至公海" in notice, notice
        screenshot = SHOTS / "05-recycle-168h-back-to-pool.png"
        page.screenshot(path=str(screenshot), full_page=True)
        MANIFEST.append(
            "05-recycle-168h-back-to-pool.png\t领取后 7 天 1 小时跑回收：线索-101 回到公海（owner 空、status=pool），"
            "我的在跟 0 条，A 收到 1 条回收通知，公海恢复 3 条"
        )
        page.close()


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        # 本机回环直连：绕开系统代理（环境里配了 HTTP(S)_PROXY）。
        browser = playwright.chromium.launch(
            headless=True, args=["--no-proxy-server", "--proxy-bypass-list=*"]
        )
        try:
            capture_claim_limit(browser)
            capture_recycle(browser)
        finally:
            browser.close()

    (SHOTS / "manifest.txt").write_text("\n".join(MANIFEST) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(MANIFEST))
    return 0


if __name__ == "__main__":
    sys.exit(main())
