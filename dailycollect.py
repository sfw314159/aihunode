# -*- coding: utf-8 -*-
"""V1.66.87：程序内建「每日 9:00 采集」——不再依赖 Windows 计划任务。

背景：V1.66.79 起，节点贡献/每小时挖矿速率由 pi_daily.ps1 每天读一次 Pi 官方页面，
以前靠手工建计划任务（AihuNodePiBonusDaily）触发；新建一台机器就得进管理员权限建一次，
很多用户到这一步就卡住了（小白操作不可接受）。

做法：守护神自己数时间，每天 09:00 之后（含上次没跑成的补跑）在后台拉一次 pi_daily.ps1，
写完 %APPDATA%\\AihuNode\\pi_metrics.json，界面照旧读这个文件，口径一分不变。
约束：
  * 同一天只跑一次（既看本地日期，也看 pi_metrics.json 里的 fetched_at，防止与老计划任务重复跑）；
  * 只在后台跑，不弹窗；跑失败只记日志，绝不编数；
  * 不写凭据、不联网上传，令牌不出本机。
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime

from PySide6.QtCore import QTimer

TARGET_HOUR = 9          # 每天几点之后采集（本地时间）
TICK_MS = 60000          # 每分钟看一眼
QUIET_TIMEOUT = 300      # 等 ps1 跑完最多 5 分钟


def _cfg_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "AihuNode")


def state_file():
    return os.path.join(_cfg_dir(), "pi_daily_last.json")


def metrics_file():
    return os.path.join(_cfg_dir(), "pi_metrics.json")


def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def ps1_path():
    """优先取 exe 同目录的 pi_daily.ps1（发布包里就在这儿），再看源码目录。"""
    for p in (os.path.join(_app_dir(), "pi_daily.ps1"),
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "pi_daily.ps1")):
        if os.path.isfile(p):
            return p
    return ""


def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def already_done():
    """今天是否已经采集过：本地记录 or pi_metrics.json 的时间戳都算。"""
    st = _load(state_file())
    if (st.get("date") or "") == _today() and st.get("status") in ("ok", "read_failed", "error"):
        return True
    m = _load(metrics_file())
    at = (m.get("fetched_at") or "")[:10]
    return at == _today()


def collect(log=None):
    """跑一次 pi_daily.ps1；返回状态字符串。不抛异常。"""
    def _log(s):
        try:
            if log:
                log(s)
        except Exception:  # noqa: BLE001
            pass

    ps1 = ps1_path()
    if not ps1:
        _log("[采集] 没找到 pi_daily.ps1，本次跳过")
        _save_state("missing_ps1", "pi_daily.ps1 不在程序目录下")
        return "missing_ps1"

    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-File", ps1, "-Quiet"]
    try:
        flags = 0x08000000 if os.name == "nt" else 0      # CREATE_NO_WINDOW
        subprocess.run(cmd, timeout=QUIET_TIMEOUT, creationflags=flags,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        _log("[采集] pi_daily.ps1 超过 %d 秒未结束，已放弃本次" % QUIET_TIMEOUT)
        _save_state("timeout", "pi_daily.ps1 超时")
        return "timeout"
    except Exception as ex:  # noqa: BLE001
        _log("[采集] 调用 pi_daily.ps1 失败：%s" % ex)
        _save_state("error", str(ex))
        return "error"

    m = _load(metrics_file())
    status = (m.get("status") or "unknown")
    nb = m.get("node_bonus")
    rate = m.get("total_rate")
    note = (m.get("note") or "")[:120]
    _log("[采集] 每日采集结束：status=%s 节点贡献=%s 每小时挖矿速率=%s %s"
         % (status, nb, rate, ("· " + note) if note else ""))
    _save_state(status, note)
    return status


def _save_state(status, note=""):
    try:
        os.makedirs(_cfg_dir(), exist_ok=True)
        d = {"date": _today(), "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
             "status": status, "note": (note or "")[:200]}
        with open(state_file(), "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception:  # noqa: BLE001
        pass


class DailyCollector(object):
    """挂在主窗口上的每日采集器：每分钟看一次表，到点且今天没跑过就跑一次。"""

    def __init__(self, owner=None, log=None):
        self.owner = owner
        self.log = log
        self._busy = False
        self._timer = QTimer(owner) if owner is not None else QTimer()
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)

    def start(self):
        self._timer.start()
        # 启动后 40 秒先看一眼：过了 9:00 又没采集过 → 立刻补跑，不用等到明天
        QTimer.singleShot(40000, self.tick)

    def stop(self):
        try:
            self._timer.stop()
        except Exception:  # noqa: BLE001
            pass

    def tick(self):
        if self._busy:
            return
        now = datetime.now()
        if now.hour < TARGET_HOUR:
            return
        if already_done():
            return
        self._busy = True
        try:
            collect(self.log)
        finally:
            self._busy = False

    def run_now(self):
        """给「立即采集」按钮之类的手动用；会强制忽略今天的记录。"""
        if self._busy:
            return "busy"
        self._busy = True
        try:
            return collect(self.log)
        finally:
            self._busy = False


def start(owner=None, log=None):
    dc = DailyCollector(owner=owner, log=log)
    dc.start()
    return dc
