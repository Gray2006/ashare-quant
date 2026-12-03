# -*- coding: utf-8 -*-
"""回补工具:选票逻辑和缺失判定。

2026-12-02 那轮断网,日线只写进 310 只(正常 5500)。sync_snapshot 只能补
「当日」(数据源是实时快照),补历史必须逐只拉 K 线 —— 所以有了 backfill_day。

    python tests/test_backfill_day.py
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.backfill_day import ENOUGH, _universe  # noqa: E402

passed: list[str] = []
failed: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (passed if cond else failed).append(f"{name} {extra}".strip())


def _mem() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        "CREATE TABLE kline_cache(code TEXT, klt INT, fqt INT, bar_time TEXT)")
    return conn


def main() -> int:
    # 1. 候选来自「前一个交易日」,不是全表
    c = _mem()
    c.executemany(
        "INSERT INTO kline_cache VALUES(?,101,1,?)",
        [("600000", "2026-12-01"), ("600001", "2026-12-01"),
         ("600002", "2026-12-02"),          # 当天已有的不该再进候选
         ("600003", "2026-11-28")])         # 更早的也不该
    codes = _universe(c, "2026-12-02", None)
    check("候选取前一交易日", set(codes) == {"600000", "600001"}, f"实际 {codes}")

    # 2. limit 生效
    c2 = _mem()
    c2.executemany("INSERT INTO kline_cache VALUES(?,101,1,?)",
                   [(f"60000{i}", "2026-12-01") for i in range(5)])
    check("limit 生效", len(_universe(c2, "2026-12-02", 3)) == 3)

    # 3. 没有更早数据时返回空(不能拿全表瞎补)
    c3 = _mem()
    check("空库返回空", _universe(c3, "2026-12-02", None) == [])

    # 4. 只认 klt=101 且 fqt=1
    c4 = _mem()
    c4.executemany("INSERT INTO kline_cache VALUES(?,?,1,?)",
                   [("600000", 5, "2026-12-01"),
                    ("600001", 101, "2026-12-01")])
    codes4 = _universe(c4, "2026-12-02", None)
    check("只取日线不复权", codes4 == ["600001"], f"实际 {codes4}")

    # 5. 阈值常量合理
    check("ENOUGH 与自检一致", ENOUGH == 3000, f"实际 {ENOUGH}")

    print(f"通过 {len(passed)} / 失败 {len(failed)}")
    for f in failed:
        print("  FAIL", f)
    return 1 if failed else 0


def test_backfill_day_passed() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
