# -*- coding: utf-8 -*-
"""拉分钟/小时线,存进 kline_cache(klt=scale,fqt=1)。

东财 push2his 拉分钟线会被掐(实测 RemoteDisconnected),新浪这个接口还通:
  https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_=/CN_MarketDataService.getKLineData
  ?symbol=sh600519&scale=5&ma=no&datalen=1023
单次最多 1023 根:
  scale=5  → 约 21 个交易日(做T校准用)
  scale=60 → 约 1 年小时线(日内结构因子用,240 个交易日 × 4 根)

用法:
    python tools/fetch_min5.py                 # 默认一批流动性好的票(5 分钟)
    python tools/fetch_min5.py --scale 60 --top 300   # 300 只小时线(约 1 年)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from quantlab.data import http  # noqa: E402
from quantlab.data.store import store  # noqa: E402

URL = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20_=/"
       "CN_MarketDataService.getKLineData")
HEADERS = {"Referer": "https://finance.sina.com.cn",
           "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

DEFAULT_CODES = [
    "600519", "601318", "600036", "600030", "601888",
    "000001", "000002", "000333", "002415", "002594",
    "300750", "300059", "300760", "688981", "688111",
]


def sina_symbol(code: str) -> str:
    if code.startswith(("6", "9")):
        return "sh" + code
    if code.startswith(("4", "8")):
        return "bj" + code
    return "sz" + code


def fetch(code: str, datalen: int = 1023, scale: int = 5) -> list[dict]:
    txt = http.get_text(URL, params={"symbol": sina_symbol(code),
                                     "scale": str(int(scale)),
                                     "ma": "no", "datalen": str(datalen)},
                        headers=HEADERS, timeout=8.0, retries=2)
    a, b = txt.find("["), txt.rfind("]")
    if a < 0 or b < 0:
        raise ValueError(f"{code} 返回不是 JSONP 数组")
    raw = json.loads(txt[a:b + 1])
    bars = []
    for it in raw:
        day = str(it.get("day") or "")
        if len(day) < 16:
            continue
        bars.append({"datetime": day,
                     "open": float(it["open"]), "high": float(it["high"]),
                     "low": float(it["low"]), "close": float(it["close"]),
                     "volume": float(it.get("volume") or 0),
                     "amount": float(it.get("volume") or 0) * float(it["close"])})
    return bars


def top_liquid(n: int, offset: int = 0, skip_fetched: bool = False,
               scale: int = 5) -> list[str]:
    """按最近一个交易日的成交额取流动性好的 n 只(只取有日线的)。

    offset        跳过前多少名。库里已有的那批通常就是成交额最大的,
                  不加 offset 会反复抓同一批,白跑。
    skip_fetched  跳过已经有该周期(K 线)数据的票。
    """
    from quantlab.data.kline import complete_day

    st = store()
    # 用 complete_day 而不是 max(bar_time):盘中只有十几只票落库,
    # 拿今天当基准选不出票(踩过一次)。
    day = complete_day()
    if not day:
        return []
    rows = st.conn.execute(
        "select code, sum(coalesce(amount,0)) amt from kline_cache "
        "where klt=101 and fqt=1 and bar_time=? "
        # 只取 6 位股票代码:idx:399001 这类指数伪代码成交额最大,
        # 不过滤的话永远排在最前面(踩过一次)
        "and length(code)=6 and substr(code,1,1) in ('0','3','6') "
        "group by code order by amt desc limit ? offset ?",
        (day, n, int(offset))).fetchall()
    codes = [r["code"] for r in rows if r["amt"] and r["amt"] > 0]
    if skip_fetched:
        have = {r[0] for r in st.conn.execute(
            "select distinct code from kline_cache where klt=? and fqt=1",
            (int(scale),))}
        codes = [c for c in codes if c not in have]
    return codes


def merge_sticky(top: list[str], sticky: list[str], cap: int = 450) -> list[str]:
    """流动性前 N ∪ 已有历史的票(上限 cap)。

    为什么要 sticky:按成交额取票会轮换,轮换出去的那批 5 分钟线就断档,
    以后做微观结构审计时每只票的天数参差不齐。把已经有历史的票继续抓,
    覆盖率才连贯。
    """
    seen = set()
    out = []
    for c in list(top) + list(sticky):
        if c and c not in seen:
            seen.add(c)
            out.append(c)
        if len(out) >= int(cap):
            break
    return out


def codes_with_min5(min_days: int = 5, limit: int = 150,
                    exclude: set[str] | None = None) -> list[str]:
    """已经有 5 分钟历史的票(按天数从多到少,最多 limit 只)。

    exclude:要跳过的票(通常是当日流动性前 N)。**必须先排除再截断** ——
    以前是在 SQL 里 LIMIT 之后再和 top 求并集,而天数最多的那批票往往
    就在 top 里,limit 全被重复项吃光,轮换出局的票救不回来,
    结果是「有历史的票在库里躺着,但每天不再抓」,覆盖一天天断档。
    """
    try:
        from quantlab.data.store import store
        rows = store().conn.execute(
            "SELECT code, COUNT(DISTINCT substr(bar_time,1,10)) d "
            "FROM kline_cache WHERE klt=5 GROUP BY code HAVING d>=? "
            "ORDER BY d DESC", (int(min_days),)).fetchall()
        skip = exclude or set()
        out = [str(r["code"]) for r in rows if str(r["code"]) not in skip]
        return out[:int(limit)]
    except Exception:  # noqa: BLE001
        return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", default="")
    ap.add_argument("--datalen", type=int, default=1023)
    ap.add_argument("--scale", type=int, default=5,
                    help="K 线周期:5=5分钟(约21天),60=小时线(约1年)")
    ap.add_argument("--sleep", type=float, default=0.6)
    ap.add_argument("--top", type=int, default=0, help="按成交额取前 N 只")
    ap.add_argument("--offset", type=int, default=0, help="从第几名开始取")
    ap.add_argument("--skip-fetched", action="store_true",
                    help="跳过已经有该周期数据的票")
    args = ap.parse_args()
    codes = [c.strip() for c in (args.codes or "").split(",") if c.strip()]
    if not codes and args.top > 0:
        codes = top_liquid(args.top, offset=args.offset,
                           skip_fetched=args.skip_fetched, scale=args.scale)
        print(f"按成交额取 {len(codes)} 只(offset={args.offset})", flush=True)
    if not codes:
        codes = DEFAULT_CODES

    st = store()
    ok, fail = 0, []
    for i, code in enumerate(codes, 1):
        try:
            bars = fetch(code, args.datalen, scale=args.scale)
            st.save_kline(code, int(args.scale), 1, bars)
            ok += 1
            print(f"[{i}/{len(codes)}] {code} {len(bars)} 根 "
                  f"{bars[0]['datetime']} → {bars[-1]['datetime']}", flush=True)
        except Exception as e:  # noqa: BLE001
            fail.append(code)
            print(f"[{i}/{len(codes)}] {code} 失败 {str(e)[:80]}", flush=True)
        time.sleep(args.sleep)
    print(f"完成 {ok}/{len(codes)}，失败 {fail}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
