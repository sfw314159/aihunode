# -*- coding: utf-8 -*-
"""alerts.py —— 告警推送 + 日志巡检（V1.66.22）

补上"出事时没人知道"这块短板，两件事：

1) 推送到手机：断电、自愈结果、UPS 触发，推到企业微信/钉钉群机器人、Bark、Server酱，
   或者任意自定义 Webhook。地址由用户在「设置」里填，填了才生效。
2) 日志巡检：每 5 分钟读容器里 stellar-core 日志的最后一段，
   出现 SIGABRT / isStopping / FATAL / too many start retries 就推一条。
   —— 面板还绿着、core 已经崩了，这种情况只有扫日志能提前发现。

原则：
- 只在用户填了地址后才推送，不偷偷往外发东西；
- 同一条告警 30 分钟内不重复推（min_interval_sec 可改），避免半夜刷屏；
- 推送失败只写本地 alerts.log，不抛异常、不影响主程序。

配置：%APPDATA%\\AihuNode\\alerts.json
    {"enabled": true, "url": "", "kind": "", "min_interval_sec": 600,
     "scan_sec": 300, "log_scan": true}

对外接口：
    alerts.load() / alerts.save(cfg)
    alerts.send(title, body, key="")     发一条（带去重）
    alerts.test(url="")                  测试发送，返回 (ok, 说明)
    alerts.start() / alerts.stop()       启动/停止日志巡检线程
    alerts.scan_once()                   跑一轮日志巡检，返回命中列表
    alerts.status()                      给 UI 的只读字典
"""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "AihuNode")
CFG_PATH = os.path.join(APP_DIR, "alerts.json")
LOG_PATH = os.path.join(APP_DIR, "alerts.log")
DOCKER_FALLBACK = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"

DEFAULT_CFG = {
    "enabled": True,
    "url": "",
    "kind": "",            # 空 = 按地址自动判断
    "min_interval_sec": 600,
    "scan_sec": 300,
    "log_scan": True,
}

# 日志关键字 -> 人话说明
KEYWORDS = [
    ("SIGABRT", "账本写入被中断（SIGABRT）"),
    ("isStopping", "stellar-core 触发自我停止断言"),
    ("too many start retries", "启动重试次数用尽"),
    ("FATAL", "stellar-core 致命错误"),
]
FRESH_SEC = 1800          # 只看 30 分钟内产生的日志行，避免把老错误翻出来重报

_LOCK = threading.Lock()
_LAST = {}                # key -> 上次推送时间，内存里记，重启清零
_STATE = {"running": False, "last_scan": None, "last_hit": "", "last_send": "", "last_error": ""}
_THREAD = None
_STOP = threading.Event()


# ---------------------------------------------------------------- 配置
def _ensure_dir():
    try:
        os.makedirs(APP_DIR, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass


def load():
    _ensure_dir()
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f) or {})
    except Exception:  # noqa: BLE001
        pass
    return cfg


def save(cfg):
    _ensure_dir()
    data = dict(DEFAULT_CFG)
    data.update(dict(cfg or {}))
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def log(msg, level="INFO"):
    line = "%s [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), level, msg)
    _ensure_dir()
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 2 * 1024 * 1024:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass
    return line


def log_tail(n=30):
    try:
        with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except Exception:  # noqa: BLE001
        return ""


def detect_kind(url):
    """按地址判断是哪家的推送通道，用户不用自己选。"""
    u = (url or "").lower()
    if "qyapi.weixin.qq.com" in u or "oapi.dingtalk.com" in u:
        return "group"          # 企业微信 / 钉钉 群机器人
    if "api.day.app" in u or "bark" in u:
        return "bark"
    if "sctapi.ftqq.com" in u or "sc.ftqq.com" in u or "pushplus" in u:
        return "serverchan"
    return "generic"


def _post(url, body, headers, timeout=10):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, (r.read(3000) or b"").decode("utf-8", "replace")


