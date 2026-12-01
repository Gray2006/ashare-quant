# -*- coding: utf-8 -*-
"""pick_verify 去重:唯一索引要挡住并发重复写入。

2026-12-01 的教训:幂等检查读的是「已完成集合」,两个进程同时跑时
都读到「还没验过」,于是同一个票被插 2~3 次 —— 131 行只对应 71 个组合,
所有统计(胜率/均值/置信区间)全被带偏。

    python tests/test_pick_verify_dedupe.py
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

passed: list[str] = []
failed: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (passed if cond else failed).append(f"{name} {extra}".strip())


def _schema() -> str:
    from quantlab.engine.pick_strategy import _SCHEMA
    return _SCHEMA


def _mem(tables: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    # 只要 pick_verify 那一段,别的表无所谓
    sql = tables if tables is not None else _schema()
    conn.executescript(sql)
    return conn


def _insert(conn, day, code, profile, ret=0.01):
    conn.execute(
        "INSERT OR IGNORE INTO pick_verify(run_id,profile,day,code,score,sigma,"
        "exp_abs,target,t1_ret,t1_high,t1_low,win,hit,verified) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (None, profile, day, code, None, None, None, 0.02, ret, ret, ret, 1, 0, 1.0),
    )


def main() -> int:
    # 1. schema 里带了唯一索引
    check("schema 含唯一索引", "uq_pv_day_code_profile" in _schema())

    # 2. 同一 (day, code, profile) 插两次,只留一条
    c = _mem()
    _insert(c, "2026-11-24", "600026", "attack")
    _insert(c, "2026-11-24", "600026", "attack")
    n = c.execute("SELECT COUNT(*) FROM pick_verify").fetchone()[0]
    check("重复插入被挡住", n == 1, f"实际 {n} 条")

    # 3. 不同 profile 要允许并存(同一票可以同时被两个档位选中)
    _insert(c, "2026-11-24", "600026", "steady")
    n = c.execute("SELECT COUNT(*) FROM pick_verify").fetchone()[0]
    check("不同 profile 允许共存", n == 2, f"实际 {n} 条")

    # 4. 不同日子同一票允许
    _insert(c, "2026-11-25", "600026", "attack")
    n = c.execute("SELECT COUNT(*) FROM pick_verify").fetchone()[0]
    check("不同日期允许共存", n == 3, f"实际 {n} 条")

    # 5. 去重工具:每组留 id 最小的一条
    from tools.dedupe_pick_verify import find_dups

    c2 = sqlite3.connect(":memory:")
    c2.row_factory = sqlite3.Row
    c2.executescript("CREATE TABLE pick_verify("
                     "id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, "
                     "code TEXT, profile TEXT)")
    for _ in range(3):
        c2.execute("INSERT INTO pick_verify(day,code,profile) "
                   "VALUES('2026-11-18','000703','steady')")
    c2.execute("INSERT INTO pick_verify(day,code,profile) "
               "VALUES('2026-11-18','000933','steady')")
    dup = find_dups(c2)
    check("find_dups 找出多余行", len(dup) == 2, f"实际 {len(dup)} 条")
    check("find_dups 只删重复组的多余条",
          all(d["code"] == "000703" for d in dup))

    # 6. 空表不报错
    c3 = sqlite3.connect(":memory:")
    c3.row_factory = sqlite3.Row
    c3.executescript("CREATE TABLE pick_verify("
                     "id INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, "
                     "code TEXT, profile TEXT)")
    check("空表 find_dups 返回空", find_dups(c3) == [])

    print(f"通过 {len(passed)} / 失败 {len(failed)}")
    for f in failed:
        print("  FAIL", f)
    return 1 if failed else 0


def test_pick_verify_dedupe_passed() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
