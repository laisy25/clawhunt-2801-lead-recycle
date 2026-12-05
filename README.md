# 【S4-E2E-029】会员空间平台 · 招商闭环：领取上限与七天未跟进回收公海

本仓库交付本单的四条验收：**第 31 条领取 409 / LEAD_CLAIM_LIMIT**、**7 天边界（6d23h 仍归属、7d1h 回公海）**、
**有有效跟进的线索不被回收**、**回收通知与回收记录各 1 条**。代码按平台统一约定写：
Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16；测试框架 pytest + httpx；
页面提示用 Playwright 截图（`evidence/screenshots/`）。

所有数据为虚构（公司名、线索名、人名均为编造），不含客户名称与任何真实个人信息。

## 1. 目录

| 路径 | 内容 |
| --- | --- |
| `app/models.py` | 线索 / 跟进 / 回收记录 / 通知 / 销售账号，统一 `id/org_id/site_id/created_at/created_by/updated_at/deleted_at` |
| `app/services/claims.py` | 领取：按人计数、30 条上限、`pg_advisory_xact_lock` 串行化同一人的并发领取、重复点击幂等 |
| `app/services/followups.py` | 跟进：电话/拜访/企业微信刷新 `last_effective_followup_at`，`auto_system` 不刷新 |
| `app/services/recycle.py` | 回收任务：`max(claimed_at, last_effective_followup_at) <= now-168h` 的线索回公海，`FOR UPDATE SKIP LOCKED` |
| `app/services/notifications.py` | 回收通知：原负责人 + 主管各 1 条，`dedup_key` 唯一约束防重复 |
| `app/clock.py` + `app/api/routes.py` 的 `_test/clock` | 可控时钟：接口拨表或 `X-Test-Now` 头，生产 `ENABLE_TEST_CLOCK=0` 时 404 |
| `app/main.py` | 应用装配、统一错误体、静态工作台 |
| `migrations/versions/2801a1_leads_claim_recycle.py` | Alembic 初始迁移（含回收候选的表达式索引） |
| `tests/` | 60 条 pytest（含连续链路、真库并发、Alembic upgrade/downgrade、页面契约） |
| `web/workbench/` | 联调用最小工作台页（公海列表 + 领取按钮 + 提示），接口桩，不替代 S3-SALES |
| `scripts/` | 建库、真实 HTTP 复跑、Playwright 截图、测试证据刷新 |
| `evidence/` | 测试输出、HTTP 复跑记录、截图与截图清单 |
| `docs/` | 可控时钟用法、接口契约、运行报告 |

## 2. 运行与测试

```bash
python -m pip install -r requirements.txt

# 建库（走 Alembic，不用 create_all），可选写虚构种子
set DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:15401/clawhunt2801_dev
python scripts/init_db.py --seed

# 跑测试（默认自己起一个隐藏的临时 PostgreSQL 16 实例，见 tests/conftest.py）
python -m pytest                 # 60 passed
python scripts/refresh_evidence.py   # 同一命令 + 写 evidence/tests.txt

# 起服务看联调页（页面会打真实后端）
python -m uvicorn app.main:app --port 8401
# 浏览器打开 http://127.0.0.1:8401/workbench/?actor=<顾问A的UUID>

# 真实 HTTP 复跑四个步骤（自动起停 uvicorn 与 PG）→ evidence/http-demo.txt
python scripts/http_demo.py
# Playwright 截图（真实后端渲染）→ evidence/screenshots/
python scripts/capture_screenshots.py
```

测试默认连库顺序：`TEST_DATABASE_URL`（外部实例）→ 否则用本机 `_pg/ext/pgsql/bin`
隐藏启动临时实例（`scripts/pg_temp.py`，`wscript.exe //B //Nologo pg-hidden-start.vbs`）。
不想自己起库时把 `TEST_DATABASE_URL` 指到任意 PostgreSQL 16 即可。

## 3. 四条验收到用例

| 验收原文 | 交付物 | 用例 | 断言 | 复跑命令 |
| --- | --- | --- | --- | --- |
| 1 第 31 条领取返回 409 与错误码 `LEAD_CLAIM_LIMIT` | `app/services/claims.py`、`app/errors.py` | `tests/test_claim_limit.py::test_31st_claim_returns_409_lead_claim_limit` | `status==409`、`code==LEAD_CLAIM_LIMIT`、`active_count==limit==30`、`message` 含“已达上限” | `python -m pytest tests/test_claim_limit.py` |
| 2 7 天边界前后两次回收结果 | `app/services/recycle.py` | `test_recycle_boundary.py::test_6d23h_still_owned`、`::test_7d1h_recycled_to_pool`、`::test_boundary_exact_168h_recycles` | 6d23h `recycled==0`、仍 owned；7d1h `recycled==1`、owner 空、status=pool | `python -m pytest tests/test_recycle_boundary.py` |
| 3 有有效跟进的线索不被回收 | `app/services/followups.py` | `test_effective_followup.py`（phone/visit/wechat 参数化、auto_system 反例） | 有效跟进后 7d1h `recycled==0`；`auto_system` 后 7d1h `recycled==1` | `python -m pytest tests/test_effective_followup.py` |
| 4 回收通知与回收记录各 1 条 | `app/services/notifications.py`、`app/services/recycle.py` | `test_recycle_notifications.py`（6 条） | 通知 2 条=A+主管、记录 1 条含原负责人/闲置时长/run_id | `python -m pytest tests/test_recycle_notifications.py` |

