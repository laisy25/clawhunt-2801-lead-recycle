"""Playwright 截图：公海页面、领取成功提示、第 31 条领取的“已达上限”提示。

    python scripts/capture_screenshots.py

页面打的是真实后端（临时 PostgreSQL 16 + uvicorn），不是静态 mock 图。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from scripts.demo_env import demo_environment  # noqa: E402

SHOTS = ROOT / "evidence" / "screenshots"


def main() -> int:
    SHOTS.mkdir(parents=True, exist_ok=True)
    manifest: list[str] = []
    with demo_environment(port=8401) as env:
        with sync_playwright() as playwright:
            # 本机回环直连：绕开系统代理（环境里配了 HTTP(S)_PROXY）。
            browser = playwright.chromium.launch(
                headless=True, args=["--no-proxy-server", "--proxy-bypass-list=*"]
            )
            page = browser.new_page(viewport={"width": 1280, "height": 860}, device_scale_factor=2)
            url = f"{env.base_url}/workbench/?actor={env.actor_id}&name=%E9%A1%BE%E9%97%AE%20A"
            page.goto(url, wait_until="networkidle")
            page.wait_for_selector('[data-testid="claim-button"]')

            badge = page.locator('[data-testid="limit-badge"]').inner_text()
            assert page.locator('[data-testid="active-count"]').inner_text() == "29"
            assert page.locator('[data-testid="claim-limit"]').inner_text() == "30"
            assert "还可领取 1 条" in badge, badge

            shot1 = SHOTS / "01-pool-29-of-30.png"
            page.screenshot(path=str(shot1), full_page=True)
            manifest.append(f"01-pool-29-of-30.png\t公海列表页：A 名下 29/30，公海 3 条，领取按钮可点")

            # 第 30 条：领取成功
            page.locator('[data-testid="claim-button"]').first.click()
            page.wait_for_selector('[data-testid="toast"].success', timeout=10000)
            page.wait_for_timeout(400)
            shot2 = SHOTS / "02-claim-30th-success.png"
            page.screenshot(path=str(shot2), full_page=True)
            assert page.locator('[data-testid="active-count"]').inner_text() == "30"
            manifest.append(f"02-claim-30th-success.png\t领取第 30 条成功：计数变 30/30，提示“领取成功”")

            # 清掉上一条提示，制造第 31 条领取 → 409 LEAD_CLAIM_LIMIT
            page.evaluate("document.getElementById('toast-layer').innerHTML = ''")
            page.wait_for_timeout(200)
            page.locator('[data-testid="claim-button"]').first.click()
            page.wait_for_selector('[data-testid="toast"].error', timeout=10000)
            page.wait_for_timeout(400)
            toast_text = page.locator('[data-testid="toast"].error').inner_text()
            assert "已达上限" in toast_text, toast_text
            shot3 = SHOTS / "03-claim-31st-limit-409.png"
            page.screenshot(path=str(shot3), full_page=True)
            manifest.append(
                "03-claim-31st-limit-409.png\t第 31 条领取被拒（HTTP 409 / LEAD_CLAIM_LIMIT），"
                f"页面提示：{toast_text}"
            )

            # 领满后接口侧核对：409 + 错误码，公海剩 2 条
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
            manifest.append(
                f"接口复核：第 31 条 -> HTTP {probe.status_code} / {probe.json()['code']}；公海剩余 {pool['total']} 条"
            )

            browser.close()

    (SHOTS / "manifest.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")
    print("\n".join(manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
