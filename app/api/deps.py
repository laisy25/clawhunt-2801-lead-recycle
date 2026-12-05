"""FastAPI 依赖：会话、当前销售、可控时钟。

约定：
- 身份从 X-Actor-Id 头传入（工作台登录后由网关注入，本单先用接口桩）。
- 时钟：ENABLE_TEST_CLOCK=1 时支持 X-Test-Now 头与 /api/v1/_test/clock 接口拨表。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Iterator

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.clock import Clock, ensure_utc
from app.config import Settings
from app.errors import ApiError
from app.models import SalesUser


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_clock(request: Request) -> Clock:
    return request.app.state.clock


def get_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_now(
    request: Request,
    clock: Clock = Depends(get_clock),
    settings: Settings = Depends(get_settings),
    x_test_now: str | None = Header(default=None, alias="X-Test-Now"),
) -> datetime:
    if x_test_now and settings.enable_test_clock:
        try:
            return ensure_utc(datetime.fromisoformat(x_test_now.replace("Z", "+00:00")))
        except ValueError as exc:
            raise ApiError(422, "CLOCK_HEADER_INVALID", "X-Test-Now 不是 ISO8601 时间。") from exc
    return clock.now()


def get_actor(
    session: Session = Depends(get_session),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
) -> SalesUser:
    if not x_actor_id:
        raise ApiError(401, "ACTOR_REQUIRED", "缺少 X-Actor-Id，未识别当前业务员。")
    try:
        actor_id = uuid.UUID(x_actor_id)
    except ValueError as exc:
        raise ApiError(401, "ACTOR_INVALID", "X-Actor-Id 不是合法 UUID。") from exc
    actor = session.get(SalesUser, actor_id)
    if actor is None or actor.deleted_at is not None:
        raise ApiError(404, "ACTOR_NOT_FOUND", "业务员不存在或已停用。")
    return actor
