# 运行报告（工单 2801）

## 1. 环境

| 项 | 值 |
| --- | --- |
| 操作系统 | Windows 10/11 x64（本机无 Docker） |
| Python | 3.14.0 |
| PostgreSQL | 16.9（本机 `_pg/ext/pgsql/bin`，临时实例，起停由脚本管理） |
| FastAPI / SQLAlchemy / Alembic | 0.141 / 2.1 / 1.20 |
| pytest / httpx / Playwright | 9.2 / 0.28 / Chromium（本机已装） |

## 2. 结果

| 项 | 结果 |
| --- | --- |
| `python -m pytest` | **60 passed**（真实 PostgreSQL 16.9，含连续链路 1 条、并发 3 条、迁移 2 条） |
| Alembic | `upgrade head` 建 5 张表 + 全部索引/约束；`downgrade base` 干净回退 |
| 真实 HTTP 复跑（`scripts/http_demo.py`） | 两段场景全部断言通过（领取上限、7 天回收、有效跟进、自动消息反例） |
| Playwright 截图 | 5 张：公海页 29/30、领取第 30 条成功、第 31 条 409“已达上限”、回收前 6d23h 仍在名下、回收后 7d1h 回公海并收到通知 |
| 后台残留进程 | 无：uvicorn 已 terminate、临时 PG 已 `pg_ctl stop`、数据目录已删 |

证据文件：

- `evidence/tests.txt` —— pytest 原始输出（末行汇总 `60 passed`）
- `evidence/http-demo.txt` —— 真实 HTTP 请求/响应全文，含 6d23h 与 7d1h 两次回收、通知与记录条数
- `evidence/screenshots/01-pool-29-of-30.png`、`02-claim-30th-success.png`、`03-claim-31st-limit-409.png`、
  `04-recycle-167h-still-owned.png`、`05-recycle-168h-back-to-pool.png`
- `evidence/screenshots/manifest.txt` —— 截图与断言点的对应说明
- `evidence/ci-run.txt` —— GitHub Actions 运行记录（`postgres:16` service）

## 3. 验收对照

| 验收 | 结果 | 证据 |
| --- | --- | --- |
| 第 31 条领取 409 + `LEAD_CLAIM_LIMIT` | 通过 | `test_claim_limit.py` 10 条；截图 03；http-demo A4 |
| 7 天边界两次回收 | 通过 | `test_recycle_boundary.py` 8 条（含 167:59/168:00 精确边界）；http-demo B2/B3 |
| 有有效跟进不被回收 | 通过 | `test_effective_followup.py` 10 条（phone/visit/wechat + auto_system 反例） |
| 通知与记录各 1 条 | 通过 | `test_recycle_notifications.py` 6 条；http-demo B4/B5/B6 |

## 4. 本单为什么不用 Redis / Docker

- 领取上限是“按人计数 + 30”，同库内计数加 `pg_advisory_xact_lock` 就能保证不越界，多副本也成立；
  引入 Redis 计数会多一份需要对齐的状态，暂不需要。
- 本机没有 Docker，也没有要求容器内运行；所有测试与复跑在真实 PostgreSQL 16.9 上完成，
  迁移脚本可直接在客户环境的 PG16 上执行。
- 仓库附 GitHub Actions 工作流（`postgres:16` service）跑同一套 pytest，运行记录见 `evidence/ci-run.txt`。

## 5. 运行耗时

| 阶段 | 耗时 |
| --- | --- |
| 测试（含起停临时 PG、3 条并发、2 次迁移） | 约 34s |
| 建库 + Alembic | 约 1s |
| HTTP 复跑（两段场景，含起停服务与库） | 约 8s |
| Playwright 截图（3 张，真实后端） | 约 6s |
