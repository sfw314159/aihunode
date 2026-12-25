# -*- coding: utf-8 -*-
"""powerguard.py —— 断电守护模块（v130）

解决"断一次电、机器起来但业务全躺"以及"断电后没人发现"的问题，分四件事：

1. 异常断电识别：读系统日志里的 Kernel-Power 41 / 事件 6008，判断上次是正常关机
   还是被拔了插头（只做判断与留证，不改系统设置）
2. 上电自愈：等网络就绪 → 拉起 Windows 服务（隧道）→ 拉起 docker 容器 → 拉起程序
3. 心跳与看门狗：每 30 秒写一次 heartbeat.json，主循环卡死可被外部发现
4. UPS 保护（可选）：接了 UPS 时，市电中断超过阈值自动安全关机

注意：本模块做不到"通电后自动开机"，那是 BIOS（Restore on AC Power Loss）的事。
本模块只负责"机器一旦起来，业务自己恢复"。

对外接口：
    powerguard.start()          启动后台线程（重复调用无副作用）
    powerguard.stop()           停止
    powerguard.status()         返回给 UI 的只读字典
    powerguard.restore_now()    立刻跑一轮恢复（详情窗按钮）
    powerguard.load_cfg()/save_cfg(cfg)  读写 powerguard.json
"""

import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

APP_NAME = "PiNodeGuardian"
BASE_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME, "powerguard")
CFG_PATH = os.path.join(BASE_DIR, "powerguard.json")
LOG_PATH = os.path.join(BASE_DIR, "powerguard.log")
HEART_PATH = os.path.join(BASE_DIR, "heartbeat.json")
RECOVERY_PATH = os.path.join(BASE_DIR, "recovery.json")
LASTEXIT_PATH = os.path.join(BASE_DIR, "lastexit.json")   # V1.66.26：上次正常退出时间
DOCKER_FALLBACK = r"C:\Program Files\Docker\Docker\resources\bin\docker.exe"

DEFAULT_CFG = {
    "enabled": True,
    "heartbeat_sec": 30,
    "stale_sec": 150,
    "network_wait_sec": 240,
    "ups_auto_shutdown": True,
    "ups_grace_sec": 120,
    "containers": ["testnet2"],
    "services": [],          # 空＝自动识别本机已装的 WireGuard 隧道
    "programs": [],
    "pin_restart_always": True,
    "daily_beat": True,        # V1.66.39：每天推一次"我还在"，区分"正常安静"与"通道坏了"
    "quiet_on_restart": True,  # V1.66.39：计划重启（升级程序）不再推"断电自愈"告警
}

_LOCK = threading.Lock()
_STATE = {
    "running": False,
    "started_at": None,
    "last_beat": None,
    "abnormal": None,       # True/False/None(未检测)
    "abnormal_reason": "",
    "abnormal_time": "",
    "boot_text": "",
    "power": "Unknown",
    "ups_left": 0,
    "actions": [],          # 最近一次恢复动作记录
    "error": "",
    "last_exit": "",        # V1.66.26：上次退出时间（正常退出才有）
    "verdict": "",          # V1.66.26：计划重启 / 意外断电 / 未检测
}
_THREAD = None
_STOP = threading.Event()


# ---------------------------------------------------------------- 基础设施
def _ensure_dir():
    try:
        os.makedirs(BASE_DIR, exist_ok=True)
    except Exception:  # noqa: BLE001
        pass


def load_cfg():
    _ensure_dir()
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f) or {})
    except Exception:  # noqa: BLE001
        pass
    if not cfg.get("services"):
        # 通用版：没指定要拉起的服务时，自动识别本机已装的 WireGuard 隧道
        try:
            import wgsetup
            cfg["services"] = ["WireGuardTunnel$" + n for n in wgsetup.list_tunnels()]
        except Exception:  # noqa: BLE001
            pass
    return cfg


def save_cfg(cfg):
    _ensure_dir()
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:  # noqa: BLE001
        return False


def log(msg, level="INFO"):
    line = "%s [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), level, msg)
    _ensure_dir()
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 5 * 1024 * 1024:
            os.replace(LOG_PATH, LOG_PATH + ".1")
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass
    return line


