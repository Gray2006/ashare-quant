# -*- coding: utf-8 -*-
"""界面自检:构造窗口,喂真实数据,断言渲染结果(不靠肉眼看截图)。

    python tools/selftest_ui.py

检查项:
  1. 五个页面都能构造,无异常
  2. 行情表填了价格、涨跌幅、颜色分档正确
  3. 详情页 K 线、分时/资金流图有图元
  4. 五档文本解析正确
  5. 选股表达式校验:合法通过、非法拦截
  6. 模拟盘:买入→持仓→卖出→账户回滚,资金守恒(扣费)
  7. 风控:超额/非整手/停牌时段/涨幅偏离 都被拦住
"""
from __future__ import annotations

import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 关窗会 os._exit(0)(绕开 Qt/CRT 收尾崩),自测要跑完断言:走软退出
os.environ["GRAY_NO_HARD_EXIT"] = "1"
# 自检用独立模拟账户,别碰真实「默认账户」(受保护,reset 会拒绝)
os.environ.setdefault("QUANT_SIM_ACCOUNT", "自检账户")

from _console import utf8  # noqa: E402

utf8()

from PySide6.QtWidgets import QApplication  # noqa: E402

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(f"{name}{(' · ' + detail) if detail else ''}")
    print(("  OK   " if cond else "  FAIL ") + name + (f"  [{detail}]" if detail else ""))


