"""真 PostgreSQL 上的并发用例：并发领取不越过上限、并发回收不重复写。

本机的 PostgreSQL 16.9 提供行锁 / advisory lock / SKIP LOCKED，
SQLite 上无法真实复现，因此单独标 pg 标记。
"""

from __future__ import annotations

import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.errors import ApiError
from app.models import LEAD_STATUS_OWNED, Lead, RecycleRecord, SalesUser
from app.services.claims import claim_lead
from app.services.recycle import run_recycle

pytestmark = pytest.mark.pg


def _run_in_threads(factory, jobs):
    results: list[object] = [None] * len(jobs)
    barrier = threading.Barrier(len(jobs))

    def worker(index: int, job):
        barrier.wait(timeout=10)
        session = factory()
        try:
            results[index] = job(session)
        except ApiError as exc:
            results[index] = exc
        except Exception as exc:  # noqa: BLE001 - 让测试失败时能看见原因
            results[index] = exc
        finally:
            session.close()

    threads = [threading.Thread(target=worker, args=(i, job)) for i, job in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    return results


def test_concurrent_claims_cannot_exceed_limit(ctx):
    """29 条在跟时两个人同一瞬间点领取：只有一条能过，另一条 409 LEAD_CLAIM_LIMIT。"""
    factory = ctx.app.state.session_factory
    actor_id = ctx.actor_id
    now = ctx.now + timedelta(hours=1)
    lead_ids = [ctx.seeded["leads"]["pool-1"].id, ctx.seeded["leads"]["pool-2"].id]

    def make_job(lead_id):
        def job(session):
            actor = session.get(SalesUser, actor_id)
            return claim_lead(session, lead_id=lead_id, actor=actor, now=now, limit=30)

        return job

    results = _run_in_threads(factory, [make_job(lead_id) for lead_id in lead_ids])
    ok = [r for r in results if isinstance(r, dict)]
    errors = [r for r in results if isinstance(r, ApiError)]
    assert len(ok) == 1, results
    assert len(errors) == 1, results
    assert errors[0].code == "LEAD_CLAIM_LIMIT"

    with factory() as session:
        active = session.execute(
            select(func.count())
            .select_from(Lead)
            .where(
                Lead.owner_id == actor_id,
                Lead.org_id == ctx.seeded["org_id"],
                Lead.status == LEAD_STATUS_OWNED,
            )
        ).scalar_one()
    assert active == 30


def test_concurrent_claims_same_lead_one_winner(ctx):
    """两个顾问抢同一条公海线索：行锁保证只有一个人领到，另一个人拿 LEAD_ALREADY_CLAIMED。"""
    factory = ctx.app.state.session_factory
    lead_id = ctx.seeded["leads"]["pool-2"].id
    actors = [ctx.seeded["actor"].id, ctx.seeded["other_rep"].id]
    now = ctx.now + timedelta(hours=1)

    def make_job(actor_id):
        def job(session):
            actor = session.get(SalesUser, actor_id)
            return claim_lead(session, lead_id=lead_id, actor=actor, now=now, limit=30)

        return job

    results = _run_in_threads(factory, [make_job(a) for a in actors])
    ok = [r for r in results if isinstance(r, dict)]
    errors = [r for r in results if isinstance(r, ApiError)]
    assert len(ok) == 1, results
    assert len(errors) == 1, results
    assert errors[0].code == "LEAD_ALREADY_CLAIMED"

    with factory() as session:
        lead = session.get(Lead, lead_id)
        assert lead.owner_id is not None
        assert lead.claim_count == 1


async def test_concurrent_recycle_does_not_duplicate(empty_ctx):
    """两个回收 worker 同时跑：同一线索只留 1 条记录 + 2 条通知（SKIP LOCKED）。"""
    import asyncio

    assert (await empty_ctx.claim("pool-1")).status_code == 200
    await empty_ctx.advance(hours=7 * 24 + 1)

    factory = empty_ctx.app.state.session_factory
    now = empty_ctx.now
    org_id = empty_ctx.seeded["org_id"]

    def make_job(run_id):
        def job(session):
            return run_recycle(
                session, now=now, idle_hours=168, run_id=run_id, batch_size=100, org_id=org_id
            )

        return job

    results = await asyncio.to_thread(
        _run_in_threads, factory, [make_job(uuid.uuid4().hex), make_job(uuid.uuid4().hex)]
    )
    assert all(isinstance(r, dict) for r in results), results
    assert sum(r["recycled"] for r in results) == 1
    assert sum(r["notifications_created"] for r in results) == 2

    with factory() as session:
        records = session.execute(select(func.count()).select_from(RecycleRecord)).scalar_one()
        from app.models import Notification

        notes = session.execute(select(func.count()).select_from(Notification)).scalar_one()
    assert records == 1
    assert notes == 2
