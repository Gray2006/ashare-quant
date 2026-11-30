# -*- coding: utf-8 -*-
"""测试隔离:整个会话用一份独立的 GRAY_HOME。

必须在这里设 —— conftest 比测试模块先加载,而 `quantlab.config` 在
**第一次 import 时**就把 USER_DIR 定死了。之前有些测试是模块级
`from quantlab import ...`,谁先跑谁就把 config 绑到仓库根的真实目录,
后果是:

  * `test_feedback_client.py` 的「默认关闭」断言错位(实测挂 3 项)
  * 跑一次 pytest 会往真实的 feedback/spool.jsonl 里写合成的回测样本
    (2026-11-29 实测写了 2 条)

测试永远不该碰用户目录里的东西。
"""
from __future__ import annotations

import os
import tempfile

import pytest

os.environ.setdefault("GRAY_HOME", tempfile.mkdtemp(prefix="gray-test-"))


@pytest.fixture()
def lhb_day():
    """往临时库里种一天的龙虎榜,don't 依赖用户真实的 hotmoney.db。

    种出来的数据:600001 两天各净买 3000 万(合计 6000 万 > 5000 万门槛)、
    600003 单日 8000 万;600002 只有 1000 万,不该进清单。
    """
    from quantlab.engine import hotmoney as hm

    c = hm._db()
    try:
        c.executescript(hm._SCHEMA)
        rows = [
            ("2026-01-16", "600001", "测试甲", "游资甲", 3e7, 0, 3e7, 10.0),
            ("2026-01-19", "600001", "测试甲", "游资甲", 3e7, 0, 3e7, 10.5),
            ("2026-01-19", "600002", "测试乙", "游资乙", 1e7, 0, 1e7, 8.0),
            ("2026-01-20", "600003", "测试丙", "游资丙", 8e7, 0, 8e7, 20.0),
        ]
        c.executemany(
            "INSERT OR REPLACE INTO lhb_seats"
            "(day,code,name,seat,buy,sell,net,close) VALUES(?,?,?,?,?,?,?,?)",
            rows)
        c.commit()
    finally:
        c.close()
    return "2026-01-20"