def _send_raw(url, title, body, timeout=10):
    """真正发出去。返回 (ok, 说明)。不抛异常。"""
    kind = detect_kind(url)
    text = "【AihuNode 爱护节点】%s\n%s" % (title, body)
    try:
        if kind in ("group", "generic"):
            payload = json.dumps({"msgtype": "text", "text": {"content": text},
                                  "title": title, "body": body},
                                 ensure_ascii=False)
            st, out = _post(url, payload.encode("utf-8"),
                            {"Content-Type": "application/json; charset=utf-8"}, timeout)
        elif kind == "bark":
            payload = json.dumps({"title": "AihuNode · " + title, "body": body,
                                  "group": "AihuNode"}, ensure_ascii=False)
            st, out = _post(url, payload.encode("utf-8"),
                            {"Content-Type": "application/json; charset=utf-8"}, timeout)
        elif kind == "serverchan":
            payload = urllib.parse.urlencode({"title": "AihuNode · " + title,
                                              "desp": body}).encode("utf-8")
            st, out = _post(url, payload, {"Content-Type": "application/x-www-form-urlencoded"}, timeout)
        else:
            payload = json.dumps({"title": title, "body": body}, ensure_ascii=False).encode("utf-8")
            st, out = _post(url, payload, {"Content-Type": "application/json"}, timeout)
        snippet = (out or "").strip().splitlines()[0][:120] if out else ""
        ok = 200 <= int(st) < 300
        return ok, ("HTTP %s %s" % (st, snippet)).strip()
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:160]


# ---------------------------------------------------------------- 发送
def send(title, body, key="", force=False, url=""):
    """推一条告警。key 相同的在 min_interval_sec 内只推一次。"""
    cfg = load()
    target = (url or cfg.get("url") or "").strip()
    if not target:
        return False
    if not force and not cfg.get("enabled", True):
        return False
    gap = max(30, int(cfg.get("min_interval_sec", 600) or 600))
    k = key or title
    now = time.time()
    with _LOCK:
        last = _LAST.get(k, 0)
        if not force and (now - last) < gap:
            return False
        _LAST[k] = now
    ok, why = _send_raw(target, title, body)
    log(("推送成功：%s（%s）" % (title, why)) if ok else ("推送失败：%s（%s）" % (title, why)),
        "INFO" if ok else "WARN")
    with _LOCK:
        if ok:
            _STATE["last_send"] = time.strftime("%Y-%m-%d %H:%M:%S")
        else:
            _STATE["last_error"] = why
    return ok


def test(url="", force=True):
    cfg = load()
    target = (url or cfg.get("url") or "").strip()
    if not target:
        return False, "还没有填告警地址"
    ok, why = _send_raw(target, "测试告警",
                        "这是一条测试消息：收到说明推送通道是通的。\n"
                        "时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    log("测试推送：%s（%s）" % ("成功" if ok else "失败", why), "INFO" if ok else "WARN")
    return ok, why


# ---------------------------------------------------------------- 日志巡检
def _docker_exe():
    exe = shutil.which("docker")
    if exe:
        return exe
    if os.path.exists(DOCKER_FALLBACK):
        return DOCKER_FALLBACK
    return ""


def _container():
    """容器名：优先 powerguard 的配置，其次 settings.json，最后兜底 testnet2。"""
    try:
        import powerguard
        c = powerguard.load_cfg().get("containers") or []
        if c:
            return str(c[0])
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(os.path.join(APP_DIR, "settings.json"), "r", encoding="utf-8") as f:
            name = (json.load(f) or {}).get("node_container") or ""
        if name:
            return str(name)
    except Exception:  # noqa: BLE001
        pass
    return "testnet2"


def _run(args, timeout=30):
    try:
        si = None
        flags = 0
        if os.name == "nt":
            flags = 0x08000000
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        p = subprocess.run(args, capture_output=True, timeout=timeout,
                           startupinfo=si, creationflags=flags)
        out = (p.stdout or b"") + (p.stderr or b"")
        return p.returncode, out.decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})")

# V1.66.26：Core / supervisor 重启纳入巡检 —— 只看日志会漏掉「容器自己重启过」
_RESTART = {"count": None, "started": "", "status": ""}


def check_restart():
    """V1.66.26：盯容器的 RestartCount / StartedAt / Status。

    返回 (key, 说明, 明细) 或 None。第一次采样只记基线，不报警。
    """
    exe = _docker_exe()
    if not exe:
        return None
    cname = _container()
    rc, out = _run([exe, "inspect", "-f",
                    "{{.RestartCount}}|{{.State.StartedAt}}|{{.State.Status}}", cname], 25)
    if rc != 0 or not (out or "").strip():
        return None
    parts = (out or "").strip().split("|")
    if len(parts) < 3:
        return None
    try:
        count = int(parts[0].strip() or 0)
    except Exception:  # noqa: BLE001
        count = 0
    started = parts[1].strip()[:19].replace("T", " ")
    status = parts[2].strip().lower()
    old = dict(_RESTART)
    _RESTART.update({"count": count, "started": started, "status": status})
    if old["count"] is None:
        return None                      # 首次采样：只建基线
    if count > int(old["count"] or 0):
        return ("core-restart",
                "Core 容器自己重启了（累计第 %d 次）" % count,
                "容器 %s\n重启计数 %s → %d\n本次启动时间：%s"
                % (cname, old["count"], count, started or "未知"))
    if old["status"] == "running" and status != "running":
        return ("core-down", "Core 容器不在运行了（%s）" % (status or "unknown"),
                "容器 %s\n状态 %s → %s" % (cname, old["status"], status))
    return None


