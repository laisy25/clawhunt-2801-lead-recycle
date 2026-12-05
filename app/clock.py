"""可控时钟：联调/回归时把“现在”拨到 6 天 23 小时、7 天 1 小时这类边界上。

生产关闭（ENABLE_TEST_CLOCK=0）后，测试时钟接口整体 404，业务代码只读 Clock.now()。
业务代码不直接调用 datetime.now()，全部走这里，所以“拨表”对领取与回收都生效。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class Clock:
    """进程内可控时钟。fixed 不为空时 now() 恒等于它。"""

    def __init__(self, fixed: datetime | None = None) -> None:
        self._fixed = ensure_utc(fixed) if fixed else None

    def now(self) -> datetime:
        return self._fixed or utc_now()

    def set(self, value: datetime) -> datetime:
        self._fixed = ensure_utc(value)
        return self._fixed

    def advance(self, *, hours: float = 0.0, minutes: float = 0.0, seconds: float = 0.0) -> datetime:
        delta = timedelta(hours=hours, minutes=minutes, seconds=seconds)
        self._fixed = self.now() + delta
        return self._fixed

    def reset(self) -> None:
        self._fixed = None

    @property
    def fixed(self) -> datetime | None:
        return self._fixed