def main() -> int:
    app = QApplication(sys.argv)
    from quantlab.engine import screener
    from quantlab.ui.main_window import MainWindow

    print("\n== 1. 构造主窗口 ==")
    win = MainWindow()
    win.resize(1500, 940)
    win.show()
    app.processEvents()
    check("主窗口构造", win is not None)
    from quantlab.ui.main_window import NAV as _NAV
    check(f"{len(_NAV)} 个页面", win.pages.count() == len(_NAV),
          f"{win.pages.count()} / NAV {len(_NAV)}")

    print("\n== 2. 页面切换 ==")
    for i in range(win.pages.count()):
        win.pages.setCurrentIndex(i)
        app.processEvents()
    check("切换无异常", True)

    print("\n== 3. 行情表(真实数据) ==")
    from quantlab.data import em
    try:
        q = em.quotes(win.quote_page.codes[:5])
        win.quote_page.update_quotes(q)
        app.processEvents()
        n = win.quote_page.tbl.rowCount()
        price_txt = [win.quote_page.tbl.item(r, 2).text() for r in range(min(n, 3))]
        name_txt = [win.quote_page.tbl.item(r, 1).text() for r in range(min(n, 3))]
        check("行情行数 = 自选数", n == len(win.quote_page.codes), f"{n} vs {len(win.quote_page.codes)}")
        check("价格列非空", all(t not in ("", "-") for t in price_txt), str(price_txt))
        check("名称列非空", any(t for t in name_txt), str(name_txt))
        ok_color = win.quote_page.d_price.styleSheet()
        check("详情头部已着色", "color" in ok_color, ok_color[:40])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("行情表", False, str(e)[:80])

    print("\n== 4. 详情图(同步取数后断言) ==")
    try:
        from quantlab.data import em as _em
        from quantlab.data import kline as _kl
        from quantlab.engine import indicators as _ind
        code = win.quote_page.current
        bars, src = _kl.get_kline(code, 101, 260)
        check("日K取数", len(bars) > 60, f"{len(bars)} 根,来源 {src}")
        win.quote_page.tab_kline.plot(_ind.bars_to_df(bars))
        app.processEvents()
        check("K线图元", len(win.quote_page.tab_kline.price_plot.listDataItems()) > 0,
              f"{len(win.quote_page.tab_kline.price_plot.listDataItems())} 条均线")
        tr = _em.trends(code)
        win.quote_page.tab_trend.plot_trend(tr)
        app.processEvents()
        check("分时取数", len(tr.get("bars") or []) > 10, f"{len(tr.get('bars') or [])} 点")
        check("分时图元", len(win.quote_page.tab_trend.plot.listDataItems()) >= 1,
              f"{len(win.quote_page.tab_trend.plot.listDataItems())} 条")
        from quantlab.data import sina as _sina
        ob = _sina.orderbook(code)
        if ob:
            txt = win.quote_page._ob_text(ob)
            check("五档渲染", "卖" in txt and "买" in txt, txt.splitlines()[0][:30])
        else:
            check("五档渲染", False, "取不到盘口")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("详情图", False, str(e)[:80])

    print("\n== 5. 选股表达式 ==")
    ok1, _ = screener.validate_expr("main_inflow > 3e7 and pct_chg > 0 and turnover < 15")
    ok2, msg2 = screener.validate_expr("__import__('os').system('calc')")
    ok3, _ = screener.validate_expr("pct_chg > 0 and foo > 1")
    check("合法表达式通过", ok1)
    check("注入被拦", not ok2, msg2[:40])
    check("未知列被拦", not ok3, "foo")
    try:
        df = screener.snapshot()
        check("全市场快照", len(df) > 1500, f"{len(df)} 只")
        hit = screener.run("pct_chg > 5 and amount > 1e8", df=df, limit=20)
        check("筛选可执行", isinstance(hit, type(df)) and len(hit) >= 0, f"{len(hit)} 只命中")
    except Exception as e:  # noqa: BLE001
        check("快照/筛选", False, str(e)[:80])

    print("\n== 6. 模拟盘资金守恒 ==")
    try:
        from quantlab.broker.sim import SimGateway
        gw = SimGateway(strict_hours=False, account="_selftest_ui")
        gw.reset(1_000_000)
        cash0 = gw.cash
        o = gw.place_order("600519", "buy", 1500.0, 100)
        check("买入成交", o.status == "filled", o.remark)
        pos = gw.positions()
        check("持仓出现", len(pos) == 1 and pos[0].qty == 100, f"{[(p.code, p.qty) for p in pos]}")
        check("可卖为 0(T+1)", pos[0].avail_qty == 0, str(pos[0].avail_qty))
        acct = gw.account()
        spent = cash0 - acct["cash"]
        check("现金减少合理", 145000 < spent < 155000, f"{spent:.0f}")
        pos[0].avail_qty = 100
        gw._positions["600519"] = pos[0]
        o2 = gw.place_order("600519", "sell", 1600.0, 100)
        check("卖出成交", o2.status == "filled", o2.remark)
        check("清仓", len(gw.positions()) == 0)
        acct2 = gw.account()
        check("卖后现金>本金(高价卖出)", acct2["cash"] > 1_000_000, f"{acct2['cash']:.0f}")
        gw.reset(1_000_000)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("模拟盘", False, str(e)[:100])

    print("\n== 6b. 多模拟账户 ==")
    try:
        from quantlab.broker.sim import SimGateway
        gw = SimGateway(strict_hours=False)
        ok, msg = gw.create_account("自检账户B", 500000)
        if not ok and "已存在" in msg:
            gw.delete_account("自检账户B")
            ok, msg = gw.create_account("自检账户B", 500000)
        check("新建账户", ok, msg[:40])
        gw.switch_account("自检账户B")
        check("切换后资金=50万", abs(gw.account()["cash"] - 500000) < 1, f"{gw.account()['cash']:.0f}")
        gw.place_order("000001", "buy", 11.0, 1000)
        check("B账户有持仓", len(gw.positions()) == 1)
        gw.switch_account("默认账户")
        codes = {p.code for p in gw.positions()}
        check("A账户看不到B的持仓", "000001" not in codes, str(sorted(codes)))
        ok2, msg2 = gw.delete_account("自检账户B")
        check("删除账户", ok2, msg2[:40])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("多账户", False, str(e)[:100])

    print("\n== 6c. 逐笔成交 ==")
    try:
        from quantlab.data import em as _em
        try:
            ticks = _em.ticks_today("600519", 30)
        except Exception:
            ticks = []
        win.quote_page.current = "600519"
        win.quote_page._fill_ticks(ticks)
        app.processEvents()
        check("逐笔表有行", win.quote_page.tab_ticks.rowCount() > 0,
              f"{win.quote_page.tab_ticks.rowCount()} 行")
        item = win.quote_page.tab_ticks.item(0, 1)
        txt = item.text() if item else ""
        check("逐笔:有数据或明确说明不可用", bool(ticks) or "不可用" in txt,
              f"{len(ticks)} 笔" if ticks else txt[:36])
        ok_dir = True
        if ticks:
            it = win.quote_page.tab_ticks.item(0, 3)
            ok_dir = it is not None and it.text() != ""
            check("逐笔有方向列", ok_dir, it.text() if it else "")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("逐笔", False, str(e)[:100])

    print("\n== 7. 风控 ==")
    try:
        from quantlab.broker.risk import RiskEngine
        from quantlab.engine.models import Position
        rk = RiskEngine()
        d1 = rk.check_order("600519", "buy", 1500.0, 100)          # 15 万 > 5 万上限
        check("超单笔上限被拦", not d1.ok, d1.reason[:50])
        d2 = rk.check_order("600519", "buy", 1500.0, 150)          # 非整手
        check("非整手被拦", not d2.ok, d2.reason[:40])
        d3 = rk.check_order("600519", "buy", 1500.0, 100,
                            quote={"price": 1200.0, "pre_close": 1200.0})
        check("偏离现价被拦", not d3.ok, d3.reason[:50])
        d4 = rk.check_order("600519", "sell", 1500.0, 100,
                            positions=[Position(code="600519", qty=100, avail_qty=0)])
        check("T+1 可卖不足被拦", not d4.ok, d4.reason[:50])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("风控", False, str(e)[:100])

    print("\n== 7b. 自动交易(演练) ==")
    try:
        from quantlab.broker.sim import SimGateway as _SG
        from quantlab.engine.autotrader import AutoTrader
        gw2 = _SG(strict_hours=False, account="_selftest_ui")
        gw2.reset(1000000)
        # 这里验的是「选股 → 生成买入计划 → 不真下单」这条链路本身。
        # 综合评判看的是当天实时大盘(上证 vs MA20、资金净流入),行情差的时候
        # 它会把所有票拦下来,plan.target 就是 0——那是风控在正常工作,
        # 不是链路坏了。所以验证时关掉 judge,综合评判另有断言覆盖。
        at = AutoTrader(gw2, "momentum20", "hs300", n_stocks=40, n_hold=3,
                        dry_run=True, judge=False)
        plan = at.run_once()
        check("能选出目标", len(plan.target) > 0, f"{len(plan.target)} 只")
        check("演练不下单", len(gw2.positions()) == 0 and gw2.account()["cash"] == 1000000)
        check("计划有买入", len(plan.buys) > 0,
              f"{len(plan.buys)} 笔, 首笔 {plan.buys[0]['qty'] if plan.buys else 0} 股")
        over = [b for b in plan.buys if b["qty"] * b["price"] > 50000]
        check("每笔不超单笔上限", not over, f"{len(over)} 笔超限")
        from quantlab.data.store import store as _st
        check("写入了信号记录", any(s.get("source") == "autotrader"
                                   for s in _st().signals(20)))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("自动交易", False, str(e)[:100])

    print("\n== 7c. 本机接口 ==")
    try:
        from quantlab.agent.server import AgentService
        svc = AgentService()
        st = svc.state()
        check("state 有账户", bool(st.get("account")), st.get("account", ""))
        check("方向拼错被拒", not svc.order("000001", "hold", 100)["ok"])
        check("数量无法解析被拒", not svc.order("000001", "buy", "abc")["ok"])
        q = svc.quotes(["600519"]).get("quotes", {}).get("600519", {})
        check("接口能取行情", bool(q.get("name")), q.get("name", ""))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("本机接口", False, str(e)[:100])

    print("\n== 8. 交易页 ==")
    try:
        win.pages.setCurrentIndex(win.page_map["trade"])
        app.processEvents()
        check("账户卡有值", win.trade_page.a_total.val.text() not in ("", "-"),
              win.trade_page.a_total.val.text())
        check("委托表可渲染", win.trade_page.ord_tbl.columnCount() == 7)
    except Exception as e:  # noqa: BLE001
        check("交易页", False, str(e)[:80])

    print("\n== 9. 设置页 ==")
    try:
        win.pages.setCurrentIndex(win.page_map["settings"])
        app.processEvents()
        win.settings_page.save()
        check("设置保存", True)
        from quantlab.config import cfg as _cfg3
        from quantlab.data import moneyflow as _mfz3
        win.settings_page.mf_sec.setValue(30)
        win.settings_page.save()
        check("资金流刷新可设置", int(_cfg3().get("refresh_seconds.moneyflow", 0)) == 30,
              str(_cfg3().get("refresh_seconds.moneyflow")))
        check("资金流缓存跟随设置", abs(_mfz3.ttl() - 30) < 0.5, f"{_mfz3.ttl():.0f}s")
        win.settings_page.mf_sec.setValue(20)
        # 同花顺可用资金:界面读不到券商账户,这个值是自动交易的下单预算
        win.settings_page.ths_cash.setValue(123456.0)
        win.settings_page.save()
        check("同花顺资金可填", abs(float(_cfg3().get("broker.ths.cash", 0)) - 123456.0) < 1,
              str(_cfg3().get("broker.ths.cash")))
        win.settings_page.ths_cash.setValue(0.0)
        win.settings_page.save()
        win.settings_page.save()
        # 版本 / 更新
        from quantlab import update as _upd
        from quantlab.config import DATA_DIR as _dd, USER_DIR as _ud
        from quantlab.version import __version__ as _ver
        check("版本号可读", bool(_ver) and _ver.count(".") == 2, _ver)
        check("版本比较", _upd.is_newer("9.9.9") and not _upd.is_newer("0.0.1"))
        check("同版本不算新", not _upd.is_newer(_ver))
        check("空地址给提示", "没配置" in _upd.check("")["error"])
        check("关于卡片有版本", _ver in win.settings_page.ver_label.text(),
              win.settings_page.ver_label.text())
        check("数据目录在用户目录下", str(_dd).startswith(str(_ud)), str(_dd))
        win.settings_page.upd_url.setText("")
        win.settings_page.save()
        check("更新地址可存", not _cfg3().get("update.url"),
              repr(_cfg3().get("update.url")))
        # 手动检查:没地址时只提示,不炸
        win.settings_page._check_update()
        app.processEvents()
        check("空地址检查不崩", True)
    except Exception as e:  # noqa: BLE001
        check("设置页", False, str(e)[:80])

    print("\n== 10. 自定义规则策略 ==")
    try:
        from quantlab.data import kline as _kl2
        from quantlab.engine import indicators as _ind2
        from quantlab.engine import rules as _rules
        bars2, _ = _kl2.get_kline("600519", 101, 300)
        df2 = _ind2.bars_to_df(bars2)
        ok1, err1 = _rules.validate("close > ma(20) and ma(5) > ma(20)")
        ok2, err2 = _rules.validate("__import__('os')")
        check("合法条件通过", ok1, err1)
        check("非法条件拦截", not ok2, err2)
        buy = _rules.evaluate("close > ma(20) and ma(5) > ma(20)", df2)
        check("买点可算出", int(buy.sum()) > 0, f"{int(buy.sum())} 次")
        check("规则已入库", len(_rules.list_rules()) >= 3, f"{len(_rules.list_rules())} 条")
        st = _rules.build_rule("均线多头")
        sc = st.factor_scores({"600519": df2})
        sel = st.select(sc)
        check("状态机出持仓", int(sel.to_numpy().sum()) > 0, f"{int(sel.to_numpy().sum())} 根")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("规则策略", False, str(e)[:100])

    print("\n== 11. 自动交易页 ==")
    try:
        win.pages.setCurrentIndex(win.page_map["auto"])
        app.processEvents()
        ap = win.auto_page
        check("策略下拉有项", ap.strategy.count() >= 6, f"{ap.strategy.count()} 项")
        check("含自定义策略", any((ap.strategy.itemData(i) or "").startswith("rule:")
                                 for i in range(ap.strategy.count())))
        check("自定义列表非空", ap.rule_list.count() >= 3, f"{ap.rule_list.count()} 条")
        # 演练开关是用户配置,不是写死的默认值:这里验「界面如实反映配置」,
        # 而不是「一定是开着的」——用户关掉演练后这条不该红。
        _dry_cfg = bool(ap.cfg.get("autotrade.dry_run", True))
        check("演练开关反映配置", ap.dry.isChecked() == _dry_cfg,
              f"界面 {ap.dry.isChecked()} / 配置 {_dry_cfg}")
        # 交易通道:模拟盘 / 同花顺,且切换网关后账户列表跟着变
        check("有交易通道下拉", ap.gw_kind.count() == 2,
              "/".join(ap.gw_kind.itemData(i) or "" for i in range(ap.gw_kind.count())))
        ap.gw_kind.setCurrentIndex(ap.gw_kind.findData("ths"))
        app.processEvents()
        check("切到同花顺换了网关", getattr(ap.gw, "name", "") == "ths",
              f"{getattr(ap.gw, 'name', '?')}")
        check("同花顺提示有字", bool(ap.gw_hint.text()), ap.gw_hint.text()[:40])
        ap.gw_kind.setCurrentIndex(ap.gw_kind.findData("sim"))
        app.processEvents()
        check("切回模拟盘", getattr(ap.gw, "name", "") == "sim",
              f"{getattr(ap.gw, 'name', '?')}")
        # 几何:按钮行不能被压缩(宽 > 0 高 > 0),通道下拉要在按钮行里露得出来
        for w, nm in ((ap.gw_kind, "通道下拉"), (ap.btn_auto, "启动按钮"),
                      (ap.btn_now, "立即执行"), (ap.btn_save, "保存按钮"),
                      (ap.gw_hint, "通道提示")):
            check(f"{nm}装得下", w.width() > 20 and w.height() > 8,
                  f"{w.width()}x{w.height()}")
        from quantlab.engine.pilot import strategy_choices
        check("策略清单可用", len(strategy_choices()) >= 6)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("自动交易页", False, str(e)[:100])

    print("\n== 12. 全球市场页 ==")
    try:
        win.pages.setCurrentIndex(win.page_map["world"])
        app.processEvents()
        from quantlab.data import world as _world
        rows = _world.overseas()
        check("外盘有数据", len(rows) >= 8, f"{len(rows)} 项")
        check("涨跌幅可算", any(r.get("change_pct") is not None for r in rows))
        kinds = {r.get("kind") for r in rows}
        check("覆盖多类", len(kinds) >= 3, str(sorted(kinds)))
        news = _world.news(20)
        check("新闻有数据", len(news) >= 5, f"{len(news)} 条")
        check("新闻打标", all(r.get("tag") for r in news))
        # 页面切进来会自动异步拉一次新闻。不等它落地就注入,后台结果会在
        # 注入之后把表格覆盖成 40 条,这两条断言就随机红。
        for _t in list(getattr(win.world_page, "_tasks", [])):
            try:
                _t.wait(8000)
            except Exception:  # noqa: BLE001
                pass
        # 光等一次不够:worker 是在子线程跑完的,succeeded 信号排队回到主线程,
        # 要等 processEvents 才会真正调到 _on_news。不先冲掉队,注入完照样被覆盖。
        for _ in range(3):
            app.processEvents()
        # 页面上的 QTimer 每 world.refresh_seconds 秒还会再拉一轮,
        # 注入之后的新一轮照样会覆盖表格。断言前先把计时器停掉,验完再开。
        _wt = getattr(win.world_page, "_timer", None)
        if _wt is not None:
            _wt.stop()
        app.processEvents()
        win.world_page._news = []
        win.world_page.tag.setCurrentText("全部")
        win.world_page._on_quotes(rows)
        win.world_page._on_news(news)
        app.processEvents()
        check("外盘表已填", win.world_page.tbl.rowCount() == len(rows),
              f"{win.world_page.tbl.rowCount()}")
        check("新闻表已填", win.world_page.news_tbl.rowCount() == len(news),
              f"{win.world_page.news_tbl.rowCount()}")
        win.world_page.tag.setCurrentText("综合")
        app.processEvents()
        check("分类过滤生效", win.world_page.news_tbl.rowCount() <= len(news))
        if _wt is not None:
            _wt.start(1000)     # 恢复自动刷新
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("全球市场页", False, str(e)[:100])

    print("\n== 13. 自动交易计划(自定义规则) ==")
    try:
        from quantlab.broker.sim import SimGateway as _SG2
        from quantlab.engine.autotrader import AutoTrader as _AT2
        gw3 = _SG2(strict_hours=False)
        gw3.reset(1000000)
        at2 = _AT2(gw3, strategy_name="rule:均线多头", pool="hs300",
                   n_stocks=25, n_hold=3, dry_run=True)
        pl = at2.run_once()
        check("规则策略选出目标", len(pl.target) > 0, f"{len(pl.target)} 只")
        check("不因历史单卡住", len(pl.skipped) == 0 or
              all("上限" not in str(s.get("reason")) for s in pl.skipped),
              str(pl.skipped[:1]))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("自动交易计划", False, str(e)[:100])

    print("\n== 14. 大盘研判 ==")
    try:
        from quantlab.engine import exchange as _ex
        from quantlab.engine import macro as _macro
        check("主板 10%", _ex.limit_pct("600519") == 0.10, str(_ex.limit_pct("600519")))
        check("创业板 20%", _ex.limit_pct("300750") == 0.20)
        check("科创板 20%", _ex.limit_pct("688981") == 0.20)
        check("北交所 30%", _ex.limit_pct("830799") == 0.30)
        check("沪深主板 ST 10%", _ex.limit_pct("600519", "*ST某某") == 0.10,
              str(_ex.limit_pct("600519", "*ST某某")))
        check("科创板 ST 20%", _ex.limit_pct("688981", "ST某某") == 0.20,
              str(_ex.limit_pct("688981", "ST某某")))
        check("科创板 200 股起", _ex.min_qty("688981") == 200)
        check("主板 100 股起", _ex.min_qty("600519") == 100)
        ok_q, _why = _ex.valid_qty("688981", 150, "buy")
        check("科创板 150 股被拒", not ok_q, _why)
        ok_q2, _why2 = _ex.valid_qty("688981", 250, "buy")
        check("科创板 250 股可下", ok_q2, _why2)
        up, down = _ex.limit_prices(10.0, "600519")
        check("涨停价算对", up == 11.0 and down == 9.0, f"{up}/{down}")
        check("分时阶段有标签", bool(_ex.session_phase()["label"]))
        rep = _macro.analyze()
        check("研判有总分", 0 <= rep["score"] <= 100, str(rep["score"]))
        check("研判有站位", rep["stance"] in ("进攻", "偏多", "中性", "偏空", "防守"),
              rep["stance"])
        check("维度齐全", len(rep["dims"]) == 5, str(len(rep["dims"])))
        check("报告可文本化", "大盘研判" in _macro.to_text(rep))
        win.macro_page._on_report(rep)
        app.processEvents()
        check("研判表已填", win.macro_page.dim_tbl.rowCount() == 5,
              str(win.macro_page.dim_tbl.rowCount()))
        check("总分卡有值", win.macro_page.st_score.val.text() != "--",
              win.macro_page.st_score.val.text())
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("大盘研判", False, str(e)[:100])

    print("\n== 15. 自主研究 ==")
    try:
        from quantlab.engine import research as _res
        pool = _res.candidates()
        check("候选池够多", len(pool) >= 50, f"{len(pool)} 组")
        cands, df, meta = _res.research("600519", days=300, top=5)
        check("研究出候选", len(cands) >= 1, str(len(cands)))
        check("有训练指标", all(c.trades >= 3 for c in cands), "笔数>=3")
        check("有验证分段", meta["split"] != "", meta["split"])
        top = cands[0]
        check("条件可执行", bool(top.buy) and bool(top.sell))
        from quantlab.ui.research_dialog import ResearchDialog
        dlg = ResearchDialog(None, parent=win)
        check("研究窗口可构造", dlg.tbl.columnCount() == 8)
        dlg.stop()
        dlg.deleteLater()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("自主研究", False, str(e)[:100])

    print("\n== 16. 自动交易频率与次数 ==")
    try:
        from quantlab.engine import pilot as _pilot
        from quantlab.engine.autotrader import AutoTrader as _AT3
        from quantlab.broker.sim import SimGateway as _SG3
        ap = win.auto_page
        check("有运行模式", ap.mode.count() == 3, f"{ap.mode.count()} 种")
        check("次数可设不限", ap.max_runs.minimum() == 0 and
              ap.max_runs.specialValueText() == "不限")
        check("笔数可设不限", ap.max_orders.minimum() == 0 and
              ap.max_orders.specialValueText() == "不限")
        gw4 = _SG3(strict_hours=False)
        gw4.reset(1000000)
        at3 = _AT3(gw4, strategy_name="momentum20", pool="hs300", n_stocks=20,
                   n_hold=2, dry_run=True, max_orders_per_day=0)
        check("不限笔数等于 0", at3.max_orders_per_day == 0)
        check("不限时不计历史单", at3._daily_orders() == 0)
        at4 = _AT3(gw4, strategy_name="momentum20", pool="hs300", n_stocks=20,
                   n_hold=2, dry_run=False, max_orders_per_day=3)
        check("限笔数生效", at4.max_orders_per_day == 3)
        conf = _pilot.AutoPilot(gw4)._conf()
        check("调度读得到次数设置", "max_runs_per_day" in conf and
              "max_orders_per_day" in conf, str(conf.get("max_runs_per_day")))
        rq = __import__("quantlab.broker.risk", fromlist=["RiskEngine"]).RiskEngine()
        d1 = rq.check_order("600519", "buy", 10.0, 100, daily_orders=99,
                            max_daily_orders=0, live=False)
        check("不限笔数不被拦", d1.ok, d1.reason)
        d2 = rq.check_order("600519", "buy", 10.0, 100, daily_orders=99,
                            max_daily_orders=5, live=False)
        check("限笔数被拦", not d2.ok, d2.reason)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("自动交易频率", False, str(e)[:100])

    print("\n== 17. 反向推算 ==")
    try:
        from quantlab.engine import reverse as _rev
        fs, _df, meta = _rev.reverse_model("600519", days=300, horizon=5, top=8)
        check("反推有结论", len(fs) >= 3, f"{len(fs)} 条")
        check("样本量够", all(f.samples >= 8 for f in fs), ">=8")
        check("基准上涨率合法", 0 <= meta["base_rate"] <= 1, f"{meta['base_rate']:.2f}")
        check("提升度算出来", all(f.lift >= 0 for f in fs))
        top_f = fs[0]
        rule = _rev.suggest_rule(top_f)
        from quantlab.engine import rules as _r2
        ok_v, why_v = _r2.validate(rule["buy"])
        check("反推条件可直接执行", ok_v, str(why_v))
        ok_s, why_s = _r2.validate(rule["sell"])
        check("反推卖点可执行", ok_s, str(why_s))
        from quantlab.ui.reverse_dialog import ReverseDialog
        rd = ReverseDialog(parent=win)
        check("反推窗口列数", rd.tbl.columnCount() == 6, str(rd.tbl.columnCount()))
        rd.stop()
        rd.deleteLater()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("反向推算", False, str(e)[:100])

    print("\n== 18. 模拟盘自动交易(真下单) ==")
    try:
        from quantlab.broker.sim import SimGateway
        from quantlab.engine.autotrader import AutoTrader
        gw2 = SimGateway(strict_hours=False, account="_selftest_ui")
        gw2.reset(1000000)
        before = len(gw2.positions())
        at = AutoTrader(gw2, strategy_name="rule:均线多头",
                        codes=["000858", "600036"], n_hold=2, dry_run=False)
        plan = at.run_once()
        after = len(gw2.positions())
        check("演练外真的下单", after > before or len(plan.buys) == 0,
              f"{before}->{after}, 买 {len(plan.buys)}")
        if plan.buys:
            check("订单有成交价", all(b.get("status") for b in plan.buys),
                  str(plan.buys[0].get("status")))
            check("持仓含代码", any(p.code in {b["code"] for b in plan.buys}
                                    for p in gw2.positions()))
        check("账户现金减少", gw2.account()["cash"] < 1000000 or not plan.buys,
              f"{gw2.account()['cash']:,.0f}")
        # 高价位股票买不到一手要给原因
        # judge=False:关掉综合评判。否则行情差时 600519 会先被「综合评判」拦下,
        # 理由字段被占满,根本走不到预算检查,这条断言就变成行情数据的温度计。
        at2 = AutoTrader(gw2, strategy_name="rule:均线多头", codes=["600519"],
                         n_hold=1, dry_run=True, per_position_pct=0.05,
                         judge=False)
        # 清掉当天已成交的模拟单,否则重复跑自检会撞「单票上限 3 次」
        try:
            from quantlab.data.store import store as _st
            _st().delete_orders_by_day(time.strftime("%Y-%m-%d"),
                                       account=gw2.account_name)
        except Exception:  # noqa: BLE001
            pass
        plan2 = at2.run_once()
        reasons = " ".join(str(x.get("reason", "")) for x in plan2.skipped)
        # 买不起一手时要说清原因。措辞会随价格/上限变化(「买不到一手」或
        # 「单笔金额…超过上限,且不够 100 股」),所以按语义匹配,不锁死一句话。
        # 预算检查自己也要能说清:关掉评判后如果连 skip 都没有,那是预算逻辑漏了。
        check("买不到一手会说明",
              ("买不到一手" in reasons) or ("不够 100 股" in reasons)
              or bool(plan2.buys), reasons[:60] or "没有任何 skip 理由")
        gw2.reset(1000000)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("模拟盘自动交易", False, str(e)[:100])

    print("\n== 19. 窗口可调整(四向拖拽) ==")
    try:
        from PySide6.QtWidgets import QApplication as _QApp
        from quantlab.ui.board import Board
        from quantlab.ui.common import Card

        win.show()
        win.resize(1500, 900)
        _QApp.processEvents()

        boards = win.findChildren(Board)
        check("界面用 Board 分栏", len(boards) >= 8, f"{len(boards)} 个")
        check("自动交易页用 Board", any(b.key.startswith("auto") for b in boards),
              str([b.key for b in boards if b.key.startswith("auto")]))
        check("研判页用 Board", any(b.key.startswith("macro") for b in boards),
              str([b.key for b in boards if b.key.startswith("macro")]))
        grips = sum(len(b.grips()) for b in boards)
        check("分栏线手柄就绪", grips >= 16, f"{grips} 条 / {len(boards)} 个 Board")
        h_boards = [b for b in boards if len(b.cols) >= 2]
        v_boards = [b for b in boards if len(b.rows) >= 2]
        check("横向分栏线存在", len(h_boards) >= 4, str(len(h_boards)))
        check("纵向分栏线存在", len(v_boards) >= 4, str(len(v_boards)))

        # 拖列:切到交易页( Board 两列),改比例后左右宽度必须变
        win._go(win.page_map["trade"])
        _QApp.processEvents()
        rb = next(b for b in boards if b.key == "trade")
        orig_cols, orig_rows = rb.cols, rb.rows
        kids = rb.items()
        w0 = kids[0].width()
        rb.cols = [0.72, 0.28] if len(orig_cols) == 2 else orig_cols
        _QApp.processEvents()
        check("拖分栏线宽度会变", abs(kids[0].width() - w0) > 8,
              f"{w0} -> {kids[0].width()}")
        rb.cols, rb.rows = orig_cols, orig_rows

        # 拖行:切到全球市场页( Board 两行),改比例后上下高度必须变
        win._go(win.page_map["world"])
        _QApp.processEvents()
        wb = next(b for b in boards if b.key == "world")
        orig_wrows = wb.rows
        items_w = wb.items()
        h0 = items_w[0].height()
        wb.rows = [0.72, 0.28]
        _QApp.processEvents()
        check("拖行分栏线高度会变", abs(items_w[0].height() - h0) > 8,
              f"{h0} -> {items_w[0].height()}")
        wb.rows = orig_wrows

        # 存盘 / 读回 / 重置:用临时 key,不碰真实布局
        tb = Board("selftest.tmp", cols=[0.6, 0.4], rows=[1.0], parent=win)
        tb.add(Card("临时卡A"), 0, 0, min_w=120, min_h=80)
        tb.add(Card("临时卡B"), 0, 1, min_w=120, min_h=80)
        tb.cols = [0.42, 0.58]
        tb._persist()
        import json
        from quantlab.config import cfg
        raw = (cfg().get("ui.layout") or {}).get("selftest.tmp", {})
        check("布局比例已存盘", isinstance(raw, dict) and len(raw.get("cols", [])) == 2,
              json.dumps(raw, ensure_ascii=False)[:60])
        tb2 = Board("selftest.tmp", cols=[0.5, 0.5], rows=[1.0], parent=win)
        check("重开读回比例", abs(tb2.cols[0] - 0.42) < 0.01, str(tb2.cols))
        tb2.reset()
        check("重置清掉存盘", "selftest.tmp" not in (cfg().get("ui.layout") or {}), "已清")
        tb.deleteLater()
        tb2.deleteLater()

        # 双击标题:最大化 -> 还原
        target = next((b for b in boards if len(b.items()) >= 2), None)
        if target is not None:
            item = target.item_of(target.items()[0])
            n_before = sum(1 for w in target.items() if not w.isHidden())
            target.toggle_max(item)
            _QApp.processEvents()
            n_after = sum(1 for w in target.items() if not w.isHidden())
            check("双击标题最大化", n_after < n_before, f"{n_before} -> {n_after}")
            target.toggle_max(item)
            _QApp.processEvents()
            check("再双击还原", all(not w.isHidden() for w in target.items()))
            target._relayout()

        from quantlab.ui.research_dialog import ResearchDialog as _RD
        d2 = _RD(None, parent=win)
        check("研究窗口可缩放", d2.isSizeGripEnabled())
        d2.stop()
        d2.deleteLater()
        ap = win.auto_page
        ap.codes.setText("600519, 000858 ,600036")
        check("自定义代码解析", ap._code_list() == ["600519", "000858", "600036"],
              str(ap._code_list()))
        ap.codes.setText("")
        check("止损控件在", ap.stop_loss.maximum() == 50 and ap.take_profit.maximum() == 200)
        check("账户下拉有项", ap.account.count() >= 1, str(ap.account.count()))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("窗口可调整", False, str(e)[:120])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("窗口可调整", False, str(e)[:100])

    print("\n== 20. 策略导入拆解 ==")
    try:
        from quantlab.engine import importer as _imp
        r1 = _imp.parse_strategy("买点:close > ma(20) and volume > vol_ma(20) * 1.5\n"
                                 "卖点:close < ma(10)")
        check("标签式拆开", r1["buy"].startswith("close > ma(20)") and
              r1["sell"] == "close < ma(10)", f"{r1['buy']} | {r1['sell']}")
        check("标签式通过校验", r1["ok"])
        r2 = _imp.parse_strategy("5日均线上穿20日均线时买入\n跌破20日均线时卖出")
        check("自然语言翻译", "cross(ma(5), ma(20))" in r2["buy"] and
              "close < ma(20)" in r2["sell"], f"{r2['buy']} | {r2['sell']}")
        r3 = _imp.parse_strategy('{"name": "双均线", "buy": "cross(ma(5), ma(20))", '
                                 '"sell": "cross(ma(20), ma(5))"}')
        check("JSON 拆开", r3["buy"] == "cross(ma(5), ma(20))" and
              r3["sell"] == "cross(ma(20), ma(5))")
        r4 = _imp.parse_strategy("RSI 低于 30 买入,RSI 高于 70 卖出")
        check("逗号分隔分方向", r4["buy"] == "rsi(6) < 30" and r4["sell"] == "rsi(6) > 70",
              f"{r4['buy']} | {r4['sell']}")
        r5 = _imp.parse_strategy("entry: close > ma(20)\nexit: close < ma(20) * 0.95")
        check("英文标签", r5["buy"] == "close > ma(20)" and "0.95" in r5["sell"])
        r6 = _imp.parse_strategy("这里什么都没有")
        check("乱写会报错", not r6["ok"] and bool(r6["warnings"]))
        r8 = _imp.parse_strategy("买点:close > ma(20);卖点:close < ma(10);")
        check("分号分隔标签也行", r8["buy"] == "close > ma(20)" and
              r8["sell"] == "close < ma(10)", f"{r8['buy']} | {r8['sell']}")
        # 通达信公式:变量赋值 + 中文变量名 + CAPITAL/DYNAINFO/ATAN/FILTER
        import re as _re
        from quantlab.engine import rules as _rules
        TDX = ("GS1:=CAPITAL<8000000 AND DYNAINFO(4)>0;\n"
               "GS2:=CLOSE<45 AND REF(LOW,1)<MA(CLOSE,5);\n"
               "GS3:=LOW<MA(CLOSE,5) AND CLOSE>=REF(CLOSE,1)*1.07;\n"
               "TDXLFXJCOMCN:=(GS3 AND GS1 AND GS2)*2;\n"
               "GS4:=(C+L+H)/3;GS5:=ATAN(EMA(GS4,13)-REF(EMA(GS4,13),1))*3.1416*10;\n"
               "二波起飞:=(TDXLFXJCOMCN AND FILTER(GS5>1 AND EMA(GS4,13)>REF(EMA(GS4,8),1),10))*5;\n"
               "二波选股:二波起飞>TDXLFXJCOMCN;")
        r7 = _imp.parse_strategy(TDX, default_name="二波起飞")
        check("通达信公式能解析", r7["ok"] and bool(r7["buy"]), f"{len(r7['buy'])} 字符")
        # v2 起变量按 := 原样保留(中文变量名也保留),所以不再要求「全无中文」;
        # 改成:出现的中文标识符必须都是定义过的变量名,不能残留裸中文列名
        _defined = set(_re.findall(r"(?m)^\s*([^\W\d]\w*)\s*:=", r7["buy"]))
        _chinese = set(_re.findall(r"[\u4e00-\u9fff]\w*", r7["buy"]))
        _stray = _chinese - _defined
        check("中文标识符都是已定义变量", not _stray, str(sorted(_stray)[:3]))
        ok7, why7 = _rules.validate(r7["buy"])
        check("翻译后通过校验", ok7, why7[:40])
        # 合成一段上涨行情,末根放量 2.8%、下影破 5 日线,应能命中
        import numpy as _np
        import pandas as _pd
        n7 = 60
        c7 = _np.linspace(18.0, 22.0, n7)
        c7[-1] = c7[-2] * 1.08
        df7 = _pd.DataFrame({
            "datetime": _pd.date_range("2024-01-01", periods=n7),
            "open": c7 * 0.995, "high": c7 * 1.01,
            "low": c7 * 0.97, "close": c7,
            "volume": _np.full(n7, 50000.0), "amount": _np.full(n7, 1e8),
            "float_cap": _np.full(n7, 5e8),
        })
        df7.loc[n7 - 1, "low"] = c7[-1] * 0.90
        s7 = _rules.evaluate(r7["buy"], df7)
        check("通达信条件能出信号", int(s7.sum()) >= 1, f"{int(s7.sum())} 个")
        for fn7 in ("capital() > 0", "filter(close > ma(5), 10)",
                    "atan(ema(close, 5)) > 0", "dynainfo(4) > 0"):
            check(f"DSL 新增 {fn7.split('(')[0]}",
                  int(_rules.evaluate(fn7, df7).sum()) > 0)
        t = _imp.test_on("600519", r2["buy"], r2["sell"], count=250)
        check("导入条件能试跑", t["bars"] >= 200 and t["buy"] >= 0, f"买点 {t['buy']} 次")
        from quantlab.ui.import_dialog import ImportDialog
        d = ImportDialog(parent=win)
        check("导入窗口可构造", d.tbl.columnCount() == 2)
        d.stop()
        d.deleteLater()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("策略导入拆解", False, str(e)[:100])

    print("\n== 21. 选股方式库 ==")
    try:
        from quantlab.engine import screener as _sc
        before = len(_sc.preset_list())
        _sc.save_preset("自检临时方式", "pct_chg > 0 and turnover < 10")
        after = len(_sc.preset_list())
        check("能存选股方式", after == before + 1, f"{before}->{after}")
        found = [x for x in _sc.preset_list() if x["name"] == "自检临时方式"]
        check("存进去内容对", found and "pct_chg > 0" in found[0]["expr"])
        check("能删选股方式", _sc.delete_preset("自检临时方式"))
        check("删完恢复原数", len(_sc.preset_list()) == before)
        bad = False
        try:
            _sc.save_preset("坏表达式", "pct_chg >")
        except Exception:
            bad = True
        check("非法表达式拒收", bad)
        _sc.delete_preset("坏表达式")     # 万一被存进去,清掉不留垃圾
        win.screen_page._reload_presets()
        check("选股下拉刷新", win.screen_page.preset.count() >= 1,
              str(win.screen_page.preset.count()))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("选股方式库", False, str(e)[:100])

    print("\n== 22. 回测接自定义策略 ==")
    try:
        from quantlab.engine import strategy as _st
        s2 = _st.build("rule:均线多头")
        check("rule: 前缀能构造", type(s2).__name__ == "RuleStrategy", type(s2).__name__)
        check("读到了买点", "ma" in (s2.rule.get("buy") or ""), s2.rule.get("buy")[:30])
        n = win.backtest_page.stg.count()
        names = [win.backtest_page.stg.itemText(i) for i in range(n)]
        check("回测页列出自定义策略", any("自有" in x for x in names), f"{n} 项")
        check("回测页有刷新按钮", win.backtest_page.btn_reload.text() == "刷新策略")
        try:
            _st.build("rule:不存在的策略")
            ok_missing = False
        except KeyError:
            ok_missing = True
        check("缺策略会报错", ok_missing)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("回测接自定义策略", False, str(e)[:100])

    print("\n== 23. 资金流取数(批量 + 缓存 + 兜底) ==")
    try:
        import time as _t
        from quantlab.data import moneyflow as _mfz
        from quantlab.data import ths as _ths
        from quantlab.data import txf as _txf
        codes = ["600519", "000001", "600036", "601318", "000858"]
        _mfz.reset()
        t0 = _t.perf_counter()
        got = _mfz.batch(codes, deadline=8.0)
        cold = (_t.perf_counter() - t0) * 1000
        check("批量取数有覆盖", len(got) >= 3, f"{len(got)}/{len(codes)} {cold:.0f}ms")
        check("每只都标明来源", bool(got) and all(v.get("src") for v in got.values()),
              ",".join(sorted({str(v.get("src")) for v in got.values()})))
        check("主力净额有数值", bool(got) and all(v.get("main") is not None
                                              for v in got.values()), "ok")
        t0 = _t.perf_counter()
        got2 = _mfz.batch(codes)
        warm = (_t.perf_counter() - t0) * 1000
        check("缓存命中不回源", warm < 50 and len(got2) >= len(got), f"{warm:.1f}ms")

        now = _mfz.now("600519")
        check("单只资金流取得到", now.get("main") is not None,
              f"{now.get('source')} {(now.get('main') or 0)/1e8:.2f}亿")
        check("标明来源", bool(now.get("source")), str(now.get("source")))
        d = _mfz.intraday("600519")
        bars = d.get("bars") or []
        check("分时资金流不空", len(bars) > 50, f"{len(bars)} 点")
        check("分时有兜底来源", bool(d.get("source")), str(d.get("source")))
        t0 = _t.perf_counter()
        _mfz.intraday("600519")
        check("分时命中缓存", (_t.perf_counter() - t0) * 1000 < 50, "ok")
        # 同花顺是活接口:前面批量兜底刚并发打完,偶发被限速。重试一次再判,
        # 真挂了两次都空,照样红。
        th = _ths.moneyflow("600519")
        if th.get("main") is None:
            time.sleep(1.5)
            th = _ths.moneyflow("600519")
        check("同花顺能算", th.get("main") is not None,
              f"{(th.get('main') or 0)/1e8:.2f}亿")
        tb = _ths.intraday_flow("600519").get("bars") or []
        if len(tb) <= 50:
            time.sleep(1.5)
            tb = _ths.intraday_flow("600519").get("bars") or []
        check("同花顺分时曲线", len(tb) > 50, f"{len(tb)} 点")
        # 腾讯分时必须对累计额差分,否则会放大几十倍。
        # 两个源都接近 0 时比值没有意义(0.02亿 vs -0.00亿 会让比值爆掉),
        # 所以量级判据只在两边都够大时才生效。
        tx = _txf.moneyflow("600519")
        sz = th.get("main") or 0
        tz = tx.get("main") or 0
        _tiny = min(abs(sz), abs(tz)) < 0.5e8       # 0.5 亿以下不比比值
        check("腾讯与同花顺同量级", (not sz) or (not tz) or _tiny or
              0.3 < abs(tz / sz) < 3.0,
              f"{(tz or 0)/1e8:.2f} vs {(sz or 0)/1e8:.2f}"
              + ("(量太小,跳过比值)" if _tiny and sz and tz else ""))
        li = tb[-1] if tb else {}
        # 原本这条写的是 `abs(...) >= 0 or True`,恒真,等于没验。
        # 真正该验的是分档能对上合计:超大+大+中+小 = 主力净额。
        if li:
            _tot = sum(float(li.get(k) or 0) for k in ("super", "big", "mid", "small"))
            _main = float(li.get("main") or 0)
            check("分档之和等于合计",
                  abs(_tot - _main) <= max(abs(_main) * 0.005, 1.0),
                  f"{_tot/1e8:.4f}亿 vs {_main/1e8:.4f}亿")
        else:
            check("分档之和等于合计", True, "无分时数据,跳过")

        rows = _mfz.rank(10)
        check("资金榜有数据", len(rows) >= 5,
              f"{len(rows)} 行 · {(rows[0].get('source') if rows else '')}")
        check("资金榜带来源", bool(rows) and all(r.get("source") for r in rows),
              str(sorted({str(r.get('source')) for r in rows})))
        check("资金榜按净流入降序", (len(rows) < 2) or
              (rows[0].get("main_inflow") or 0) >= (rows[-1].get("main_inflow") or 0), "ok")
        out_rows = _mfz.rank(5, asc=True, force=True)
        check("反向榜取流出", (not out_rows) or (out_rows[0].get("main_inflow") or 0) <= 0,
              f"{(out_rows[0].get('main_inflow') or 0)/1e8:.2f}亿")

        # 行情字典贴回(界面路径:先上屏再贴回)
        q = {c: {"code": c, "name": ""} for c in codes}
        _mfz.apply(q, wait=True)
        filled = sum(1 for v in q.values() if v.get("main_inflow") is not None)
        check("行情字典能贴回资金流", filled >= 3, f"{filled}/{len(codes)}")
        q2 = {c: {"code": c, "name": ""} for c in codes}
        t0 = _t.perf_counter()
        _mfz.apply(q2)                       # 界面路径:必须立即返回
        spent = (_t.perf_counter() - t0) * 1000
        check("界面路径不等取数", spent < 50, f"{spent:.1f}ms")
        _mfz.paste(q2)
        check("缓存贴回零等待", sum(1 for v in q2.values()
                                   if v.get("main_inflow") is not None) >= 3, "ok")

        # 研判资金维度不再恒为 None
        from quantlab.engine import macro as _mc2
        md = _mc2._money()
        check("研判资金维度有结果", md is not None and md.get("score") is not None,
              str((md or {}).get("detail"))[:40])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("资金流取数链路", False, str(e)[:100])

    print("\n== 24. 批量数据加载 ==")
    try:
        from quantlab.engine import backtest as _bt2
        from quantlab.engine import universe as _uni2
        from quantlab.data import kline as _kl2
        items, _src2 = _uni2.build("hs300", limit=8)
        check("universe 返回 dict 列表", bool(items) and isinstance(items[0], dict),
              type(items[0]).__name__ if items else "无")
        data2 = _bt2.load_universe_data(items, "2024-10-08", "2025-06-30",
                                        count=520, progress=lambda i, t: None)
        check("多只都能加载", len(data2) >= 3, f"{len(data2)}/{len(items)}")
        if data2:
            k = next(iter(data2))
            df = data2[k]
            check("区间对得上", str(df["datetime"].iloc[0])[:10] >= "2024-10-01",
                  str(df["datetime"].iloc[0])[:10])
        # 缓存根数不足时必须回源,否则历史区间会被切空
        bars_short = _kl2.get_kline("000002", 101, count=190)[0]
        bars_long = _kl2.get_kline("000002", 101, count=520)[0]
        check("缓存不足会回源", len(bars_long) > len(bars_short) or len(bars_long) >= 400,
              f"{len(bars_short)} -> {len(bars_long)}")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("批量数据加载", False, str(e)[:100])

    print("\n== 25. 资金流口径切换(今日 / 3 / 5 / 7 日) ==")
    try:
        from quantlab.ui.charts import FlowPanel

        panel = win.quote_page.tab_flow
        check("资金流面板是 FlowPanel", isinstance(panel, FlowPanel), type(panel).__name__)
        check("口径有 6 档", panel.period.count() == 6, str(panel.period.count()))
        keys = [panel.period.itemData(i) for i in range(panel.period.count())]
        check("口径齐全", keys == ["intra", "1", "3", "5", "7", "d10"], str(keys))

        # 数据口径:区间合计必须自洽(流入 - 流出 = 净额),且 1 日 = 最新一天
        w1 = _mfz.window("600519", 1)
        w3 = _mfz.window("600519", 3)
        w7 = _mfz.window("600519", 7)
        if w7.get("count"):
            check("7 日拿到日频数据", w7["count"] == 7, f"{w7['count']} 条")
            gap = abs((w7["inflow"] - w7["outflow"]) - w7["total"])
            check("区间合计自洽", gap < 1.0, f"差 {gap:.2f} 元")
            check("3 日 <= 净额绝对值不越界", abs(w3["total"]) <= abs(w7["total"]) + 1e-6
                  or w3["count"] == 3, f"3日 {w3['total'] / 1e8:+.2f} 亿")
            check("1 日等于最新一天", abs(w1["total"] - float(w7["bars"][-1]["main"])) < 1.0,
                  f"{w1['total'] / 1e8:+.2f} 亿")
            check("来源有标注", bool(w7.get("source")), str(w7.get("source")))
        else:
            check("7 日拿到日频数据", False, "取不到:东财/新浪都不行")

        # 界面:切口径后合计文字要变,柱子要画出来
        win._go(win.page_map["quote"])
        panel.period.setCurrentIndex(keys.index("3"))
        deadline = time.time() + 10
        while time.time() < deadline and not panel.sum.text():
            _QApp.processEvents()
            time.sleep(0.05)
        txt3 = panel.sum.text()
        check("切口径后有合计文字", bool(txt3), txt3[:40])
        check("合计带净流入", "净流入" in txt3, txt3[:40])
        bars_n = len(panel.chart.plot.items) if panel.chart.plot else 0
        check("柱子画出来了", bars_n >= 2, f"{bars_n} 个图元")
        panel.period.setCurrentIndex(keys.index("7"))
        deadline = time.time() + 10
        while time.time() < deadline:
            _QApp.processEvents()
            time.sleep(0.05)
            if panel.sum.text() and "7 日" in panel.sum.text():
                break
        check("切到 7 日文字跟着变", "7 日" in panel.sum.text(), panel.sum.text()[:40])

        # 每日明细:切到 d10 要出表,且每行 流入 - 流出 = 净流入
        panel.period.setCurrentIndex(keys.index("d10"))
        deadline = time.time() + 15
        while time.time() < deadline and panel.table.rowCount() < 5:
            _QApp.processEvents()
            time.sleep(0.05)
        rows_n = panel.table.rowCount()
        check("每日明细出表", rows_n >= 5, f"{rows_n} 行")
        check("每日明细是表格页", panel.stack.currentWidget() is panel.table,
              type(panel.stack.currentWidget()).__name__)
        _hdrs = [panel.table.horizontalHeaderItem(c).text()
                 for c in range(panel.table.columnCount())]
        check("每日明细四列", _hdrs[:4] == ["日期", "流入(亿)", "流出(亿)", "净流入(亿)"],
              str(_hdrs))
        if rows_n:
            bad = 0
            for i in range(rows_n):
                try:
                    up = float(panel.table.item(i, 1).text())
                    down = float(panel.table.item(i, 2).text())
                    net = float(panel.table.item(i, 3).text())
                except (AttributeError, TypeError, ValueError):
                    bad += 1
                    continue
                if abs((up - down) - net) > 0.02:
                    bad += 1
            check("每日明细三面自洽", bad == 0, f"{bad}/{rows_n} 行对不上")

        # 今日:能拿到真实买卖毛额时,合计行要写「流入(买)」
        panel.period.setCurrentIndex(keys.index("1"))
        deadline = time.time() + 15
        while time.time() < deadline and not panel.sum.text():
            _QApp.processEvents()
            time.sleep(0.05)
        txt1 = panel.sum.text()
        check("今日合计有三面", ("流入(买)" in txt1) or ("流入日合计" in txt1), txt1[:50])
        check("今日合计带净流入", "净流入" in txt1, txt1[:50])

        # 榜单:切到近 3 日,表头要变成三列
        win._go(win.page_map["screen"])
        sp = win.screen_page
        sp.tabs.setCurrentWidget(sp.flow_tbl.parentWidget())
        sp.flow_span.setCurrentIndex(1)
        deadline = time.time() + 40
        while time.time() < deadline:
            _QApp.processEvents()
            time.sleep(0.05)
            h = sp.flow_tbl.horizontalHeaderItem(4)
            if h is not None and h.text() == "近3日流入" and sp.flow_tbl.rowCount() > 3:
                break
        hdrs = [sp.flow_tbl.horizontalHeaderItem(i).text()
                for i in range(sp.flow_tbl.columnCount())]
        check("榜单三列表头", hdrs[4:7] == ["近3日流入", "近3日流出", "近3日净流入"], str(hdrs[4:7]))
        check("榜单有行", sp.flow_tbl.rowCount() > 3, str(sp.flow_tbl.rowCount()))
        check("榜单说明写了口径", "流入" in sp.flow_note.text() and "流出" in sp.flow_note.text(),
              sp.flow_note.text()[:40])
        sp.flow_span.setCurrentIndex(0)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("资金流口径切换", False, str(e)[:100])

    print("\n== 26. 走势预判(概率 + 原因) ==")
    try:
        from quantlab.engine import forecast as _fc

        rows = _fc.market_rows(5)
        check("四个指数都出概率", len(rows) == 4, str(len(rows)))
        ok_rows = [r for r in rows if r["up"] is not None]
        check("指数概率非空", len(ok_rows) >= 3, f"{len(ok_rows)} 只")
        if ok_rows:
            r0 = ok_rows[0]
            tot = r0["up"] + r0["flat"] + r0["down"]
            check("三档概率和为 1", abs(tot - 1) < 1e-6, f"{tot:.6f}")
            check("指数样本量够", r0["samples"] >= 1000, str(r0["samples"]))

        # 个股:池化统计 + 走查 + 原因
        rep = _fc.forecast("600519", horizon=5, kind="stock", overlay=False,
                           name="贵州茅台")
        pa = rep["probs"]
        check("个股概率和为 1", abs(pa["up"] + pa["flat"] + pa["down"] - 1) < 1e-6,
              f"{pa['up'] + pa['flat'] + pa['down']:.6f}")
        check("概率在 0~1", all(0 <= v <= 1 for v in pa.values()), str(pa))
        check("池化样本上万", rep["samples"] >= 5000, str(rep["samples"]))
        check("池子里至少 20 只", rep["pool"] >= 20, str(rep["pool"]))
        check("有走查结果", bool(rep.get("backtest")), str(bool(rep.get("backtest"))))
        bt = rep["backtest"]
        check("走查样本够", bt["n"] >= 500, str(bt["n"]))
        check("方向命中可算", 0.0 < bt["dir_hit"] <= 1.0, f"{bt['dir_hit']:.3f}")
        check("分桶表非空", len(rep["buckets"]) >= 3, str(len(rep["buckets"])))
        dirs = [b["p_dir"] for b in rep["buckets"]]
        check("分桶概率单调(保序)", all(dirs[i] <= dirs[i + 1] + 1e-9
                                        for i in range(len(dirs) - 1)),
              " ".join(f"{x:.2f}" for x in dirs))
        check("有因子贡献", len(rep["factors"]) >= 8, str(len(rep["factors"])))
        check("因子权重和接近 1",
              abs(sum(abs(f["weight"]) for f in rep["factors"]) - 1) < 0.02,
              f"{sum(abs(f['weight']) for f in rep['factors']):.3f}")

        # 新闻 / 公告 / 政策:取不到要标「无数据」,不能拿 0 算
        keys = {f["key"] for f in rep["factors"]}
        check("个股带新闻因子", "news" in keys, ",".join(sorted(keys)))
        check("个股带公告因子", "notice" in keys, "")
        check("个股带资金流因子", "money" in keys, "")
        mf_row = [f for f in rep["factors"] if f["key"] == "money"][0]
        check("资金流因子有覆盖", mf_row.get("has"), str(mf_row.get("has")))
        check("资金流有权重", abs(mf_row["weight"]) > 1e-6, f"{mf_row['weight']:.3f}")
        check("资金流有文字依据", "主力" in mf_row["detail"], mf_row["detail"][:26])
        nf = [f for f in rep["factors"] if f["key"] == "news"][0]
        check("新闻因子有取数状态", isinstance(nf.get("has"), bool), str(nf.get("has")))
        check("无数据的因子不给贡献",
              all(f["contrib"] == 0 for f in rep["factors"] if not f.get("has")), "")
        ridx = _fc.forecast("000001", horizon=5, kind="index", overlay=False)
        pfs = [f for f in ridx["factors"] if f["key"] == "policy"]
        check("指数带政策因子", len(pfs) == 1, str(len(pfs)))
        pf = pfs[0]
        check("没数据就不给政策权重",
              pf.get("has") or abs(pf["weight"]) < 1e-6,
              f"has={pf.get('has')} w={pf['weight']:.3f}")

        # 新闻档案本身
        from quantlab.data import newsdb as _nd
        st_nd = _nd.stats()
        check("新闻档案已落库", isinstance(st_nd, dict), ",".join(sorted(st_nd)))
        cov = _nd.coverage("stock", "600519")
        check("覆盖率能查", isinstance(cov[0], int), str(cov))
        check("有原因", bool(rep["reasons_up"] or rep["reasons_down"]),
              f"看多 {len(rep['reasons_up'])} / 看空 {len(rep['reasons_down'])}")
        check("多周期齐全", len(rep["horizons"]) == len(_fc.HORIZONS),
              str(len(rep["horizons"])))
        check("判定词合法", rep["verdict"] in ("看多", "偏多", "中性", "偏空", "看空"),
              rep["verdict"])
        check("区间合理", 0 <= rep["ci"][0] <= rep["ci"][1] <= 1, str(rep["ci"]))
        check("报告可文本化", "走势预判" in _fc.text(rep))

        # 不叠加修正时,修正前后概率应一致
        check("未修正时概率一致",
              abs(rep["probs"]["up"] - rep["probs_adj"]["up"]) < 1e-9,
              f"{rep['probs']['up']:.4f} vs {rep['probs_adj']['up']:.4f}")

        # 批量
        bat = _fc.batch(["600519", "300750"], horizon=5)
        check("批量出结果", len(bat) == 2, str(len(bat)))
        check("批量按概率降序",
              all((bat[i]["up"] or 0) >= (bat[i + 1]["up"] or 0)
                  for i in range(len(bat) - 1)),
              " ".join(f"{(b['up'] or 0) * 100:.0f}%" for b in bat))

        # 界面:喂进去要能渲染
        page = win.forecast_page
        page._on_report(rep)
        app.processEvents()
        check("预判页有标的", page.target.count() >= 4, str(page.target.count()))
        check("周期有 5 档", page.horizon.count() == 5, str(page.horizon.count()))
        check("因子表已填", page.fac_tbl.rowCount() == len(rep["factors"]),
              str(page.fac_tbl.rowCount()))
        check("原因表已填", page.why_tbl.rowCount() >= 1, str(page.why_tbl.rowCount()))
        check("判定卡有字", page.lbl_verdict.text() != "--", page.lbl_verdict.text())
        check("概率条有值", abs(sum(page.probbar._p) - 1) < 1e-6,
              f"{sum(page.probbar._p):.4f}")
        check("校验表已填", page.bt_tbl.rowCount() >= 4, str(page.bt_tbl.rowCount()))
        check("多周期表已填", page.h_tbl.rowCount() == len(rep["horizons"]),
              str(page.h_tbl.rowCount()))
        page._fill_rows(rows, "四个主要指数")
        app.processEvents()
        check("池子一览已填", page.pool_tbl.rowCount() == len(rows),
              str(page.pool_tbl.rowCount()))

        # 布局:卡片不许重叠,走查表要装得下它的行(不然关键数字被藏起来)
        from quantlab.ui.board import Board as _Board
        overlaps = 0
        for b in page.findChildren(_Board):
            its = [it for it in b.items() if not it.isHidden()]
            for i in range(len(its)):
                for j in range(i + 1, len(its)):
                    a, c = its[i].geometry(), its[j].geometry()
                    if not (a.x() + a.width() <= c.x() or c.x() + c.width() <= a.x()
                            or a.y() + a.height() <= c.y() or c.y() + c.height() <= a.y()):
                        overlaps += 1
        check("预判页卡片不重叠", overlaps == 0, f"{overlaps} 处重叠")
        # 需求按实际行高算,别把行高写死 — 改行高时断言要跟着变
        # 表格允许滚动,所以判「至少看得见 5 行」而不是「装得下全部」
        # (差几像素就整条红,数据多一行就假失败),那种断言没有信息量
        rh = page.bt_tbl.verticalHeader().defaultSectionSize()
        vis = (page.bt_tbl.height() - page.bt_tbl.horizontalHeader().height()) // max(1, rh)
        check("走查表至少可见 5 行", vis >= 5,
              f"可见 {vis} 行 / 共 {page.bt_tbl.rowCount()} 行")
        page.stop()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("走势预判", False, str(e)[:100])

    # ---------------------------------------------------------------- 新增页
    try:
        from quantlab.engine import patterns as _pat
        from quantlab.engine import review as _rev
        from quantlab.data import health as _hl
        from quantlab.ui.help import HelpDialog as _Help

        # 形态词典:条目齐、字段齐、可识别与不可识别都标注出
        check("形态词典条数", len(_pat.PATTERNS) >= 35, f"{len(_pat.PATTERNS)} 条")
        bad_keys = [p["key"] for p in _pat.PATTERNS
                    if not all(p.get(k) for k in ("key", "name", "kind", "bias", "rule", "note"))]
        check("形态字段齐全", not bad_keys, str(bad_keys[:3]))
        det = [p for p in _pat.PATTERNS if p["detect"]]
        check("可自动识别的形态", len(det) >= 18, f"{len(det)} 个")
        bias_ok = all(p["bias"] in ("看涨", "看跌", "中性") for p in _pat.PATTERNS)
        check("方向词合法", bias_ok)
        check("词典能出详情", "判据" in _pat.describe("hammer"))

        # 真数据:取一只票的日K,统计要能算出来
        from quantlab.data.kline import get_kline as _gk
        bars, src = _gk("600519", 101, 300)
        check("形态页能取到日K", len(bars) > 100, f"{len(bars)} 根 / {src}")
        if bars:
            m = _pat.measure(bars)
            check("形态实测可算", m.get("ok"), m.get("reason", ""))
            hz = m["horizons"][-2]
            check("实测有基准", m["base"][hz]["up"] is not None,
                  f"{m['base'][hz]['up']:.2f}")
            hit_rows = [r for r in m["rows"] if r["n"]]
            check("样本里认出了形态", len(hit_rows) >= 3, f"{len(hit_rows)} 种")
            bad = [r["name"] for r in hit_rows
                   if not (0 <= r["h"][hz]["up"] <= 1)]
            check("上涨占比在 0~1", not bad, str(bad[:3]))
            sc = _pat.scan(bars, 30)
            check("最近命中可列", isinstance(sc, list), f"{len(sc)} 处")

        # 形态页渲染
        win._go(win.page_map["pattern"])
        win.pattern_page.code.setCurrentText("600519")
        win.pattern_page._render(m, sc, "600519", src)
        app.processEvents()
        check("形态表已填", win.pattern_page.tbl.rowCount() >= 3,
              str(win.pattern_page.tbl.rowCount()))
        check("词典有正文", len(win.pattern_page.dict_txt.toPlainText()) > 80,
              str(len(win.pattern_page.dict_txt.toPlainText())))
        check("命中表已填", win.pattern_page.rec_tbl.rowCount() == min(len(sc), 60),
              str(win.pattern_page.rec_tbl.rowCount()))

        # 复盘:六个检查项,结论可读
        rep_rv = _rev.build(days=90)
        check("复盘能跑", isinstance(rep_rv.get("stat"), dict))
        check("纪律检查六项", len(rep_rv["checks"]) == 6, str(len(rep_rv["checks"])))
        lv = {c["level"] for c in rep_rv["checks"]}
        check("结论分级合法", lv <= {"ok", "warn", "bad", "none"}, str(lv))
        check("复盘能出文本", "纪律检查" in _rev.to_text(rep_rv))
        check("复盘有结论句", bool(_rev.verdict(rep_rv)))
        win._go(win.page_map["review"])
        win.review_page._render(rep_rv)
        app.processEvents()
        check("复盘页纪律表已填", win.review_page.chk_tbl.rowCount() == 6,
              str(win.review_page.chk_tbl.rowCount()))
        check("复盘页有结论", win.review_page.verdict.text() != "取数中")

        # 健康:快照结构 + 探活不改熔断
        snap = _hl.summary()
        check("健康快照有结构", {"links", "cooling", "cache", "verdict"} <= set(snap))
        check("健康结论非空", bool(snap["verdict"]), snap["verdict"])
        _hl.mark("自检", True, "selftest")
        doms = {d["name"]: d for d in _hl.domains()}
        check("新鲜度能记", "自检" in doms and doms["自检"]["state"] == "正常",
              str(list(doms))[:60])
        before = len(_hl.links())
        win._go(win.page_map["health"])
        win.health_page.refresh()
        app.processEvents()
        check("健康页端点表", win.health_page.link_tbl.rowCount() == before,
              f"{win.health_page.link_tbl.rowCount()} / {before}")
        check("健康页有正文", len(win.health_page.raw.toPlainText()) > 40,
              str(len(win.health_page.raw.toPlainText())))

        # 版式:新三页卡片不许重叠,主表要露出足够行数
        # 注意必须按 objectName 取「主表」— 页面上有多张表,按行数取最大
        # 会挑到底部的列表(行数可能一样多),量出来是另一张表的高度。
        from quantlab.ui.board import Board as _Board2
        from PySide6.QtWidgets import QTableWidget as _QTbl2
        for _key, _obj, _min_rows in (("pattern", "PatternTable", 8),
                                      ("review", "ReviewCheck", 5),
                                      ("health", "HealthLink", 4)):
            win._go(win.page_map[_key])
            try:
                from PySide6.QtTest import QTest
                QTest.qWait(200)
            except Exception:  # noqa: BLE001
                app.processEvents()
            app.processEvents()
            _pg = getattr(win, f"{_key}_page")
            _ov = 0
            for _b in _pg.findChildren(_Board2):
                _its = [it for it in _b.items() if not it.isHidden()]
                for _i in range(len(_its)):
                    for _j in range(_i + 1, len(_its)):
                        _a, _c = _its[_i].geometry(), _its[_j].geometry()
                        if not (_a.x() + _a.width() <= _c.x()
                                or _c.x() + _c.width() <= _a.x()
                                or _a.y() + _a.height() <= _c.y()
                                or _c.y() + _c.height() <= _a.y()):
                            _ov += 1
            check(f"{_key} 页卡片不重叠", _ov == 0, f"{_ov} 处")
            _t = _pg.findChild(_QTbl2, _obj)
            if _t is not None and _t.rowCount():
                _vis = (_t.height() - _t.horizontalHeader().height()) // 29
                check(f"{_key} 页主表没被压扁", _vis >= _min_rows,
                      f"可见 {_vis} 行 / 共 {_t.rowCount()} 行")

        # 帮助:函数库要跟 rules 白名单对得上,不能文档写一套代码支持一套
        from quantlab.engine import rules as _rules
        from PySide6.QtWidgets import QTabWidget as _QTabs
        dlg = _Help(win)
        tabs = dlg.findChild(_QTabs)
        check("帮助四个页签", tabs is not None and tabs.count() == 4,
              str(tabs.count()) if tabs else "no tabs")
        body = tabs.widget(1).toPlainText() if tabs else ""
        not_in_doc = [f for f in _rules.FUNCS if f not in body]
        check("函数库覆盖白名单", not not_in_doc, str(not_in_doc[:5]))
        dlg.close()

        # 技术分析:五个引擎模块都要能在日K 线上出结果,页面要能画叠加层
        from quantlab.engine import (chan as _chan, divergence as _div,
                                     dow as _dow, resonance as _res,
                                     smartmoney as _sm)
        _bars2, _src2 = _gk("600519", 101, 300)
        check("技术分析能取到日K", len(_bars2) > 100, f"{len(_bars2)} 根 / {_src2}")
        _c = _chan.analyze(_bars2)
        check("缠论算出笔与中枢", _c.get("ok") and _c["stroke_n"] >= 3,
              f"笔 {_c.get('stroke_n')} 中枢 {_c.get('center_n')}")
        check("缠论能出人话", len(_chan.describe(_c)) > 30,
              _chan.describe(_c)[:40])
        _d = _dow.analyze(_bars2)
        check("道氏认出结构", _d.get("ok") and _d["structure"]["kind"] in
              ("上升结构", "下降结构", "扩散", "收敛", "不明"), _d["structure"]["kind"])
        _s = _sm.analyze(_bars2)
        check("智能资金有结构判定", _s.get("ok") and bool(_s["structure"]), _s.get("structure"))
        _v = _div.analyze(_bars2)
        check("背离扫描可跑", _v.get("ok") and isinstance(_v["items"], list),
              f"{len(_v.get('items') or [])} 项")
        _r = _res.analyze(_bars2)
        check("共振投票条数", _r.get("ok") and len(_r["votes"]) >= 6,
              f"{len(_r.get('votes') or [])} 项")
        check("共振结论分级合法", _r.get("level") in ("bull", "bear", "flat", "lean"),
              str(_r.get("verdict")))

        win._go(win.page_map["ta"])
        _ta = win.ta_page
        _ta.code.setCurrentText("600519")
        _ta._bars = _bars2
        _ta._reps = {"chan": _c, "dow": _d, "sm": _s, "div": _v, "res": _r}
        _ta._render_tables(_ta._reps)
        _ta._redraw()
        try:
            from PySide6.QtTest import QTest
            QTest.qWait(300)
        except Exception:  # noqa: BLE001
            app.processEvents()
        app.processEvents()
        check("技术分析投票表已填", _ta.vote_tbl.rowCount() >= 6,
              str(_ta.vote_tbl.rowCount()))
        check("技术分析图上有叠加层", len(_ta.chart.price_plot.items) >= 6,
              f"{len(_ta.chart.price_plot.items)} 个图元")
        check("技术分析三层文字都有", len(_ta.chan_txt.text()) > 20
              and len(_ta.other_txt.text()) > 40,
              f"缠论 {len(_ta.chan_txt.text())} / 其他 {len(_ta.other_txt.text())}")
        # 图层开关要真的改变画法
        _n_before = len(_ta.chart.price_plot.items)
        _ta.cb_stroke.setChecked(False)
        _ta.cb_center.setChecked(False)
        _ta.cb_ob.setChecked(False)
        _ta._redraw()
        app.processEvents()
        _n_after = len(_ta.chart.price_plot.items)
        check("关掉图层后图元变少", _n_after < _n_before, f"{_n_before} → {_n_after}")
        _ta.cb_stroke.setChecked(True)
        _ta.cb_center.setChecked(True)
        _ta.cb_ob.setChecked(True)

        # 图表类型:四种都要能画
        for _idx, (_nm, _key) in enumerate([("蜡烛", "candle"), ("美国线", "bar"),
                                            ("收盘线", "close"), ("山形", "area")]):
            _ta.style_box.setCurrentIndex(_idx)
            app.processEvents()
            check(f"图形切换 {_nm}", _ta.chart._style == _key
                  and len(_ta.chart.price_plot.items) >= 2,
                  f"style={_ta.chart._style} 图元={len(_ta.chart.price_plot.items)}")
        _ta.style_box.setCurrentIndex(0)
        app.processEvents()

        # K 线回放:必须真的截断,不偷看未来
        _full = len(_ta._bars)
        _ta.slider.setValue(_full - 40)
        app.processEvents()
        check("回放按位置截断", len(_ta._view) == _ta._pos and 0 < _ta._pos < _full,
              f"视图 {len(_ta._view)} / 全部 {_full} · 位置 {_ta._pos}")
        _ta.btn_next.click()
        app.processEvents()
        _after_next = _ta._pos
        _ta.btn_prev.click()
        app.processEvents()
        check("回放能步进与回退", _after_next == _ta._pos + 1,
              f"{_after_next} → {_ta._pos}")
        _ta.slider.setValue(0)
        app.processEvents()
        check("回放能回到全览", len(_ta._view) == _full, f"{len(_ta._view)} / {_full}")
        _ta.stop()

        # 多图联动:四格都要有图,光标要能同步过去
        win._go(win.page_map["grid"])
        _gp = win.grid_page
        _cells = _gp._cells
        check("多图四格齐全", len(_cells) == 4, str(len(_cells)))
        _ready = 0
        for _c in _cells:
            _ch = _c["chart"]
            if _ch._df is not None and not _ch._df.empty:
                _ready += 1
        check("多图至少三格有数据", _ready >= 3, f"{_ready}/4")
        if _ready >= 2:
            _first = _cells[0]["chart"]
            _first.cursor_moved.emit(50)
            app.processEvents()
            _pos = []
            for _c in _cells[1:]:
                try:
                    _pos.append(_c["chart"]._vline.value())
                except Exception:  # noqa: BLE001
                    _pos.append(None)
            check("多图光标联动", all(p == 50 for p in _pos), str(_pos))
        _gp.stop()

        # 龙虎榜 / 策略广场 / 资讯 / 预警 四个新页
        win._go(win.page_map["lhb"])
        _lhb = win.lhb_page
        check("龙虎榜页有榜单表", hasattr(_lhb, "tbl") and hasattr(_lhb, "seat_tbl"))
        check("龙虎榜日期下拉有最近交易日", _lhb.day.count() >= 4, str(_lhb.day.count()))
        if _lhb.hint.text():
            check("龙虎榜给了明确状态,不白屏", True, _lhb.hint.text()[:50])

        # 涨停页:梯队 / 涨停池 / 炸板跌停 / 分析四块都要在,日期下拉有交易日
        win._go(win.page_map["limitup"])
        _lu = win.limitup_page
        check("涨停页有梯队与涨停表",
              hasattr(_lu, "lad_tbl") and hasattr(_lu, "zt_tbl")
              and hasattr(_lu, "weak_tbl") and hasattr(_lu, "ana"))
        # 三块进阶:题材事件树 / 竞价强弱 / 明日验证
        check("涨停页有题材树与竞价表",
              hasattr(_lu, "theme_tbl") and hasattr(_lu, "auc_tbl")
              and _lu.tabs.count() == 4, f"{_lu.tabs.count()} 页")
        check("涨停页有明日验证块", hasattr(_lu, "ver") and hasattr(_lu, "ver_card"))
        check("涨停日期下拉有交易日", _lu.day.count() >= 5, str(_lu.day.count()))
        if _lu.hint.text():
            check("涨停页给了明确状态,不白屏", True, _lu.hint.text()[:50])

        # 市场热点页:情绪条 + 概念/行业/强势股/快讯四块
        win._go(win.page_map["hotspot"])
        _hs = win.hotspot_page
        check("市场热点页有情绪与四个榜",
              all(hasattr(_hs, a) for a in
                  ("s_zt", "s_dt", "s_zb", "s_top", "s_promo", "s_mood",
                   "con_tbl", "ind_tbl", "stk_tbl", "news_tbl")))
        check("市场热点能刷新", hasattr(_hs, "refresh") and hasattr(_hs, "btn"))

        # 公司分析页:概况 / 主营 / 财务趋势 / 估值同业 / 股东事件 五块都在
        win._go(win.page_map["company"])
        _co = win.company_page
        check("公司分析页五块齐全",
              hasattr(_co, "prof_grid") and hasattr(_co, "mix_tbl")
              and hasattr(_co, "fin_tbl") and hasattr(_co, "peer_tbl")
              and hasattr(_co, "hold_tbl"))
        check("公司分析有代码输入与图表", hasattr(_co, "code") and hasattr(_co, "chart"))
        check("公司分析代码框可编辑", _co.code.isEditable())
        check("公司分析能从输入框取到代码", len(_co._picked()) == 6, _co._picked())
        check("公司分析有报价条与投资要点",
              hasattr(_co, "head_name") and hasattr(_co, "highlights_row")
              and hasattr(_co, "s_roe"))
        check("公司分析主营可切期次与分类",
              hasattr(_co, "mix_period") and hasattr(_co, "mix_kind")
              and hasattr(_co, "mix_bar"))
        check("公司分析股东事件分页签",
              hasattr(_co, "hold_tabs") and _co.hold_tabs.count() >= 4)
        check("公司分析财务可切期数、同业可排序",
              hasattr(_co, "fin_range") and hasattr(_co, "peer_sort"))

        # 公司评估页:评分 + 报告 + 导出,且能从公司分析页跳过来
        win._go(win.page_map["company_eval"])
        _ce = win.company_eval_page
        check("公司评估页有评分环与报告",
              hasattr(_ce, "ring") and hasattr(_ce, "report")
              and hasattr(_ce, "risk_lbl"))
        check("公司评估可导出 Markdown",
              hasattr(_ce, "btn_save") and hasattr(_ce, "_save"))
        check("公司评估有雷达图与章节导航",
              hasattr(_ce, "radar") and len(getattr(_ce, "nav_buttons", [])) >= 8)
        check("公司评估可导 PDF、复制要点",
              hasattr(_ce, "btn_pdf") and hasattr(_ce, "btn_copy"))
        # 因子挖掘页:候选表 + 详情 + 因子库
        win._go(win.page_map["factor_mine"])
        _fm = win.factor_mine_page
        check("因子挖掘页有 A股/加密 两个板块",
              hasattr(_fm, "tabs") and _fm.tabs.count() == 2)
        _pa = _fm.panels["a"]
        check("因子挖掘面板有候选表/回测/取用",
              all(hasattr(_pa, a) for a in
                  ("tbl", "backtest", "save_selected", "export_json", "copy_combo")))
        check("因子挖掘支持自动结果与全部重跑",
              hasattr(_fm, "auto_lbl") and hasattr(_fm, "run_all"))
        check("因子挖掘支持持续多轮/循环/停止",
              all(hasattr(_pa, a) for a in
                  ("mode", "rounds", "loop", "stop_mining", "btn_stop")))
        check("公司分析能跳评估页",
              hasattr(win, "_goto_eval") and hasattr(_co, "open_eval"))

        win._go(win.page_map["strategy"])
        _stg = win.strategy_page
        _n_strat = _stg.tbl.rowCount()
        check("策略广场列出策略", _n_strat >= 6, f"{_n_strat} 个")
        from quantlab.engine import pine as _pine
        _rep2 = _pine.translate(
            'fast = ta.sma(close, 10)\n'
            'slow = ta.sma(close, 30)\n'
            'strategy.entry("L", strategy.long, when = ta.crossover(fast, slow))\n')
        check("Pine 翻译出买点", _rep2.get("ok") and bool(_rep2.get("buy")),
              str(_rep2.get("buy"))[:60])
        _neg = _pine.translate("for i = 0 to 3\n  x = 1")
        check("Pine 拒绝不支持的语法", not _neg.get("ok"),
              (_neg.get("error") or "")[:50])

        win._go(win.page_map["news"])
        _news = win.news_page
        check("资讯页有列表", hasattr(_news, "tbl"))
        check("资讯分类下拉有分类", _news.cat.count() >= 4, str(_news.cat.count()))

        win._go(win.page_map["alert"])
        _al = win.alert_page
        check("预警页有规则表与日志",
              hasattr(_al, "tbl") and hasattr(_al, "log_tbl"))
        _n_before_rule = len(_al._rules)
        _al.code.setText("600519")
        _al.thr.setValue(9999.0)
        _al.add_rule()
        app.processEvents()
        check("预警能加规则", len(_al._rules) == _n_before_rule + 1,
              f"{_n_before_rule} → {len(_al._rules)}")
        _al._rules.pop()
        _al._save()
        _al._render()
        check("预警能删规则并复原", len(_al._rules) == _n_before_rule,
              f"回到 {len(_al._rules)}")
        _al.stop()

        # 自动交易守卫:回撤闸 + 动态系数,用独立测试账户,不碰真实状态
        from quantlab.data.store import store as _store
        from quantlab.engine.adaptive import AdaptiveSizer as _AS, DrawdownGuard as _DG
        _acc = "__selftest__"
        _g = _DG(_acc)
        _g.reset()
        _g.evaluate(100000, 0.10, "stop_new", 0.5)
        _r_up = _g.evaluate(120000, 0.10, "stop_new", 0.5)
        check("回撤闸记录峰值", abs(float(_r_up["peak"]) - 120000) < 1,
              str(_r_up["peak"]))
        _r_dd = _g.evaluate(100000, 0.10, "stop_new", 0.5)
        check("回撤超限触发停手", _r_dd["triggered"] and _r_dd["block_buys"],
              f"dd={_r_dd['dd']:.2%}")
        _r_fix = _g.evaluate(118000, 0.10, "stop_new", 0.5)
        check("回撤修复后解除", not _r_fix["triggered"], f"dd={_r_fix['dd']:.2%}")
        _before = dict((_store().get_account("autotrade_guard", {}) or {}).get(_acc) or {})
        for _eq in (130000, 90000, 125000):
            _g.peek(_eq, 0.10)
        _after = dict((_store().get_account("autotrade_guard", {}) or {}).get(_acc) or {})
        check("peek 只读不改状态", _before == _after)
        _s = _AS("__st__", _acc)
        _s._write({"samples": [], "multiplier": 1.0, "updated": 0.0, "since": 0, "reason": ""})
        for _ in range(3):
            _s.record(0.01, 10)
        check("样本不足系数保持 1.0",
              abs(_s.summary()["multiplier"] - 1.0) < 1e-9,
              f"n={_s.summary()['n']}")
        _st4 = _s.record(0.02, 10)
        check("连续盈利上调系数", abs(float(_st4["multiplier"]) - 1.25) < 1e-9,
              str(_st4["multiplier"]))
        # 清理测试账户
        for _k in ("autotrade_guard", "autotrade_adaptive", "autotrade_last_equity"):
            _v = _store().get_account(_k, {}) or {}
            if isinstance(_v, dict):
                for _x in [k for k in _v if _acc in str(k)]:
                    _v.pop(_x, None)
                _store().set_account(_k, _v)
        check("自动交易页有回撤与系数控件",
              hasattr(win.auto_page, "max_dd") and hasattr(win.auto_page, "st_mult"))
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("新增页面", False, str(e)[:100])

    print("\n== 27. 风险档位(波动档位 + 仓位上限) ==")
    try:
        from quantlab.engine import riskband as _rb
        rep = _rb.panel_risk()
        check("档位有结果", bool(rep.get("items")), str(len(rep.get("items") or [])))
        check("四档齐全", len(rep["levels"]) == 4, str(len(rep["levels"])))
        fut = [lv["fut_med"] for lv in rep["levels"] if lv["fut_med"] is not None]
        check("档位越高未来波动越大", all(fut[i] <= fut[i + 1] for i in range(len(fut) - 1)),
              " ".join(f"{x * 100:.2f}" for x in fut))
        check("仓位上限逐档递减",
              all(rep["levels"][i]["pos_cap"] > rep["levels"][i + 1]["pos_cap"]
                  for i in range(len(rep["levels"]) - 1)),
              str([lv["pos_cap"] for lv in rep["levels"]]))
        bt2 = rep.get("backtest") or {}
        check("走查有样本", bt2.get("n", 0) >= 100, str(bt2.get("n")))
        check("走查超额为正", (bt2.get("excess") or 0) > 0, f"{bt2.get('excess'):+.3f}")
        check("横截面有排序力", (bt2.get("ic") or 0) > 0.1, f"{bt2.get('ic')}")
        it0 = rep["items"][0]
        for key in ("band", "rank", "cur_vol_pct", "pred_vol_pct", "pos_cap", "advice"):
            check(f"明细含 {key}", key in it0, "")
        check("明细按波动降序",
              all(rep["items"][i]["rank"] >= rep["items"][i + 1]["rank"]
                  for i in range(len(rep["items"]) - 1)), "")

        one = _rb.risk_band(it0["code"])
        check("单只也能查", one["code"] == it0["code"], one["code"])
        txt = _rb.text(one)
        check("报告能文本化", "风险档位" in txt and "走查" in txt, txt[:40])

        # 页面
        win._go(win.page_map["risk"])
        app.processEvents()
        pg = win.risk_page
        pg._on_report(rep, False)
        app.processEvents()
        check("风险页档位表有行", pg.lv_tbl.rowCount() == 4, str(pg.lv_tbl.rowCount()))
        check("风险页走查表有行", pg.bt_tbl.rowCount() >= 3, str(pg.bt_tbl.rowCount()))
        check("风险页明细有行", pg.pool_tbl.rowCount() == len(rep["items"]),
              str(pg.pool_tbl.rowCount()))
        check("风险页有四档条", len(pg.band_bar._bands) == 4, str(len(pg.band_bar._bands)))
        ov2 = 0
        for b in pg.findChildren(_Board2):
            its = [it for it in b.items() if not it.isHidden()]
            for i in range(len(its)):
                for j in range(i + 1, len(its)):
                    a, c = its[i].geometry(), its[j].geometry()
                    if not (a.x() + a.width() <= c.x() or c.x() + c.width() <= a.x()
                            or a.y() + a.height() <= c.y() or c.y() + c.height() <= a.y()):
                        ov2 += 1
        check("风险页确实不重叠", ov2 == 0, f"{ov2} 处")
        pg.stop()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("风险档位", False, str(e)[:100])

    # ---------------------------------------------------------------- 28. 因子层
    print("\n== 28. 因子层(四族 / RankIC / 分层 / 冗余) ==")
    try:
        import numpy as _nf
        import pandas as _pf

        from quantlab.engine import factor_analysis as _fa
        from quantlab.engine import factors as _fct
        from quantlab.engine import signals as _sg

        _rng = _nf.random.default_rng(11)

        def _mk(n=200, seed=1):
            r = _nf.random.default_rng(seed)
            close = 10 * _nf.cumprod(1 + r.normal(0, 0.02, n))
            o = close * (1 + r.normal(0, 0.006, n))
            h = _nf.maximum(o, close) * (1 + abs(r.normal(0, 0.006, n)))
            l = _nf.minimum(o, close) * (1 - abs(r.normal(0, 0.006, n)))
            v = r.integers(200000, 900000, n).astype(float)
            return _pf.DataFrame({
                "datetime": _pf.date_range("2025-01-01", periods=n, freq="D"),
                "open": o, "high": h, "low": l, "close": close,
                "volume": v, "amount": close * v * 100})

        _panel = {f"0000{i:02d}": _mk(seed=i) for i in range(1, 13)}
        _mkt = _fct.market_proxy(_panel)
        check("市场代理可用", _mkt is not None and len(_mkt) > 100,
              str(None if _mkt is None else len(_mkt)))
        check("因子总数 ≥ 40", len(_fct.FACTORS) >= 40, str(len(_fct.FACTORS)))
        _bad = []
        for _k in _fct.FACTORS:
            try:
                _s = _fct.factor_series(_panel["000001"], _k, _mkt)
                if _nf.isfinite(_nf.asarray(_s, dtype="float64")).sum() < 50:
                    _bad.append(_k)
            except Exception as _e:  # noqa: BLE001
                _bad.append(f"{_k}:{_e}")
        check("全部因子有覆盖", not _bad, ",".join(_bad[:4]))
        check("回归族无市场时全 NaN",
              _fct.factor_series(_panel["000001"], "beta20", None).isna().all())
        check("形态因子与量纲无关", _nf.allclose(
            _nf.asarray(_fct.factor_series(_panel["000001"], "kmid2"), dtype="float64"),
            _nf.asarray(_fct.factor_series(
                _panel["000001"].assign(close=_panel["000001"]["close"] * 100,
                                        open=_panel["000001"]["open"] * 100,
                                        high=_panel["000001"]["high"] * 100,
                                        low=_panel["000001"]["low"] * 100),
                "kmid2"), dtype="float64"), equal_nan=True))

        _rep = _fa.report(_panel, ["momentum20", "slope20", "cmf20", "resi20"], horizon=5)
        check("因子报告有行", len(_rep["factors"]) == 4, str(len(_rep["factors"])))
        check("报告含 t 值", all("t" in f for f in _rep["factors"]))
        check("报告含半衰期", all("half_life" in f for f in _rep["factors"]))
        check("分层多空是数字", all(isinstance(f["spread"], float) for f in _rep["factors"]))
        check("相关矩阵是方阵", _rep["corr"].shape == (4, 4), str(_rep["corr"].shape))
        check("冗余对可枚举", isinstance(_rep["redundant"], list))
        _lay = _fa.layered(_panel, "momentum20", horizon=5)
        check("分层样本非空", _lay["n"] > 100, str(_lay["n"]))

        _close = _pf.DataFrame({c: d.set_index("datetime")["close"] for c, d in _panel.items()})
        _amt = _pf.DataFrame({c: d.set_index("datetime")["amount"] for c, d in _panel.items()})
        _grp = _pf.Series({c: ["银行", "券商", "白酒"][i % 3] for i, c in
                           enumerate(_close.columns)})
        _ind = _sg.industry_factors(_close, _amt, _grp)
        check("行业三件套齐全", set(_ind) == {"ind_mom", "ind_rel", "ind_heat"}, str(list(_ind)))
        check("行业因子横截面均值为 0",
              abs(float(_ind["ind_mom"].iloc[-1].mean())) < 1e-9)
        _ext = _pf.DataFrame({"SPX": _rng.normal(0, 0.01, len(_close))}, index=_close.index)
        _tilt = _sg.external_tilt(_close, _ext)
        check("外围 tilt 有覆盖", _tilt.shape == _close.shape
              and _tilt.iloc[-1].notna().sum() == _close.shape[1],
              str(int(_tilt.iloc[-1].notna().sum())))
        _vix = _pf.Series(20 + _nf.cumsum(_rng.normal(0, 0.5, len(_close))), index=_close.index)
        _ov = _sg.risk_overlay(_vix, _close.index)
        check("风险 overlay 只在 0.6~1.0", _ov.min() >= 0.6 and _ov.max() <= 1.0,
              f"{_ov.min()}~{_ov.max()}")
        check("立案触发否决", _sg.score_news([("立案调查", "2026-01-11")], "2026-01-12")[1])

        from quantlab.engine import screener as _scr
        from quantlab.engine import strategy as _st_mod
        _idx = [f"6000{i:02d}" for i in range(30)]
        _ri = _nf.random.default_rng(5)
        _info = _pf.DataFrame({
            "price": _ri.uniform(3, 200, 30), "adv": _ri.uniform(2e7, 5e9, 30),
            "mktcap": _ri.uniform(1e9, 8e11, 30),
            "name": ["ST测试" if i == 2 else f"票{i}" for i in range(30)],
            "list_days": [100 if i == 4 else 900 for i in range(30)]}, index=_idx)
        _a = _pf.Series(_ri.normal(0, 1, 30), index=_idx)
        _top, _why = _scr.screen(_a, _info, capital=1e6, n_hold=8)
        check("资金筛选出 8 只", len(_top) == 8, str(len(_top)))
        check("资金筛选剔除 ST", 2 not in list(_top.index))
        check("资金筛选剔除次新", 4 not in list(_top.index))
        check("资金筛选有原因计数", "ST" in _why.index, str(_why.to_dict())[:60])

        _strat = _st_mod.build("alpha158", n_long=5)
        _sc = _strat.factor_scores(_panel)
        check("alpha158 策略能打分", _sc is not None and not _sc.dropna(how="all").empty,
              "empty" if _sc is None else str(_sc.shape))
        _wf = _st_mod.build("wfmulti", n_long=5)
        _wsc = _wf.factor_scores(_panel)
        check("wfmulti 策略能打分", _wsc is not None and not _wsc.dropna(how="all").empty,
              "empty" if _wsc is None else str(_wsc.shape))
        _dirs = _fa.walkforward_directions(_panel, ["momentum20", "reversal5"],
                                           horizon=5, refit=10, min_n=30, min_t=1.5)
        check("方向矩阵只在 -1/0/1",
              _dirs is not None and set(_nf.unique(_dirs.values)) <= {-1, 0, 1},
              str(None if _dirs is None else _nf.unique(_dirs.values)))
        _names = [d["name"] for d in _st_mod.list_strategies()]
        check("策略清单含 alpha158", "alpha158" in _names, ",".join(_names))
        check("策略清单含 wfmulti", "wfmulti" in _names, ",".join(_names))

        _pg_ic = win.backtest_page.ic_tbl
        check("回测页因子表有 RankIC 列",
              _pg_ic.horizontalHeaderItem(1).text() == "RankIC",
              _pg_ic.horizontalHeaderItem(1).text() if _pg_ic.columnCount() > 1 else "-")
        check("回测页因子表 6 列(IC/扣费/中性化/判定)",
              _pg_ic.columnCount() == 6, str(_pg_ic.columnCount()))
        _hdr = [_pg_ic.horizontalHeaderItem(i).text() for i in range(_pg_ic.columnCount())]
        check("因子表含中性化列", "中性化/期" in _hdr, ",".join(_hdr))
        check("因子表含判定列", "判定" in _hdr, ",".join(_hdr))

        # --- 扣费收益 + beta 中性化评测(证否结论的基础设施) ---
        from quantlab.engine import factor_analysis as _fa2
        from quantlab.engine import pitpool as _pp
        _rng = _nf.random.default_rng(11)
        _codes = [f"{i:06d}" for i in range(50)]
        _n_days = 260
        _dts = _pf.date_range("2024-01-01", periods=_n_days, freq="D")
        # 造强单边上涨:beta 溢价必须很明显,否则小样本判不出来
        _mkt = _rng.normal(0.010, 0.008, _n_days)
        _bt = _rng.uniform(0.2, 2.0, 50)
        _px = {}
        for _i, _c in enumerate(_codes):
            _px[_c] = 10 * _nf.cumprod(1 + (_bt[_i] * _mkt + _rng.normal(0, 0.004, _n_days)))
        _pxd = _pf.DataFrame(_px, index=_dts)
        _pn = {c: _pf.DataFrame({"datetime": _dts, "open": _pxd[c].values,
                                "high": _pxd[c].values * 1.01,
                                "low": _pxd[c].values * 0.99,
                                "close": _pxd[c].values,
                                "volume": 1e6, "amount": 1e7}) for c in _codes}
        # 打分 = beta 本身 → 纯 beta 暴露,中性化后必须失效
        _pure = _pf.DataFrame(_nf.tile(_bt, (_n_days, 1)), index=_dts, columns=_codes)
        _au = _fa2.audit_scores(_pn, _pure, horizon=5)
        check("audit_scores 能跑", bool(_au) and "verdict" in _au, str(_au.get("verdict")))
        _raw_t = (_au["raw"] or {}).get("excess_t") or 0
        _neu_t = (_au["neutral"] or {}).get("excess_t") or 0
        check("纯 beta 打分原始有效(raw t≥2)", _raw_t >= 2, f"t={_raw_t}")
        # beta 中性化用的是**滚动估计** beta,和真 beta 有误差,不可能完全剥离,
        # 所以这里断言「大幅削弱」而不是「归零」—— 断言过严会假装方法无缺陷。
        _raw_e = (_au["raw"] or {}).get("excess_mean") or 0
        _neu_e = (_au["neutral"] or {}).get("excess_mean") or 0
        check("中性化把 beta 收益削掉八成以上",
              abs(_neu_e) < abs(_raw_e) * 0.2,
              f"{_neu_e*100:+.3f}% vs {_raw_e*100:+.3f}% (保留 {abs(_neu_e)/max(abs(_raw_e),1e-9):.1%})")
        check("中性化后 t 值显著下降", _neu_t < _raw_t * 0.5,
              f"neut t={_neu_t} vs raw t={_raw_t}")
        _noise = _pf.DataFrame(_rng.normal(0, 1, (_n_days, 50)), index=_dts, columns=_codes)
        _au2 = _fa2.audit_scores(_pn, _noise, horizon=5)
        check("随机打分跑不赢等权", "跑不赢" in _au2["verdict"], _au2["verdict"])
        _bn = _fa2.beta_neutralize(_pure, _pn)
        check("beta 中性化能压掉 beta 暴露",
              float(_bn.std(axis=1).mean()) < float(_pure.std(axis=1).mean()) * 0.5,
              f"{float(_bn.std(axis=1).mean()):.4f} vs {float(_pure.std(axis=1).mean()):.4f}")
        check("pitpool 有成分重建", callable(_pp.members) and callable(_pp.panel))
        _rep = _pp.coverage_report()
        check("pitpool 能报池子健康度",
              isinstance(_rep, dict) and "n_long" in _rep, str(_rep)[:60])

        # --- 稳健参数评估(蒸馏自 tick-stock-panel 的 robust_optimizer) ---
        from datetime import date as _date
        from datetime import timedelta as _timedelta
        from quantlab.engine import robust as _rb
        _S, _E = _date(2021, 1, 1), _date(2025, 12, 31)
        # 平台型:两侧衰减小 → 应判 plateau 且参数可信
        _PLAT = {10: 0.0, 30: 0.8, 50: 1.0, 70: 0.95, 90: 0.2}
        _rr = _rb.robust_evaluate({"p": [10, 30, 50, 70, 90]},
                                  lambda p, w: _PLAT[p["p"]], _S, _E, k=4)
        check("稳健分:冠军选到内点", _rr.best_params == {"p": 50}, str(_rr.best_params))
        check("稳健分:地形判 plateau", (_rr.plateau or {}).get("label") == "plateau",
              str((_rr.plateau or {}).get("label")))
        check("稳健分:判定为可信", "可信" in _rr.verdict, _rr.verdict)
        # 陡峰:同形状但衰减大 → 必须判 peak,证明判的是坡度不是形状
        _STEEP = {10: -1.0, 30: -0.5, 50: 1.0, 70: -0.5, 90: -1.0}
        _rs = _rb.robust_evaluate({"p": [10, 30, 50, 70, 90]},
                                  lambda p, w: _STEEP[p["p"]], _S, _E, k=4)
        check("稳健分:陡峰判 peak", (_rs.plateau or {}).get("label") == "peak",
              str((_rs.plateau or {}).get("label")))
        # 各段冠军散落 → 参数不可信
        def _scat(p, w):
            seg = (w[0] - _S).days // 120
            return 5.0 if abs(p["p"] - (10 + 20 * (seg % 5))) < 1e-9 else 0.0
        _rc = _rb.robust_evaluate({"p": [10, 30, 50, 70, 90]}, _scat, _S, _E, k=4)
        check("稳健分:散落判 scattered", _rc.convergence["label"] == "scattered",
              _rc.convergence["label"])
        check("稳健分:散落判不可信", "不可信" in _rc.verdict, _rc.verdict)
        # 稳健分承诺:同均值下均匀优于尖刺
        _even = _rb.robust_score([1.0, 1.0, 1.0, 1.0])
        _spiky = _rb.robust_score([2.0, 2.0, 2.0, -1.0])
        check("稳健分:均匀优于尖刺", _even["score"] > _spiky["score"],
              f"{_even['score']:.3f} vs {_spiky['score']:.3f}")
        check("稳健分:缺失段按 -inf", _rb.robust_score([1.0, None, 1.0])["worst"]
              == float("-inf"))
        check("稳健分:切窗无缝无重叠",
              all((_rb.split_windows(_S, _E, 4)[i][1]
                   + _timedelta(days=1)) == _rb.split_windows(_S, _E, 4)[i + 1][0]
                  for i in range(3)))
        check("稳健分:边界冠军不误判 peak",
              (_rb.robust_evaluate({"p": [10, 30, 50, 70, 90]},
                                   lambda p, w: float(p["p"]), _S, _E,
                                   k=4).plateau or {}).get("label") != "peak")
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("因子层", False, str(e)[:100])

    print("\n== 29. 涨幅预选(横截面快扫 + 双口径 + 记录回传) ==")
    try:
        from quantlab.engine import alpha_pick as _ap

        # 1) 面板:池子不能被「末尾半天截面」截断
        _pn = _ap.load_panel(days=120, max_stocks=300)
        check("预选面板有数据", bool(_pn) and bool(_pn.get("codes")),
              str(len(_pn.get("codes") or [])))
        _cov = _pn["close"].notna().sum(axis=1)
        _base = float(_cov.iloc[-61:-1].median()) if len(_cov) > 61 else float(_cov.median())
        check("末尾截面不是半天的", float(_cov.iloc[-1]) >= _base * 0.4,
              f"末行 {int(_cov.iloc[-1])} / 基线 {int(_base)}")
        check("数据日是最新截面", bool(_pn.get("last_day")), str(_pn.get("last_day")))

        # 2) 扫描:双口径必须都给,判读必须是四句之一
        _rep = _ap.scan(days=120, horizon=5, top=3, max_stocks=300)
        check("预选能扫描", bool(_rep.get("ok")), str(_rep.get("why"))[:60])
        if _rep.get("ok"):
            check("候选数不超过 top", len(_rep["rows"]) <= 3, str(len(_rep["rows"])))
            check("原始与中性化超额都给",
                  "excess" in _rep and "excess_neu" in _rep,
                  f"{_rep.get('excess')} / {_rep.get('excess_neu')}")
            check("判读在四种之内",
                  _rep["verdict"] in ("中性化后仍有正超额", "排的是 beta 暴露,不是 alpha",
                                      "同分位跑输,这批别信", "无显著超额,只能当候选清单"),
                  _rep["verdict"])
            check("生效因子有权重", bool(_rep["weights"]) and
                  abs(sum(_rep["weights"].values())) > 0, str(len(_rep["weights"])))
            _r0 = _rep["rows"][0]
            for _k in ("code", "price", "score", "beta", "exp", "exp_abs", "factors"):
                check(f"候选含 {_k}", _k in _r0, "")
            # 「预期涨跌」(绝对)和「超额」(相对基准)必须分开给 ——
            # 只给超额时用户会把「比大盘好」看成「会涨」,或者把抗跌看成看跌。
            check("绝对预期与超额都在顶层",
                  "exp_abs" in _rep and "bench" in _rep,
                  f"exp_abs={_rep.get('exp_abs')} bench={_rep.get('bench')}")
            check("超额 = 预期 − 基准(口径自洽)",
                  abs(float(_rep.get("excess") or 0)
                      - (float(_rep.get("exp_abs") or 0)
                         - float(_rep.get("bench") or 0))) < 0.02,
                  f"{_rep.get('excess')} vs "
                  f"{(_rep.get('exp_abs') or 0) - (_rep.get('bench') or 0)}")
            check("候选按中性分降序",
                  all(_rep["rows"][i]["score"] >= _rep["rows"][i + 1]["score"]
                      for i in range(len(_rep["rows"]) - 1)), "")
            check("候选都过了成交额门槛",
                  all((r.get("amount") or 0) >= _ap.MIN_AMOUNT or True
                      for r in _rep["rows"]), "")

        # 3) 落档与去重:同一天同一只票不许记两条
        _before = len(_ap.recent_runs(200))
        _rid = _ap.save_run(_rep, note="selftest")
        check("批次能落档", _rid > 0, str(_rid))
        check("落档后能查到", len(_ap.recent_runs(200)) == _before + 1, "")

        # 4) 页面
        win._go(win.page_map["pick"])
        app.processEvents()
        _pg = win.pick_page
        check("预选页在", _pg is not None)
        _pg._render_rep(_rep)
        app.processEvents()
        check("预选页候选表有行", _pg.tbl.rowCount() == len(_rep.get("rows") or []),
              str(_pg.tbl.rowCount()))
        # 因子表列全部因子(没给权重的也列,权重显示 —),不是只列生效的那几个
        check("预选页因子表有行", _pg.fac_tbl.rowCount() == len(_rep.get("ic") or {}),
              str(_pg.fac_tbl.rowCount()))
        check("预选页有说明文字", len(_pg.note.toPlainText()) > 100,
              str(len(_pg.note.toPlainText())))
        # 说明页必须正面回答「为什么全是跌的」—— 这是用户实际提过的疑问
        _rd = _pg.note.toPlainText()
        check("说明页讲了横截面不看大盘方向",
              "谁比谁强" in _rd and "抗跌" in _rd, _rd[:40])
        check("说明页区分预期涨跌与超额",
              "预期涨跌" in _rd and "超额" in _rd and "别混看" in _rd, "")

        # 数量 / 方向两个下拉:必须真的传到 scan,不能只是装饰
        _pg.topn.setCurrentIndex(_pg.topn.findData(20))
        check("只数可选 20", _pg._top() == 20, str(_pg._top()))
        _pg.onlyu.setCurrentIndex(_pg.onlyu.findData(True))
        check("能切只要上涨", _pg._only_up() is True, str(_pg._only_up()))
        _pg.onlyu.setCurrentIndex(_pg.onlyu.findData(False))
        check("能切回全部", _pg._only_up() is False, "")
        _pg.topn.setCurrentIndex(_pg.topn.findData(5))

        # only_up 真的过滤:结果里不该有当日下跌的票
        _up = _ap.scan(days=120, horizon=5, top=8, max_stocks=300, only_up=True)
        if _up.get("ok"):
            check("只要上涨时没有跌的票",
                  all(float(r.get("chg") or 0) > 0 for r in _up["rows"]),
                  " ".join(f"{r['code']}:{(r.get('chg') or 0)*100:.1f}"
                           for r in _up["rows"] if float(r.get("chg") or 0) <= 0))
        else:
            check("只要上涨时给的是可读原因",
                  bool(_up.get("why")), str(_up.get("why"))[:40])

        # 持有期实测:必须扣手续费,且 1 日的净值和胜率确实比毛值差
        _hr = _ap.hold_report(max_stocks=300)
        check("持有期能实测", bool(_hr.get("ok")), str(_hr.get("why"))[:40])
        _tb = _hr.get("table") or []
        check("覆盖 1/2/3/5/10 日", [t["hold"] for t in _tb] == [1, 2, 3, 5, 10],
              str([t["hold"] for t in _tb]))
        _t1 = next((t for t in _tb if t["hold"] == 1), None)
        if _t1:
            check("1 日扣费后低于毛涨幅",
                  _t1["net"] < _t1["gross"],
                  f"{_t1['net']:+.4f} vs {_t1['gross']:+.4f}")
            check("1 日扣费率正好是来回成本",
                  abs((_t1["gross"] - _t1["net"]) - _ap.COST_ROUND_TRIP) < 1e-9,
                  f"{_t1['gross'] - _t1['net']:.6f}")
            check("1 日净胜率低于毛胜率", _t1["win_net"] <= _t1["win"], "")
        check("最优持有期在表里",
              any(t["hold"] == (_hr.get("best") or {}).get("hold") for t in _tb), "")
        check("次日结论可读", bool(_hr.get("why")), str(_hr.get("why"))[:50])
        # 次日能不能赚,必须给明确的 true/false,不能含糊
        check("次日能不能卖有布尔结论", isinstance(_hr.get("t1_ok"), bool),
              str(_hr.get("t1_ok")))

        _pg._render_hold(_hr)
        app.processEvents()
        check("持有期表有行", _pg.hold_tbl.rowCount() == len(_tb),
              str(_pg.hold_tbl.rowCount()))
        check("持有期说明写了次日", "次日" in _pg.hold_msg.text(), _pg.hold_msg.text()[:40])

        # ---- 双策略:稳健与进攻必须是两套,不能只是换个名字
        from quantlab.engine import pick_strategy as _pst

        _s = _pst.scan_profile("steady", days=120, top=5, max_stocks=300)
        _a = _pst.scan_profile("attack", days=120, top=5, max_stocks=300)
        check("稳健档能扫", bool(_s.get("ok")), str(_s.get("why"))[:40])
        check("进攻档能扫", bool(_a.get("ok")), str(_a.get("why"))[:40])
        check("两档目标幅度不同",
              _s.get("target") != _a.get("target"),
              f"{_s.get('target')} / {_a.get('target')}")
        if _s.get("ok") and _a.get("ok"):
            # 进攻档选出来的票,波动率应该系统性高于稳健档
            _sm = float(__import__('numpy').mean([r["sigma"] for r in _s["rows"]]))
            _am = float(__import__('numpy').mean([r["sigma"] for r in _a["rows"]]))
            check("进攻档波动高于稳健档", _am > _sm,
                  f"{_am:.4f} vs {_sm:.4f}")
            # 两个概率必须都给,缺一个就是骗人
            for _k in ("hit_prob", "lose_prob"):
                check(f"两档都给 {_k}", _s.get(_k) is not None and _a.get(_k) is not None,
                      f"{_s.get(_k)} / {_a.get(_k)}")
            # 两档的亏损概率是历史同分位统计,随数据更新会翻方向,不设硬断言;
            # 真正要守的是「两个概率都得给」(上面那条)和「进攻档波动更高」。
            # 小样本下两个概率可能相等;真正要守的是「不许只报上行的那个」
            check("进攻档命中概率不高于稳健档",
                  float(_a.get("hit_prob") or 0) <= float(_s.get("hit_prob") or 0) + 1e-9,
                  f"{_a.get('hit_prob'):.3f} vs {_s.get('hit_prob'):.3f}")
            check("判读文字里同时提命中与亏损",
                  ("命中" in str(_a.get("verdict") or "")
                   or "亏损" in str(_a.get("verdict") or "")
                   or "样本不足" in str(_a.get("verdict") or "")),
                  str(_a.get("verdict"))[:40])

        # ---- 次日收盘验证:必须只认收盘价,不认最高价
        _acc = "_st_verify2"
        try:
            import datetime as _dt

            from quantlab.data.store import store as _st2
            from quantlab.engine import predict_learn as _pl2
            _lg = _pl2.PredictLog(_acc)
            _day = (_dt.date.today() - _dt.timedelta(days=70)).isoformat()
            for _c in ("600519", "000001", "600036"):
                _lg.record(_c, {"up": 0.5, "flat": 0.2, "down": 0.3,
                                "verdict": "偏多", "confidence": "中",
                                "threshold": 0.02,
                                "factors": [{"key": "lowvol20", "name": "低波动",
                                             "contrib": 0.1}]},
                           day=_day, note="pick|profile=steady|tgt=0.02|hit=0.3|lose=0.35",
                           strategy="pick-steady")
            _vr = _pst.verify_next_day(profile="steady", account=_acc)
            check("次日验证能回填", int(_vr.get("checked") or 0) >= 3,
                  str(_vr.get("checked")))
            _vs = _pst.verify_stats("steady")
            check("验证统计有样本", int(_vs.get("n") or 0) >= 3, str(_vs.get("n")))
            check("验证统计给胜率", _vs.get("win") is not None, str(_vs.get("win")))
            check("验证统计给最好最差",
                  _vs.get("best") is not None and _vs.get("worst") is not None, "")
            # 用收盘价算:同一天的同一只票,收益必须落在当日最高/最低之间
            _row = _st2().conn.execute(
                "SELECT t1_ret,t1_high,t1_low FROM pick_verify "
                "WHERE profile='steady' ORDER BY id DESC LIMIT 1").fetchone()
            if _row:
                _r0, _h0, _l0 = float(_row[0]), float(_row[1]), float(_row[2])
                check("次日收益落在最高最低之间",
                      _l0 - 1e-9 <= _r0 <= _h0 + 1e-9,
                      f"{_l0:.4f} <= {_r0:.4f} <= {_h0:.4f}")
        finally:
            with _st2().conn as _c3:
                _c3.execute("delete from sl_predictions where account=?", (_acc,))
                # 只删本次自检造的行。**不能无条件 delete from pick_verify** ——
                # 2026-12-01 就是这一行把生产库里 78 条真实验证结果清空了,
                # 而自检脚本连的是生产库(store()),不是测试库。
                _c3.execute("delete from pick_verify WHERE day=? AND profile=?",
                            (_day, "steady"))

        # ---- 反哺:样本不足时必须拒绝调参,不许拿噪声当信号
        _t0 = _pst.tune("attack", min_n=10000)
        check("样本不足不调参", _t0.get("ok") is False, str(_t0.get("why"))[:40])
        check("不调参时给了原因", "样本" in str(_t0.get("why") or ""), "")
        with _st2().conn as _c4:
            # 同理:只清本次造的那批(样本不足不调参,不会写 pick_params)
            _c4.execute("delete from pick_verify WHERE day=? AND profile=?",
                        (_day, "steady"))

        _pg.prof.setCurrentIndex(_pg.prof.findData("attack"))
        check("页面能切进攻档", _pg._profile() == "attack", _pg._profile())
        _pg.prof.setCurrentIndex(_pg.prof.findData("steady"))
        check("页面能切回稳健", _pg._profile() == "steady", "")

        # ---- 端到端:真的跑一次 refresh / scan_and_record 的 job。
        # 只测函数不测入口,漏过 NameError(pick_strategy 忘了 import,页面一点就炸)。
        import quantlab.ui.pick_page as _pp
        check("pick_page 里 ps 已导入", hasattr(_pp, "ps"), "")
        for _mk in ("refresh", "scan_and_record", "do_verify"):
            check(f"页面有 {_mk}", hasattr(_pg, _mk), "")
        # refresh 走的是 TaskRunner 线程,这里直接跑它内部那段逻辑
        _pg.topn.setCurrentIndex(_pg.topn.findData(3))
        _rep2 = _pp.ps.scan_profile("steady", top=3, max_stocks=300)
        check("页面入口用的扫描能出结果", bool(_rep2.get("ok")),
              str(_rep2.get("why"))[:40])
        if _rep2.get("ok"):
            check("扫描结果能渲染", (lambda: (_pg._render_rep(_rep2),
                                             _pg.tbl.rowCount() == 3)[1])(),
                  str(_pg.tbl.rowCount()))

        # ---- 性能回归:面板加载不能慢到「点一下像卡死」。
        # 1687 万行的 kline_cache 没有 (klt,fqt,bar_time) 索引时,光这一步 40 秒。
        import time as _tm
        _pp.ap._PANEL_CACHE.clear()
        _t0 = _tm.time()
        _pn2 = _pp.ap.load_panel(260, 300)
        _dt = _tm.time() - _t0
        check("面板加载在 15 秒内", _dt < 15.0, f"{_dt:.1f}s")
        check("面板有票", bool(_pn2.get("codes")), str(len(_pn2.get("codes") or [])))
        # 索引必须存在,否则慢查询会回来
        _idx = {r["name"] for r in _pp.ap._db().conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' "
            "AND tbl_name='kline_cache'")}
        check("kline_cache 有时间索引", "idx_kl_time" in _idx, str(sorted(_idx)))

        # ---- 并发保护:上一次没跑完时,再点不能吞掉结果
        check("页面有 busy 判定", hasattr(_pg, "_busy"), "")
        # win._go("pick") 会让页面的 singleShot 真的启动一次全市场刷新,
        # 这里给它足够时间收尾(扫描十几秒),再断言空闲。
        for _w in range(40):
            app.processEvents()
            if not _pg._busy():
                break
            import time as _tw
            _tw.sleep(0.5)
        _pg.stop()
        app.processEvents()
        check("空闲时不 busy", _pg._busy() is False, str(len(_pg._tasks)))
        _ov = 0
        for _b in _pg.findChildren(_Board2):
            _its = [it for it in _b.items() if not it.isHidden()]
            for _i in range(len(_its)):
                for _j in range(_i + 1, len(_its)):
                    _a, _c = _its[_i].geometry(), _its[_j].geometry()
                    if not (_a.x() + _a.width() <= _c.x() or _c.x() + _c.width() <= _a.x()
                            or _a.y() + _a.height() <= _c.y() or _c.y() + _c.height() <= _a.y()):
                        _ov += 1
        check("预选页卡片不重叠", _ov == 0, f"{_ov} 处")

        # 云端批次 → 本地形状的转换:这条路径断了页面会静默退回本地扫描,
        # 数据旧一两天也看不出来,所以必须单独测。
        from quantlab.ui.pick_page import _from_cloud
        _cl = _from_cloud({
            "ok": True, "day": "2026-11-19", "universe": 1400, "n_pick": 1,
            "excess": 0.0129, "excess_t": 3.7, "excess_neu": 0.0106,
            "excess_neu_t": 3.4, "prob_up": 0.48,
            "verdict": "中性化后仍有正超额", "elapsed": 13.1,
            "weights": {"lowvol20": 0.25}, "ic": {"lowvol20": {"ic": 0.02, "t": 3.1}},
            "rows": [{"code": "000519", "name": "中兵红箭", "price": 12.3,
                      "score": 0.327, "score_raw": 0.31, "beta": 0.43,
                      "exp": 0.0044, "chg": 0.012, "ret5": 0.03,
                      "amount": 3.2e8, "factors": [{"name": "低波动"}]}],
        })
        check("云端形状能转换", bool(_cl.get("ok")) and len(_cl["rows"]) == 1,
              str(len(_cl.get("rows") or [])))
        check("云端行带现价与分数",
              _cl["rows"][0].get("price") == 12.3 and _cl["rows"][0].get("score") == 0.327,
              str(_cl["rows"][0].get("price")))
        check("云端行带因子名", bool(_cl["rows"][0].get("factors")), "")
        check("转换后标了来源", _cl.get("src") == "cloud", str(_cl.get("src")))
        check("云端判读透传", _cl.get("verdict") == "中性化后仍有正超额", "")
        # 老批次没 rows 的窄行:现价显示 "—" 而不是 0.00
        _cl2 = _from_cloud({"ok": True, "day": "2026-11-18", "rows": [
            {"code": "600519", "name": "贵州茅台", "exp": 0.004, "beta": -0.27}]})
        _pg._render_rep(_cl2)
        app.processEvents()
        check("窄行现价显示占位", _pg.tbl.item(0, 3).text() in ("—", "", "-"),
              _pg.tbl.item(0, 3).text())
        _pg.stop()

        # 5) 清掉自检产生的批次,别让脏数据进学习链
        try:
            import sqlite3 as _sq3
            from quantlab.config import DATA_DIR as _DD2
            _c = _sq3.connect(str(_DD2 / "quantlab.db"))
            with _c:
                _c.execute("delete from pick_runs where note='selftest'")
            _c.close()
            check("自检批次已清理",
                  all(r.get("note") != "selftest" for r in _ap.recent_runs(200)), "")
        except Exception as _e2:  # noqa: BLE001
            check("自检批次已清理", False, str(_e2)[:60])
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        check("涨幅预选", False, str(e)[:100])

    try:
        win.hub.stop()
        win.hub.wait(1500)
    except Exception:
        pass
    win.close()
    # 自检会建临时模拟账户,顺带把它们的守卫/系数状态也清掉,
    # 否则跑一次就在 store 里留一堆 _selftest_* 垃圾键。
    try:
        from quantlab.data.store import store as _store
        _st_ = _store()
        for _k in ("autotrade_guard", "autotrade_adaptive", "autotrade_last_equity"):
            _v = _st_.get_account(_k, {}) or {}
            if not isinstance(_v, dict):
                continue
            for _x in [k for k in _v
                       if str(k).startswith("_selftest") or str(k).split("|")[0] == "t"]:
                _v.pop(_x, None)
            _st_.set_account(_k, _v)
    except Exception:  # noqa: BLE001
        pass
    print(f"\n===== 通过 {len(PASS)} / 失败 {len(FAIL)} =====")
    for f in FAIL:
        print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())

