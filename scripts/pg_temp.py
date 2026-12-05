"""本机临时 PostgreSQL 16 实例管理（Windows 上无 Docker，用库内自带的 pgsql 二进制）。

- initdb 一次，用 `wscript.exe //B //Nologo pg-hidden-start.vbs <数据目录> <端口>` 隐藏启动，
  不让服务端进程在桌面上弹窗（也不前台裸跑 postgres.exe）。
- 停止用 pg_ctl -m fast stop（带 CREATE_NO_WINDOW），退出前都能真正停掉。
- 端口先探测空闲再分配；启动后轮询 pg_isready + psycopg 连接直到就绪。
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[3]
PG_BIN_HINT = WORKSPACE / "_pg" / "ext" / "pgsql" / "bin"
VBS_HINT = WORKSPACE / "clawhunt-mcp" / "pg-hidden-start.vbs"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

PGUSER = "postgres"


def find_pg_bin(explicit: str | os.PathLike | None = None) -> Path:
    exe = "postgres.exe" if os.name == "nt" else "postgres"
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("PG_BIN"):
        candidates.append(Path(os.environ["PG_BIN"]))
    found = shutil.which("postgres")
    if found:
        candidates.append(Path(found).parent)
    candidates.extend([PG_BIN_HINT])
    for base in (WORKSPACE, WORKSPACE.parent):
        candidates.append(base / "_pg" / "ext" / "pgsql" / "bin")
    for candidate in candidates:
        if candidate and (candidate / exe).exists():
            return candidate
    raise RuntimeError(
        "找不到 PostgreSQL 二进制；请设置 PG_BIN 指向 pgsql/bin，或安装 PostgreSQL 16。"
    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(args: list[str], *, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env or os.environ.copy(),
        creationflags=CREATE_NO_WINDOW,
    )


class TempPostgres:
    def __init__(
        self,
        *,
        data_dir: str | os.PathLike | None = None,
        port: int | None = None,
        pg_bin: str | os.PathLike | None = None,
        keep: bool = False,
    ) -> None:
        self.pg_bin = find_pg_bin(pg_bin)
        self.port = port or free_port()
        self.keep = keep
        if data_dir:
            self.data_dir = Path(data_dir)
        else:
            # 放在仓库 var/ 下：initdb 在 Windows 上要改数据目录 ACL，
            # 系统临时目录会被拒（Permission denied），用户目录下的子目录可以。
            base = Path(__file__).resolve().parents[1] / "var"
            base.mkdir(parents=True, exist_ok=True)
            self.data_dir = Path(tempfile.mkdtemp(prefix="pg-", dir=base))
        self.log_file = self.data_dir / "server.log"
        self.started = False

    # --- lifecycle -----------------------------------------------------
    def initdb(self) -> None:
        if (self.data_dir / "PG_VERSION").exists():
            return
        result = _run(
            [
                str(self.pg_bin / "initdb.exe" if os.name == "nt" else self.pg_bin / "initdb"),
                "-D",
                str(self.data_dir),
                "-U",
                PGUSER,
                "-A",
                "trust",
                "-E",
                "UTF8",
                "--locale=C",
                "--no-sync",
            ]
        )
        if result.returncode != 0:
            raise RuntimeError(f"initdb 失败：{result.stderr or result.stdout}")

    def start(self, timeout: float = 30.0) -> "TempPostgres":
        self.initdb()
        if os.name == "nt" and VBS_HINT.exists():
            cmd = [
                "wscript.exe",
                "//B",
                "//Nologo",
                str(VBS_HINT),
                str(self.data_dir),
                str(self.port),
                str(self.log_file),
            ]
            result = _run(cmd)
            if result.returncode != 0:
                raise RuntimeError(f"隐藏启动失败：{result.stderr or result.stdout}")
        else:
            result = _run(
                [
                    str(self.pg_bin / "pg_ctl.exe" if os.name == "nt" else self.pg_bin / "pg_ctl"),
                    "-D",
                    str(self.data_dir),
                    "-l",
                    str(self.log_file),
                    "-o",
                    f"-p {self.port} -h 127.0.0.1",
                    "-w",
                    "start",
                ]
            )
            if result.returncode != 0:
                raise RuntimeError(f"pg_ctl start 失败：{result.stderr or result.stdout}")
        self._wait_ready(timeout)
        self.started = True
        return self

    def _wait_ready(self, timeout: float) -> None:
        import psycopg

        deadline = time.time() + timeout
        last_error: Exception | None = None
        while time.time() < deadline:
            try:
                with psycopg.connect(self.dsn_psycopg("postgres"), connect_timeout=2) as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1")
                    last_error = None
                    return
            except Exception as exc:  # noqa: BLE001 - 启动期重试
                last_error = exc
                time.sleep(0.25)
        raise RuntimeError(f"PostgreSQL 未在 {timeout}s 内就绪：{last_error}")

    def stop(self) -> None:
        if not self.started and not (self.data_dir / "postmaster.pid").exists():
            return
        _run(
            [
                str(self.pg_bin / "pg_ctl.exe" if os.name == "nt" else self.pg_bin / "pg_ctl"),
                "-D",
                str(self.data_dir),
                "-m",
                "fast",
                "-w",
                "stop",
            ]
        )
        self.started = False

    def cleanup(self) -> None:
        self.stop()
        if not self.keep and self.data_dir.exists():
            shutil.rmtree(self.data_dir, ignore_errors=True)

    # --- dsn helpers ---------------------------------------------------
    def dsn_psycopg(self, database: str = "postgres") -> str:
        return f"postgresql://{PGUSER}@127.0.0.1:{self.port}/{database}"

    def dsn_sqlalchemy(self, database: str = "postgres") -> str:
        return f"postgresql+psycopg://{PGUSER}@127.0.0.1:{self.port}/{database}"

    def create_database(self, name: str | None = None) -> str:
        import psycopg

        name = name or f"clawhunt2801_{uuid.uuid4().hex[:8]}"
        with psycopg.connect(self.dsn_psycopg("postgres"), autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f'CREATE DATABASE "{name}"')
        return name

    def __enter__(self) -> "TempPostgres":
        return self.start()

    def __exit__(self, *_exc) -> None:
        self.cleanup()


def main() -> int:
    with TempPostgres(keep=True) as pg:
        print(f"PG {pg.pg_bin} 就绪：{pg.dsn_sqlalchemy()}")
        print(f"数据目录：{pg.data_dir}")
        print("按 Ctrl+C 停止")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
