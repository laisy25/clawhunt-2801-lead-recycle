"""跑一遍 pytest 并把原始输出写进 evidence/tests.txt（UTF-8，汇总行用 python -m pytest）。

    python scripts/refresh_evidence.py

测试跑在真实 PostgreSQL 16 上（脚本自动起停临时实例，见 tests/conftest.py）。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"


def main() -> int:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    result = subprocess.run(
        [sys.executable, "-m", "pytest"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    output = result.stdout + result.stderr
    summary = ""
    for line in output.splitlines():
        if re.search(r"\d+ (passed|failed|error)", line):
            summary = line.strip()

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    header = [
        "工单 2801 · pytest 原始输出",
        "数据库：真实 PostgreSQL 16.9（本机二进制，临时实例，脚本已起停）",
        "命令：python -m pytest",
        "=" * 72,
    ]
    (EVIDENCE / "tests.txt").write_text(
        "\n".join(header + output.splitlines()) + "\n", encoding="utf-8", newline="\n"
    )
    print(output[-4000:])
    print(f"\n汇总行：{summary}")
    return 0 if result.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
