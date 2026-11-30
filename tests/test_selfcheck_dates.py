# -*- coding: utf-8 -*-
"""selfcheck 的「最近交易日」推算:跨月、凌晨、周末都不能误报。"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.selfcheck import expected_last_trading_day  # noqa: E402

passed: list[str] = []
failed: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (passed if cond else failed).append(f"{name} {extra}".strip())


def main() -> int:
    # 2026-11-30 是周一,2026-12-01 是周二
    check("周一收盘后 -> 周一",
          expected_last_trading_day(dt.datetime(2026, 11, 30, 16, 0)) == "2026-11-30")
    check("周一收盘前 -> 上周五",
          expected_last_trading_day(dt.datetime(2026, 11, 30, 10, 0)) == "2026-11-27")
    check("周二凌晨 -> 周一",
          expected_last_trading_day(dt.datetime(2026, 12, 1, 1, 6)) == "2026-11-30")
    check("周二收盘后 -> 周二",
          expected_last_trading_day(dt.datetime(2026, 12, 1, 16, 0)) == "2026-12-01")
    check("周六 -> 周五",
          expected_last_trading_day(dt.datetime(2026, 12, 5, 12, 0)) == "2026-12-04")
    check("周日 -> 周五",
          expected_last_trading_day(dt.datetime(2026, 12, 6, 12, 0)) == "2026-12-04")
    check("15:29 还不算收盘",
          expected_last_trading_day(dt.datetime(2026, 12, 1, 15, 29)) == "2026-11-30")
    check("15:30 算收盘",
          expected_last_trading_day(dt.datetime(2026, 12, 1, 15, 30)) == "2026-12-01")

    print(f"通过 {len(passed)} / 失败 {len(failed)}")
    for f in failed:
        print("  FAIL", f)
    return 1 if failed else 0


def test_expected_last_trading_day_passed() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