def log_tail(n=60):
    try:
        with open(LOG_PATH, "r", encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except Exception:  # noqa: BLE001
        return ""


def _alert(title, body, key=""):
    """V1.66.22：把事件推到手机（用户没填推送地址时静默跳过，不影响主流程）。"""
    try:
        import alerts
        alerts.send(title, body, key)
    except Exception:  # noqa: BLE001
        pass


def _run(args, timeout=25):
    """跑一条命令，返回 (returncode, stdout+stderr)；失败不抛。"""
    try:
        si = None
        flags = 0
        if os.name == "nt":
            flags = 0x08000000                      # CREATE_NO_WINDOW
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        p = subprocess.run(args, capture_output=True, timeout=timeout,
                           startupinfo=si, creationflags=flags)
        out = (p.stdout or b"") + (p.stderr or b"")
        try:
            txt = out.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            txt = str(out)
        return p.returncode, txt
    except Exception as e:  # noqa: BLE001
        return -1, str(e)


# ---------------------------------------------------------------- 断电判定
def boot_time():
    """本次开机时间（秒）。用 GetTickCount64 推算，比查 CI 快。"""
    try:
        ms = ctypes.windll.kernel32.GetTickCount64()
        return time.time() - ms / 1000.0
    except Exception:  # noqa: BLE001
        return time.time()


def _power_events():
    """最近的 41/6008 事件，返回 [(event_id, unixtime), ...]。"""
    q = "*[System[(EventID=41 or EventID=6008)]]"
    rc, out = _run(["wevtutil", "qe", "System", "/q:" + q, "/c:6", "/rd:true", "/f:xml"], 30)
    if rc != 0 or not out:
        return []
    events = []
    for chunk in out.split("<Event ")[1:]:
        m_id = re.search(r"<EventID[^>]*>(\d+)</EventID>", chunk)
        m_t = re.search(r"SystemTime='([^']+)'", chunk)
        if not (m_id and m_t):
            continue
        try:
            ts = m_t.group(1).strip()
            if ts.endswith("Z"):
                ts = ts[:-1] + "+00:00"
            # 小数位可能是 7 位，Python 只认 6 位；时区后缀必须留住
            ts = re.sub(r"\.(\d+)([+-]\d{2}:\d{2})?$",
                        lambda mm: "." + mm.group(1)[:6].ljust(6, "0") + (mm.group(2) or ""),
                        ts)
            from datetime import datetime
            dt = datetime.fromisoformat(ts)
            if dt.tzinfo is None:
                dt = dt.astimezone()
            events.append((int(m_id.group(1)), dt.timestamp()))
        except Exception:  # noqa: BLE001
            continue
    return events


def detect_abnormal():
    """判定本次启动是不是异常断电造成的。返回 (bool, 说明, 时间文本)。

    V1.66.26：命中 41/6008 之后再过一道 classify()，
    把「计划重启（上次是正常退出）」和「意外断电」分开，说明里带上上次退出时间。
    """
    bt = boot_time()
    _STATE["boot_text"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(bt))
    _STATE["last_exit"] = last_exit().get("ts", "")
    events = _power_events()
    if not events:
        _STATE["verdict"] = "clean"
        return False, "系统日志里没有 41 / 6008 记录", ""
    for eid, ts in events:
        # 41/6008 是"下次开机时"补记的，时间落在本次启动前后十几分钟内
        if bt - 900 <= ts <= bt + 900:
            kind = "Kernel-Power 41（未正常关机，通常是断电/死机/长按电源）" if eid == 41 else "6008（上次关机是意外的）"
            txt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
            verdict, why = classify(kind, txt)
            _STATE["verdict"] = verdict
            if verdict == "restart":
                # 计划重启：不算异常，不推告警，但把上次退出时间留在状态里
                return False, why + "（" + kind + "）", txt
            _STATE["verdict"] = "power_loss"
            return True, why + "（" + kind + "）", txt
    _STATE["verdict"] = "clean"
    return False, "本次启动前没有异常关机记录", ""


def mark_clean_exit(reason="正常退出"):
    """V1.66.26：程序正常退出时记一笔，用来区分「计划重启」和「意外断电」。"""
    _ensure_dir()
    try:
        with open(LASTEXIT_PATH, "w", encoding="utf-8") as f:
            json.dump({"ts": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "epoch": time.time(),
                       "reason": reason,
                       "pid": os.getpid()}, f, ensure_ascii=False)
        return True
    except Exception:  # noqa: BLE001
        return False


def last_exit():
    """上次正常退出记录：{'ts','epoch','reason'}；没有就返回空 dict。"""
    try:
        with open(LASTEXIT_PATH, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
        if d.get("ts"):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {}


def classify(reason, when):
    """V1.66.26：把「上次关机异常」分成 计划重启 / 意外断电，并带上上次退出时间。

    返回 (verdict, 说明)。verdict ∈ {"restart", "power_loss", ""}。
    判定口径：
    · 有正常退出记录，且异常关机事件紧跟在退出之后（≤5 分钟）→ 计划重启（人点了重启/关机）
    · 有正常退出记录，但异常事件离退出很久 → 退出之后又掉过电，算意外断电
    · 完全没有正常退出记录 → 大概率直接断电 / 长按电源 / 蓝屏死机
    """
    le = last_exit()
    le_epoch = float(le.get("epoch") or 0)
    le_txt = le.get("ts") or ""
    ev_epoch = 0.0
    if when:
        try:
            ev_epoch = time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S"))
        except Exception:  # noqa: BLE001
            ev_epoch = 0.0
    if le_txt and ev_epoch and le_epoch and abs(ev_epoch - le_epoch) <= 300:
        return "restart", ("上次是正常退出（%s）之后重启/关机，不是断电" % le_txt)
    if le_txt:
        return "power_loss", ("上次正常退出是 %s；之后到本次开机之间又掉过一次电（%s）"
                              % (le_txt, when or "时间未知"))
    return "power_loss", "没有上次正常退出记录（直接断电/长按电源/蓝屏）"


# ---------------------------------------------------------------- 恢复动作
def wait_network(timeout=None):
    cfg = load_cfg()
    timeout = int(timeout if timeout is not None else cfg.get("network_wait_sec", 240))
    deadline = time.time() + max(10, timeout)
    targets = [("223.5.5.5", 53), ("119.29.29.29", 53), ("8.8.8.8", 53)]
    while time.time() < deadline:
        for host, port in targets:
            try:
                s = socket.create_connection((host, port), 2)
                s.close()
                return True
            except Exception:  # noqa: BLE001
                continue
        time.sleep(4)
    return False


def _docker_exe():
    exe = shutil.which("docker")
    if exe:
        return exe
    if os.path.exists(DOCKER_FALLBACK):
        return DOCKER_FALLBACK
    return ""


def restore_services(names, actions):
    for name in names or []:
        rc, out = _run(["sc", "query", name], 15)
        running = "\u8fd0\u884c" in out or "RUNNING" in out.upper()
        if running:
            actions.append("[服务] %s 本就在运行" % name)
            continue
        rc, out = _run(["sc", "start", name], 40)
        ok = rc == 0
        actions.append("[服务] %s %s" % (name, "已启动" if ok else "启动失败：" + (out.strip().splitlines() or [""])[0][:80]))
        log(actions[-1], "INFO" if ok else "WARN")


def restore_containers(names, actions, pin_always=True):
    if not names:
        return
    exe = _docker_exe()
    if not exe:
        actions.append("[容器] 找不到 docker，跳过")
        log("[容器] 找不到 docker", "WARN")
        return
    for name in names:
        rc, out = _run([exe, "inspect", "-f", "{{.State.Status}}", name], 25)
        state = (out or "").strip()
        if rc == 0 and state == "running":
            actions.append("[容器] %s 本就在运行" % name)
        else:
            rc2, out2 = _run([exe, "start", name], 90)
            ok = rc2 == 0
            msg = "[容器] %s %s" % (name, "已启动" if ok else "启动失败：" + (out2 or "").strip()[:80])
            actions.append(msg)
            log(msg, "INFO" if ok else "WARN")
        if pin_always:
            _run([exe, "update", "--restart=always", name], 40)


def restore_programs(paths, actions):
    for p in paths or []:
        try:
            if not os.path.exists(p):
                actions.append("[程序] 找不到 %s" % p)
                continue
            _si = None
            _flags = 0
            if os.name == "nt":
                _flags = 0x08000000              # CREATE_NO_WINDOW
                _si = subprocess.STARTUPINFO()
                _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            subprocess.Popen([p], close_fds=True, startupinfo=_si, creationflags=_flags)
            actions.append("[程序] 已启动 %s" % os.path.basename(p))
        except Exception as e:  # noqa: BLE001
            actions.append("[程序] %s 启动失败：%s" % (os.path.basename(p), e))


def restore_now(reason="手动"):
    cfg = load_cfg()
    actions = []
    t0 = time.time()
    log("开始恢复（%s）" % reason)
    if not wait_network(cfg.get("network_wait_sec", 240)):
        actions.append("[网络] 等待超时，仍继续尝试恢复")
        log(actions[-1], "WARN")
    else:
        actions.append("[网络] 已就绪")
    restore_services(cfg.get("services") or [], actions)
    restore_containers(cfg.get("containers") or [], actions, cfg.get("pin_restart_always", True))
    restore_programs(cfg.get("programs") or [], actions)
    actions.append("[完成] 用时 %.1f 秒" % (time.time() - t0))
    for a in actions:
        log(a, "WARN" if ("失败" in a or "超时" in a or "跳过" in a) else "INFO")
    with _LOCK:
        _STATE["actions"] = actions[-24:]
    try:
        with open(RECOVERY_PATH, "w", encoding="utf-8") as f:
            json.dump({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "reason": reason,
                       "actions": actions[-24:]}, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    return actions


# ---------------------------------------------------------------- 供电状态
def power_source():
    try:
        import psutil
        b = psutil.sensors_battery()
        if b is None:
            return "NoBattery"
        return "AC" if b.power_plugged else "Battery"
    except Exception:  # noqa: BLE001
        return "Unknown"


# ---------------------------------------------------------------- 主循环
def _beat():
    cfg = load_cfg()
    payload = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "epoch": time.time(),
        "power": _STATE["power"],
        "abnormal": _STATE["abnormal"],
        "pid": os.getpid(),
        "boot": _STATE["boot_text"],
    }
    try:
        _ensure_dir()
        with open(HEART_PATH, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    with _LOCK:
        _STATE["last_beat"] = time.time()


def _loop():
    cfg = load_cfg()
    abnormal, reason, when = detect_abnormal()
    with _LOCK:
        _STATE["abnormal"] = bool(abnormal)
        _STATE["abnormal_reason"] = reason
        _STATE["abnormal_time"] = when
    log(("上次是异常断电：%s（%s）" % (reason, when)) if abnormal else ("上次关机正常：%s" % reason),
        "WARN" if abnormal else "INFO")
    log("系统启动时间：%s" % _STATE["boot_text"])
    if abnormal:
        # V1.66.26：告警里写清「上次退出时间」，让人一眼看出是断电还是计划重启
        _le = _STATE.get("last_exit") or "无记录"
        _alert("节点电脑意外断电",
               "%s\n异常时间：%s\n上次退出：%s\n开机时间：%s\n正在自动恢复（网络 → 隧道 → 容器 → 程序）。"
               % (reason, when or "未知", _le, _STATE["boot_text"]), key="power:abnormal")
    elif _STATE.get("verdict") == "restart":
        log("上次是计划重启（正常退出后重启），不推断电告警")

    # 启动后跑一轮恢复
    # V1.66.39：推送标题按判定分类——原来是"不管上次是不是断电，一律喊断电后自愈完成"，
    # 结果每次升级程序手机都收到"断电后自愈完成"，属于误报。
    try:
        actions = restore_now("开机自愈")
        _acts = "\n".join(list(actions)[-8:]) or "（无动作）"
        _verdict = _STATE.get("verdict") or ""
        _skip = False
        if abnormal:
            _title = "节点电脑意外断电 · 已自愈完成"
            _body = ("%s\n异常时间：%s\n上次退出：%s\n%s"
                     % (reason or "上次关机异常", when or "未知",
                        _STATE.get("last_exit") or "无记录", _acts))
        elif _verdict == "restart":
            _title = "程序重启 · 自愈完成"
            _body = ("上次是计划重启（不是断电）\n上次退出：%s\n%s"
                     % (_STATE.get("last_exit") or "无记录", _acts))
            _skip = bool(cfg.get("quiet_on_restart", True))   # 升级重启默认不打扰
        else:
            _title = "开机自愈完成 · 未能判定上次是否断电"
            _body = ("没有上次正常退出记录，可能直接断电或长按电源\n%s" % _acts)
        if _skip:
            log("计划重启：自愈完成，按设置不推送（%s）" % _acts.replace("\n", " / "))
        else:
            try:
                _alert(_title, _body, key="power:restore")
            except Exception:  # noqa: BLE001
                pass
    except Exception as e:  # noqa: BLE001
        with _LOCK:
            _STATE["error"] = str(e)
        log("恢复异常：%s" % e, "WARN")

    ups_seconds = 0
    while not _STOP.is_set():
        cfg = load_cfg()
        beat = max(5, int(cfg.get("heartbeat_sec", 30)))
        with _LOCK:
            _STATE["power"] = power_source()
        _beat()
        # V1.66.39：每日心跳——否则"没消息"和"通道坏了"在手机上长得一模一样
        try:
            if cfg.get("daily_beat", True):
                _day = time.strftime("%Y-%m-%d")
                if _STATE.get("beat_day") != _day and time.localtime().tm_hour >= 8:
                    _STATE["beat_day"] = _day
                    _alert("每日心跳 · 程序在跑",
                           "程序与守护线程正常。\n时间：%s\n上次退出：%s"
                           % (time.strftime("%Y-%m-%d %H:%M:%S"),
                              _STATE.get("last_exit") or "无记录"),
                           key="daily:%s" % _day)
        except Exception:  # noqa: BLE001
            pass
        if cfg.get("ups_auto_shutdown", True) and _STATE["power"] == "Battery":
            ups_seconds += beat
            with _LOCK:
                _STATE["ups_left"] = max(0, int(cfg.get("ups_grace_sec", 120)) - ups_seconds)
            log("市电中断，UPS 供电中：已 %d 秒 / 阈值 %d 秒" % (ups_seconds, int(cfg.get("ups_grace_sec", 120))), "WARN")
            if ups_seconds >= int(cfg.get("ups_grace_sec", 120)):
                log("触发 UPS 保护，60 秒后安全关机", "WARN")
                _alert("市电中断，UPS 保护触发",
                       "市电已中断 %d 秒，超过阈值 %d 秒。\n60 秒后自动安全关机，来电后会自动开机恢复。"
                       % (ups_seconds, int(cfg.get("ups_grace_sec", 120))), key="power:ups")
                _run(["shutdown", "/s", "/t", "60", "/d", "p:0:0",
                      "/c", "市电中断，Pi节点守护神自动安全关机"], 15)
                ups_seconds = -86400
        elif _STATE["power"] == "AC":
            if ups_seconds > 0:
                log("市电已恢复")
            ups_seconds = 0
            with _LOCK:
                _STATE["ups_left"] = 0
        _STOP.wait(beat)


def start():
    """启动后台线程；已在运行则直接返回 True。"""
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return True
    cfg = load_cfg()
    if not cfg.get("enabled", True):
        log("模块被配置为停用，不启动")
        return False
    _STOP.clear()
    _THREAD = threading.Thread(target=_loop, name="powerguard", daemon=True)
    _THREAD.start()
    with _LOCK:
        _STATE["running"] = True
        _STATE["started_at"] = time.time()
    log("模块已启动")
    return True


def stop():
    _STOP.set()
    with _LOCK:
        _STATE["running"] = False


# ---------------------------------------------------------------- 给 UI 的只读视图
def status():
    with _LOCK:
        s = dict(_STATE)
        s["actions"] = list(_STATE.get("actions") or [])
    s["cfg"] = load_cfg()
    if not s["actions"]:
        try:
            with open(RECOVERY_PATH, "r", encoding="utf-8") as f:
                s["actions"] = (json.load(f) or {}).get("actions") or []
        except Exception:  # noqa: BLE001
            pass
    s["heartbeat_age"] = (time.time() - s["last_beat"]) if s.get("last_beat") else None
    s["log"] = log_tail(40)
    s["log_path"] = LOG_PATH
    s["dir"] = BASE_DIR
    return s


if __name__ == "__main__":
    # 命令行自检：python powerguard.py
    if not os.path.isdir(BASE_DIR):
        os.makedirs(BASE_DIR, exist_ok=True)
    ab, why, when = detect_abnormal()
    print("异常断电：", ab, why, when)
    print("启动时间：", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(boot_time())))
    print("供电：", power_source())
    if len(sys.argv) > 1 and sys.argv[1] == "restore":
        for a in restore_now("命令行"):
            print(a)
