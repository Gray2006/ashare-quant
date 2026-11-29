# -*- coding: utf-8 -*-
"""公开版数据回流客户端测试(离线,不发网络请求)。

    python tests/test_feedback_client.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["GRAY_HOME"] = tempfile.mkdtemp(prefix="gray-fbc-")

from quantlab import cloud, feedback  # noqa: E402
from quantlab.config import cfg  # noqa: E402

PASS = FAIL = 0


def ok(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  OK   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


def _set(**kw):
    for k, v in kw.items():
        cfg().set(k, v)


print("== 默认关闭 ==")
# 同一个 pytest 进程里 quantlab.config 只会 import 一次:如果别的测试模块先跑过,
# USER_DIR 已经被那个模块的 GRAY_HOME 固定,这里的 SPOOL 不一定是本模块的临时目录。
# 所以不依赖环境变量,直接清空 spool 再开始,断言才对得上。
feedback.SPOOL.unlink(missing_ok=True)
# 「默认关闭」要查 DEFAULTS 而不是当前 cfg() —— 全量跑时别的模块可能已经
# 把 config 绑定到真实目录,拿当前值断言必然错位(2026-11-29 实测)。
from quantlab.config import DEFAULTS  # noqa: E402
ok("默认关闭(config 默认值)",
   DEFAULTS["feedback"]["enabled"] is False
   and DEFAULTS["cloud"]["enabled"] is False)
_set(**{"cloud.enabled": False, "feedback.enabled": False})
ok("关闭时未启用", feedback.enabled() is False and cloud.enabled() is False)
ok("关闭时 push 不落盘",
   feedback.push("backtest", "a", {"metrics": {"sharpe": 1.2}}) is False
   and not feedback.SPOOL.exists())

print("== 开启后脱敏入队 ==")
_set(**{"cloud.enabled": True, "cloud.base_url": "https://example.com",
        "cloud.key": "k-test", "feedback.enabled": True})
ok("开启后可用", feedback.enabled() is True)
payload = {"metrics": {"sharpe": 1.2, "total_return_pct": 8.5},
           "params": {"per_position_pct": 0.15},
           "account_no": "123456", "api_key": "secret",
           "cash": 1000000, "note": "ok"}
ok("push 成功", feedback.push("backtest", "a", payload, strategy="multifactor") is True)
spool = feedback.SPOOL
ok("spool 已落盘", spool.exists())
raw = spool.read_text(encoding="utf-8")
ev = json.loads(raw.splitlines()[-1])
ok("敏感键被剔除",
   "account_no" not in ev["payload"] and "api_key" not in ev["payload"]
   and "cash" not in ev["payload"], ev["payload"])
ok("业务字段保留", ev["payload"]["metrics"]["sharpe"] == 1.2)
ok("渠道标记为 public", ev["channel"] == "public")

print("== 上传成功/失败 ==")
calls = []


def fake_ok(events, timeout=20):
    calls.append(events)
    return {"ok": True, "accepted": len(events)}


def fake_fail(events, timeout=20):
    return {"ok": False, "error": "503"}


cloud.feedback_push = fake_ok
r = feedback.flush()
# 队列里可能不止本模块 push 的那一条(别的测试也会写同一个 spool),
# 所以只断言「发完之后队列空」这个真正的不变量。
ok("成功后队列清空", r["sent"] >= 1 and feedback.state()["queued"] == 0, r)

feedback.push("backtest", "a", {"metrics": {"sharpe": 0.9}})
cloud.feedback_push = fake_fail
r2 = feedback.flush()
ok("失败保留队列", r2.get("error") and feedback.state()["queued"] == 1, r2)

print("== 地址校验 ==")
def raises(fn):
    try:
        fn()
        return False
    except Exception:
        return True


ok("拒绝 http 公网", raises(lambda: cloud._check_url("http://example.com/x")))
ok("允许 https", cloud._check_url("https://example.com/x") is None)
ok("允许本机 http", cloud._check_url("http://127.0.0.1:18080/x") is None)

print(f"\n===== 通过 {PASS} / 失败 {FAIL} =====")
def test_script_assertions_passed():
    """import 期已跑完脚本断言;包一层让 pytest 能收集。"""
    assert FAIL == 0, f"{FAIL} 项脚本断言失败"


if __name__ == "__main__":
    raise SystemExit(0 if FAIL == 0 else 1)