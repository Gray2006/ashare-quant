# -*- coding: utf-8 -*-
"""回归测试:验证/去重逻辑必须按 (day, code, profile) 三元组。

背景 —— 2026-12-01 一天之内踩了三个坑,都是同一个根因:
把「一只票」和「一个票在某档位下的一次预测」混为一谈。
  1. done 集合用 (day,code),attack 档 51 条被当成「已验过」跳过
  2. prof = profile or _note_profile(note),传参把真实档位覆盖掉
  3. selftest_ui 无条件 delete from pick_verify,清空生产表
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quantlab.engine.pick_strategy import _note_profile  # noqa: E402

passed: list[str] = []
failed: list[str] = []


def check(name: str, cond: bool, extra: str = "") -> None:
    (passed if cond else failed).append(f"{name} {extra}".strip())


def main() -> int:
    # 1. 档位从 note 读,不受外部参数影响
    n_atk = "pick|profile=attack|tgt=0.05|hit=0.1|lose=0.5"
    n_std = "pick|profile=steady|tgt=0.02|hit=0.3|lose=0.4"
    check("note 认出 attack", _note_profile(n_atk) == "attack")
    check("note 认出 steady", _note_profile(n_std) == "steady")

    # 2. 同一只票在两个档位下是两条独立记录(三元组语义)
    rows = [
        ("2026-11-24", "600026", "attack"),
        ("2026-11-24", "600026", "steady"),
    ]
    done = {(d, c, p) for d, c, p in rows}
    check("三元组能区分同一票的两个档位",
          ("2026-11-24", "600026", "attack") in done
          and ("2026-11-24", "600026", "steady") in done)
    check("不存在的档位不在集合里",
          ("2026-11-24", "600026", "other") not in done)

    # 3. 源码里不许再出现无条件清空 pick_verify(跳过注释行)
    src = (ROOT / "tools" / "selftest_ui.py").read_text(encoding="utf-8")
    bad = [ln.strip() for ln in src.splitlines()
           if "delete from pick_verify" in ln.lower()
           and "where" not in ln.lower()
           and not ln.strip().startswith("#")]
    check("selftest_ui 不再整表清空 pick_verify", not bad,
          f"仍有 {len(bad)} 处:{bad[:2]}")

    # 4. verify_next_day 的 done 集合必须是三元组,且档位只从 note 读
    vsrc = (ROOT / "quantlab" / "engine" / "pick_strategy.py").read_text(
        encoding="utf-8")
    check("done 集合含 profile 维度",
          'SELECT day,code,profile FROM pick_verify' in vsrc)
    check("档位只从 note 读",
          "prof = _note_profile(note)" in vsrc)

    print(f"通过 {len(passed)} / 失败 {len(failed)}")
    for f in failed:
        print("  FAIL", f)
    return 1 if failed else 0


def test_pick_verify_triple_key() -> None:
    assert main() == 0


if __name__ == "__main__":
    raise SystemExit(main())
