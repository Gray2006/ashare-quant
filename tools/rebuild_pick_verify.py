# -*- coding: utf-8 -*-
"""重建 pick_verify:表被 selftest_ui 的 delete 清空了。

数据源还在:sl_predictions 里有全部预测(note 里带 pick| 的就是涨幅预选),
verify_next_day 会按次日收盘价重新算。这里只是调它一遍。

先用 --dry-run 看有多少条能重建。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv: list[str]) -> int:
    from quantlab.data.store import store

    c = store().conn
    n_pred = c.execute(
        "SELECT COUNT(*) FROM sl_predictions WHERE note LIKE '%pick|%'"
    ).fetchone()[0]
    n_cur = c.execute("SELECT COUNT(*) FROM pick_verify").fetchone()[0]
    print(f"sl_predictions 里 pick 类预测: {n_pred} 条")
    print(f"pick_verify 现有: {n_cur} 条")

    if "--dry-run" in argv:
        # 只估能算出的,不写
        rows = c.execute(
            "SELECT day, code FROM sl_predictions "
            "WHERE note LIKE '%pick|%' GROUP BY day, code"
        ).fetchall()
        print(f"可尝试重建的组合: {len(rows)} 个")
        return 0

    from quantlab.engine import pick_strategy as ps

    total = 0
    # 预测分散在多个账户下(默认账户 / default),每个都要走一遍
    accts = [r[0] for r in c.execute(
        "SELECT DISTINCT account FROM sl_predictions WHERE note LIKE '%pick|%'"
    )]
    for acct in accts:
        for profile in ("steady", "attack"):
            r = ps.verify_next_day(profile=profile, account=acct)
            got = int(r.get("checked") or 0)
            total += got
            if got:
                print(f"  {acct}/{profile}: +{got}")
    after = c.execute("SELECT COUNT(*) FROM pick_verify").fetchone()[0]
    print(f"重建后: {after} 条(本次写入 {total})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
