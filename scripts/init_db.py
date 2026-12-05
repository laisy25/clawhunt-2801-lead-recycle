"""建库入口：按 DATABASE_URL 跑 Alembic 到 head，可选写入虚构演示种子。

    set DATABASE_URL=postgresql+psycopg://user:pass@host:5432/clawhunt2801
    python scripts/init_db.py --seed
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import build_session_factory, create_engine_from_url  # noqa: E402
from app.models import SalesUser  # noqa: E402
from app.seed import seed  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true", help="写入虚构演示数据（29 在跟 + 3 公海）")
    parser.add_argument("--database-url", default=None, help="覆盖 DATABASE_URL")
    args = parser.parse_args()

    settings = Settings.from_env()
    database_url = args.database_url or settings.database_url
    env = {**os.environ, "DATABASE_URL": database_url, "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT),
        env=env,
    )
    if result.returncode != 0:
        return result.returncode

    engine = create_engine_from_url(database_url)
    factory = build_session_factory(engine)
    with factory() as session:
        existing = int(session.execute(select(func.count()).select_from(SalesUser)).scalar_one())
        if args.seed and existing == 0:
            seeded = seed(session, now=datetime.now(timezone.utc).replace(microsecond=0))
            print(f"已写入种子：顾问 A={seeded['actor'].id}，主管 B={seeded['supervisor'].id}")
        elif args.seed:
            print(f"已有 {existing} 个销售账号，跳过种子写入。")
        else:
            print("迁移完成（未写种子）。")
    engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
