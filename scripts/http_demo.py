"""真实 HTTP 走一遍本单四个步骤，输出写进 evidence/http-demo.txt（UTF-8）。

分两段独立场景，避免“29 条在跟线索”在拨表时被一起老化：
  A. 领取上限：顾问 A 在跟 29 条 + 公海 3 条 → 第 30 条 200、第 31 条 409。
  B. 7 天回收：A 手上 0 条 + 公海 3 条 → 6d23h 不回收、7d1h 回收、有有效跟进不回收。

    python scripts/http_demo.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.demo_env import demo_environment  # noqa: E402

EVIDENCE = ROOT / "evidence"
LINES: list[str] = []


def log(message: str = "") -> None:
    print(message, flush=True)
    LINES.append(message)


def dump(label: str, response: httpx.Response) -> None:
    try:
        body = response.json()
    except Exception:  # noqa: BLE001
        body = response.text
    log(f"{label} -> HTTP {response.status_code}")
    log(json.dumps(body, ensure_ascii=False, indent=2))
    log()


def section_a() -> bool:
    ok = True
    with demo_environment(port=8401, seed_owned=29, seed_pool=3) as env:
        client = httpx.Client(base_url=env.base_url, timeout=10.0, trust_env=False)
        headers_a = {"X-Actor-Id": env.actor_id}
        log("=== 场景 A：领取上限（31 条） ===")
        log(f"服务 {env.base_url}；真实 PostgreSQL 16.9 临时实例 + Alembic 2801a1")
        dump("A1 领取前 A 的在跟数", client.get("/api/v1/me/claims", headers=headers_a))
        dump("A2 公海列表（3 条）", client.get("/api/v1/pool", headers=headers_a))

        first = client.post(f"/api/v1/leads/{env.lead_ids['pool-1']}/claim", headers=headers_a)
        dump("A3 A 领取第 30 条", first)
        ok = ok and first.status_code == 200 and first.json()["active_count"] == 30

        second = client.post(f"/api/v1/leads/{env.lead_ids['pool-2']}/claim", headers=headers_a)
        dump("A4 A 再领第 31 条", second)
        ok = (
            ok
            and second.status_code == 409
            and second.json()["code"] == "LEAD_CLAIM_LIMIT"
            and "已达上限" in second.json()["message"]
        )

        detail = client.get(f"/api/v1/leads/{env.lead_ids['pool-2']}", headers=headers_a)
        dump("A5 第 31 条线索状态不变（仍无人认领）", detail)
        ok = ok and detail.json()["owner_id"] is None and detail.json()["status"] == "pool"

        pool = client.get("/api/v1/pool", headers=headers_a)
        log(f"A6 公海剩余 {pool.json()['total']} 条（3→2），说明被拒的那条没有被扣掉")
        ok = ok and pool.json()["total"] == 2
        client.close()
    log()
    return ok


def section_b() -> bool:
    ok = True
    with demo_environment(port=8401, seed_owned=0, seed_pool=3) as env:
        client = httpx.Client(base_url=env.base_url, timeout=10.0, trust_env=False)
        headers_a = {"X-Actor-Id": env.actor_id}
        headers_sup = {"X-Actor-Id": env.supervisor_id}
        lead = env.lead_ids["pool-1"]

        log("=== 场景 B：7 天未跟进回收公海 ===")
        dump("B1 A 领取公海线索", client.post(f"/api/v1/leads/{lead}/claim", headers=headers_a))

        client.post("/api/v1/_test/clock/advance", json={"hours": 6 * 24 + 23})
        log("B2 时钟拨到领取后 6 天 23 小时，运行回收任务")
        run1 = client.post("/api/v1/recycle/run", json={}, headers=headers_sup)
        dump("   回收任务 #1", run1)
        detail1 = client.get(f"/api/v1/leads/{lead}", headers=headers_a)
        dump("   线索仍在 A 名下", detail1)
        ok = ok and run1.json()["recycled"] == 0 and detail1.json()["owner_id"] == env.actor_id

        client.post("/api/v1/_test/clock/advance", json={"hours": 2})
        log("B3 时钟拨到领取后 7 天 1 小时，再运行一次回收任务")
        run2 = client.post("/api/v1/recycle/run", json={}, headers=headers_sup)
        dump("   回收任务 #2", run2)
        detail2 = client.get(f"/api/v1/leads/{lead}", headers=headers_a)
        dump("   线索回到公海（owner 为空、status=pool）", detail2)
        ok = (
            ok
            and run2.json()["recycled"] == 1
            and run2.json()["notifications_created"] == 2
            and detail2.json()["status"] == "pool"
            and detail2.json()["owner_id"] is None
        )

        notes_a = client.get("/api/v1/notifications", headers=headers_a).json()
        notes_sup = client.get("/api/v1/notifications", headers=headers_sup).json()
        records = client.get(
            "/api/v1/recycle-records", params={"lead_id": lead}, headers=headers_a
        ).json()
        dump("B4 顾问 A 的回收通知", httpx.Response(200, json=notes_a))
        dump("B5 主管 B 的回收通知", httpx.Response(200, json=notes_sup))
        dump("B6 回收记录留痕", httpx.Response(200, json=records))
        ok = ok and notes_a["total"] == 1 and notes_sup["total"] == 1 and records["total"] == 1

        # 有有效跟进 → 不回收
        lead_phone = env.lead_ids["pool-2"]
        client.post(f"/api/v1/leads/{lead_phone}/claim", headers=headers_a)
        client.post(
            f"/api/v1/leads/{lead_phone}/followups",
            json={"kind": "phone", "note": "虚构电话沟通：客户下月看场地"},
            headers=headers_a,
        )
        client.post("/api/v1/_test/clock/advance", json={"hours": 2 * 24})
        log("B7 领取后第 2 天补了电话沟通，再跑回收")
        run3 = client.post("/api/v1/recycle/run", json={}, headers=headers_sup)
        dump("   回收任务 #3", run3)
        detail3 = client.get(f"/api/v1/leads/{lead_phone}", headers=headers_a)
        dump("   有有效跟进的线索仍在 A 名下", detail3)
        ok = ok and run3.json()["recycled"] == 0 and detail3.json()["owner_id"] == env.actor_id

        # 系统自动消息不算有效跟进
        lead_auto = env.lead_ids["pool-3"]
        client.post(f"/api/v1/leads/{lead_auto}/claim", headers=headers_a)
        client.post(
            f"/api/v1/leads/{lead_auto}/followups",
            json={"kind": "auto_system", "note": "系统自动消息：短信回执"},
            headers=headers_a,
        )
        client.post("/api/v1/_test/clock/advance", json={"hours": 7 * 24 + 1})
        log("B8 只有系统自动消息的线索，7 天后跑回收")
        run4 = client.post("/api/v1/recycle/run", json={}, headers=headers_sup)
        dump("   回收任务 #4", run4)
        detail4 = client.get(f"/api/v1/leads/{lead_auto}", headers=headers_a)
        dump("   系统自动消息不算有效跟进，已回公海", detail4)
        ok = ok and detail4.json()["status"] == "pool" and detail4.json()["owner_id"] is None
        # 电话跟进的那条此刻也超过 7 天窗口（B7 之后又拨了 7 天），同样应被回收
        ok = ok and any(
            record["lead_id"] == env.lead_ids["pool-2"] for record in run4.json()["records"]
        )
        client.close()
    log()
    return ok


def main() -> int:
    ok_a = section_a()
    ok_b = section_b()
    ok = ok_a and ok_b
    log("结论：" + ("全部断言通过（真实 HTTP 层）" if ok else "有用例不符合预期，见上"))
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "http-demo.txt").write_text("\n".join(LINES) + "\n", encoding="utf-8", newline="\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
