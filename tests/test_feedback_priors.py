# -*- coding: utf-8 -*-
"""公开版数据回流:密钥解密 + 先验冷却 + 收缩数学。

注意:`quantlab` 一律在函数内 import。模块级 import 会抢在
test_feedback_client.py 设 GRAY_HOME 之前把 config 绑到真实目录,
那个脚本式测试的断言就全错位(实测「默认不启用」必挂)。
"""
from __future__ import annotations

import time

import pytest


# ---------------------------------------------------------------- 密钥
def test_plain_key_passes_plaintext():
    from quantlab import cloud

    assert cloud._plain_key("gk_abc123") == "gk_abc123"


def test_plain_key_decrypts_protected(monkeypatch):
    from quantlab import cloud, secure

    monkeypatch.setattr(secure, "is_protected", lambda v: str(v).startswith("dpapi1:"))
    monkeypatch.setattr(secure, "unprotect_text", lambda v: "gk_decrypted")
    assert cloud._plain_key("dpapi1:xxxx") == "gk_decrypted"


def test_plain_key_returns_empty_when_undecryptable(monkeypatch):
    from quantlab import cloud, secure

    monkeypatch.setattr(secure, "is_protected", lambda v: True)

    def boom(_v):
        raise RuntimeError("DPAPI 不可用")

    monkeypatch.setattr(secure, "unprotect_text", boom)
    # 宁可报「还没填 key」,也别拿一串 dpapi1: 去撞服务端
    assert cloud._plain_key("dpapi1:xxxx") == ""


def test_conf_uses_decrypted_key(monkeypatch):
    from quantlab import cloud, secure

    monkeypatch.setattr(secure, "is_protected", lambda v: str(v).startswith("dpapi1:"))
    monkeypatch.setattr(secure, "unprotect_text", lambda v: "gk_real")

    class _Cfg:
        def get(self, k, d=None):
            if k == "cloud":
                return {"enabled": True, "base_url": "https://x.test",
                        "key": "dpapi1:zz"}
            return d

    monkeypatch.setattr(cloud, "cfg", lambda: _Cfg())
    monkeypatch.setattr(cloud, "_defaults", lambda: {})
    assert cloud._conf()["key"] == "gk_real"


# ---------------------------------------------------------------- 先验
def _doc():
    return {"ok": True, "sufficient": True, "params": [
        {"name": "per_position_pct", "n": 50, "idx": 2, "win_lb": 0.6},
        {"name": "stop_loss", "n": 30, "idx": 0, "win_lb": 0.55},
        {"name": "total_return_pct", "n": 99, "idx": 1, "win_lb": 0.9},   # 不在桶表里
    ]}


def test_best_centers_picks_highest_win_lb():
    from quantlab import feedback

    c = feedback._best_centers(_doc())
    assert c["per_position_pct"] == 0.20
    assert c["stop_loss"] == 0.025
    assert "total_return_pct" not in c


def test_best_centers_ignores_small_samples():
    from quantlab import feedback

    doc = {"params": [{"name": "per_position_pct", "n": 5, "idx": 2, "win_lb": 0.9}]}
    assert feedback._best_centers(doc) == {}


def test_shrink_uses_group_when_no_local_samples(monkeypatch):
    from quantlab import feedback

    monkeypatch.setattr(feedback, "priors", lambda *a, **kw: _doc())
    out = feedback.shrink_params("a", "s", {"per_position_pct": 0.10}, 0)
    assert out["per_position_pct"] == pytest.approx(0.20, abs=1e-6)


def test_shrink_half_weight_at_strength(monkeypatch):
    from quantlab import feedback

    monkeypatch.setattr(feedback, "priors", lambda *a, **kw: _doc())
    out = feedback.shrink_params("a", "s", {"per_position_pct": 0.10}, 30)
    assert out["per_position_pct"] == pytest.approx(0.15, abs=1e-6)


