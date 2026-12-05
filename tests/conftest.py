"""测试夹具：真实 PostgreSQL 16 + FastAPI(ASGI) + httpx.AsyncClient + 可控时钟。

- 默认在 `var/` 下自己 initdb 起一个隐藏的临时 PG 16 实例（本机无 Docker）；
  想复用外部实例时设 TEST_DATABASE_URL，就不再起本地实例。
- 每个用例重建 schema，互不污染。
"""

from __future__ import annotations

import os
import sys
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Settings  # noqa: E402
from app.db import Base, build_session_factory, create_engine_from_url  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import FollowUp, Lead, Notification, RecycleRecord, SalesUser  # noqa: E402
from app.seed import ORG_B_ID, seed  # noqa: E402
from scripts.pg_temp import TempPostgres  # noqa: E402

T0 = datetime(2026, 3, 2, 9, 0, 0, tzinfo=timezone.utc)
DAY = timedelta(days=1)


@pytest.fixture(scope="session")
def pg_url() -> str:
    external = os.environ.get("TEST_DATABASE_URL")
    if external:
        yield external
        return
    pg = TempPostgres(port=int(os.environ.get("TEST_PG_PORT", "15401")))
    pg.start()
    database = pg.create_database("clawhunt2801_test")
    url = pg.dsn_sqlalchemy(database)
    try:
        yield url
    finally:
        pg.cleanup()


@pytest.fixture
def engine(pg_url: str):
    eng = create_engine_from_url(pg_url)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    try:
        yield eng
    finally:
        eng.dispose()


@dataclass
class Ctx:
    client: httpx.AsyncClient
    app: Any
    session_factory: Any
    seeded: dict
    now: datetime = T0
    extra: dict = field(default_factory=dict)

    # --- 身份 -----------------------------------------------------------------
    @property
    def actor_id(self) -> uuid.UUID:
        return self.seeded["actor"].id

    @property
    def supervisor_id(self) -> uuid.UUID:
        return self.seeded["supervisor"].id

    def headers(self, actor_id: uuid.UUID | None = None) -> dict[str, str]:
        return {"X-Actor-Id": str(actor_id or self.actor_id)}

    # --- 读取状态 -------------------------------------------------------------
    @contextmanager
    def db(self):
        session: Session = self.session_factory()
        try:
            yield session
        finally:
            session.close()

    def lead(self, key: str) -> Lead:
        with self.db() as session:
            return session.get(Lead, self.seeded["leads"][key].id)

    def count(self, model) -> int:
        with self.db() as session:
            return int(session.execute(select(func.count()).select_from(model)).scalar_one())

    def notifications(self, recipient_id: uuid.UUID | None = None) -> list[Notification]:
        with self.db() as session:
            stmt = select(Notification).order_by(Notification.created_at)
            if recipient_id is not None:
                stmt = stmt.where(Notification.recipient_id == recipient_id)
            return list(session.execute(stmt).scalars().all())

    def records(self) -> list[RecycleRecord]:
        with self.db() as session:
            return list(
                session.execute(
                    select(RecycleRecord).order_by(RecycleRecord.recycled_at)
                ).scalars().all()
            )

    def followups(self) -> list[FollowUp]:
        with self.db() as session:
            return list(session.execute(select(FollowUp).order_by(FollowUp.occurred_at)).scalars().all())

    # --- 操作 -----------------------------------------------------------------
    async def claim(self, key: str, *, actor_id: uuid.UUID | None = None, headers: dict | None = None):
        lead_id = self.seeded["leads"][key].id
        merged = self.headers(actor_id)
        merged.update(headers or {})
        return await self.client.post(f"/api/v1/leads/{lead_id}/claim", headers=merged)

    async def followup(
        self,
        key: str,
        kind: str,
        *,
        occurred_at: datetime | None = None,
        note: str | None = None,
        actor_id: uuid.UUID | None = None,
    ):
        lead_id = self.seeded["leads"][key].id
        body: dict[str, Any] = {"kind": kind}
        if occurred_at is not None:
            body["occurred_at"] = occurred_at.isoformat()
        if note is not None:
            body["note"] = note
        return await self.client.post(
            f"/api/v1/leads/{lead_id}/followups", json=body, headers=self.headers(actor_id)
        )

    async def recycle(self, *, run_id: str | None = None, headers: dict | None = None):
        merged = self.headers()
        merged.update(headers or {})
        body = {"run_id": run_id} if run_id else {}
        return await self.client.post("/api/v1/recycle/run", json=body, headers=merged)

    async def set_now(self, value: datetime) -> None:
        response = await self.client.post("/api/v1/_test/clock", json={"now": value.isoformat()})
        assert response.status_code == 200, response.text
        self.now = value

    async def advance(self, *, hours: float = 0.0, minutes: float = 0.0) -> datetime:
        response = await self.client.post(
            "/api/v1/_test/clock/advance", json={"hours": hours, "minutes": minutes}
        )
        assert response.status_code == 200, response.text
        self.now = datetime.fromisoformat(response.json()["now"])
        return self.now


async def _build_ctx(
    engine,
    *,
    owned_count: int,
    pool_count: int,
    clock: datetime = T0,
    owned_claim_age_hours: float | None = None,
    owned_followup_offset_hours: float = 2.0,
) -> Ctx:
    settings = Settings(database_url=str(engine.url), enable_test_clock=True, app_env="test")
    app = create_app(settings, engine=engine)
    with app.state.session_factory() as session:
        seeded = seed(
            session,
            now=clock,
            owned_count=owned_count,
            pool_count=pool_count,
            owned_claim_age_hours=owned_claim_age_hours,
            owned_followup_offset_hours=owned_followup_offset_hours,
        )
    app.state.clock.set(clock)
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://clawhunt.test")
    ctx = Ctx(
        client=client,
        app=app,
        session_factory=app.state.session_factory,
        seeded=seeded,
        now=clock,
    )
    try:
        yield ctx
    finally:
        await client.aclose()


@pytest_asyncio.fixture
async def ctx(engine):
    """默认场景：顾问 A 在跟 29 条 + 公海 3 条。"""
    async for item in _build_ctx(engine, owned_count=29, pool_count=3):
        yield item


@pytest_asyncio.fixture
async def empty_ctx(engine):
    """回收用例用：A 手上 0 条 + 公海 3 条，线索由用例自己领。"""
    async for item in _build_ctx(engine, owned_count=0, pool_count=3):
        yield item


@pytest_asyncio.fixture
async def e2e_ctx(engine):
    """本单操作步骤的连续链路：29 条在跟（今天刚跟过）+ 公海 3 条。"""
    async for item in _build_ctx(
        engine,
        owned_count=29,
        pool_count=3,
        owned_claim_age_hours=1,
        owned_followup_offset_hours=0.5,
    ):
        yield item


@pytest_asyncio.fixture
async def app_factory(engine):
    """需要自定义配置（例如关掉测试时钟）时用。"""

    created: list[Any] = []

    def _make(**overrides) -> Any:
        data = {
            "database_url": str(engine.url),
            "enable_test_clock": True,
            "app_env": "test",
        }
        data.update(overrides)
        app = create_app(Settings(**data), engine=engine)
        created.append(app)
        return app

    yield _make
