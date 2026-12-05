# 可控时钟用法（本单：6 天 23 小时 / 7 天 1 小时边界）

回收任务的判定完全依赖“现在”。业务代码不直接调 `datetime.now()`，统一走 `app.clock.Clock`，
所以联调/回归可以把表拨到任意时刻；生产通过环境变量关掉拨表能力。

## 1. 三种拨表方式

### 1.1 接口拨表（推荐给联调、Playwright、人工复跑）

服务以 `ENABLE_TEST_CLOCK=1` 启动后可用：

```bash
# 看当前时间与是否被固定
curl http://127.0.0.1:8401/api/v1/_test/clock

# 直接设定时间（ISO8601，带时区）
curl -X POST http://127.0.0.1:8401/api/v1/_test/clock \
  -H 'Content-Type: application/json' \
  -d '{"now":"2026-03-02T09:00:00+00:00"}'

# 在当前时间上往前拨（本单边界就用它：6 天 23 小时、再 +2 小时）
curl -X POST http://127.0.0.1:8401/api/v1/_test/clock/advance \
  -H 'Content-Type: application/json' -d '{"hours":167}'
curl -X POST http://127.0.0.1:8401/api/v1/_test/clock/advance \
  -H 'Content-Type: application/json' -d '{"hours":0,"minutes":1}'   # 累计 168h

# 恢复系统时间
curl -X DELETE http://127.0.0.1:8401/api/v1/_test/clock
```

### 1.2 单请求拨表（推荐给 pytest，不影响其他用例）

`ENABLE_TEST_CLOCK=1` 时，任意业务请求可带 `X-Test-Now` 头，只对这一次请求生效：

```bash
curl -X POST http://127.0.0.1:8401/api/v1/leads/<lead_id>/claim \
  -H "X-Actor-Id: <顾问A的UUID>" \
  -H "X-Test-Now: 2026-03-02T09:00:00+00:00"
```

`claimed_at`、回收任务的 `now`、跟进时间的“未来校验”都按这个头走。

### 1.3 pytest 里

`tests/conftest.py` 的 `ctx` 夹具把进程时钟固定在 `2026-03-02T09:00:00Z`，用例里：

```python
assert (await empty_ctx.claim("pool-1")).status_code == 200
await empty_ctx.advance(hours=6 * 24 + 23)     # 领取后 6 天 23 小时
assert (await empty_ctx.recycle()).json()["recycled"] == 0
await empty_ctx.advance(hours=2)               # 累计 7 天 1 小时
assert (await empty_ctx.recycle()).json()["recycled"] == 1
```

## 2. 本单的四步复跑（与验收顺序一致）

| 步骤 | 时钟动作 | 期望 |
| --- | --- | --- |
| A 领第 30 条 | 不动（或 `X-Test-Now`） | 200，`active_count=30` |
| 再领第 31 条 | 不动 | 409 `LEAD_CLAIM_LIMIT`，页面提示“已达上限” |
| 6 天 23 小时回收 | `advance {hours: 167}` 或 `{hours:166,minutes:59}` | `recycled=0`，线索仍 owned |
| 7 天 1 小时回收 | 再 `advance {hours:2}` | `recycled=1`，`owner_id=NULL`、`status='pool'`，记录 1 条、通知 2 条 |

## 3. 生产开关

| 环境变量 | 默认 | 说明 |
| --- | --- | --- |
| `ENABLE_TEST_CLOCK` | `1`（dev） | 设 `0` 后 `_test/clock` 三个接口全部 404 `TEST_CLOCK_DISABLED`，`X-Test-Now` 头被忽略 |
| `RECYCLE_IDLE_HOURS` | `168` | 回收窗口，生产可调（例如试运行阶段放宽到 240 小时） |
| `LEAD_CLAIM_LIMIT` | `30` | 领取上限 |

`tests/test_clock_control.py::test_test_clock_disabled_in_production` 断言关掉后接口 404、请求头不再影响业务时间。

## 4. 定时任务怎么接

回收是幂等接口，交给调度器按小时跑即可：

```bash
# 每小时第 5 分钟
5 * * * * curl -s -X POST http://127.0.0.1:8401/api/v1/recycle/run \
  -H "X-Actor-Id: <系统管理员/主管UUID>" -H 'Content-Type: application/json' \
  -d '{"run_id":"hourly-$(date +%Y%m%d%H)"}'
```

`run_id` 建议用批次号：同一批次重跑不会重复回收、重复发通知（`(lead_id, run_id)` 唯一 + `dedup_key` 唯一）。
