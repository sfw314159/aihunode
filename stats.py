# -*- coding: utf-8 -*-
"""stats.py —— 绿色统计通道（v139）

原则（不可越界）：
1) 默认关闭，必须用户明确同意才开启；
2) 只统计"有多少台在用"，不统计"谁在用"——上报内容只有：
   匿名安装号前 8 位（本机随机生成、与硬件/账号/网络无关）、版本号、系统主版本、
   启动次数、累计在线小时、最近是否同步成功、活跃日期列表（用于算留存）；
   v161 起可选一个"称呼"（默认空＝完全匿名，由使用者自己决定填不填）；
3) 绝不上传：机器名、用户名、IP、MAC、微信、手机号、钱包、私钥、日志、链数据、目录结构；
4) 可随时关闭；关闭后不再发出任何请求，本地统计也只在你自己机器上；
5) 离线也能用：生成"统计回执"（一小段文本），你自己转发即可汇总，零联网。

两种通道：
- 离线回执（默认可用）：一键生成回执文本 / 存 txt，微信发给汇总人；
- 在线汇总（可选）：填一个接收地址（自建极简接口 / Cloudflare Worker），
  同意后每次启动静默 POST 一次，2 秒超时，失败不打扰。
"""
import os
import sys
import json
import time
import uuid
import urllib.request

APP_DIR = os.path.dirname(os.path.abspath(sys.argv[0] if getattr(sys, "frozen", False)
                                          else __file__))
PATH = os.path.join(APP_DIR, "guardian_stats.json")

DEFAULTS = {
    "install_id": "",
    "consent": False,          # 默认关闭，必须显式同意
    "endpoint": "",            # 可选的接收地址
    "first_seen": "",
    "launches": 0,
    "runtime_sec": 0,
    "last_seen": "",
    "last_sync_ok": False,
    "sent_ok": 0,
    "sent_fail": 0,
    # ---- v161：留存 ----
    "nick": "",                # 可选称呼；空 = 完全匿名
    "days": [],                # 活跃日期列表（YYYY-MM-DD，最多 400 条）
    "last_send_day": "",       # 每天最多上报一次
}

_MAX_DAYS = 400


