"""Alembic 迁移在真实 PostgreSQL 16 上 upgrade / downgrade 都成立，且关键索引与约束落库。"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]


def _base_dsn(pg_url: str) -> str:
    return make_url(pg_url).set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )


def _alembic(args: list[str], database_url: str) -> subprocess.CompletedProcess:
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


@pytest.fixture
def fresh_database(pg_url: str):
    name = f"clawhunt2801_mig_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(_base_dsn(pg_url), autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'CREATE DATABASE "{name}"')
    url = make_url(pg_url).set(database=name).render_as_string(hide_password=False)
    try:
        yield url, name
    finally:
        with psycopg.connect(_base_dsn(pg_url), autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.mark.pg
def test_migration_upgrade_creates_schema(fresh_database):
    url, name = fresh_database
    result = _alembic(["upgrade", "head"], url)
    assert result.returncode == 0, result.stderr

    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
            tables = {row[0] for row in cur.fetchall()}
            assert {"lead", "follow_up", "recycle_record", "notification", "sales_user"} <= tables

            cur.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname='public' AND tablename='lead'"
            )
            indexes = {row[0] for row in cur.fetchall()}
            assert "ix_lead_recycle_due" in indexes
            assert "ix_lead_org_status_owner" in indexes

            cur.execute(
                "SELECT conname FROM pg_constraint WHERE conrelid='recycle_record'::regclass "
                "AND contype='u'"
            )
            assert "uq_recycle_lead_run" in {row[0] for row in cur.fetchall()}

            cur.execute("SELECT version_num FROM alembic_version")
            assert cur.fetchone()[0] == "2801a1"


@pytest.mark.pg
def test_migration_downgrade_drops_schema(fresh_database):
    url, name = fresh_database
    assert _alembic(["upgrade", "head"], url).returncode == 0
    down = _alembic(["downgrade", "base"], url)
    assert down.returncode == 0, down.stderr

    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            tables = {row[0] for row in cur.fetchall()}
            assert tables <= {"alembic_version"}