def _line_age_sec(line, now_epoch):
    """日志行里的 UTC 时间戳 -> 距今秒数；解析不出来返回 None。"""
    m = _TS_RE.match(line.strip())
    if not m:
        return None
    try:
        from datetime import datetime, timezone
        dt = datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return now_epoch - dt.timestamp()
    except Exception:  # noqa: BLE001
        return None


def scan_once():
    """读一遍容器日志，返回命中的 [(关键字, 说明, 样本行)]。"""
    if not load().get("log_scan", True):
        return []
    exe = _docker_exe()
    if not exe:
        return []
    cname = _container()
    cmd = ("tail -c 400000 /tmp/stellar-core.log 2>/dev/null "
           "| tr -cd '[:print:]\\n' | tail -n 300")
    rc, out = _run([exe, "exec", cname, "sh", "-c", cmd], 30)
    now = time.time()
    hits = []
    if rc != 0 or not out:
        with _LOCK:
            _STATE["last_scan"] = time.strftime("%Y-%m-%d %H:%M:%S")
            _STATE["last_error"] = (out or "").strip()[:120]
        return []
    lines = out.splitlines()
    # 有些行（supervisor 的 stderr 断言行）自带时间戳，有些没有；
    # 没时间戳的按"上一条有时间戳的行"算年龄，既不会把老错误翻出来，也不会漏掉断言行。
    ages = []
    cur = None
    for ln in lines:
        age = _line_age_sec(ln, now)
        if age is not None:
            cur = age
        ages.append(cur)
    for kw, desc in KEYWORDS:
        sample = []
        fresh = False
        for ln, age in zip(lines, ages):
            if kw not in ln:
                continue
            if age is not None and 0 <= age <= FRESH_SEC:
                fresh = True
                sample.append(ln.strip()[:160])
        if fresh:
            hits.append((kw, desc, sample[-1] if sample else ""))
    with _LOCK:
        _STATE["last_scan"] = time.strftime("%Y-%m-%d %H:%M:%S")
        if hits:
            _STATE["last_hit"] = hits[0][1]
    return hits


def _loop():
    cfg = load()
    beat = max(60, int(cfg.get("scan_sec", 300) or 300))
    while not _STOP.is_set():
        try:
            hits = scan_once()
            if hits:
                body = []
                for kw, desc, sample in hits[:4]:
                    body.append("· %s" % desc)
                    if sample:
                        body.append("  %s" % sample)
                body.append("时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
                body.append("提示：面板可能还是绿的，先在「AI 诊断」跑一次，再看 Core 状态。")
                send("节点日志出现致命错误", "\n".join(body), key="log:" + hits[0][0])
        except Exception as e:  # noqa: BLE001
            log("巡检异常：%s" % e, "WARN")
        try:
            # V1.66.26：Core / supervisor 重启单独一条告警，不跟日志关键词混在一起
            r = check_restart()
            if r:
                _kw, _desc, _detail = r
                send("Core 容器重启", "%s\n\n%s\n时间：%s"
                     % (_desc, _detail, time.strftime("%Y-%m-%d %H:%M:%S")), key=_kw)
        except Exception as e:  # noqa: BLE001
            log("重启巡检异常：%s" % e, "WARN")
        _STOP.wait(beat)


def start():
    global _THREAD
    cfg = load()
    if not cfg.get("enabled", True):
        log("告警模块被配置为停用，不启动")
        return False
    if _THREAD is not None and _THREAD.is_alive():
        return True
    _STOP.clear()
    _THREAD = threading.Thread(target=_loop, name="alerts", daemon=True)
    _THREAD.start()
    with _LOCK:
        _STATE["running"] = True
    log("日志巡检已启动（每 %d 秒）" % int(cfg.get("scan_sec", 300) or 300))
    return True


def stop():
    _STOP.set()
    with _LOCK:
        _STATE["running"] = False


def status():
    with _LOCK:
        s = dict(_STATE)
    s["cfg"] = load()
    s["log"] = log_tail(20)
    s["has_url"] = bool((s["cfg"].get("url") or "").strip())
    return s


if __name__ == "__main__":
    # 命令行自检：python alerts.py test <url>
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        print(test(sys.argv[2] if len(sys.argv) > 2 else ""))
    else:
        print("配置：", CFG_PATH, load())
        print("容器：", _container())
        for kw, desc, sample in scan_once():
            print("命中：", kw, desc, sample)
