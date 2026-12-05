"""统一错误体：{code, message, ...} 与 HTTP 状态码一起返回。

平台验收直接看错误码 LEAD_CLAIM_LIMIT，因此 code 固定在上层，message 供页面提示。
"""

from __future__ import annotations

from typing import Any


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        **extra: Any,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        payload.update(self.extra)
        return payload


class ClaimLimitExceeded(ApiError):
    """第 31 条领取：409 + LEAD_CLAIM_LIMIT。"""

    def __init__(self, *, limit: int, active_count: int, message: str | None = None) -> None:
        super().__init__(
            409,
            "LEAD_CLAIM_LIMIT",
            message or f"已达上限：当前在跟 {active_count}/{limit} 条，请先跟进或释放线索后再领取。",
            limit=limit,
            active_count=active_count,
        )
