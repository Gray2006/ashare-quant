# -*- coding: utf-8 -*-
"""按流动性批量抓新闻/公告,把覆盖率从「预测目标那几十只」提到整池。

为什么:新闻这条线一直做不了横截面,不是数据源不行,是**抓得太少** ——
原来只抓 forecast 的预测目标(约 70 只),覆盖 1.2%。
实测抓一只约 0.5 秒,8 线程抓 1000 只 ≈ 1 分钟,成本可以忽略。

    python tools/collect_news.py                 # 默认流动性前 300
    python tools/collect_news.py --top 1000
    python tools/collect_news.py --dry-run       # 只看名单和预估
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=300)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    from tools.fetch_min5 import top_liquid
    codes = top_liquid(int(args.top))
    if not codes:
        print("取不到票列表")
        return 1
    print(f"池子 {len(codes)} 只,预计 {len(codes) * 0.5 / max(1, args.workers) / 60:.1f} 分钟")
    if args.dry_run:
        return 0

    from quantlab.data import newsdb
    t0 = time.time()
    state = {"last": 0}

    def progress(done: int, total: int) -> None:
        if done - state["last"] >= 50 or done == total:
            state["last"] = done
            print(f"  {done}/{total} ({time.time() - t0:.0f}s)")

    res = newsdb.prefetch(codes, pages=int(args.pages), notices=40,
                          workers=int(args.workers), progress=progress)
    news = sum(v[0] for v in res.values())
    notice = sum(v[1] for v in res.values())
    print(f"完成 {len(res)} 只 / {time.time() - t0:.0f}s:"
          f"新闻新增 {news} 条,公告新增 {notice} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
