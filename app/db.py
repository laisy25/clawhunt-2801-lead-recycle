"""数据库层：SQLAlchemy 2 引擎与会话工厂。

测试与本地开发指向真实 PostgreSQL 16；连接串只从 DATABASE_URL 读。
"""

from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """所有业务表的基类。"""


def create_engine_from_url(url: str, *, echo: bool = False) -> Engine:
    kwargs: dict = {"echo": echo, "pool_pre_ping": True, "future": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    return create_engine(url, **kwargs)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False, future=True)


def utc_now_source(engine: Engine):
    """返回一个取“数据库当前时间”的 callable（仅 PG 有意义，回退到进程时钟）。"""

    if engine.dialect.name != "postgresql":
        return None
    return "now()"
