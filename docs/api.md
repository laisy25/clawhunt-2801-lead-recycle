# 接口契约（本单涉及的部分）

所有接口前缀 `/api/v1`；身份用 `X-Actor-Id`（联调桩，正式环境由网关注入）。
错误统一返回 `{code, message, ...}`，HTTP 状态码见各接口。

## 1. 当前在跟数

`GET /me/claims`

```json
{"actor_id": "…", "active_count": 29, "limit": 30, "reached_limit": false}
```

## 2. 公海列表

`GET /pool` → `{total, items:[{lead_id, name, company_name, source, pool_entered_at}]}`

只返回本组织（`org_id`）且 `status='pool'`、未软删的线索，按进入公海前的创建时间排序。

`GET /me/leads` → `{total, items:[{lead_id, name, company_name, claimed_at, last_effective_followup_at, last_activity_at, idle_hours}]}`

返回当前业务员名下在跟的线索，按领取时间排序；`idle_hours` 按 `max(claimed_at, last_effective_followup_at)`
到当前时间计算，工作台“我的在跟”区用它展示“已闲置 N 小时”。

## 3. 领取

`POST /leads/{lead_id}/claim`

- 200：`{lead_id, owner_id, status:"owned", claimed_at, active_count, limit, idempotent_replay:false}`
- 200（重复点击，已归属本人）：`idempotent_replay:true`，计数不变
- 409 `LEAD_CLAIM_LIMIT`：`{code, message:"已达上限：当前在跟 30/30 条…", limit:30, active_count:30}`
- 409 `LEAD_ALREADY_CLAIMED`：被其他业务员抢先领走
- 404 `LEAD_NOT_FOUND`：不存在 / 不在本组织 / 已软删
- 401 `ACTOR_REQUIRED` / `ACTOR_INVALID`

## 4. 跟进

`POST /leads/{lead_id}/followups`，body `{kind, note?, occurred_at?}`

- `kind`：`phone` / `visit` / `wechat` 为有效跟进；`auto_system` 只落明细，不刷新有效跟进时间
- 200：`{followup_id, lead_id, kind, effective, occurred_at, last_effective_followup_at}`
- 409 `LEAD_NOT_OWNED`（公海线索）、403 `LEAD_NOT_MINE`（别人的线索）、
  422 `FOLLOWUP_TIME_IN_FUTURE`（时间晚于当前）、422 `VALIDATION_ERROR`（kind 不合法）

## 5. 回收任务

`POST /recycle/run`，body 可选 `{run_id?, batch_size?}`

```json
{
  "run_id": "batch-2026-03-09",
  "now": "2026-03-09T10:00:00+00:00",
  "idle_hours_threshold": 168,
  "cutoff": "2026-03-02T10:00:00+00:00",
  "scanned": 3,
  "recycled": 1,
  "skipped_duplicate": 0,
  "records": [{"recycle_record_id": "…", "lead_id": "…", "from_owner_id": "…",
               "from_owner_name": "顾问 A", "idle_hours": 169,
               "reason": "idle_no_effective_followup"}],
  "notifications_created": 2
}
```

判定：`max(claimed_at, last_effective_followup_at) <= now - 168h`（满 168 小时含）。
执行：按 `org_id` 扫、`FOR UPDATE SKIP LOCKED` 取批，单批 `batch_size`（默认 500）。
同 `(lead_id, run_id)` 重跑不写第二条记录。

## 6. 通知与回收记录

- `GET /notifications?recipient_id=&unread_only=` → `{total, items:[{notification_id, recipient_id, kind, title, body, lead_id, read_at, created_at}]}`
- `GET /recycle-records?lead_id=` → `{total, items:[{recycle_record_id, lead_id, from_owner_id, from_owner_name, recycled_at, idle_hours, reason, run_id}]}`

## 7. 联调时钟

- `GET /_test/clock`、`POST /_test/clock`（`{now}`）、`POST /_test/clock/advance`（`{hours, minutes, seconds}`）、
  `DELETE /_test/clock`；`ENABLE_TEST_CLOCK=0` 时全部 404 `TEST_CLOCK_DISABLED`
- 或用 `X-Test-Now: <ISO8601>` 只影响单次请求

## 8. 工作台对接约定

- 公海页读 `GET /pool` + `GET /me/claims`，领取按钮调 `POST /leads/{id}/claim`
- 收到 409 时：`body.code === 'LEAD_CLAIM_LIMIT'` → 展示 `body.message`（“已达上限：当前在跟 30/30 条…”），
  并把计数刷成 `body.active_count / body.limit`；`LEAD_ALREADY_CLAIMED` → 提示已被他人领取并刷新列表
- 页面截图见 `evidence/screenshots/03-claim-31st-limit-409.png`
