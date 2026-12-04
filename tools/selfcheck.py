# -*- coding: utf-8 -*-
"""静态自检:数据完整性、缓存状态、性能热点、磁盘占用。

不联网,不写数据,只读。跑完给一份体检报告。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OK, WARN, BAD = "OK", "WARN", "BAD"
rows: list[tuple[str, str, str]] = []


def mark(level: str, item: str, detail: str) -> None:
    rows.append((level, item, detail))
    print(f"[{level:>4}] {item:<28} {detail}", flush=True)


def expected_last_trading_day(now=None) -> str:
    """最近一个「收盘后本该已经有数据」的交易日(不含节假日)。

    为什么需要:原来拿 `today[:8]` 和最新日期比字符串,跨月就误报。
    更根本的是——凌晨跑自检时当天还没开盘,要求「最新=今天」必然报 WARN,
    这种狼来了会让人习惯性忽略 WARN。
    """
    import datetime as dt
    now = now or dt.datetime.now()
    day = now.date()
    # 收盘 15:00,留半小时给入库
    if day.weekday() < 5 and (now.hour, now.minute) >= (15, 30):
        cand = day
    else:
        cand = day - dt.timedelta(days=1)
    while cand.weekday() >= 5:
        cand -= dt.timedelta(days=1)
    return cand.isoformat()


def check_db() -> None:
    from quantlab.data.store import store
    db = ROOT / "data" / "quantlab.db"
    if not db.exists():
        mark(BAD, "quantlab.db", "不存在")
        return
    size = db.stat().st_size / 1e9
    mark(OK if size < 8 else WARN, "quantlab.db", f"{size:.2f} GB")

    c = store().conn
    try:
        n, lo, hi = c.execute(
            "select count(*), min(bar_time), max(bar_time) from kline_cache "
            "where klt=101 and fqt=1").fetchone()
        mark(OK, "日线", f"{n:,} 根 {lo}~{hi}")
        codes = c.execute(
            "select count(distinct code) from kline_cache where klt=101 and fqt=1"
        ).fetchone()[0]
        mark(OK if codes > 4000 else WARN, "日线股票数", f"{codes}")
        n5 = c.execute(
            "select count(distinct code) from kline_cache where klt=5 and fqt=1"
        ).fetchone()[0]
        mark(OK if n5 >= 40 else WARN, "5分钟线股票数", f"{n5}(做T/学习要用)")
        # 最近交易日缺口
        last = c.execute(
            "select max(bar_time) from kline_cache where klt=101 and fqt=1"
        ).fetchone()[0]
        today = time.strftime("%Y-%m-%d")
        expect = expected_last_trading_day()
        mark(OK if last and last >= expect else WARN, "日线新鲜度",
             f"最新 {last} / 应到 {expect}(今天 {today})")

        # 最近 5 个交易日的每日覆盖 —— 只看总数会被「历史很全、最近很空」骗过。
        # 2026-11-25 就是这么发现的:11-18 之前每天 5226 只,之后只剩 778 只。
        # 排除不完整的日子(盘中只有零星几只落库),统一走 complete_day 的口径
        from quantlab.data.kline import complete_day
        done_day = complete_day()
        days = c.execute(
            "select bar_time, count(*) n from kline_cache where klt=101 and fqt=1 "
            "and bar_time <= ? group by bar_time order by bar_time desc limit 5",
            (done_day or today,)).fetchall()
        thin = [(r["bar_time"], r["n"]) for r in days if r["n"] < 3000]
        if thin:
            mark(WARN, "最近几日覆盖",
                 "; ".join(f"{d}={n}" for d, n in thin)
                 + " (<3000 只,跑 tools/sync_snapshot.py 补)")
        else:
            mark(OK, "最近几日覆盖",
                 " ".join(f"{str(r['bar_time'])[5:]}={r['n']}" for r in days))
    except Exception as e:  # noqa: BLE001
        mark(BAD, "kline_cache", str(e)[:60])


def check_caches() -> None:
    fin = ROOT / "data" / "finance_pit.json"
    if fin.exists():
        try:
            d = json.loads(fin.read_text(encoding="utf-8"))
            periods = sum(len(v) for v in d.values())
            mark(OK, "财务 PIT 缓存", f"{len(d)} 只 / {periods} 期 "
                                     f"{fin.stat().st_size / 1e6:.1f} MB")
        except Exception as e:  # noqa: BLE001
            mark(BAD, "财务 PIT 缓存", f"读不出:{str(e)[:50]}")
    else:
        mark(WARN, "财务 PIT 缓存", "还没拉")

    hm_db = ROOT / "hotmoney.db"
    if hm_db.exists():
        import sqlite3
        try:
            c = sqlite3.connect(str(hm_db))
            n, lo, hi = c.execute(
                "select count(*), min(day), max(day) from lhb_seats").fetchone()
            seats = c.execute("select count(distinct seat) from lhb_seats").fetchone()[0]
            c.close()
            mark(OK if n > 1000 else WARN, "龙虎榜席位",
                 f"{n} 条 / {seats} 席位 / {lo}~{hi}")
        except Exception as e:  # noqa: BLE001
            mark(BAD, "龙虎榜席位", str(e)[:50])
    else:
        mark(WARN, "龙虎榜席位", "还没采集")


def check_factor_lib() -> None:
    from quantlab.engine import factor_mine as fm
    lib = fm.load_library()
    if not lib:
        mark(WARN, "因子库", "空的")
        return
    with_audit = sum(1 for x in lib if x.get("audit"))
    from collections import Counter
    cnt = Counter(x.get("status") or "未审" for x in lib)
    mark(OK, "因子库", f"{len(lib)} 条,{with_audit} 条有审计记录")
    mark(OK if with_audit else WARN, "因子审计覆盖",
         ", ".join(f"{k}={v}" for k, v in cnt.most_common()))
    # 统一试验台账 —— 多重检验的分母。手写这个数字一定会偏
    # (实测同时存在 143/133/63/72 四本互不相等的账),所以要有体检项盯着。
    try:
        from quantlab.engine import trial_log as tl
        s = tl.summary()
        n = int(s.get("unique_exprs") or 0)
        if n == 0:
            mark(WARN, "试验台账", "空的(多重检验没有分母)")
        else:
            spaces = ",".join(f"{k}={v}" for k, v in
                              (s.get("by_space") or {}).items())
            mark(OK, "试验台账",
                 f"{n} 个去重假设,Bonferroni 门槛 t≥{s['min_t_bonferroni']}"
                 f" [{spaces}]")
    except Exception as e:  # noqa: BLE001
        mark(WARN, "试验台账", f"读不出来:{type(e).__name__}")


def check_perf() -> None:
    """几个最常走的路径的耗时。

    阈值怎么定的(2026-12-04 实测分解):
      _panel 从库里捞 300 只×250 天,5.1s,占这条路径 90% 以上;
      _factor_panel 里的纯求值只要 0.49s,剩下的是把宽表拆成逐票
      DataFrame(_frames,无缓存,每次重建 300 个)。

    原来的阈值(3s / 1s)是数据量还小的时候拍的,数据一涨就必然越线,
    而越线并不代表哪里坏了 —— 这种必然会发生一次的 WARN 没有信息量。
    现在按「不随数据量增长的部分」定阈值:
      求值走的是 numpy 逐票计算,和库里有多少行无关,给到 2s 足够宽;
      _panel 受数据量影响,只报不判(WARN 门槛放到 12s,远离正常波动)。
    """
    from quantlab.engine import factor_mine as fm
    t = time.time()
    panel = fm._panel(days=250, max_stocks=300, market="a")
    dt = time.time() - t
    mark(OK if dt < 12 else WARN, "取面板(300只×250天)", f"{dt:.2f}s")

    t = time.time()
    fm._factor_panel(panel, "slope(close,20)")
    dt = time.time() - t
    mark(OK if dt < 2 else WARN, "单因子全池求值", f"{dt:.2f}s")

    t = time.time()
    from quantlab.engine import t0_learn as tl
    tl.learn("600519")
    dt = time.time() - t
    mark(OK if dt < 5 else WARN, "做T参数学习(单票)", f"{dt:.2f}s")


def check_interpreter() -> None:
    """解释器自检:依赖缺了要明确说是「跑错 Python」,而不是报一堆 ImportError。

    2026-11-27 踩过:PATH 里的 python 指向 Agents Anywhere 的 connector venv
    (3.12,没有 requests),selfcheck 直接崩在 import 上,看不出是环境问题。
    项目实际用系统 Python 3.13。
    """
    import sys
    exe = sys.executable
    missing = []
    for mod in ("requests", "pandas", "numpy"):
        try:
            __import__(mod)
        except Exception:  # noqa: BLE001
            missing.append(mod)
    if missing:
        mark(BAD, "解释器",
             f"{exe} 缺 {'/'.join(missing)} —— 大概率跑错 Python 了,"
             f"项目用系统 Python 3.13")
    else:
        mark(OK, "解释器", f"{sys.version.split()[0]} @ {exe}")


def check_imports() -> None:
    """核心模块能不能 import(删 import 后的快速回归)。"""
    mods = ["quantlab.engine.dsl", "quantlab.engine.factor_mine",
            "quantlab.engine.factor_analysis", "quantlab.engine.factor_evolve",
            "quantlab.engine.seat_profile", "quantlab.engine.hotmoney_filter",
            "quantlab.engine.finance_pit", "quantlab.engine.cv",
            "quantlab.engine.autotrader", "quantlab.engine.t0_learn",
            "quantlab.broker.sim", "quantlab.data.em"]
    bad = []
    for m in mods:
        try:
            __import__(m)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{m}:{str(e)[:40]}")
    mark(OK if not bad else BAD, "核心模块 import",
         "全部正常" if not bad else "; ".join(bad[:3]))


def main() -> int:
    print("=" * 72)
    print("Gray 量化工作台 · 静态自检")
    print("=" * 72)
    check_interpreter()
    check_imports()
    check_db()
    check_caches()
    check_factor_lib()
    check_perf()

    print("\n" + "=" * 72)
    bad = sum(1 for r in rows if r[0] == BAD)
    warn = sum(1 for r in rows if r[0] == WARN)
    print(f"结论:{len(rows)} 项,{bad} 个 BAD,{warn} 个 WARN")
    for level, item, detail in rows:
        if level != OK:
            print(f"  {level} {item}: {detail}")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
