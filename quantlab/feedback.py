# -*- coding: utf-8 -*-
"""数据回流(公开版客户端,可选)。

三条硬线:
  1. **默认关闭**。关闭时 `push()` 直接返回 False,不落盘、不发包 —— 没有
     「先偷偷记下来、以后再传」这种设计。
  2. **只发白名单字段**。金额一律转成比例;账户号、API key、余额、地址在
     `push()` 入口就被丢掉,不靠调用方自觉。
  3. **失败不丢**。开启后先写本地 spool.jsonl,上传成功才删;断网/服务端挂掉
     就攒着,上限 5000 条,超了丢最旧的。

两个方向:
  * 上传 —— `push()` 记样本,后台线程 `flush()` 发出去
  * 下载 —— `priors()` 拉群体先验(缓存 6 小时),`shrink_params()` 把本地参数
    按样本量往群体均值拉。只上传不下载等于白开回流。

开关在设置页;首次打开会弹窗说明「发什么、不发什么」。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time

from .config import USER_DIR, cfg

FEEDBACK_DIR = USER_DIR / "feedback"
SPOOL = FEEDBACK_DIR / "spool.jsonl"
MAX_SPOOL = 5000
MAX_BATCH = 200
SEND_TIMEOUT = 15

PRIVACY_STRIP = ("key", "secret", "token", "passwd", "password", "account_no",
                 "api_key", "apikey", "private", "mnemonic", "address",
                 "balance", "cash", "equity", "broker", "phone", "email",
                 "id_card", "身份证", "手机", "账户", "余额", "密码")

_LOCK = threading.Lock()
_STOP = threading.Event()
_WAKE = threading.Event()          # 有新样本时叫醒发送线程
_THREAD: threading.Thread | None = None


def _conf() -> dict:
    c = cfg().get("feedback") or {}
    return {"enabled": bool(c.get("enabled")),
            "interval": max(60.0, float(c.get("interval") or 1800))}


def enabled() -> bool:
    if not _conf()["enabled"]:
        return False
    try:
        from . import cloud
        return cloud.enabled()
    except Exception:  # noqa: BLE001
        return False


def _ensure_dir() -> None:
    FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)


def _safe(obj):
    """递归剔除敏感键;只处理 dict/list/标量,怪类型返回 None 让上层丢。"""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(s in kl for s in PRIVACY_STRIP):
                continue
            sv = _safe(v)
            if sv is not None:
                out[str(k)] = sv
        return out
    if isinstance(obj, list):
        return [x for x in (_safe(v) for v in obj[:200]) if x is not None]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        if isinstance(obj, str) and len(obj) > 500:
            return obj[:500]
        return obj
    return None


def _event_id(*parts) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _version() -> str:
    try:
        from .version import __version__
        return str(__version__)[:32]
    except Exception:  # noqa: BLE001
        return ""


def push(kind: str, market: str, payload: dict, *, event_id: str = "",
         ref: str = "", strategy: str = "", ts: float | None = None) -> bool:
    """记一条训练样本。关闭时什么都不做(不落盘)。"""
    if not enabled():
        return False
    try:
        clean = _safe(payload or {})
        ev = {
            "kind": str(kind)[:32],
            "market": "a",
            "event_id": event_id or _event_id(kind, market, strategy, ts, clean),
            "ref": str(ref or "")[:64],
            "strategy": str(strategy or "")[:64],
            "version": _version(),
            "channel": "public",
            "ts": float(ts or time.time()),
            "payload": clean,
        }
        _ensure_dir()
        line = json.dumps(ev, ensure_ascii=False, separators=(",", ":"))
        with _LOCK:
            with open(SPOOL, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            _trim_spool()
        # 有新样本就叫醒后台线程,别让它干等到下一个 interval
        _WAKE.set()
        return True
    except Exception:  # noqa: BLE001
        return False


def _trim_spool() -> None:
    """调用方已持锁。超过上限丢最旧的一半。"""
    try:
        if not SPOOL.exists() or SPOOL.stat().st_size < 4_000_000:
            return
        lines = SPOOL.read_text(encoding="utf-8").splitlines()
        if len(lines) > MAX_SPOOL:
            SPOOL.write_text("\n".join(lines[-MAX_SPOOL // 2:]) + "\n",
                             encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _count() -> int:
    try:
        return sum(1 for _ in open(SPOOL, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return 0


def flush(force: bool = False, timeout: float = SEND_TIMEOUT) -> dict:
    """把 spool 里的一批发出去。返回 {sent, rejected, left, error?}。"""
    res: dict = {"sent": 0, "rejected": 0, "left": _count()}
    if not enabled():
        res["error"] = "数据回流未开启"
        return res
    try:
        _ensure_dir()
        if not SPOOL.exists():
            return res
        with _LOCK:
            lines = SPOOL.read_text(encoding="utf-8").splitlines()
            batch = lines[:MAX_BATCH]
            if not batch:
                return res
            events = []
            for line in batch:
                try:
                    events.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
            keep = lines[len(batch):]
            from . import cloud
            r = cloud.feedback_push(events, timeout=timeout)
            if r.get("ok"):
                # 服务端会分别回 accepted / duplicated / rejected。
                # 以前只看 accepted,被拒的那批被算进「已发送」直接删掉 ——
                # 数据悄悄丢了,界面上还显示「已上传 N 条」(2026-11-29 实测:
                # 一条 ts 超范围的样本就是被这样吃掉的)。
                acc = int(r.get("accepted") or 0) + int(r.get("duplicated") or 0)
                rej = int(r.get("rejected") or 0)
                drop = acc + rej
                if drop <= 0:          # 老服务端不回计数,按整批处理
                    acc, drop = len(batch), len(batch)
                SPOOL.write_text("\n".join(keep[drop - len(batch):]) +
                                 ("\n" if keep else ""), encoding="utf-8")
                res["sent"] = acc
                res["rejected"] = rej
                if rej:
                    errs = r.get("errors") or []
                    # 被拒是永久性的,不设 error:别让后台线程拿它做退避重试
                    res["note"] = (f"服务端拒收 {rej} 条"
                                   + (f":{str(errs[0])[:80]}" if errs else ""))
            else:
                res["error"] = str(r.get("error") or "服务端拒收")
        res["left"] = _count()
    except Exception as e:  # noqa: BLE001
        res["error"] = str(e)[:120]
    return res


def _loop() -> None:
    """后台发送:有样本就发,没样本按 interval 轮询。

    以前是死等 interval(默认 30 分钟)才看一次,而且开关快开快关会把线程
    卡死。现在 push() 会叫醒这里,攒 30 秒合批发一次。
    """
    _STOP.wait(15)                 # 启动后先让界面起来
    backoff = 0.0
    next_due = time.time()         # 队列里可能已经有上次没发完的
    while not _STOP.is_set():
        now = time.time()
        if now >= next_due:
            r = flush()
            if r.get("error"):
                backoff = min(max(backoff * 2, 120.0), 1800.0) if backoff else 120.0
                next_due = now + backoff
            else:
                backoff = 0.0
                next_due = now + _conf()["interval"]
            continue
        # 等下一次到期;期间被 push 叫醒就把发送提前到 30 秒后(合批)
        timeout = max(0.5, min(next_due - now, 30.0))
        if _WAKE.wait(timeout):
            _WAKE.clear()
            next_due = min(next_due, time.time() + 30.0)


def start() -> None:
    """幂等启动后台发送线程;未开启或没配服务端时什么都不做。"""
    global _THREAD
    if not enabled():
        return
    if _THREAD and _THREAD.is_alive():
        # 线程还活着(可能刚被 stop 过):清掉停止位再叫醒它,
        # 别再起第二个 —— 以前这里直接 return,stop 后立刻 start 会
        # 留下一个 _STOP 已置位、永远不干活的僵尸线程。
        _STOP.clear()
        _WAKE.set()
        return
    _STOP.clear()
    _WAKE.clear()
    _THREAD = threading.Thread(target=_loop, name="feedback", daemon=True)
    _THREAD.start()


def stop() -> None:
    _STOP.set()
    _WAKE.set()                    # 别让它卡在等待里


def state() -> dict:
    alive = bool(_THREAD and _THREAD.is_alive())
    try:
        from . import cloud
        cloud_ok = cloud.enabled()
    except Exception:  # noqa: BLE001
        cloud_ok = False
    return {"enabled": enabled(), "queued": _count(),
            "worker": alive, "cloud": cloud_ok,
            "switch": bool(_conf()["enabled"]),
            "interval": int(_conf()["interval"])}


# ---------------------------------------------------------------- 群体先验
# 回流不是只上传。上传的是「我跑了什么」,拿回来的是「别人跑出来什么」,
# 后者才叫回流。2026-11-29 之前这一段在公开版里整段缺失:
# selflearn._prior_shrink() 调 feedback.shrink_params(),AttributeError 被
# try/except 吞掉 → 群体先验永远不生效,学习页永远「样本不足」。
PRIOR_TTL = 6 * 3600          # 先验缓存 6 小时
PRIOR_STRENGTH = 30.0         # 本地样本相当于多少条「虚拟群体样本」

# 和服务端分桶的中心值一一对应;服务端改了桶边界这里要跟着改
BUCKET_CENTERS = {
    "per_position_pct": (0.04, 0.11, 0.20),
    "stop_loss": (0.025, 0.055, 0.09),
}

# 策略名进文件名前要消毒:Windows 上 ':' 是 NTFS 备用数据流分隔符,
# 'rule:xxx' 会写出一个 0 字节的隐形文件,glob 都看不见。
_UNSAFE_FN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# 拉先验失败后的冷却。公开版随包的 key 只有上传权限,服务端会回
# 403「这个 key 只能上传回流样本」—— 不冷却的话每次调参都去撞一次接口。
_PRIOR_FAIL = {"at": 0.0, "ttl": 0.0}
PRIOR_FAIL_TTL = 3600


def _priors_cache(market: str, strategy: str = ""):
    name = _UNSAFE_FN.sub("_", str(strategy or "all")).strip(". ")
    return FEEDBACK_DIR / f"priors-{market}-{name or 'all'}.json"


def priors(market: str = "a", strategy: str = "",
           max_age: float = PRIOR_TTL) -> dict:
    """群体先验,带本地缓存。拿不到返回 {},调用方自己退回本地。

    公开版随包的 key 是「只上传」的,读先验会 403。这不是故障,是服务端
    的权限设计 —— 所以失败后安静冷却一小时,别反复打接口。
    """
    try:
        now = time.time()
        if now - float(_PRIOR_FAIL.get("at") or 0) < float(_PRIOR_FAIL.get("ttl") or 0):
            return {}
        market = "a"                      # 公开版只有 A 股
        _ensure_dir()
        cache = _priors_cache(market, strategy)
        if cache.exists() and time.time() - cache.stat().st_mtime < max_age:
            try:
                return json.loads(cache.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass
        if not enabled():
            return {}
        from . import cloud
        doc = cloud.feedback_priors(market, strategy)
        if doc.get("ok"):
            cache.write_text(json.dumps(doc, ensure_ascii=False),
                             encoding="utf-8")
            _PRIOR_FAIL.update({"at": 0.0, "ttl": 0.0})
        return doc
    except Exception:  # noqa: BLE001
        _PRIOR_FAIL.update({"at": time.time(), "ttl": PRIOR_FAIL_TTL})
        return {}


def _best_centers(doc: dict, min_n: int = 20) -> dict:
    """先验文档 → {参数名: 最优桶中心值}。只认 n 够大、胜率下界最高的桶。"""
    best: dict[str, dict] = {}
    for row in doc.get("params") or []:
        if int(row.get("n") or 0) < min_n:
            continue
        key = str(row.get("name") or "")
        cur = best.get(key)
        if cur is None or float(row.get("win_lb") or 0) > float(cur.get("win_lb") or 0):
            best[key] = row
    out: dict[str, float] = {}
    for name, row in best.items():
        cs = BUCKET_CENTERS.get(name)
        if cs and 0 <= int(row.get("idx") or 0) < len(cs):
            out[name] = cs[int(row["idx"])]
    return out


def bootstrap_params(market: str = "a", strategy: str = "") -> dict:
    """冷启动:本地还没有参数版本时,用群体最优桶的中心值起步。

    只给「仓位比例 / 止损」—— 这两个服务端按桶统计过,其余参数没有可靠口径。
    """
    doc = priors(market, strategy)
    if not doc.get("sufficient"):
        return {}
    return _best_centers(doc)


def shrink_params(market: str, strategy: str, local: dict, n_local: int,
                  strength: float = PRIOR_STRENGTH) -> dict:
    """样本少时把本地估计往群体均值拉。

    权重 n_local/(n_local+strength):本地一条都没有就全用群体值,
    攒够 strength*3 条后群体权重不到 10%,基本等于自己说了算。
    只返回变化 ≥5% 的参数,免得每轮都写一版新参数。
    """
    try:
        n_local = max(0, int(n_local or 0))
        if n_local >= strength * 3:
            return {}
        doc = priors(market, strategy)
        if not doc.get("sufficient"):
            return {}
        centers = _best_centers(doc)
        if not centers:
            return {}
        w = n_local / float(n_local + max(1.0, float(strength)))
        out: dict[str, float] = {}
        for name, prior_v in centers.items():
            if name not in local:
                continue
            try:
                v = float(local[name])
            except (TypeError, ValueError):
                continue
            if v <= 0:
                continue
            new = w * v + (1.0 - w) * float(prior_v)
            if abs(new - v) / v >= 0.05:
                out[name] = round(new, 4)
        return out
    except Exception:  # noqa: BLE001
        return {}


def cached_priors(market: str = "a", strategy: str = "") -> dict:
    """只读缓存,不联网。界面展示用。"""
    try:
        cache = _priors_cache("a", strategy)
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    return {}