页面提示：`tests/test_workbench_page.py` 校验 409 分支渲染“已达上限”；截图见
`evidence/screenshots/03-claim-31st-limit-409.png`（真实后端渲染，非静态图）。

连续链路：`tests/test_e2e_claim_recycle.py::test_e2e_30th_31st_then_7day_recycle` 按本单操作步骤
（A 领第 30 条 → 再领第 31 条得 409 → 6 天 23 小时跑回收 → 7 天 1 小时再跑）串行执行，
逐步断言在跟计数、owner/status、回收条数、通知条数与重跑去重。

## 4. 关键判定与边界

- **在跟计数**：`org_id` 相同 + `owner_id=本人` + `status='owned'` + 未软删。上限从 `LEAD_CLAIM_LIMIT` 读，默认 30。
- **有效跟进**：`phone` / `visit` / `wechat` 三种写入即刷新 `last_effective_followup_at`；
  `auto_system`（系统自动消息）只落明细、不刷新，因此 7 天后照常回收。
- **回收判定**：`max(claimed_at, last_effective_followup_at) <= now - 168h`，即“满 168 小时（含）回收”。
  6 天 23 小时不回收、7 天 1 小时回收；`167:59` 与 `168:00` 的精确边界也有用例。
- **回公海**：`owner_id=NULL`、`status='pool'`、`pool_entered_at=now`、`pool_reason='idle_no_effective_followup'`；
  `claimed_at` 保留，便于追溯与二次领取。
- **通知与留痕**：每次回收 1 条 `recycle_record` + 2 条通知（原负责人、主管；没有直属上级时按角色取本组织主管）。
  `recycle_record(lead_id, run_id)` 唯一、`notification.dedup_key` 唯一，任务重跑不写第二遍。

## 5. 生产可行性

- **多实例并发**：回收任务用 `SELECT ... FOR UPDATE SKIP LOCKED` 按批取行，多副本同时跑不会重复回收；
  领取对同一业务员加 `pg_advisory_xact_lock`（事务级，随提交释放），两个请求不会同时读到 29 条而都放行。
  并发用例在真库上跑：`tests/test_concurrency_pg.py`（并发领取、抢同一条、两个 worker 同时回收）。
- **幂等与重试**：领取重复点击按 `owner_id` 幂等返回；回收任务按 `(lead_id, run_id)` + `dedup_key` 去重，
  客户重跑补数不会多出通知。
- **超时与降级**：单批 `RECYCLE_BATCH_SIZE` 限制（默认 500），失败整批回滚、下一轮重试；
  通知写库与回收同事务，通知渠道（站内/企业微信）由 outbox 异步派发时可重投。
- **真实来源**：连接串、上限、回收窗口、批量、测试时钟开关全部来自环境变量（见 `.env.example`）；
  表名与索引见迁移 `2801a1`；回收候选走 `COALESCE(last_effective_followup_at, claimed_at)` 表达式索引，
  线索量上来后不会全表扫。
- **隔离**：所有查询带 `org_id`；越权领取/查看返回 404（不泄露是否存在），`tests/test_tenant_and_contract.py` 覆盖。

## 6. 对接点（其他工单）

| 对接方 | 本单提供 | 说明 |
| --- | --- | --- |
| S3-SALES 业务员工作台 | `GET /api/v1/pool`、`POST /api/v1/leads/{id}/claim`、`GET /api/v1/me/claims` | 本仓库 `web/workbench` 只是接口桩页面，正式工作台接这三个接口即可；409 时按 `code` 渲染提示 |
| 跟进采集（电话/拜访/企微） | `POST /api/v1/leads/{id}/followups`，`kind` 取 `phone|visit|wechat|auto_system` | 系统自动消息必须用 `auto_system`，否则会被当成有效跟进 |
| 定时任务平台 | `POST /api/v1/recycle/run` | 每分钟/每小时跑一次均可，接口幂等；`run_id` 建议传批次号，便于对账 |
| 通知中心 | `GET /api/v1/notifications` | 本单落站内通知表；接企业微信/短信时由通知中心按 `recipient_id` 拉取派发 |
| 身份 | 请求头 `X-Actor-Id` | 联调桩；正式环境由网关注入登录态，不信任前端自报 |

## 7. 已知边界

- 本机没有 Docker，测试与复跑都在本机真实 PostgreSQL 16.9 上执行（见 `evidence/tests.txt` 与 `docs/run-report.md`）；
  仓库带 GitHub Actions 工作流 `.github/workflows/ci.yml`，在 `postgres:16` service 上跑同一套 pytest，
  CI 运行记录见仓库 Actions 页与 `evidence/ci-run.txt`。
- 本单未使用 Redis / pgvector：领取上限用库内计数 + 咨询锁即可满足；若后续上限判定要扛更高并发，
  可把“在跟计数”放 Redis 计数并保留库内唯一约束兜底。
- 工作台页面是最小联调页（无登录态、无权限菜单），正式页面由 S3-SALES 交付。
