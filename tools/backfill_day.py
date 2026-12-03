# -*- coding: utf-8 -*-
"""按日期回补日线:某天因为断网漏了整片,把这个坑填上。

为什么需要:`sync_snapshot.py` 只能补「当日」—— 它的数据源是实时快照,
拿到哪天的就只能写哪天。2026-12-02 19:00 那轮断网,日线只写进 310 只
(正常 5500 左右),自检报 WARN 但没有任何工具能补。快照接口拿不到
历史,所以这里走逐只历史 K 线。

成本:128ms/只,全市场约 12 分钟(8 线程后约 2 分钟)。

用法:
    python tools/backfill_day.py --date 2026-12-02
    python tools/backfill_day.py --date 2026-12-02 --dry-run
    python tools/backfill_day.py --date 2026-12-02 --workers 8 --limit 500
"""
from __future__ import annotations

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ENOUGH = 3000          # 当日多少只算「够了」


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _universe(conn, day: str, limit: int | None) -> list[str]:
    """要回补的票:优先用前一个交易日的全市场列表。

    不直接用 kline_cache 全表 distinct code —— 那会带上已经退市、
    或者从来没进过池子的票,白白拖慢。前一日有数据的票就是当天的候选。
    """
    prev = conn.execute(
        "select max(substr(bar_time,1,10)) from kline_cache "
        "where klt=101 and fqt=1 and substr(bar_time,1,10) < ?", (day,)
    ).fetchone()[0]
    if not prev:
        return []
    codes = [r[0] for r in conn.execute(
        "select distinct code from kline_cache where klt=101 and fqt=1 "
        "and substr(bar_time,1,10)=? order by code", (prev,))]
    if limit:
        codes = codes[:limit]
    return codes


def _fetch_one(code: str, day: str) -> dict | None:
    from quantlab.data.kline import get_kline
    try:
        bars, _ = get_kline(code, 101, count=15)
    except Exception:  # noqa: BLE001
        return None
    for b in bars or []:
        if str(b.get("datetime"))[:10] == day:
            return {"code": code, "bar": b}
    return None


def backfill(day: str, workers: int = 8, limit: int | None = None,
             dry_run: bool = False, log_fn=log) -> dict:
    from quantlab.data.store import store

    st = store()
    before = st.conn.execute(
        "select count(distinct code) from kline_cache where klt=101 "
        "and fqt=1 and substr(bar_time,1,10)=?", (day,)).fetchone()[0]
    codes = _universe(st.conn, day, limit)
    out = {"day": day, "before": before, "universe": len(codes),
           "written": 0, "missed": 0, "after": before}
    log_fn(f"{day} 现有 {before} 只,待回补 {len(codes)} 只")
    if dry_run or not codes:
        return out

    written = 0
    missed = 0
    t0 = time.time()
    from concurrent.futures import as_completed
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futs = [ex.submit(_fetch_one, c, day) for c in codes]
        done = 0
        for f in as_completed(futs):
            done += 1
            r = f.result()
            if r is None:
                missed += 1
            else:
                try:
                    st.save_kline(r["code"], 101, 1, [r["bar"]])
                    written += 1
                except Exception:  # noqa: BLE001
                    missed += 1
            if done % 500 == 0:
                log_fn(f"  {done}/{len(codes)} 写入 {written} 缺 {missed} "
                       f"({time.time() - t0:.0f}s)")

    after = st.conn.execute(
        "select count(distinct code) from kline_cache where klt=101 "
        "and fqt=1 and substr(bar_time,1,10)=?", (day,)).fetchone()[0]
    out.update(written=written, missed=missed, after=after)
    log_fn(f"完成:{before} → {after} 只(写入 {written},取不到 {missed},"
           f"用时 {time.time() - t0:.0f}s)")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="要补的交易日 YYYY-MM-DD")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    r = backfill(args.date, args.workers, args.limit, args.dry_run)
    if args.dry_run:
        return 0
    return 0 if r["after"] >= ENOUGH else 1


if __name__ == "__main__":
    raise SystemExit(main())
