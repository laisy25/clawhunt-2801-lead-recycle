"""联调演示环境：临时 PostgreSQL 16 + Alembic 迁库 + 虚构种子 + uvicorn。

http_demo.py（文本证据）与 capture_screenshots.py（Playwright 截图）共用这里的起停逻辑，
跑完把 uvicorn 与数据库实例都停掉，不留后台进程。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.seed import seed  # noqa: E402
from scripts.pg_temp import TempPostgres  # noqa: E402


@dataclass
class DemoEnv:
    base_url: str
    actor_id: str
    supervisor_id: str
    lead_ids: dict[str, str]
    now: datetime
    dsn: str


def _alembic_upgrade(database_url: str) -> None:
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    }
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade 失败：{result.stderr}")


def _wait_health(base_url: str, timeout: float = 40.0, log_path: Path | None = None) -> None:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    # trust_env=False：本机回环请求不读 HTTP(S)_PROXY / NO_PROXY（本机代理变量里有 [::1]，
    # httpx 解析会报 Invalid port），联调脚本一律直连。
    client = httpx.Client(trust_env=False, timeout=2.0)
    try:
        while time.time() < deadline:
            try:
                response = client.get(base_url + "/healthz")
                if response.status_code == 200:
                    return
            except Exception as exc:  # noqa: BLE001 - 启动期重试
                last_error = exc
            time.sleep(0.3)
    finally:
        client.close()
    hint = ""
    if log_path and log_path.exists():
        hint = "\nuvicorn 日志：\n" + log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
    raise RuntimeError(f"uvicorn 未就绪：{last_error}{hint}")


@contextmanager
def demo_environment(*, port: int = 8401, pg_port: int | None = None, seed_owned: int = 29, seed_pool: int = 3):
    pg = TempPostgres(port=pg_port or int(os.environ.get("DEMO_PG_PORT", "15402")))
    uvicorn: subprocess.Popen | None = None
    log_path = ROOT / "var" / "uvicorn-demo.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        pg.start()
        database = pg.create_database("clawhunt2801_demo")
        dsn = pg.dsn_sqlalchemy(database)
        _alembic_upgrade(dsn)

        now = datetime.now(timezone.utc).replace(microsecond=0)
        from app.db import build_session_factory, create_engine_from_url

        engine = create_engine_from_url(dsn)
        factory = build_session_factory(engine)
        with factory() as session:
            seeded = seed(session, now=now, owned_count=seed_owned, pool_count=seed_pool)
        engine.dispose()

        env = {
            **os.environ,
            "DATABASE_URL": dsn,
            "ENABLE_TEST_CLOCK": "1",
            "APP_ENV": "demo",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
        }
        log_file = open(log_path, "w", encoding="utf-8")
        uvicorn = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=str(ROOT),
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        _wait_health(base_url, log_path=log_path)

        # 把进程时钟拨到种子时间，后续用例自己 advance。
        clock_client = httpx.Client(trust_env=False, timeout=5.0)
        try:
            response = clock_client.post(
                base_url + "/api/v1/_test/clock", json={"now": now.isoformat()}
            )
            response.raise_for_status()
        finally:
            clock_client.close()

        yield DemoEnv(
            base_url=base_url,
            actor_id=str(seeded["actor"].id),
            supervisor_id=str(seeded["supervisor"].id),
            lead_ids={key: str(lead.id) for key, lead in seeded["leads"].items()},
            now=now,
            dsn=dsn,
        )
    finally:
        if uvicorn is not None:
            uvicorn.terminate()
            try:
                uvicorn.wait(timeout=15)
            except subprocess.TimeoutExpired:
                uvicorn.kill()
                uvicorn.wait(timeout=10)
        pg.cleanup()
