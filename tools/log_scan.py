# -*- coding: utf-8 -*-
"""日志失败扫描:一批日志里有没有「失败/异常」,排除掉已知无害的。

为什么单独一个工具:这几天抓到的三个 bug 全是同一种形态 ——
错误被 `except Exception` 兜住,只写一行日志,没人读。
静态自检(selfcheck)看不到运行时日志,所以得有个便宜的、每天能跑的东西。

    python tools/log_scan.py                 # 扫最近 3 天的日志
    python tools/log_scan.py --days 7
    python tools/log_scan.py --dir ../ashare-quant/logs

退出码 0 = 干净,1 = 有可疑行。
"""
from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 真出事了才匹配
BAD = re.compile(r"失败[::]|Traceback|ImportError|Connection refused|"
                 r"ModuleNotFoundError|OperationalError|AttributeError|"
                 r"TypeError|KeyError|没结果")

# 已知无害:进度行、开关没开、幂等跳过
BENIGN = [
    re.compile(r"成功 \d+ 失败 0"),
    re.compile(r"未开启"),
    re.compile(r"已有 \d+ 只,跳过"),
    re.compile(r"没有需要快照的账户"),
    re.compile(r"回填 0 条"),
]


def scan_file(path: Path) -> list[dict]:
    out: list[dict] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return out
    for i, line in enumerate(lines, 1):
        if not BAD.search(line):
            continue
        if any(b.search(line) for b in BENIGN):
            continue
        out.append({"file": path.name, "line": i, "text": line.strip()[:160]})
    return out


def scan(log_dir: Path, days: int = 3, now: float | None = None) -> list[dict]:
    if not log_dir.exists():
        return []
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    bad: list[dict] = []
    for p in sorted(log_dir.glob("*.log")):
        try:
            if p.stat().st_mtime < cutoff:
                continue
        except OSError:
            continue
        bad.extend(scan_file(p))
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(ROOT / "logs"))
    ap.add_argument("--days", type=int, default=3)
    args = ap.parse_args()
    bad = scan(Path(args.dir), args.days)
    if not bad:
        print(f"日志扫描:最近 {args.days} 天没有可疑行({args.dir})")
        return 0
    print(f"日志扫描:发现 {len(bad)} 行可疑")
    for b in bad[:40]:
        print(f"  {b['file']}:{b['line']}  {b['text']}")
    if len(bad) > 40:
        print(f"  … 还有 {len(bad) - 40} 行")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