def test_shrink_stops_when_local_is_enough(monkeypatch):
    from quantlab import feedback

    monkeypatch.setattr(feedback, "priors", lambda *a, **kw: _doc())
    assert feedback.shrink_params("a", "s", {"per_position_pct": 0.10}, 90) == {}


def test_shrink_skips_tiny_change(monkeypatch):
    from quantlab import feedback

    doc = {"ok": True, "sufficient": True,
           "params": [{"name": "per_position_pct", "n": 50, "idx": 2, "win_lb": 0.6}]}
    monkeypatch.setattr(feedback, "priors", lambda *a, **kw: doc)
    # 0.195 → 0.20 只差 2.5%,不该写新参数版本
    assert feedback.shrink_params("a", "s", {"per_position_pct": 0.195}, 60) == {}


def test_push_wakes_worker(monkeypatch):
    """新样本要叫醒后台线程,不能干等到下一个 interval。"""
    from quantlab import feedback

    monkeypatch.setattr(feedback, "enabled", lambda: True)
    monkeypatch.setattr(feedback, "_ensure_dir", lambda: None)
    feedback._WAKE.clear()
    try:
        assert feedback.push("backtest", "a", {"metrics": {"sharpe": 1.0}}) is True
        assert feedback._WAKE.is_set(), "push 之后没叫醒发送线程"
    finally:
        feedback._WAKE.clear()


def test_state_reports_worker_and_cloud(monkeypatch):
    from quantlab import cloud, feedback

    monkeypatch.setattr(feedback, "_count", lambda: 3)
    monkeypatch.setattr(cloud, "enabled", lambda: True)
    st = feedback.state()
    assert st["queued"] == 3
    assert "worker" in st and "cloud" in st and "switch" in st


def test_start_noop_when_disabled(monkeypatch):
    from quantlab import feedback

    monkeypatch.setattr(feedback, "enabled", lambda: False)
    feedback._THREAD = None
    feedback.start()
    assert feedback._THREAD is None


def test_flush_counts_rejected_separately(monkeypatch, tmp_path):
    """服务端拒收的样本不能算成「已上传」——以前会被静默删掉。"""
    from quantlab import cloud, feedback

    monkeypatch.setattr(feedback, "enabled", lambda: True)
    monkeypatch.setattr(feedback, "SPOOL", tmp_path / "spool.jsonl")
    feedback.SPOOL.write_text('{"a":1}\n{"b":2}\n', encoding="utf-8")
    monkeypatch.setattr(cloud, "feedback_push", lambda ev, timeout=20: {
        "ok": True, "accepted": 1, "duplicated": 0, "rejected": 1,
        "errors": ["ts 超出允许范围"]})

    r = feedback.flush()
    assert r["sent"] == 1
    assert r["rejected"] == 1
    assert r["left"] == 0, "被拒的不能留在队列里无限重试"
    assert "拒收" in r.get("note", "")
    assert "error" not in r, "永久性拒收不该触发退避重试"


def test_priors_short_circuits_after_failure(monkeypatch):
    """公开版 key 读先验会 403;失败后要冷却,不能每次调参都打接口。"""
    from quantlab import cloud, feedback

    feedback._PRIOR_FAIL.update({"at": 0.0, "ttl": 0.0})
    calls = []

    def boom(*a, **kw):
        calls.append(1)
        raise cloud.CloudError("403 只能上传回流样本")

    monkeypatch.setattr(feedback, "enabled", lambda: True)
    monkeypatch.setattr(cloud, "feedback_priors", boom)
    monkeypatch.setattr(feedback, "_ensure_dir", lambda: None)
    monkeypatch.setattr(feedback, "_priors_cache",
                        lambda m, s="": type("P", (), {"exists": lambda self: False})())

    assert feedback.priors("a", "s") == {}
    t0 = time.time()
    assert feedback.priors("a", "s") == {}
    assert time.time() - t0 < 0.5, "冷却没生效,又去打了一次接口"
    assert len(calls) == 1

    feedback._PRIOR_FAIL.update({"at": 0.0, "ttl": 0.0})
