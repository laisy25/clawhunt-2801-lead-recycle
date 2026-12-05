"""运行配置：全部来自环境变量，代码里不写死连接串与密钥。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres@127.0.0.1:15401/clawhunt2801_dev"


@dataclass(frozen=True)
class Settings:
    """一个进程只读一次的配置快照。"""

    database_url: str = DEFAULT_DATABASE_URL
    claim_limit: int = 30
    recycle_idle_hours: int = 168  # 7 天，回收任务判定的闲置阈值
    recycle_batch_size: int = 500
    enable_test_clock: bool = True  # 联调/回归环境可拨时钟，生产关闭
    app_env: str = "dev"
    sql_echo: bool = False
    notification_kind_recycle: str = "lead_recycled"
    supervisor_role: str = "supervisor"

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL),
            claim_limit=_env_int("LEAD_CLAIM_LIMIT", 30),
            recycle_idle_hours=_env_int("RECYCLE_IDLE_HOURS", 168),
            recycle_batch_size=_env_int("RECYCLE_BATCH_SIZE", 500),
            enable_test_clock=_env_bool("ENABLE_TEST_CLOCK", True),
            app_env=os.environ.get("APP_ENV", "dev"),
            sql_echo=_env_bool("SQL_ECHO", False),
        )
