"""请求体约束（Pydantic v2）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

FollowUpKind = Literal["phone", "visit", "wechat", "auto_system"]


class FollowUpCreate(BaseModel):
    kind: FollowUpKind
    note: str | None = Field(default=None, max_length=2000)
    occurred_at: datetime | None = None


class RecycleRunRequest(BaseModel):
    run_id: str | None = Field(default=None, max_length=64)
    batch_size: int | None = Field(default=None, ge=1, le=5000)


class ClockSet(BaseModel):
    now: datetime


class ClockAdvance(BaseModel):
    hours: float = 0.0
    minutes: float = 0.0
    seconds: float = 0.0