def _load():
    d = {}
    try:
        with open(PATH, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:  # noqa: BLE001
        d = {}
    out = dict(DEFAULTS)
    out.update(d or {})
    if not isinstance(out.get("days"), list):
        out["days"] = []
    if not out.get("install_id"):
        out["install_id"] = uuid.uuid4().hex[:16]
        out["first_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save(out)
    return out


def _today():
    return time.strftime("%Y-%m-%d")


def _save(d):
    try:
        with open(PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def info():
    return _load()


def consent_on():
    return bool(_load().get("consent"))


def set_consent(on, endpoint=None):
    d = _load()
    d["consent"] = bool(on)
    if endpoint is not None:
        d["endpoint"] = (endpoint or "").strip()
    d["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save(d)


def tick_launch():
    d = _load()
    d["launches"] = int(d.get("launches") or 0) + 1
    d["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
    t = _today()
    days = [x for x in (d.get("days") or []) if isinstance(x, str)]
    if t not in days:
        days.append(t)
        days = sorted(days)[-_MAX_DAYS:]
        d["days"] = days
    _save(d)
    return d


def set_nick(nick):
    """可选称呼：空字符串＝完全匿名。由使用者自己决定，随时可改可清。"""
    d = _load()
    d["nick"] = (nick or "").strip()[:24]
    _save(d)
    return d.get("nick", "")


def add_runtime(seconds):
    d = _load()
    d["runtime_sec"] = int(d.get("runtime_sec") or 0) + max(0, int(seconds))
    d["last_seen"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save(d)


def mark_sync(ok):
    d = _load()
    d["last_sync_ok"] = bool(ok)
    _save(d)


def _os_tag():
    return "Windows %s" % (sys.getwindowsversion().major if hasattr(sys, "getwindowsversion")
                           else 10)


def payload(version="", synced_hours=0.0):
    """唯一会离开本机的内容。无任何可识别个人的字段（nick 由使用者自己选填）。"""
    d = _load()
    days = [x for x in (d.get("days") or []) if isinstance(x, str)]
    return {
        "id": d.get("install_id", "")[:8],      # 随机号前 8 位，仅用于去重
        "v": str(version or "")[:12],
        "os": _os_tag(),
        "launch": int(d.get("launches") or 0),
        "hours": round((int(d.get("runtime_sec") or 0) + int(synced_hours * 3600)) / 3600.0, 1),
        "synced": bool(d.get("last_sync_ok")),
        "day": _today(),
        # v161：留存要的两样 —— 首次日期 + 活跃日期列表（服务端按天去重算 D1/D7）
        "first": (days[0] if days else time.strftime("%Y-%m-%d")),
        "days": days[-90:],
        # v161：可选称呼（空串＝匿名，不上报“谁”以外的任何东西）
        "nick": (d.get("nick") or "")[:24],
    }


def send(version="", synced_hours=0.0, timeout=15.0, force=False, retry=True):
    """同意且配置了地址才发；每天最多一次（force=True 忽略当天限制）；失败静默。

    V1.66.26：超时 6s → 15s（国内到 Cloudflare 偶发要 8～12 秒），
    并且第一次失败后 60 秒自动再试一次（只重试一次，不打扰用户）。
    """
    d = _load()
    if not d.get("consent"):
        return False, "未开启统计通道（默认关闭）"
    url = (d.get("endpoint") or "").strip()
    if not url:
        return False, "未配置接收地址，用「生成回执」离线汇总即可"
    if (not force) and d.get("last_send_day") == _today():
        return False, "今天已经上报过（每天一次，用于算留存）"
    try:
        body = json.dumps(payload(version, synced_hours), ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body,
                                     headers={"Content-Type": "application/json",
                                              # Cloudflare 对默认 UA(Python-urllib) 直接回 1010，
                                              # 必须带一个明确的 UA 才能被 Worker 接收
                                              "User-Agent": "AihuNode-Guardian/%s" % (version or "161")})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(64)
        d = _load()
        d["sent_ok"] = int(d.get("sent_ok") or 0) + 1
        d["last_send_day"] = _today()
        _save(d)
        return True, "已上报一次（匿名）"
    except Exception as e:  # noqa: BLE001
        try:  # 诊断用：把失败原因写进本机日志，便于排查上报通道
            with open(os.path.join(APP_DIR, "stats_error.log"), "a", encoding="utf-8") as _f:
                _f.write("%s %s: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                                          type(e).__name__, e))
        except Exception:  # noqa: BLE001
            pass
        d = _load()
        d["sent_fail"] = int(d.get("sent_fail") or 0) + 1
        _save(d)
        if retry:
            # V1.66.26：失败后 60 秒自动再试一次（后台线程，界面不等）
            try:
                import threading

                def _again():
                    try:
                        time.sleep(60)
                        send(version, synced_hours, timeout, force=True, retry=False)
                    except Exception:  # noqa: BLE001
                        pass

                threading.Thread(target=_again, name="stats-retry", daemon=True).start()
                return False, "上报没成功（%s），60 秒后自动再试一次，不影响节点" % type(e).__name__
            except Exception:  # noqa: BLE001
                pass
        return False, "上报没成功（%s），不影响节点" % type(e).__name__


def retention():
    """本机口径的留存（自己看自己）：活跃天数、连续天数、D1 是否回来。"""
    d = _load()
    days = sorted(set(x for x in (d.get("days") or []) if isinstance(x, str)))
    if not days:
        return {"days": 0, "first": "", "last": "", "streak": 0, "back_d1": None}
    first = days[0]
    today = _today()

    def _d(s):
        try:
            return time.mktime(time.strptime(s, "%Y-%m-%d"))
        except Exception:  # noqa: BLE001
            return None

    t0 = _d(first)
    back_d1 = None
    if t0 is not None:
        want = time.strftime("%Y-%m-%d", time.localtime(t0 + 86400))
        back_d1 = want in days
    # 连续天数（以最后一天往前数）
    streak = 1
    for i in range(len(days) - 1, 0, -1):
        a, b = _d(days[i]), _d(days[i - 1])
        if a is None or b is None:
            break
        if int(round((a - b) / 86400.0)) == 1:
            streak += 1
        else:
            break
    return {"days": len(days), "first": first, "last": days[-1] if days[-1] <= today else today,
            "streak": streak, "back_d1": back_d1}


def receipt(version="", synced_hours=0.0):
    """离线回执：一段可复制/可保存的短文本。"""
    p = payload(version, synced_hours)
    try:
        import i18n
        _en = bool(i18n.is_en())
    except Exception:  # noqa: BLE001
        _en = False
    if _en:
        lines = [
            "[AihuNode · Green install receipt]",
            "Anonymous ID: %s (randomly generated on this PC; contains no personal data)" % p["id"],
            "Version: %s    OS: %s" % (p["v"], p["os"]),
            "Launches: %d    Total uptime: %.1f h" % (p["launch"], p["hours"]),
            "Last sync: %s    Date: %s" % ("OK" if p["synced"] else "unconfirmed", p["day"]),
            "",
            "Note: this receipt is only used to count installs; you may edit and send it. "
            "It contains no machine name, IP, account, key or chain data.",
        ]
        return "\n".join(lines)
    lines = [
        "【AihuNode · 绿色统计回执】",
        "匿名编号：%s（本机随机生成，不含任何个人信息）" % p["id"],
        "版本：%s    系统：%s" % (p["v"], p["os"]),
        "启动次数：%d    累计在线：%.1f 小时" % (p["launch"], p["hours"]),
        "最近同步：%s    日期：%s" % ("正常" if p["synced"] else "未确认", p["day"]),
        "",
        "说明：本回执仅用于统计装机台数，可自行编辑后发送；不含机器名/IP/账号/密钥/链数据。",
    ]
    return "\n".join(lines)


def summary(d=None):
    d = d or _load()
    r = retention()
    return {
        "id": d.get("install_id", "")[:8],
        "consent": bool(d.get("consent")),
        "launches": int(d.get("launches") or 0),
        "hours": round(int(d.get("runtime_sec") or 0) / 3600.0, 1),
        "first": d.get("first_seen", ""),
        "last": d.get("last_seen", ""),
        "sent": int(d.get("sent_ok") or 0),
        "fail": int(d.get("sent_fail") or 0),
        "nick": (d.get("nick") or ""),
        "active_days": r["days"],
        "streak": r["streak"],
        "back_d1": r["back_d1"],
        "endpoint": (d.get("endpoint") or ""),
    }
