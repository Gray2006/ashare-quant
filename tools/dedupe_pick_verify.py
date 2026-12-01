# -*- coding: utf-8 -*-
"""清掉 pick_verify 的重复行,并加唯一约束防止再犯。

2026-12-01 发现:表里 131 行只有 71 个 (day, code, profile) 组合,
同一个票被插了 2~3 次。原因是 verify_next_day 的幂等检查读的是
「已完成的集合」,而两个进程(gray-service 定时 + 本地每日维护)同时跑时
都读到「还没验过」,于是各插一条。

后果:所有统计被重复权重污染 —— 11-24 那天 5 只票被记成 51 条,
而那天恰好是最差的一天,直接把整体均值压到 -2.76%。

做法(可回退):
  1. 把要删的行原样写进 reports/pick_verify-backup-<ts>.json
  2. 每组只留 id 最小的一条
  3. 建 UNIQUE(day, code, profile) 索引
  4. 代码侧改 INSERT OR IGNORE

用法:
    python tools/dedupe_pick_verify.py [--dry-run]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def find_dups(conn) -> list[dict]:
    """每组 (day, code, profile) 里除最小 id 之外的都要删。"""
    rows = conn.execute(
        "SELECT id, day, code, profile FROM pick_verify "
        "ORDER BY day, code, profile, id"
    ).fetchall()
    keep: dict[tuple, int] = {}
    doomed: list[dict] = []
    for r in rows:
        k = (r["day"], r["code"], r["profile"])
        if k not in keep:
            keep[k] = r["id"]
        else:
            doomed.append({"id": r["id"], "day": r["day"],
                           "code": r["code"], "profile": r["profile"]})
    return doomed


def dedupe(conn, dry_run: bool = False) -> dict:
    doomed = find_dups(conn)
    total = conn.execute("SELECT COUNT(*) FROM pick_verify").fetchone()[0]
    out = {"before": total, "removed": len(doomed), "after": total - len(doomed)}
    if not doomed or dry_run:
        out["backup"] = None
        return out
    # 先原样留档,再动手
    reports = ROOT / "reports"
    reports.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = reports / f"pick_verify-backup-{stamp}.json"
    full = []
    for d in doomed:
        row = conn.execute("SELECT * FROM pick_verify WHERE id=?", (d["id"],)).fetchone()
        full.append(dict(row))
    path.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    with conn:
        conn.executemany("DELETE FROM pick_verify WHERE id=?",
                         [(d["id"],) for d in doomed])
    out["backup"] = str(path)
    return out


def ensure_unique_index(conn) -> bool:
    """建唯一索引;还有重复就返回 False,不乱建。"""
    if find_dups(conn):
        return False
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_pv_day_code_profile "
        "ON pick_verify(day, code, profile)"
    )
    return True


def main(argv: list[str]) -> int:
    from quantlab.data.store import store

    dry = "--dry-run" in argv
    conn = store().conn
    r = dedupe(conn, dry_run=dry)
    print(f"before {r['before']} / removed {r['removed']} / after {r['after']}")
    if r.get("backup"):
        print("备份:", r["backup"])
    if not dry:
        ok = ensure_unique_index(conn)
        print("唯一索引:", "已建立" if ok else "仍有重复,跳过")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
